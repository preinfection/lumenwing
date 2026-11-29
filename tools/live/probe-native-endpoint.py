"""Verify WSL can reach this owned server without opening its graphics session."""
import json,socket,sys,time
from pathlib import Path
deadline=time.monotonic()+15
while True:
    try:config=json.loads(Path(sys.argv[1]).read_text());break
    except FileNotFoundError:
        if time.monotonic()>=deadline:raise
        time.sleep(.05)
with socket.create_connection((config['host'],config['port']),timeout=3) as peer:
    # Deliberately invalid authentication leaves the one graphics session free.
    peer.sendall(bytes(32))
print('Owned native server reachable from WSL')
