"""Send viewer input over an inherited pipe to the guest-local authenticated relay."""
from collections import deque
from contextlib import suppress
import json
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time


# First launch can thrash the WSL disk long enough to delay a one-byte ACK.
# Keep the pipe deadline beyond the guest deadline so the child reports first.
ACK_SECONDS = 90


class WslInput:
    def __init__(self, descriptor, epoch):
        def linux_path(p):
            p = Path(p).absolute()
            if len(p.drive) != 2 or p.drive[1] != ':':
                raise ValueError('Expected a local drive for the input relay')
            return '/mnt/' + p.drive[0].lower() + p.as_posix()[2:]
        command = ['wsl.exe', '-d', 'Ubuntu-24.04', '-u', 'root', '--exec',
                   'python3', '-IB', linux_path(__file__), linux_path(descriptor), str(epoch)]
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
        self.replies = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        try:
            self._expect(b'ready', 20)
        except Exception:
            self.close()
            raise

    def _reader(self):
        try:
            with self.process.stdout as stream:
                for line in stream:
                    self.replies.put(line.strip())
        except OSError:
            pass
        finally:
            self.replies.put(None)

    def _expect(self, reply, timeout):
        try:
            actual = self.replies.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError('The WSL input relay timed out') from None
        if actual != reply:
            raise ConnectionError('The WSL input relay disconnected')

    def send(self, record):
        data = json.dumps(record, separators=(',', ':')).encode('ascii')
        if len(data) > 8100:
            raise ValueError('Oversized input event')
        self.process.stdin.write(data + b'\n')
        self.process.stdin.flush()
        self._expect(b'ok', ACK_SECONDS + 10)

    def cancel(self):
        if self.process.poll() is None:
            with suppress(OSError):
                self.process.terminate()

    def close(self):
        with suppress(OSError):
            self.process.stdin.close()
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.cancel()
            with suppress(subprocess.TimeoutExpired, OSError):
                self.process.wait(timeout=3)
        except OSError:
            self.cancel()
        # The reader owns stdout. Never wait on its buffered read lock here.


class ViewerInput:
    """Single ordered sender. A slow guest must not block display receipts."""
    def __init__(self, descriptor, epoch, log):
        self.descriptor, self.epoch, self.log = descriptor, epoch, log
        self.pending = deque()
        self.condition = threading.Condition()
        self.stopped = False
        self.active = None
        self.thread = threading.Thread(target=self._run, name='viewer-input', daemon=True)
        self.thread.start()

    def submit(self, record, sequence):
        if record['source_epoch'] != self.epoch:
            raise ValueError('Stale viewer input')
        with self.condition:
            if self.stopped:
                return
            # Coalesce adjacent hover events only, never keys, clicks or drags.
            if self.pending and record['event'] == 'mouse-moved':
                last = self.pending[-1][0]
                if last['event'] == 'mouse-moved' and last['window'] == record['window']:
                    self.pending.pop()
            if len(self.pending) >= 512:
                if record['event'] == 'mouse-moved':
                    return
                self.pending.clear()
                print('Input backlog discarded. Release held keys and retry.', file=sys.stderr, flush=True)
            self.pending.append((record, sequence))
            self.condition.notify()

    def _run(self):
        client = None
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.stopped or self.pending)
                    if self.stopped:
                        return
                    record, sequence = self.pending.popleft()
                try:
                    if client is not None and client.process.poll() is not None:
                        client.close()
                        client = None
                    if client is None:
                        # WslInput validates loopback and the original epoch on every open.
                        client = WslInput(self.descriptor, self.epoch)
                        with self.condition:
                            if self.stopped:
                                return
                            self.active = client
                    client.send(record)
                except (OSError, EOFError, ValueError, subprocess.SubprocessError) as exc:
                    # A lost ACK does not mean the click was lost. Never replay it.
                    # Drop stale queued input and reopen on the next fresh event.
                    with self.condition:
                        self.pending.clear()
                        self.active = None
                        if self.stopped:
                            return
                    print('Input interrupted (%s). Retrying on next input.' % type(exc).__name__,
                          file=sys.stderr, flush=True)
                    if client is not None:
                        client.close()
                        client = None
                    continue
                if self.log:
                    try:
                        with self.log.open('a') as stream:
                            stream.write(json.dumps(dict(record, presentation_sequence=sequence,
                                                         sent_ns=time.time_ns())) + '\n')
                    except OSError as exc:
                        print('Input logging disabled:', exc, file=sys.stderr, flush=True)
                        self.log = None
        finally:
            if client is not None:
                client.close()

    def close(self):
        with self.condition:
            self.stopped = True
            self.pending.clear()
            active = self.active
            self.condition.notify()
        if active is not None:
            active.cancel()
        self.thread.join(2)


def relay(descriptor, epoch):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
    from arm64_input_stream import InputClient
    # Use a single validated snapshot of the descriptor. Never follow an
    # address from a Windows file to another machine.
    config = json.loads(descriptor.read_bytes())
    if config.get('host') != '127.0.0.1' or config.get('source_epoch') != epoch:
        raise ValueError('Expected a guest-local input endpoint for this session')
    client = InputClient.from_config(config)
    client.peer.settimeout(ACK_SECONDS)
    try:
        print('ready', flush=True)
        while line := sys.stdin.buffer.readline(8192):
            if not line.endswith(b'\n'):
                raise ValueError('Invalid viewer message')
            record = json.loads(line)
            if record.get('source_epoch') != epoch:
                raise ValueError('Stale input event')
            client.send(record)
            print('ok', flush=True)
    finally:
        client.close()


if __name__ == '__main__':
    relay(Path(sys.argv[1]), int(sys.argv[2]))
