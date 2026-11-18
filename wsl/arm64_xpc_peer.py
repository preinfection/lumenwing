"""Server side of a libxpc peer connection, for stand-in daemons reached through launchd.

Measured, 27.2 libxpc, test client (work/claude-3/ws/capture_ls.py): after looking up a Mach service, the client
sends the connection handshake to the service port: msgh_id 0x77303074 ('w00t'), empty body, one MOVE_RECEIVE right
(the port the client will send this connection's messages to) and one MOVE_SEND right (the client's port for
messages from the server). The handshake carries no reply right, and the server sends nothing back.
This module takes the moved receive right as the server's own, so later messages reach the daemon's handler.
Message bodies are not interpreted here; the daemon decides, and unknown messages stop by name.
"""
import struct
from dataclasses import dataclass
from arm64_ipc import Right
from arm64_launchd import MAGIC, MachSend, UInt, decode_dictionary
W00T=0x77303074

@dataclass(frozen=True)
class Bool:
    value:bool
@dataclass(frozen=True)
class UUID:
    raw:bytes
@dataclass(frozen=True)
class Date:
    ns:int
@dataclass(frozen=True)
class Shmem:
    name:int   # memory-entry port the server owns; sent as a send right
    length:int
def encode(values,memory_writer=None):
    """XPC v5 dictionary with explicit types: returns (body, descriptors). Types as in arm64_launchd (measured), plus:
    bool 0x2000 + u32 (the decoder in arm64_launchd reads it so), data 0x8000 + u32 length (inline through16KiB,
    otherwise a copied memory-entry send right), shmem 0xc000 + 8-byte length + one port descriptor
    (inferred wire form: libxpc keeps a 64-bit length at shmem+32 and the port at +24, read by xpc_shmem_map 0x184b72944)."""
    ports=[]
    def item(value):
        if isinstance(value,Bool):return struct.pack('<II',0x2000,int(value.value))
        if isinstance(value,UUID):
            if len(value.raw)!=16:raise ValueError('XPC uuid needs 16 bytes')
            return struct.pack('<I',0xa000)+value.raw
        if isinstance(value,Date):return struct.pack('<Iq',0x7000,value.ns)
        if isinstance(value,Shmem):ports.append(dict(name=value.name,disposition=20));return struct.pack('<IQ',0xc000,value.length)
        if isinstance(value,MachSend):ports.append(dict(name=value.name,disposition=20));return struct.pack('<I',0xd000)
        if isinstance(value,UInt):return struct.pack('<IQ',0x4000,value)
        if isinstance(value,bool):raise ValueError('Use Bool for XPC booleans')
        if isinstance(value,int):return struct.pack('<Iq',0x3000,value)
        if value is None:return struct.pack('<I',0x1000)
        if isinstance(value,(bytes,bytearray)):
            if len(value)>16384:
                if memory_writer is None:raise ValueError('Large XPC data replies require an outgoing memory-entry send right')
                ports.append(dict(name=memory_writer(value),disposition=17)) # Move the server's owned send right.
                return struct.pack('<II',0x8000,len(value))
            return struct.pack('<II',0x8000,len(value))+bytes(value)+bytes((-len(value))&3)
        if isinstance(value,str):
            raw=value.encode()+b'\0';return struct.pack('<II',0x9000,len(raw))+raw+bytes((-len(raw))&3)
        if isinstance(value,list):
            content=struct.pack('<I',len(value))+b''.join(item(inner) for inner in value)
            return struct.pack('<II',0xe000,len(content))+content
        if isinstance(value,dict):
            content=struct.pack('<I',len(value))
            for key,inner in value.items():
                raw=key.encode()+b'\0';content+=raw+bytes((-len(raw))&3)+item(inner)
            return struct.pack('<II',0xf000,len(content))+content
        raise ValueError(f'Unsupported XPC value {value!r}')
    return struct.pack('<2I',MAGIC,5)+item(dict(values)),ports
def decode(blob,descriptors=(),memory_reader=None):
    """XPC v5 message body -> Python values. Scalar layouts as arm64_launchd's measured decoder; arrays (0xe000) and
    dictionaries (0xf000) are u32 byte length then u32 count, as the captured LaunchServices request shows."""
    if len(blob)<8 or struct.unpack_from('<II',blob)!=(MAGIC,5):raise ValueError('Not an XPC v5 message')
    ports=iter(descriptors)
    def value(cursor):
        kind=struct.unpack_from('<I',blob,cursor)[0];cursor+=4
        if kind in (0x3000,0x4000):return struct.unpack_from('<q' if kind==0x3000 else '<Q',blob,cursor)[0],cursor+8
        if kind==0x2000:return bool(struct.unpack_from('<I',blob,cursor)[0]),cursor+4
        if kind==0x7000:return dict(date_ns=struct.unpack_from('<q',blob,cursor)[0]),cursor+8 # xpc_date: int64 ns since 1970
        if kind==0x5000:return struct.unpack_from('<d',blob,cursor)[0],cursor+8
        if kind==0xa000:return blob[cursor:cursor+16].hex(),cursor+16
        if kind==0x1000:return None,cursor
        if kind in (0x8000,0x9000):
            size=struct.unpack_from('<I',blob,cursor)[0];cursor+=4
            if kind==0x8000 and size>16384:
                # 27.2 data >16KiB is a memory-entry send right, not inline
                # bytes. Measured with 16,385 and200,000-byte native values;
                # xpc_data_create also compares the size with0x4000.
                if memory_reader is None:raise ValueError('XPC memory-entry data requires a memory reader')
                try:descriptor=next(ports)
                except StopIteration:raise ValueError('XPC memory-entry data has no port descriptor') from None
                return memory_reader(descriptor,size),cursor
            if cursor+size>len(blob):raise ValueError('XPC inline data/string exceeds the message bounds')
            raw=blob[cursor:cursor+size]
            return (raw.rstrip(b'\0').decode() if kind==0x9000 else bytes(raw)),cursor+((size+3)&~3)
        if kind in (0xd000,0x15000,0x12000):return dict(port=next(ports)['name'],type=kind),cursor
        if kind in (0xe000,0xf000):
            length,count=struct.unpack_from('<II',blob,cursor);end=cursor+4+length;cursor+=8
            if end>len(blob) or count>4096:raise ValueError('Malformed XPC container bounds')
            items=[] if kind==0xe000 else {}
            for _ in range(count):
                if kind==0xf000:
                    stop=blob.index(0,cursor);key=blob[cursor:stop].decode();cursor=(stop+4)&~3
                item,cursor=value(cursor)
                if kind==0xe000:items.append(item)
                else:items[key]=item
            return items,cursor
        raise ValueError(f'XPC type {kind:#x} at offset {cursor-4} is not implemented')
    result,_=value(8)
    return result
INLINE_LIMIT=16384 # Inferred: real libxpc sent 16,068 bytes inline and a 17,000-byte value out of line (measured); this is the round figure between.
def reply(values,kernel=None):
    if kernel is None:writer=None
    else:
        from arm64_memory_entry import from_bytes
        writer=lambda data:from_bytes(kernel,data)
    body,ports=encode(values,writer)
    if len(body)<=INLINE_LIMIT:return dict(id=0x20000000,body=body,descriptors=ports)
    # As real libxpc sends a large message: an empty inline body, the OOL region first, then the ports, the region rounded up to a page.
    return dict(id=0x20000000,body=b'',descriptors=[dict(kind='ool',data=body+bytes((-len(body))&16383))]+ports)

class XPCPeerListener:
    """A launchd-registered Mach service whose clients open XPC peer connections."""
    def __init__(self,kernel,label,on_message):
        self.kernel=kernel;self.label=label;self.on_message=on_message;self.connections={}
        self.port=kernel.new_port('service',receive=True,send=False,handler=self.handshake,audit=getattr(kernel,'daemon_audit',None))
        kernel._port(self.port)
    def handshake(self,message):
        self.kernel.record(dict(kind='xpc',service=self.label,action='message to listener',id=hex(message['id']),
                                bytes=len(message['body']),descriptors=message['descriptors']))
        if message['id']!=W00T:
            raise ValueError(f"{self.label}: listener message {message['id']:#x} is not the measured XPC handshake; body={message['body'].hex()}")
        ports=message['descriptors']
        if message['body'] or len(ports)!=2 or [d.get('kind') for d in ports]!=['port','port'] or [d['disposition'] for d in ports]!=[16,17]:
            raise ValueError(f'{self.label}: XPC handshake differs from the measured shape: {ports}')
        receive,client=ports[0]['name'],ports[1]['name']
        # The server becomes the receiver of the moved right, exactly as a copyout would make it.
        self.kernel._copyout_right(Right(receive,16,16))
        port=self.kernel.ports[receive]
        port.update(kind='service',handler=lambda m,r=receive:self.deliver(r,m))
        if self.kernel.ports[receive].get('audit') is None and self.kernel.ports[self.port].get('audit') is not None:
            port['audit']=self.kernel.ports[self.port]['audit']
        self.connections[receive]=dict(client=client,messages=0)
        return None
    def deliver(self,receive,message):
        connection=self.connections[receive];connection['messages']+=1
        # A large message has an empty inline body and its whole XPC payload in an OOL region (measured with real libxpc).
        out_of_line=[d for d in message['descriptors'] if d.get('kind')=='ool']
        body=out_of_line[0]['data'] if out_of_line and not message['body'] else message['body']
        def read_memory(descriptor,size):
            name=descriptor.get('name');obj=self.kernel.ports.get(name)
            if descriptor.get('kind')!='port' or descriptor.get('disposition')!=17 or not obj or obj['kind']!='memory_object' or 'snapshot' not in obj:
                raise ValueError('XPC data descriptor is not a copied memory-entry send right')
            offset=obj.get('data_offset',0)
            if size>obj['size']-offset:raise ValueError('XPC data exceeds its memory entry')
            # Receive and release the server's actual transferred right. Its
            # byte value remains owned by the decoded request after release.
            self.kernel._copyout_right(Right(name,17,17))
            try:return obj['snapshot'][offset:offset+size]
            finally:self.kernel.port_deallocate(self.kernel.SELF,name)
        try:request=decode(body,[d for d in message['descriptors'] if d.get('kind')!='ool'],read_memory)
        except ValueError as error:
            raise ValueError(f"{self.label}: XPC message {message['id']:#x} could not be decoded ({error}); body={message['body'].hex()}")
        self.kernel.record(dict(kind='xpc',service=self.label,action='message',id=hex(message['id']),request=request))
        return self.on_message(connection,message,request)
