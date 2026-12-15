"""launchservicesd stand-in (com.apple.coreservices.launchservicesd), built only from captured requests.

HIServices _RegisterApplication aborts without an application ASN from launchservicesd (HIServices 0x192755204).
Every request is recorded; requests whose answer has not been derived from Apple's reader code stop by name.
"""
import ctypes, struct
from arm64_launchd import UInt
from arm64_windowserver import ServerRegion
from arm64_xpc_peer import Bool, Date, Shmem, UUID, XPCPeerListener, reply
PROTOCOL_VERSION=277872640 # 0x10900000: 27.2 LaunchServices sends it as "clientversion" and requires it back (0x185c0f13c/304).
INFO_PAGE_VERSION=260      # LaunchServices 0x185c110a8: the session info page must start with u32 260.
ASN_MARKER=bytes.fromhex('c96172a0ce744d62afefecfe4d04d827') # LaunchServices 0x185e72478, compared at 0x185c1074c.
INFO_PAGE_BYTES=65536      # Client requires mapped size >= 1827*32 = 58464 (0x185c11094) and header +4 likewise (0x185c110b4).

class LaunchServices:
    LABEL='com.apple.coreservices.launchservicesd'
    def __init__(self,kernel):
        self.kernel=kernel;self.listener=XPCPeerListener(kernel,self.LABEL,self.handle);self.port=self.listener.port;self.sessions={};self.applications={};self.meta={};self.order=[];self.seed=0;self.front=None;self.listeners={}
    def session_page(self,session):
        if session not in self.sessions:
            # One info page per session, shared read-only with clients. Inferred layout beyond the two checked words:
            # +4 is the page's byte size; everything else zero, because no application has checked in to this session.
            region=ServerRegion(INFO_PAGE_BYTES,False)
            # +8 is the session: the client's page cache files the page under it (block 0x185e323bc, CFDictionarySetValue) and looks it up by the session asked for (block 0x185c1137c). Left 0, every query mapped a new page.
            ctypes.memmove(region.address,struct.pack('<IIi',INFO_PAGE_VERSION,INFO_PAGE_BYTES,session),12)
            name=self.kernel.new_port('memory_object',receive=True,send=False,region=region,size=INFO_PAGE_BYTES,protection=1,role=f'launchservices session {session} info page',server_held=True)
            self.kernel._port(name);self.sessions[session]=dict(page=name,region=region)
        entry=self.sessions[session]
        if entry['page'] not in self.kernel.ports or self.kernel.ports[entry['page']].get('kind')=='dead':
            # The port goes away when its last client mapping drops its send right (measured 2026-11-29 with a second client, real simctl after
            # CoreSimulatorService). The page's state lives in the region, so a new port is made over the same region: every client sees one page.
            name=self.kernel.new_port('memory_object',receive=True,send=False,region=entry['region'],size=INFO_PAGE_BYTES,protection=1,role=f'launchservices session {session} info page')
            self.kernel._port(name);entry['page']=name
        return entry
    def handle(self,connection,message,request):
        # The sender's own pid, from the audit trailer of its message (word 5, as libxpc reads it). Was this task's own pid, which held only while
        # Xcode was this server's one client; measured 2026-11-29, real SimulatorTrampoline (a child task) checked in and then stopped as unknown.
        audit=message.get('sender_audit') or b''
        self.sender_pid=struct.unpack('<8I',audit)[5] if len(audit)==32 else struct.unpack('<8I',self.kernel._audit())[5]
        command=request.get('command')
        if message['id']!=0x40000000:raise ValueError(f"launchservicesd message id {message['id']:#x} is not the measured request id")
        if command==100:
            # Connection version exchange, LaunchServices 0x185c0f130..318: request {command 100, clientversion (uint64),
            # session (int64)}; the reply dictionary's "serverversion" (uint64) must equal the client's own constant, or
            # the client treats the server as incompatible. A 27.2 server speaks the 27.2 protocol, so it answers the same.
            if set(request)!={'command','clientversion','session'}:
                raise ValueError(f'launchservicesd version exchange differs from the measured shape: {request}')
            if request['clientversion']!=PROTOCOL_VERSION:
                raise ValueError(f"launchservicesd client protocol {request['clientversion']:#x} is not the 27.2 protocol")
            connection['session']=request['session']
            return reply({'serverversion':UInt(PROTOCOL_VERSION)})
        if command==110:
            # Session info page, LaunchServices 0x185c11040..0e8 (_LSCopyFrontUIApplication, createIfNeeded=YES): reply needs
            # bool "success" and shmem "lsinfopage"; the client xpc_shmem_maps it and checks the size and version words.
            if set(request)!={'command','session'}:raise ValueError(f'launchservicesd info-page request differs: {request}')
            page=self.session_page(self.session_of(connection,request['session']))
            self.kernel.ports[page['page']]['urefs']=self.kernel.ports[page['page']].get('urefs',0)
            return reply({'success':Bool(True),'lsinfopage':Shmem(page['page'],INFO_PAGE_BYTES)})
        if command==360:
            # Copy application information, LaunchServices _LSCopyApplicationInformation 0x185c12934..a18: request
            # {command 360, asn (uint64), restrictto (array of key names), session}; the reply's bool "success" false makes
            # the client return no information (0x185c12958 -> 0x185c12a18); true requires a "result" dictionary.
            # Answered from this server's own registry: only applications that have checked in have information.
            if set(request)-{'command','asn','restrictto','session'} or 'asn' not in request:
                raise ValueError(f'launchservicesd application-information request differs: {request}')
            known=self.applications.get(request['asn'])
            if known is None:return reply({'success':Bool(False)})
            # success=true: "result" must convert to a CFArray of exactly one dictionary (0x185c12974..9a0); bool
            # "cacheable" true makes the client cache it under its "LSASN" (0x185c129c0..e4). This server answers
            # cacheable=false (inferred policy: the client re-asks instead of caching), and restricts to "restrictto".
            info=self.current(request['asn']);derived={}
            if 'CFBundleIdentifier' in info:derived['BundleIdentifierLowerCase']=info['CFBundleIdentifier'].lower()
            pid=self.applications[request['asn']].get('pid')
            if pid is not None:
                for key in ('LSApplicationPID','LSApplicationProcessID','LSProcessID','ProcessIdentifier'):
                    derived[key]=UInt(pid)
            # The application is checked in and has not exited, so this exited-but-remaining state is false.
            derived['LSApplicationExitedButHasRemainingCoalitionPIDsOrNonForegroundChildrenApplicationsKey']=Bool(False)
            wanted=request.get('restrictto')
            if wanted is None:raise ValueError('launchservicesd unrestricted application information is not implemented')
            unknown=[key for key in wanted if key not in info and key not in derived]
            if unknown:raise ValueError(f'launchservicesd application information keys {unknown} are not derived')
            element={key:(info.get(key) if key in info else derived[key]) for key in wanted};element['LSASN']=info['LSASN']
            return reply({'success':Bool(True),'result':[element],'cacheable':Bool(False)})
        if command==200:
            # Copy meta (session) information, LaunchServices _LSCopyMetaApplicationInformation 0x185c15d40..da0: request
            # {command 200, wanted (array of keys), session}; reply bool "success" and "metainfo", which the client converts
            # to CF and requires to be a dictionary. Session -2 is kLSDefaultSessionID: the caller's own session.
            # Answered from this server's per-session meta information: a key nobody has set is absent. HIServices
            # (0x1927530c8..) fetches LSCGSSessionID this way and, when absent, learns it from SkyLight itself.
            if set(request)!={'command','wanted','session'} or not isinstance(request['wanted'],list):
                raise ValueError(f'launchservicesd meta-information request differs: {request}')
            session=self.session_of(connection,request['session'])
            meta=self.meta.setdefault(session,{})
            return reply({'success':Bool(True),'metainfo':{key:meta[key] for key in request['wanted'] if key in meta}})
        if command==210:
            # Set meta (session) information, LaunchServices _LSSetMetaApplicationInformation 0x185e29358..3c8: request
            # {command 210, info (dictionary), session}; reply bool "success" true -> result 0, else int64 "error" is used.
            # The values are stored for the session and returned by later command-200 queries.
            if set(request)!={'command','info','session'} or not isinstance(request['info'],dict):
                raise ValueError(f'launchservicesd set-meta-information request differs: {request}')
            if any(isinstance(v,(dict,list)) for v in request['info'].values()):
                raise ValueError(f"launchservicesd nested meta information is not implemented: {request['info']}")
            self.meta.setdefault(self.session_of(connection,request['session']),{}).update(request['info'])
            return reply({'success':Bool(True)})
        if command==510:
            # Set application information, LaunchServices _LSSetApplicationInformation 0x185c10ab0..b54: request {command 510,
            # asn, info (keys to set), returncurrent, session}; reply bool "success" and "result", a dictionary the client
            # copies and, for its own ASN, installs as its current info. The server merges the keys into its record.
            if set(request)-{'command','asn','info','returncurrent','session'} or not isinstance(request.get('info'),dict):
                raise ValueError(f'launchservicesd set-information request differs: {request}')
            asn=self.resolve_asn(request['asn']);known=self.applications[asn]
            if any(isinstance(v,(dict,list)) and set(v)!={'date_ns'} for v in request['info'].values() if isinstance(v,(dict,list))):
                raise ValueError(f"launchservicesd nested application information is not implemented: {request['info']}")
            known['info'].update(request['info'])
            if not request.get('returncurrent'):return reply({'success':Bool(True)})
            return reply({'success':Bool(True),'result':self.current(asn)})
        if command in (310,330):
            # _LSCopyApplicationArray (0x185c4b1e4..278) and
            # _LSCopyMatchingApplications (0x185c28c8c..cf4) both read
            # success + result as uint64 ASNs, using 0x185c28d70. The former
            # also reads seed. Return checked-in applications in this session.
            if command==310:
                if set(request)-{'command','session','includeNonRunningApplications'} or not {'command','session'}<=set(request):
                    raise ValueError(f'launchservicesd application-array request differs: {request}')
                if 'includeNonRunningApplications' in request and type(request['includeNonRunningApplications']) is not bool:
                    raise ValueError(f'launchservicesd application-array inclusion flag differs: {request}')
                wanted=None
            else:
                if set(request)!={'command','criteria','session'} or not isinstance(request['criteria'],dict):
                    raise ValueError(f'launchservicesd matching-application request differs: {request}')
                criteria=request['criteria']
                if set(criteria)!={'pid'} or type(criteria['pid']) is not int or criteria['pid'] < -1:
                    raise ValueError(f'launchservicesd application criteria are not implemented: {criteria}')
                wanted=criteria['pid']
            session=self.session_of(connection,request['session'])
            asns=[UInt(asn) for asn,app in self.applications.items() if app['session']==session
                  and (wanted is None or wanted==-1 or app['pid']==wanted)]
            return reply({'success':Bool(True),'result':asns,'seed':UInt(self.seed)})
        if command==320:
            # Application list, LaunchServices _LSCopyApplicationArrayInFrontToBackOrder 0x185c3c834..8e8: request
            # {command 320, includehidden, session}; reply bool "success", "result" (array of uint64 ASNs, 0x185c28d70) and
            # uint64 "seed", which the client caches. Answered from the server's own front-to-back order and change seed.
            if set(request)-{'command','includehidden','session'}:raise ValueError(f'launchservicesd application-list request differs: {request}')
            session=self.session_of(connection,request['session'])
            if not request.get('includehidden'):raise ValueError('launchservicesd list without hidden applications is not implemented')
            asns=[asn for asn in self.order if self.applications[asn]['session']==session]
            return reply({'success':Bool(True),'result':[UInt(asn) for asn in asns],'seed':UInt(self.seed)})
        if command==300:
            # Front application, LaunchServices _LSCopyFrontApplication 0x185c11bac..bd8: reply bool "success" and uint64
            # "asn"; 0 means no front application. Answered from this server's state: front is set only when an application
            # is brought forward, which no request has done yet.
            if set(request)!={'command','session'}:raise ValueError(f'launchservicesd front-application request differs: {request}')
            self.session_of(connection,request['session'])
            return reply({'success':Bool(True),'asn':UInt(self.front_asn())})
        if command==410:
            # Notification registration, LaunchServices 0x185c13b08..be4: request {command 410, listener (XPC endpoint),
            # clientid, needsassertions, addasn (array), session}; reply bool "success", uint64 "id" (kept by the client),
            # int64 "session", array "affectedasns". The server keeps the listener for later notifications (none posted yet).
            if 'id' in request:
                # Update of an existing registration (same reply reader): "set" replaces its notification types,
                # "addasn" adds ASNs. Only the shapes seen are accepted.
                if set(request)-{'command','id','session','clientid','set','addasn'}:raise ValueError(f'launchservicesd notification update differs: {request}')
                registration=self.listeners.get(request['id'])
                if registration is None or registration['clientid']!=request['clientid']:raise ValueError(f"launchservicesd unknown notification registration {request['id']}")
                if 'set' in request:registration['types']=set(request['set'])
                affected=[self.resolve_asn(asn) for asn in request.get('addasn',[])];registration['asns'].update(affected)
                return reply({'success':Bool(True),'id':UInt(request['id']),'session':registration['session'],'affectedasns':[UInt(a) for a in affected]})
            if set(request)-{'command','listener','needsassertions','session','clientid','addasn','set'}:
                raise ValueError(f'launchservicesd notification registration differs: {request}')
            session=self.session_of(connection,request['session'])
            affected=[self.resolve_asn(asn) for asn in request.get('addasn',[])]
            self.next_listener=getattr(self,'next_listener',0)+1
            self.listeners[self.next_listener]=dict(listener=request['listener'],clientid=request['clientid'],asns=set(affected),session=session,types=set(request.get('set',[])))
            return reply({'success':Bool(True),'id':UInt(self.next_listener),'session':session,'affectedasns':[UInt(a) for a in affected]})
        if command==370:
            # Launch modifiers, LaunchServices _LSCopyLaunchModifiers 0x185c160b4..ec: reply bool "success" and "result",
            # converted with CFArray as the required type. This server launched no application, so it holds no launch
            # modifiers for any: the array is empty.
            if set(request)!={'command','asn','session'}:raise ValueError(f'launchservicesd launch-modifiers request differs: {request}')
            self.session_of(connection,request['session']);self.resolve_asn(request['asn'])
            return reply({'success':Bool(True),'result':[]})
        if command==450:
            # A notification the app posts about itself, with code and its full information dictionary. The real caller, LaunchServices
            # 0x185c2609c..ac, only releases the reply if there is one and always returns 0, so no reply field is read.
            # Inferred: the real server would forward it to listeners registered for the code. No listener is told here yet; recorded instead.
            if set(request)!={'command','data','asn','code','session','when','requestedsession'}:raise ValueError(f'launchservicesd notification post differs: {request}')
            self.resolve_asn(request['asn'])
            self.kernel.record(dict(kind='launchservices',action='notification post not forwarded',code=request['code'],asn=request['asn']))
            return reply({'success':Bool(True)})
        if command==520:
            # The app says it is ready for events. Reply read at LaunchServices 0x185c25cd8..ce4: bool "success", then a local once-only flag.
            # Nothing else is read. That this is _LSSignalApplicationReady is inferred from its string and place in the first event pull.
            if set(request)!={'command','asn','session'}:raise ValueError(f'launchservicesd application-ready request differs: {request}')
            self.session_of(connection,request['session']);self.resolve_asn(request['asn'])
            return reply({'success':Bool(True)})
        if command==500:
            if set(request)!={'command','info','deathport','session'}:raise ValueError(f'launchservicesd check-in differs: {request}')
            return self.check_in(connection,request)
        raise ValueError(f"launchservicesd request needs implementation: id {message['id']:#x}, request={request}")
    @staticmethod
    def asn_value(asn):
        # LaunchServices 0x185c104e0..790: a dictionary of exactly three entries, "com.apple.coreservices.asn" = the
        # marker UUID, ".asn.hi"/".asn.lo" uint64; the client builds the ASN as hi<<32 | lo.
        return {'com.apple.coreservices.asn':UUID(ASN_MARKER),'com.apple.coreservices.asn.hi':UInt(asn>>32),'com.apple.coreservices.asn.lo':UInt(asn&0xffffffff)}
    @staticmethod
    def xpc_value(value):
        if isinstance(value,dict) and set(value)=={'date_ns'}:return Date(value['date_ns'])
        if isinstance(value,bool):return Bool(value)
        # Real Xcode declares nested arrays and dictionaries (CFBundleDocumentTypes and others); what was stored is returned as stored.
        if isinstance(value,list):return [LaunchServices.xpc_value(item) for item in value]
        if isinstance(value,dict):return {key:LaunchServices.xpc_value(item) for key,item in value.items()}
        return value
    def current(self,asn):
        result={key:self.xpc_value(value) for key,value in self.applications[asn]['info'].items()}
        result['LSASN']=self.asn_value(asn);return result
    def check_in(self,connection,request):
        # Check-in, LaunchServices _LSApplicationCheckIn 0x185c0b900..bb4: request {command 500, info (the app's declared
        # info dictionary), deathport (send right), session}; the reply needs bool "success" and a "result" dictionary that
        # converts to a CFDictionary holding "LSASN" (read twice by _LSASNToUInt64) and "ApplicationType".
        # The server records the application and returns what it stored: the declared info plus the ASN it assigned.
        # ASN: high word 0, low word from this server's own counter (nonzero, unique per check-in); not a measured value.
        info=request['info']
        if not isinstance(info,dict) or 'ApplicationType' not in info:raise ValueError(f'launchservicesd check-in info differs: {request}')
        session=self.session_of(connection,request['session'])
        self.next_asn=getattr(self,'next_asn',0)+1;asn=self.next_asn*0x1001
        # Inferred: a newly checked-in application joins the back of the front-to-back order until brought forward.
        self.order.append(asn);self.seed+=1
        stored=dict(info);self.applications[asn]=dict(pid=self.sender_pid,info=stored,session=session,deathport=request.get('deathport'),connection=connection)
        # The check-in reply has a narrower contract than later application
        # information queries. HIServices consumes only the ASN and type here.
        # Process identity aliases belong in command 360/510 records, where
        # NSRunningApplication reads them.
        result={'LSASN':self.asn_value(asn),'ApplicationType':self.xpc_value(info['ApplicationType'])}
        self.kernel.record(dict(kind='launchservices',action='check-in',asn=hex(asn),bundle=info.get('CFBundleIdentifier'),type=info['ApplicationType']))
        return reply({'success':Bool(True),'result':result})
    def front_asn(self):
        # WindowServer holds the front process. A live run reloaded after its 30578 has not told this server, so it catches up here.
        front=getattr(getattr(getattr(self.kernel,'launchd',None),'windowserver',None),'front_process',None)
        if front is not None and self.front is None:self.bring_forward((front['psn'][0]<<32)|front['psn'][1])
        return self.front or 0
    def bring_forward(self,asn):
        # The session's front application. AppKit's _NXIsActiveApp (0x18a3cf7b8) is HIServices GetFrontProcess + SameProcess, GetFrontProcess is _LSCopyFrontApplication (0x185c11b14),
        # which reads the page word _LSSharedMemoryGetFrontASNLow (0x185e32810, +80) and, when it is 0, asks with command 300. _LSSharedMemorySetFrontASNLow (0x185e32a78) stores +80 and adds 1 to +32.
        # Without this, -[NSApplication onFirstEvent] and subtype 30 of _handleAppKitDefinedEvent: turn an active application inactive again. Real lsd is not in the cache, so that it does exactly this is inferred
        # from those client functions, as is +80 being measured from the start of this page. The front-change notification real lsd may post to listeners is not sent.
        known=self.applications.get(asn)
        if known is None:raise ValueError(f'launchservicesd cannot bring forward unknown application {asn:#x}')
        if self.front==asn:return False
        self.front=asn;self.order.remove(asn);self.order.insert(0,asn);self.seed+=1
        address=self.session_page(known['session'])['region'].address
        ctypes.memmove(address+80,struct.pack('<I',asn&0xffffffff),4)
        count=struct.unpack('<I',ctypes.string_at(address+32,4))[0]
        ctypes.memmove(address+32,struct.pack('<I',(count+1)&0xffffffff),4)
        self.kernel.record(dict(kind='launchservices',action='front application',asn=hex(asn)))
        return True
    def resolve_asn(self,asn):
        if asn in self.applications:return asn
        # Inferred: high word 1 is _LSASNCreateWithPid's pid form (low word = pid). Only this task's pid is resolvable,
        # to the application it checked in; anything else stops by name.
        # The pid form names the application checked in by that process, whoever asks: measured 2026-11-29, real Xcode asked about the ASN of
        # real SimulatorTrampoline (a child task) after it checked in. Only one checked-in application per pid is resolvable; else stop by name.
        pid=getattr(self,'sender_pid',None) or struct.unpack('<8I',self.kernel._audit())[5]
        owned=[a for a,app in self.applications.items() if app.get('pid')==asn&0xffffffff]
        if asn>>32==1 and len(owned)==1:return owned[0]
        raise ValueError(f'launchservicesd cannot resolve ASN {asn:#x} (task pid {pid})')
    def session_of(self,connection,session):
        if session==-2:session=connection.get('session')
        if session!=self.kernel.audit_session['asid']:raise ValueError(f'launchservicesd session {session} is not hosted here')
        return session
