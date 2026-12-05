"""A slow CPU worker reply must not time out the guest or desync the socket.

Run in WSL: python3 tests/test_shared_client_slow_reply.py
"""
import json, os, socket, sys, tempfile, threading, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'wsl'))
from native_cpu import ABI_VERSION
from shared_client import SharedClient


def fake_worker(path, token, delays):
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    listener.bind(path); listener.listen(1)
    conn, _ = listener.accept()
    request = json.loads(conn.recv(65536))
    assert request['token'] == token
    conn.send(json.dumps({'ok': True, 'value': {'abi': ABI_VERSION, 'peer_pid': os.getpid()}}).encode())
    for index, delay in enumerate(delays):
        request = json.loads(conn.recv(65536))
        time.sleep(delay)
        conn.send(json.dumps({'ok': True, 'value': {'answer': request['n']}}).encode())
    conn.close(); listener.close()


def main():
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder); token = 'a' * 64
        (folder / 'token').write_text(token)
        # The first reply takes 3x the client's socket timeout.
        thread = threading.Thread(target=fake_worker, args=(str(folder / 'cpu.sock'), token, [3.0, 0.0]), daemon=True)
        thread.start()
        while not (folder / 'cpu.sock').exists(): time.sleep(0.01)
        client = SharedClient(folder, timeout=1)
        assert client.op('stats', n=1) == {'answer': 1}, 'slow reply lost'
        assert client.op('stats', n=2) == {'answer': 2}, 'second call read a stale reply'
        client.close(); thread.join(5)
    print('ok: slow reply waited for, no stale reply')


if __name__ == '__main__':
    main()
