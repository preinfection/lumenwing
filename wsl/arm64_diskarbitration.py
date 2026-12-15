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
import os,struct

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
        return dict(id=message['id'] + 100, body=NDR_RECORD + struct.pack('<I', code&0xffffffff))

    def handle_server(self, message):
        if message['id'] != SESSION_CREATE:
            if os.environ.get('LUMENWING_DISKARBITRATION_STRICT')=='1':
                raise ValueError(f"Unsupported empty-disk server request {message['id']}: body={message['body'].hex()} descriptors={message.get('descriptors',[])}")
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
        if message['id']==0:
            # __DAServerDiskCopyDescription 0x194d73d5c: counted BSD name; a missing disk
            # takes the simple nonzero MIG error form. kDAReturnNotFound, SDK DADissenter.h.
            body=message['body']
            if len(body)<16 or body[:8]!=NDR_RECORD or message.get('descriptors'):
                raise ValueError('Malformed empty-disk description query')
            offset,count=struct.unpack_from('<II',body,8)
            if offset or not 1<=count<=1024 or len(body)!=16+((count+3)&~3) or body[16+count-1]!=0:
                raise ValueError('Malformed empty-disk BSD name')
            self.record(port='session',id=0,action='disk not found',name=body[16:16+count-1].decode('utf8'))
            return self.return_code(message,0xf8da0006)
        if message['id']==20:
            # __DAServerSessionSetClientPort 0x194d726b4: MACH_SEND_MSG only, one MAKE_SEND
            # descriptor received as COPY_SEND (17), no body or reply. Keep the callback destination.
            descriptors=message.get('descriptors',[])
            if message['body'] or message.get('remote') or len(descriptors)!=1 or descriptors[0].get('kind')!='port' or descriptors[0].get('disposition')!=17:
                raise ValueError('Malformed empty-disk callback port update')
            session=self.sessions.get(message['local'])
            if session is None:raise ValueError('Port update for unknown disk session')
            port=descriptors[0]['name']
            if port and (self.kernel._port(port) is None or descriptors[0].get('dead')):
                raise ValueError('Disk callback port is not a live send right')
            previous=session.get('client_port',0)
            if previous:self.kernel.port_deallocate(self.kernel.SELF,previous)
            session['client_port']=port
            self.record(port='session',id=20,action='callback port set',client=session['client'],destination=port)
            return None
        if message['id']==13:
            # __DAServerSessionRegisterCallback 0x194d7233c: NDR, two opaque u64 callback
            # tokens, kind/order u32, two OOL byte counts. Reply 113 is NDR + kern_return_t.
            # This service has no mountable disks: keep registrations, but invent no disk events.
            body=message['body'];descriptors=message.get('descriptors',[])
            if len(body)!=40 or body[:8]!=NDR_RECORD or len(descriptors)!=2:
                raise ValueError('Malformed empty-disk callback registration')
            address,context,kind,order,match_size,watch_size=struct.unpack_from('<QQ4I',body,8)
            data=[]
            for descriptor,count in zip(descriptors,(match_size,watch_size)):
                if descriptor.get('kind')!='ool' or count>1024*1024 or len(descriptor.get('data',b''))!=count:
                    raise ValueError('Empty-disk callback OOL size mismatch')
                data.append(bytes(descriptor['data']))
            session=self.sessions.get(message['local'])
            if session is None:raise ValueError('Callback registration for unknown disk session')
            callbacks=session.setdefault('callbacks',{})
            if len(callbacks)>=4096 and (address,context) not in callbacks:raise ValueError('Disk callback capacity exceeded')
            callbacks[(address,context)]=dict(kind=kind,order=order,match=data[0],watch=data[1])
            self.record(port='session',id=13,action='callback registered',client=session['client'],callback=address,context=context)
            return self.return_code(message)
        if os.environ.get('LUMENWING_DISKARBITRATION_STRICT')=='1':
            raise ValueError(f"Unsupported empty-disk session request {message['id']}: body={message['body'].hex()} descriptors={message.get('descriptors',[])}")
        session = self.sessions.get(message['local'])
        if session is not None and len(session['requests']) < 256: session['requests'].append(message['id'])
        self.record(port='session', id=message['id'], size=len(message['body']), client=session and session['client'],
                    answered='return code 0' if message['bits'] & 0xff else 'no reply right')
        return self.return_code(message) if message['bits'] & 0xff else None
