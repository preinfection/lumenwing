"""Which Mac function a run is in: an opt-in, read-only report for live runs. Outside samples only show Uc.emu_start.

On with LUMENWING_PROGRESS=1 or a file <LUMENWING_LIVE_DIR>/progress-on, seen when the first report is due. At most once per INTERVAL, at a trap, where emu_start has returned for its own reasons (a guest spinning with no traps shows a stale report; it is never stopped for one),
arm64_runner calls report(), which writes <LUMENWING_LIVE_DIR>/progress.json whole: time, thread, pc, lr, up to FRAMES guest return addresses, the last WindowServer request and
the request count. It reads registers and mapped memory only: no guest write, no paging, no event recorded. A failure here never reaches the run; it is written to progress-error.txt.

Names come from each image's own LC_SYMTAB, the same table work/claude-1/cache-symbols.py reads: the nearest symbol at or below the address, among symbols in executable segments.
Nearest-below can be wrong in a stripped stretch, so every name carries its offset. An image's addresses are loaded when it first appears in a report (12 bytes a symbol) and its
strings are read one at a time, never held: the shared string table is about 1 GB (it ended r44). costMs and totalCostMs are measured, so the claim about cost can be checked.
"""
import array,bisect,json,os,struct,time

INTERVAL=5.0
FRAMES=8
MAX_NAMES=4096
CHUNK=8*1024*1024
ADDRESS=(1<<48)-1

def commands(header):
    """(symtab fields, __LINKEDIT (vmaddr, fileoff)) from a Mach-O header."""
    count=struct.unpack_from('<I',header,16)[0];offset=32;symtab=linkedit=None
    for _ in range(count):
        command,size=struct.unpack_from('<II',header,offset)
        if command==2:symtab=struct.unpack_from('<IIII',header,offset+8)
        elif command==0x19 and bytes(header[offset+8:offset+24]).rstrip(b'\0')==b'__LINKEDIT':
            vmaddr,_,fileoff=struct.unpack_from('<QQQ',header,offset+24);linkedit=(vmaddr,fileoff)
        offset+=size
    return symtab,linkedit

class Table:
    """One image's symbols in executable segments: sorted addresses and string offsets, nothing else held."""
    def __init__(self,image):
        self.image=image;self.addresses=array.array('Q');self.strings=array.array('I');self.string_start=None
        cache=getattr(image,'cache',None)
        header=bytes(cache.read(image.address,65536)) if cache is not None else bytes(image.data[:65536])
        symtab,linkedit=commands(header)
        if not symtab or not symtab[1]:return
        symoff,count,stroff,_=symtab
        if cache is not None:
            if not linkedit:return
            table=b''.join(bytes(cache.read(linkedit[0]+symoff-linkedit[1]+start,min(CHUNK,count*16-start))) for start in range(0,count*16,CHUNK))
            self.string_start=linkedit[0]+stroff-linkedit[1]
        else:
            table=bytes(image.data[symoff:symoff+count*16]);self.string_start=stroff
        slide=image.slide
        code=[(vm+slide,vm+slide+size) for vm,size,_,_,prot in image.segments if prot&4]
        rows=[]
        for strx,kind,_,_,value in struct.iter_unpack('<IBBHQ',table):
            if kind&0xe0 or kind&0x0e!=0x0e or not value:continue # Debug entries, and anything not defined in a section.
            value+=slide
            if any(low<=value<high for low,high in code):rows.append((value,strx))
        rows.sort()
        self.addresses.extend(row[0] for row in rows);self.strings.extend(row[1] for row in rows)
    def text(self,strx):
        cache=getattr(self.image,'cache',None);where=self.string_start+strx
        for size in (256,32):
            try:raw=bytes(cache.read(where,size)) if cache is not None else bytes(self.image.data[where:where+size]);break
            except ValueError:raw=b'' # Against the end of a mapping.
        return raw.split(b'\0',1)[0].decode('latin1')
    def name(self,address):
        index=bisect.bisect_right(self.addresses,address)-1
        if index<0:return None
        offset=address-self.addresses[index];text=self.text(self.strings[index])
        return f'{text}+{offset:#x}' if offset else text

class Symbols:
    def __init__(self,loader):
        self.loader=loader;self.count=-1;self.lows=[];self.ranges=[];self.tables={};self.names={}
    def refresh(self):
        images=self.loader.images
        if len(images)==self.count:return
        self.count=len(images)
        ranges=[]
        for image in images:
            for vm,size,_,_,prot in getattr(image,'segments',()):
                if prot&4:ranges.append((vm+image.slide,vm+image.slide+size,image))
        ranges.sort(key=lambda row:row[0])
        self.ranges=ranges;self.lows=[row[0] for row in ranges]
    def image(self,address):
        self.refresh()
        index=bisect.bisect_right(self.lows,address)-1
        if index>=0 and address<self.ranges[index][1]:return self.ranges[index][2]
    def name(self,address):
        """Dict with the address, its image path and its real name; image and name are absent when the address is in no loaded image."""
        known=self.names.get(address)
        if known is not None:return known
        entry=dict(address=hex(address))
        image=self.image(address)
        if image is not None:
            entry['image']=str(image.path).rsplit('/',1)[-1]
            table=self.tables.get(id(image))
            if table is None:table=self.tables[id(image)]=Table(image)
            name=table.name(address)
            if name:entry['name']=name
        if len(self.names)>=MAX_NAMES:self.names.clear()
        self.names[address]=entry
        return entry

class Reporter:
    def __init__(self,machine,bridge,live):
        self.machine=machine;self.folder=live.folder;self.kernel=live.kernel;self.result=live.result
        self.symbols=Symbols(bridge.loader) if bridge is not None and getattr(bridge,'loader',None) is not None else None
        self.last_request=None;self.total_ns=0;self.reports=0;self.seen_events=None;self.bridge=bridge
    def host_calls(self):
        """Running totals of the bridge's calls. Reports are only written at a stop, so pc is always at a host call: the totals show what is asked
        often, and together with cpuSeconds whether the process worked or waited between two reports."""
        bridge=getattr(self,'bridge',None);calls=dict(getattr(bridge,'quiet_counts',None) or {})
        walk=getattr(bridge,'objc_walk',None)
        if walk is not None:calls.update({'objc walks in guest code':walk.walks,'objc names not in the cache':walk.absent,'objc walks sent to the bridge':walk.fallbacks})
        return calls
    def remember(self,report):
        """LUMENWING_PROGRESS_HISTORY=1 or a file <LUMENWING_LIVE_DIR>/progress-history-on: every report is also kept, in progress-history.jsonl."""
        if os.environ.get('LUMENWING_PROGRESS_HISTORY')!='1' and not os.path.exists(os.path.join(self.folder,'progress-history-on')):return
        with open(os.path.join(self.folder,'progress-history.jsonl'),'a') as stream:stream.write(json.dumps(report)+'\n')
    def frames(self):
        from unicorn import UcError
        from unicorn.arm64_const import UC_ARM64_REG_FP
        found=[];fp=self.machine.reg_read(UC_ARM64_REG_FP)
        while len(found)<FRAMES and fp and not fp&15:
            try:parent,link=struct.unpack('<QQ',bytes(self.machine.mem_read(fp,16)))
            except UcError:break
            if link:found.append(link&ADDRESS)
            if parent<=fp or parent-fp>2*1024*1024:break
            fp=parent
        return found
    def request(self):
        """The newest WindowServer request id: the wrapper's own value on a run started with it, else the newest in the rolling trace, else the last one seen."""
        latest=self.result.get('lastWindowServerRequest')
        if latest is not None:return latest
        events=getattr(self.kernel,'events',())
        for event in reversed(events[-512:] if isinstance(events,list) else list(events)[-512:]):
            if event.get('kind')=='windowserver':self.last_request=event.get('id');break
        return self.last_request
    def write(self,report):
        temporary=os.path.join(self.folder,'progress.tmp')
        with open(temporary,'w') as stream:json.dump(report,stream)
        for attempt in range(5): # On /mnt/c a Windows reader can hold the file for a moment. A later report replaces a missed one.
            try:os.replace(temporary,os.path.join(self.folder,'progress.json'));return
            except PermissionError:time.sleep(0.02)
    def report(self):
        from unicorn.arm64_const import UC_ARM64_REG_LR,UC_ARM64_REG_PC
        started=time.monotonic_ns()
        named=self.symbols.name if self.symbols is not None else (lambda address:dict(address=hex(address)))
        thread=getattr(getattr(self.kernel,'current',None),'ident',None)
        counts=self.result.get('windowServerRequests') or []
        report=dict(time=time.strftime('%Y-%m-%dT%H:%M:%S%z'),epoch=round(time.time(),3),thread=thread,
                    pc=named(self.machine.reg_read(UC_ARM64_REG_PC)&ADDRESS),lr=named(self.machine.reg_read(UC_ARM64_REG_LR)&ADDRESS),
                    frames=[named(address) for address in self.frames()],
                    lastWindowServerRequest=self.request(),windowServerRequestCount=sum(row['count'] for row in counts),
                    monotonic=round(time.monotonic(),3),cpuSeconds=round(time.process_time(),3),hostCalls=self.host_calls())
        spent=time.monotonic_ns()-started
        self.reports+=1;self.total_ns+=spent
        report.update(reports=self.reports,costMs=round(spent/1e6,2),totalCostMs=round(self.total_ns/1e6,2),pid=os.getpid())
        self.write(report);self.remember(report)
        self.total_ns+=time.monotonic_ns()-started-spent

def enabled(folder):
    configured=os.environ.get('LUMENWING_PROGRESS','').lower()
    return configured not in ('','0','false','no','off') or os.path.exists(os.path.join(folder,'progress-on'))

def fail(folder,problem):
    try:
        with open(os.path.join(folder,'progress-error.txt'),'a') as stream:stream.write(f"{time.strftime('%H:%M:%S')} {type(problem).__name__}: {problem}\n")
    except OSError:pass
