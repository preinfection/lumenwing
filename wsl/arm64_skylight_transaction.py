"""SkyLight transaction streams (macOS 27.2), as sent in WindowServer request 30430 "TransactionCommitSync".

Every layout here was read from the 27.2 client encoder in SkyLight. The tables and addresses are in
outputs/claude-3/transaction-format.md, and the scans in work/claude-3/ws/txops.py and txshape.py. The decoder is strict:
an opcode or value type whose layout has not been read stops by name, with its offset and bytes, rather than being
skipped. Decoding names the operations; what the server does with each one is decided in arm64_windowserver.py.
"""
import struct

END = 0xff  # SLSTransactionCommit appends 0xff before sending (0x182749cf4).


class Reader:
    def __init__(self, data):
        self.data = bytes(data); self.offset = 0

    def byte(self):
        if self.offset >= len(self.data): raise ValueError('SkyLight transaction ends inside an operation')
        value = self.data[self.offset]; self.offset += 1; return value

    def take(self, count):
        if count < 0 or self.offset + count > len(self.data): raise ValueError('SkyLight transaction ends inside a value')
        raw = self.data[self.offset:self.offset + count]; self.offset += count; return raw

    def number(self):
        """Integer encoder 0x18273a224: tag (n << 4) | sign, then n bytes most significant first, after the leading
        sign-extension bytes are dropped. Floats: an integral value is sent as an integer; otherwise tag 0x48 + f32
        (0x18273acf4..) or 0x88 + f64 (0x18274301c..)."""
        tag = self.byte(); count, flags = tag >> 4, tag & 15
        if flags == 8 and count in (4, 8):
            return struct.unpack('<f' if count == 4 else '<d', self.take(count))[0]
        if flags not in (0, 1) or count > 8: raise ValueError(f'SkyLight transaction value tag {tag:#x} at {self.offset - 1} is not implemented')
        value = int.from_bytes(self.take(count), 'big') if count else 0
        return value - (1 << (8 * count)) if flags else value

    def string(self):
        """String encoder 0x18273a394: 00 null; 01 + u32 count + UTF-16LE; 02 + u32 byte count + UTF-8."""
        kind = self.byte()
        if kind == 0: return None
        if kind not in (1, 2): raise ValueError(f'SkyLight transaction string type {kind} is not implemented')
        count = struct.unpack('<I', self.take(4))[0]
        return self.take(2 * count).decode('utf-16-le') if kind == 1 else self.take(count).decode('utf-8')

    def dictionary(self):
        """Dictionary encoder 0x18273f978 with applier 0x18273fa48: count, then string key and typed value
        (00 + byte: CFBoolean; 01 + number: CFNumber read as float). Other value types are not decoded."""
        count = self.number(); result = {}
        if count < 0 or count > 4096: raise ValueError('SkyLight transaction dictionary count is not plausible')
        for _ in range(count):
            key = self.string(); kind = self.byte()
            if kind == 0: result[key] = bool(self.byte())
            elif kind == 1: result[key] = self.number()
            else: raise ValueError(f'SkyLight transaction dictionary value type {kind} for {key!r} is not implemented')
        return result

    def region(self):
        """Region bytes (0x181ef4288): byte count, then the CGRegion bytes unchanged."""
        return self.take(self.number())


def _region_op(name):
    return name, lambda r: dict(window=r.number(), region=r.region())


def _tags(r):
    return dict(window=r.number(), tags_low=r.number(), tags_high=r.number(), flag=r.byte())


def _move_on_seed(r):
    return dict(window=r.number(), x=r.number(), y=r.number(), seed=r.number())


def _bounds_path(r):
    # Window, byte count, then the serialized path, as Apple's encoder wrote a real CGPath (work/claude-2/txtruth2.py). Zero means no path.
    window = r.number(); size = r.number()
    return dict(window=window, path=r.take(size) if size else None)


def _corner_mask(r):
    window = r.number(); size, width, height, argument = r.number(), r.number(), r.number(), r.number()
    rect = (r.number(), r.number(), r.number(), r.number())
    if size: raise ValueError('SetWindowCornerMask with a mask image is not implemented')
    return dict(window=window, mask=None, width=width, height=height, argument=argument, rect=rect)


def _order_group_front_conditionally(r):
    # 0x182745e04..: wid, integer argument, then the caller's PSN from _SLPSGetCurrentProcess: high, low.
    return dict(window=r.number(), argument=r.number(), psn=(r.number(), r.number()))


def _set_menu_bars(r):
    # SLSTransactionSetMenuBars 0x182746bc0, called by SLSSetMenuBars 0x182a23c9c, which creates a transaction, adds only this and commits. Read: an integer from the options
    # dictionary (encoder 0x18273a224), then four raw flag bytes from its booleans, then an array by 0x18273f... with a block per element. The element layout is NOT read.
    # Inferred: this is the stream's last operation, as SLSSetMenuBars makes it, so its array is the rest up to END. Kept whole; a stream built otherwise would misread.
    option = r.number(); flags = tuple(r.take(4))
    return dict(option=option, flags=flags, menu_bars=r.take(len(r.data) - r.offset - 1))


def _order(name):
    # OrderWindow 0x18273a768, OrderWindowGroup 0x18273a9c4, SafeOrderWindowGroup 0x18273ddd4: window, one raw place byte (signed: 1 above, -1 below, 0 out), relative window.
    def parse(r):
        window = r.number(); place = r.byte()
        return dict(window=window, place=place - 256 if place > 127 else place, relative=r.number())
    return name, parse


def _add_to_ordering_group(r):
    # SLSTransactionAddWindowToWindowOrderingGroup 0x182745b88, server PKGTransactionAddWindowToWindowOrderingGroup 0x182a5f1f8:
    # window, one signed place byte (ldrsb at 0x182a5f25c: 1 above, -1 below), target group window.
    window = r.number(); place = r.byte()
    return dict(window=window, place=place - 256 if place > 127 else place, group=r.number())


# opcode -> (SLSTransaction function, decoder). Each layout was read from the function named.
OPERATIONS = {
    0x01: _order('OrderWindow'),
    0x02: _order('OrderWindowGroup'),
    0x68: _order('SafeOrderWindowGroup'),
    0x59: ('AddWindowToWindowOrderingGroup', _add_to_ordering_group),
    0x5a: ('RemoveWindowFromWindowOrderingGroup', lambda r: dict(window=r.number())),  # 0x182745c7c / 0x182a5f30c
    0x5b: ('ClearWindowOrderingGroup', lambda r: dict(window=r.number())),  # 0x182745d08 / 0x182a5f3bc
    0x06: ('SetWindowLevel', lambda r: dict(window=r.number(), level=r.number())),  # 0x18273b0a8
    0x0c: ('SetWindowSubLevel', lambda r: dict(window=r.number(), level=r.number())),  # 0x18273bcd0
    0x07: _region_op('SetWindowOpaqueShape'),
    0x0a: ('SetWindowResolution', lambda r: dict(window=r.number(), resolution=r.number())),
    0x0b: _region_op('SetWindowShape'),
    0x42: ('MoveWindowOnMatchingDisplayChangedSeed', _move_on_seed),
    0x43: _region_op('SetWindowDirectTouchEventShape'),
    0x45: _region_op('SetWindowEventShape'),
    0x48: ('SetWindowShadowProperties', lambda r: dict(window=r.number(), properties=r.dictionary())),
    0x4a: ('SetWindowCornerMask', _corner_mask),
    0x5d: ('OrderWindowGroupFrontConditionally', _order_group_front_conditionally),
    0x62: ('SetMenuBars', _set_menu_bars),
    0x64: _region_op('SetWindowResizeEventShape'),
    0x65: _region_op('SetWindowDirectTouchResizeEventShape'),
    0x69: ('SetWindowCornerRadius', lambda r: dict(window=r.number(), radius=r.number())),
    0x6d: ('SetWindowCornerRadiusMaskedCorners', lambda r: dict(window=r.number(), corners=r.number())),
    0x6f: ('ClearWindowCornerRadii', lambda r: dict(window=r.number())),
    0x76: ('SetWindowTags', _tags),
    0x7b: ('SetWindowBoundsPath', _bounds_path),
    0x8e: _region_op('SetWindowTouchCornerResizeRegion'),
}


def _fields(name, *spec):
    # Layouts from Apple's own encoders, run with marker values in a guest (work/claude-2/txtruth.py; bytes in outputs/claude-2/tx-truth.txt). Each is 'field' for a number or 'field:b' for a raw byte.
    # The field names are inferred from each function's name and the marker order; the order and encoding are measured.
    def parse(r):
        values = {}
        for item in spec:
            label, _, kind = item.partition(':')
            values[label] = r.byte() if kind == 'b' else r.number()
        return values
    return name, parse


# Real AppKit calls every one of these (work/claude-2/txuse2.py). State only: kept on the window, nothing acts on them yet.
STATE_OPERATIONS = {
    0x03: _fields('SetWindowAlpha', 'window', 'alpha', 'duration'),
    0x04: _fields('SetWindowBrightness', 'window', 'value'),
    0x0d: _fields('ResetWindowSubLevel', 'window'),
    0x0e: _fields('SetWindowSystemAlpha', 'window', 'alpha'),
    0x17: _fields('ResetWindow', 'window'),
    0x34: _fields('OrderSurface', 'window', 'surface', 'place:b', 'relative'),
    0x35: _fields('SetSurfaceBounds', 'window', 'surface', 'x', 'y', 'width', 'height'),
    0x36: _fields('SetSurfaceOpacity', 'window', 'surface', 'opaque:b'),
    0x37: _fields('SetSurfaceResolution', 'window', 'surface', 'resolution'),
    0x41: _fields('SetWindowOriginRelativeToWindow', 'window', 'relative', 'x', 'y', 'option:b'),
    0x47: _fields('SetWindowPrefersCurrentSpace', 'window', 'value:b'),
    0x49: _fields('SetWindowActiveShadowLegacy', 'window', 'value:b'),
    0x50: _fields('SetWindowHasKeyAppearance', 'window', 'value:b'),
    0x51: _fields('SetWindowHasMainAppearance', 'window', 'value:b'),
    0x53: _fields('InvalidateWindowShadow', 'window'),
    0x55: _fields('AddWindowToWindowMovementGroup', 'window', 'group'),
    0x56: _fields('RemoveWindowFromWindowMovementGroup', 'window', 'group'),
    0x61: _fields('SetMenuBarCompanionWindow', 'window', 'companion', 'value'),
    0x6a: _fields('ClearWindowCornerRadius', 'window'),
    0x86: _fields('SetWindowContentBlurRadius', 'window', 'radius'),
}
STATE_OPERATIONS[0x0f] = _fields('SetWindowTransform', 'window', 'v1', 'v2', 'v3', 'v4', 'v5', 'v6', 'v7', 'v8')  # Eight numbers, measured twice. Their meanings are not read.
STATE_OPERATIONS[0x6e] = _fields('SetWindowCornerRadii', 'window', 'first', 'second', 'third', 'fourth')  # Four numbers; their meanings are not read.
def _warp(r):
    # SLSTransactionSetWindowWarp 0x18273d404 (read in full): window, columns, rows, then columns*rows*4 mesh values, each an integer when
    # integral, else tag 0x48 + f32 (0x18273d4c8..528). Measured 2026-12-07 in a dropped CA-commit stream: 11 10 01 00 00, then 03 starts cleanly.
    window = r.number(); columns = r.number(); rows = r.number()
    if not 0 <= columns * rows <= 4096: raise ValueError(f'SetWindowWarp mesh {columns}x{rows} is beyond this decoder')
    return dict(window=window, columns=columns, rows=rows, mesh=[r.number() for _ in range(columns * rows * 4)])
STATE_OPERATIONS[0x11] = ('SetWindowWarp', _warp)
STATE_OPERATIONS[0x44] = ('SetWindowDirectTouchEventShapePath', _bounds_path)
STATE_OPERATIONS[0x46] = ('SetWindowEventShapePath', _bounds_path)
# Window then region, measured with a real CGSNewRegionWithRect region (work/claude-2/txtruth2.py). State only, as the shapes above are.
for _code, _name in ((0x05, 'SetWindowGlobalClipShape'), (0x4b, 'SetWindowDragRegion'), (0x4c, 'SetWindowActivationRegion'), (0x4d, 'SetWindowButtonRegion'),
                     (0x4e, 'SetWindowSpecialCommandRegion'), (0x4f, 'SetWindowCursorRestrictionShape'), (0x8d, 'SetWindowTouchDragRegion')):
    STATE_OPERATIONS[_code] = _region_op(_name)
OPERATIONS.update(STATE_OPERATIONS)
STATE_NAMES = frozenset(name for name, _ in STATE_OPERATIONS.values())
# With no window named: one desktop, so nothing to switch or resize (inferred). Recorded only.
GLOBAL_OPERATIONS = {
    0x60: _fields('SpaceFinishedResizeForRect', 'space', 'x', 'y', 'width', 'height'),
    0x75: _fields('EnsureSpaceSwitchToActiveProcess'),
}
OPERATIONS.update(GLOBAL_OPERATIONS)
GLOBAL_NAMES = frozenset(name for name, _ in GLOBAL_OPERATIONS.values())


def decode(data):
    """All operations of one committed stream, in order, as (name, fields). The stream must end with END and nothing
    after it."""
    reader = Reader(data); operations = []
    while True:
        start = reader.offset; code = reader.byte()
        if code == END:
            if reader.offset != len(reader.data): raise ValueError(f'SkyLight transaction has {len(reader.data) - reader.offset} bytes after its end marker')
            return operations
        if code not in OPERATIONS:
            raise ValueError(f'SkyLight transaction opcode {code:#x} at offset {start} is not implemented; bytes={reader.data[start:start + 48].hex()}')
        name, parse = OPERATIONS[code]
        operations.append((name, parse(reader)))
