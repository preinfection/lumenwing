"""Keep the known working Python host; omit its console, not its GUI window."""
import json,subprocess,sys
from pathlib import Path
config=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
with open(config['stdout'],'xb') as stdout,open(config['stderr'],'xb') as stderr:
    child=subprocess.Popen([sys.executable,*config['arguments']],stdin=subprocess.DEVNULL,
        stdout=stdout,stderr=stderr,creationflags=subprocess.CREATE_NO_WINDOW,close_fds=True)
print(child.pid)
