#!/usr/bin/env python3
"""Measure dyld open and runtime lookup latency on a provisioned Apple cache."""

import argparse
import gc
import importlib.util
import json
from pathlib import Path
import statistics
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
HOST_CACHE = Path('/root/macrun-tools/runtime-assets/dyld-cache/dyld_shared_cache_arm64e')


def load(path, label):
    spec = importlib.util.spec_from_file_location('latency_cache_' + label, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def time_call(call, *args):
    wall = time.perf_counter_ns()
    cpu = time.process_time_ns()
    result = call(*args)
    return result, dict(wall_ms=(time.perf_counter_ns() - wall) / 1e6,
                        cpu_ms=(time.process_time_ns() - cpu) / 1e6)


def report(samples):
    return dict(samples=samples, median={key: statistics.median(row[key] for row in samples)
                                         for key in ('wall_ms', 'cpu_ms')})


def open_cache(module, path, rebuild=False):
    options = {}
    if rebuild and hasattr(module, '_CATALOG_INDEX'):
        module._CATALOG_INDEX.clear()
        options['persistent_index'] = False
    with module.Cache(path, **options):
        pass


def hot_operations(module, path, results, repeat):
    answers = {}
    with module.Cache(path) as cache:
        addresses = list(cache.images.values())[:repeat]
        aliases = list(cache.aliases)[:repeat]
        # Each page has a real slide chain. Avoid assuming every cache mapping is slid.
        pages = []
        for mapping in cache.mappings:
            if mapping.slide is not None:
                for index, offset in enumerate(mapping.slide.starts):
                    if offset != 0xffff:
                        pages.append((mapping, index, True))
                    if len(pages) >= repeat:
                        break
            if len(pages) >= repeat:
                break
        operations = {
            'canonical_alias': (cache.canonical, [(alias,) for alias in aliases]),
            'mach_o_header_read': (cache.read, [(address, 512) for address in addresses]),
            'real_slide_page_decode': (cache.page, pages),
        }
        for name, (call, inputs) in operations.items():
            if inputs:
                observations = [time_call(call, *args) for args in inputs]
                answers[name] = [answer for answer, _ in observations]
                results[name] = report([timing for _, timing in observations])
        symbol = ('/usr/lib/libSystem.B.dylib', '_getpid')
        if cache.lookup(*symbol) is not None:
            observations = [time_call(cache.lookup, *symbol) for _ in range(repeat)]
            answers['export_lookup'] = [answer for answer, _ in observations]
            results['export_lookup'] = report([timing for _, timing in observations])
        if pages:
            from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, Uc
            machine = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
            pager = module.Pager(cache, machine)
            groups = {}
            for mapping, index, _ in pages:
                address = mapping.address + index * mapping.slide.page_size
                group = mapping.address + (address - mapping.address) // pager.map_chunk * pager.map_chunk
                groups.setdefault(group, address)
            pager.unsigned_auth = True
            observations = [time_call(pager.ensure, address, 1) for address in groups.values()]
            answers['guest_page_fault'] = [bytes(machine.mem_read(address, 64)) for address in groups.values()]
            results['guest_page_fault'] = report([timing for _, timing in observations])
    gc.collect()
    return answers


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, default=HOST_CACHE)
    parser.add_argument('--baseline', type=Path, help='alternate implementation for an interleaved comparison')
    parser.add_argument('--repeats', type=int, default=9)
    args = parser.parse_args()
    if not 3 <= args.repeats <= 30:
        parser.error('--repeats must be between 3 and 30')
    sys.path[:0] = [str(ROOT / 'wsl'), '/root/macrun-tools/arm64-deps']
    paths = {'current': ROOT / 'wsl/dyld_cache.py'}
    if args.baseline:
        paths['baseline'] = args.baseline
    modules = {label: load(path, label) for label, path in paths.items()}
    results = {label: {} for label in modules}
    catalogs = {}
    for label, module in modules.items():
        cache, timing = time_call(module.Cache, args.cache)
        with cache:
            catalogs[label] = dict(images=cache.images.copy(), aliases=cache.aliases.copy())
        results[label]['first_open'] = timing
    if args.baseline and catalogs['baseline'] != catalogs['current']:
        raise ValueError('shared-cache catalogs differ across implementations')

    for phase in ('warm_open_close', 'rebuild_metadata_open_close'):
        samples = {label: [] for label in modules}
        for iteration in range(args.repeats):
            ordered = tuple(modules) if iteration % 2 == 0 else tuple(reversed(modules))
            for label in ordered:
                module = modules[label]
                _, timing = time_call(open_cache, module, args.cache, phase == 'rebuild_metadata_open_close')
                samples[label].append(timing)
        for label, times in samples.items():
            results[label][phase] = report(times)

    answers = {label: hot_operations(module, args.cache, results[label], 41)
               for label, module in modules.items()}
    if args.baseline and answers['baseline'] != answers['current']:
        raise ValueError('hot operation results differ across implementations')
    print(json.dumps(dict(cache=str(args.cache), images=len(catalogs['current']['images']),
                          aliases=len(catalogs['current']['aliases']), results=results), indent=2))


if __name__ == '__main__':
    main()
