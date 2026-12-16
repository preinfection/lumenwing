"""Small in-memory HTTPS fixtures. No Apple download or mount needed."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib

import restore
import restore_ranges as rr


class Response(io.BytesIO):
    def __init__(self, data, headers, status=206):
        super().__init__(data)
        self.status = status
        self.headers = headers


class RestoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.images = [b'AEA1' + bytes([n])*21 for n in range(3)]
        self.archive = b''.join(b'unneeded' + data for data in self.images)
        self.spec = dict(archiveBytes=len(self.archive), etag='"abc"',
                         FirmwareURL='https://updates.cdn-apple.com/test',
                         members=[dict(component=f'{i}.dmg.aea', bytes=len(data),
                                       dataOffset=self.archive.index(data),
                                       crc32=f'{zlib.crc32(data):08x}',
                                       sha384=hashlib.sha384(data).hexdigest())
                                  for i, data in enumerate(self.images)])
        self.member = self.spec['members'][0]
        self.requests = []
        self.enterContext(patch.object(rr, 'open_range', self.request))
        self.enterContext(patch.object(rr.time, 'sleep'))
        self.enterContext(patch.object(rr, 'BLOCK', 12))
        self.enterContext(patch.object(rr, 'CHUNK', 6))
        self.enterContext(redirect_stdout(io.StringIO()))

    def request(self, req, timeout):
        self.assertEqual(req.get_header('If-match'), self.spec['etag'])
        self.assertEqual(req.get_header('Accept-encoding'), 'identity')
        start, end = map(int, req.get_header('Range')[6:].split('-'))
        self.requests.append((start, end))
        return Response(self.archive[start:end+1], {
            'Content-Range': f'bytes {start}-{end}/{len(self.archive)}',
            'Content-Length': str(end-start+1), 'ETag': self.spec['etag']})

    def fetch(self):
        return rr.download(self.spec, self.member, self.root, lambda n, phase: None)

    def test_cached_prefix_is_not_network_traffic(self):
        target = self.root/self.member['component']
        target.write_bytes(self.images[0][:5])
        samples = []
        rr.download(self.spec, self.member, self.root, lambda n, phase: samples.append((n, phase)))
        self.assertEqual(samples[:2], [(5, 'cache'), (5, 'download')])
        self.assertEqual(samples[-1], (25, 'download'))
        samples.clear()
        rr.download(self.spec, self.member, self.root, lambda n, phase: samples.append((n, phase)))
        self.assertTrue(all(phase == 'cache' for _, phase in samples))
        self.assertEqual(samples[-1][0], 25)

    def test_pinned_total(self):
        spec = json.loads((restore.HERE/'sources.json').read_text())['macOS']
        rr.validate(spec)
        required = sum(m['bytes'] for m in spec['members'])
        self.assertEqual(required, 14998831104)
        self.assertEqual(spec['archiveBytes']-required, 10596838399)

    def test_short_read_and_cached_prefix(self):
        (self.root/self.member['component']).write_bytes(self.images[0][:5])
        def short(req, timeout):
            response = self.request(req, timeout)
            if len(self.requests) == 1:
                response.truncate(7)
            return response
        with patch.object(rr, 'open_range', short):
            self.assertEqual(self.fetch().read_bytes(), self.images[0])
        self.assertEqual(self.requests, [(13,24), (20,31), (32,32)])
        self.requests.clear()
        self.fetch()
        self.assertFalse(self.requests)

    def test_invalid_responses_rejected_before_body(self):
        for status, changes in [(200, {}), (206, {'Content-Range':'bytes 8-19/100'}),
                                (206, {'ETag':'new'}), (206, {'Content-Encoding':'gzip'}),
                                (206, {'Content-Length':'1000'})]:
            def wrong(req, timeout):
                response = self.request(req, timeout)
                response.status = status
                response.headers.update(changes)
                response.read = lambda n: self.fail('Read unwanted body')
                return response
            with patch.object(rr, 'open_range', wrong), self.assertRaises(ValueError):
                self.fetch()

    def test_corrupt_digest_or_crc_rejected(self):
        for key in ('sha384','crc32'):
            with patch.dict(self.member, {key:'bad'}), self.assertRaises(ValueError):
                self.fetch()
            self.assertFalse((self.root/self.member['component']).exists())

    def test_resume_does_not_follow_symlinks(self):
        original = self.root/'kept'
        original.write_bytes(b'important')
        (self.root/self.member['component']).symlink_to(original)
        with self.assertRaises(OSError):
            self.fetch()
        self.assertEqual(original.read_bytes(), b'important')

    def test_existing_install_prevents_request(self):
        with patch.object(restore,'macos_missing',return_value=False), self.assertRaises(FileExistsError):
            restore.restore(None,self.root,False)
        self.assertFalse(self.requests)

    def test_auto_and_local_import(self):
        (self.root/'sources.json').write_text(json.dumps({'macOS':self.spec}))
        self.enterContext(patch.object(restore,'HERE',self.root))
        self.enterContext(patch.object(restore.shutil,'which',return_value=True))
        self.enterContext(patch.object(restore.shutil,'disk_usage')).return_value.free = 100*1024**3
        self.enterContext(patch.object(restore,'macos_missing',return_value=True))
        def mount(image, temp, mounts):
            return image.read_bytes()
        self.enterContext(patch.object(restore,'mount',mount))
        stage = self.enterContext(patch.object(restore,'system_files'))
        cancel = self.root/'cancel'
        cancel.touch()
        with self.assertRaises(InterruptedError):
            restore.restore(None,self.root,False,cancel)
        self.assertFalse(self.requests)
        with rr.workspace(self.root, self.spec) as cache:
            (cache/self.member['component']).write_bytes(self.images[0][:5])
            (cache/self.spec['members'][1]['component']).write_bytes(self.images[1])
        output = io.StringIO()
        with redirect_stdout(output):
            restore.restore(None,self.root,False)
        self.assertIn('LW_RANGE 5 75 0 download', output.getvalue())
        self.assertIn('LW_RANGE 50 75 20 mount', output.getvalue())
        self.assertTrue(output.getvalue().endswith('LW_RANGE 75 75 45 stage\n'))
        stage.assert_called_once_with(self.images[0],self.images[2],self.images[1],check=False)
        self.assertEqual(b''.join(self.archive[a:b+1] for a,b in self.requests),self.images[0][5:]+self.images[2])
        self.assertFalse(list(self.root.rglob('*.aea')))
        self.requests.clear()
        stage.reset_mock()
        local = self.root/'local.ipsw'
        with zipfile.ZipFile(local, 'w') as z:
            for m,data in zip(self.spec['members'],self.images):
                z.writestr(m['component'],data)
        restore.restore(local,self.root,False)
        stage.assert_called_once_with(self.images[0],self.images[2],self.images[1],check=False)
        self.assertFalse(self.requests)
        self.assertTrue(local.is_file())


if __name__=='__main__':
    unittest.main()
