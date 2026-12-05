"""Opt-in file capabilities for the emulator's existing unconfined file view.

This does not implement Apple's Sandbox profiles. Tokens authenticate a real
visible file, access class and optional recipient within one virtual process
family. They cannot expand the filesystem view or make read-only roots writable.
Generic service capabilities retain their class and recipient as authenticated
kernel state; they do not replace the native service's authorization decision.
The original libsystem_sandbox issues/consumes these opaque kernel tokens.
"""
import base64,hmac,json,os,posixpath,secrets,struct

READ='com.apple.app-sandbox.read'
READ_WRITE='com.apple.app-sandbox.read-write'
CONTAINER='com.apple.sandbox.container'

class FileExtensions:
    def __init__(self,key=None):
        self.key=key or secrets.token_bytes(32);self.handles={};self.serial=0

    def fork(self):return FileExtensions(self.key)

    @staticmethod
    def visible(kernel,path,access):
        if not isinstance(path,str) or not path.startswith('/') or len(path.encode())>4096:return None,22
        if access not in (READ,READ_WRITE,CONTAINER):return None,45
        path=posixpath.normpath(path)
        try:
            host=kernel.host_path(path)
            if host is None or not os.path.exists(host):return None,2
            if not os.access(host,os.R_OK):return None,13
            if access==CONTAINER and not os.path.isdir(host):return None,20
            if access in (READ_WRITE,CONTAINER):
                writable=kernel.writable_host(path)
                if writable is None or os.path.realpath(writable)!=os.path.realpath(host):return None,30
                root=getattr(kernel,'writable_root',None)
                if root and os.path.commonpath((os.path.realpath(root),os.path.realpath(host)))!=os.path.realpath(root):return None,30
            stat=os.stat(host)
        except OSError as error:return None,error.errno or 5
        return dict(path=path,access=access,device=stat.st_dev,inode=stat.st_ino),0

    def issue(self,kernel,access,path,pid=0,version=0):
        scope,error=self.visible(kernel,path,access)
        if error:return None,error
        if pid<0 or version<0:return None,22
        if pid and pid!=kernel.guest_pid and pid not in getattr(kernel,'other_task_paths',{}):return None,3
        if version and version!=1:return None,3
        scope.update(pid=pid,version=version,nonce=secrets.token_hex(16))
        data=json.dumps(scope,sort_keys=True,separators=(',',':')).encode()
        token=b'macrun-file-v1.'+base64.urlsafe_b64encode(data)+b'.'+hmac.digest(self.key,data,'sha256').hex().encode()
        if len(token)>=0x3ff0:return None,63
        return token,0

    def issue_generic(self,kernel,extension_class,pid=0,version=0):
        if not isinstance(extension_class,str) or not extension_class:return None,22
        if len(extension_class.encode())>127:return None,63
        if pid<0 or version<0:return None,22
        if pid and pid!=kernel.guest_pid and pid not in getattr(kernel,'other_task_paths',{}):return None,3
        if version and version!=1:return None,3
        scope=dict(kind='generic',extension_class=extension_class,pid=pid,version=version,nonce=secrets.token_hex(16))
        data=json.dumps(scope,sort_keys=True,separators=(',',':')).encode()
        token=b'macrun-generic-v1.'+base64.urlsafe_b64encode(data)+b'.'+hmac.digest(self.key,data,'sha256').hex().encode()
        return token,0

    def consume(self,kernel,token):
        if len(token)>0x3fef:return None,22
        try:
            prefix,encoded,signature=token.split(b'.')
            if prefix not in (b'macrun-file-v1',b'macrun-generic-v1'):return None,22
            data=base64.b64decode(encoded,altchars=b'-_',validate=True)
            if not hmac.compare_digest(signature,hmac.digest(self.key,data,'sha256').hex().encode()):return None,13
            scope=json.loads(data)
            generic=prefix==b'macrun-generic-v1'
            if generic:
                if set(scope)!={'kind','extension_class','pid','version','nonce'} or scope['kind']!='generic':return None,22
                if not isinstance(scope['extension_class'],str) or not scope['extension_class'] or len(scope['extension_class'].encode())>127:return None,22
            elif set(scope)!={'path','access','device','inode','pid','version','nonce'}:return None,22
            if type(scope['pid']) is not int or type(scope['version']) is not int:return None,22
            if scope['pid'] and scope['pid']!=kernel.guest_pid:return None,13
            # This virtual kernel emits pidversion 1 in its real audit tokens.
            if scope['version'] and scope['version']!=1:return None,13
            if not generic:
                visible,error=self.visible(kernel,scope['path'],scope['access'])
                if error:return None,error
                if visible['device']!=scope['device'] or visible['inode']!=scope['inode']:return None,2
        except (ValueError,TypeError,KeyError,UnicodeError):return None,22
        if len(self.handles)>=4096:return None,28
        self.serial+=1;self.handles[self.serial]=scope
        return self.serial,0

    def release(self,handle):
        if handle not in self.handles:return 22
        del self.handles[handle];return 0


def syscall(kernel,call,address,event):
    """27.2 libsystem_sandbox ABI, decoded at its original __mac_syscall calls."""
    if call not in (5,6,7):return None
    process=getattr(kernel,'process_support',None)
    owner=process if process is not None else kernel
    authority=getattr(owner,'file_extensions',None)
    if authority is None:authority=owner.file_extensions=FileExtensions()
    event['fileCapabilityModel']='authenticated emulator file view; Sandbox profiles remain unenforced'
    if call==5:
        access,kind,path,flags,output,pid,version=struct.unpack('<7Q',kernel.read(address,56))
        event.update(extensionKind=kind,extensionFlags=hex(flags))
        if kind not in (0,3):return 0,45
        access=kernel.c_string(access)
        event.update(extensionClass=access,recipientPid=pid,recipientVersion=version)
        if not kernel.writable_pointer(output,0x3ff0):return 0,14
        if kind==3:
            if flags&~0x30000:return 0,22
            event['genericCapabilityModel']='authenticated class and recipient; native service authorizes; Sandbox profiles remain unenforced'
            token,error=authority.issue_generic(kernel,access,pid if flags&0x10000 else 0,version if flags&0x20000 else 0)
        else:
            path=kernel.c_string(path);event['path']=path
            token,error=authority.issue(kernel,access,path,pid if flags&0x10000 else 0,version if flags&0x20000 else 0)
        if error:return 0,error
        kernel.machine.mem_write(output,token+b'\0');return 0,0
    if call==6:
        token,length,output=struct.unpack('<3Q',kernel.read(address,24))
        if not 1<=length<=0x3ff0 or not kernel.writable_pointer(output,8):return 0,22
        data=bytes(kernel.read(token,length))
        if not data.endswith(b'\0') or b'\0' in data[:-1]:return 0,22
        handle,error=authority.consume(kernel,data[:-1])
        if error:return 0,error
        kernel.machine.mem_write(output,struct.pack('<Q',handle));return 0,0
    handle,=struct.unpack('<Q',kernel.read(address,8))
    return 0,authority.release(handle)
