"""Software IOSurface kernel objects, driven by unmodified 27.2 IOSurface clients.

Single-plane CPU buffers only. Metadata offsets come from the real client's
getters and its 3176-byte create/lookup result, copied into client+112. Unsupported
selectors/layouts stop with evidence; creating a surface never publishes a frame.
"""
import ctypes,json,os,pathlib,struct,time,zlib
from dataclasses import dataclass
from functools import lru_cache
from arm64_mach import HostRegion
from unicorn import UC_HOOK_MEM_WRITE

BAD_ARGUMENT=0xe00002c2-(1<<32)
NO_MEMORY=0xe00002bd-(1<<32)
NOT_FOUND=0xe00002f0-(1<<32)
_ZERO_PIXELS=bytes(64*1024)


@lru_cache(maxsize=128)
def zero_pixel_crc(size):
    """Checksum an empty surface without allocating a second surface-sized buffer."""
    chunks,remainder=divmod(size,len(_ZERO_PIXELS))
    crc=0
    for _ in range(chunks):
        crc=zlib.crc32(_ZERO_PIXELS,crc)
    return zlib.crc32(_ZERO_PIXELS[:remainder],crc)

def set_value_request(inband):
    """Decode selector 9: surface id, eight reserved bytes, then serialized
    [value, key]. Native clients use strings, integers, or an IOKit floating
    dictionary; the key is a string. Unsupported shapes stop with evidence."""
    if len(inband)<20:raise ValueError('IOSurface set-value request is too short')
    ident=struct.unpack_from('<I',inband,0)[0]
    if struct.unpack_from('<II',inband,12)!=(0xd3,0x82000002):raise ValueError(f'IOSurface set-value form {inband[:24].hex()} is not implemented')
    cursor=20;items=[]
    for last in (False,True):
        if cursor+4>len(inband):raise ValueError('Truncated IOSurface set-value item')
        word=struct.unpack_from('<I',inband,cursor)[0];cursor+=4;kind=(word>>24)&0x7f;size=word&0xffffff
        if word==0x01000001 and not last:
            # IOKit encodes floating CFNumbers in a one-entry dictionary.
            # RenderBox headroom uses float32; SimRenderServer's device-scale
            # attachment uses float64. Preserve the serialized precision.
            tag=bytes.fromhex('0c000008')+b'iokit-float\0'
            if cursor+len(tag)+4>len(inband) or inband[cursor:cursor+len(tag)]!=tag:
                raise ValueError('Unsupported IOSurface set-value dictionary')
            cursor+=len(tag)
            data_word=struct.unpack_from('<I',inband,cursor)[0];cursor+=4
            if data_word not in (0x8a000004,0x8a000008):
                raise ValueError('Unsupported IOSurface floating value width')
            width=data_word&0xffffff
            if cursor+width>len(inband):raise ValueError('Truncated IOSurface floating value')
            items.append(struct.unpack_from('<f' if width==4 else '<d',inband,cursor)[0]);cursor+=width
            continue
        if kind==4 and not last and cursor+8<=len(inband): # r70, real CoreImage: a number value, its size in bits, always 8 bytes of payload, as in properties above.
            items.append(struct.unpack_from('<Q',inband,cursor)[0]);cursor+=8;continue
        if kind!=9 or bool(word>>31)!=last or cursor+size>len(inband):raise ValueError(f'IOSurface set-value item {word:#x} is not implemented')
        items.append(bytes(inband[cursor:cursor+size]).split(bytes(1),1)[0].decode('utf8'));cursor+=(size+3)&~3
    return ident,items[1],items[0]


class SurfaceRegion(HostRegion):
    def release(self,offset,size):
        # The IOSurface object retains its pages independently of client aliases.
        pass

def properties(data):
    """OSSerializeBinary, including references to earlier property objects."""
    if data[:4]!=b'\xd3\0\0\0':raise ValueError('IOSurface properties are not OSSerializeBinary')
    cursor=4;objects=[]
    def item():
        nonlocal cursor
        if cursor+4>len(data):raise ValueError('Truncated IOSurface property header')
        header=struct.unpack_from('<I',data,cursor)[0];cursor+=4
        kind=header&0x7f000000;length=header&0xffffff
        if kind==0x0c000000:
            if length>=len(objects):raise ValueError('Invalid IOSurface property reference')
            return objects[length]
        if kind in (0x01000000,0x02000000,0x03000000):
            result={} if kind==0x01000000 else [];objects.append(result)
            for _ in range(length):
                if isinstance(result,dict):key=item();result[key]=item()
                else:result.append(item())
            return result
        if kind in (0x08000000,0x09000000,0x0a000000):
            if cursor+length>len(data):raise ValueError('Truncated IOSurface property value')
            raw=data[cursor:cursor+length];cursor+=(length+3)&~3
            result=bytes(raw) if kind==0x0a000000 else raw.split(b'\0')[0].decode()
        elif kind==0x04000000:
            if cursor+8>len(data):raise ValueError('Truncated IOSurface number')
            result=struct.unpack_from('<Q',data,cursor)[0];cursor+=8
        elif kind==0x0b000000:result=bool(length)
        else:raise ValueError(f'IOSurface property type {kind:#x} is not implemented')
        objects.append(result);return result
    result=item()
    if not isinstance(result,dict):raise ValueError('IOSurface creation requires a dictionary')
    return result

@dataclass
class Surface:
    id:int
    width:int
    height:int
    stride:int
    pixel_format:int
    bytes_per_element:int
    alloc_size:int
    region:object
    address:int
    control:object
    control_address:int
    seed:int=1
    locks:int=0
    generation:int=0
    has_writes:bool=False

def log_pixels(surface,path):
    """Diagnostic, opt-in (LUMENWING_SURFACE_PIXEL_LOG=file): at each unlock of a screen-sized surface, one JSON line with its CRC and how many
    pixels have any colour (B, G or R not zero; alpha ignored, so opaque black counts as black). Shows where a frame's pixels go missing."""
    if surface.width*surface.height<100000 or surface.bytes_per_element!=4:return
    data=ctypes.string_at(surface.region.address,surface.stride*surface.height)
    colour=sum(1 for b,g,r in zip(data[0::4*97],data[1::4*97],data[2::4*97]) if b or g or r)*97 # every 97th pixel, scaled
    line=json.dumps(dict(at=round(time.time(),3),pid=os.getpid(),surface=surface.id,seed=surface.seed,size=[surface.width,surface.height],
                         crc=zlib.crc32(data),colouredPixels=colour))
    with open(path,'a') as out:out.write(line+'\n')

def touched(surface):
    """Whether the guest has written pixels. With a write hook, the hook keeps has_writes. In fast memory mode there is none: compare the bytes with the last look."""
    last=surface.__dict__.get('pixel_crc')
    if last is not None:
        # This transient view only compares the mapped bytes. Publishing still takes
        # its own snapshot so the file and published checksum describe the same frame.
        pixels=(ctypes.c_ubyte*(surface.stride*surface.height)).from_address(surface.region.address)
        now=zlib.crc32(pixels)
        if now!=last:surface.__dict__['pixel_crc']=now;surface.has_writes=True;surface.generation+=1
    return surface.has_writes

class Manager:
    def __init__(self,kernel):
        self.kernel=kernel;self.surfaces={};self.next_id=1;self.publications={};self.sequence=0

    def get(self,surface_id):return self.surfaces.get(surface_id)

    def allocate_id(self):
        # IOSurface IDs belong to the whole kernel, including its other tasks.
        folder=os.environ.get('LUMENWING_PROC_REGISTRY')
        if folder:
            import fcntl
            os.makedirs(folder,exist_ok=True)
            with open(os.path.join(folder,'iosurface-counter'),'a+b') as stream:
                fcntl.flock(stream,fcntl.LOCK_EX);stream.seek(0)
                ident=int(stream.read() or b'0')+1
                if not 0<ident<=0xffffffff:raise ValueError('IOSurface ID space exhausted')
                stream.seek(0);stream.truncate();stream.write(str(ident).encode());stream.flush()
        else:
            ident=self.next_id
            while ident in self.surfaces:ident+=1
        self.next_id=max(self.next_id,ident+1)
        return ident

    def import_shared(self,fields,pixels_fd,control_fd):
        """A Mach send right retains the same pixels and control page in another task."""
        keys=('id','width','height','stride','pixel_format','bytes_per_element','alloc_size','seed')
        if set(fields)!=set(keys) or any(type(fields[k]) is not int for k in keys):raise ValueError('Invalid shared IOSurface metadata')
        ident,width,height,stride,fmt,bpe,size,seed=(fields[k] for k in keys)
        if not (0<ident<=0xffffffff and 0<width<=16384 and 0<height<=16384 and 0<bpe<=16 and width*bpe<=stride<=262144
                and stride*height<=size<=64*1024*1024 and size%self.kernel.PAGE==0 and 0<=fmt<=0xffffffff and 0<=seed<=0xffffffff):
            raise ValueError('Invalid shared IOSurface extent')
        # Returning the same right must resolve to the same local object. File identity
        # also prevents accepting a conflicting surface with an existing global ID.
        identity=lambda fd:(os.fstat(fd).st_dev,os.fstat(fd).st_ino)
        existing=self.get(ident)
        if existing is not None:
            if (identity(existing.region.ensure_shared_fd())!=identity(pixels_fd)
                    or identity(existing.control.ensure_shared_fd())!=identity(control_fd)):
                raise ValueError('Shared IOSurface ID names different backing')
            return existing
        if sum(s.alloc_size for s in self.surfaces.values() if not s.__dict__.get('released'))+size>128*1024*1024:
            raise ValueError('Shared IOSurface import exceeds128MiB budget')
        pixels=SurfaceRegion.from_shared_fd(pixels_fd,size);control=SurfaceRegion.from_shared_fd(control_fd,self.kernel.PAGE)
        def alias(region,span):
            result,address=self.kernel.map_anonymous(0,span,1,0,3,3)
            if result:raise ValueError('Shared IOSurface mapping exceeds guest memory budget')
            self.kernel.machine.mem_unmap(address,span)
            self.kernel.machine.mem_map_ptr(address,span,3,region.address)
            self.kernel.hosts[address]=(region,0)
            return address
        address=alias(pixels,size);control_address=alias(control,self.kernel.PAGE)
        surface=Surface(ident,width,height,stride,fmt,bpe,size,pixels,address,control,control_address,seed)
        # Writes may come from another task's mapping, bypassing local CPU hooks.
        surface.__dict__['pixel_crc']=zero_pixel_crc(stride*height)
        self.surfaces[ident]=surface;self.next_id=max(self.next_id,ident+1)
        self.kernel.record(dict(kind='iosurface',action='import shared',id=ident,bytes=size,address=hex(address)))
        return surface

    def from_port(self,name):
        port=self.kernel.ports.get(name)
        return self.get(port['surface_id']) if port and port['kind']=='iosurface' else None

    def backing(self,size):
        kernel=self.kernel
        result,address=kernel.map_anonymous(0,size,1,0,3,3)
        if result:return None,0
        old,_=kernel.hosts[address];span=kernel.allocations[address]
        region=SurfaceRegion(span,False)
        kernel.machine.mem_unmap(address,span)
        kernel.machine.mem_map_ptr(address,span,3,region.address)
        kernel.hosts[address]=(region,0)
        return region,address

    def create(self,client,values):
        result=self.create_checked(client,values)
        if result[0]:self.note_refused(values,result[0])
        return result

    def note_refused(self,values,error):
        """r68: real CoreImage said "failed to create empty surface" and three workers stayed blocked in CI::Context::recursive_render. A refusal is an answer real code acts on, so name each one, with who asked."""
        from unicorn.arm64_const import UC_ARM64_REG_X29,UC_ARM64_REG_X30
        machine=self.kernel.machine;callers=[hex(machine.reg_read(UC_ARM64_REG_X30))];frame=machine.reg_read(UC_ARM64_REG_X29)
        for _ in range(12):
            if not frame or frame&15:break
            try:previous,caller=struct.unpack('<QQ',machine.mem_read(frame,16))
            except Exception:break
            callers.append(hex(caller))
            if previous<=frame:break
            frame=previous
        event=dict(kind='iosurface',action='refused',error=hex(error),values=dict(sorted((str(k),v if isinstance(v,(int,str,bool)) else repr(v)[:120]) for k,v in values.items())),callers=callers)
        self.kernel.record(event)
        live=os.environ.get('LUMENWING_LIVE_DIR')
        if live:
            with open(os.path.join(live,'iosurface-refused.jsonl'),'a') as stream:stream.write(json.dumps(event)+'\n')

    def create_checked(self,client,values):
        if values.get('IOSurfacePlaneInfo'):raise ValueError('Planar IOSurface creation is not implemented')
        width=values.get('IOSurfaceWidth',0);height=values.get('IOSurfaceHeight',0);bpe=values.get('IOSurfaceBytesPerElement',0)
        pixel_format=values.get('IOSurfacePixelFormat',0)
        if not all(isinstance(v,int) for v in (width,height,bpe,pixel_format)):return BAD_ARGUMENT,None
        if not 0<width<=16384 or not 0<height<=16384 or not 0<bpe<=16:return BAD_ARGUMENT,None
        stride=values.get('IOSurfaceBytesPerRow',(width*bpe+63)&~63)
        offset=values.get('IOSurfaceOffset',0)
        # A caller's row size is taken as asked, down to the pixels' own size. Measured, r69: real CoreImage asks for 36x40, 2 bytes each, 80 per row. This code used to refuse any row not a multiple of 64, a rule with no source, and real CoreImage then said "failed to create empty surface".
        # What a real kernel requires of a row size is not read here: this accepts more, never less, than the callers measured so far need.
        if not isinstance(stride,int) or stride<width*bpe or stride>262144 or offset:
            if offset:raise ValueError('Nonzero IOSurface pixel offsets are not implemented')
            return BAD_ARGUMENT,None
        requested=values.get('IOSurfaceAllocSize',stride*height)
        if not isinstance(requested,int) or requested<stride*height:return BAD_ARGUMENT,None
        size=(requested+self.kernel.PAGE-1)&~(self.kernel.PAGE-1)
        if size>64*1024*1024 or sum(s.alloc_size for s in self.surfaces.values() if not s.__dict__.get('released'))+size>128*1024*1024:return NO_MEMORY,None
        region,address=self.backing(size)
        if region is None:return NO_MEMORY,None
        control,control_address=self.backing(self.kernel.PAGE)
        if control is None:return NO_MEMORY,None
        surface=Surface(self.allocate_id(),width,height,stride,pixel_format,bpe,size,region,address,control,control_address)
        ctypes.memmove(control.address+12,struct.pack('<I',surface.seed),4) # IOSurfaceClientGetSeed reads control+12.
        self.surfaces[surface.id]=surface;client['surfaces'][surface.id]=surface
        def written(machine,access,where,length,value,user):surface.has_writes=True;surface.generation+=1
        # arm64_fast_memory: a write hook anywhere slows every guest store, so that mode compares the pixel bytes when someone asks (touched).
        if getattr(self.kernel.machine,'fast_memory',None) is None:self.kernel.machine.hook_add(UC_HOOK_MEM_WRITE,written,begin=address,end=address+stride*height-1)
        else:surface.__dict__['pixel_crc']=zero_pixel_crc(stride*height)
        self.kernel.record(dict(kind='iosurface',action='create',id=surface.id,width=width,height=height,stride=stride,pixelFormat=hex(pixel_format),bytes=size,address=hex(address)))
        return 0,surface

    def metadata(self,surface,existing=False):
        data=bytearray(3176)
        # Getter evidence: client+112 is result+0. +136 ID; +144 allocation;
        # +152/160/168 width/height/row; +176 offset; +184 format; +208 BPE.
        struct.pack_into('<QQ',data,0,0xffffffffffffffff if existing else surface.address,surface.control_address)
        struct.pack_into('<I',data,24,surface.id)
        struct.pack_into('<5Q',data,32,surface.alloc_size,surface.width,surface.height,surface.stride,0)
        struct.pack_into('<I',data,72,surface.pixel_format)
        struct.pack_into('<HBB',data,96,surface.bytes_per_element,1,1)
        # Unrecovered metadata fields remain zero: no planes, attachments,
        # GPU resources or optional kernel fast paths are advertised.
        return bytes(data)

    def user_trap(self,client,index,args):
        if index in (0,1):
            # Use count, read from real _IOSurfaceClientIncrementUseCountForCategory 0x18762f81c and Decrement 0x18762f968: IOConnectTrap2(connect, 0 or 1, id, category). The real client keeps the count its callers read, with cas on
            # shared memory, and tells the kernel. Measured asker: real CA::Render::Surface. Kept per surface; nothing here acts on it: nothing purges. There are two categories, real code raises on more.
            ident,category,*extra=args
            surface=client['surfaces'].get(ident)
            if surface is None or any(extra) or category not in (0,1):return BAD_ARGUMENT
            counts=surface.__dict__.setdefault('use_counts',[0,0])
            if index==1 and not counts[category]:return BAD_ARGUMENT
            counts[category]+=1 if index==0 else -1
            return 0
        if index in (4,5):
            # Real _IOSurfaceClientRelease, read at 0x18762a2b4 and 0x18762a300: IOConnectTrap1(connect, 4, id) under the cache lock, then trap 5 after real attachments are dropped. What each does in a real kernel is not read. So 4 only marks; 5 ends this client's hold. The surface leaves the client and the budget. Its memory stays mapped, a leak, stated here: a Mach port may still name it, and this code does not count them. Freeing it is not implemented.
            ident,*extra=args
            surface=client['surfaces'].get(ident)
            if surface is None or any(extra):return BAD_ARGUMENT
            if index==4:
                surface.__dict__['releasing']=True
                return 0
            del client['surfaces'][ident];surface.__dict__['released']=True
            self.kernel.record(dict(kind='iosurface',action='client release',id=ident,bytes=surface.alloc_size))
            return 0
        if index not in (2,3):raise ValueError(f'IOSurface fast trap{index} is not implemented: {args}')
        ident,options,seed_pointer,*extra=args
        surface=client['surfaces'].get(ident)
        if surface is None or any(extra):return BAD_ARGUMENT
        if options&~1:raise ValueError(f'IOSurface lock options {options:#x} are not implemented')
        if seed_pointer and not self.kernel.writable_pointer(seed_pointer,4):return BAD_ARGUMENT
        if index==2:surface.locks+=1
        else:
            if not surface.locks:return BAD_ARGUMENT
            surface.locks-=1
            if not options&1:surface.seed=(surface.seed+1)&0xffffffff
            ctypes.memmove(surface.control.address+12,struct.pack('<I',surface.seed),4)
        if seed_pointer:self.kernel.machine.mem_write(seed_pointer,struct.pack('<I',surface.seed))
        self.kernel.record(dict(kind='iosurface',action='lock' if index==2 else 'unlock',id=ident,seed=surface.seed,guestWrites=touched(surface)))
        if index==3 and os.environ.get('LUMENWING_SURFACE_PIXEL_LOG'):log_pixels(surface,os.environ['LUMENWING_SURFACE_PIXEL_LOG'])
        if index==3 and ident in self.publications:
            settings=self.publications[ident]
            self.publish(ident,window_id=settings['window_id'],frame_dir=settings['directory'],source=settings['source'])
        return 0

    def publish(self,surface_id,*,window_id,frame_dir,source='guest'):
        """WS calls only after a real window/surface association and ordering.

        Before the first guest write this subscribes without emitting a frame.
        Subsequent unlocks refresh the same channel when its real bytes change.
        """
        surface=self.get(surface_id)
        if surface is None:raise ValueError(f'Cannot publish missing IOSurface{surface_id}')
        if not isinstance(window_id,int) or window_id<1 or source not in ('guest','synthetic'):
            raise ValueError('IOSurface publication needs a window id and explicit frame provenance')
        directory=pathlib.Path(frame_dir).resolve()
        settings=self.publications.get(surface_id)
        if settings is None or settings['directory']!=directory or settings['window_id']!=window_id or settings['source']!=source:
            settings=dict(directory=directory,window_id=window_id,source=source,crc=None,files=[])
            self.publications[surface_id]=settings
        if not touched(surface):return None
        if surface.pixel_format!=0x42475241 or surface.bytes_per_element!=4:
            raise ValueError(f'IOSurface viewer format {surface.pixel_format:#x}/{surface.bytes_per_element} bytes is not implemented')
        pixels=ctypes.string_at(surface.region.address,surface.stride*surface.height);crc=zlib.crc32(pixels)
        if crc==settings['crc']:return None
        from arm64_surface_frames import write_frame
        self.sequence+=1
        metadata=dict(source=source,surface_id=surface.id,window_id=window_id,sequence=self.sequence,width=surface.width,height=surface.height,
                      stride=surface.stride,pixel_format='BGRA',guest_executable=self.kernel.main_path or '',guest_write_generation=surface.generation,seed=surface.seed)
        path,name=write_frame(directory,metadata,pixels);settings['crc']=crc;settings['files'].append(name)
        while len(settings['files'])>2:
            old=directory/settings['files'][0]
            try:old.unlink(missing_ok=True)
            except PermissionError:break # A reader can briefly hold a prior frame on Windows.
            settings['files'].pop(0)
        self.kernel.record(dict(kind='iosurface',action='publish',id=surface.id,window=window_id,sequence=self.sequence,bytes=len(pixels),source=source))
        return path

    def connect_method(self,client,selector,scalars,inband,ool_in,inband_max,scalar_max,ool_out):
        if any(ool_in) or any(ool_out):raise ValueError(f'IOSurface selector{selector} OOL arguments are not implemented')
        if selector==0:
            if scalars!=(0,) or inband_max!=3176 or scalar_max:raise ValueError('IOSurface create envelope differs from capture')
            error,surface=self.create(client,properties(inband))
            return (error,b'',()) if error else (0,self.metadata(surface),())
        if selector in (34,35):
            if inband:raise ValueError('IOSurface Mach-port method has unexpected structure input')
            if selector==35:
                if len(scalars)!=2 or scalar_max!=1 or inband_max:raise ValueError('IOSurface CreateMachPort envelope differs from capture')
                ident,options=scalars
                if options:raise ValueError(f'IOSurface Mach-port options {options:#x} are not implemented')
                surface=client['surfaces'].get(ident)
                if surface is None:return NOT_FOUND,b'',()
                port=self.kernel.new_port('iosurface',surface_id=ident)
                # Read-only native caller evidence for the CA surface encoder.
                # This runs inside the Mach service; LR and the frame chain are
                # the real guest's state, never a guessed framework backtrace.
                from unicorn.arm64_const import UC_ARM64_REG_X29,UC_ARM64_REG_X30
                machine=self.kernel.machine;callers=[hex(machine.reg_read(UC_ARM64_REG_X30))]
                frame=machine.reg_read(UC_ARM64_REG_X29);seen=set()
                for _ in range(20):
                    if not frame or frame in seen or frame&15:break
                    seen.add(frame)
                    try:previous,return_address=struct.unpack('<QQ',machine.mem_read(frame,16))
                    except Exception:break
                    callers.append(hex(return_address))
                    if previous<=frame:break
                    frame=previous
                self.kernel.record(dict(kind='iosurface',action='create Mach port',id=ident,port=hex(port),nativeCallers=callers))
                return 0,b'',(port,)
            if len(scalars)!=1 or scalar_max or inband_max!=3176:raise ValueError('IOSurface LookupFromMachPort envelope differs from capture')
            surface=self.from_port(scalars[0])
            if surface is None:return NOT_FOUND,b'',()
            existing=surface.id in client['surfaces'];client['surfaces'][surface.id]=surface;surface.__dict__.pop('released',None)
            return 0,self.metadata(surface,existing),()
        if selector==9:
            # A property on the surface. Kept per surface and read by nothing here yet. The reply's 4 output bytes are zero: inferred, the caller's request sizes them and nothing measured reads them.
            if scalars or scalar_max:raise ValueError('IOSurface set-value envelope differs from capture')
            ident,key,value=set_value_request(inband)
            surface=client['surfaces'].get(ident)
            if surface is None:return NOT_FOUND,b'',()
            surface.__dict__.setdefault('values',{})[key]=value
            self.kernel.record(dict(kind='iosurface',action='set value',id=ident,key=key,value=value))
            return 0,bytes(min(inband_max,4)),()
        if selector==27:
            # Real _IOSurfaceClientSetBulkAttachments, from real CoreImage's CreateCachedSurface. 160 bytes, kept per surface; nothing here reads them, and any selector that does stops by name. Inferred from r70's one request: the surface id is the u64 at +152. A wrong guess stops here by name.
            if scalars or inband_max or scalar_max or len(inband)!=160:raise ValueError('IOSurface set-bulk-attachments envelope differs from capture')
            ident=struct.unpack_from('<Q',inband,152)[0]
            surface=client['surfaces'].get(ident)
            if surface is None:raise ValueError(f'IOSurface set-bulk-attachments names surface {ident}, which this client does not hold: {bytes(inband).hex()}')
            surface.__dict__['bulk_attachments']=bytes(inband)
            return 0,b'',()
        if selector==20:
            # IOSurfaceSetPurgeable (real _IOSurfaceClientSetPurgeable 0x18762a8f0): surface, new state, out old state. SDK IOSurfaceTypes.h: 0 non-volatile, 1 volatile, 2 empty, 3 keep current.
            # Measured asker: real CA::Render::Surface, with 3. Nothing here ever discards a surface's memory, so volatile contents survive, which a real system also allows. Emptying is recorded, and the bytes are not cleared.
            if len(scalars)!=2 or inband or inband_max or scalar_max!=1:raise ValueError('IOSurface set-purgeable envelope differs from capture')
            surface=client['surfaces'].get(scalars[0])
            if surface is None:return NOT_FOUND,b'',()
            # r70: real CoreImage asks with 0x101: volatile, with the flag 0x100, whose meaning is not read. Nothing here ever discards, so it has no effect; the low byte is the state.
            state=scalars[1]&0xff
            # 2, empty, r70, real CoreImage: reported back as the old state from then on, so real code knows the contents are gone. The bytes stay in memory: no caller may rely on them.
            # r72, stop 17: 0x201, volatile with the flag 0x200, whose meaning is not read either; no effect for the same reason.
            if state not in (0,1,2,3) or scalars[1]&~0xff not in (0,0x100,0x200):raise ValueError(f'IOSurface set-purgeable state {scalars[1]} is not implemented')
            old=surface.__dict__.get('purgeable',0)
            if state!=3:surface.__dict__['purgeable']=state
            return 0,b'',(old,)
        if selector==61 and len(scalars)==5 and not inband and not inband_max and scalar_max==3:
            # Real _IOSurfaceClientQueryTransactionList (measured asker 2026-11-29: QuartzCore CA::SurfaceUtil::CASurfaceQuerySharedEvent,
            # from MetalContext::discover_shared_event, rendering Xcode's first-launch window). Scalars: surface id, a guest buffer, its
            # capacity, two flags. Nothing here ever attaches a shared-event transaction to a surface, so the list is empty: success, zero
            # outputs and the buffer untouched. INFERENCE: the three outputs read as counts; zero means none to wait on.
            if client['surfaces'].get(scalars[0]) is None:return NOT_FOUND,b'',()
            return 0,b'',(0,0,0)
        raise ValueError(f'IOSurface selector{selector} needs implementation: scalars={scalars}, input={inband.hex()}, outputs=({inband_max},{scalar_max}), callers={self.caller_names()}')

    def caller_names(self,depth=10):
        """Read-only names of the real guest frames that asked, for an unimplemented selector's stop message. Never raises."""
        try:
            import gc,arm64_dyld,arm64_progress
            from unicorn.arm64_const import UC_ARM64_REG_X29,UC_ARM64_REG_X30
            loader=next(item for item in gc.get_objects() if isinstance(item,arm64_dyld.Loader))
            names=arm64_progress.Symbols(loader);machine=self.kernel.machine
            def name(a):
                e=names.name(a&((1<<40)-1));return f"{e.get('image','?')}!{e.get('name',hex(a))}"
            out=[name(machine.reg_read(UC_ARM64_REG_X30))];fp=machine.reg_read(UC_ARM64_REG_X29)
            while len(out)<depth and fp and not fp&15:
                parent,link=struct.unpack('<QQ',bytes(machine.mem_read(fp,16)))
                if link:out.append(name(link))
                if parent<=fp:break
                fp=parent
            return out
        except Exception as error:return f'unavailable: {error!r}'
