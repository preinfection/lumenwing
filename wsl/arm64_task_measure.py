"""Measured guest memory for TASK_VM_INFO, opt-in with LUMENWING_TASK_METRICS=1.

This kernel owns the host memory behind every guest mapping, so the host's own page table (/proc/self/pagemap) says which guest
pages exist. Nothing is estimated from mapping sizes, and emulator memory is never counted.

Current sizes are read when asked. Lifetime peaks need no page-arrival events: guest pages only leave through operations this
kernel performs (unmap, MADV_ZERO, a text page made writable). Between two of those the totals only grow, so a measurement taken
just before each one sees every peak. Host swap does not break this, because pagemap still reports a swapped anonymous page. Host
reclaim of file pages would, so those are locked as they are touched (MLOCK_ONFAULT).
Where the argument fails, the peak becomes unknown (None) for the rest of the task's life and the guest is told KERN_NOT_SUPPORTED.

Accounting, in 4 KiB host pages that exist, each host page once:
  internal  anonymous and shared memory, copied file pages, and the private pages of writable image and cache data
  external  unmodified file pages, and read-only image pages (this kernel may hold those as a copy; the guest cannot have changed them)
  left out  unmodified shared-cache pages, which XNU keeps in the nested shared region and not in the task; the emulator's own pages;
            the commpage; the one page this kernel maps for the first thread
  compressed, reusable: zero. This kernel has no compressor, and it acts on no reusable advice (arm64_mach.py, madvise).
  phys_footprint: internal less volatile purgeable pages. XNU adds page tables, which this task has none of, and IOKit mappings,
            which are ordinary shared memory here and already in internal.
Writable image data counts as internal from page-in, when this kernel makes its private copy. XNU would wait for the first write.
Not supported, and refused: the shared CPU worker, whose guest memory is in another process.
"""
import ctypes
import mmap
import os
import time
from bisect import bisect_left, bisect_right

from arm64_task_metrics import FIELDS, PAGE, UNIT, VOLATILE, validate

PEAKS = ('resident_size', 'internal', 'external')
TAGGED = 1 << 56  # Addresses with a tag byte are second views of untagged memory (MachVM.tagged_fault).
SHARED, MEMORY, TEXT, CACHE = range(4)  # In the order that wins when two ranges name the same host page.
INTERVAL = 250_000_000
SLOWEST = 1_500_000_000  # Inside the store's 2 s lifetime for a sample.
ALLOWANCE = 2_000_000_000  # Time measurements before departures may take, plus a tenth of the task's life.
ANONYMOUS, FILE = 1, 2
# Top byte of a pagemap entry: bit 63 present, 62 swapped, 61 file page or shared anonymous.
_CLASS = bytes(0 if not value & 0xc0 else FILE if value & 0x20 else ANONYMOUS for value in range(256))


_LIBC = []


def _libc():
    if not _LIBC:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.mmap.restype = ctypes.c_void_p
        libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
        libc.munmap.argtypes = libc.munlock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        if hasattr(libc, 'mlock2'):
            libc.mlock2.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint]
        _LIBC.append(libc)
    return _LIBC[0]


class Owned:
    """Zero-filled host memory for one machine.mem_map, with the flags the CPU engine itself uses."""
    def __init__(self, size):
        libc = _libc()
        address = libc.mmap(None, size, 3, mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS | 0x4000, -1, 0)  # MAP_NORESERVE
        if address in (None, ctypes.c_void_p(-1).value):
            raise OSError(ctypes.get_errno(), 'Cannot map guest memory')
        self.address, self.size, self._unmap = address, size, libc.munmap

    def __del__(self):
        if getattr(self, 'address', None) is not None:
            self._unmap(self.address, self.size)


def read_pages(intervals):
    """(anonymous, file) counts of existing host pages for each [start, end) host interval of this process."""
    found = []
    # Opened per call: the descriptor stays with the memory of the process that opened it, also across fork.
    descriptor = os.open('/proc/self/pagemap', os.O_RDONLY | os.O_CLOEXEC)
    try:
        for start, end in intervals:
            page, left, anonymous, file = start // UNIT, (end - start) // UNIT, 0, 0
            while left:
                raw = os.pread(descriptor, min(left, 1 << 17) * 8, page * 8)
                if not raw or len(raw) % 8:
                    raise OSError('short pagemap read')
                kinds = raw[7::8].translate(_CLASS)
                anonymous += kinds.count(ANONYMOUS)
                file += kinds.count(FILE)
                page += len(kinds)
                left -= len(kinds)
            found.append((anonymous, file))
    finally:
        os.close(descriptor)
    return found


def reclaimed_pages():
    """Pages the host has reclaimed since boot, or None when it does not say."""
    try:
        with open('/proc/vmstat') as stream:
            rows = dict(line.split() for line in stream)
        return int(rows['pgsteal_anon']) + int(rows['pgsteal_file'])
    except (OSError, KeyError, ValueError):
        return None


class Segment:
    """Guest [start, end) over host memory. writable stays set once the guest could write there. None: still being filled, not yet protected."""
    __slots__ = ('start', 'end', 'host', 'writable', 'owner')

    def __init__(self, start, end, host, writable, owner):
        self.start, self.end, self.host, self.writable, self.owner = start, end, host, writable, owner


class Meter:
    """The producer Store.publish reads: snapshot() has the schema of arm64_task_metrics."""
    def __init__(self, machine, reader=read_pages, reclaimed=reclaimed_pages, clock=time.monotonic_ns):
        self.machine, self.reader, self.reclaimed, self.clock = machine, reader, reclaimed, clock
        self.segments, self.starts, self.kept = [], [], []
        self.kernel = self.image_pager = self.cache = self.cache_pager = self.store = None
        self.static = ()
        self.peaks = dict.fromkeys(PEAKS, 0)
        self.lost, self.failed, self.broken = {}, None, False
        self.files, self.pinned = [], []  # host [start, end): private file views; everything locked on touch
        self.unpinned, self.steal = False, reclaimed()
        self.pid, self.began, self.spent, self.due = os.getpid(), clock(), 0, 0
        self.measurements = 0

    # ---- loss of evidence. Neither ever changes what the guest's own call does.
    def note(self, **fields):
        if self.kernel is not None:
            try:
                self.kernel.record(dict(kind='task-metrics', **fields))
            except Exception:
                pass

    def lose(self, reason, keys=PEAKS):
        for key in keys:
            if key not in self.lost:
                self.lost[key] = reason
                self.note(action='peak unknown', metric=key, reason=reason)

    def fail(self, reason):
        if self.failed is None:
            self.failed = reason
            self.note(action='measurement stopped', reason=reason)

    def guarded(self, call, *args):
        if self.failed is None:
            try:
                return call(*args)
            except Exception as error:
                self.fail(f'{type(error).__name__}: {error}')

    # ---- which host memory is behind which guest address
    def _cut(self, at):
        index = bisect_right(self.starts, at) - 1
        if index >= 0 and self.segments[index].start < at < self.segments[index].end:
            left = self.segments[index]
            right = Segment(at, left.end, left.host + at - left.start, left.writable, left.owner)
            left.end = at
            self.segments.insert(index + 1, right)
            self.starts.insert(index + 1, at)

    def _span(self, start, end):
        self._cut(start)
        self._cut(end)
        return bisect_left(self.starts, start), bisect_left(self.starts, end)

    def _book(self, change, owner=None):
        """Bookkeeping goes on after a failed measurement, since segments keep the guest's memory alive. If it fails itself, all is kept."""
        if not self.broken:
            try:
                return change()
            except Exception as error:
                self.broken = True
                self.kept.extend(segment.owner for segment in self.segments if segment.owner is not None)
                self.fail(f'bookkeeping: {type(error).__name__}: {error}')
        if owner is not None:
            self.kept.append(owner)

    def mapped(self, address, size, host, writable, owner=None):
        def change():
            index = bisect_left(self.starts, address)
            self.segments.insert(index, Segment(address, address + size, host, writable, owner))
            self.starts.insert(index, address)
        self._book(change, owner)

    def unmapped(self, address, size):
        def change():
            first, last = self._span(address, address + size)
            del self.segments[first:last], self.starts[first:last]
        self._book(change)

    def protected(self, address, size, protection):
        def change():
            first, last = self._span(address, address + size)
            for segment in self.segments[first:last]:
                segment.writable = bool(segment.writable or protection & 2)
        self._book(change)

    def _over(self, start, end):
        index = max(0, bisect_right(self.starts, start) - 1)
        while index < len(self.segments) and self.segments[index].start < end:
            segment = self.segments[index]
            low, high = max(start, segment.start), min(end, segment.end)
            if low < high:
                yield segment, segment.host + low - segment.start, segment.host + high - segment.start
            index += 1

    # ---- what the guest calls its memory
    def _ranges(self, first, last):
        kernel = self.kernel
        for base, span in kernel.allocations.overlapping(first, last):
            host = kernel.hosts.get(base)
            shared = host is not None and getattr(host[0], 'shared_fd', None) is not None
            yield base, base + span, SHARED if shared else MEMORY
        for start, end, kind in self.static:
            yield start, end, kind
        for piece in self.image_pager.ranges if self.image_pager is not None else ():
            yield piece.start, piece.start + piece.span, TEXT
        for mapping in self.cache.mappings if self.cache is not None else ():
            yield mapping.address, mapping.address + mapping.size, CACHE

    def _host_intervals(self, first=0, last=TAGGED):
        """Disjoint (host start, host end, rule), so a page two guest mappings show is counted once."""
        found = []
        for start, end, kind in self._ranges(first, last):
            for segment, low, high in self._over(max(start, first), min(end, last)):
                if kind == CACHE and not segment.writable:
                    continue
                found.append((low, MEMORY if kind == TEXT and segment.writable is not False else kind, high))
        found.sort()
        merged, reached = [], 0
        for low, rule, high in found:
            low = max(low, reached)
            if low >= high:
                continue
            if merged and merged[-1][1] == low and merged[-1][2] == rule:
                merged[-1][1] = high
            else:
                merged.append([low, high, rule])
            reached = high
        return merged

    def _sizes(self, intervals):
        # HostRegion.ensure_shared_fd fills a shared object from end to end, so all its pages exist, mapped here yet or not.
        internal = sum(high - low for low, high, rule in intervals if rule == SHARED) // UNIT
        external = 0
        intervals = [row for row in intervals if row[2] != SHARED]
        for (_, _, rule), (anonymous, file) in zip(intervals, self.reader([row[:2] for row in intervals])):
            if rule == TEXT:
                external += anonymous + file
            else:
                internal += anonymous
                if rule == MEMORY:
                    external += file
        return dict(resident_size=(internal + external) * UNIT, internal=internal * UNIT, external=external * UNIT)

    def measure(self):
        if os.getpid() != self.pid:  # A forked child's ledgers start at what it inherited.
            self.pid, self.peaks = os.getpid(), dict.fromkeys(PEAKS, 0)
            self.unpinned = self.unpinned or bool(self.pinned)  # Memory locks are not inherited.
        steal = self.reclaimed()
        intervals = self._host_intervals()
        sizes = self._sizes(intervals)
        if self.files and any(rule == SHARED and low < b and a < high for low, high, rule in intervals for a, b in self.files):
            self.lose('a private file mapping became shared memory', ('external',))
        if self.unpinned and (steal is None or steal != self.steal):
            self.lose('the host reclaimed memory while guest file pages were not locked')
        self.steal = steal
        for key in PEAKS:
            self.peaks[key] = max(self.peaks[key], sizes[key])
        self.measurements += 1
        return sizes

    # ---- called just before the kernel takes guest pages away
    def departing(self):
        if self.kernel is None or len(self.lost) == len(PEAKS):
            return
        began = self.clock()
        self.measure()
        self.spent += self.clock() - began
        if self.spent > ALLOWANCE + (self.clock() - self.began) // 10:
            self.lose('measuring before each release took too much time')

    def leaving(self, address, size):
        if address >= TAGGED or len(self.lost) == len(PEAKS):
            return
        if self.kernel is None:
            if any(map(sum, self.reader([(low, high) for _, low, high in self._over(address, address + size)]))):
                self.lose('guest memory was released before the kernel was attached')
            return
        intervals = self._host_intervals(address, address + size)
        if intervals and self._sizes(intervals)['resident_size']:
            self.departing()

    def opening(self, address, size):
        """Just before [address, size) becomes writable: text turns internal, and private file pages may be copied at any moment after."""
        if self.kernel is None or address >= TAGGED:
            return
        turning = [(low, high) for segment, low, high in self._over(address, address + size) if segment.writable is False]
        if not turning:
            return
        if any(low < b and a < high for low, high in turning for a, b in self.files):
            self.lose('a private file mapping became writable, and its copies are not events', ('external',))
        if any(rule == TEXT for _, _, rule in self._host_intervals(address, address + size)):
            self.leaving(address, size)

    # ---- file pages the host could otherwise reclaim on its own
    def pin(self, host, size):
        if self.failed is not None:
            return
        if not hasattr(_libc(), 'mlock2') or _libc().mlock2(host, size, 1):  # MLOCK_ONFAULT: nothing is read in early
            self.unpinned = True
        else:
            self.pinned.append((host, host + size))

    def file_view(self, host, size, shared):
        size = (size + UNIT - 1) & ~(UNIT - 1)
        if not shared:
            self.files.append((host, host + size))
        self.pin(host, size)

    def unpin(self, address, size):
        """Before an unmap, also after a failure: Linux refuses MADV_DONTNEED on locked pages, and HostRegion.free uses it."""
        if not self.pinned or address >= TAGGED:  # A tagged view goes just before, or without, the memory itself.
            return
        try:
            if not self.broken:
                return self._unpin(address, size)
        except Exception as error:
            self.fail(f'unlocking: {type(error).__name__}: {error}')
        for low, high in self.pinned:
            _libc().munlock(low, high - low)
        self.pinned, self.unpinned = [], True

    def _unpin(self, address, size):
        for segment, low, high in list(self._over(address, address + size)):
            shift = segment.host - segment.start
            for name in ('pinned', 'files'):
                rows = []
                for a, b in getattr(self, name):
                    if a < high and low < b:
                        if name == 'pinned':
                            _libc().munlock(max(a, low), min(b, high) - max(a, low))
                        rows += [piece for piece in ((a, low), (high, b)) if piece[0] < piece[1]]
                        if name == 'pinned' and any(s.host < high and low < s.host + s.end - s.start and s.host - s.start != shift
                                                    for s in self.segments):
                            self.unpinned = True  # Another guest mapping still shows these pages, now unlocked.
                    else:
                        rows.append((a, b))
                setattr(self, name, rows)

    # ---- the sample
    def _virtual(self):
        """Guest bytes and entries: allocations split by protection, image segments, the stack, and the shared cache as one region."""
        size = count = index = 0
        regions = self.machine.mem_regions()
        regions = regions if type(regions) is list else sorted(regions)
        allocations = self.kernel.allocations
        for base in allocations.bases:
            end = base + allocations[base]
            size += end - base
            while index < len(regions) and regions[index][1] < base:
                index += 1
            at, previous, j = base, None, index
            while j < len(regions) and regions[j][0] < end:
                low, high, protection = regions[j]
                if max(low, base) > at:  # Address space this kernel keeps without backing: an entry of its own.
                    count, previous = count + 1, None
                if protection != previous:
                    count, previous = count + 1, protection
                at, j = min(high + 1, end), j + 1
            count += at < end
            index = max(index, j - 1)
        pieces = [(start, end) for start, end, _ in self.static]
        if self.image_pager is not None:
            pieces += [(piece.start, piece.start + piece.span) for piece in self.image_pager.ranges]
        if self.cache is not None and self.cache.mappings:
            region = [(min(m.address for m in self.cache.mappings), max(m.address + m.size for m in self.cache.mappings))]
            for a, b in getattr(self.cache_pager, 'detached', ()):  # Replaced by allocations, counted above.
                region = [part for low, high in region for part in ((low, min(high, a)), (max(low, b), high)) if part[0] < part[1]]
            pieces += region
        return size + sum(end - start for start, end in pieces), count + len(pieces)

    def _volatile(self):
        virtual = resident = 0
        for base, (span, state) in self.kernel.__dict__.get('purgable', {}).items():
            if state != 1:
                continue
            for start, length in self.kernel.allocations.overlapping(base, base + span):
                low, high = max(base, start), min(base + span, start + length)
                virtual += high - low
                resident += self._sizes(self._host_intervals(low, high))['internal']
        return virtual, resident

    def snapshot(self):
        if self.kernel is None or self.failed is not None:
            raise ValueError(self.failed or 'not attached')
        try:
            sample = dict.fromkeys(FIELDS)
            sizes = self.measure()
            sample.update(sizes, page_size=PAGE, device=0, device_peak=0)
            sample.update({key + '_peak': None if key in self.lost else self.peaks[key] for key in PEAKS})
            sample['virtual_size'], sample['region_count'] = self._virtual()
            virtual, resident = self._volatile()
            sample.update(zip(VOLATILE, (resident, resident, virtual)))
            sample.update(dict.fromkeys(('reusable', 'reusable_peak', 'compressed', 'compressed_peak', 'compressed_lifetime'), 0))
            sample['phys_footprint'] = sizes['internal'] - resident
            return validate(sample)
        except Exception as error:
            self.fail(f'{type(error).__name__}: {error}')
            raise ValueError(self.failed) from error

    def tick(self):
        """At kernel entry and while idle, never inside a map or fault callback. One comparison unless a sample is due."""
        now = self.clock()
        if getattr(self, 'task_cpu', None) is not None:
            self.task_cpu.tick(now)
        if now < self.due or self.failed is not None:
            return
        self.store.publish(self)
        after = self.clock()
        self.due = after + max(INTERVAL, min(SLOWEST, 8 * (after - now)))


def install(machine):
    """Before the first guest mapping. None where guest memory is not in this process or pages are not 4 KiB."""
    if (hasattr(machine, 'mem_map_private_file') or getattr(machine, 'macrun_shared_backend', False)
            or os.environ.get('LUMENWING_SHARED_MEMORY_PROVIDERS') == '1' or os.sysconf('SC_PAGE_SIZE') != UNIT):
        return None
    meter = Meter(machine)
    engine_map, engine_map_ptr = machine.mem_map, machine.mem_map_ptr
    engine_unmap, engine_protect = machine.mem_unmap, machine.mem_protect

    def mem_map(address, size, perms=7):
        owner = None
        if size > 0 and not (address | size) % UNIT:
            try:
                owner = Owned(size)
            except OSError as error:
                meter.fail(str(error))
        if owner is None:  # Invalid requests fail in the engine, as they did.
            result = engine_map(address, size, perms)
            meter.fail('a guest mapping has no known host memory')
            return result
        result = engine_map_ptr(address, size, perms, owner.address)
        # Callers fill this memory first and protect it after, so these permissions do not yet say what the guest may write.
        meter.mapped(address, size, owner.address, None, owner)
        return result

    def mem_map_ptr(address, size, perms, pointer, *rest, **named):
        result = engine_map_ptr(address, size, perms, pointer, *rest, **named)
        if type(pointer) is int:
            meter.mapped(address, size, pointer, bool(perms & 2))
        else:
            meter.fail('a guest mapping has no known host memory')
        return result

    def mem_unmap(address, size, *rest, **named):
        meter.guarded(meter.leaving, address, size)
        meter.unpin(address, size)
        result = engine_unmap(address, size, *rest, **named)
        meter.unmapped(address, size)
        return result

    def mem_protect(address, size, perms=7, *rest, **named):
        if perms & 2:
            meter.guarded(meter.opening, address, size)
        result = engine_protect(address, size, perms, *rest, **named)
        meter.protected(address, size, perms)
        return result

    machine.mem_map, machine.mem_map_ptr, machine.mem_unmap, machine.mem_protect = mem_map, mem_map_ptr, mem_unmap, mem_protect
    return meter


def attach(kernel, meter, image_pager=None, cache=None, cache_pager=None, images=(), memory=()):
    """After register_task. Every task can read samples; only one with a meter publishes its own."""
    from arm64_task_metrics_store import Store
    store = kernel.task_metrics_store = Store(kernel)
    store.own = store.bind(kernel.guest_pid)
    if os.environ.get('LUMENWING_TASK_CPU') == '1':
        import arm64_task_cpu
        arm64_task_cpu.attach(kernel, meter)
    if meter is None:
        return
    meter.image_pager, meter.cache, meter.cache_pager, meter.store = image_pager, cache, cache_pager, store
    meter.static = tuple((start, end, TEXT) for start, end in images) + tuple((start, end, MEMORY) for start, end in memory)
    meter.kernel = kernel
    if os.environ.get('LUMENWING_SEGMENT_MAP') == '1':
        meter.unpinned = True
        meter.lose('writable image segments are private file views, and their copies are not events', ('external',))
    for key, reason in meter.lost.items():
        meter.note(action='peak unknown', metric=key, reason=reason)
    if meter.failed is not None:
        meter.note(action='measurement stopped', reason=meter.failed)
    kernel.task_meter = meter
    meter.guarded(meter.tick)


def bind(kernel, name, pid):
    """When the kernel hands out a task or task_name right, never when it is used: pin the process it names."""
    store = kernel.__dict__.get('task_metrics_store')
    if store is not None and name in kernel.ports and 'metrics_binding' not in kernel.ports[name]:
        kernel.ports[name]['metrics_binding'] = store.bind(pid)


def answer(kernel, port, name, message, body):
    """The task_info reply, or None to leave the request to the existing code."""
    store = kernel.__dict__.get('task_metrics_store')
    if store is None or message != 3405 or port['kind'] not in ('task', 'task_name'):
        return None
    from arm64_task_metrics_rpc import try_task_info
    if name == kernel.SELF:
        port = dict(port, pid=kernel.guest_pid, metrics_binding=store.own)
    if kernel.__dict__.get('task_cpu_store') is not None:
        import arm64_task_cpu
        result = arm64_task_cpu.answer(kernel, port, body)
        if result is not None:
            return result
    return try_task_info(kernel, port, message, body)
