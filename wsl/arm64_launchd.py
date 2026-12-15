"""Single guest bootstrap namespace; absent services return BOOTSTRAP_UNKNOWN_SERVICE.
Wire shape measured from 27.2 bootstrap_look_up; no daemon completion invented.
"""
import os,re,struct
from dataclasses import dataclass
MAGIC=0x40585043
# The iOS 27.2 simulator's libxpc writes the same XPC v5 layout under another magic, bytes '?cpx' (measured 2026-11-30, the iOS notifyd's
# check-in, routine 206). A reply goes back in the magic its request came in: requests are handled one at a time, so the last one decoded names it.
SIM_MAGIC=0x7870633f
_reply_magic=[MAGIC]

@dataclass(frozen=True)
class MachSend:
    name:int

@dataclass(frozen=True)
class MachRecv:
    name:int
class UInt(int):pass
class UUID(bytes):pass # an XPC uuid value: 16 raw bytes, no length
def encode_value(value):
    if isinstance(value,MachSend):return struct.pack('<I',0xd000)
    if isinstance(value,UUID):
        if len(value)!=16:raise ValueError('An XPC uuid is 16 bytes')
        return struct.pack('<I',0xa000)+bytes(value) # XPC wire type 0xa000, as libxpc's uuid type
    if isinstance(value,MachRecv):return struct.pack('<I',0x15000)
    if isinstance(value,bool):return struct.pack('<II',0x2000,int(value)) # Before int: a bool is one. Layout as the decoder below measured it.
    if isinstance(value,UInt):return struct.pack('<IQ',0x4000,value)
    if isinstance(value,int):return struct.pack('<Iq',0x3000,value)
    if isinstance(value,str):
        raw=value.encode()+b'\0';return struct.pack('<II',0x9000,len(raw))+raw+bytes((-len(raw))&3)
    if isinstance(value,dict):
        content=dictionary_content(value);return struct.pack('<II',0xf000,len(content))+content
    if isinstance(value,(list,tuple)): # Real libxpc reads this in the service-launch test: an array is a dictionary's layout without keys.
        content=struct.pack('<I',len(value))+b''.join(encode_value(item) for item in value);return struct.pack('<II',0xe000,len(content))+content
    raise ValueError('Unsupported bootstrap reply value')
def dictionary_content(values):
    content=struct.pack('<I',len(values))
    for key,value in values.items():
        raw=key.encode()+b'\0';content+=raw+bytes((-len(raw))&3)+encode_value(value)
    return content
def encode_dictionary(values):
    content=dictionary_content(values)
    return struct.pack('<4I',_reply_magic[0],5,0xf000,len(content))+content
def decode_dictionary(blob,descriptors=()):
    if len(blob)<20 or struct.unpack_from('<I',blob)[0] not in (MAGIC,SIM_MAGIC) or struct.unpack_from('<II',blob,4)!=(5,0xf000):
        raise ValueError('Bootstrap message is not a measured XPC-v5 dictionary')
    _reply_magic[0]=struct.unpack_from('<I',blob)[0]
    ports=iter(descriptors)
    def value(key,kind,cursor):
        if kind in (0x3000,0x4000):return struct.unpack_from('<q' if kind==0x3000 else '<Q',blob,cursor)[0],cursor+8
        if kind==0x2000:return bool(struct.unpack_from('<I',blob,cursor)[0]),cursor+4
        if kind==0xa000:return blob[cursor:cursor+16].hex(),cursor+16
        if kind==0x9000:
            size=struct.unpack_from('<I',blob,cursor)[0];cursor+=4;return blob[cursor:cursor+size].rstrip(bytes(1)).decode(),cursor+((size+3)&~3)
        if kind==0x8000: # data: u32 size, the bytes, padded to 4 (as strings). First in a job submission's dictionary, 2026-11-30.
            size=struct.unpack_from('<I',blob,cursor)[0];cursor+=4;return blob[cursor:cursor+size],cursor+((size+3)&~3)
        if kind in (0xd000,0x15000,0x12000):return next(ports)['name'],cursor
        if kind==0x1000:return None,cursor
        if kind==0xf000:return dictionary(cursor) # Nested dictionary, measured in routine 802 (paths, environment).
        if kind==0xe000:return array(cursor)      # Array, as encode_value writes it: a dictionary's layout without keys. Measured 2026-11-30: ProgramArguments.
        raise ValueError(f'Bootstrap dictionary field {key!r}, type{kind:#x} is not implemented')
    def bounds(cursor):
        length,count=struct.unpack_from('<II',blob,cursor);end_at=cursor+4+length
        # Each entry takes at least 4 bytes (a type word), which bounds the count by the length.
        if end_at>len(blob) or count*4>length:raise ValueError(f'Malformed bootstrap container bounds: offset {cursor}, length {length}, count {count}, message {len(blob)} bytes')
        return count,end_at,cursor+8
    def array(cursor):
        count,end_at,cursor=bounds(cursor);result=[]
        for index in range(count):
            kind=struct.unpack_from('<I',blob,cursor)[0];item,cursor=value(f'[{index}]',kind,cursor+4);result.append(item)
        if cursor>end_at:raise ValueError('Bootstrap array overruns its stated length')
        return result,cursor
    def dictionary(cursor):
        # Dictionary payload as measured: u32 byte length (from the count), u32 count, then key/value pairs.
        count,end_at,cursor=bounds(cursor);result={}
        for _ in range(count):
            end=blob.index(0,cursor);key=blob[cursor:end].decode();cursor=(end+4)&~3
            kind=struct.unpack_from('<I',blob,cursor)[0];result[key],cursor=value(key,kind,cursor+4)
        if cursor>end_at:raise ValueError(f'Bootstrap dictionary at {end_at} overruns its stated length')
        return result,cursor
    return dictionary(12)[0]
# Every .xpc bundle in the 27.2 OS image under /System/Library and /usr/lib, with its CFBundleIdentifier (measured; see the
# data file's header). The search had no depth limit, so a bundle absent from it has no XPCServices in that image.
_XPC_SERVICES_FILE=os.path.join(os.path.dirname(os.path.abspath(__file__)),'macos-27.2-xpcservices.tsv')
MEASURED_ROOTS=('/System/Library/','/usr/lib/')
def measured_xpc_services():
    services={}
    with open(_XPC_SERVICES_FILE,encoding='utf8') as handle:
        for line in handle:
            if not line.startswith('/'):continue
            directory,bundle,identifier=line.rstrip(chr(10)).split(chr(9))
            services.setdefault(directory,[]).append((bundle,identifier))
    return services
def bundle_of(path):
    """The innermost bundle directory (.framework/.bundle/.app/.menu/.xpc) enclosing an image path, or None."""
    parts=path.split('/');found=None
    for index,part in enumerate(parts[:-1]):
        if '.' in part and part.rsplit('.',1)[-1] in ('framework','bundle','app','menu','xpc'):found='/'.join(parts[:index+1])
    return found
def embedded_services(bundle,services):
    """The bundle's own XPCServices (bundle/XPCServices, bundle/Contents/XPCServices or bundle/Versions/<v>/XPCServices),
    not those of bundles nested inside it."""
    pattern=re.compile(re.escape(bundle)+r'/(Contents/|Versions/[^/]+/)?XPCServices')
    return [(directory,entry,identifier) for directory,entries in services.items() if pattern.fullmatch(directory) for entry,identifier in entries]
def services_on_disk(path):
    """The XPC services an image's own bundle really holds, read from the bundle on disk: (directory, .xpc name, CFBundleIdentifier). For an image inside the running app, which
    the measured OS list does not cover. An .ideplugin or similar is a bundle here too."""
    import glob,plistlib
    parts=path.split('/');bundle=None
    for index,part in enumerate(parts[:-1]):
        if '.' in part and part.rsplit('.',1)[-1] in ('framework','bundle','app','menu','xpc','ideplugin','xcplugin','dvtplugin','plugin','appex','simdeviceio'):bundle='/'.join(parts[:index+1])
    if bundle is None:return []
    found=[]
    for folder in (bundle+'/XPCServices',bundle+'/Contents/XPCServices',*sorted(glob.glob(glob.escape(bundle)+'/Versions/*/XPCServices'))):
        if os.path.islink(folder) or not os.path.isdir(folder):continue # Versions/Current is a link to the same folder.
        for entry in sorted(os.listdir(folder)):
            if not entry.endswith('.xpc'):continue
            for info in (f'{folder}/{entry}/Contents/Info.plist',f'{folder}/{entry}/Info.plist'):
                if os.path.exists(info):
                    with open(info,'rb') as stream:found.append((folder,entry,plistlib.load(stream)['CFBundleIdentifier']))
                    break
            else:raise ValueError(f'XPC service {folder}/{entry} has no Info.plist')
    return found
SIM_LAUNCHD_NAME='com.apple.xpc.sim.launchd.macrun' # this launchd, as the simulator launchd of runtime daemons (LUMENWING_RUNTIME_DAEMONS)
# Lookup flags with which libxpc names an instance (xpc_connection_set_instance): 4 measured from the
# service-launch test's real libxpc client, 0x20 from real xcodebuild's DVTSourceControl Git connections.
XPC_INSTANCE_LOOKUP_FLAGS=(4,0x20)

class Launchd:
    def __init__(self,kernel):self.kernel=kernel;self.services={};self.requests=[];self.per_pid_services={}
    def calling_xpc_instance(self):
        caller=struct.unpack('<8I',self.caller())[5]
        return next((entry for entry in self.__dict__.get('xpc_instances',{}).values()
                     if entry['pid']==caller),None)
    def instance_service_port(self,name):
        instance=self.calling_xpc_instance()
        if instance is None:return None
        return instance['ports'].get(name) or instance['ports'].get(f"{instance['identifier']}.{name}")
    def caller(self):
        # The requester's audit token: it differs from this kernel's own when the request came from another task (arm64_task_link).
        return self.__dict__.get('requester_audit') or self.kernel._audit()
    def success(self,values,descriptors=()):
        # libxpc validates successful launchd replies against the requester's
        # PID and exec generation (27.2 libxpc at0x184b69890).
        token=struct.unpack('<8I',self.caller())
        values=dict(values,req_pid=UInt(token[5]),rec_execcnt=UInt(token[7]))
        return dict(id=0x20000000,body=encode_dictionary(values),descriptors=list(descriptors))
    def register_embedded_services(self,paths,routine):
        """What launchd does with a process's image paths (routines 800/802, domain 3): the XPC services embedded in each
        image's bundle join the process's pid domain, found by name and launched on demand. Registration uses the measured
        27.2 image; launching any of them is not implemented, so a lookup of one stops by name (see handle). A path outside
        the measured image stops here rather than being taken to have no services."""
        services=getattr(self,'_measured_xpc_services',None) or measured_xpc_services();self._measured_xpc_services=services
        roots,app=getattr(self.kernel,'file_roots',None) or ((),None) # The app, and the library roots staged in the view: what they hold is on disk.
        folders=tuple(str(folder)+'/' for folder in (*roots,*(getattr(self.kernel,'view_allowed',None) or ()),*((app,) if app is not None else ()))) # view_allowed: real targets of links staged in a root.
        inside=[path for path in paths if path.startswith(folders)] if folders else []
        # A guest path the view shows, whose real files are in a staged root. Measured, r70: real CoreDevice names itself by its bundle, /Library/Developer/PrivateFrameworks/CoreDevice.framework, and holds a real CoreDeviceService.xpc. Found here, not launched unless listed in LUMENWING_LAUNCH_SERVICES.
        viewed={}
        host_path=getattr(self.kernel,'host_path',None)
        for path in paths:
            if path in inside or path.startswith(MEASURED_ROOTS) or host_path is None:continue
            host=host_path(path)
            if host is not None and os.path.exists(host):viewed[path]=host
        outside=sorted(path for path in paths if not path.startswith(MEASURED_ROOTS) and path not in inside and path not in viewed)
        if outside:raise ValueError(f'launchd routine {routine}: images outside the measured 27.2 image: {outside}')
        self.pid_domain_services=getattr(self,'pid_domain_services',{})
        for path in inside:
            for directory,entry,identifier in services_on_disk(path):
                self.pid_domain_services.setdefault(identifier,dict(bundle=f'{directory}/{entry}',image=path,routine=routine))
        for path,host in viewed.items():
            view_root=host[:-len(path)] if host.endswith(path) else ''
            for directory,entry,identifier in services_on_disk(f'{host}/image' if os.path.isdir(host) else host): # services_on_disk looks at an image's folders, and path may be the bundle itself.
                self.pid_domain_services.setdefault(identifier,dict(bundle=f'{directory[len(view_root):]}/{entry}',image=path,routine=routine))
        for path in paths:
            if path in inside or path in viewed:continue
            bundle=bundle_of(path)
            if bundle is None:continue # A plain library outside any bundle embeds no XPC services.
            for directory,entry,identifier in embedded_services(bundle,services):
                self.pid_domain_services.setdefault(identifier,dict(bundle=f'{directory}/{entry}',image=path,routine=routine))
        self.kernel.record(dict(kind='bootstrap',action='pid-domain services',routine=routine,count=len(self.pid_domain_services)))
    def bundle_version(self,bundle):
        """CFBundleVersion from an XPC service bundle's real Info.plist, or None if it cannot be read here."""
        import plistlib
        host=self.kernel.host_path(bundle) if hasattr(self.kernel,'host_path') else None
        if host is None:return None
        try:
            with open(os.path.join(host,'Contents','Info.plist'),'rb') as stream:return plistlib.load(stream).get('CFBundleVersion')
        except OSError:return None
    def launch_service(self,name,service):
        """Launching an embedded XPC service as a real child, only with child tasks on. The launcher is imported here, at the first lookup, not at startup, so a run already climbing can
        use a launcher finished after it started. No launcher, or no child tasks: None, and the client sees the same unavailable service as before."""
        if self.kernel.__dict__.get('task_world') is None:return None
        try:from arm64_service_launch import launch
        except ImportError:return None
        return launch(self,name,service)
    def named_service_port(self, name):
        port = self.services.get(name)
        if port is None:
            return None
        endpoint = self.kernel.ports.get(port)
        if endpoint is None or endpoint['kind'] == 'dead':
            return None
        return port
    def handle(self,message):
        self.requester_audit=message.get('sender_audit')
        if os.environ.get('LUMENWING_LAUNCHD_LOG'):
            # Opt-in: every launchd request, raw, one JSON line each, before anything answers it. Read only.
            try:
                import json as _json
                ool=[d for d in message['descriptors'] if d.get('kind')=='ool']
                raw=bytes(ool[0]['data']) if ool and not message['body'] else bytes(message['body'])
                try:decoded=decode_dictionary(raw,[d for d in message['descriptors'] if d.get('kind')!='ool'])
                except Exception as problem:decoded=f'undecoded: {problem!r}; body {raw.hex()}'
                with open(os.environ['LUMENWING_LAUNCHD_LOG'],'a') as log:
                    log.write(_json.dumps(dict(at=round(__import__('time').time(),3),pid=os.getpid(),id=hex(message['id']),request=decoded,bytes=len(raw)),default=lambda v:v.hex() if isinstance(v,(bytes,bytearray)) else repr(v))+'\n')
            except Exception:pass
        if message['id']==0x400003f4:
            # Routine 1012, read from real libxpc _xpc_endpoint_get_bs_job_handle 0x184b97538: {endpoint: send right}; the reply's "job-handle" is
            # read with the uuid getter (16 bytes copied), and its absence aborts the caller ("xhandle != NULL", measured 2026-11-29 in a launched
            # CoreSimulator service). INFERENCE: launchd names each job by a UUID. Here a stable UUID per endpoint port stands for that job.
            body_ool=[d for d in message['descriptors'] if d.get('kind')=='ool']
            request=decode_dictionary(bytes(body_ool[0]['data']) if body_ool and not message['body'] else bytes(message['body']),[d for d in message['descriptors'] if d.get('kind')!='ool'])
            if 'endpoint' not in request:raise ValueError(f'Launchd routine 1012 differs from the measured shape: {request}')
            import uuid as _uuid
            handles=self.__dict__.setdefault('job_handles',{});key=repr(request['endpoint'])
            handle=handles.setdefault(key,UUID(_uuid.uuid5(_uuid.NAMESPACE_OID,'macrun-job-'+key).bytes))
            self.kernel.record(dict(kind='bootstrap',action='endpoint job handle',endpoint=key))
            return self.success({'error':0,'job-handle':handle})
        if message['id']==0x400003ed:
            # Routine 1005, measured 2026-11-29 from real CoreSimulator ("Could not kickstart simdiskimaged" is its failure text): {type 1, handle 0, label}.
            # INFERENCE from that text and the shape: kickstart a system-domain job by label. A daemon on the launch list whose real (or reconstructed)
            # plist claims the label as a Mach name is started now, as a lookup would; anything else is ESRCH (3), no such job. Only the error is answered.
            body_ool=[d for d in message['descriptors'] if d.get('kind')=='ool']
            request=decode_dictionary(bytes(body_ool[0]['data']) if body_ool and not message['body'] else bytes(message['body']),[d for d in message['descriptors'] if d.get('kind')!='ool'])
            if set(request)!={'handle','type','label'} or request['type']!=1 or request['handle']!=0:raise ValueError(f'Launchd routine 1005 differs from the measured shape: {request}')
            launched=None
            if self.kernel.__dict__.get('task_world') is not None:
                try:
                    from arm64_service_launch import launch_daemon
                    launched=launch_daemon(self,request['label'])
                except ImportError:launched=None
            self.kernel.record(dict(kind='bootstrap',action='kickstart',label=request['label'],started=launched is not None))
            if launched is None:return dict(id=0x20000000,body=encode_dictionary({'error':3}))
            # Read 2026-11-29 from real AppServerSupport copyJobWithLabel: (the sender of this routine through libxpc __launch_job_routine): it builds a job from
            # the reply: its initializer at 0x1be9711f4 reads xpc_dictionary_get_uuid(reply, "job-handle") and asserts it is not NULL ("xhandle != NULL").
            # INFERENCE: launchd names each job by a UUID; the same stable UUID per label is returned every time, so a later [[job handle] isEqual:handle] holds.
            import uuid as _uuid
            handle=UUID(_uuid.uuid5(_uuid.NAMESPACE_OID,'macrun-job-'+request['label']).bytes)
            return self.success({'error':0,'job-handle':handle})
        if message['id']==0x40000064:
            # Routine 100, the legacy launch_msg path, read from real libxpc __launch_msg2 0x184b87efc: {handle 0, type 2, request <launch_msg dictionary>}.
            # Its helper (_launch_msg+0x10c) returns the reply's "response", or, when the reply carries an error, that error as a uint64 object, which
            # SMJobCopyDictionary takes as "no job". First measured 2026-11-29: real CoreSimulatorService asking GetJob for
            # com.apple.CoreSimulator.SimDevice.<UUID> of a device it has just created and not booted. No job with that label exists here: ESRCH (3).
            ool=[d for d in message['descriptors'] if d.get('kind')=='ool']
            request=decode_dictionary(bytes(ool[0]['data']) if ool and not message['body'] else bytes(message['body']),[d for d in message['descriptors'] if d.get('kind')!='ool'])
            inner=request.get('request')
            if set(request)=={'handle','type','request'} and isinstance(inner,dict) and set(inner)=={'SubmitJob'} and isinstance(inner['SubmitJob'],dict):
                # Read from libxpc's reply helper (_launch_msg+0x10c, 0x184b7f89c): a reply with an error becomes that error as a uint64 object; one
                # without "response" becomes error 118. So success carries "response". INFERENCE: 0 as a uint64, the same kind of object an error is.
                from arm64_service_launch import submit_job
                submit_job(self,inner['SubmitJob'])
                self.kernel.record(dict(kind='bootstrap',action='SubmitJob',label=inner['SubmitJob'].get('Label')))
                return self.success({'error':0,'response':UInt(0)})
            if set(request)!={'handle','type','request'} or not isinstance(inner,dict) or set(inner)!={'GetJob'}:
                raise ValueError(f'Launchd routine 100 request is not the measured GetJob shape: {request}')
            label=inner['GetJob']
            if label in self.__dict__.get('launched_services',{}) or label in self.services:
                raise ValueError(f'GetJob of a job this launchd runs ({label!r}) is not implemented')
            self.kernel.record(dict(kind='bootstrap',action='GetJob of an unknown job',label=label))
            return dict(id=0x20000000,body=encode_dictionary({'error':3}))
        if message['id']==0x40000191:
            request=decode_dictionary(bytes(message['body']),message['descriptors'])
            if set(request)=={'stream','name'} and request['stream']=='com.apple.remoted.service':
                # Local XCTest has no remoted publisher or remote device session.
                # Explicitly decline this optional event lookup.
                from arm64_scout import ENOTSUP
                self.kernel.record(dict(kind='bootstrap',action='remote event unavailable',name=request['name']))
                return dict(id=0x20000000,body=encode_dictionary({'error':ENOTSUP}))
            raise ValueError(f'Unsupported launchd event lookup: {request}')
        if message['id'] in (0x40000193,0x10000196):
            # XPC event publisher, read 2026-11-30 from real libxpc _xpc_event_publisher_activate (0x184b89870, 0x184b8995c). Routine 403 (domain 4,
            # {stream}) is answered by the publisher's handler at 0x184b8a0fc, which reads "events" (an array with an even count: pairs of uint64,
            # one pair per subscription) and bool "initial-load-completed"; an error there is the publisher's fatal error (the iOS notifyd's
            # "BUG IN LIBNOTIFY: Event publisher error"). Routine 406 hands over a send-once right for later subscription changes. This launchd
            # holds no subscriptions for any stream, so the list is empty and nothing is ever sent on that right, which is kept.
            ool=[d for d in message['descriptors'] if d.get('kind')=='ool']
            request=decode_dictionary(bytes(ool[0]['data']) if ool and not message['body'] else bytes(message['body']),[d for d in message['descriptors'] if d.get('kind')!='ool'])
            if 'stream' not in request:raise ValueError(f'XPC event publisher routine {message["id"]:#x} differs from the measured shape: {request}')
            self.__dict__.setdefault('event_publishers',{}).setdefault(request['stream'],{}).update({k:v for k,v in request.items() if k!='stream'})
            self.kernel.record(dict(kind='bootstrap',action='event publisher',routine=hex(message['id']),stream=request['stream']))
            if message['id']==0x40000193:return self.success({'error':0,'events':[],'initial-load-completed':True})
            # No reply: the send-once right that comes with 406 is the publisher's event port, not a reply port. Measured 2026-11-30: answering
            # on it made the iOS notifyd take it as an event and activate again, 240,000 times in ten minutes.
            self.event_publishers[request['stream']]['held']=True
            return None
        if message['id'] not in (0x400000cc,0x400000cf,0x40000324,0x4000012d,0x40000322,0x40000320,0x40000321,0x40000323,0x400002c8,0x400000ce,0x4000032c,0x4000032b,0x400002cc) and not (message['id'] in (0x40000325,0x400002ce) and self.kernel.__dict__.get('task_world') is not None):
            import arm64_scout
            # Routine 203 (keys handle, type 7, port, domain-port; no name) first seen 2026-11-19 in r99, the first Xcode run with
            # __CFPREFERENCES_AVOID_DAEMON=1 (Reduce Transparency read from real preferences). Purpose unknown. INFERENCE: answered with
            # ENOTSUP, the error this launchd gives for operations it does not have (as scout mode does); never success, no invented data.
            if message['id']==0x400000cb:
                self.kernel.record(dict(kind='bootstrap',action='unsupported-routine',routine=hex(message['id'])))
                return dict(id=0x20000000,body=encode_dictionary({'error':arm64_scout.ENOTSUP}))
            if arm64_scout.enabled():
                arm64_scout.note(self.kernel,'launchd',f'routine {message["id"]:#x}',f'error {arm64_scout.ENOTSUP}')
                return dict(id=0x20000000,body=encode_dictionary({'error':arm64_scout.ENOTSUP}))
            raise ValueError(f'Launchd routine {message["id"]:#x} is not implemented; body={message["body"].hex()}')
        # A large routine message has an empty inline body and its whole XPC payload in one OOL region (as libxpc sends
        # large messages; measured for routine 800 in client-claude3-c11), followed by any port descriptors.
        out_of_line=[d for d in message['descriptors'] if d.get('kind')=='ool']
        body=out_of_line[0]['data'] if out_of_line and not message['body'] else message['body']
        request=decode_dictionary(bytes(body),[d for d in message['descriptors'] if d.get('kind')!='ool']);self.requests.append(request)
        self.kernel.record(dict(kind='bootstrap',request=request))
        if message['id']==0x40000321:
            # Observed from real ServiceManagement SMJobRemove, while
            # CoreSimulator clears a SimDevice job. Its registered job owner
            # validates the exact child before delivering termination.
            if (set(request)-{'wait'}!={'handle','type','name','legacy-service-lookup','attempt-unload-protected'}
                    or request['type']!=7 or request['handle']!=0
                    or request['legacy-service-lookup'] is not True
                    or request['attempt-unload-protected'] is not True
                    or not isinstance(request['name'],str) or type(request.get('wait',False)) is not bool):
                raise ValueError(f'SMJobRemove request differs from the measured shape: {request}')
            name=request['name']
            from arm64_service_launch import remove_submitted_job
            error=remove_submitted_job(self,name,wait=request.get('wait',False))
            if error:self.kernel.record(dict(kind='bootstrap',action='RemoveJob of an unknown job',label=name))
            return self.success({'error':error})
        if message['id']==0x400000cc:
            # Routine 204, libxpc bootstrap_register2 0x184b77e88..: dictionary name, port, flags (plus handle, type, domain-port from the routine helper);
            # the caller reads only the routine's error. Flags 1 is BOOTSTRAP_PER_PID_SERVICE (bootstrap.h): found by bootstrap_look_up_per_pid, not by
            # an ordinary lookup, so it is kept apart from self.services. This stand-in keeps the moved send right for the life of the task.
            if set(request)!={'handle','flags','name','type','port','domain-port'} or request['handle'] or request['type']!=7:
                raise ValueError(f'bootstrap_register2 request differs from the measured shape: {request}')
            if request['flags']==0 and self.kernel.__dict__.get('task_world') is not None:
                # bootstrap_register: an ordinary named service, found by any task's lookup. Only with child tasks enabled, which is the only way another task exists.
                if request['name'] in self.services:raise ValueError(f"bootstrap_register of {request['name']!r} when already registered is not implemented")
                self.services[request['name']]=request['port']
                return self.success({'error':0})
            if request['flags']!=1:raise ValueError(f"bootstrap_register2 flags {request['flags']:#x} for {request['name']!r} are not implemented")
            # Per pid, as the flag says: each process registers its own (every AppKit application registers com.apple.axserver; measured 2026-11-29 when
            # real SimulatorTrampoline, a second application, registered it beside Xcode). Keyed by the requester's pid from its audit token.
            key=(struct.unpack('<8I',self.caller())[5],request['name'])
            if key in self.per_pid_services:raise ValueError(f"bootstrap_register2 of {request['name']!r} twice by pid {key[0]} is not implemented")
            self.per_pid_services[key]=request['port']
            return self.success({'error':0})
        if message['id']==0x40000323:
            # Routine 803, domain 3, measured in client-claude3-c13: libxpc 0x184b91a84..adc sends {type 5, handle = own pid}
            # as the last step of the function that sent 800, then releases the reply unread and ignores the error. Inferred,
            # labelled: it closes the pid-domain registration begun by 802/800 (same activation, nothing else in it).
            pid=struct.unpack('<8I',self.caller())[5]
            if request!={'type':5,'handle':pid}:raise ValueError(f'xpc pid-domain routine 803 differs from the measured shape: {request}')
            self.pid_domain_complete=True
            return self.success({'error':0})
        if message['id']==0x40000320:
            # Routine 800, domain 3, measured in client-claude3-c11: libxpc 0x184b7470c..7d4 sends type 5, handle = own pid,
            # paths {image path: value}; its caller (0x184b91a44) ignores both the error and the reply. It follows 802 in the
            # same CoreSpotlight/CascadeSets xpc_connection_activate. Answered like 802.
            pid=struct.unpack('<8I',self.caller())[5]
            if set(request)!={'type','handle','paths'} or request['type']!=5 or request['handle']!=pid or not isinstance(request['paths'],dict):
                raise ValueError(f'xpc pid-domain path routine 800 differs from the measured shape: {request}')
            self.register_embedded_services(request['paths'],800)
            self.pid_domain_paths=getattr(self,'pid_domain_paths',{});self.pid_domain_paths.update(request['paths'])
            return self.success({'error':0})
        if message['id']==0x40000322:
            # Routine 802, domain 3, measured in client-claude3-c10 (CoreSpotlight -> CascadeSets xpc_connection_activate ->
            # libxpc 0x184b925c4..80c): type 5, handle = own pid, paths {loaded image: u64 2}, environment {}, origin = the
            # app bundle path. The process hands launchd the bundles whose embedded XPC services join its pid domain.
            # libxpc releases the reply unread and checks only the routine error (special case 32, 0x184b92820).
            # Measured in the 27.2 OS image: UIUtilities.framework and FocusEngine.framework contain no XPCServices. The origin
            # is the test app, which work/claude-3/appkit/client.py builds with only Info.plist and its executable (no XPCServices).
            pid=struct.unpack('<8I',self.caller())[5]
            # origin is absent for a program in no bundle: measured from real libxpc, {handle, environment, paths, type}.
            # environment: empty from an app; measured 2026-12-05 from real xcodebuild (a tool in no bundle): {HOME, TMPDIR}, its own values.
            # INFERENCE: launchd gives these to the XPC services of the caller's pid domain, so they share the tool's home and temp folder.
            if set(request)-{'origin'}!={'type','handle','paths','environment'} or request['type']!=5 or request['handle']!=pid                or not isinstance(request['paths'],dict) or not isinstance(request['environment'],dict)                or not all(isinstance(k,str) and isinstance(v,str) for k,v in request['environment'].items()):
                raise ValueError(f'xpc pid-domain bundle registration differs from the measured shape: {request}')
            self.pid_domain_environment=dict(getattr(self,'pid_domain_environment',{}),**request['environment'])
            self.register_embedded_services(request['paths'],802)
            self.pid_domain_bundles=getattr(self,'pid_domain_bundles',{})
            self.pid_domain_bundles.update(dict.fromkeys(request['paths']))
            self.pid_domain_origin=request.get('origin')
            return self.success({'error':0})
        if message['id']==0x4000012d:
            if request.get('outgsk')==6 and request.get('get'):
                return self.success({'error':0,'out':'System'}) # This stand-in owns the root System namespace.
            return dict(id=0x20000000,body=encode_dictionary({'error':45})) # ENOTSUP for other vproc operations.
        if message['id']==0x400000ce:
            # Routine 206, real bootstrap_check_in3, measured from real CoreFoundation 0x18474af6c for com.apple.dt.Xcode.ServiceProvider, r72. No plist here claims that name. 1102, BOOTSTRAP_UNKNOWN_SERVICE, from memory. Read: on any error real CF makes its own local port and carries on. A name launched here checks in through its own routine, not this one.
            # A launched daemon checks in with it too: real diskarbitrationd. Real libxpc bootstrap_check_in3 reads the reply's "port", and "instance" only if present, so it gets the right its clients already hold, as routine 805 below.
            launched=self.instance_service_port(request.get('name')) or self.__dict__.get('launched_services',{}).get(request.get('name'))
            if launched is not None:
                if launched['checked_in']:raise ValueError(f"Second bootstrap_check_in of launched service {request['name']!r} is not implemented")
                launched['checked_in']=True;port=launched['port']
                return self.success({'error':0,'port':MachRecv(port)},[dict(name=port,disposition=16)])
            if request.get('flags')==1 and self.kernel.__dict__.get('task_world') is not None:
                # BOOTSTRAP_PER_PID_SERVICE: real launchd makes a service of any name in the caller's own per-pid namespace. First needed 2026-11-30: real
                # launchd_sim_trampoline's holding tank, com.apple.xpc.sim.launchd.rendezvous, found by its parent with bootstrap_look_up2(target pid).
                key=(struct.unpack('<8I',self.caller())[5],request['name'])
                if key in self.per_pid_services:raise ValueError(f"Second per-pid check-in of {key} is not implemented")
                port=self.kernel.new_port('guest',receive=True,send=True,checked_in=True);self.kernel._port(port);self.per_pid_services[key]=port
                return self.success({'error':0,'port':MachRecv(port)},[dict(name=port,disposition=16)])
            return dict(id=0x20000000,body=encode_dictionary({'error':1102}))
        if message['id']==0x400002cc:
            # Routine 716, real libxpc launch_extension_check_in_live_4UIKit 0x184b7eaf8: {type 5, handle = own pid, self true}, from real ExtensionFoundation's _EXExtensionPingLaunchdAfterEvent run-loop observer, r76. Real code reads only whether it failed. This launchd keeps no liveness state, so it is simply received.
            pid=struct.unpack('<8I',self.caller())[5]
            if set(request)!={'type','handle','self'} or request['type']!=5 or request['handle']!=pid or request['self'] is not True:raise ValueError(f'Extension check-in differs from the measured shape: {request}')
            return dict(id=0x20000000,body=encode_dictionary({'error':0}))
        if message['id']==0x4000032b:
            # Routine 811, real ServiceManagement SMJobIsEnabled's get_enabled_state: {type 1, handle 0, name}, from real NetFSServer's cstr_service_is_enabled asking about com.apple.smbd, under real FinderKit's sidebar, r76. Real code reads bools "loaded" and "enabled". No such job is loaded or enabled here, which is true of this system. Inferred: what a real launchd answers for a job it has no plist for; an error reply would also give false, with a logged failed assumption. A service really launched here stops by name.
            if set(request)!={'type','handle','name'} or request['type']!=1 or request['handle']!=0:raise ValueError(f'SMJobIsEnabled request differs from the measured shape: {request}')
            if request['name'] in self.__dict__.get('launched_services',{}):raise ValueError(f"SMJobIsEnabled of launched service {request['name']!r} is not implemented")
            return dict(id=0x20000000,body=encode_dictionary({'loaded':False,'enabled':False}))
        if message['id']==0x4000032c:
            # Routine 812, real libxpc xpc_connection_kill 0x184b79c5c: {type 5, handle = own pid, name, signal}, from real Xcode's handler after its Git service connection failed, r73. No such job runs here: error 3, ESRCH, which real libxpc takes silently at 0x184b79de0. A service that really was launched here stops by name, since it would need a real signal.
            pid=struct.unpack('<8I',self.caller())[5]
            if set(request)!={'type','handle','name','signal'} or request['type']!=5 or request['handle']!=pid:raise ValueError(f'xpc_connection_kill request differs from the measured shape: {request}')
            if request['name'] in self.__dict__.get('launched_services',{}):raise ValueError(f"xpc_connection_kill of launched service {request['name']!r} is not implemented")
            return dict(id=0x20000000,body=encode_dictionary({'error':3}))
        if message['id']==0x400002c8:
            if set(request)=={'pid'}:
                # libxpc __xpc_connection_copy_attrs 0x184b7ed1c: peer PID form, used by
                # NSFileAccessArbiter. An ordinary client has no launchd job attributes.
                # The real client explicitly treats error 113 as absent (0x184b7ee84).
                pid=request['pid']
                if type(pid) is not int or pid<=0:raise ValueError('Invalid peer PID in launchd attribute query')
                if any(job.get('pid')==pid for job in self.__dict__.get('launched_services',{}).values()):
                    raise ValueError(f'Launchd attributes for managed service PID {pid} need implementation')
                return self.success({'error':113})
            # Routine 712, real libxpc launch_version_for_user_service_4coresim, from real CoreDevice, r70: the version of a service in the user domain. No such service runs here, so the same answer as an absent name in a lookup below. Any other request shape stops by name.
            if set(request)!={'handle','name','type'} or request.get('type')!=2 or request.get('handle')!=0:raise ValueError(f'Launchd routine 712 form {request} is not implemented')
            # Read from real libxpc 0x184b84394..: the reply's "attrs" dictionary, its "version" string, strdup'd for the caller. Real CoreSimulator's
            # _loadValidCoreSimulatorService compares it with its service bundle's version after xpc_add_bundle, polling until they match (2026-11-29).
            # A service this launchd knows from a registered bundle answers with that bundle's real CFBundleVersion; anything else is absent, as before.
            service=getattr(self,'pid_domain_services',{}).get(request['name'])
            version=self.bundle_version(service['bundle']) if service else None
            if version is None:return dict(id=0x20000000,body=encode_dictionary({'error':124}))
            self.kernel.record(dict(kind='bootstrap',action='service version',name=request['name'],version=version))
            return self.success({'error':0,'attrs':{'version':version}})
        if message['id']==0x400002ce:
            # Routine 718, real libxpc _fetch_xpcservice_info 0x184b7e0b8: {type 6, self true}, asked by a service's real xpc_main about its own job. It reads "identifier" and "xpcservice-dict" from the reply;
            # the second is the XPCService dictionary of the service's real Info.plist, as a job holds it. Only a service launched here has a job: anyone else stops by name, since what real launchd answers them is not read.
            caller=struct.unpack('<8I',self.caller())[5]
            instance=self.calling_xpc_instance()
            if instance is not None and request=={'type':6,'self':True}:
                return self.success({'error':0,'identifier':instance['identifier'],
                                     'xpcservice-dict':instance['xpcservice']})
            job=next(((name,entry) for name,entry in self.__dict__.get('launched_services',{}).items() if entry.get('pid')==caller),None)
            if job is None or request!={'type':6,'self':True}:raise ValueError(f'xpc job-info routine 718 from pid {caller}, not a launched service, or a new shape: {request}')
            return self.success({'error':0,'identifier':job[0],'xpcservice-dict':job[1]['xpcservice']})
        if message['id']==0x40000325:
            # Routine 805, measured from real libxpc (xpc_connection_create_mach_service with the listener flag): {handle 0, flags 0, name, type 6}. The listener checks in and gets
            # the receive right; clients then look the name up. A real launchd allows only names in the job's plist; this one takes any, and only with child tasks enabled.
            if set(request)=={'handle','flags','name','type'} and not request['handle'] and request['flags']==16 and request['type']==6:
                # Flags 16, from a real daemon's real xpc_set_event_stream_handler (inferred from who asks: the name is a LaunchEvents key of its real plist), real iconservicesd and com.apple.notifyd.matching, r76's next step. Real launchd holds such a stream's port for the job. Only a launched daemon whose real plist claims the stream gets one; nothing publishes those events here, so it stays quiet, which is true of this system.
                from arm64_service_launch import job_claims_event
                caller=struct.unpack('<8I',self.caller())[5]
                if not job_claims_event(self,caller,request['name']):raise ValueError(f"Event stream {request['name']!r} from pid {caller}, which is no launched daemon claiming it, is not implemented")
                streams=self.__dict__.setdefault('event_streams',{})
                if (caller,request['name']) in streams:raise ValueError(f"Second check-in of event stream {request['name']!r} is not implemented")
                port=self.kernel.new_port('guest',receive=True,send=True,checked_in=True);self.kernel._port(port);streams[(caller,request['name'])]=port
                return self.success({'error':0,'port':MachRecv(port)},[dict(name=port,disposition=16)])
            if set(request)!={'handle','flags','name','type'} or request['handle'] or request['flags'] or request['type']!=6:raise ValueError(f'xpc check-in differs from the measured shape: {request}')
            name=request['name']
            launched=self.instance_service_port(name) or self.__dict__.get('launched_services',{}).get(name)
            if launched is not None and not launched['checked_in']:
                # A launched service takes the right its clients already hold, as real launchd hands over the one it made for the job.
                launched['checked_in']=True;port=launched['port']
                return self.success({'error':0,'port':MachRecv(port)},[dict(name=port,disposition=16)])
            if name in self.services:raise ValueError(f'Second check-in of {name!r} is not implemented')
            port=self.kernel.new_port('guest',receive=True,send=True,checked_in=True);self.kernel._port(port);self.services[name]=port
            return self.success({'error':0,'port':MachRecv(port)},[dict(name=port,disposition=16)])
        if (message['id']==0x40000324 and request.get('type')==5 and request.get('flags') in XPC_INSTANCE_LOOKUP_FLAGS
                and isinstance(request.get('name'),str) and isinstance(request.get('instance'),str)
                and re.fullmatch(r'[0-9a-f]{32}',request['instance'])):
            # Measured from libxpc's xpc_connection_set_instance lookup. The
            # UUID selects an instance of the bundle that declares this name.
            # Flags 0x20: real xcodebuild -scmProvider xcode (DVTSourceControl) opens two connections to the
            # _MultipleInstances Git service, each with its own instance (2026-12-12, scm-svc-diag-1212-9JMD).
            # Served by one by-name child, the createLocalRepository connection died with the instance that
            # answered operationsFinishedWithReply: and exited, so no package mirror was ever made.
            from arm64_service_launch import launch_xpc_instance
            port=launch_xpc_instance(self,request['name'],request['instance'])
            if port is not None:
                return self.success({'error':0,'port':MachSend(port)},
                                    [dict(name=port,disposition=20 if self.kernel.ports[port].get('receive') else 19)])
        published_port = self.named_service_port(request['name']) if request.get('name') else None
        if request.get('name'):
            # Every service asked for, by name and answer, whatever the rolling trace drops: an absent daemon does not stop a run, so this is where it shows.
            asked=self.__dict__.setdefault('service_lookups',{});answer='provided' if published_port is not None else 'not launchable here' if request['name'] in getattr(self,'pid_domain_services',{}) else 'absent'
            entry=asked.setdefault(request['name'],dict(name=request['name'],answer=answer,count=0,routine=hex(message['id'])));entry['count']+=1
            entry['answer']=answer
        if request.get('name') and request.get('type')==5 and request.get('handle'):
            # A launched XPC service asking for its own name in its own pid domain. Measured 2026-11-29: real CoreSimulatorService's main, before it
            # serves anything, calls [SimServiceContext serviceContextForDeveloperDir:connectionType:1], whose SimDiskImageManager kickstart sends a
            # synchronous request to "com.apple.CoreSimulator.CoreSimulatorService" (isStandaloneForced is false outside Apple's build systems). Answered
            # with the service's own endpoint, the main thread waits on itself forever. INFERENCE: real launchd cannot hand a process its own unserved
            # endpoint here either, or every Mac would hang; answered as an unusable service (124), the request fails at once and main carries on.
            mine=self.__dict__.get('launched_services',{}).get(request['name'])
            if mine is not None and mine.get('pid')==request['handle']:
                self.kernel.record(dict(kind='bootstrap',action='service asked for itself in its own pid domain: unavailable',name=request['name'],pid=request['handle']))
                return dict(id=0x20000000,body=encode_dictionary({'error':124}))
        if message['id']==0x400000cf and request.get('flags')==1 and request.get('targetpid'):
            name=self.per_pid_services.get((request['targetpid'],request['name']));port=self.kernel.ports.get(name)
            if port is None or port['kind']=='dead':return dict(id=0x20000000,body=encode_dictionary({'error':124}))
            return self.success({'error':0,'port':MachSend(name)},[dict(name=name,disposition=20 if port.get('receive') else 19)])
        if published_port is not None:
            name=published_port
            # A service whose receive right now lives in another task can only be copied, not made here.
            return self.success({'error':0,'port':MachSend(name)},[dict(name=name,disposition=20 if self.kernel.ports[name].get('receive') else 19)])
        if request.get('name') in getattr(self,'pid_domain_services',{}):
            service=self.pid_domain_services[request['name']]
            launched=self.launch_service(request['name'],service)
            if launched is not None:
                entry.update(answer='provided',launched_here=True)
                return self.success({'error':0,'port':MachSend(launched)},[dict(name=launched,disposition=20 if self.kernel.ports[launched].get('receive') else 19)])
            # Registered (its bundle is loaded) but this system runs one guest process and cannot launch a service process.
            # The client-visible outcome of a service that cannot be used is the same as for an unavailable one: error 124,
            # which libxpc's connection lookup turns into XPC_ERROR_CONNECTION_INVALID (0x184b6fc68). Labelled as such in the
            # trace, not as absent from macOS; first measured caller: CascadeSets -> com.apple.SetStoreUpdateService (c14).
            service['lookups']=service.get('lookups',0)+1
            self.kernel.record(dict(kind='bootstrap',action='pid-domain service not launchable here',name=request['name'],bundle=service['bundle']))
            return dict(id=0x20000000,body=encode_dictionary({'error':124}))
        if request.get('name') and self.kernel.__dict__.get('task_world') is not None:
            # A real daemon on the launch list, from its real launchd plist. The launcher is imported here for the reason in launch_service.
            try:from arm64_service_launch import launch_daemon
            except ImportError:launch_daemon=None
            launched=launch_daemon(self,request['name']) if launch_daemon else None
            if launched is not None:
                entry.update(answer='provided',launched_here=True)
                return self.success({'error':0,'port':MachSend(launched)},[dict(name=launched,disposition=20 if self.kernel.ports[launched].get('receive') else 19)])
        # Error key is read by real libxpc at0x184b69828. No such service exists.
        # 804 is inferred to share this error contract: measured named-service
        # lookup travels through the same xpc routine helper as bootstrap lookup.
        # XPC domain error124 denotes absent service. bootstrap_look_up3 maps
        # it to BOOTSTRAP_UNKNOWN_SERVICE1102 at0x184b6c3e8; connection lookup
        # recognizes124 directly at0x184b6fc68 (1102 would spuriously log).
        return dict(id=0x20000000,body=encode_dictionary({'error':124}))
    def attach(self):
        # The stand-in is the guest's launchd (virtual pid1, root), distinct
        # from the application. libxpc verifies pid1/euid0 on bootstrap replies.
        audit=struct.pack('<8I',0xffffffff,0,0,0,0,1,0,1)
        name=self.kernel.new_port('service',send=True,handler=self.handle,bootstrap=True,audit=audit)
        self.kernel._port(name);self.kernel.special_ports[4]=name
        if os.environ.get('LUMENWING_RUNTIME_DAEMONS'):
            # A simulator process's libxpc sends its launchd requests to the service named by XPC_SIMULATOR_LAUNCHD_NAME (a device's launchd_sim
            # on a Mac). Read 2026-11-30: the iOS 27.2 libxpc holds that name, and the iOS notifyd's bootstrap_check_in failed (141) with none set,
            # without sending anything. A daemon taken from the runtime (arm64_service_launch) is given this name, which is this launchd itself.
            self.services[SIM_LAUNCHD_NAME]=name
        if os.environ.get('LUMENWING_HOST_DYNAMIC_STORE')=='1':
            from arm64_system_configuration import DynamicStore
            self.system_configuration=DynamicStore(self.kernel)
            self.services[DynamicStore.LABEL]=self.system_configuration.port
        from arm64_windowserver import WindowServer
        self.windowserver=WindowServer(self.kernel)
        self.services.update({key:self.windowserver.port for key in ('com.apple.windowserver.active','com.apple.windowserver')})
        from arm64_launchservices import LaunchServices # Claude 3: XPC peer stand-in; requests stop by name until derived.
        self.launchservices=LaunchServices(self.kernel);self.services[LaunchServices.LABEL]=self.launchservices.port
        if os.environ.get('LUMENWING_POWER_ASSERTIONS')=='1':
            from arm64_power import PowerAssertions
            self.power=PowerAssertions(self.kernel)
            self.services[self.power.LABEL]=self.power.port
        if os.environ.get('LUMENWING_DISKARBITRATION')=='1': # Opt-in: a DiskArbitration server with no disks (arm64_diskarbitration). Real simdiskimaged stops without one.
            from arm64_diskarbitration import DiskArbitration
            self.diskarbitration=DiskArbitration(self.kernel);self.services[DiskArbitration.LABEL]=self.diskarbitration.port
        return name
