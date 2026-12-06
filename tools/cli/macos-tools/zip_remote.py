"""List or stream one member of a remote zip (Apple .ipsw) using HTTP Range requests: constant memory, writes straight to disk.
Usage: zip_remote.py URL list | zip_remote.py URL get MEMBER OUTFILE"""
import sys, zipfile, urllib.request, shutil, os, time

class RangeFile:
    def __init__(self, url):
        self.url, self.pos = url, 0
        r = urllib.request.urlopen(urllib.request.Request(url, method='HEAD'))
        self.size = int(r.headers['Content-Length'])
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos
    def read(self, n=-1):
        if n is None or n < 0: n = self.size - self.pos
        n = min(n, self.size - self.pos)
        if n <= 0: return b''
        for attempt in range(8):
            try:
                req = urllib.request.Request(self.url, headers={'Range': f'bytes={self.pos}-{self.pos + n - 1}'})
                data = urllib.request.urlopen(req, timeout=60).read()
                break
            except Exception as e:
                print('retry', attempt, e, file=sys.stderr); time.sleep(3 * (attempt + 1))
        else: raise IOError('range read failed')
        self.pos += len(data); return data

url, cmd = sys.argv[1], sys.argv[2]
z = zipfile.ZipFile(RangeFile(url))
if cmd == 'list':
    for i in sorted(z.infolist(), key=lambda i: -i.file_size)[:int(os.environ.get('TOP', '40'))]:
        print(f'{i.file_size/2**30:8.2f} GB  method={i.compress_type}  {i.filename}')
else:
    member, out = sys.argv[3], sys.argv[4]
    info = z.getinfo(member); total = info.file_size; done = 0; t0 = time.time(); last = 0
    with z.open(info) as src, open(out + '.part', 'wb') as dst:
        while True:
            b = src.read(8 << 20)
            if not b: break
            dst.write(b); done += len(b)
            if time.time() - last > 30:
                last = time.time(); print(f'PROGRESS {done/2**30:.2f}/{total/2**30:.2f} GB {done/2**20/(last-t0):.1f} MB/s', flush=True)
    os.rename(out + '.part', out); print('DONE', out, done)
