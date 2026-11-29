"""Scouting mode, the user's request (messages/CLAUDE-1-scouting-mode.md): see many stops in one run and fix them in a batch. Opt-in: LUMENWING_SCOUT=<file>, off by default.

At an unimplemented syscall, Mach trap, kernel RPC, WindowServer request or launchd routine it records what was asked, returns the real "not supported" error for that interface, and goes on.

Rules, enforced where they can be:
- Never success and no invented data. Only errors are returned here. A guest crash or fault still ends the run, and so does any other stop: only a named "not implemented" is scouted.
- A scouting run proves nothing about any window. `require_no_input` refuses to start one with input on, so it cannot be used for a click; its trace carries `scouting`. Keep it out of any claim and any READY.
- Only the first entry is sure. Later ones may be caused by the errors returned before them, so the list is a to-do list to check. Each entry says which it is.
"""
import json,os,time

ENOENT,ENOSYS=2,78 # A sysctl name that does not exist is ENOENT; a syscall that does not exist is ENOSYS.
KERN_INVALID_ARGUMENT=4 # What xnu's kern_invalid answers for a Mach trap with no implementation.
MIG_BAD_ID=-303 # What a MIG server answers for a routine it does not have.
ENOTSUP=45 # What this launchd answers for operations it does not have, as real libxpc reads it.
NAMED=('not implemented','Unsupported','needs implementation','no value was synthesized','no success was synthesized','no reply was synthesized')


def enabled():
    return bool(os.environ.get('LUMENWING_SCOUT'))


def require_no_input():
    if enabled() and os.environ.get('LUMENWING_INPUT_DIR'):
        raise ValueError('A scouting run takes no input: it proves nothing about a window, and is never for a click')


def is_named_stop(error):
    return type(error) is ValueError and any(text in str(error) for text in NAMED)


def note(kernel,kind,what,answer,pc=None):
    """Record one thing this kernel lacks. Written whole each time a new one appears, so a run that dies later still leaves its list."""
    entries=kernel.__dict__.setdefault('scouted',{})
    key=(kind,what)
    entry=entries.get(key)
    if entry is None:
        lr=None
        try:
            from unicorn import arm64_const as regs
            lr=hex(kernel.machine.reg_read(regs.UC_ARM64_REG_LR))
        except Exception:pass
        entry=entries[key]=dict(order=len(entries)+1,sure=not entries,kind=kind,what=what[:400],answer=answer,count=0,pc=hex(pc) if pc is not None else None,caller=lr,first_at=time.strftime('%H:%M:%S'))
        kernel.__dict__.setdefault('scouted_list',[]).append(entry)
    entry['count']+=1
    if entry['count']==1:
        path=os.environ['LUMENWING_SCOUT'];temporary=path+'.tmp'
        with open(temporary,'w') as stream:
            json.dump(dict(scouting=True,note='Proves nothing about a window. Only order 1 is sure; the others may be caused by the errors returned before them.',entries=list(entries.values())),stream,indent=1)
        os.replace(temporary,path)
    kernel.record(dict(kind='scout',scout=kind,what=what[:200],answer=answer))


def guarded_bsd(kernel,number,pc,call):
    """A syscall with a named stop answers an error instead. These stops are raised before the call changes anything: that is what makes them retry-safe in a live run."""
    if not enabled():return call()
    try:return call()
    except ValueError as error:
        if not is_named_stop(error):raise
        code=ENOENT if number==202 else ENOSYS
        note(kernel,'syscall',f'{number}: {error}',f'errno {code}',pc)
        kernel.bsd_finish(pc,code,True)


def guarded_trap(kernel,number,pc,call):
    """Message traps are left out: their rights are consumed before a handler runs. Their own services answer below."""
    if not enabled() or number in (-31,-32,-47):return call()
    try:return call()
    except ValueError as error:
        if not is_named_stop(error):raise
        note(kernel,'mach trap',f'{number}: {error}',f'kern_return {KERN_INVALID_ARGUMENT}',pc)
        from unicorn import arm64_const as regs
        kernel.machine.reg_write(regs.UC_ARM64_REG_X0,KERN_INVALID_ARGUMENT);kernel.machine.reg_write(regs.UC_ARM64_REG_PC,pc+4)
