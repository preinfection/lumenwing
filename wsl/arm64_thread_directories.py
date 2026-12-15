"""Opt-in guest directory references; never changes the Linux process cwd.

Darwin syscalls 12/13 are process-wide; 348/349 affect only the caller.
XNU bsd/vfs/vfs_syscalls.c and bsd/kern/kern_fork.c define reset/inheritance.
"""
import os,stat

class DirectoryReference:
    @classmethod
    def from_fd(cls,kernel,fd,guest):
        info=os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode):raise ValueError('Transferred directory reference is not a directory')
        host=os.readlink(f'/proc/self/fd/{fd}')
        if host.endswith(' (deleted)'):raise ValueError('Detached transferred directory needs an inode-relative VFS implementation')
        visible=kernel.host_path(guest)
        matches=False
        if visible is not None:
            current=os.stat(visible);matches=(current.st_dev,current.st_ino)==(info.st_dev,info.st_ino)
        if not matches:
            root=kernel.__dict__.get('writable_root')
            if not root or not host.startswith(os.path.realpath(root)+os.sep):raise ValueError('Transferred directory is outside the admitted guest view')
            guest='/'+os.path.relpath(host,os.path.realpath(root));visible=kernel.host_path(guest)
            if visible is None:raise ValueError('Transferred directory has no admitted guest path')
            current=os.stat(visible)
            if (current.st_dev,current.st_ino)!=(info.st_dev,info.st_ino):raise ValueError('Transferred directory inode disagrees with guest view')
        result=object.__new__(cls);result.fd=os.dup(fd);result.guest=guest;result.host=host;result.identity=(info.st_dev,info.st_ino)
        return result
    def __init__(self,kernel,path,host):
        path=os.path.normpath(path if path.startswith('/') else os.path.join(kernel.working_directory,path))
        self.fd=None;self.guest=path;self.host=os.path.realpath(host)
        # host_path applies the existing guest view and symlink restrictions.
        visible=kernel.host_path(path)
        if visible is None or os.path.realpath(visible)!=self.host:
            raise ValueError('Directory reference is outside the admitted guest view')
        self.fd=os.open(self.host,os.O_PATH|os.O_DIRECTORY|os.O_CLOEXEC)
        info=os.fstat(self.fd);self.identity=(info.st_dev,info.st_ino)
    def duplicate(self):
        result=object.__new__(type(self));result.fd=os.dup(self.fd)
        result.guest=self.guest;result.host=self.host;result.identity=self.identity
        return result
    def close(self):
        if self.fd is not None:
            fd=self.fd;self.fd=None;os.close(fd)
    def __del__(self):
        if getattr(self,'fd',None) is not None:
            try:self.close()
            except OSError:pass
    def path(self,kernel):
        host=os.readlink(f'/proc/self/fd/{self.fd}')
        if host.endswith(' (deleted)'):
            raise ValueError('Detached guest working directory needs an inode-relative VFS implementation')
        if host==self.host:return self.guest
        root=kernel.__dict__.get('writable_root')
        if root and host.startswith(os.path.realpath(root)+os.sep):
            guest='/'+os.path.relpath(host,os.path.realpath(root))
            visible=kernel.host_path(guest)
            if visible is not None:
                info=os.stat(visible)
                if (info.st_dev,info.st_ino)==self.identity:return guest
        raise ValueError('Renamed directory cannot be mapped unambiguously into the guest view')

class ThreadDirectories:
    def __init__(self,kernel):
        self.k=kernel
        original=kernel.open_path
        def opened(*args,**kwargs):
            fd,error=original(*args,**kwargs)
            if not error:
                entry=kernel.files.get(fd)
                if entry and entry.get('directory') and entry.get('host'):
                    try:self.hold_entry(entry)
                    except OSError as failure:
                        kernel.files.pop(fd,None)
                        return 0,kernel.DARWIN_ERRNO.get(failure.errno,failure.errno)
            return fd,error
        kernel.open_path=opened
    def thread(self):return self.k.__dict__.get('current') or self.k
    def owner(self):return self.k.__dict__.get('process_support') or self.k
    def hold_entry(self,entry):
        if entry.get('directory') and entry.get('host') and '_native_directory' not in entry:
            entry['_native_directory']=DirectoryReference(self.k,entry['path'],entry['host'])
        return entry
    def export_fileport(self,entry,fields):
        self.hold_entry(entry);reference=entry.get('_native_directory')
        if reference is None:raise ValueError('Directory fileport has no admitted inode reference')
        fields=dict(fields,path=reference.path(self.k),host=os.readlink(f'/proc/self/fd/{reference.fd}'))
        return os.dup(reference.fd),fields
    def import_fileport(self,fd,fields):
        if fields.get('directory') is not True:raise ValueError('Transferred directory fileport lacks its directory flag')
        reference=DirectoryReference.from_fd(self.k,fd,fields['path'])
        return dict(fields,path=reference.guest,host=reference.host,handle=None,_native_directory=reference)
    def current_reference(self):
        return self.thread().__dict__.get('_thread_directory') or self.owner().__dict__.get('_process_directory')
    def current_path(self):
        reference=self.current_reference()
        return reference.path(self.k) if reference is not None else None
    def clear_thread(self,thread):
        old=thread.__dict__.pop('_thread_directory',None)
        if old is not None:old.close()
    def assign(self,reference,per_thread):
        target=self.thread() if per_thread else self.owner()
        key='_thread_directory' if per_thread else '_process_directory'
        path=reference.path(self.k) if not per_thread else None
        old=target.__dict__.get(key);target.__dict__[key]=reference
        if not per_thread and target is not self.k:target.working_directory=path
        if old is not None:old.close()
    def promote_for_exec(self,replacement=None):
        # An explicit final chdir supersedes both inherited references.
        # Consume the new reference, otherwise duplicate the calling thread's.
        if replacement is None:
            reference=self.current_reference()
            if reference is not None:replacement=reference.duplicate()
        path=replacement.path(self.k) if replacement is not None else None
        owner=self.owner()
        old=owner.__dict__.get('_process_directory')
        # In a forked child this touches only its private copies; the parent's
        # references and working directory remain unchanged.
        threads=list(self.k.__dict__.get('threads',{}).values())+[self.k,self.thread()]
        for thread in threads:self.clear_thread(thread)
        if replacement is None:return
        owner._process_directory=replacement
        if owner is not self.k:owner.working_directory=path
        if old is not None:old.close()
    def call(self,number,args,pc,event):
        if number not in (12,13,348,349):return False
        k=self.k;error=0;reference=None;per_thread=number in (348,349)
        try:
            if number in (13,349):
                fd=args[0]&0xffffffff;event['descriptor']=fd
                if number==349 and fd==0xffffffff:
                    if self.thread().__dict__.get('_thread_directory') is None:error=9
                    else:self.clear_thread(self.thread())
                    event.update(directoryScope='thread',restoreProcessDirectory=True,returnValue=error)
                    k.bsd_finish(pc,error,bool(error));return True
                entry=k.files.get(fd)
                if entry is None:error=9
                elif not entry.get('directory'):error=20
                else:
                    self.hold_entry(entry)
                    existing=entry.get('_native_directory')
                    if existing is None:raise ValueError('Directory descriptor has no admitted host directory reference')
                    reference=existing.duplicate()
            else:
                path=k.c_string(args[0]);event['path']=path
                host=k.host_path(path)
                if host is None:error=2
                elif not os.path.isdir(host):error=20
                else:
                    guest=os.path.normpath(path if path.startswith('/') else os.path.join(k.working_directory,path))
                    reference=DirectoryReference(k,guest,host)
            if not error:
                self.assign(reference,per_thread);reference=None
        except OSError as failure:error=k.DARWIN_ERRNO.get(failure.errno,failure.errno)
        finally:
            if reference is not None:reference.close()
        event.update(directoryScope='thread' if per_thread else 'process',returnValue=error)
        k.bsd_finish(pc,error,bool(error));return True

def attach(kernel):
    if os.environ.get('LUMENWING_THREAD_DIRECTORIES')!='1':return
    kernel.directories=ThreadDirectories(kernel)
    kernel.BSD_SYSCALLS=kernel.BSD_SYSCALLS|{13,348,349}
