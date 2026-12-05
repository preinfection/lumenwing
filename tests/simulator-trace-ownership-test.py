"""An escaping forked-child host error leaves the root CLI trace intact."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
FORK_FAILURE = '''
import errno
import importlib.util
import json
import os
from pathlib import Path
import sys

runtime, output = map(Path, sys.argv[1:])
sys.path.insert(0, str(runtime.parent))
spec = importlib.util.spec_from_file_location('test_runtime', runtime)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
original = {'status': 'original root trace'}
output.write_text(json.dumps(original))
root = os.getpid()

def fail_in_child(*args, **kwargs):
    pid = os.fork()
    if not pid:
        raise OSError(errno.ENOMEM, os.strerror(errno.ENOMEM))
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 2
    assert json.loads(output.read_text()) == original
    child = json.loads(output.with_name(f'{output.name}.child-{pid}').read_text())
    assert child['status'] == 'blocked' and f'Errno {errno.ENOMEM}' in child['error']
    return {'status': 'completed', 'exitCode': 0}

module.run_image = fail_in_child
os.environ.pop('LUMENWING_SPAWN_CHILDREN', None)
sys.argv = [str(runtime), 'test-argv', '--trace', str(output)]
status = module.main()
if os.getpid() != root:
    os._exit(status)
sys.exit(status)
'''


@unittest.skipUnless(hasattr(os, 'fork'), 'requires fork')
class TraceOwnership(unittest.TestCase):
    def test_child_host_failure_has_its_own_cli_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            trace = Path(directory) / 'trace.json'
            result = subprocess.run([sys.executable, '-c', FORK_FAILURE,
                                     str(ROOT / 'wsl/arm64-experiment.py'), str(trace)],
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(trace.read_text()), {'status': 'completed', 'exitCode': 0})


if __name__ == '__main__':
    unittest.main(verbosity=2)
