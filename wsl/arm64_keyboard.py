"""Stateless desktop VK -> (CG event type, Mac virtual key, text, flags).

Text comes from the sender's active layout. Never reconstruct printable text
from a physical position. See docs/xcode-keyboard.md for sources and limits.
"""
from typing import NamedTuple

KEY_TYPES = {'key-down': 10, 'key-up': 11}
NUMERIC_PAD = 1 << 21
FUNCTION = 1 << 23
MAX_UNITS = 0xfff  # WindowServer token 82 counts UTF-16 units.

# Preserve the existing ANSI positions, including the non-alphabetic ordering.
MAC_KEYCODES = dict(zip(map(ord, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'), (
    0x00, 0x0B, 0x08, 0x02, 0x0E, 0x03, 0x05, 0x04, 0x22, 0x26, 0x28, 0x25, 0x2E,
    0x2D, 0x1F, 0x23, 0x0C, 0x0F, 0x01, 0x11, 0x20, 0x09, 0x0D, 0x07, 0x10, 0x06,
), strict=True))
MAC_KEYCODES.update(zip(map(ord, '0123456789'),
                        (0x1D, 0x12, 0x13, 0x14, 0x15, 0x17, 0x16, 0x1A, 0x1C, 0x19), strict=True))
MAC_KEYCODES.update({
    0xBA: 0x29, 0xBB: 0x18, 0xBC: 0x2B, 0xBD: 0x1B, 0xBE: 0x2F, 0xBF: 0x2C,
    0xC0: 0x32, 0xDB: 0x21, 0xDC: 0x2A, 0xDD: 0x1E, 0xDE: 0x27,
    0x08: 0x33, 0x09: 0x30, 0x0D: 0x24, 0x1B: 0x35, 0x20: 0x31,
    0x10: 0x38, 0x11: 0x3B, 0x12: 0x3A, 0x14: 0x39,
    0x5B: 0x37, 0x5C: 0x36,  # Windows logo -> Command
    0xA0: 0x38, 0xA1: 0x3C, 0xA2: 0x3B, 0xA3: 0x3E, 0xA4: 0x3A, 0xA5: 0x3D,
})
# Optional nine-bit (lParam >> 16) & 511. The current desktop path strips
# the high bit, so ordinary 0x1c cannot distinguish Return from keypad Enter.
_PHYSICAL = {(0x10, 0x36): 0x3C, (0x11, 0x11D): 0x3E,
             (0x12, 0x138): 0x3D, (0x0D, 0x11C): 0x4C}
_KEYPAD = dict(zip(range(0x60, 0x6A),
                   (0x52, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5B, 0x5C), strict=True))
_KEYPAD.update({0x0C: 0x47, 0x6A: 0x43, 0x6B: 0x45, 0x6D: 0x4E, 0x6E: 0x41, 0x6F: 0x4B})
MAC_KEYCODES.update(_KEYPAD)

# Mac key code and AppKit function-key character. Arrow keys carry both masks.
_SPECIAL = {
    0x26: (0x7E, '\uf700'), 0x28: (0x7D, '\uf701'),
    0x25: (0x7B, '\uf702'), 0x27: (0x7C, '\uf703'),
    0x2E: (0x75, '\uf728'), 0x24: (0x73, '\uf729'), 0x23: (0x77, '\uf72b'),
    0x21: (0x74, '\uf72c'), 0x22: (0x79, '\uf72d'),
}
_F_KEYS = (0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D,
           0x67, 0x6F, 0x69, 0x6B, 0x71, 0x6A, 0x40, 0x4F, 0x50, 0x5A)
_SPECIAL.update({0x70 + i: (code, chr(0xF704 + i)) for i, code in enumerate(_F_KEYS)})
MAC_KEYCODES.update({vk: pair[0] for vk, pair in _SPECIAL.items()})
_CONTROLS = {0x08: '\x7f', 0x09: '\t', 0x0D: '\r', 0x1B: '\x1b'}


class Key(NamedTuple):
    event_type: int
    code: int
    chars: str
    flags: int


def translate_key(record):
    """Translate one mailbox record, or raise ValueError with a text-free reason."""
    if type(record) is not dict or type(record.get('event')) is not str:
        raise ValueError('invalid key record')
    phase = KEY_TYPES.get(record['event'])
    if phase is None:
        raise ValueError('invalid key phase')
    vk = record.get('vk')
    if type(vk) is not int or not 0 <= vk <= 255:
        raise ValueError('invalid VK')
    if vk not in MAC_KEYCODES:
        raise ValueError('unsupported VK')
    scan = record.get('scan', 0)
    flags = record.get('flags', 0)
    text = record.get('chars', '')
    if type(scan) is not int or not 0 <= scan <= 0x1ff:
        raise ValueError('invalid scan')
    if type(flags) is not int or not 0 <= flags <= 0xffffffff:
        raise ValueError('invalid flags')
    if type(text) is not str or len(text) > MAX_UNITS or '\0' in text:
        raise ValueError('invalid key text')
    if not text.isascii():
        # JSON normally combines a surrogate pair. Also accept a valid pair
        # supplied directly, while rejecting lone halves before server encoding.
        raw = text.encode('utf-16-le', 'surrogatepass')
        if len(raw) > 2 * MAX_UNITS:
            raise ValueError('key text too long')
        try:
            text = raw.decode('utf-16-le')
        except UnicodeDecodeError:
            raise ValueError('invalid UTF-16') from None

    code = _PHYSICAL.get((vk, scan), MAC_KEYCODES[vk])
    # cancel_input and an ordinary bare release are indistinguishable.
    if phase == 11 and not text and not flags:
        return Key(phase, code, '', 0)
    if vk in _SPECIAL:
        flags |= FUNCTION
        if 0x25 <= vk <= 0x28:
            flags |= NUMERIC_PAD
        if phase == 10 and not text:
            text = _SPECIAL[vk][1]
    elif vk in _KEYPAD or code == 0x4C:
        flags |= NUMERIC_PAD
        if code == 0x4C and (text == '\r' or (phase == 10 and not text)):
            text = '\x03'
    elif vk == 0x08 and text == '\b':
        text = '\x7f'
    elif phase == 10 and not text:
        text = _CONTROLS.get(vk, '')
    return Key(phase, code, text, flags)
