"""Send the newest complete frame to one authenticated local-network viewer."""
import contextlib
import ipaddress
import json
import os
import pathlib
import secrets
import selectors
import socket
import struct
import tempfile
import threading

from arm64_surface_frames import Frame, frame_record, validate

HEADER_LIMIT = 16384
TOKEN_BYTES = 32


def receive_exact(peer, size, *, mutable=False):
    buffer = bytearray(size)
    view = memoryview(buffer)
    while view:
        length = peer.recv_into(view)
        if not length:
            raise EOFError('Frame stream ended')
        view = view[length:]
    return buffer if mutable else bytes(buffer)


def receive_frame(peer, allow_synthetic=False, *, mutable_pixels=False, zstd=None):
    size, = struct.unpack('!I', receive_exact(peer, 4))
    if not 0 < size <= HEADER_LIMIT:
        raise ValueError('Frame stream metadata length is invalid')
    header = json.loads(receive_exact(peer, size))
    validate(header)
    if header['source'] == 'synthetic' and not allow_synthetic:
        raise ValueError('Synthetic frame rejected; use --allow-synthetic only for labelled viewer tests')
    raster_size = header['stride'] * header['height']
    if 'frame_transport' not in header:
        return Frame(header, receive_exact(peer, raster_size, mutable=mutable_pixels))
    transport = header.pop('frame_transport')
    if not isinstance(transport, dict) or transport.get('encoding') != 'zstd' or zstd is None:
        raise ValueError('Frame stream encoding is unsupported')
    encoded_size = transport.get('size')
    if type(encoded_size) is not int or not 0 < encoded_size < raster_size:
        raise ValueError('Invalid compressed frame stream size')
    pixels = zstd.decompress(receive_exact(peer, encoded_size, mutable=True), raster_size)
    return Frame(header, pixels.obj if mutable_pixels else bytes(pixels))


def frame_buffers(frame, zstd=None):
    header = frame.metadata
    pixels = frame.pixels
    if zstd is not None and len(pixels) >= 16384:
        encoded = zstd.compress(pixels)
        if len(encoded) < len(pixels) - 4096:
            header = dict(header, frame_transport={'encoding': 'zstd', 'size': len(encoded)})
            pixels = encoded
    serialized = json.dumps(header, separators=(',', ':')).encode()
    if len(serialized) > HEADER_LIMIT:
        raise ValueError('Frame stream metadata exceeds 16 KiB')
    return struct.pack('!I', len(serialized)) + serialized, pixels


def send_buffers(peer, buffers):
    """Send header and pixels together without concatenating a frame-sized buffer."""
    if not hasattr(peer,'sendmsg'):
        for buffer in buffers:peer.sendall(buffer)
        return
    pending=[memoryview(buffer) for buffer in buffers if len(buffer)]
    while pending:
        count=peer.sendmsg(pending)
        if count<=0:raise EOFError('Frame stream ended while sending')
        while pending and count>=len(pending[0]):count-=len(pending.pop(0))
        if pending and count:pending[0]=pending[0][count:]


def local_stream_host(value):
    if not isinstance(value,str):raise ValueError('Frame stream host must be an IPv4 address string')
    address=ipaddress.IPv4Address(value)
    if not address.is_private or address.is_unspecified or address.is_multicast:
        raise ValueError('Frame stream host must be a specific private or loopback IPv4 address')
    return str(address)


def stream_connection(descriptor):
    with pathlib.Path(descriptor).open('rb') as source:
        data = json.loads(source.read(4096))
    if (not isinstance(data, dict) or data.get('version') != 1 or type(data.get('port')) is not int
            or not 1 <= data['port'] <= 65535 or not isinstance(data.get('token'), str)):
        raise ValueError('Frame stream descriptor is invalid')
    token = bytes.fromhex(data['token'])
    if len(token) != TOKEN_BYTES:
        raise ValueError('Frame stream token is invalid')
    return local_stream_host(data.get('host','127.0.0.1')),data['port'], token


def stream_endpoint(descriptor):
    _,port,token=stream_connection(descriptor)
    return port,token


class FrameStreamPublisher:
    def __init__(self, descriptor, bind_host=None, *, zstd=None):
        self.descriptor = pathlib.Path(descriptor)
        bind_host=local_stream_host(bind_host or os.environ.get('LUMENWING_FRAME_BIND','127.0.0.1'))
        self.listener = socket.socket()
        self.latest = None
        self.sent = None
        self.connected = False
        self.condition = threading.Condition()
        self.closed = False
        self.token = secrets.token_bytes(TOKEN_BYTES)
        self.zstd = zstd
        self.descriptor_data = dict(version=1)
        descriptor_created = False
        try:
            self.listener.bind((bind_host, 0))
            self.listener.listen(2)
            self.listener.settimeout(.25)
            self.descriptor_data.update(host=bind_host,port=self.listener.getsockname()[1], token=self.token.hex())
            with tempfile.NamedTemporaryFile(mode='w', dir=self.descriptor.parent, delete=False) as handle:
                temporary = pathlib.Path(handle.name)
                try:
                    json.dump(self.descriptor_data, handle)
                    handle.close()
                    os.link(temporary, self.descriptor)
                    descriptor_created = True
                finally:
                    temporary.unlink(missing_ok=True)
            self.worker = threading.Thread(target=self.serve, name='macrun-frame-publisher', daemon=True)
            self.worker.start()
        except BaseException:
            self.listener.close()
            if descriptor_created:
                self.remove_descriptor()
            raise

    def publish(self, metadata, pixels):
        if 'frame_transport' in metadata:
            raise ValueError('Frame stream metadata includes a reserved field')
        frame = frame_record(metadata, pixels)
        raw = frame_buffers(frame)
        if self.zstd is not None and len(raw[0]) > HEADER_LIMIT - 128:
            raise ValueError('Frame stream metadata exceeds 16 KiB')
        with self.condition:
            self.latest = (frame, raw)
            self.condition.notify()
        return frame.metadata['frame']

    def serve(self):
        while not self.closed:
            try:
                peer, _ = self.listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with peer, contextlib.suppress(OSError, EOFError):
                peer.settimeout(.5)
                peer.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
                if secrets.compare_digest(receive_exact(peer, TOKEN_BYTES), self.token):
                    with self.condition:
                        self.connected = True
                    try:
                        self.send_frames(peer)
                    finally:
                        with self.condition:
                            self.connected = False
                            self.condition.notify_all()

    def send_frames(self, peer):
        previous = None
        with selectors.DefaultSelector() as selector:
            selector.register(peer, selectors.EVENT_READ)
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.latest is not previous or self.closed, timeout=.25)
                    if self.closed:
                        return
                    frame = self.latest
                if frame is previous:
                    # After authentication, a readable peer has sent EOF or
                    # unexpected input. Reopen for a new viewer in either case.
                    if selector.select(0):
                        return
                    continue
                source, raw = frame
                send_buffers(peer, frame_buffers(source, self.zstd) if self.zstd is not None else raw)
                previous = frame
                with self.condition:
                    self.sent = frame
                    self.condition.notify_all()

    def close(self):
        with self.condition:
            self.condition.wait_for(lambda: not self.connected or self.sent is self.latest, timeout=.5)
            self.closed = True
            self.condition.notify()
        self.listener.close()
        self.worker.join()
        self.remove_descriptor()

    def remove_descriptor(self):
        with contextlib.suppress(OSError, ValueError):
            if stream_endpoint(self.descriptor) == (self.descriptor_data['port'], self.token):
                self.descriptor.unlink()
