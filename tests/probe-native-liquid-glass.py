"""Capture an isolated real NSGlassEffectView over a changing backdrop.

An emitted commit is a producer milestone. Replay and pixel validation are
separate from this command; a successful capture does not prove glass fidelity.
"""
import argparse
import json
import os
import runpy
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--frames', type=int, default=2, help='number of backdrop frames to capture')
    args = parser.parse_args()
    if not 2 <= args.frames <= 2000:
        parser.error('--frames must be between 2 and 2000')
    out = args.out.resolve()
    out.mkdir(parents=True)
    tests = Path(__file__).resolve().parent
    fixture = runpy.run_path(str(tests / 'arm64-ca-companion-test.py'))
    for name in ('LUMENWING_LIVE_DIR', 'LUMENWING_INPUT_DIR', 'LUMENWING_CA_VIEW_DIR',
                 'LUMENWING_NATIVE_CAPTURE_REQUEST', 'LUMENWING_CHECKPOINT',
                 'LUMENWING_EXTRA_ROOT', 'LUMENWING_WRITABLE_ROOT'):
        os.environ.pop(name, None)
    captures = out / 'source-commits'
    os.environ['LUMENWING_CA_CAPTURE_DIR'] = str(captures)
    result = fixture['source_guest'](
        fixture['native'].RAW + f'\n#define GLASS_FRAMES {args.frames}\n'
        + (tests / 'native-liquid-glass-fixture.c').read_text(),
        ['_dlopen', '_dlsym'], memory_mb=2048)
    (out / 'producer-trace.json').write_text(json.dumps(result, indent=1, default=str))
    print(result.get('stdout', ''), end='')
    print(result.get('error') or f"Guest exit: {result.get('exitCode')}")
    records = [json.loads(path.read_text()) for path in captures.glob('*-commit.json')]
    mapped = sorted({item['context'] for item in records if item.get('window_mapping')})
    print(f'Saved {len(records)} commits. Contexts with window mappings: {mapped}')
    return 0 if result.get('exitCode') == 42 and len(records) >= args.frames else 2


if __name__ == '__main__':
    raise SystemExit(main())
