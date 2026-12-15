"""Timed preflight plus one decision. Exclude fork, exec and reporter overhead."""
import json
import math
import os
from pathlib import Path
import random
import sys
import tempfile
import time
import tracemalloc
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tests/spawn-audit'))
from support import cleanup, fixture, request
import arm64_spawn_trace as trace

SEED, RUNS, EXTRA = 173091, 100, 5


def measure(root, actions, enabled):
    folder = root/'audit'
    folder.mkdir(mode=0o700)
    env = {'LUMENWING_SPAWN_AUDIT_DIR': str(folder)} if enabled else {}
    with patch.dict(os.environ, env, clear=True):
        p = fixture(root)
        p.files[3] = dict(handle=None)
        req = request()
        def once():
            error = p.check_file_actions(actions, forked=True)
            if p._audit:
                p._audit.decision(actions, req, error=error)
            if error:
                raise AssertionError(error)
        once()
        path = folder/trace.NAME
        initial = path.stat().st_size if path.exists() else 0
        wall, cpu = [], []
        for _ in range(RUNS):
            a = time.perf_counter_ns()
            b = time.process_time_ns()
            once()
            cpu.append(time.process_time_ns()-b)
            wall.append(time.perf_counter_ns()-a)
        total = (path.stat().st_size if path.exists() else 0)-initial
        found = 0
        if path.exists():
            with path.open('rb') as f:
                f.seek(initial)
                for line in f:
                    if line.strip():
                        try:
                            found += json.loads(line)['phase'] == 'decision'
                        except (ValueError, KeyError):
                            pass
        peaks = []
        for _ in range(EXTRA):
            tracemalloc.start()
            once()
            peaks.append(tracemalloc.get_traced_memory()[1])
            tracemalloc.stop()
        cleanup(p.kernel)
        def pair(values):
            return '/'.join(f'{sorted(values)[math.ceil(q*len(values))-1]/1000:.2f}' for q in (.5, .95))
        print('|', len(actions), '|', 'on' if enabled else 'off', '|', pair(wall), '|', pair(cpu),
              '|', max(peaks), '|', total, '|', RUNS-found if enabled else '-', '|')


if __name__ == '__main__':
    rng = random.Random(SEED)
    print('| Actions | Trace | Wall µs | CPU µs | Peak B | Trace B | Lost |')
    print('|---|---|---|---|---|---|---|')
    for n in (0, 1, 8, 64, 512):
        cases = [('inherit', 3), ('dup2', 3, 8), ('chdir', '.'), ('open', 7, 'f', 0, 0)]
        actions = [rng.choice(cases) for _ in range(n)]
        for enabled in (False, True):
            with tempfile.TemporaryDirectory() as d:
                measure(Path(d), actions, enabled)
