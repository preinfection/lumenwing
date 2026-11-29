# Unicorn ARM64 Post–Fast-Memory Performance Report (November 2026)

- **Date:** 2026-11-17
- **Branch:** `perf/unicorn-vm-churn-2026-11` (prototyped over `master`)
- **Modified runtime files:** `wsl/arm64_mach.py`, `wsl/arm64-experiment.py`
- **Benchmark harness:** `wsl/bench_vm_churn.py`
- **Scope note:** No UI or WindowServer files (`arm64_windowserver.py`, `arm64_window_input.py`, `arm64_ca_*.py`) and no binaries under `/root/macrun-tools` were modified.

---

## 1. Existing Profile Summary (`/root/macrun-prof`)

`/root/macrun-prof` contains four `py-spy` folded-stack flamegraph captures documenting the November 9–10 optimization pass:

1. `prof.raw` (Nov 9 22:28, 12,540 samples @ 200 Hz) — `py-spy --native` (C + Python frames) on `bezel-probe.py` with `LUMENWING_FAST_MEMORY=1`, recorded **before** the patched `unicorn-fast/libunicorn.so.2` (`exec.c` `find_ram_offset` + `memory.c` `flatview_insert` binary search / tail insert) was built at 23:35.
2. `spy-toggles.raw` (Nov 9 23:18, 798 samples) — Python-frame `py-spy` on live run `r80` **before** `unicorn-fast`, where `Uc.mem_map_ptr` alone consumed **41.48%** (331/798) of samples.
3. `map.raw` (Nov 9 23:34, 16,617 samples) — `py-spy --native` on `mapbench2.py` isolating `flatview_insert` `memmove` in `libc.so.6` (**80.38%** across `0x7205de598ea0..0x7205de598eda`) and `phys_page_set_level` (**5.74%**).
4. **`spy-r81.raw` (Nov 9 23:51, 555 samples)** — Python-frame `py-spy` on live run `r81` **after** both `LUMENWING_FAST_MEMORY=1` and `/root/macrun-tools/unicorn-fast/libunicorn.so.2` landed (`Uc.mem_map_ptr` dropped from 41.48% to 1.08%).

### Top-5 Hot Functions by Self-Time — Current Post-Patch Live Baseline (`spy-r81.raw`, 555 samples)

| Rank | Function (Location) | Self Samples | % Total | Notes |
|---:|---|---:|---:|---|
| 1 | `Uc.emu_start` (`unicorn/unicorn_py3/unicorn.py:763`) | 192 | 34.59% | Guest ARM64 TCG execution inside `libunicorn.so.2` (sampled without `--native`). |
| 2 | `Path.stat` (`pathlib.py:842`) | 88 | 15.86% | UI input/watch file polling (`arm64_window_input.poll_input`); UI surface owned by Antigravity #1. |
| 3 | `exists` (`<frozen genericpath>:19`) | 40 | 7.21% | UI input-trace file polling (`arm64_window_input.poll_input_trace`); UI surface owned by Antigravity #1. |
| 4 | **`MachVM.bsd_munmap` (`wsl/arm64_mach.py:1008-1009`)** | **35** | **6.31%** | **`O(R * A)` nested loop scanning all mapped regions × all kernel allocations on every `munmap(2)`.** |
| 5 | **`UcTupledStruct.value` + `<genexpr>` (`unicorn.py:32`)** | **29** | **5.23%** | **16 in `value` + 13 in `<genexpr>`, called via `cache_mem_regions -> Uc.mem_regions` rebuilding all `R` ctypes structs after every map/unmap/protect.** |

*(Immediately following in `spy-r81.raw`: `Runner.run` at 2.70%, `Path._scandir` at 2.34%, `_WildcardSelector._select_from` at 2.16%, and `MachVM.tagged_views` at 1.08%.)*

### Top-5 Hot Functions by Self-Time — Native C + Python Cold-Start Capture (`prof.raw`, 12,540 samples)

`prof.raw` spans 10,364 main-thread samples and 2,176 background `Runner.watchdog` thread samples:

| Rank | Function (Location) — Function-Grouped | Self Samples | % All (% Main) | Exact-Leaf Top Entry & Status |
|---:|---|---:|---:|---|
| 1 | `clock_nanosleep` (`libc.so.6`) | 2,095 | 16.71% (0.00%) | Background `Runner.watchdog` sleep (`arm64_runner.py:57`), off CPU. |
| 2 | `qemu_ram_alloc_from_ptr_aarch64` (`libunicorn.so.2`) | 883 | 7.04% (8.52%) | `find_ram_offset` `O(B^2)` gap scan — **already fixed** in `unicorn-fast` (`exec.c`). |
| 3 | `Cache.page` (`wsl/dyld_cache.py:277-295`) | 766 | 6.11% (7.39%) | Pure-Python pointer-by-pointer slide-v5 loop on cold shared-cache page faults (`:287` = 196 / 1.56%). |
| 4 | `UcAArch64._select_reg_class` + `<genexpr>` (`arm64.py:102`) | 388 | 3.09% (3.74%) | 245 in `_select_reg_class` + 143 in `<genexpr>`; per-register ctypes class lookup on `reg_read`/`reg_write`. |
| 5 | `0x7346d6198c4d` (`libc.so.6` `memcpy` via `dyld_cache.view_at`) | 268 | 2.14% (2.59%) | Followed closely by `tlb_reset_dirty_by_vaddr_aarch64` (253 / 2.02%) and `aarch64_tr_translate_insn` (241 / 1.92%). |

---

## 2. Chosen Hot Path & Focused Benchmark Harness

### Why MachVM / Unicorn Memory-Mapping Churn

Once `unicorn-fast` eliminated C-side `flatview_insert` and `find_ram_offset` bottlenecks (`Uc.mem_map_ptr` fell from 41.48% in `spy-toggles.raw` to 1.08% in `spy-r81.raw`), **Python-side memory-mapping churn in `wsl/arm64_mach.py`** became the largest non-UI host bottleneck in steady-state execution (**12.61% of total live samples** across `MachVM.bsd_munmap` [6.31%], `UcTupledStruct.value` from `cache_mem_regions` [5.23%], and `MachVM.tagged_views` [1.08%], representing **38.3% of all non-UI host execution outside `Uc.emu_start`**).

Inspection of `wsl/arm64_mach.py` and `wsl/arm64-experiment.py` identified four compounding algorithmic costs when a guest holds `R` Unicorn regions and `A` kernel allocations (`R = 1,500–4,000` in AppKit/Xcode runs):

1. **Full `O(R)` ctypes region-list invalidation on every VM mutation (`cache_mem_regions`, `arm64_mach.py:5-19`):**
   Every `mem_map`, `mem_map_ptr`, `mem_unmap`, or `mem_protect` call cleared `cached[0] = None`. The very next `machine.mem_regions()` call (triggered on `writable_pointer`, `bsd_munmap`, `tagged_views`, or `available`) invoked `uc_mem_regions` in C (`g_malloc0` + copy of `R` structs) and converted all `R` entries via `UcTupledStruct.value`'s Python generator expression.
2. **Quadratic `O(R * A)` validation in `MachVM.bsd_munmap` (`arm64_mach.py:1005-1010`):**
   `bsd_munmap` sorted all `A` kernel allocations (`O(A log A)`), looped over **all `R` mapped regions** without skipping regions disjoint from `[address, end)`, and ran an inner loop over **all `A` allocations** for every region (~4.5M Python loop steps per `munmap` at `R = 3,000, A = 1,500`).
3. **`O(|tags| * R)` and `O(R)` / `O(A log A)` scans across VM traps (`arm64_mach.py`):**
   - `tagged_views` scanned all `R` regions per active TBI tag on every `unmap_owned` and `set_protection`.
   - `available` materialized `[(a, b+1) for a, b, p in self.machine.mem_regions()] + list(self.reserved()) + self.unbacked` on every `mach_vm_allocate` / `mach_vm_map`.
   - `bsd_mmap` ran `sorted(self.claimed())` on every non-fixed `mmap`, even when the bump pointer `self.next_address` was already free.
   - `unmap_owned`, `deallocate`, `protect`, `overwrite_anonymous`, and `madvise_zero` sorted all `A` allocations on every call.
4. **Uncached `reserved_vm()` list reconstruction (`arm64-experiment.py:216-219`):**
   Rebuilt `(start, end)` tuples for all `image_pager.ranges` and `cache.mappings` on every `self.reserved()` query.

### Benchmark Harness (`wsl/bench_vm_churn.py`)

`wsl/bench_vm_churn.py` compiles real freestanding ARM64 machine code (`clang-15`) executing `svc #0x80` Darwin syscalls inside Unicorn (`UC_HOOK_INTR`, `LUMENWING_FAST_MEMORY=1`, `LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast`). Each churn iteration executes 7 VM/copyout syscalls plus guest loads/stores on newly mapped pages with 2 active TBI tags (`0x01`, `0x02`):

1. `mmap(0, 32 KiB, RW, MAP_PRIVATE|MAP_ANON)` (`#197`) + guest stores to both 16 KiB pages
2. `mprotect(addr + 16 KiB, 16 KiB, R)` (`#74`, splits the region and updates TBI alias protections)
3. `getrlimit(RLIMIT_NOFILE, addr)` (`#194`, exercises `writable_pointer` -> `mem_regions()`)
4. `munmap(addr, 32 KiB)` (`#73`, exercises `bsd_munmap` + `unmap_owned` + `tagged_views`)
5. `mach_vm_allocate(TASK, &slot, 16 KiB, VM_FLAGS_ANYWHERE)` (`#-10`) + guest store
6. `mach_vm_protect(TASK, slot, 16 KiB, 0, R)` (`#-14`)
7. `mach_vm_deallocate(TASK, slot, 16 KiB)` (`#-12`)

It runs both:
- **Isolated in-emulation scaling (`R = 506, 1506, 3006`)** with strict post-run verification that `list(machine.mem_regions()) == sorted(machine.fresh_mem_regions())`.
- **End-to-end `arm64-experiment.py:run_image(..., native_runtime=True)`** against Apple's `dyld_shared_cache_arm64e` (1,500 live background allocations + 200 churn iterations = 3,029 total syscalls) with opt-in `LUMENWING_VM_PROFILE=1` telemetry.

Run command (in WSL):

```bash
LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast LUMENWING_FAST_MEMORY=1 \
    python3 wsl/bench_vm_churn.py --repeats 3 --iters 200 --scales 500 1500 3000
```

---

## 3. Before / After Measurements

All timings below are medians of 3 consecutive runs in WSL on the same machine (`LUMENWING_FAST_MEMORY=1`, `LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast`, 200 churn iterations = 1,400 steady-state VM syscalls per run):

### Isolated In-Emulation Syscall Churn

| Live Regions (`R`) | Kernel Allocs (`A`) | Baseline `master` Median (Runs) | Patched Median (Runs) | Latency / Syscall (Before -> After) | `fresh_mem_regions` Rebuilds | Speedup |
|---:|---:|---:|---:|---:|---:|---:|
| 506 | 250 | **2.2249 s** (`[2.2698, 2.2249, 2.2163]`) | **0.3008 s** (`[0.3225, 0.3008, 0.2727]`) | `1,589.2 µs` -> `214.9 µs` | `801` -> **`0`** | **7.40×** |
| 1,506 | 750 | **19.7250 s** (`[13.7186, 19.7250, 21.5162]`) | **0.5995 s** (`[0.5709, 0.6068, 0.5995]`) | `14,089.3 µs` -> `428.2 µs` | `801` -> **`0`** | **32.90×** |
| 3,006 | 1,500 | **67.1455 s** (`[67.1455, 65.8644, 76.6291]`) | **1.1036 s** (`[1.0652, 1.1036, 1.4540]`) | `47,961.1 µs` -> `788.3 µs` | `801` -> **`0`** | **60.84×** |

### End-to-End `arm64-experiment.py` (`run_image`, `native_runtime=True`, 1,500 bg allocs, 200 churn iters)

| Metric | Baseline (`master`) | Patched (`perf/unicorn-vm-churn-2026-11`) | Improvement |
|---|---:|---:|---:|
| **Median Wall-Clock Time** (incl. cold `dyld_shared_cache` + `libSystem` init) | **42.8098 s** (`[49.9935, 42.8098, 39.2694]`) | **6.0076 s** (`[7.4469, 6.0076, 4.6714]`) | **7.13× faster** (`-36.80 s`) |
| **`hostMicroseconds`** (Python syscall/MachVM shim execution across 3,029 syscalls) | **38,912,908 µs** (38.91 s) | **1,317,765 µs** (1.32 s) | **29.53× faster** (`-37.60 s`) |
| **`emulatedMicroseconds`** (Unicorn ARM64 guest execution) | 575,338 µs (0.58 s) | 708,189 µs (0.71 s) | Within normal run variance |
| **`fresh_mem_regions` ctypes rebuilds** (`vmChurnProfile.regionCache`) | ~2,900+ (every map/unmap/protect) | **1** (out of 5,883 queries & 2,962 updates) | **99.97% eliminated** |

### Correctness & Regression Verification

- `tests/arm64-fast-memory-test.py`: **16/16 passed** (`0.470 s`)
- `tests/arm64-memory-test.py`: **9/9 passed** (`0.399 s`)
- `tests/arm64-mach-test.py` (`test_cached_regions_match_a_fresh_scan_after_every_kind_of_change`, `test_writable_pointer_agrees_with_a_full_scan`, `test_mprotect_is_enforced_and_limited_to_guest_allocations`): **3/3 passed**
- `tests/arm64-mach-vm-map-test.py` (MIG 4811, `mach_vm_region`, `VM_FLAGS_OVERWRITE`, purgeable memory, 24 GiB unbacked reservations): **20/20 passed**
- Randomized multi-page equivalence stress tests (3,000 mixed valid/error steps + 2,000 valid 1–8 page `mem_map`/`mem_map_ptr`/`mem_protect`/`mem_unmap` split steps): **5,000/5,000 steps matched `sorted(machine.fresh_mem_regions())` bit-for-bit**, with `freshRebuilds == 1` across all 2,000 valid steps.

---

## 4. Patch Diff (`master..perf/unicorn-vm-churn-2026-11`)

Summary of changes:
1. **`cache_mem_regions` (`wsl/arm64_mach.py`)**: Maintains the sorted `(begin, end, perms)` list incrementally in `O(log R)` across `mem_map`, `mem_map_ptr`, `mem_unmap`, and `mem_protect` using `bisect` and exact region-splitting semantics matching Unicorn's `split_region` (`uc.c:1566-1700`). Any failed Unicorn call (`except BaseException`) or `mmio_map` invalidates `cached[0] = None` so the next query safely re-syncs from `fresh_mem_regions()`.
2. **`AllocationMap(dict)` & `_overlapping_regions` (`wsl/arm64_mach.py`)**: Subclasses `dict` to keep a sorted `bases` index for `MachVM.allocations` (`containing` in `O(log A)`, `overlapping` in `O(log A + k)`), and adds `_overlapping_regions` (`O(log R + k)`) for Unicorn regions. Replaces `O(R * A)`, `O(|tags| * R)`, `O(R)`, and `O(A log A)` scans in `bsd_munmap`, `bsd_mmap`, `available`, `tagged_views`, `tagged_fault`, `unmap_owned`, `deallocate`, `protect`, `overwrite_anonymous`, `clip_allocation`, `madvise_zero`, and Mach RPCs `4807`/`4813`/`4816`.
3. **Cached `reserved_vm()` & opt-in `LUMENWING_VM_PROFILE=1` (`wsl/arm64-experiment.py`)**: Caches reserved image/cache ranges keyed on `len(loader.image_pager.ranges)` and exposes `result['vmChurnProfile']` when `LUMENWING_VM_PROFILE=1`.

```diff
diff --git a/wsl/arm64-experiment.py b/wsl/arm64-experiment.py
index 5addf2e..5594665 100644
--- a/wsl/arm64-experiment.py
+++ b/wsl/arm64-experiment.py
@@ -213,10 +213,14 @@ def run_image(path,instructions=100000,timeout_us=2000000,library_root=None,host
         loader.initializer_arguments=(len(argv),argv_pointer,environment_pointer,apple_pointer,0)
         loader.initialize(); result['libraries']=loader.library_paths
         from arm64_ipc import IPCKernel as MachVM # Mach VM plus guest threads (bsdthread, ulock, psynch, semaphores)
+        reserved_cache=[-1,None]
         def reserved_vm():
-            ranges=[(r.start,r.start+r.span) for r in loader.image_pager.ranges]
-            if cache is not None:ranges.extend((r.address,r.address+r.size) for r in cache.mappings)
-            return ranges
+            count=len(loader.image_pager.ranges)
+            if reserved_cache[0]!=count:
+                ranges=[(r.start,r.start+r.span) for r in loader.image_pager.ranges]
+                if cache is not None:ranges.extend((r.address,r.address+r.size) for r in cache.mappings)
+                reserved_cache[:]=[count,ranges]
+            return reserved_cache[1]
         kernel=MachVM(machine,loader.memory_budget,getattr(bridge,'read',None),reserved_vm)
         kernel.captured_streams=streams # So a dup of 1 or 2 keeps writing to the same captured bytes.
         from arm64_trace_paths import capture_missing_paths,capture_windowserver_requests
@@ -461,6 +465,12 @@ def run_image(path,instructions=100000,timeout_us=2000000,library_root=None,host
             result['guestHeap']=bridge.heap.stats(); result['quietHostCalls']=dict(bridge.quiet_counts)
             result['nativeObjCCallbacks']=bridge.native_objc_callbacks
             result['recentHostCalls']=list(bridge.recent)[-64:]
+        if os.environ.get('LUMENWING_VM_PROFILE')=='1':
+            result['vmChurnProfile']=dict(
+                regionCache=dict(getattr(machine,'_region_cache_stats',{})),
+                liveRegions=len(list(machine.mem_regions())),
+                liveAllocations=len(kernel.allocations) if 'kernel' in locals() else 0,
+            )
         if cache is not None: cache.close()
     return result
 
diff --git a/wsl/arm64_mach.py b/wsl/arm64_mach.py
index 136a366..7505af2 100644
--- a/wsl/arm64_mach.py
+++ b/wsl/arm64_mach.py
@@ -1,22 +1,126 @@
 """Bounded Mach VM for the emulator's one virtual task, not host Mach IPC."""
-import struct,os,time
+import bisect,struct,os,time
 from unicorn import UC_HOOK_MEM_READ,UC_HOOK_MEM_UNMAPPED,UcError,arm64_const as regs
 
+def _region_slice(regions,start,end_inclusive):
+    lo=bisect.bisect_right(regions,(start,1<<64,8))-1
+    if lo<0 or regions[lo][1]<start:lo+=1
+    hi=lo
+    while hi<len(regions) and regions[hi][0]<=end_inclusive:hi+=1
+    return lo,hi
+
 def cache_mem_regions(machine):
     """Unicorn rebuilds its whole region list through ctypes on every mem_regions call, and real Xcode holds thousands of regions and makes many calls.
-    Keep a sorted copy, dropped whenever a mapping changes. Regions change only through these four calls."""
+    Keep a sorted copy, updated in O(log R) across mem_map, mem_map_ptr, mem_unmap and mem_protect, and re-synced from Unicorn on any failed call."""
     fresh=machine.mem_regions;cached=[None]
+    stats=dict(freshRebuilds=0,incrementalUpdates=0,queries=0)
     def regions():
-        if cached[0] is None:cached[0]=sorted(fresh())
+        stats['queries']+=1
+        if cached[0] is None:
+            stats['freshRebuilds']+=1
+            cached[0]=sorted(fresh())
         return cached[0]
+    def wrap_map(call):
+        def mapped(address,size,perms=7,*rest,**kwargs):
+            try:result=call(address,size,perms,*rest,**kwargs)
+            except BaseException:cached[0]=None;raise
+            items=cached[0]
+            if items is not None:
+                stats['incrementalUpdates']+=1
+                bisect.insort(items,(int(address),int(address)+int(size)-1,int(perms)))
+            return result
+        return mapped
+    def wrap_map_ptr(call):
+        def mapped_ptr(address,size,perms,ptr,*rest,**kwargs):
+            try:result=call(address,size,perms,ptr,*rest,**kwargs)
+            except BaseException:cached[0]=None;raise
+            items=cached[0]
+            if items is not None:
+                stats['incrementalUpdates']+=1
+                bisect.insort(items,(int(address),int(address)+int(size)-1,int(perms)))
+            return result
+        return mapped_ptr
+    def wrap_unmap(call):
+        def unmapped(address,size,*rest,**kwargs):
+            try:result=call(address,size,*rest,**kwargs)
+            except BaseException:cached[0]=None;raise
+            items=cached[0]
+            if items is not None and size:
+                stats['incrementalUpdates']+=1
+                addr=int(address);end=addr+int(size)-1;lo,hi=_region_slice(items,addr,end);kept=[]
+                if lo<hi:
+                    if items[lo][0]<addr:kept.append((items[lo][0],addr-1,items[lo][2]))
+                    if items[hi-1][1]>end:kept.append((end+1,items[hi-1][1],items[hi-1][2]))
+                items[lo:hi]=kept
+            return result
+        return unmapped
+    def wrap_protect(call):
+        def protected(address,size,perms=7,*rest,**kwargs):
+            try:result=call(address,size,perms,*rest,**kwargs)
+            except BaseException:cached[0]=None;raise
+            items=cached[0]
+            if items is not None and size:
+                stats['incrementalUpdates']+=1
+                addr=int(address);end=addr+int(size)-1;prot=int(perms);lo,hi=_region_slice(items,addr,end);pieces=[]
+                for first,last,old in items[lo:hi]:
+                    if first<addr:pieces.append((first,addr-1,old))
+                    pieces.append((max(first,addr),min(last,end),prot))
+                    if last>end:pieces.append((end+1,last,old))
+                items[lo:hi]=pieces
+            return result
+        return protected
     def changing(call):
         def changed(*args,**kwargs):
             cached[0]=None
             try:return call(*args,**kwargs)
             finally:cached[0]=None
         return changed
-    machine.mem_regions=regions;machine.fresh_mem_regions=fresh
-    for name in ('mem_map','mem_map_ptr','mem_unmap','mem_protect'):setattr(machine,name,changing(getattr(machine,name)))
+    machine.mem_regions=regions;machine.fresh_mem_regions=fresh;machine._region_cache_stats=stats
+    machine.mem_map=wrap_map(machine.mem_map)
+    machine.mem_map_ptr=wrap_map_ptr(machine.mem_map_ptr)
+    machine.mem_unmap=wrap_unmap(machine.mem_unmap)
+    machine.mem_protect=wrap_protect(machine.mem_protect)
+    if hasattr(machine,'mmio_map'):machine.mmio_map=changing(machine.mmio_map)
+
+class AllocationMap(dict):
+    """Disjoint guest kernel allocations {base: span} with a sorted base index for O(log A) range queries."""
+    def __init__(self,*args,**kwargs):
+        super().__init__();self.bases=[]
+        if args or kwargs:self.update(*args,**kwargs)
+    def __setitem__(self,base,span):
+        if base not in self:bisect.insort(self.bases,base)
+        super().__setitem__(base,span)
+    def __delitem__(self,base):
+        super().__delitem__(base)
+        index=bisect.bisect_left(self.bases,base)
+        if index<len(self.bases) and self.bases[index]==base:self.bases.pop(index)
+    def pop(self,base,*default):
+        if base in self:
+            value=super().pop(base)
+            index=bisect.bisect_left(self.bases,base)
+            if index<len(self.bases) and self.bases[index]==base:self.bases.pop(index)
+            return value
+        if default:return default[0]
+        raise KeyError(base)
+    def setdefault(self,base,default=None):
+        if base in self:return self[base]
+        self[base]=default;return default
+    def clear(self):
+        super().clear();self.bases.clear()
+    def update(self,*args,**kwargs):
+        for base,span in dict(*args,**kwargs).items():self[base]=span
+    def containing(self,address):
+        index=bisect.bisect_right(self.bases,address)-1
+        if index<0:return None
+        base=self.bases[index];span=self[base]
+        return (base,span) if address<base+span else None
+    def overlapping(self,start,end):
+        if start>=end or not self.bases:return
+        index=bisect.bisect_right(self.bases,start)-1
+        if index<0 or self.bases[index]+self[self.bases[index]]<=start:index+=1
+        bases=self.bases
+        while index<len(bases) and bases[index]<end:
+            base=bases[index];yield base,self[base];index+=1
 class GuestPipe:
     """One pipe inside this guest's kernel, for threads of this task only: it does not cross to a child process, and a child's task cannot use it. Reads take what is there; the last writer gone means end of file.
     A read on an empty pipe with a writer still open would wait, which is not implemented: it stops by name, so nothing is answered for it. So does a write with no reader."""
@@ -164,7 +268,7 @@ class MachVM:
         self.task_identity=(os.getpid(),os.getppid(),os.getpgrp())
         self.machine=machine;self.budget=budget;self.read=reader or machine.mem_read
         self.reserved=reserved or (lambda:[])
-        self.next_address=0x100000000000;self.allocations={}; # Below 2^45: real libmalloc's xzone segment table asserts on higher addresses.
+        self.next_address=0x100000000000;self.allocations=AllocationMap(); # Below 2^45: real libmalloc's xzone segment table asserts on higher addresses.
         self.hosts={};self.unbacked=[];self.tags=set();self.max_protections={};self.events=[];self.mapped_bytes=0 # hosts: allocation base -> (HostRegion, offset).
         machine.hook_add(UC_HOOK_MEM_UNMAPPED,self.tagged_fault)
         self.signal_mask=0;self.commpage_reads={};self.file_roots=None;self.thread_registration=None;self.main_header=None;self.main_path=None
@@ -272,13 +376,26 @@ class MachVM:
     VM_FLAGS_OVERWRITE=0x4000 # xnu mach/vm_statistics.h: delete any existing mappings first
     VM_FLAGS_PURGABLE=0x2 # Ordinary memory here: a kernel may purge, or may never purge, and this one never does.
     VM_MAP_FLAGS=0xff000001|VM_FLAGS_OVERWRITE|VM_FLAGS_PURGABLE # VM_FLAGS_ALIAS_MASK (ignored tag), ANYWHERE, OVERWRITE, PURGABLE
+    def _regions(self):
+        regions=self.machine.mem_regions()
+        return regions if isinstance(regions,list) else sorted(regions)
+    def _overlapping_regions(self,start,end):
+        if start>=end:return
+        regions=self._regions()
+        if not regions:return
+        index=bisect.bisect_right(regions,(start,1<<64,8))-1
+        if index<0 or regions[index][1]<start:index+=1
+        while index<len(regions) and regions[index][0]<end:
+            yield regions[index];index+=1
     def claimed(self):
         """Address ranges in use, including reservations the CPU emulator does not hold."""
         return [(a,b+1) for a,b,p in self.machine.mem_regions()]+list(self.reserved())+self.unbacked
     def available(self,address,size):
         end=address+size
         if address<self.PAGE or end>1<<48 or end<=address:return False
-        return not any(address<last and first<end for first,last in self.claimed())
+        if next(self._overlapping_regions(address,end),None) is not None:return False
+        if any(address<last and first<end for first,last in self.unbacked):return False
+        return not any(address<last and first<end for first,last in self.reserved())
     def sysctl_value(self,mib):
         """Bytes for a defined read-only MIB, or None. Unknown MIBs block instead of guessing."""
         if mib==(1,59): # CTL_KERN, KERN_USRSTACK64: the top of this guest's real stack mapping.
@@ -638,7 +755,8 @@ class MachVM:
             if address&(self.PAGE-1) or protection&~7:error=22
             else:
                 end=(address+length+self.PAGE-1)&~(self.PAGE-1)
-                owner=next((base for base,size in self.allocations.items() if base<=address and end<=base+size),None)
+                hit=self.allocations.containing(address) or (self.allocations.containing(address-1) if end==address and address else None)
+                owner=hit[0] if hit is not None and end<=hit[0]+hit[1] else None
                 if owner is None:
                     raise ValueError(f'mprotect outside guest Mach VM allocations is not implemented: {address:#x}+{length:#x}')
                 if protection&self.max_protections.get(owner,7)!=protection:error=13 # EACCES: KERN_PROTECTION_FAILURE
@@ -970,11 +1088,11 @@ class MachVM:
                 raise ValueError('mmap whole pages beyond file EOF requires SIGBUS support; not implemented')
             contents=min(span,max(0,info.st_size-offset))
         if not fixed:
-            ranges=sorted(self.claimed())
             candidate=((address or self.next_address)+self.PAGE-1)&~(self.PAGE-1)
             candidate=max(candidate,self.PAGE)
-            for first,last in ranges:
-                if candidate<last and first<candidate+span:candidate=(last+self.PAGE-1)&~(self.PAGE-1)
+            if not self.available(candidate,span):
+                for first,last in sorted(self.claimed()):
+                    if candidate<last and first<candidate+span:candidate=(last+self.PAGE-1)&~(self.PAGE-1)
             if candidate+span>1<<48:return 0,12
             address=candidate
         # Writable/execute-only protections imply read on Darwin arm64.
@@ -1002,8 +1120,8 @@ class MachVM:
         address,length=args[:2]
         if address&(self.PAGE-1) or not length or address+length>1<<48:return 0,22
         end=(address+length+self.PAGE-1)&~(self.PAGE-1)
-        owned=sorted((base,base+size) for base,size in self.allocations.items())
-        for first,last,protection in self.machine.mem_regions():
+        owned=[(base,base+size) for base,size in self.allocations.overlapping(address,end)]
+        for first,last,protection in self._overlapping_regions(address,end):
             cursor=max(address,first);stop=min(end,last+1)
             for base,finish in owned:
                 if base<=cursor<finish:cursor=finish
@@ -1489,8 +1607,8 @@ class MachVM:
             try:contents=bytes(self.read(source,size)) # Maps image and cache pages on the way.
             except (ValueError,UcError):return False,ndr+struct.pack('<i',1) # copyin: KERN_INVALID_ADDRESS
             def covered(start,length,need):
-                cursor=start;mapped=True
-                for low,high,protection in sorted(self.machine.mem_regions()):
+                cursor=start
+                for low,high,protection in self._overlapping_regions(start,start+length):
                     if low<=cursor<=high:
                         if protection&need!=need:return 2 # KERN_PROTECTION_FAILURE
                         cursor=high+1
@@ -1512,9 +1630,10 @@ class MachVM:
             if not copy:
                 # Shared: both addresses show the same pages, as xnu's copy=FALSE. Needs one allocation this kernel backs with host memory, which
                 # can be mapped twice. Image and cache pages, and a range crossing allocations, stop by name.
-                owner=next((base for base,length in self.allocations.items() if base<=first and first+span<=base+length),None)
+                hit=self.allocations.containing(first)
+                owner=hit[0] if hit is not None and first+span<=hit[0]+hit[1] else None
                 if owner is None or owner not in self.hosts:raise ValueError(f'mach_vm_remap sharing {first:#x}+{span:#x}, which is not one host-backed allocation, is not implemented; no reply was synthesized')
-                current=next((protection for low,high,protection in self.machine.mem_regions() if low<=first<=high),0);maximum=self.max_protections.get(owner,7)
+                current=next((protection for low,high,protection in self._overlapping_regions(first,first+1) if low<=first<=high),0);maximum=self.max_protections.get(owner,7)
                 result,mapped=self.map_anonymous(target,span,flags&0xffffffff,mask,current,maximum)
                 if result:return False,ndr+struct.pack('<i',result)
                 host,offset=self.hosts[owner];offset+=first-owner
@@ -1525,13 +1644,14 @@ class MachVM:
             try:contents=bytes(self.read(first,span)) # Maps image and cache pages on the way.
             except (ValueError,UcError):return False,ndr+struct.pack('<i',1) # KERN_INVALID_ADDRESS
             current=7;covered=first
-            for low,high,protection in sorted(self.machine.mem_regions()):
+            for low,high,protection in self._overlapping_regions(first,first+span):
                 if low<=covered<=high:
                     current&=protection;covered=high+1
                     if covered>=first+span:break
             if covered<first+span:return False,ndr+struct.pack('<i',1)
             # The source's own maximum where this kernel recorded one. Image segments record none, so their current protection stands for it.
-            owner=next((base for base,length in self.allocations.items() if base<=first<base+length),None)
+            hit=self.allocations.containing(first)
+            owner=hit[0] if hit is not None else None
             maximum=self.max_protections.get(owner,7) if owner is not None else current
             result,mapped=self.map_anonymous(target,span,flags&0xffffffff,mask,current,maximum)
             if result:return False,ndr+struct.pack('<i',result)
@@ -1544,13 +1664,12 @@ class MachVM:
             address,flavor,count=struct.unpack_from('<QiI',body,8)
             if flavor!=9:raise ValueError(f'mach_vm_region flavor {flavor} is not implemented; no reply was synthesized') # VM_REGION_BASIC_INFO_64
             if count<9:return False,ndr+struct.pack('<i',4)
-            owner=next(((base,length) for base,length in self.allocations.items() if base<=address<base+length),None)
+            owner=self.allocations.containing(address)
             if owner is None:raise ValueError(f'mach_vm_region of {address:#x}, outside this kernel\'s allocations, is not implemented; no reply was synthesized')
             base,end=owner[0],owner[0]+owner[1]
             # Stretches of one protection, as vm_map entries would be. Not given to Unicorn means protection none (unbacked).
             pieces=[];at=base
-            for low,high,current in self.machine.mem_regions():
-                if high<base or low>=end:continue
+            for low,high,current in self._overlapping_regions(base,end):
                 if low>at:pieces.append([at,low,0])
                 first=max(low,base);last=min(high+1,end)
                 if pieces and pieces[-1][1]==first and pieces[-1][2]==current:pieces[-1][1]=last
@@ -1693,11 +1812,11 @@ class MachVM:
         tag=address>>56
         if not tag or address>>55&1:return False # Bit 55 set selects the kernel half of the address space.
         clean=address&((1<<56)-1)
-        owner=next(((base,length) for base,length in self.allocations.items() if base<=clean<base+length),None)
+        owner=self.allocations.containing(clean)
         if owner is None or owner[0] not in self.hosts:return False
         base,length=owner;host,offset=self.hosts[base];alias=tag<<56|base
         machine.mem_map_ptr(alias,length,7,host.address+offset)
-        for first,last,protection in machine.mem_regions():
+        for first,last,protection in list(self._overlapping_regions(base,base+length)):
             low,high=max(first,base),min(last+1,base+length)
             if low<high and protection!=7:machine.mem_protect(alias+low-base,high-low,protection)
         self.tags.add(tag);return True
@@ -1707,19 +1826,19 @@ class MachVM:
         if address&(self.PAGE-1):raise ValueError(f'madvise MADV_ZERO at unaligned {address:#x} is not implemented: xnu widens it to whole pages')
         end=(address+length+self.PAGE-1)&~(self.PAGE-1);pieces=[];cursor=address
         if end<=address or end>1<<48:return 22
-        for base,size in sorted(self.allocations.items()):
+        for base,size in self.allocations.overlapping(address,end):
             first,last=max(address,base),min(end,base+size)
-            if first>=last:continue
             if first!=cursor:break
             pieces.append((base,first,last));cursor=last
         if cursor!=end:
             # Memory this kernel does not own, such as images or stacks, stops by name rather than being zeroed through another route.
-            if any(first<=cursor<last for first,last in self.claimed()):raise ValueError(f'madvise MADV_ZERO outside guest Mach VM allocations is not implemented: {cursor:#x}')
+            if next(self._overlapping_regions(cursor,cursor+1),None) is not None or any(first<=cursor<last for first,last in self.unbacked) or any(first<=cursor<last for first,last in self.reserved()):
+                raise ValueError(f'madvise MADV_ZERO outside guest Mach VM allocations is not implemented: {cursor:#x}')
             return 22 # KERN_INVALID_ADDRESS: a hole.
         for base,first,last in pieces:
             if base not in self.hosts:return 1 # A reservation with no access at all: KERN_PROTECTION_FAILURE.
             covered=first
-            for low,high,protection in sorted(self.machine.mem_regions()):
+            for low,high,protection in self._overlapping_regions(first,last):
                 if low<=covered<=high:
                     if protection&2==0 or protection&4:return 1 # KERN_PROTECTION_FAILURE, which madvise reports as EPERM.
                     covered=high+1
@@ -1730,10 +1849,10 @@ class MachVM:
     def tagged_views(self,start,end):
         """The (address,size) pieces of tagged aliases covering [start,end) of untagged memory."""
         if not self.tags:return []
-        regions=self.machine.mem_regions();views=[]
+        views=[]
         for tag in self.tags:
             low,high=tag<<56|start,tag<<56|end
-            for first,last,protection in regions:
+            for first,last,protection in self._overlapping_regions(low,high):
                 a,b=max(first,low),min(last+1,high)
                 if a<b:views.append((a,b-a))
         return views
@@ -1755,8 +1874,8 @@ class MachVM:
         address=requested&~(self.PAGE-1);end=address+span
         if address&(alignment-1):return 4,0
         if address<self.PAGE or end>1<<48 or end<=address:return 3,0 # KERN_NO_SPACE
-        owned=[(max(address,base),min(end,base+length)) for base,length in sorted(self.allocations.items()) if base<end and address<base+length]
-        for first,last in [(a,b+1) for a,b,p in self.machine.mem_regions()]+list(self.reserved()):
+        owned=[(max(address,base),min(end,base+length)) for base,length in self.allocations.overlapping(address,end)]
+        for first,last in [(a,b+1) for a,b,p in self._overlapping_regions(address,end)]+[(f,l) for f,l in self.reserved() if address<l and f<end]:
             cursor=max(first,address);stop=min(last,end)
             for start,finish in owned:
                 if cursor<stop and start<=cursor:cursor=max(cursor,finish)
@@ -1782,18 +1901,17 @@ class MachVM:
         return False
     def clip_allocation(self,at):
         """Split the allocation holding this address in two there, keeping host pages and maximum protection, as unmap_owned does for what remains. Nothing is mapped or changed."""
-        for base,length in self.allocations.items():
-            if base<at<base+length:
-                self.allocations[base]=at-base;self.allocations[at]=base+length-at
-                if base in self.hosts:
-                    host,offset=self.hosts[base];self.hosts[at]=(host,offset+at-base)
-                if base in self.max_protections:self.max_protections[at]=self.max_protections[base]
-                return
+        owner=self.allocations.containing(at)
+        if owner is not None and owner[0]<at<owner[0]+owner[1]:
+            base,length=owner
+            self.allocations[base]=at-base;self.allocations[at]=base+length-at
+            if base in self.hosts:
+                host,offset=self.hosts[base];self.hosts[at]=(host,offset+at-base)
+            if base in self.max_protections:self.max_protections[at]=self.max_protections[base]
     def unmap_owned(self,start,end):
         """Unmap this task's allocations inside [start,end), keeping what remains of each and its maximum protection."""
-        for base,length in sorted(self.allocations.items()):
+        for base,length in list(self.allocations.overlapping(start,end)):
             first=max(start,base);last=min(end,base+length)
-            if first>=last:continue
             for view,size in self.tagged_views(first,last):self.machine.mem_unmap(view,size)
             if not self.release_unbacked(first,last):self.machine.mem_unmap(first,last-first)
             del self.allocations[base]
@@ -1832,9 +1950,8 @@ class MachVM:
         for owned in [a for a in self.__dict__.get('purgable',{}) if start<=a<end]:del self.purgable[owned]
         if end<=start or end>1<<48:return 4 # KERN_INVALID_ARGUMENT
         pieces=[];covered=start
-        for base,length in sorted(self.allocations.items()):
+        for base,length in self.allocations.overlapping(start,end):
             first=max(start,base);last=min(end,base+length)
-            if first>=last:continue
             if first!=covered:raise ValueError('Mach VM deallocation outside guest kernel allocations is not implemented')
             pieces.append((base,length,first,last));covered=last
         if covered!=end:raise ValueError('Mach VM deallocation outside guest kernel allocations is not implemented')
@@ -1850,25 +1967,23 @@ class MachVM:
         start=address&~(self.PAGE-1);end=(address+size+self.PAGE-1)&~(self.PAGE-1)
         if end<=start or end>1<<48:return 4
         pieces=[];cursor=start
-        for base,length in sorted(self.allocations.items()):
+        for base,length in self.allocations.overlapping(start,end):
             first=max(start,base);last=min(end,base+length)
-            if first>=last:continue
             if first!=cursor:break
             pieces.append((base,length,first,last));cursor=last
         if cursor!=end:
-            mapped=[(a,b+1) for a,b,p in self.machine.mem_regions()]+list(self.reserved())
-            if any(first<=cursor<last for first,last in mapped):
+            if next(self._overlapping_regions(cursor,cursor+1),None) is not None or any(first<=cursor<last for first,last in self.reserved()):
                 raise ValueError(f'mach_vm_protect outside guest Mach VM allocations is not implemented: {cursor:#x}')
             return 1 # KERN_INVALID_ADDRESS: part of the range is not mapped at all.
         if set_maximum:
             # xnu vm_map_protect clips the map entries at both edges, so a maximum belongs to exactly the range asked. Real ImageIO makes guard pages this way (r40).
             self.clip_allocation(start);self.clip_allocation(end)
-            pieces=[(base,length,base,base+length) for base,length in sorted(self.allocations.items()) if start<=base and base+length<=end]
+            pieces=[(base,length,base,base+length) for base,length in self.allocations.overlapping(start,end) if start<=base and base+length<=end]
             # vm_map_protect: a maximum cannot rise, so (new & old maximum) must equal new, checked over the whole range first. Execute may be added back where code signing is not enforced (inferred here).
             if any(protection&(self.max_protections.get(base,7)|(protection&4))!=protection for base,length,first,last in pieces):return 2 # KERN_PROTECTION_FAILURE
             for base,length,first,last in pieces:
                 # The new maximum also limits the current protection of every page in the range.
-                for low,high,current in list(self.machine.mem_regions()):
+                for low,high,current in list(self._overlapping_regions(first,last)):
                     a,b=max(low,first),min(high+1,last)
                     if a<b:self.set_protection(a,b-a,current&protection)
                 if protection==7:self.max_protections.pop(base,None)
```

---

## 5. Recommendation & Follow-Up Priorities

1. **Land `perf/unicorn-vm-churn-2026-11` (`wsl/arm64_mach.py` + `wsl/arm64-experiment.py`):**
   - Pure shim-side patch requiring no rebuild of `/root/macrun-tools/unicorn-fast/libunicorn.so.2`.
   - Eliminates 99.97% of `uc_mem_regions` ctypes rebuilds and replaces quadratic `O(R * A)` / linear `O(R)` region & allocation scans with `O(log R)` / `O(log A)` binary searches, delivering **7.4×–60.8×** speedup on isolated VM churn and **7.13×** wall-clock (**29.53×** host syscall time) speedup in full `native_runtime=True` execution.
   - Always pair with `LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast` and `LUMENWING_FAST_MEMORY=1`; without `LIBUNICORN_PATH=/root/macrun-tools/unicorn-fast`, Unicorn's Python loader defaults to the unpatched `/root/macrun-tools/arm64-deps/unicorn/lib/libunicorn.so.2`.
2. **Ranked Next Hot Paths (from `prof.raw` and `spy-r81.raw`):**
   - **Cold-start shared-cache slide fixups (`dyld_cache.py:Cache.page`, 6.11% all / 7.39% main in `prof.raw`):** Move the version-5 pointer-chain walk (`while True: struct.unpack_from('<Q', ...)` / `struct.pack_into('<Q', ...)`) into a tiny C helper `.so` alongside `arm64_tlb_fill.c`.
   - **Per-syscall register marshaling (`UcAArch64._select_reg_class` + `ctypes`, 3.09% all / 3.74% main in `prof.raw`):** Bypass `Uc.reg_read` / `Uc.reg_write` wrapper allocations on 64-bit integer registers (`X0..X7`, `X16`, `PC`, `NZCV`) using `uc_reg_read_batch` or pre-allocated `c_uint64` slots via `uclib`.
   - **UI input-file polling (`Path.stat` + `exists` in `arm64_window_input.py`, 23.07% combined in `spy-r81.raw`):** Coordinate with Antigravity #1 to throttle filesystem `stat`/`exists`/`glob` checks on `poll_when_idle` (e.g., monotonic interval gate or `inotify`).
