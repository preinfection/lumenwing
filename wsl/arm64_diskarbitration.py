"""diskarbitrationd stand-in (com.apple.DiskArbitration.diskarbitrationd), opt-in with LUMENWING_DISKARBITRATION=1.

Why: real simdiskimaged stops at start ("ImageManager.swift:1028: Fatal error: Cannot initialize required disk services ...
diskArbitrationUnavailable", measured 2026-11-29) when no DiskArbitration server answers. The real diskarbitrationd, launched as a child,
exits after "could not create System Configuration notification port" and leaves its clients waiting (measured the same day).

Layouts read from real 27.2 DiskArbitration __DAServerSessionCreate (0x194d71d48), called by DASessionCreate:
  request  id 9: header bits 0x1513 (copy send + make send-once), NDR record, then the client name as a MIG counted string
           (u32 offset, u32 count, the bytes padded to 4).
  reply    id 109: complex, one port descriptor, total 40 bytes; the client keeps the port (moved send right, disposition 17)
           as the session. A 36-byte simple reply carries a return code instead, which the client treats as failure.
Every other request, on the server port or on a session port, is recorded with its id. INFERENCE, not read from the server: a
routine with no out-parameters is answered with return code 0 (MIG's 36-byte reply: NDR record + kern_return_t). A routine
that expects out-parameters then sees MIG_TYPE_ERROR from its own size check, a reported failure and not a crash. No disk
is ever reported: this machine has no disks a guest may mount.
"""
import struct

LABEL = 'com.apple.DiskArbitration.diskarbitrationd'
SESSION_CREATE = 9
NDR_RECORD = bytes((0, 0, 0, 0, 1, 0, 0, 0))  # NDR_record: little-endian integers, ASCII, IEEE floats


class DiskArbitration:
    LABEL = LABEL
    def __init__(self, kernel):
        self.kernel = kernel; self.sessions = {}
        self.port = self.new_service(self.handle_server)

    def new_service(self, handler):
        name = self.kernel.new_port('service', receive=True, send=False, handler=handler)
        self.kernel._port(name)
        return name

    def record(self, **fields):
        self.kernel.record(dict(kind='diskarbitration', **fields))

    @staticmethod
    def return_code(message, code=0):
        return dict(id=message['id'] + 100, body=NDR_RECORD + struct.pack('<i', code))

    def handle_server(self, message):
        if message['id'] != SESSION_CREATE:
            self.record(port='server', id=message['id'], size=len(message['body']), answered='return code 0')
            return self.return_code(message) if message['bits'] & 0xff else None
        body = bytes(message['body'])
        if len(body) < 16: raise ValueError(f'DiskArbitration session request is shorter than the measured layout: {body.hex()}')
        offset, count = struct.unpack_from('<II', body, 8)
        client = body[16:16 + count].split(b'\0', 1)[0].decode(errors='replace')
        session = self.new_service(self.handle_session)
        self.sessions[session] = dict(client=client, requests=[])
        self.record(port='server', id=SESSION_CREATE, action='session created', client=client, session=hex(session))
        # The kernel writes the descriptor count and the port descriptor from "descriptors" (24 + 4 + 12 = the measured 40 bytes);
        # 20 = make send, which the client receives as a moved send right (disposition 17, checked at reply +38).
        return dict(id=SESSION_CREATE + 100, body=b'', descriptors=[dict(name=session, disposition=20)])

    def handle_session(self, message):
        session = self.sessions.get(message['local'])
        if session is not None and len(session['requests']) < 256: session['requests'].append(message['id'])
        self.record(port='session', id=message['id'], size=len(message['body']), client=session and session['client'],
                    answered='return code 0' if message['bits'] & 0xff else 'no reply right')
        return self.return_code(message) if message['bits'] & 0xff else None
