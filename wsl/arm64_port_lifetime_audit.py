"""Read-only port accounting trace installed before a copied boot."""
import functools,json,os,time
from pathlib import Path

FIELDS=('kind','urefs','receive','send','send_once','transit_refs','send_transit','remote','link_sends','link_onces','in_transit','request_moved')
def snapshot(k,name):
    port=getattr(k,'ports',{}).get(name)
    if port is None:return None
    result={key:port[key] for key in FIELDS if key in port}
    if port.get('link'):result['link_label']=port['link'].label
    if port.get('request'):
        request=port['request'];result['request']={key:request[key] for key in ('possible','armed') if key in request}
        right=request['right'];result['request']['right']=[right.name,right.kind,right.source]
    return result

def enabled(k):
    return os.environ.get('LUMENWING_PORT_LIFETIME_AUDIT')=='1' and os.path.basename(getattr(k,'main_path','') or '')=='launchd_sim'

def record(k,action,name,before,after,result,arguments):
    folder=Path(os.environ.get('LUMENWING_CHILD_WATCH',''))
    # A diagnostic must never write to a shared or inherited parent mailbox.
    if folder.name!='child-'+str(os.getpid()):
        k.port_audit_error='refused non-owning diagnostic directory';return
    row=dict(at=time.time(),pid=os.getpid(),action=action,name=hex(name),before=before,after=after,
             result=result if isinstance(result,(int,str,bool,type(None))) else type(result).__name__,arguments=arguments)
    try:
        with (folder/'port-lifetime.jsonl').open('a') as stream:stream.write(json.dumps(row,separators=(',',':'))+'\n')
    except OSError as error:k.port_audit_error=str(error)

def wrap(cls,method,selector,kernel=lambda self:self,always=False):
    original=getattr(cls,method)
    @functools.wraps(original)
    def wrapped(self,*args,**kwargs):
        k=kernel(self)
        if not enabled(k):return original(self,*args,**kwargs)
        name=selector(self,args,None);before=snapshot(k,name) if name is not None else None
        result=original(self,*args,**kwargs)
        after_name=selector(self,args,result)
        if name is None:name=after_name
        after=snapshot(k,name) if name is not None else None
        if name is not None and (always or before!=after):
            arguments=[v if isinstance(v,(int,str,bool,type(None))) else [v.name,v.kind,v.source] if all(hasattr(v,key) for key in ('name','kind','source')) else type(v).__name__ for v in args]
            record(k,method,name,before,after,result,arguments)
        return result
    setattr(cls,method,wrapped)

def install_kernel(cls):
    wrap(cls,'new_port',lambda self,args,result:result,always=True)
    for method,index in (('port_deallocate',1),('port_mod_refs',1),('port_request',0),('remove_port',0),('_fire_request',2),('_fire_dead_name',1),('_port',0)):
        wrap(cls,method,lambda self,args,result,index=index:args[index],always=method not in ('_port',))
    for method in ('_consume','_copyout_right'):
        wrap(cls,method,lambda self,args,result:args[0].name if args[0] is not None else None,always=True)
    wrap(cls,'_port_operation',lambda self,args,result:args[1][1]&0xffffffff,always=True)

def install_link(cls):
    for method in ('export_receive','on_bind','on_release','proxy_died'):
        wrap(cls,method,lambda self,args,result:args[0],kernel=lambda self:self.kernel,always=True)
    wrap(cls,'export',lambda self,args,result:args[0].name if args[0] is not None else None,kernel=lambda self:self.kernel,always=True)
    wrap(cls,'bring',lambda self,args,result:result.name if hasattr(result,'name') else None,kernel=lambda self:self.kernel,always=True)
