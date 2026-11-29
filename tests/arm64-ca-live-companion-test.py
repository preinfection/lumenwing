"""Two actual guests: native source updates after each native rendered frame.

OWN CALayer fixture only; no window/Xcode/input. Keep two small guest slots
free. Host gates source progress on actual receiver receipts, not fake ACKs.
"""
import hashlib,json,os,subprocess,sys,tempfile,time,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
class LiveNative(unittest.TestCase):
    def test_changed_commits_arrive_after_prior_frame_in_one_native_context(self):
        output=os.environ.get('LUMENWING_COMPANION_TEST_OUT');temp=None if output else tempfile.TemporaryDirectory()
        out=Path(output or temp.name);out.mkdir(parents=True,exist_ok=True)
        producer_out=out/'producer';receiver_out=out/'companion'
        env=dict(os.environ,LUMENWING_COMPANION_TEST_OUT=str(producer_out),LUMENWING_COMPANION_TEST_PRODUCER_ONLY='1',
                 LUMENWING_COMPANION_TEST_FRAME_GATE=str(receiver_out))
        producer_log=(out/'producer.log').open('wb');receiver_log=(out/'companion.log').open('wb')
        producer=subprocess.Popen([sys.executable,str(ROOT/'tests/arm64-ca-companion-test.py')],env=env,stdout=producer_log,stderr=subprocess.STDOUT)
        receiver=None
        try:
            deadline=time.monotonic()+90;first=producer_out/'source-commits/0-commit.json'
            while not first.exists():
                self.assertIsNone(producer.poll(),'Own producer ended before its first actual commit')
                self.assertLess(time.monotonic(),deadline);time.sleep(.05)
            manifest=json.loads(first.read_text())
            receiver=subprocess.Popen([sys.executable,str(ROOT/'wsl/arm64_ca_companion.py'),'--source',str(first.parent),
                '--out',str(receiver_out),'--context',str(manifest['context']),'--width','64','--height','48',
                '--max-commits','3','--wall-seconds','180','--source-label','OWN LIVE CALAYER COLOUR TEST (no window, not Xcode)'],
                stdout=receiver_log,stderr=subprocess.STDOUT)
            self.assertEqual(receiver.wait(timeout=200),0)
            self.assertEqual(producer.wait(timeout=90),0)
            frames=[json.loads((receiver_out/f'frame-{n}-receipt.json').read_text()) for n in (1,2,3)]
            self.assertEqual(frames[0]['sha256'],frames[2]['sha256']);self.assertNotEqual(frames[0]['sha256'],frames[1]['sha256'])
            self.assertEqual({f['source_epoch'] for f in frames},{producer.pid})
            events=[json.loads(line) for line in (receiver_out/'commits.jsonl').read_text().splitlines()]
            acks=[e for e in events if e['action']=='native-ack']
            staged=[e for e in events if e['action']=='staged']
            self.assertEqual(len(acks),3);self.assertEqual(len(staged),3)
            for n in (1,2):self.assertGreater(staged[n]['staged_at'],acks[n-1]['ack_at'])
            gates=[json.loads(line) for line in (producer_out/'source-gates.jsonl').read_text().splitlines()]
            self.assertEqual(len(gates),3)
            status=json.loads((receiver_out/'status.json').read_text())
            self.assertEqual({f['address_relocations']['native_context'] for f in frames},{status['native_context']})
            arrival_proof=[]
            for n in (1,2):
                prior_frame=(receiver_out/f'frame-{n}-receipt.json').stat().st_mtime_ns
                next_commit=(first.parent/f'{n}-commit.json').stat().st_mtime_ns
                self.assertGreater(next_commit,prior_frame)
                arrival_proof.append(dict(prior_frame_mtime_ns=prior_frame,next_source_commit_mtime_ns=next_commit))
            self.assertEqual(status['commits'],3);self.assertEqual(status['frames'],3)
            self.assertEqual(status['status'],'completed')
            for f in frames:self.assertEqual(hashlib.sha256((receiver_out/'frames'/f['frame']).read_bytes()).hexdigest(),f['sha256'])
            (out/'verification.json').write_text(json.dumps(dict(source='Own real CALayer, no window/Xcode',producer_pid=producer.pid,
                receiver_pid=receiver.pid,native_context=status['native_context'],frames=[f['sha256'] for f in frames],source_gates=gates,arrival_proof=arrival_proof,
                staged_at=[e['staged_at'] for e in staged],native_ack_at=[e['ack_at'] for e in acks]),indent=1))
        finally:
            # Only direct own subprocesses, never a source owned by someone else.
            for child in (producer,receiver):
                if child is not None and child.poll() is None:
                    child.terminate()
                    try:child.wait(timeout=6)
                    except subprocess.TimeoutExpired:child.kill();child.wait()
            producer_log.close();receiver_log.close()
            if temp:temp.cleanup()
if __name__=='__main__':unittest.main()
