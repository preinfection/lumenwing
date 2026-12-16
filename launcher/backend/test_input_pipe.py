"""Windows with Ubuntu-24.04. Standalone 100-event pipe smoke test without touching Xcode."""
from pathlib import Path
import sys,tempfile,subprocess,json
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'windows'))
from wsl_input import WslInput
test="""
import socket,secrets,struct,json,sys
from pathlib import Path
with socket.socket() as sock:
 sock.bind(('127.0.0.1',0));sock.listen();sock.settimeout(30)
 t=secrets.token_bytes(32)
 Path(sys.argv[1]).write_text(json.dumps(dict(version=1,port=sock.getsockname()[1],host='127.0.0.1',token=t.hex(),source_epoch=71)))
 print('ready',flush=True)
 peer,_=sock.accept()
 with peer:
  with peer.makefile('rb') as r:
   assert r.read(32)==t
   for i in range(1,101):
    data=json.loads(r.read(struct.unpack('!I',r.read(4))[0]))
    assert data==dict(event='mouse-moved',source_epoch=71,x=i,transport_sequence=i)
    peer.sendall(b'Y')
 print('100 events verified')
"""
with tempfile.TemporaryDirectory() as d:
 p=Path(d)/'test.json'
 s=subprocess.Popen(['wsl.exe','-d','Ubuntu-24.04','-u','root','--exec','python3','-IB','-c',test,'/mnt/'+p.drive[0].lower()+p.as_posix()[2:]],stdout=subprocess.PIPE)
 assert s.stdout.readline().strip()==b'ready'
 c=WslInput(p,71)
 try:
  for i in range(1,101):c.send(dict(event='mouse-moved',source_epoch=71,x=i))
 finally:c.close()
 print(s.communicate(timeout=5));assert s.returncode==0
