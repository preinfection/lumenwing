"""Carry an authenticated local frame stream over wsl.exe's binary stdout.

Used explicitly by the Windows viewer when WSL localhost forwarding is absent.
The token arrives on stdin, never in the command line; no frames are generated.
"""
import socket
import sys
from arm64_surface_stream import TOKEN_BYTES,local_stream_host


def main():
    token=sys.stdin.buffer.read(TOKEN_BYTES)
    if len(token)!=TOKEN_BYTES:raise ValueError('Incomplete frame-stream authentication token')
    host=local_stream_host(sys.argv[2] if len(sys.argv)>2 else '127.0.0.1')
    with socket.create_connection((host,int(sys.argv[1])),timeout=2) as peer:
        peer.sendall(token)
        peer.settimeout(None)
        try:
            while True:
                data=peer.recv(1024*1024)
                if not data:return
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
        except BrokenPipeError:return

if __name__=='__main__':main()
