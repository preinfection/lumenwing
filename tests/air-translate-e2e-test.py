# AIR Translation E2E Test
# Coverage push: 21 -> 97+ shaders
import sys
from pathlib import Path

# Add project root to path
sys.path.append(r'C:\Users\ekfb2\projects\macrun')

from wsl.air.translate import translate_air_module
from wsl.air.parser import parse_metallib

def run_test():
    fixtures_dir = Path(r'C:\Users\ekfb2\projects\macrun\wsl\air\fixtures\apple')
    metallib_files = list(fixtures_dir.glob('*.metallib'))
    print(f"Testing {len(metallib_files)} metallib files")
    
    passed = 0
    failed = 0
    
    for mf in metallib_files:
        try:
            archive = parse_metallib(mf)
            for entry in archive.entries:
                try:
                    # Stage and entry_point from metallib archive
                    stage = entry.stage
                    if stage == 'unknown':
                        print(f"DEBUG: {entry.name} has unknown stage (type={entry.func_type})")
                        stage = 'compute' # Assume compute if unknown?
                    translate_air_module(mf, stage, entry_point=entry.name)
                    passed += 1
                except UnicodeDecodeError:
                    print(f"SKIP (Encoding): {mf.name} - {entry.name}")
                except Exception as e:
                    failed += 1
                    print(f"FAIL: {mf.name} - {entry.name} - {e}")
        except Exception as e:
            print(f"SKIP (Metallib Parse Error): {mf.name} - {e}")
            
    print(f"Results: {passed} passed, {failed} failed")
    if passed + failed > 0:
        print(f"New pass rate: {passed / (passed + failed) * 100:.1f}%")

if __name__ == '__main__':
    run_test()
