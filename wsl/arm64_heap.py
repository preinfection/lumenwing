"""Bounded, reusable guest heap for the diagnostic ARM64 Darwin bridge.

This is a small segregated-fit allocator over one contiguous guest address
range. It is NOT Darwin's libmalloc: there are no zones, no malloc_zone_*
APIs, no introspection/enumeration, no per-thread magazines, no page-aligned
"large" allocations and no MallocStackLogging. It exists so guest code can
repeatedly allocate and free without exhausting the bridge's data mapping.

Layout of the heap range [top - limit, top), owned by GuestHeap::

    owner's permanent data -> | ... free for either side ... | large arena | small arena |
                              ^ permanent top        floor ^   (grows down)  (top - small_region .. top)

- Metadata lives on the host, never in guest memory, so a guest overrun cannot
  corrupt the bookkeeping (it can still corrupt neighbouring data, exactly as
  on a real system).
- Blocks are QUANTUM (16) byte multiples aligned to at least 16 bytes, matching
  the minimum alignment and malloc_size granularity of Darwin's tiny
  allocator on arm64. A zero-byte request occupies one quantum.
- Requests whose block is at most SMALL_MAX bytes are served from a reserved
  small arena at the top; larger ones (and small ones once that arena is full)
  come from the large arena below it. Segregation keeps long-lived small
  objects from pinning the space that large transient buffers recycle.
- Each arena grows downward. Free space is kept address-ordered and fully
  coalesced. Allocation takes the highest-addressed hole that fits and carves
  from its high end. Space freed at an arena's floor is returned immediately,
  so the large arena's floor always equals its lowest live block and the owner
  may reuse everything below it.
- free()/realloc() of anything that is not the start of a live block raises
  HeapError (a ValueError) describing a double free, an interior pointer or a
  foreign pointer. Darwin aborts in these cases; the emulator reports them as a
  blocked execution instead, without changing heap state.
"""
import bisect

QUANTUM=16
ENOMEM=12
EINVAL=22

class HeapError(ValueError):
    """Invalid use of the guest heap (bad/double/interior free or realloc)."""

class Block:
    __slots__=('size','requested','api','type_id')
    def __init__(self,size,requested,api,type_id):
        self.size=size; self.requested=requested; self.api=api; self.type_id=type_id

def block_size(size):
    """Rounded block size for a request, or None when it cannot exist."""
    if size<0 or size>(1<<64)-1-QUANTUM: return None
    return max(QUANTUM,(size+QUANTUM-1)&~(QUANTUM-1))

class Arena:
    """Coalescing free-list arena growing down from ``top`` toward a bound."""
    def __init__(self,name,top,limit,lower_bound):
        self.name=name; self.top=top; self.limit=limit; self.lower_bound=lower_bound
        self.floor=top; self.live={}; self.free_starts=[]; self.free_sizes={}; self.live_bytes=0; self.reclaimed=0
    def lowest(self):
        return max(self.top-self.limit,(self.lower_bound()+QUANTUM-1)&~(QUANTUM-1))
    def remove_free(self,start):
        index=bisect.bisect_left(self.free_starts,start); del self.free_starts[index]; return self.free_sizes.pop(start)
    def insert_free(self,start,size):
        """Insert, coalescing with neighbours and reclaiming at the floor."""
        index=bisect.bisect_left(self.free_starts,start)
        if index<len(self.free_starts) and self.free_starts[index]==start+size:
            size+=self.free_sizes.pop(start+size); del self.free_starts[index]
        if index>0:
            previous=self.free_starts[index-1]
            if previous+self.free_sizes[previous]==start:
                start=previous; size+=self.free_sizes.pop(previous); del self.free_starts[index-1]; index-=1
        if start==self.floor:
            self.floor+=size; self.reclaimed+=size; return
        self.free_starts.insert(index,start); self.free_sizes[start]=size
    def carve(self,span,alignment):
        """Reserve ``span`` bytes at ``alignment``; returns the address or None."""
        mask=~(alignment-1)
        for index in range(len(self.free_starts)-1,-1,-1):
            start=self.free_starts[index]; size=self.free_sizes[start]
            if size<span: continue
            pointer=(start+size-span)&mask
            if pointer<start: continue
            del self.free_starts[index]; del self.free_sizes[start]
            if pointer+span<start+size: # Alignment slack above the block; its upper neighbour is live.
                self.free_starts.insert(index,pointer+span); self.free_sizes[pointer+span]=start+size-pointer-span
            if pointer>start:
                self.free_starts.insert(index,start); self.free_sizes[start]=pointer-start
            return pointer
        pointer=(self.floor-span)&mask
        if pointer<self.lowest(): return None
        floor=self.floor; self.floor=pointer
        if pointer+span<floor: self.insert_free(pointer+span,floor-pointer-span)
        return pointer
    def grow_in_place(self,pointer,block,span):
        """Resize a live block without moving it; returns False if impossible."""
        if span<=block.size:
            if span<block.size: self.insert_free(pointer+span,block.size-span)
            self.live_bytes-=block.size-span; block.size=span; return True
        end=pointer+block.size; need=span-block.size
        if self.free_sizes.get(end,0)<need: return False
        available=self.remove_free(end)
        if available>need: self.insert_free(end+need,available-need)
        self.live_bytes+=need; block.size=span; return True
    def check(self):
        spans=sorted([(s,b.size,'live') for s,b in self.live.items()]+[(s,self.free_sizes[s],'free') for s in self.free_starts])
        position=self.floor
        for index,(start,size,kind) in enumerate(spans):
            assert start==position, f'{self.name} arena gap/overlap at {position:#x} (next block {start:#x})'
            assert start%QUANTUM==0 and size%QUANTUM==0 and size>0, f'misaligned {self.name} arena block'
            if kind=='free':
                assert index>0, f'free block at {self.name} arena floor was not reclaimed'
                assert spans[index-1][2]=='live', f'adjacent {self.name} free blocks were not coalesced'
            position=start+size
        assert position==self.top, f'{self.name} arena blocks do not reach its top'
        assert self.free_starts==sorted(self.free_sizes), f'{self.name} free index out of order'
        assert self.live_bytes==sum(b.size for b in self.live.values()), f'{self.name} live byte count drifted'
        assert self.top-self.floor<=self.limit, f'{self.name} arena exceeded its capacity'

class GuestHeap:
    """Owner-facing heap: routes size classes and keeps ownership records."""
    RECENT_FREES=4096
    SMALL_MAX=1024
    def __init__(self,machine,top,limit,lower_bound,small_region=None,max_live=262144):
        small_region=limit//8 if small_region is None else small_region
        if top%QUANTUM or limit%QUANTUM or small_region%QUANTUM or not 0<small_region<limit:
            raise ValueError('Guest heap bounds must be quantum aligned with a small region inside the limit')
        self.machine=machine; self.top=top; self.limit=limit; self.max_live=max_live
        self.small=Arena('small',top,small_region,lambda:top-small_region)
        self.large=Arena('large',top-small_region,limit-small_region,lower_bound)
        self.recent_frees={}
        self.counters=dict(allocations=0,frees=0,reallocations=0,inPlaceResizes=0,failures=0,
            allocatedBytes=0,peakLiveBytes=0,peakHeapBytes=0)
    block_size=staticmethod(block_size)
    @property
    def floor(self):
        """Lowest address the heap may currently be using; the owner stays below it."""
        return self.large.floor
    def arena_of(self,pointer):
        if pointer in self.small.live: return self.small
        if pointer in self.large.live: return self.large
        return None
    def blocks(self):
        yield from self.small.live.items(); yield from self.large.live.items()
    @property
    def live_bytes(self): return self.small.live_bytes+self.large.live_bytes
    def size_of(self,pointer):
        arena=self.arena_of(pointer)
        return 0 if arena is None else arena.live[pointer].size
    def describe(self,pointer):
        """Classify a pointer for diagnostics without mutating state."""
        if self.arena_of(pointer) is not None: return 'live allocation'
        for start,block in self.blocks(): # Diagnostic path only.
            if start<=pointer<start+block.size:
                return f'interior pointer {pointer-start:+#x} into live allocation {start:#x} (size {block.size})'
        if pointer in self.recent_frees: return f'{pointer:#x} was already released by {self.recent_frees[pointer]} (double free or use after free)'
        if self.floor<=pointer<self.top: return f'{pointer:#x} is free guest heap space, not an allocation'
        if self.top-self.limit<=pointer<self.top: return f'{pointer:#x} lies in the heap reservation but below the heap floor (never allocated)'
        return f'{pointer:#x} is outside the guest heap'
    def require_live(self,pointer,operation):
        arena=self.arena_of(pointer)
        if arena is None: raise HeapError(f'Invalid/double guest {operation}: {self.describe(pointer)}')
        return arena,arena.live[pointer]
    def stats(self):
        free_bytes=sum(self.small.free_sizes.values())+sum(self.large.free_sizes.values())
        return dict(self.counters,liveAllocations=len(self.small.live)+len(self.large.live),liveBytes=self.live_bytes,
            heapBytes=(self.small.top-self.small.floor)+(self.large.top-self.large.floor),
            smallArenaBytes=self.small.top-self.small.floor,largeArenaBytes=self.large.top-self.large.floor,
            freeBlocks=len(self.small.free_starts)+len(self.large.free_starts),freeBytes=free_bytes,capacityBytes=self.limit,
            smallRegionBytes=self.small.limit,reclaimedBytes=self.small.reclaimed+self.large.reclaimed,floor=hex(self.floor),top=hex(self.top))
    def check(self):
        """Verify the allocator invariants; raises AssertionError on corruption."""
        self.small.check(); self.large.check()
        assert not set(self.small.live)&set(self.large.live), 'block owned by two arenas'
        assert self.floor>=self.large.lowest() or not self.large.live, 'heap floor crossed the owner boundary'
    def _account(self,span):
        self.counters['allocatedBytes']+=span
        self.counters['peakLiveBytes']=max(self.counters['peakLiveBytes'],self.live_bytes)
        self.counters['peakHeapBytes']=max(self.counters['peakHeapBytes'],(self.small.top-self.small.floor)+(self.large.top-self.large.floor))
    def allocate(self,size,api,type_id=None,zero=False,alignment=QUANTUM):
        """Return a block of at least ``size`` bytes aligned to ``alignment`` (a
        power of two, at least 16), or 0 when the bounded heap cannot hold it."""
        if alignment<QUANTUM or alignment&(alignment-1): raise ValueError('Guest heap alignment must be a power of two >= 16')
        span=block_size(size)
        if span is None or span>self.limit or alignment>self.limit or len(self.small.live)+len(self.large.live)>=self.max_live:
            self.counters['failures']+=1; return 0
        arena=pointer=None
        for candidate in ((self.small,self.large) if span<=self.SMALL_MAX else (self.large,)):
            pointer=candidate.carve(span,alignment)
            if pointer is not None: arena=candidate; break
        if arena is None: self.counters['failures']+=1; return 0
        if zero: self.machine.mem_write(pointer,bytes(span))
        arena.live[pointer]=Block(span,size,api,type_id); arena.live_bytes+=span; self.recent_frees.pop(pointer,None)
        self.counters['allocations']+=1; self._account(span)
        return pointer
    def release(self,pointer,api='free'):
        arena,block=self.require_live(pointer,'free')
        del arena.live[pointer]; arena.live_bytes-=block.size; self.counters['frees']+=1
        if len(self.recent_frees)>=self.RECENT_FREES: self.recent_frees.pop(next(iter(self.recent_frees)))
        self.recent_frees[pointer]=api
        arena.insert_free(pointer,block.size)
        return block.size
    def resize(self,pointer,size,api,type_id=None):
        """realloc core for a live non-NULL pointer and nonzero size.

        Returns the (possibly moved) pointer, or 0 with the original block and
        its contents untouched when the request cannot be satisfied.
        """
        arena,block=self.require_live(pointer,'realloc')
        span=block_size(size)
        if span is None or span>self.limit: self.counters['failures']+=1; return 0
        self.counters['reallocations']+=1
        # A small block outgrowing its class moves to the large arena rather
        # than consuming the small region with a large object.
        grown=max(0,span-block.size)
        if (arena is self.large or span<=self.SMALL_MAX) and arena.grow_in_place(pointer,block,span):
            block.requested=size; block.api=api
            if type_id is not None: block.type_id=type_id
            self.counters['inPlaceResizes']+=1; self._account(grown)
            return pointer
        moved=self.allocate(size,api,block.type_id if type_id is None else type_id)
        if not moved: return 0
        self.counters['allocations']-=1 # Counted as one reallocation, not a new allocation.
        self.machine.mem_write(moved,bytes(self.machine.mem_read(pointer,min(block.size,span))))
        self.release(pointer,api); self.counters['frees']-=1
        return moved
