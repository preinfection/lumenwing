"""Retain compact ENOENT observations independently of the rolling syscall trace."""

import os,time
def capture_scouting(kernel,result):
    """A scouting run's trace says so, whatever else it holds: it proves nothing about a window."""
    import os
    if os.environ.get('LUMENWING_SCOUT'):result['scouting']=dict(note='Scouting run: proves nothing about a window. Only order 1 is sure.',entries=kernel.__dict__.setdefault('scouted_list',[])) # The same entries as the list, filled as they come: this runs before the guest does.
def capture_windowserver_requests(kernel,result):
    """Every WindowServer request id, in first-seen order with counts, whatever the rolling trace drops: this is what says whether 30263 was sent."""
    records=[];by_id={};result['windowServerRequests']=records
    original=kernel.record
    full=os.environ.get('LUMENWING_WS_FULL_LOG')=='1' and os.environ.get('LUMENWING_LIVE_DIR')
    def record(event):
        if full and (event.get('kind')=='windowserver' and isinstance(event.get('id'),int) or event.get('kind') in ('window','input')):
            # Opt-in: every request and window/input action in order, for following one click or focus change.
            with open(os.path.join(full,'windowserver-all.log'),'a') as stream:
                stream.write(f"{time.time():.3f} {event.get('id') or event.get('kind')} {event.get('action') or ''} {event.get('name') or event.get('window') or event.get('id','')}\n")
        if event.get('kind')=='windowserver' and isinstance(event.get('id'),int):
            known=by_id.get(event['id'])
            if known is None:
                known=by_id[event['id']]=dict(id=event['id'],count=0);records.append(known)
                # A live run writes each new request as it comes, so progress shows before any stop: this is how to know a window request was sent, and when to arm capture.
                folder=os.environ.get('LUMENWING_LIVE_DIR')
                if folder:
                    with open(os.path.join(folder,'windowserver.log'),'a') as stream:stream.write(f"{time.strftime('%H:%M:%S')} {event['id']} {len(records)}\n")
            known['count']+=1;result['lastWindowServerRequest']=event['id']
        return original(event)
    kernel.record=record

def capture_missing_paths(kernel,result,limit=16384):
    records=[];by_key={};stats=dict(droppedEvents=0)
    result['missingFiles']=records;result['missingFilesStats']=stats
    original=kernel.bsd_finish
    def finish(pc,value,failed=False):
        if failed and value==2:
            # record() precedes execution; the event has its path by return.
            # Match this syscall PC rather than an incidental newer trace event.
            event=next((e for e in reversed(kernel.events) if e.get('kind')=='bsd' and e.get('pc')==hex(pc)),None)
            if event is not None and isinstance(event.get('path'),str):
                path=event['path'];number=event['number'];directory=event.get('directory')
                key=(path,number,directory);record=by_key.get(key)
                if record is not None:record['count']+=1
                elif len(records)<limit:
                    record=dict(path=path,syscall=number,count=1,pc=hex(pc))
                    if directory is not None:record['directory']=directory
                    by_key[key]=record;records.append(record)
                else:stats['droppedEvents']+=1
        return original(pc,value,failed)
    kernel.bsd_finish=finish
