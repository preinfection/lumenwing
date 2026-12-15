"""Bounded, opt-in verification of inherited JIT pages before native entry.

Demand paging otherwise maps these pages after the backend has safely discarded
their unverified translations. This maps existing cache bytes, using the normal
decoder, permissions and memory budget; it never executes guest initializers.
"""
import ctypes
import os
import time
from itertools import groupby
from operator import itemgetter


def prewarm(machine, pager, limit=16 << 20):
    if os.environ.get('LUMENWING_DYNARMIC_KEEP_PREWARM') != '1': return None
    if os.environ.get('LUMENWING_DYNARMIC_KEEP') != '1':
        raise ValueError('Translation prewarm requires LUMENWING_DYNARMIC_KEEP=1')
    from unicorn.unicorn_py3.unicorn import uclib
    try: query = uclib.uc_macrun_keep_pages
    except AttributeError as error:
        raise ValueError('Selected CPU backend does not support verified translation prewarm') from error
    query.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64), ctypes.c_uint64]
    query.restype = ctypes.c_uint64
    count = query(machine._uch, None, 0)
    if count > 65536: raise ValueError('Inherited translation page inventory exceeds its bound')
    pages = (ctypes.c_uint64 * count)()
    if query(machine._uch, pages, count) != count:
        raise ValueError('Inherited translations changed outside guest execution')
    started = time.perf_counter(); before = pager.budget.used; attempted = 0
    dense = os.environ.get('LUMENWING_PREWARM_POLICY') == 'dense'
    plan = dense_plan if dense else _inventory_order
    for address, span in plan(pages, pager):
        used = pager.budget.used
        if used - before + span > limit or used + span > pager.budget.limit:
            continue
        pager.ensure(address, 1)
        attempted += 1
    return dict(inherited_pages=count,requested_groups=attempted,
                mapped_bytes=pager.budget.used-before,limit_bytes=limit,
                seconds=time.perf_counter()-started)


def _inventory_order(pages, pager):
    groups = set()
    for address in pages:
        try: mapping = pager.cache.mapping(address)
        except ValueError: continue  # Previous image can use another cache.
        if not mapping.protection & 4: continue
        unit = mapping.slide.page_size if mapping.slide else 4096
        chunk = pager.map_chunk if mapping.size >= 65536 else unit
        first = ((address-mapping.address)//chunk)*chunk
        key = (mapping.address,first)
        if key in groups: continue
        groups.add(key)
        span = min(chunk,mapping.size-first)
        yield address, span


def _dense_candidates(pages, pager):
    """Yield (fault interval, inventory address) in ascending address order."""
    resident = getattr(pager, 'pages', ())
    whole = getattr(pager, 'whole_views', ())
    # Sweep even overlapping, unordered detachments once. The largest end
    # seen and the next start bound the live interval around each address.
    cuts = iter(sorted(getattr(pager, 'detached', ())))
    cut = next(cuts, None)
    left = 0
    previous = None
    for address in sorted(pages):
        if address == previous:
            continue
        previous = address
        while cut is not None and cut[0] <= address:
            left = max(left, cut[1])
            cut = next(cuts, None)
        if address < left:
            continue
        try:
            mapping = pager.cache.mapping(address)
        except ValueError:
            continue  # A previous image may have used a different cache.
        offset = address - mapping.address
        if not (0 <= offset < mapping.size and mapping.protection & 4):
            continue
        if whole and not mapping.slide:
            continue

        unit = mapping.slide.page_size if mapping.slide else 4096
        page = offset // unit * unit
        if mapping.address + page in resident:
            continue
        chunk = getattr(pager, 'map_chunk', 65536) if mapping.size >= 65536 else unit
        first = page // chunk * chunk
        start = max(mapping.address + first, left)
        mapping_end = mapping.address + mapping.size
        end = min(mapping.address + first + chunk, mapping_end)
        if cut is not None:
            end = min(end, cut[0])
        # A cut through a decoder page can leave a partial slide unit.
        # Leave these fragments to demand paging.
        if (start - mapping.address) % unit:
            continue
        if end != mapping_end and (end - mapping.address) % unit:
            continue
        yield (start, end), address


def dense_plan(pages, pager):
    """Rank (address, charge) pairs without mapping or reserving memory.

    Distinct inherited addresses can share one slide page. A fault charges
    the full clipped span, so never discount resident bytes from its cost.
    Prefer more hits at equal density, then the lowest inventory address.
    """
    ranked = []
    for (start, end), members in groupby(_dense_candidates(pages, pager), itemgetter(0)):
        _, address = next(members)
        hits = 1 + sum(1 for _ in members)
        span = end - start
        ranked.append((-hits / span, -hits, address, span))
    ranked.sort()
    for _, _, address, span in ranked:
        yield address, span
