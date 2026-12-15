"""Single-writer guest VM event ledger. All sizes and offsets are bytes.

Ranges are half-open. One logical entry per VM allocation or surviving
protection fragment. Never feed emulator-only mirrors or fault chunks to map.
Frame tokens represent measured 4 KiB backing slices, stable until release.
A complete producer must cover all four slices of a resident 16 KiB page,
all departures, rebindings and peak transitions, including before registration.
Missing evidence is None, even when the observed subtotal happens to be zero.
"""
from bisect import bisect_left, bisect_right
from copy import deepcopy
from dataclasses import dataclass, field

UNIT = 4096
PAGE = 16384
MAX = (1 << 64) - 1
VOLATILE = ('purgeable_volatile_pmap', 'purgeable_volatile_resident',
            'purgeable_volatile_virtual')
REV0 = ('virtual_size', 'region_count', 'page_size', 'resident_size',
        'resident_size_peak', 'device', 'device_peak', 'internal', 'internal_peak',
        'external', 'external_peak', 'reusable', 'reusable_peak', *VOLATILE,
        'compressed', 'compressed_peak', 'compressed_lifetime')
FIELDS = (*REV0, 'phys_footprint', 'private_footprint', 'dirty')
EXTRA = ('reusable', 'reusable_peak', 'compressed', 'compressed_peak',
         'compressed_lifetime', *VOLATILE[:2], 'phys_footprint')


def validate(sample):
    """Validate even partial snapshots at both IPC boundaries."""
    if type(sample) is not dict or sample.keys() != set(FIELDS):
        raise ValueError('wrong metric schema')
    for key, value in sample.items():
        limit = 0x7fffffff if key == 'region_count' else MAX
        if value is not None and (type(value) is not int or not 0 <= value <= limit):
            raise ValueError(key)
    if sample['page_size'] != PAGE or sample['device'] != 0 or sample['device_peak'] != 0:
        raise ValueError('unsupported guest ABI')
    for key in ('virtual_size', 'resident_size', 'internal', 'external', 'private_footprint',
                'resident_size_peak', 'internal_peak', 'external_peak', 'dirty', *VOLATILE):
        if sample[key] is not None and sample[key] % UNIT:
            raise ValueError(key)
    for small, large in [('resident_size', 'virtual_size'), ('dirty', 'resident_size'),
                         ('private_footprint', 'internal'), (VOLATILE[2], 'virtual_size'),
                         (VOLATILE[1], VOLATILE[2]), (VOLATILE[0], VOLATILE[2]),
                         ('compressed_peak', 'compressed_lifetime'),
                         ('internal_peak', 'resident_size_peak'),
                         ('external_peak', 'resident_size_peak')]:
        if None not in (sample[small], sample[large]) and sample[small] > sample[large]:
            raise ValueError(small)
    for key in ('internal', 'external', 'resident_size', 'reusable', 'compressed'):
        peak = sample[key + '_peak']
        if None not in (sample[key], peak) and sample[key] > peak:
            raise ValueError(key)
    virtual, count = sample['virtual_size'], sample['region_count']
    if None not in (virtual, count) and (count * UNIT > virtual or bool(count) != bool(virtual)):
        raise ValueError('region count')
    total, internal, external = (sample[k] for k in ('resident_size', 'internal', 'external'))
    if None not in (total, internal, external) and total != internal + external:
        raise ValueError('inconsistent resident classes')
    return sample


def _end(start, size):
    if (type(start) is not int or type(size) is not int or start < 0 or size <= 0
            or (start | size) % UNIT or start + size > 1 << 64):
        raise ValueError('invalid guest interval')
    return start + size


@dataclass(eq=False, slots=True)
class _View:
    kind: str
    shared: bool
    purge: str
    regions: set = field(default_factory=set)
    pages: dict = field(default_factory=dict)
    offsets: list = field(default_factory=list)


@dataclass(eq=False, frozen=True, slots=True)
class _Region:
    start: int
    end: int
    protection: int
    view: _View
    offset: int
    allocation: int

    def slice(self, start, end, protection=None):
        return _Region(start, end, self.protection if protection is None else protection,
                       self.view, self.offset + start - self.start, self.allocation)


@dataclass(slots=True)
class _Frame:
    kind: str
    private: bool
    dirty: bool = False
    refs: int = 0


class Ledger:
    """Start before the first VM entry. Opt into complete feeds explicitly."""
    def __init__(self, *, page_events=False, purge_events=False, absent=()):
        self.absent = frozenset(absent)
        if self.absent - {'compressed', 'reusable'}:
            raise ValueError('unsupported absence declaration')
        if type(page_events) is not bool or type(purge_events) is not bool:
            raise ValueError('feed flags must be boolean')
        self.page_events = page_events
        self.purge_events = purge_events
        self.vm_complete = True
        self._regions = []
        self._starts = []
        self._frames = {}
        self._allocation = self._virtual = self._volatile = 0
        self._sizes = dict(resident_size=0, internal=0, external=0,
                           private_footprint=0, dirty=0)
        self._peaks = {k: 0 for k in ('resident_size', 'internal', 'external')}
        self._extra = {}
        self._high = {}

    def invalidate(self, *, vm=True):
        """A gap destroys continuity. Never recover lifetime peaks by polling."""
        self.page_events = False
        if vm:
            self.vm_complete = self.purge_events = False
        self._extra.clear()

    def _at(self, address):
        _end(address, UNIT)
        i = bisect_right(self._starts, address) - 1
        if i < 0 or address >= self._regions[i].end:
            raise ValueError('unmapped address')
        r = self._regions[i]
        return r.view, r.offset + address - r.start

    def _replace(self, i, j, new):
        for r in self._regions[i:j]:
            r.view.regions.remove(r)
        for r in new:
            r.view.regions.add(r)
        self._regions[i:j] = new
        self._starts[i:j] = [r.start for r in new]
        self._extra.clear()

    def _insert(self, start, size, protection, view, offset):
        end = _end(start, size)
        if type(protection) is not int or not 0 <= protection <= 7:
            raise ValueError('protection')
        i = bisect_left(self._starts, start)
        if ((i and self._regions[i - 1].end > start)
                or (i < len(self._starts) and self._starts[i] < end)
                or self._virtual + size > MAX):
            raise ValueError('overlap or overflow')
        self._allocation += 1
        self._replace(i, i, [_Region(start, end, protection, view, offset, self._allocation)])
        self._virtual += size
        if view.purge == 'volatile':
            self._volatile += size

    def map(self, start, size, protection=3, *, kind='anonymous', shared=False, purge='none'):
        if (kind not in ('anonymous', 'file') or type(shared) is not bool
                or purge not in ('none', 'volatile', 'nonvolatile')):
            raise ValueError('mapping attributes')
        self._insert(start, size, protection, _View(kind, shared, purge), 0)

    def alias(self, start, size, source, protection=3):
        """A true guest alias shares a view, including subsequent COW changes."""
        end = _end(source, size)
        view, offset = self._at(source)
        i = bisect_right(self._starts, source) - 1
        if end > self._regions[i].end:
            raise ValueError('alias one contiguous source fragment at a time')
        self._insert(start, size, protection, view, offset)

    def _edit(self, start, size, protection):
        end = _end(start, size)
        i = max(0, bisect_right(self._starts, start) - 1)
        if i < len(self._regions) and self._regions[i].end <= start:
            i += 1
        j = bisect_left(self._starts, end)
        changed = self._regions[i:j]
        pieces, removed = [], []
        for r in changed:
            a, b = max(start, r.start), min(end, r.end)
            if r.start < a:
                pieces.append(r.slice(r.start, a))
            if protection is None:
                removed.append(r.slice(a, b))
            else:
                pieces.append(r.slice(a, b, protection))
            if b < r.end:
                pieces.append(r.slice(b, r.end))
        if protection is not None:
            if sum(min(r.end, end) - max(r.start, start) for r in changed) != size:
                raise ValueError('protection crosses a hole')
            if i:
                i -= 1
                pieces.insert(0, self._regions[i])
            if j < len(self._regions):
                pieces.append(self._regions[j])
                j += 1
            merged = []
            for r in pieces:
                if (merged and merged[-1].allocation == r.allocation
                        and merged[-1].end == r.start and merged[-1].protection == r.protection):
                    prev = merged.pop()
                    r = prev.slice(prev.start, r.end)
                merged.append(r)
            pieces = merged
        self._replace(i, j, pieces)
        for r in removed:
            length = r.end - r.start
            self._virtual -= length
            view = r.view
            if view.purge == 'volatile':
                self._volatile -= length
            lo = bisect_left(view.offsets, r.offset)
            hi = bisect_left(view.offsets, r.offset + length)
            keep = []
            for off in view.offsets[lo:hi]:
                if any(x.offset <= off < x.offset + x.end - x.start for x in view.regions):
                    keep.append(off)
                else:
                    self._drop(view.pages.pop(off))
            view.offsets[lo:hi] = keep

    def unmap(self, start, size):
        self._edit(start, size, None)

    def protect(self, start, size, protection):
        if type(protection) is not int or not 0 <= protection <= 7:
            raise ValueError('protection')
        self._edit(start, size, protection)

    def set_purgeable(self, address, state):
        view, _ = self._at(address)
        if view.purge == 'none' or state not in ('volatile', 'nonvolatile'):
            raise ValueError('purgeable state')
        if view.purge != state:
            size = sum(r.end - r.start for r in view.regions)
            self._volatile += size if state == 'volatile' else -size
            view.purge = state
            self._extra.clear()

    def _account(self, frame, delta):
        self._sizes['resident_size'] += delta
        self._sizes[frame.kind] += delta
        if frame.private:
            self._sizes['private_footprint'] += delta
        if frame.dirty:
            self._sizes['dirty'] += delta

    def _drop(self, token):
        frame = self._frames[token]
        frame.refs -= 1
        if not frame.refs:
            self._account(frame, -UNIT)
            del self._frames[token]

    def resident(self, address, token, *, cow=False, dirty=False):
        """Observe one real 4 KiB frame. Rebinding replaces the old slice atomically."""
        if type(token) is not int or not 0 <= token <= MAX or type(cow) is not bool or type(dirty) is not bool:
            raise ValueError('frame event')
        view, off = self._at(address)
        if cow and view.shared:
            raise ValueError('shared COW event')
        if dirty and view.kind == 'file' and not view.shared and not cow:
            raise ValueError('private file write requires the new COW frame')
        kind = 'external' if view.kind == 'file' and not cow else 'internal'
        private = kind == 'internal' and not view.shared
        frame = self._frames.get(token)
        if frame and (frame.kind != kind or frame.private != private):
            raise ValueError('inconsistent frame classification')
        old = view.pages.get(off)
        if old != token:
            if old is not None:
                self._drop(old)
            else:
                view.offsets.insert(bisect_left(view.offsets, off), off)
            if frame is None:
                frame = self._frames[token] = _Frame(kind, private)
                self._account(frame, UNIT)
            frame.refs += 1
            view.pages[off] = token
        if dirty and not frame.dirty:
            frame.dirty = True
            self._sizes['dirty'] += UNIT
        for key in self._peaks:
            self._peaks[key] = max(self._peaks[key], self._sizes[key])
        self._extra.clear()

    def dirty(self, address, *, cow_token=None):
        view, off = self._at(address)
        if cow_token is not None:
            self.resident(address, cow_token, cow=True, dirty=True)
            return
        token = view.pages.get(off)
        if token is None:
            raise ValueError('unknown resident frame')
        self.resident(address, token, cow=view.kind == 'file' and
                      self._frames[token].kind == 'internal', dirty=True)

    def release(self, address):
        """Remove a view's slice. Other views still holding its frame survive."""
        view, off = self._at(address)
        if off in view.pages:
            self._drop(view.pages.pop(off))
            view.offsets.pop(bisect_left(view.offsets, off))
            self._extra.clear()

    def totals(self, **values):
        """Replace supplemental authoritative totals for this event boundary."""
        if values.keys() - set(EXTRA) or any(k.split('_')[0] in self.absent for k in values):
            raise ValueError('unexpected total')
        high = self._high.copy()
        for k in ('compressed_peak', 'compressed_lifetime', 'reusable_peak'):
            if k in values:
                if type(values[k]) is not int or values[k] < high.get(k, 0):
                    raise ValueError(k)
                high[k] = values[k]
        sample = self._sample(values)
        if any(sample[k] != v or type(v) is not int for k, v in values.items()):
            raise ValueError('conflicting measurement')
        validate(sample)
        self._high, self._extra = high, values

    def _sample(self, extra):
        s = dict.fromkeys(FIELDS)
        s.update(page_size=PAGE, device=0, device_peak=0)
        if self.vm_complete:
            s.update(virtual_size=self._virtual, region_count=len(self._regions))
        if self.page_events:
            s.update(self._sizes)
            for k, value in self._peaks.items():
                s[k + '_peak'] = value
        s.update(extra)
        if self.purge_events:
            s[VOLATILE[2]] = self._volatile
            if not self._volatile:
                s[VOLATILE[0]] = s[VOLATILE[1]] = 0
        for k in self.absent:
            s[k] = s[k + '_peak'] = 0
        if 'compressed' in self.absent:
            s['compressed_lifetime'] = 0
        return s

    def snapshot(self):
        return self._sample(self._extra)

    def fork(self):
        """Called at a quiescent fork with an identical inherited map."""
        child = deepcopy(self)
        child._peaks = {k: child._sizes[k] for k in child._peaks}
        child._extra.clear()
        child._high.clear()
        return child

    def exec_reset(self, *, page_events=False, purge_events=False):
        self.__init__(page_events=page_events, purge_events=purge_events, absent=self.absent)
