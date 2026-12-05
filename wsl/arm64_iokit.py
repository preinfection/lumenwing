"""IOKit for the one guest task: the main (master) port and the registry requests real callers make.

The kernel answers only routines whose reply has been derived from xnu (iokit/Kernel/IOUserClient.cpp) and from the
caller's reader code. This machine is not an Apple board: the registry has no DeviceTree entries, and no model or
board identity is invented. Every other request stops by name with its wire data.
"""
import struct
NDR=bytes((0,0,0,0,1,0,0,0))

kIOReturnNotFound=0xe00002f0-(1<<32)
kIOReturnNoDevice=0xe00002c0-(1<<32)
# Instantiated by xnu itself (IOKit core, platform expert, power management); never answered as absent here.
def power_root():
    """Whether the power plane's root domain is present. Every Mac has one, and iOS daemons (backboardd, UserEventAgent) end without it, so a simulator boot has it: a
    machine that never sleeps. Other runs keep the registry without it that their results were measured with."""
    import os
    return os.environ.get('LUMENWING_SIM_PROCESSES')=='1'
KERNEL_CLASSES=frozenset(('IOService','IORegistryEntry','IOResources','IOPlatformExpertDevice','IOPlatformExpert','IOPMrootDomain',
    'IORootParent','IOUserClient','IOWorkLoop','IOCPU','IOPlatformDevice','IOUserResources','IOUserServer'))
# Services a real macOS kernel always publishes by itself (IOSurface is in every kernel collection); never claimed
# absent here. Hardware services are different: this emulated machine has no GPU, so accelerator classes
# (IOAccelerator, IOGraphicsAccelerator2) are truly absent and are answered as such.
ALWAYS_PRESENT_NAMES=frozenset(('IOSurfaceRoot','IOHIDSystem','IODisplayWrangler'))
NOTIFICATION_TYPES=frozenset(('IOServicePublish','IOServiceFirstPublish','IOServiceMatched','IOServiceFirstMatch','IOServiceTerminate'))

def unserialize_binary(data):
    """libkern OSSerializeBinary (xnu libkern/libkern/OSSerializeBinary.h): signature d3 00 00 00, then u32 headers
    type(0x7f000000) | end-of-collection(0x80000000) | length(0x00ffffff), payloads padded to 4. Object references stop."""
    if data[:4]!=bytes((0xd3,0,0,0)):raise ValueError(f'IOKit matching data is not binary-serialized: {data[:8].hex()}')
    cursor=4
    def item():
        nonlocal cursor
        if cursor+4>len(data):raise ValueError('Truncated OSSerialize data')
        header=struct.unpack_from('<I',data,cursor)[0];cursor+=4
        kind,end,length=header&0x7f000000,bool(header&0x80000000),header&0xffffff
        if kind in (0x01000000,0x02000000,0x03000000):
            if kind==0x01000000:
                result={}
                for _ in range(length):
                    key,_=item();value,_=item();result[key]=value
            else:
                result=[item()[0] for _ in range(length)]
            return result,end
        if kind in (0x08000000,0x09000000,0x0a000000):
            raw=data[cursor:cursor+length];cursor+=(length+3)&~3
            if kind==0x0a000000:return bytes(raw),end
            return raw.split(bytes(1))[0].decode('utf8','replace'),end
        if kind==0x04000000:value=struct.unpack_from('<Q',data,cursor)[0];cursor+=8;return value,end
        if kind==0x0b000000:return bool(length),end
        raise ValueError(f'OSSerialize item type {kind:#x} is not implemented')
    value,_=item();return value

class IOKit:
    def __init__(self,kernel):
        self.kernel=kernel;self.master=kernel.new_port('iokit_master');kernel.ports[self.master]['urefs']=0;self.requests=[]
    def get_master(self):
        # xnu host.c host_get_io_master: every task receives a send right to the one main device port.
        # The main port is a kernel object that outlives the task's name for it: once the task deallocates its last
        # reference the name is gone, and the next request receives a fresh name, as xnu's copyout would give.
        if self.master not in self.kernel.ports:
            self.master=self.kernel.new_port('iokit_master');return self.master
        return self.kernel.send_right(self.master)
    def service(self,cls):
        # One kernel object per modelled service. The task holds names for it through object_right.
        self.services=getattr(self,'services',{})
        if cls not in self.services:self.services[cls]=dict(cls=cls,name=None)
        return self.services[cls]
    def object_right(self,item):
        # A send right to the object's port, as MIG copyout gives; a fresh name once the task released its last one.
        if item['name'] is None or item['name'] not in self.kernel.ports:
            item['name']=self.kernel.new_port('iokit_object',object=item);return item['name']
        return self.kernel.send_right(item['name'])
    def connect_method(self,client,selector,scalars,inband,ool_in,inband_max,scalar_max,ool_out):
        self.kernel.record(dict(kind='iokit',action='method',client=client['cls'],selector=selector,scalars=list(scalars),
                                inband=inband.hex()[:256],ool=list(ool_in),outputs=(inband_max,scalar_max)))
        if client['cls']=='IOSurfaceRootUserClient' and selector==41 and len(scalars)==1 and not inband and not any((*ool_in,inband_max,scalar_max,*ool_out)):
            # IOSurfaceSharedEventRemoveEventListener sends the listener's
            # object pointer as its sole scalar, matching async selector 40.
            listeners=client.setdefault('event_listeners',{})
            if scalars[0] not in listeners:return kIOReturnNotFound,b'',()
            del listeners[scalars[0]]
            self.kernel.record(dict(kind='iokit',action='surface event listener removed',listener=hex(scalars[0])))
            return 0,b'',()
        if client['cls']=='IOSurfaceRootUserClient' and selector==13 and not scalars and not inband and not any(ool_in) and inband_max==40:
            # Limits, read by IOSurface (stored at 0x18762d7a0 and checked: u16 at +34 must be 1). Readers:
            # +0 u32 alignment of IOSurfaceOffset/PlaneOffset/PlaneBase (_IOSurfaceClientGetPropertyAlignment 0x18762f040),
            # +4 u32 alignment of BytesPerRow/PlaneBytesPerRow (0x18762efe8), +8 u64 max BytesPerRow, +16 u64 max Width,
            # +24 u64 max Height (_IOSurfaceClientGetPropertyMaximum 0x187629710..780), +32 u8 flag: 1 enables a shared-page
            # fast path for timestamps/detach mode (0x18763086c..9e4), which this server does not provide, so 0.
            # The numbers are this server's own capabilities (a software implementation), not a GPU's: 64-byte alignment,
            # 16384 x 16384 maximum, 262144-byte maximum row.
            return 0,struct.pack('<IIQQQBxHI',64,64,262144,16384,16384,0,1,0),()
        if client['cls']=='IOSurfaceRootUserClient':
            # Agreed hook (messages/CLAUDE-3-to-codex-iosurface-hook.md): every other IOSurfaceRootUserClient selector belongs
            # to Codex's arm64_iosurface.py, as connect_method(client, selector, scalars, inband, ool_in, inband_max,
            # scalar_max, ool_out) -> (result, inband_out bytes, scalar_out tuple). Absent module: stop by name below.
            try:
                import arm64_iosurface
            except ImportError:
                arm64_iosurface=None
            if arm64_iosurface is not None:
                if getattr(self.kernel,'iosurfaces',None) is None:self.kernel.iosurfaces=arm64_iosurface.Manager(self.kernel)
                return self.kernel.iosurfaces.connect_method(client,selector,scalars,inband,ool_in,inband_max,scalar_max,ool_out)
        raise ValueError(f"IOKit {client['cls']} method {selector} needs implementation: scalars={list(scalars)} inband={inband.hex()[:200]} "
                         f"ool_in={ool_in} outputs=({inband_max},{scalar_max}) ool_out={ool_out}")
    def match(self,matching):
        """Services of this registry that a matching dictionary selects, or a named stop when that is not derived.
        The registry holds IOSurfaceRoot (provided here) and no driver or hardware services: no kexts are loaded and
        this machine has no device tree and no GPU. Classes/names xnu itself always publishes stop rather than be absent."""
        if not isinstance(matching,dict):raise ValueError(f'IOKit matching {matching!r} needs implementation')
        if (set(matching)=={'IOPropertyMatch'} and isinstance(matching['IOPropertyMatch'],dict)
                and set(matching['IOPropertyMatch'])=={'backlight-control'}
                and matching['IOPropertyMatch']['backlight-control'] is True):
            # No backlight controller or backlight-control property is
            # published in this guest registry. The simulator framebuffer
            # does not expose the Windows panel as an IOKit backlight.
            return []
        if (set(matching)=={'IOPropertyMatch'} and isinstance(matching['IOPropertyMatch'],dict)
                and set(matching['IOPropertyMatch'])=={'NVMe SMART Capable'}
                and matching['IOPropertyMatch']['NVMe SMART Capable'] is True):
            # This registry publishes no NVMe/disk services or SMART property.
            # A property match therefore selects no entries; host Windows
            # storage is not exposed as an IOKit driver in this guest.
            return []
        usage_keys=matching.keys()-{'IOProviderClass'}
        if (matching.get('IOProviderClass')=='IOHIDDevice' and usage_keys
                and usage_keys<={'DeviceUsagePage','DeviceUsage','PrimaryUsagePage','PrimaryUsage'}
                and all(type(matching[key]) is int and 0<=matching[key]<=0xffffffff for key in usage_keys)):
            # Usage properties narrow the provider-class query. This registry
            # has no IOHIDDevice entries, so its filtered subset is empty too.
            # Simulator touchscreen/HID relay input uses its separate transport.
            return []
        if set(matching)=={'IORegistryEntryID'} and type(matching['IORegistryEntryID']) is int and 0<=matching['IORegistryEntryID']<1<<64:
            # An entry-ID dictionary selects an actual registry object.
            # The Vulkan adapter's Metal registryID does not publish an
            # IOKit hardware driver; an ID absent from this registry misses.
            return [item for item in getattr(self,'services',{}).values()
                    if item.get('registry_id')==matching['IORegistryEntryID']]
        if set(matching)=={'IONameMatch'} and isinstance(matching['IONameMatch'],str):
            name=matching['IONameMatch']
            if name=='IOSurfaceRoot':return [self.service('IOSurfaceRoot')]
            if name in KERNEL_CLASSES|ALWAYS_PRESENT_NAMES:raise ValueError(f'IOKit matching for always-present service {name!r} needs implementation')
            return []
        if set(matching)=={'IOProviderClass'} and isinstance(matching['IOProviderClass'],str):
            cls=matching['IOProviderClass']
            if cls=='IOSurfaceRoot':return [self.service('IOSurfaceRoot')]
            # xnu's platform expert publishes exactly one on every Mac, so it exists here too. No model or board identity comes with it: requests on it stop by name until each is derived.
            if cls=='IOPlatformExpertDevice':return [self.service('IOPlatformExpertDevice')]
            # So with IOResources: one on every Mac, from memory of xnu IOService. Measured asker: real HALSystem::InitializeShell, r70, waiting for it to be published. Requests on it stop by name until each is derived.
            if cls=='IOResources':return [self.service('IOResources')]
            if cls=='IOPMrootDomain' and power_root():return [self.service('IOPMrootDomain')]
            if cls in KERNEL_CLASSES|ALWAYS_PRESENT_NAMES:raise ValueError(f'IOKit matching for kernel class {cls!r} needs implementation')
            return []
        # IOService::matchInternal (xnu IOService.cpp) conjunctively matches
        # the BSD name and IOPropertyMatch. An empty BSD-name candidate set
        # stays empty under an additional property predicate. This registry
        # publishes no BSD network driver; host socket transport does not
        # publish an IONetworkInterface. Do not invent an en0 or a MAC address.
        # Scope this new composition to the measured primary-interface shape.
        import os
        if (os.environ.get('LUMENWING_IOKIT_BSD_PRIMARY_MATCH')=='1'
                and set(matching)=={'BSD Name','IOPropertyMatch'}
                and isinstance(matching['BSD Name'],str)
                and isinstance(matching['IOPropertyMatch'],dict)
                and set(matching['IOPropertyMatch'])=={'IOPrimaryInterface'}
                and type(matching['IOPropertyMatch']['IOPrimaryInterface']) is bool):
            candidates=self.match({'BSD Name':matching['BSD Name']})
            if not candidates:return []
            # If a future BSD provider exists, its property representation
            # needs a real implementation; never discard a valid candidate.
            raise ValueError('IOKit primary-interface property matching for existing BSD services needs implementation')
        # This registry holds no disk media, so no BSD name selects one; the view's device name, macrun-view, is not a disk.
        # Measured askers: real APFS.framework under sharedfilelistd ({'BSD Name': ...}) and real CoreServicesInternal
        # under Xcode workspace DerivedData volume lookup ({'BSD Name': 'macrun-view', 'IOProviderClass': 'IOMedia'}, r91).
        if 'BSD Name' in matching and isinstance(matching['BSD Name'],str) and set(matching)<={'BSD Name','IOProviderClass'}:
            cls=matching.get('IOProviderClass')
            if cls is None:return []
            if isinstance(cls,str) and cls not in KERNEL_CLASSES|ALWAYS_PRESENT_NAMES|{'IOSurfaceRoot'}:return []
        # Media by device number, as for 'BSD Name' above: no disk media here, so none. Measured asker 2026-11-30: real Security code-signing
        # validation in simulator-trampoline ({'BSD Major': 0, 'BSD Minor': 2096}, the device of the file it checks).
        if set(matching)<={'BSD Major','BSD Minor','IOProviderClass'} and {'BSD Major','BSD Minor'}<=set(matching):
            cls=matching.get('IOProviderClass')
            if cls is None or (isinstance(cls,str) and cls not in KERNEL_CLASSES|ALWAYS_PRESENT_NAMES|{'IOSurfaceRoot'}):return []
        raise ValueError(f'IOKit matching {matching!r} needs implementation')
    def iterator(self,items):
        return self.kernel.new_port('iokit_iterator',items=list(items),position=0)
    def rpc(self,port,name,message,bits,body):
        self.requests.append((port['kind'],message,body.hex()))
        self.kernel.record(dict(kind='iokit',port=port['kind'],message=message,body=body.hex()[:512]))
        if port['kind']=='iokit_connect' and message==2816 and port['client']['cls']=='RootDomainUserClient':
            # IOUserClient.cpp is_io_service_close marks a non-shared
            # client closed once and returns success for repeated closes.
            # This root domain owns no pending power transitions.
            if body:raise ValueError('Malformed io_service_close request')
            port['client']['closed']=True
            self.kernel.record(dict(kind='iokit',action='power client closed'))
            return False,NDR+struct.pack('<i',0)
        if port['kind']=='iokit_master' and message==2881:
            # io_service_get_matching_services_bin(main, matching[inband], &iterator): reply 2981 complex, 40 bytes, one
            # port descriptor (IOKit 0x184e70428..4a0). IOSurface's connect loop (0x18762d4b8..500) sleeps and retries until
            # IOSurfaceRoot exists, so it is provided as a service object here; requests on it stop until derived.
            if len(body)<12:raise ValueError('Malformed io_service_get_matching_services_bin request')
            count=struct.unpack_from('<I',body,8)[0]
            if count>4096 or len(body)!=12+((count+3)&~3):raise ValueError('Malformed io_service_get_matching_services_bin request')
            matching=unserialize_binary(body[12:12+count])
            self.kernel.record(dict(kind='iokit',action='matching-services',matching=repr(matching)[:300]))
            # xnu internal_io_service_get_matching_services: success with an iterator over the current matches.
            return True,struct.pack('<IIIHBB',1,self.iterator(self.match(matching)),0,0,17,0)
        if port['kind']=='iokit_master' and message==2884:
            # io_service_add_notification_bin(main, type io_name_t, matching[inband], wake_port MAKE_SEND, reference[]) ->
            # notification object (device.defs LP64). Body: descriptor count 1 + port descriptor (wake port), NDR,
            # name offset/count + string (padded 4), matching count + bytes (padded 4), reference count + u64s.
            # xnu internal_io_service_add_notification: an IOServiceUserNotification whose iterator yields the current
            # matches; later publication would message the wake port. Nothing is ever published here.
            # Reply checked by IOKit 0x184e72834..8c8 (stub called from IOServiceAddMatchingNotification): id 2984, complex,
            # 40 bytes, one port descriptor, disposition 17. Measured caller: Metal MTLCopyAllDevices, IOServicePublish of
            # {IOProviderClass: IOAccelerator} (client-codex-live-c8).
            if len(body)<32 or struct.unpack_from('<I',body,0)[0]!=1:raise ValueError('Malformed io_service_add_notification_bin request')
            wake=struct.unpack_from('<I',body,4)[0];cursor=24
            offset,count=struct.unpack_from('<II',body,cursor);cursor+=8
            if offset or count>128:raise ValueError('Malformed io_service_add_notification_bin request')
            kind=body[cursor:cursor+count].split(bytes(1))[0].decode('utf8','replace');cursor+=(count+3)&~3
            size=struct.unpack_from('<I',body,cursor)[0];cursor+=4
            if size>4096:raise ValueError('Malformed io_service_add_notification_bin request')
            matching=unserialize_binary(body[cursor:cursor+size]);cursor+=(size+3)&~3
            refs=struct.unpack_from('<I',body,cursor)[0];cursor+=4
            if refs>8 or len(body)!=cursor+8*refs:raise ValueError('Malformed io_service_add_notification_bin request')
            reference=struct.unpack_from(f'<{refs}Q',body,cursor)
            if kind not in NOTIFICATION_TYPES:raise ValueError(f'IOKit notification type {kind!r} needs implementation')
            items=self.match(matching) if kind!='IOServiceTerminate' else []
            notification=self.iterator(items)
            self.kernel.ports[notification].update(notification=dict(type=kind,matching=matching,wake_port=wake,reference=reference))
            self.kernel.record(dict(kind='iokit',action='add-notification',type=kind,matching=repr(matching)[:200],current=len(items)))
            return True,struct.pack('<IIIHBB',1,notification,0,0,17,0)
        if port['kind']=='iokit_object' and message==2862:
            # io_service_open_extended(service, owningTask, connect_type, ndr, properties[OOL]) -> result, connection.
            # Request body: descriptor count 2 (task port, OOL properties), NDR, u32 type, 8-byte ndr, u32 propertiesCnt.
            # Reply checked by IOKit 0x184e70cb8..d48: id 2962, complex, 52 bytes, one port descriptor, NDR, result.
            if len(body)!=56 or struct.unpack_from('<I',body,0)[0]!=2:raise ValueError('Malformed io_service_open_extended request')
            connect_type,properties=struct.unpack_from('<I',body,40)[0],struct.unpack_from('<I',body,52)[0]
            cls=port['object']['cls']
            if cls=='IOPMrootDomain' and connect_type==0 and not properties: # IORegisterForSystemPower's connection, for allowing or cancelling a sleep that never comes
                connection=self.kernel.new_port('iokit_connect',client=dict(cls='RootDomainUserClient',service=cls,surfaces={}))
                return True,struct.pack('<IIIHBB',1,connection,0,0,17,0)+NDR+struct.pack('<i',0)
            if cls!='IOSurfaceRoot' or connect_type!=0 or properties:
                raise ValueError(f'IOKit open of {cls} type {connect_type} with {properties} property bytes needs implementation')
            # IOSurface (0x18762d580) opens IOSurfaceRoot with type 0: a user client whose methods stop until derived.
            connection=self.kernel.new_port('iokit_connect',client=dict(cls='IOSurfaceRootUserClient',service=cls,surfaces={}))
            return True,struct.pack('<IIIHBB',1,connection,0,0,17,0)+NDR+struct.pack('<i',0)
        if port['kind']=='iokit_object' and message==2869 and port['object']['cls']=='IOPMrootDomain':
            # io_service_add_interest_notification_64(service, type, wake port, reference), read in IOKit 0x1d0323084: reply 2969, one port descriptor. This machine never
            # sleeps or changes power state, so nothing is ever sent to the wake port.
            if len(body)<36 or struct.unpack_from('<I',body)[0]!=1:raise ValueError('Malformed io_service_add_interest_notification request')
            offset,count=struct.unpack_from('<II',body,24);cursor=32+((count+3)&~3)
            if offset or not 1<=count<=128 or len(body)<cursor+4 or body[31+count]!=0:raise ValueError('Malformed io_service_add_interest_notification name')
            interest=body[32:31+count].decode('utf8');refs=struct.unpack_from('<I',body,cursor)[0];cursor+=4
            if refs>8 or len(body)!=cursor+8*refs:raise ValueError('Malformed io_service_add_interest_notification reference')
            if interest!='IOAppPowerStateInterest':raise ValueError(f'Power interest {interest!r} needs implementation')
            reference=struct.unpack_from(f'<{refs}Q',body,cursor)
            self.kernel.record(dict(kind='iokit',action='add-interest',cls=port['object']['cls'],interest=interest))
            return True,struct.pack('<IIIHBB',1,self.kernel.new_port('iokit_notification',wake_port=struct.unpack_from('<I',body,4)[0],interest=interest,reference=reference),0,0,17,0)
        if port['kind']=='iokit_connect' and message==2866:
            # io_connect_async_method, as io_connect_method with a wake port and a reference first. Only real IOSurfaceClientSetSurfaceNotify 0x18762f6f8 (selector 17, no scalars, a 24-byte struct), from real RenderBox's SurfacePool, r76's icon service. It registers for surface notifications: nothing here ever sends one, so it is kept and stays quiet, which is true of this system. The reply is io_connect_method's, id 2966, with no outputs.
            if len(body)<28 or struct.unpack_from('<I',body)[0]!=1:raise ValueError('Malformed io_connect_async_method request')
            wake=struct.unpack_from('<I',body,4)[0];references=struct.unpack_from('<I',body,24)[0]
            cursor=28+8*references
            if references>8 or len(body)<cursor+12:raise ValueError('Malformed io_connect_async_method request')
            selector,scalars,inband=struct.unpack_from('<III',body,cursor)
            client=port['client']
            if client.get('cls')=='IOSurfaceRootUserClient' and selector==40 and not scalars and not inband and references==3:
                # Actual IOSurfaceSharedEventAddEventListener registers a
                # wake port and (reserved, callback, listener object). It
                # does not ask to signal an event. Keep each registration;
                # event creation/arming/signaling remain separate methods.
                if len(body)!=cursor+52 or any(body[cursor+12:]):raise ValueError('Malformed IOSurface event listener registration')
                reference=struct.unpack_from('<3Q',body,28)
                if reference[0] or not all(reference[1:]) or not wake:raise ValueError('Malformed IOSurface event listener reference')
                listeners=client.setdefault('event_listeners',{})
                if reference[2] in listeners:raise ValueError('Duplicate IOSurface event listener registration')
                listeners[reference[2]]=dict(wake=wake,reference=reference)
                self.kernel.record(dict(kind='iokit',action='surface event listener registered',listener=hex(reference[2]),wake=hex(wake)))
                return False,NDR+struct.pack('<iI',0,0)+struct.pack('<IQ',0,0)
            if client.get('cls')!='IOSurfaceRootUserClient' or selector!=17 or scalars or inband!=24 or references!=3:
                raise ValueError(f"IOKit async method {selector} on {client.get('cls')} needs implementation; body={body.hex()[:300]}")
            client['surface_notify']=dict(wake=wake,reference=struct.unpack_from('<3Q',body,28))
            self.kernel.record(dict(kind='iokit',action='surface notify registered',client=client['cls'],wake=hex(wake)))
            return False,NDR+struct.pack('<iI',0,0)+struct.pack('<IQ',0,0)
        if port['kind']=='iokit_connect' and message==2865:
            # io_connect_method (osfmk/device/device.defs, LP64): request NDR, selector, scalar_input[cnt] (u64),
            # inband_input[cnt] (padded 4), ool_input u64, ool_input_size u64, inband_outputCnt, scalar_outputCnt,
            # ool_output u64, ool_output_size u64. Reply NDR, RetCode, inband_output[cnt] (padded 4), scalar_output[cnt]
            # (u64), ool_output_size u64.
            if len(body)<20:raise ValueError('Malformed io_connect_method request')
            selector,scalars=struct.unpack_from('<II',body,8)
            if scalars>16:raise ValueError('Malformed io_connect_method request')
            cursor=16;scalar_input=struct.unpack_from(f'<{scalars}Q',body,cursor);cursor+=8*scalars
            inband_count=struct.unpack_from('<I',body,cursor)[0];cursor+=4
            if inband_count>4096:raise ValueError('Malformed io_connect_method request')
            inband_input=body[cursor:cursor+inband_count];cursor+=(inband_count+3)&~3
            if len(body)!=cursor+40:raise ValueError('Malformed io_connect_method request')
            ool_input,ool_input_size,inband_out_max,scalar_out_max,ool_output,ool_output_size=struct.unpack_from('<QQIIQQ',body,cursor)
            result,inband_out,scalar_out=self.connect_method(port['client'],selector,scalar_input,inband_input,(ool_input,ool_input_size),
                                                             inband_out_max,scalar_out_max,(ool_output,ool_output_size))
            if len(inband_out)>inband_out_max or len(scalar_out)>scalar_out_max:raise ValueError('IOKit method output exceeds the caller buffer')
            reply=NDR+struct.pack('<iI',result,len(inband_out))+inband_out+bytes((-len(inband_out))&3)
            return False,reply+struct.pack(f'<I{len(scalar_out)}QQ',len(scalar_out),*scalar_out,0)
        if port['kind']=='iokit_iterator' and message==2802:
            # io_iterator_next(iterator, &object) -> xnu is_io_iterator_next: the next object (retained) and success, or
            # kIOReturnNoDevice when exhausted (a plain error reply).
            if body[8:]:raise ValueError('Malformed io_iterator_next request')
            if port['position']>=len(port['items']):return False,NDR+struct.pack('<i',kIOReturnNoDevice)
            item=port['items'][port['position']];port['position']+=1
            return True,struct.pack('<IIIHBB',1,self.object_right(item),0,0,17,0)
        if port['kind']=='iokit_master' and message==2827:
            # io_registry_get_root_entry(main, &root), named from real IOKit's symbols. The same root as the path IOService:/. Measured asker: real IORegistryGetRootEntry, under real audio HAL start, r70.
            if body:raise ValueError('Malformed io_registry_get_root_entry request')
            return True,struct.pack('<IIIHBB',1,self.object_right(self.service('IORegistryRoot')),0,0,17,0)
        if port['kind']=='iokit_master' and message==2806:
            if len(body)<20:raise ValueError('Malformed io_registry_create_iterator request')
            offset,count=struct.unpack_from('<II',body,8);end=16+((count+3)&~3)
            if offset or not 1<=count<=128 or len(body)!=end+4 or body[16+count-1]:
                raise ValueError('Malformed io_registry_create_iterator plane')
            plane=body[16:16+count-1].decode('utf8','strict')
            options=struct.unpack_from('<I',body,end)[0]
            if plane!='IODeviceTree':raise ValueError(f'IOKit iterator over {plane!r} needs implementation')
            # IORegistryIterator::iterateOver rejects a null plane;
            # is_io_registry_create_iterator returns kIOReturnBadArgument.
            # There is no device tree plane in this software registry.
            self.kernel.record(dict(kind='iokit',action='registry plane absent',plane=plane,options=options))
            return False,NDR+struct.pack('<i',0xe00002c2-(1<<32))
        if port['kind']=='iokit_master' and message==2809:
            # io_registry_entry_from_path(main, path) -> xnu is_io_registry_entry_from_path: kIOReturnSuccess with the entry,
            # or with NULL when IORegistryEntry::fromPath finds none. Request: NDR, u32 offset, u32 count (<=512), path.
            # Reply checked by IOKit 0x184e74378..400: id 2909, complex, 40 bytes, one port descriptor (disposition 17).
            if len(body)<16:raise ValueError('Malformed io_registry_entry_from_path request')
            offset,count=struct.unpack_from('<II',body,8)
            if offset or count>512 or len(body)!=16+((count+3)&~3):raise ValueError('Malformed io_registry_entry_from_path request')
            path=body[16:16+count].split(bytes(1))[0].decode('utf8','replace')
            if path=='IOService:/':
                # The registry's root, which every Mac has. Measured asker: real AppleSystemInfo's ASI_CopyIOPlatformSerialNumberString, from real DVTFoundation, r70. Its properties are absent below: this machine has no serial number, and none is invented.
                item=self.service('IORegistryRoot')
                self.kernel.record(dict(kind='iokit',action='from_path',path=path,found=True))
                return True,struct.pack('<IIIHBB',1,self.object_right(item),0,0,17,0)
            if path=='IOPower:/IOPowerConnection/IOPMrootDomain' and power_root():
                self.kernel.record(dict(kind='iokit',action='from_path',path=path,found=True))
                return True,struct.pack('<IIIHBB',1,self.object_right(self.service('IOPMrootDomain')),0,0,17,0)
            # This kernel has no power management, as hw.willshutdown's absence says too. So the power plane's root domain is absent: real IORegistryEntryFromPath returns no entry, and its caller decides. Measured on r70, stop 30. A real Mac has one, so a caller needing it will behave differently here; inferred that this is safer than inventing a power manager's answers.
            # So with the HID system: this registry has no drivers, and input reaches real AppKit as WindowServer events. Measured on r72 with the welcome window up. A real Mac has one; a caller needing it will behave differently here.
            if path in ('IOPower:/IOPowerConnection/IOPMrootDomain','IOService:/IOResources/IOHIDSystem'):
                self.kernel.record(dict(kind='iokit',action='from_path',path=path,found=False,note='no such driver here'))
                return True,struct.pack('<IIIHBB',1,0,0,0,17,0)
            if not path.startswith('IODeviceTree:'):
                raise ValueError(f'IOKit registry path {path!r} needs implementation (only absent DeviceTree entries are derived)')
            # This machine is not an Apple board and has no device tree: every IODeviceTree entry is absent.
            self.kernel.record(dict(kind='iokit',action='from_path',path=path,found=False))
            return True,struct.pack('<IIIHBB',1,0,0,0,17,0)
        if port['kind']=='iokit_master' and message==2880:
            # io_service_get_matching_service_bin(main, matching[inband], &service) -> xnu internal_io_service_get_matching_
            # service: copyMatchingService, kIOReturnNotFound when nothing matches (plain error reply: NDR + RetCode).
            if len(body)<12:raise ValueError('Malformed io_service_get_matching_service_bin request')
            count=struct.unpack_from('<I',body,8)[0]
            if count>4096 or len(body)!=12+((count+3)&~3):raise ValueError('Malformed io_service_get_matching_service_bin request')
            matching=unserialize_binary(body[12:12+count])
            self.kernel.record(dict(kind='iokit',action='matching',matching=repr(matching)[:300]))
            # xnu internal_io_service_get_matching_service: the first match, or kIOReturnNotFound (plain error reply).
            found=self.match(matching)
            if not found:return False,NDR+struct.pack('<i',kIOReturnNotFound)
            return True,struct.pack('<IIIHBB',1,self.object_right(found[0]),0,0,17,0)
        if port['kind']=='iokit_master' and message==2877:
            # io_server_version(main, &version) -> xnu is_io_server_version: IOKIT_SERVER_VERSION, 20190926 in the xnu
            # source at hand (osfmk/device/device_types.h:78). 27.2 IOKit (IOMasterPort 0x184e6f31c..33c) only checks
            # version > 20140420. Reply: NDR, return code, uint64. Routine number by preprocessed device.defs (LP64).
            if body[8:]:raise ValueError('Malformed io_server_version request')
            return False,NDR+struct.pack('<iQ',0,20190926)
        if port['kind']=='iokit_iterator' and message==2834:
            # io_iterator_is_valid(iterator, &valid), named from real IOKit's IOIteratorIsValid: the registry here never changes under an iterator, so it stays valid.
            if body:raise ValueError('Malformed io_iterator_is_valid request')
            return False,NDR+struct.pack('<ii',0,1)
        if port['kind']=='iokit_object' and message==2879 and port['object']['cls'] in ('IOPlatformExpertDevice','IORegistryRoot','IOPMrootDomain'):
            # io_registry_entry_get_property_bin, as real IORegistryEntrySearchCFProperty sends it: NDR, plane and property name, options. Answered as 2889 below: nothing is on this device.
            cursor=8;names=[]
            for _ in range(2):
                if len(body)<cursor+8:raise ValueError('Malformed io_registry_entry_get_property_bin request')
                offset,count=struct.unpack_from('<II',body,cursor);cursor+=8
                if offset or count>128 or len(body)<cursor+((count+3)&~3):raise ValueError('Malformed io_registry_entry_get_property_bin request')
                names.append(body[cursor:cursor+count].split(bytes(1))[0].decode('utf8','replace'));cursor+=(count+3)&~3
            if len(body)!=cursor+4 or names[1]=='IORegistryEntryPropertyKeys':raise ValueError(f'io_registry_entry_get_property_bin of {names} needs implementation; body={body.hex()[:300]}')
            self.kernel.record(dict(kind='iokit',action='property-absent',cls=port['object']['cls'],property=names[1]))
            return False,NDR+struct.pack('<i',kIOReturnNotFound)
        if port['kind']=='iokit_object' and message==2889 and port['object']['cls'] in ('IOPlatformExpertDevice','IORegistryRoot','IOPMrootDomain'):
            # io_registry_entry_get_property_bin_buf (device.defs): NDR, plane and property io_name_t (offset, count, bytes padded 4), options, buf u64, bufsize u64.
            # xnu is_io_registry_entry_get_property_bin_buf: a property the entry lacks is kIOReturnNotFound, a plain error reply, and real IORegistryEntryCreateCFProperty
            # returns NULL. Inferred: nothing is on this device, since no model or board identity is invented; a real Mac's has values, such as region-info. Each name asked is in the trace.
            cursor=8;names=[]
            for _ in range(2):
                if len(body)<cursor+8:raise ValueError('Malformed io_registry_entry_get_property_bin_buf request')
                offset,count=struct.unpack_from('<II',body,cursor);cursor+=8
                if offset or count>128 or len(body)<cursor+((count+3)&~3):raise ValueError('Malformed io_registry_entry_get_property_bin_buf request')
                names.append(body[cursor:cursor+count].split(bytes(1))[0].decode('utf8','replace'));cursor+=(count+3)&~3
            if len(body)!=cursor+20:raise ValueError('Malformed io_registry_entry_get_property_bin_buf request')
            if names[1]=='IORegistryEntryPropertyKeys':raise ValueError(f"IOKit property keys of {port['object']['cls']} need implementation")
            self.kernel.record(dict(kind='iokit',action='property-absent',cls=port['object']['cls'],property=names[1]))
            return False,NDR+struct.pack('<i',kIOReturnNotFound)
        raise ValueError(f"IOKit routine {message} on {port['kind']} needs implementation; body={body.hex()[:400]}")
