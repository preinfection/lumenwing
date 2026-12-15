# Guest task memory metrics for the Xcode debugger

**Offline status** — The guest pagers establish mappings and budget charges. They cannot establish a complete history of guest page arrivals, evictions, COW, compressed bytes or physical footprint. With those hooks alone the captured task_name request (3405, fixture PID 200, flavor 23, capacity 93) must still get KERN_NOT_SUPPORTED. A synthetic complete sample passes a byte-for-byte check, including across processes. Xcode display, sampling cadence and compatibility with a short successful reply need PC validation.

## Opt-in wiring

Use `LUMENWING_TASK_METRICS=1` only in a new test run. Leave it unset by default. The launcher and task_info handler now support this flag. The integration notes below describe the original design. A visible Xcode gauge still needs validation. Keep existing dispatch and registry calls when disabled.

1. Before the first stack, image, shared cache or guest VM setup, create one ledger per guest address space. Carry this same object into the kernel. If attaching late, a one-time inventory can seed virtual entries only if all guest entries, including reservations, can be reconstructed. Otherwise call `invalidate()`. A current inventory cannot recover lifetime peaks.

```python
enabled = os.environ.get("LUMENWING_TASK_METRICS") == "1"
if enabled:
    from arm64_task_metrics import Ledger
    from arm64_task_metrics_store import Store
    from arm64_task_metrics_rpc import try_task_info
    ledger = Ledger()  # Page and purgeable feeds unverified.
```

2. Immediately after the existing caller of `arm64_guest_processes.register_task(kernel)` returns (the registry rename is at line 39), attach the ledger and create a process-local Store. Leave the registry implementation untouched. Publish once, then on a timer in the guest event loop after draining measured transitions. Use a single writer and one coherent guest event boundary. Never call publish in a map, fault or instruction callback.

```python
if enabled:
    kernel.task_metrics = ledger
    kernel.task_metrics_store = Store(kernel)
    kernel.task_metrics_store.publish(ledger)
# At a safe point every 250 ms, including an idle worker if it is sampling:
if enabled:
    kernel.task_metrics_store.publish(kernel.task_metrics)
```

3. At successful creation of an authorized task or task_name right, before exposing the port to its caller, pin the **target's** guest PID and registration. For a self right use the actual registered guest PID. Copy this metadata with transferred rights. It is internal metadata, never a field supplied by the guest. A failed bind leaves the right unusable for metrics. Acquire a fresh right after registration or replacement. Never rebind an old right by PID on query.

```python
if enabled and port["kind"] in ("task", "task_name"):
    port["pid"] = target_guest_pid
    port["metrics_binding"] = kernel.task_metrics_store.bind(target_guest_pid)
```

4. In the Mach dispatcher, after rights and message header checks, immediately **before** the VM flavor check in `wsl/arm64_ipc.py`, add the following. Keep the old refusal branch for disabled runs and every unrelated branch including flavors 1, 3, 15, 17, 18 and 28. The existing outer layer owns reply headers, message IDs, transport errors and trailers.

```python
if enabled:
    answer = try_task_info(self, port, message, body)
    if answer is not None:
        return answer
```

5. On a quiescent fork with an identical inherited map use `child_ledger = ledger.fork()`. Reconcile actual excluded or remapped entries before publication. Child peaks start at inherited balances. Each task has independent frame references. Deliver subsequent transitions to each affected task, including shared changes and new COW tokens. Create a **new** Store in the child after registration. At exec commit withdraw the old sample, call `ledger.exec_reset()` before admitting new mappings, register again, and recreate the Store. If exec stages a separate image, stage its ledger too and swap on success only. On orderly exit withdraw before unregistering and retire the rights. A crashed or reaped writer cannot be trusted just because a file remains.

## Where to collect events

Feed each logical entry once at its semantic owner. Serialize changes with guest VM commits. Keep a small temporary event list during multi-step work. Apply after success, drop on a known rollback, and call `ledger.invalidate()` plus `store.withdraw()` on an uncertain partial commit. Preserve the original guest result or exception. A metrics exception must disable the affected feed without changing execution. Rebuild from a trustworthy boundary before reenabling it.

| Integration point | Action after successful commit |
|---|---|
| `wsl/arm64_mach.py`, map_anonymous and overwrite | Immediately before returning success, emit `ledger.map(address, span, protection, kind="anonymous", shared=False)` with the real attributes. Capture pending file metadata before `map_region` consumes it. Include no-access reservations even without a host mapping. On replacement remove the retired overlap before adding the replacement, once. |
| `wsl/arm64_mach.py`, unmap_owned | After host release and split bookkeeping, call `ledger.unmap(first, last-first)` for committed cuts. At the analogous successful guest protection commit call `ledger.protect(start, size, prot)`. Temporary decoder permissions do not change guest entries. |
| `wsl/arm64_mach.py`, tagged_fault | Canonicalize tagged accesses to their clean guest address. Omit emulator-only mirror ranges. For true additional guest mappings of the same view use `ledger.alias(new, length, source, prot)`, splitting at source fragment boundaries. Independent private file views use separate maps and matching observed frame tokens until COW. |
| `wsl/arm64_mach.py`, purgable_control | At allocation set `purge="nonvolatile"` for a real purgeable object. After a successful state write call `set_purgeable(base, "volatile")` or its nonvolatile counterpart. A state query changes nothing. Volatility does not establish eviction. Report any actual discard separately. |
| `wsl/arm64_memory.py`, ImagePager.register | At completed image registration admit guest segments once, using the actual VM description including file and zero-fill semantics. Reconcile any omitted guard entries with the loader. Neither `map_segment` success at 100/121 nor `map_page` at 136 provides residency. Budget.claim/release stays independent. |
| `wsl/dyld_cache.py`, Pager | Register logical cache entries once when installed, including lazy ranges. Track the committed detach interval unless the overwrite owner already removed it. Raw private, decoded and ordinary faults all need the same measured producer. Neither a chunk nor a page dictionary entry proves a guest touch. |
| `wsl/arm64_mach.py`, cache_mem_regions | For initial reconciliation freeze `tuple(machine.mem_regions())` before mutation. Its returned list is shared and edited in place. Convert inclusive high to exclusive high + 1. In mapped, mapped_ptr (also private files), unmapped and protected, observe only after the wrapped call and cache update succeed, just before each return. Use these as audit events for otherwise uncovered maps. Avoid a second logical charge for higher-level events. On exception preserve cache invalidation and rethrow. After opaque MMIO changes or partial failure reconcile once via `fresh_mem_regions()` with ownership metadata. |

## Producer contract and missing fields

All amounts are bytes. Map, protect and unmap use half-open ranges aligned to 4 KiB. The reported guest page size is 16 KiB. One new logical entry per allocation, including a real alias. Protection fragments merge only back into the same allocation. Verify that this matches the guest's adjusted VM size and entry boundaries, especially guard regions, shared submaps and file tails. If the only available list is emulator chunks, keep VM completeness disabled.

- Use `Ledger(page_events=True, purge_events=True, absent=...)` only for feeds proven complete since birth. Keep either flag false when unsupported. The optional absence set accepts only `compressed` and `reusable`. Require proof from the guest configuration that each declared facility is entirely absent. Missing hooks alone never justify zero. Device fields follow the XNU implementation. The default absence set is empty.
- Add a bounded, sequenced native event buffer at guest backing allocation, actual residency transitions, COW, first dirtying, discard and final release. Drain in order at VM and execution safe points before sampling. No Python instruction hooks. Supply an opaque stable integer frame token per distinct 4 KiB physical slice, never a host pointer or contents. For a fully measured 16 KiB guest page deliver its four actual slices. Do not extrapolate a single 4 KiB host observation to the other three. Use this only if the guest model can distinguish subpage charges. Deliver one binding per independent view, with shared tokens for shared backing.
- Call `resident(address, token)`, `dirty(address)`, `dirty(address, cow_token=new_token)` or `resident(address, new_token, cow=True, dirty=True)`, and `release(address)`. A real alias of a view sees all its changes. Release removes one view's binding. Eviction across views needs releases for every binding. Dirty means dirtied since frame arrival, sticky until final release. A private file write requires a measured COW replacement. Shared writes retain their frame. Incompatible frame classifications, lost events or ring overflow require `invalidate(vm=False)` and immediate withdrawal. Polling alone cannot reconstruct a missed peak.
- Internal means anonymous or copied backing, external means uncopied file backing. This model requires the classes to partition guest resident bytes. Private footprint here counts distinct resident internal bytes attributed to private mappings, including volatile pages and inherited private views. It is a diagnostic subtotal. It cannot substitute for XNU phys_footprint, which needs independent authoritative accounting for ownership, page tables, compression, exclusions and other applicable charges. Validate the producer's accounting model on PC before opting in.
- At each coherent sample boundary call `ledger.totals(**measured)` with only measured supplemental fields. These are `phys_footprint`, `reusable`, `reusable_peak`, `compressed`, `compressed_peak`, `compressed_lifetime`, `purgeable_volatile_pmap` and `purgeable_volatile_resident`. Each call replaces the set. Mutations invalidate it. Refresh independent totals even if maps are unchanged, or clear them with `totals()` on source loss. Volatile virtual bytes require a complete state feed. With no volatile entries and a complete feed the two volatile balances are zero. Otherwise the guest VM object and pmap producers must supply them. Never infer them from reservations. Supplemental lifetime counters must come from the producer, including peaks between samples.
- Resident, internal and external peaks update on each measured transition. Rebinding removes the old contribution before adding the new one. Unmapping cannot reduce a peak. VM storage scales with entries and observed slices, independent of untouched reservation size. Sampling is constant in task size. Sorted lists have linear insertion shifts, and unmap may inspect surviving aliases of that view. Fork copies the current ledger.

## Registry and freshness

Use a private absolute run directory from `LUMENWING_PROC_REGISTRY` with no symlink components. The directory and record owner must match the worker. Use umask 022 or stricter, one trusted user, an isolated run root and a common Linux monotonic clock. The existing registry's `host_identity` is the only process lookup. The store validates v1 rows directly because `tasks()` coalesces duplicate guest PIDs. Bindings pin guest PID, host PID, boot UUID, birth ticks and registration device, inode and change time. A re-registration invalidates existing bindings even for the same birth identity. Missing or ambiguous live targets, invalid registry rows and races can cause conservative refusal. As with any lookup a process can exit immediately after the last check. Reap exited workers promptly.

Snapshots in `.task-metrics/<host_pid>.json` contain aggregate numbers or nulls, registration metadata, a version and monotonic timestamp. No host telemetry, guest addresses, frame IDs or contents cross the wire. The SHA-256 detects accidental corruption. It provides no protection against a malicious same-UID writer. Files use mode 0600, bounded reads, duplicate-key rejection and same-directory atomic replacement. A nonblocking directory lock covers capacity checking and publication only. No lock spans guest execution. There is no crash durability requirement. Each directory scan is capped at 4096 entries and each input at 4096 bytes. Discovery is linear in registry size, twice per validated read. A saturated directory refuses writes. Remove abandoned files at run teardown.

Changed samples can publish every 250 ms. Identical samples get a 1 s heartbeat only after actual resampling. Repeated calls inside the throttle window do no disk work. Readers reject future timestamps and age over 2 s, including during suspend. An independently running worker may continue measuring a suspended guest. Never restamp the last packet on behalf of a stopped worker. A missed update may leave the previous bounded-age sample visible until withdrawal or expiry. On resume drain events, refresh totals and publish before relying on the gauge.

## Wire references and decisions

Checked against Apple XNU **xnu-12377.1.9**, independent of the unverified target SDK.

- [task_info.h](https://github.com/apple-oss-distributions/xnu/blob/xnu-12377.1.9/osfmk/mach/task_info.h) — pack(4), task_vm_info and TASK_VM_INFO_REVn_COUNT. [Searchable source](https://newosxbook.com/src.php?file=/osfmk/mach/task_info.h&tree=xnu).
- [task.c](https://github.com/apple-oss-distributions/xnu/blob/xnu-12377.1.9/osfmk/kern/task.c) — task_info VM cases, volatile query, peak ledgers, revision thresholds and task_info_from_user port conversion. [Searchable source](https://newosxbook.com/src.php?file=/osfmk/kern/task.c&tree=xnu).
- [task.defs](https://github.com/apple-oss-distributions/xnu/blob/xnu-12377.1.9/osfmk/mach/task.defs), [mach_types.defs](https://github.com/apple-oss-distributions/xnu/blob/xnu-12377.1.9/osfmk/mach/mach_types.defs) and [kern_return.h](https://github.com/apple-oss-distributions/xnu/blob/xnu-12377.1.9/osfmk/mach/kern_return.h) — subsystem, CountInOut, array and status definitions. The supplied requests and dispatcher establish the little-endian NDR and body envelope used here.

A request is 16 bytes, NDR followed by u32 flavor and u32 capacity in four-byte words. Only identifiable 22/23 requests on task or task_name go through this path. Unidentifiable truncation falls through to outer validation. A malformed recognized body, unsupported NDR or capacity below 36 gets status 4. Malformed-body handling is a local policy, pending comparison to generated MIG stubs. Missing measurements or unresolved bindings get 46. Errors end after NDR plus signed i32 status. Success adds a u32 count and exactly that many words, with no padding or capacity-sized allocation.

The revision thresholds in words are 36, 38, 42, 84, 86, 87, 89 and 93. Support stops at revision 1. Capacities 36–37 select revision 0. Any larger capacity selects revision 1 and requires an authoritative footprint. No silent downgrade when it is missing. The base data is u64 virtual bytes at offset 0, signed i32 region count and page size at 8 and 12, then sixteen u64 fields from offset 16 through 136. Revision 1 appends u64 phys_footprint at 144. Flavor 22 leaves the three volatile slots zero as in task.c. Flavor 23 requires the actual volatile query results. Higher revisions, compatibility workarounds and generated MIG framing are outside this adapter. A 93-word caller may rely on later fields, so verify its behavior with the returned 38-word count.

## PC checks before enabling

1. Compare disabled and enabled runs with the existing guest registry and unrelated task queries. Confirm no files or new handlers are active by default. Replay the captured request with incomplete measurements and verify a 12-byte refusal.
2. With a verified producer, allocate a known anonymous range in Hello. Record the guest baseline and query both flavors. Check virtual growth before touch. Touch one guest page at a time, then dirty private file pages, create a real alias and remove it. Compare observed transitions with the producer, including no duplicate frame charge. Separate unrelated allocations from the test.
3. Protect a middle range, restore protection, mark purgeable objects volatile and back, deallocate a portion then the remainder. Check release and peak persistence. Exercise a failed overwrite, a rollback and a forced feed gap. No bogus success should survive loss of evidence.
4. Compare actual reply bytes, count and displayed gauge with the independently measured numbers. Check pause beyond TTL, resumption, fork, exec, exit and PID reuse. Require refusal for the old right. Measure debugger latency with realistic registry sizes. Leave disabled if a necessary source or client compatibility check fails.

## Reproduction

Run from the repository root with Python 3.12. No external dependencies.

```sh
python3 tests/arm64-task-metrics-test.py
python3 tests/arm64-task-metrics-test.py --bench
```

The remote contributor recorded these reference measurements on Linux with Python 3.12.16. The suite ran 22 tests including 5,000 seeded grid-model steps, independent reply fixtures, spawned publication and atomic rotation. The benchmark uses seed 273405. Times are median wall milliseconds across three trials. Peak KiB are incremental traced Python allocations from a separate run, excluding prepared fixtures. The IPC test uses one live registry row, a fixed injected clock and a real temporary directory. No PC or UI performance was measured.

| Workload | ms | Peak KiB |
|---|---:|---:|
| 10,000 shuffled disjoint mappings | 41.64 | 6020.55 |
| 20,000 middle map/unmap pairs among 10,000 entries | 189.86 | 11.11 |
| 100,000 idle ledger snapshots with 10,000 entries | 120.70 | 6.55 |
| 500 validated snapshot reads | 125.21 | 45.61 |
