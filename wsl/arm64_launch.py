"""Opt-in, internally consistent root launch configuration for the one-task runtime.

Not a logged-in desktop session or launchd/XPC service. Existing kernel identity
is host UID/GID0; refuse other identities rather than changing only getuid.
Apple libinfo reads actual passwd files in an isolated view. Writes stop by name.
"""
import contextvars,functools,inspect,os,pathlib,tempfile

_CURRENT=contextvars.ContextVar('macrun_guest_launch',default=None)

class GuestLaunch:
    VERSION=1
    def __init__(self):
        if (os.getuid(),os.geteuid(),os.getgid(),os.getegid())!=(0,0,0,0):
            raise ValueError('Root guest launch requires the existing runtime UID/EUID/GID/EGID to all be0')
        self.temporary=tempfile.TemporaryDirectory(prefix='macrun-guest-launch-')
        self.root=pathlib.Path(self.temporary.name);self.kernels=[];self.closed=False
        self.home='/var/root';self.temp='/var/folders/macrun/root/T/'
        self.environment=dict(HOME=self.home,USER='root',LOGNAME='root',SHELL='/bin/sh',TMPDIR=self.temp,
                              PATH='/usr/bin:/bin:/usr/sbin:/sbin',__CF_USER_TEXT_ENCODING='0x0:0:0')
        for name in ['etc','private','var/root/Library/Preferences','var/root/Library/Caches',self.temp.lstrip('/'),'usr/bin','bin','usr/sbin','sbin']:
            (self.root/name).mkdir(parents=True,exist_ok=True)
        # This is the configured account, not a copy of WSL's passwd database.
        (self.root/'etc/master.passwd').write_text('root:*:0:0::0:0:Macrun Guest Root:/var/root:/bin/sh\n')
        (self.root/'etc/passwd').write_text('root:*:0:0:Macrun Guest Root:/var/root:/bin/sh\n')
        (self.root/'etc/group').write_text('wheel:*:0:root\n')
        os.chmod(self.root/'etc/master.passwd',0o600)
        os.chmod(self.root/'var/root',0o700);os.chmod(self.root/self.temp.lstrip('/'),0o700)
        # Darwin's /private spellings resolve to the same backing objects.
        (self.root/'private/etc').symlink_to('../etc',target_is_directory=True)
        (self.root/'private/var').symlink_to('../var',target_is_directory=True)
    def __enter__(self):return self
    def __exit__(self,*exc):self.close()
    def close(self):
        if self.closed:return
        for kernel in self.kernels:
            for descriptor,entry in list(kernel.files.items()):
                host=entry.get('host')
                if host and pathlib.Path(host).is_relative_to(self.root):
                    if entry.get('handle') is not None:entry['handle'].close()
                    del kernel.files[descriptor]
        self.temporary.cleanup();self.closed=True
    def protects(self,path):
        path=os.path.normpath(path)
        if path.startswith('/private/'):path=path[len('/private'):]
        return any(path==root or path.startswith(root+'/') for root in (self.home,self.temp.rstrip('/'),'/etc'))
    def attach(self,kernel):
        if self.closed:raise ValueError('Guest launch profile is closed')
        self.kernels.append(kernel);kernel.guest_launch=self
        original_open=kernel.open_path;original_files=kernel.file_call
        def open_path(path,flags,event):
            if self.protects(path) and flags&(3|0x200|0x400|0x8):
                event.update(path=path,flags=hex(flags))
                raise ValueError(f'Guest launch view is read-only; write required: {path} (open flags {flags:#x})')
            return original_open(path,flags,event)
        def file_call(number,args,event):
            # XNU syscalls.master: unlink10, rename128, mkdir136, rmdir137.
            indices={10:(0,),128:(0,1),136:(0,),137:(0,)}.get(number,())
            for index in indices:
                path=kernel.c_string(args[index])
                if self.protects(path):
                    event.update(path=path)
                    raise ValueError(f'Guest launch view is read-only; mutation required: syscall {number}, {path}')
            return original_files(number,args,event)
        kernel.open_path=open_path;kernel.file_call=file_call

def attach_current_launch(kernel):
    launch=_CURRENT.get()
    if launch is not None:launch.attach(kernel)

def launch_entrypoint(function):
    signature=inspect.signature(function)
    @functools.wraps(function)
    def wrapped(*args,guest_launch=None,**kwargs):
        if guest_launch is None:return function(*args,**kwargs)
        if not isinstance(guest_launch,GuestLaunch) or guest_launch.closed:raise ValueError('Expected an open GuestLaunch profile')
        bound=signature.bind_partial(*args,**kwargs)
        supplied=bound.arguments.get('environment') or {}
        for name,value in guest_launch.environment.items():
            if name in supplied and supplied[name]!=value:raise ValueError(f'Guest launch environment conflicts with configured {name}')
        bound.arguments['environment']={**guest_launch.environment,**supplied}
        roots=bound.arguments.get('library_root')
        if roots is None:raise ValueError('Guest launch needs an explicit library view')
        roots=[roots] if isinstance(roots,(str,pathlib.Path)) else list(roots)
        bound.arguments['library_root']=[guest_launch.root,*roots]
        token=_CURRENT.set(guest_launch)
        try:return function(*bound.args,**bound.kwargs)
        finally:_CURRENT.reset(token)
    wrapped.guest_launch_version=1
    return wrapped

if __name__=='__main__':
    import importlib.util
    path=pathlib.Path(__file__).with_name('arm64-experiment.py')
    spec=importlib.util.spec_from_file_location('launch_experiment',path);runtime=importlib.util.module_from_spec(spec);spec.loader.exec_module(runtime)
    original=runtime.run_image
    with GuestLaunch() as launch:
        runtime.run_image=functools.partial(original,guest_launch=launch)
        runtime.main()
