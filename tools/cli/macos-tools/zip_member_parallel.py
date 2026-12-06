"""Download one STORED member of a remote zip in N parallel HTTP ranges straight into OUT (os.pwrite, constant memory, resumable via OUT.parts).
Usage: zip_member_parallel.py URL MEMBER OUT [N]"""
import sys, os, json, time, struct, threading, zipfile, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
url, member, out = sys.argv[1:4]; n = int(sys.argv[4]) if len(sys.argv) > 4 else 16

def get(a, b):
    return urllib.request.urlopen(urllib.request.Request(url, headers={'Range': f'bytes={a}-{b}'}), timeout=60)

state_path = out + '.parts'
if os.path.exists(state_path):
    st = json.load(open(state_path))
else:
    from zip_remote_rangefile import RangeFile
    info = zipfile.ZipFile(RangeFile(url)).getinfo(member)
    assert info.compress_type == 0, 'member is compressed'
    h = get(info.header_offset, info.header_offset + 29).read()
    nl, el = struct.unpack('<HH', h[26:30]); start = info.header_offset + 30 + nl + el; size = info.file_size
    step = -(-size // n)
    st = dict(start=start, size=size, parts=[[i * step, min(size, (i + 1) * step), i * step] for i in range(n)])
    json.dump(st, open(state_path, 'w'))
fd = os.open(out, os.O_WRONLY | os.O_CREAT); lock = threading.Lock(); errors = []

def worker(p):
    while p[2] < p[1]:
        try:
            r = get(st['start'] + p[2], st['start'] + p[1] - 1)
            while p[2] < p[1]:
                b = r.read(1 << 20)
                if not b: break
                os.pwrite(fd, b, p[2]); p[2] += len(b)
        except Exception as e:
            errors.append(str(e)); time.sleep(5)

ts = [threading.Thread(target=worker, args=(p,), daemon=True) for p in st['parts']]
[t.start() for t in ts]; t0 = time.time(); d0 = sum(p[2] - p[0] for p in st['parts'])
while any(t.is_alive() for t in ts):
    time.sleep(30)
    done = sum(p[2] - p[0] for p in st['parts'])
    with lock: json.dump(st, open(state_path, 'w'))
    print(f'PROGRESS {done/2**30:.2f}/{st["size"]/2**30:.2f} GB {(done-d0)/2**20/(time.time()-t0):.1f} MB/s errors={len(errors)}', flush=True)
os.close(fd)
if sum(p[2] - p[0] for p in st['parts']) == st['size']:
    os.remove(state_path); print('DONE', out, st['size'], flush=True)
else: print('INCOMPLETE', errors[-3:], flush=True)
