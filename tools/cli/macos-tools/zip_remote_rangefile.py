import sys, urllib.request, time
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
