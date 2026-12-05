"""Read only: on a state-dump-request file in a child's live folder, write its kernel's waiting state to state-dump.json.

What a set of tasks waiting on each other needs to be understood: queued messages, links, knotes, workloops, threads and children. The file is run
fresh each time it is asked for, so a question can be added while a boot is stuck."""
import json,os,time


def brief(value):
    if isinstance(value,(int,float,str,bool,type(None))):return value
    if isinstance(value,bytes):return value[:64].hex()
    if isinstance(value,(list,tuple,set,frozenset)):return [brief(v) for v in list(value)[:40]]
    return repr(value)[:160]


def describe_port(kernel,name):
    port=kernel.ports.get(name) or {}
    out={k:(v.label if k=='link' else brief(v)) for k,v in port.items()}
    queue=(kernel.__dict__.get('ipc_ports') or {}).get(name) or {}
    messages=queue.get('messages') or queue.get('queue') or ()
    out['ipc']={k:brief(v) for k,v in queue.items() if k not in ('messages','queue')}
    out['queued']=[dict(id=m.id,reply=m.reply.name if m.reply else None,size=len(m.body),descriptors=len(m.descriptors),body=bytes(m.body)[:200].hex()) for m in list(messages)[:12]]
    return out


def knotes(queue):
    return [dict(ident=hex(k.ident),filter=k.filter,flags=hex(k.flags),fflags=hex(k.sfflags),active=k.active,disabled=k.disabled,queued=k.queued) for k in queue.knotes.values()]


def dump(kernel,folder):
    out=dict(at=time.time(),pid=os.getpid(),path=kernel.main_path)
    try:
        out['surfaces']=[]
        manager=getattr(kernel,'iosurfaces',None)
        for surface in manager.surfaces.values() if manager else ():
            if surface.__dict__.get('released'):continue
            fd=getattr(surface.region,'shared_fd',None)
            if fd is None:continue
            identity=os.fstat(fd)
            control=getattr(getattr(surface,'control',None),'shared_fd',None)
            out['surfaces'].append(dict(id=surface.id,width=surface.width,height=surface.height,
                                        stride=surface.stride,format=surface.pixel_format,fd=fd,
                                        control_fd=control,device=identity.st_dev,inode=identity.st_ino))
        out['threads']=[t.describe() for t in kernel.threads.values() if t.state!='exited']
        out['runnable']=[getattr(t,'ident',None) for t in kernel.__dict__.get('run_queue',())]
        names=[n for n,p in kernel.ports.items() if p.get('kind')!='dead']
        out['ports']={hex(n):describe_port(kernel,n) for n in names[:400]}
        world=kernel.__dict__.get('task_world')
        out['links']=[dict(label=l.label,closed=l.closed,inbox=len(l.inbox),proxies={hex(a):hex(b) for a,b in l.proxies.items()},exported={hex(a):list(b) for a,b in l.exported.items()}) for l in (world.links if world else ())]
        queue=kernel.__dict__.get('kqueue')
        if queue is not None:
            out['kqueue']=knotes(queue)
            out['workloops']={hex(i):dict(owner=brief(q.owner),knotes=knotes(q),thread=brief(getattr(q,'thread',None))) for i,q in queue.workloops.items()}
        out['workq']={k:brief(v) for k,v in (kernel.__dict__.get('workq') or {}).items()}
        out['recent']=[{k:brief(v) for k,v in e.items()} for e in list(kernel.events)[-int(os.environ.get('LUMENWING_DUMP_EVENTS') or 4000):]]
        query=os.path.join(folder,'state-query.py') # a question of the person running it, left in the task's own live folder: reads kernel, writes out
        if os.environ.get('LUMENWING_ALLOW_STATE_QUERY')!='0' and os.path.exists(query):
            exec(compile(open(query).read(),query,'exec'),dict(kernel=kernel,out=out))
        support=kernel.__dict__.get('process_support')
        out['children']={p:{k:brief(v) for k,v in c.items()} for p,c in (support.children.items() if support else ())}
    except Exception as problem:out['problem']=repr(problem)
    path=os.path.join(folder,'state-dump.json')
    with open(path+'.tmp','w') as stream:json.dump(out,stream,default=str)
    os.replace(path+'.tmp',path)
