"""Preserve host exception chains and nested native stop reports; change no execution policy."""
import traceback

def failure_report(error,blocked_type):
    result=dict(error.result) if isinstance(error,blocked_type) else dict(status='blocked',error=str(error),instructions=0)
    pending=[(error,'raised')];seen=set();chain=[];underlying=[]
    while pending and len(chain)<16:
        current,relation=pending.pop(0)
        if id(current) in seen:continue
        seen.add(id(current))
        record=dict(relation=relation,type=type(current).__name__,module=type(current).__module__,message=str(current),traceback=traceback.format_tb(current.__traceback__),notes=list(getattr(current,'__notes__',[])))
        if isinstance(current,OSError):record['errno']=current.errno
        if isinstance(current,blocked_type) and current is not error:underlying.append(dict(current.result))
        chain.append(record)
        if current.__cause__ is not None:pending.append((current.__cause__,'cause'))
        if current.__context__ is not None and current.__context__ is not current.__cause__:pending.append((current.__context__,'context'))
    result['hostExceptionChain']=chain
    if pending:result['hostExceptionChainTruncated']=True
    if underlying:result['underlyingNativeStops']=underlying
    return result
