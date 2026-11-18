"""Local frame/input identity; not an emulated Apple API or a permission token."""
def source_token(kernel):
    pid=getattr(kernel,'guest_pid',None);started=getattr(kernel,'task_start_ns',None)
    if type(pid) is not int or pid<1 or type(started) is not int or started<1:return None
    return f'{pid}:{started}'
