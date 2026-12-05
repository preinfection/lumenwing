"""Volatile host dynamic store, using config.defs MIG and genuine Mach rights.

Protocol reference: Apple's configd/SystemConfiguration.fproj/config.defs.
The store starts empty. Only client writes create values; no network state or
native UI is invented. This is an opt-in host compatibility service.
"""
import plistlib,re,struct
from arm64_ipc import Message

LABEL='com.apple.SystemConfiguration.configd'
NDR=bytes((0,0,0,0,1,0,0,0))
OK=0;INVALID=1002;ACCESS=1003;NO_KEY=1004;EXISTS=1005

class DynamicStore:
    LABEL=LABEL
    MAX_SESSIONS=256
    MAX_BYTES=16*1024*1024
    MAX_STORE_BYTES=64*1024*1024
    MAX_KEYS=16384
    def __init__(self,kernel):
        self.kernel=kernel;self.values={};self.owners={};self.sessions={}
        self.port=kernel.new_port('service',receive=True,send=False,handler=self.handle,role='host dynamic store')
        kernel._port(self.port)
    def raw(self,m,counts,scalars=0):
        body=m['body'];descriptors=m['descriptors']
        if counts+scalars==0:
            if body or descriptors:raise ValueError('Unexpected payload for parameterless dynamic-store request')
            return [],()
        if len(body)!=8+4*(counts+scalars) or body[:8]!=NDR or len(descriptors)!=counts:
            raise ValueError('Malformed dynamic-store MIG request extent or NDR')
        lengths=struct.unpack_from('<'+'I'*counts,body,8) if counts else ()
        data=[]
        for descriptor,length in zip(descriptors,lengths):
            if descriptor.get('kind')!='ool':raise ValueError('Dynamic-store request requires OOL data')
            value=descriptor['data']
            if not isinstance(value,bytes) or len(value)!=length or length>self.MAX_BYTES:raise ValueError('Dynamic-store OOL count mismatch')
            data.append(value)
        return data,struct.unpack_from('<'+'i'*scalars,body,8+4*counts) if scalars else ()
    def reply(self,m,status=OK,*outputs,descriptors=()):
        # Complex MIG success replies omit the implicit kern_return_t.
        body=NDR+(b'' if descriptors else struct.pack('<i',0))+b''.join(struct.pack('<i',value) for value in (*outputs,status))
        return dict(id=m['id']+100,body=body,descriptors=list(descriptors))
    def xml_reply(self,m,value,status=OK,instance=False):
        data=plistlib.dumps(value,fmt=plistlib.FMT_BINARY,sort_keys=False) if value is not None else b''
        if len(data)>self.MAX_BYTES:return self.resource_error(m)
        outputs=(len(data),0) if instance else (len(data),)
        return self.reply(m,status,*outputs,descriptors=[dict(kind='ool',data=data)])
    def resource_error(self,m):return dict(id=m['id']+100,body=NDR+struct.pack('<i',6))
    def capacity(self,values):return len(values)<=self.MAX_KEYS and len(plistlib.dumps(values,fmt=plistlib.FMT_BINARY))<=self.MAX_STORE_BYTES
    def parse(self,value,default=None):return plistlib.loads(value) if value else default
    def key(self,value):
        key=value.decode('utf8')
        if not key or len(value)>1024*1024:raise ValueError('Invalid dynamic-store key length')
        return key
    def selectors(self,keys,patterns):
        if not isinstance(keys,list) or not isinstance(patterns,list) or any(not isinstance(v,str) for v in keys+patterns):raise ValueError('Invalid dynamic-store selectors')
        if len(keys)+len(patterns)>4096 or any(len(p)>4096 for p in patterns):raise ValueError('Dynamic-store selector capacity exceeded')
        return keys,[re.compile(p) for p in patterns]
    def matches(self,session,key):return key in session['keys'] or any(p.search(key) for p in session['patterns'])
    def notify(self,session):
        if not session['changed'] or session['notified'] or not session['notify']:return
        name=session['notify'];target=self.kernel._port(name)
        if target is None or target['kind']=='dead':
            if target is not None:self.kernel.port_deallocate(self.kernel.SELF,name)
            session['notify']=0;return
        message=Message(0,name,0,0,0,b'',destination_type=17,sender_audit=self.kernel._audit())
        if target.get('link'):target['link'].forward(name,target,message)
        elif target.get('receive'):
            if self.kernel._full(name):return
            self.kernel._enqueue(name,message)
        else:raise ValueError('Dynamic-store notification target has no receiver')
        session['notified']=True
    def changed(self,keys):
        for session in self.sessions.values():
            session['changed'].update(key for key in keys if self.matches(session,key))
            self.notify(session)
    def reap(self,current):
        for name,session in list(self.sessions.items()):
            if name==current:continue
            port=self.kernel.ports.get(name)
            if port and (port['urefs'] or port.get('transit_refs',0)):continue
            removed=[key for key,owner in self.owners.items() if owner==name]
            for key in removed:self.values.pop(key,None);self.owners.pop(key,None)
            if session['notify']:self.kernel.port_deallocate(self.kernel.SELF,session['notify'])
            if port:self.kernel.remove_port(name,port)
            del self.sessions[name]
            self.changed(removed)
    def open(self,m):
        data,_=self.raw(m,2)
        name=data[0].decode('utf8');options=self.parse(data[1],{})
        if not name or not isinstance(options,dict) or ('UseSessionKeys' in options and not isinstance(options['UseSessionKeys'],bool)):
            return self.reply(m,INVALID,descriptors=[dict(name=0,disposition=20)])
        if len(self.sessions)>=self.MAX_SESSIONS:
            return self.resource_error(m)
        port=self.kernel.new_port('service',receive=True,send=False,handler=self.handle,role='host dynamic-store session')
        self.kernel._port(port)
        self.sessions[port]=dict(name=name,uid=struct.unpack('<8I',m['sender_audit'])[1],session_keys=options.get('UseSessionKeys',False),
                                 keys=[],patterns=[],changed=set(),notify=0,notified=False)
        return self.reply(m,OK,descriptors=[dict(name=port,disposition=20)])
    def handle(self,m):
        if len(m.get('sender_audit',b''))!=32:raise ValueError('Dynamic-store request has no verified audit token')
        self.reap(m['local'])
        if m['id']==20000 and m['local']==self.port:return self.open(m)
        session=self.sessions.get(m['local'])
        if session is None:raise ValueError('Dynamic-store request names no live session')
        if struct.unpack('<8I',m['sender_audit'])[1]!=session['uid']:
            return dict(id=m['id']+100,body=NDR+struct.pack('<i',8))
        number=m['id']-20000
        if number==8:
            data,scalar=self.raw(m,1,1);pattern=self.key(data[0]);regex=re.compile(pattern) if scalar[0] else None
            return self.xml_reply(m,[key for key in self.values if regex.search(key)] if regex else [key for key in self.values if key.startswith(pattern)])
        if number in (9,11,14):
            data,_=self.raw(m,2,1 if number==11 else 0);key=self.key(data[0])
            if session['uid']!=0:return self.reply(m,ACCESS,0)
            if number in (9,14) and key in self.values:return self.reply(m,EXISTS,0)
            value=self.parse(data[1]);encoded=plistlib.dumps(value,fmt=plistlib.FMT_BINARY)
            if len(encoded)>self.MAX_BYTES:return self.reply(m,INVALID,0)
            proposed=dict(self.values);proposed[key]=value
            if not self.capacity(proposed):return self.resource_error(m)
            changed=key not in self.values or self.values[key]!=value;self.values[key]=value
            if session['session_keys'] or number==14:self.owners[key]=m['local']
            else:self.owners.pop(key,None)
            if changed:self.changed([key])
            return self.reply(m,OK,0)
        if number==10:
            data,_=self.raw(m,1);key=self.key(data[0]);return self.xml_reply(m,self.values.get(key),OK if key in self.values else NO_KEY,instance=True)
        if number in (12,15):
            data,_=self.raw(m,1);key=self.key(data[0])
            if session['uid']!=0:return self.reply(m,ACCESS)
            if key not in self.values:return self.reply(m,NO_KEY)
            if number==12:self.values.pop(key);self.owners.pop(key,None)
            self.changed([key]);return self.reply(m)
        if number==16:
            data,_=self.raw(m,2);keys,patterns=self.selectors(self.parse(data[0],[]),self.parse(data[1],[]))
            # configget_m carries a dictionary of individually serialized CFData
            # values. The native client unserializes each value after the outer
            # dictionary; returning raw values would violate that wire contract.
            result={key:plistlib.dumps(value,fmt=plistlib.FMT_BINARY,sort_keys=False) for key,value in self.values.items() if key in keys or any(p.search(key) for p in patterns)}
            return self.xml_reply(m,result)
        if number==17:
            data,_=self.raw(m,3);values=self.parse(data[0],{});remove=self.parse(data[1],[]);notify=self.parse(data[2],[])
            if session['uid']!=0:return self.reply(m,ACCESS)
            if not isinstance(values,dict) or any(not isinstance(k,str) for k in values) or not isinstance(remove,list) or not isinstance(notify,list) or any(not isinstance(k,str) for k in remove+notify):return self.reply(m,INVALID)
            if any(not isinstance(value,bytes) for value in values.values()):return self.reply(m,INVALID)
            values={key:self.parse(value) for key,value in values.items()}
            if len(plistlib.dumps(values,fmt=plistlib.FMT_BINARY))>self.MAX_BYTES:return self.reply(m,INVALID)
            proposed=dict(self.values);proposed.update(values)
            for key in remove:proposed.pop(key,None)
            if not self.capacity(proposed):return self.resource_error(m)
            changed=set(notify)
            for key,value in values.items():
                if key not in self.values or self.values[key]!=value:changed.add(key)
                self.values[key]=value
                if session['session_keys']:self.owners[key]=m['local']
                else:self.owners.pop(key,None)
            for key in remove:
                if key in self.values:self.values.pop(key);self.owners.pop(key,None);changed.add(key)
            self.changed(changed);return self.reply(m)
        if number in (18,19):
            data,scalar=self.raw(m,1,1);key=self.key(data[0]);patterns=session['patterns'];keys=session['keys']
            if number==18 and len(patterns)+len(keys)>=4096:return self.resource_error(m)
            if scalar[0] and len(key)>4096:return self.reply(m,INVALID)
            if scalar[0]:
                if number==18:patterns.append(re.compile(key))
                else:session['patterns']=[p for p in patterns if p.pattern!=key]
            elif number==18:
                if key not in keys:keys.append(key)
            else:session['keys']=[k for k in keys if k!=key]
            return self.reply(m)
        if number==20:
            self.raw(m,0);values=sorted(session['changed']);session['changed'].clear();session['notified']=False
            return self.xml_reply(m,values)
        if number==21:
            if len(m['body'])!=12 or m['body'][:8]!=NDR or len(m['descriptors'])!=1 or m['descriptors'][0].get('kind')!='port' or struct.unpack_from('<i',m['body'],8)[0]!=0:
                raise ValueError('Malformed dynamic-store notification port registration')
            if session['notify']:return self.reply(m,2003)
            session['notify']=m['descriptors'][0]['name'];session['notified']=False;self.notify(session);return self.reply(m)
        if number==24:
            self.raw(m,0)
            if session['notify']:self.kernel.port_deallocate(self.kernel.SELF,session['notify'])
            session.update(notify=0,notified=False);return self.reply(m)
        if number==25:
            data,_=self.raw(m,2);keys,patterns=self.selectors(self.parse(data[0],[]),self.parse(data[1],[]))
            session.update(keys=keys,patterns=patterns);return self.reply(m)
        raise ValueError(f'Host dynamic-store MIG routine {m["id"]} is not implemented; no reply synthesized')
