"""Explicit CPU factory and image lifetime for the existing native loader."""
import contextvars,functools,inspect,os,weakref
from unicorn import UC_ARCH_ARM64,UC_MODE_ARM
from shared_client import SharedClient
from kernel_adapter import KernelCpu

_scope=contextvars.ContextVar('shared_cpu_image_scope',default=None)
_code_domain=contextvars.ContextVar('shared_cpu_code_domain',default=0)
def create(arch,mode):
    if arch!=UC_ARCH_ARM64 or mode!=UC_MODE_ARM:raise ValueError('Shared CPU factory requires ARM64 ARM mode')
    if os.environ.get('LUMENWING_SHARED_MEMORY_PROVIDERS')!='1':raise ValueError('Shared CPU factory requires its explicit memory provider mode')
    directory=os.environ.get('LUMENWING_SHARED_CPU_DIR')
    if not directory:raise ValueError('Shared CPU factory requires an authenticated worker directory')
    client=SharedClient(directory)
    try:
        machine=KernelCpu(client,code_domain=_code_domain.get())
        if os.environ.get('LUMENWING_SHARED_JIT_AFFINITY')=='1':client.op('cache_affinity',machine.context,enabled=True)
    except BaseException:client.close();raise
    machine._owns_client=True;machine._connection_finalizer=weakref.finalize(machine,client.close)
    resources=_scope.get()
    if resources is None:machine.retire_for_exec();raise ValueError('Shared CPU created outside the loader image scope')
    resources.append(machine);return machine

def image_scope(function):
    signature=inspect.signature(function)
    @functools.wraps(function)
    def invoke(*args,**kwargs):
        resources=[];pending=None;deferred=False
        domain=0
        if os.environ.get('LUMENWING_SHARED_JIT_DOMAINS')=='1':
            cache=signature.bind(*args,**kwargs).arguments.get('shared_cache')
            # Cache family is only a performance hint. Every bank still checks
            # exact instruction bytes, hook/key policy and private VM rights.
            if cache is not None and os.path.basename(os.fspath(cache)).startswith('dyld_sim_shared_cache'):domain=1
        token=_scope.set(resources);domain_token=_code_domain.set(domain)
        try:return function(*args,**kwargs)
        except BaseException as error:
            pending=error;cause=error;seen=set()
            while cause is not None and id(cause) not in seen:
                seen.add(id(cause))
                if type(cause).__name__=='ExecRequest':deferred=True;break
                cause=cause.__cause__
            raise
        finally:
            try:
                # Exec keeps the old CPU until ProcessSupport has carried its
                # ports/descriptors. commit_exec retires it after that boundary.
                # ProcessSupport reports terminal receive-right notifications
                # after run_image unwinds. Its kernel/CPU must stay usable until
                # those real notifications finish, including on native failure.
                from arm64_process import current_process_support
                process=current_process_support()
                if process is not None:
                    process.__dict__.setdefault('_deferred_cpu_images',[]).extend(resources)
                if not deferred and process is None:
                    for machine in reversed(resources):
                        try:machine.retire_for_exec()
                        except BaseException as error:
                            if pending is None:raise
                            pending.add_note('Shared CPU retirement also failed: '+str(error))
            finally:_scope.reset(token);_code_domain.reset(domain_token)
    return invoke

class CheckedMemory:
    """Existing memory-mode interface over the CPU's precise checked callbacks.

    This does not claim a fast page table. Callbacks have already run when an
    error reaches Runner; an unhandled error must keep its genuine failure.
    """
    mode='shared-checked-callbacks'
    def __init__(self,machine):self.machine=machine;self.faults=0;self.sync_faults=True
    def handle(self,error):return False
