"""Source-backed BANK_CREATE voucher subset; transfer/persona modification stop.

XNU ipc/ipc_voucher.c, ipc/mach_kernelrpc.c, bank/bank.c, bank_types.h.
BANK_CREATE610 denotes BANK_DEFAULT_TASK_VALUE, not a fabricated bank account.
In particular BANK_PERSONA_TOKEN on this default task returns KERN_INVALID_OBJECT.
"""
import os,struct
from unicorn import UcError
NDR=bytes((0,0,0,0,1,0,0,0))
class Vouchers:
    def __init__(self,kernel):self.kernel=kernel;self.default_bank=None;self.activity_id=1
    def activity(self,args):
        # ipc_voucher.c ignores target, atomically reserves 1..16 IDs, then
        # copyout returns errno. OSAddAtomic64 returns the value before adding.
        target,count,out=args[:3];count&=0xffffffff
        if not 1<=count<=16:return 4
        value=self.activity_id;self.activity_id=(value+count)&0xffffffffffffffff
        if not self.kernel.writable_pointer(out,8):return 14
        self.kernel.machine.mem_write(out,struct.pack('<Q',value));return 0
    def create(self,args):
        k=self.kernel;host,recipes,size,out=args[:4];size&=0xffffffff
        if host!=k.HOST:return 0x10000003
        if size&0x80000000:return 4
        if size>5120:return -307 # MIG_ARRAY_TOO_LARGE, mach_kernelrpc.c.
        if not k.writable_pointer(out,4):return 14 # trap's copyout errno.
        if size==0:k.machine.mem_write(out,bytes(4));return 0
        try:blob=bytes(k.read(recipes,size))
        except (UcError,ValueError):return 10 # KERN_MEMORY_ERROR on copyin.
        if size!=16:raise ValueError('Voucher recipe arrays/content are not implemented')
        key,command,previous,content_size=struct.unpack('<4I',blob)
        if (key,command,previous,content_size)!=(3,610,0,0):
            raise ValueError(f'Voucher recipe key={key} command={command} previous={previous:#x} content={content_size} is not implemented')
        if self.default_bank in k.ports:k.send_right(self.default_bank)
        else:self.default_bank=k.new_port('voucher',bank='default_task')
        k.machine.mem_write(out,struct.pack('<I',self.default_bank));return 0
    def rpc(self,port,message,body):
        if port.get('bank')!='default_task':raise ValueError('Unknown voucher bank context')
        def error(code):return False,NDR+struct.pack('<i',code)
        if message==5403: # mach_voucher_attr_command, variable inline in/out bytes.
            if len(body)<24 or body[:8]!=NDR:raise ValueError('Malformed voucher attr-command request')
            key,command,count=struct.unpack_from('<III',body,8);cursor=20+((count+3)&~3)
            if len(body)!=cursor+4:raise ValueError('Malformed voucher command content size')
            capacity=struct.unpack_from('<I',body,cursor)[0]
            if key!=3 or count:raise ValueError('Voucher command for another key or nonempty input is not implemented')
            if command==1:data=struct.pack('<i',self.kernel.guest_pid)
            elif command==3:data=struct.pack('<I',0xffffffff) # no guest persona adopted.
            elif command==2:
                return error(3 if capacity<96 else 14) # NO_SPACE / INVALID_OBJECT for BANK_TASK, per bank.c.
            else:return error(4)
            if len(data)>capacity:return error(3)
            return False,NDR+struct.pack('<iI',0,len(data))+data
        if message==5400: # human-readable bank context content.
            if len(body)!=16:raise ValueError('Malformed voucher extract-content request')
            key,capacity=struct.unpack_from('<II',body,8)
            if key!=3:raise ValueError('Voucher extract-content for other attribute keys is not implemented')
            if capacity<500:return error(3) # bank_extract_content requires MACH_VOUCHER_BANK_CONTENT_SIZE.
            data=f' Bank Context for a pid {self.kernel.guest_pid}\n'.encode()+b'\0'
            return False,NDR+struct.pack('<iI',0,len(data))+data+bytes((-len(data))&3)
        raise ValueError(f'Voucher RPC {message} is not implemented; no attributes synthesized')
