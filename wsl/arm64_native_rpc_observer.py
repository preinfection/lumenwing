"""Passive, opt-in native XPC/ROCKit wire records. Never changes a message."""
import hashlib
import json
import os
from pathlib import Path
import re
import time

INVOCATION=re.compile(rb'([A-Za-z_][A-Za-z0-9_:]{0,255})\x00\x7c?([v@BcCsSiIlLqQfdD#^?{(][0-9][ -~]{0,511})\x00')
LIMIT=64*1024*1024
PREFIX=4096

def inspect(fields):
    body=fields.get('body',b'')
    if not isinstance(body,bytes) or not body.startswith(b'CPX@'):return None
    samples=[body[:PREFIX]]
    for descriptor in fields.get('descriptors',())[:16]:
        if descriptor.get('kind')=='ool' and isinstance(descriptor.get('data'),bytes):samples.append(descriptor['data'][:PREFIX])
    candidates=[];selectors=[];rock=None;decode_error=None
    try:
        from arm64_xpc_peer import decode
        decoded=decode(body,[dict(name=-1) for d in fields.get('descriptors',()) if d.get('kind')!='ool'])
        inv=decoded.get('I50') if isinstance(decoded,dict) else None
        if isinstance(inv,list) and inv and isinstance(inv[0],dict):
            target=inv[0]
            rock=dict(message_class=decoded.get('C50'),kind='callback' if 'signature' in target else 'method',
                      target_uuid=target.get('impersonatableProxyUUID'),signature=target.get('signature'),
                      connection_uuid=target.get('rockConnection',{}).get('connectionUUID'))
            if 'invocationFlags' in target and len(inv)>1 and isinstance(inv[1],str):
                rock['method']=inv[1];selectors=[inv[1]]
                candidates=[dict(method=inv[1],signature=None)]
            callbacks=[]
            def walk(value,depth=0):
                if depth>16:return
                if isinstance(value,dict):
                    if 'signature' in value and 'impersonatableProxyUUID' in value:
                        item=dict(uuid=value['impersonatableProxyUUID'],signature=value['signature'])
                        if item not in callbacks:callbacks.append(item)
                    for v in value.values():walk(v,depth+1)
                elif isinstance(value,list):
                    for v in value:walk(v,depth+1)
            walk(decoded);rock['callbacks']=callbacks
    except (ValueError,TypeError,KeyError,IndexError,StopIteration,UnicodeError) as error:
        decode_error=str(error)[:160]
    audit=fields.get('audit',b'')
    return dict(message=fields['id'],sender_pid=int.from_bytes(audit[20:24],'little') if len(audit)>=24 else None,
                reply=fields.get('reply'),reply_kind=fields.get('reply_kind'),bytes=len(body),
                prefix_sha256=hashlib.sha256(body[:PREFIX]).hexdigest(),prefix_truncated=len(body)>PREFIX,
                invocation_candidates=candidates,selector_candidates=selectors,rock=rock,decode_error=decode_error,prefix_hex=body[:PREFIX].hex(),
                descriptors=[dict(kind=d.get('kind'),bytes=len(d.get('data',b'')),token=d.get('token')) for d in fields.get('descriptors',())[:16]])

def record(link,phase,target,fields):
    path=os.environ.get('LUMENWING_NATIVE_RPC_JOURNAL')
    if not path:return
    try:
        details=inspect(fields)
        if details is None:return
        row=dict(at=time.time(),monotonic_ns=time.monotonic_ns(),pid=os.getpid(),
                 image=Path(link.kernel.main_path or '').name,peer=link.label,phase=phase,target=target,**details)
        data=(json.dumps(row,separators=(',',':'))+'\n').encode()
        fd=os.open(path,os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            if os.fstat(fd).st_size>=LIMIT:
                link.__dict__['_native_rpc_journal_limit_reached']=True
                return
            os.write(fd,data)
        finally:os.close(fd)
    except Exception as error:
        # Observation must not become a guest failure or a fabricated reply.
        link.__dict__['_native_rpc_journal_error']=repr(error)
        try:link.kernel.record(dict(kind='native-rpc-observer',error=repr(error)))
        except Exception:pass
