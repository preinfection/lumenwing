"""Read-only ordered saved-commit feed. No layer decoder or rasterizer here."""
import hashlib,json,os,re,struct,time
from pathlib import Path
MAGIC=0x4d524341
MAX_BYTES=64*1024*1024
class CommitFeed:
    def __init__(self,source,root,context,width,height,max_commits=0,idle_seconds=0,relocate_portals=False,expected_epoch=0):
        self.source=Path(source).resolve();self.root=Path(root).resolve();self.context=context
        self.width=width;self.height=height;self.max_commits=max_commits;self.idle_seconds=idle_seconds
        self.relocate_portals=relocate_portals
        self.expected_epoch=expected_epoch;self.wait_reason=None
        self.index=0;self.sequence=0;self.acknowledged=0;self.inflight=None;self.last_change=time.monotonic();self.done=False
        (self.root/'codex-live').mkdir(parents=True,exist_ok=True)
        # Per-run transport state; a previous completed run's DONE packet must
        # not make a fresh native process exit before its first commit.
        (self.root/'codex-live/next.bin').unlink(missing_ok=True)
        self.events=[]
        self.manifests={}
    def descriptors(self,index):
        format_path=self.source/'capture-format.json';format=None;self.wait_reason=None
        # The source replaces this header at every commit, and on a Windows-backed folder a reader can see it missing for a moment (r58, real Xcode, at 1.5 commits a second).
        # Once a header has been seen, absence means wait: reading on without it would also skip its epoch and valid-count limits.
        try:format=json.loads(format_path.read_text())
        except FileNotFoundError:
            if getattr(self,'format_seen',False):
                self.wait_reason='capture header is being replaced';return None
        if format is not None:
            self.format_seen=True
            if format.get('version')!=1:raise ValueError('Unknown capture format')
            if self.expected_epoch and format.get('source_epoch') is not None and format['source_epoch']!=self.expected_epoch:
                self.wait_reason='waiting for actual source capture epoch';return None
            if format.get('valid_count') is not None and index>=format['valid_count']:
                self.wait_reason='waiting for next accepted source commit';return None
        manifest_path=self.source/f'{index}-commit.json'
        if manifest_path.is_file():
            manifest=json.loads(manifest_path.read_text())
            if manifest.get('version')!=1 or manifest.get('index')!=index or manifest.get('message') not in (40002,40003):raise ValueError(f'Invalid capture manifest{index}')
            parts=manifest.get('parts',[])
            if not 1<=len(parts)<=128:raise ValueError(f'Invalid manifest descriptor count{index}')
            data=[]
            for part in parts:
                name=part['file'];kind={'port':0,'ool':1,'inline':2,'surface':3,'sync':4}.get(part['kind'])
                if kind is None or not isinstance(name,str) or Path(name).name!=name or '/' in name or '\\' in name:raise ValueError('Capture manifest path/kind is invalid')
                path=self.source/name
                if not path.is_file():return None
                value=path.read_bytes()
                if not 0<len(value)<=MAX_BYTES or len(value)!=part['bytes'] or hashlib.sha256(value).hexdigest()!=part['sha256']:raise ValueError(f'Capture manifest integrity mismatch: {name}')
                data.append((kind,value,name))
                if sum(len(item[1]) for item in data)>64*1024*1024:raise ValueError('Capture manifest exceeds companion64MiB packet budget')
            stream=data[0][1];offset=8 if data[0][0]==2 and len(data)==1 else 4 # An inline stream with descriptors starts flags, id, as a block does (r53); with none, an extra zero word comes first.
            if len(stream)<offset+4 or struct.unpack_from('<I',stream,offset)[0]!=manifest['context']:raise ValueError('Capture manifest context differs from original stream')
            if data[0][0]!=(2 if manifest['message']==40002 else 1):raise ValueError('Capture manifest message differs from stream kind')
            self.manifests[index]=manifest
            return manifest['context'],data
        if format is not None:
            if index>=format['first_manifest_index']:return None # Atomic manifest, not legacy order file, is the ready marker.
        order_path=self.source/f'{index}-order.txt'
        if not order_path.is_file():return None
        order=order_path.read_text().split();files=[];ool=0
        if not order:files=[(2,self.source/f'{index}-inline.bin')]
        else:
            inline=self.source/f'{index}-inline.bin'
            if inline.is_file():files.append((2,inline)) # Complex40002: inline body plus port descriptors.
            for item in order:
                if item=='ool':files.append((1,self.source/f'{index}-block{ool}.bin'));ool+=1
                elif re.fullmatch(r'port:[0-9a-fA-F]+',item):files.append((0,self.source/f'{index}-{item[5:]}.bin'))
                else:raise ValueError(f'Unknown descriptor order item {item!r} at commit{index}')
        if not 1<=len(files)<=128:raise ValueError(f'Invalid descriptor count at commit{index}')
        data=[]
        for kind,path in files:
            if not path.is_file():return None # Writer saves order last; deduplicated missing bytes need a capture manifest, never guessed.
            value=path.read_bytes()
            if not 0<len(value)<=MAX_BYTES:raise ValueError(f'Commit attachment exceeds bounds: {path.name}')
            data.append((kind,value,path.name))
            if sum(len(part[1]) for part in data)>64*1024*1024:raise ValueError(f'Commit{index} exceeds companion64MiB packet budget')
        stream=data[0][1];offset=8 if data[0][0]==2 and len(data)==1 else 4 # An inline stream with descriptors starts flags, id, as a block does (r53); with none, an extra zero word comes first.
        if len(stream)<offset+4:raise ValueError(f'Truncated stream header at commit{index}')
        context=struct.unpack_from('<I',stream,offset)[0]
        if not context:raise ValueError(f'Zero source context at commit{index}')
        return context,data
    def write(self,data):
        path=self.root/'codex-live/next.bin';temporary=path.with_suffix('.tmp');temporary.write_bytes(data);os.replace(temporary,path)
    def pump(self):
        if self.done or self.inflight:return
        while True:
            record=self.descriptors(self.index)
            if record is None:
                if self.idle_seconds and time.monotonic()-self.last_change>=self.idle_seconds:self.finish('idle limit')
                return
            context,parts=record;index=self.index;self.index+=1;self.last_change=time.monotonic()
            if context!=self.context:
                self.manifests.pop(index,None) # Disk is the history; don't retain skipped menu metadata forever.
                continue
            self.sequence+=1
            offsets=[];external=[]
            if self.relocate_portals:
                from arm64_ca_relocation import portal_relocations
                offsets,external=portal_relocations(parts,context)
            packet=struct.pack('<8I',MAGIC,2 if self.relocate_portals else 1,self.sequence,index,context,self.width,self.height,len(parts))
            receipts=[]
            for kind,data,name in parts:
                packet+=struct.pack('<II',kind,len(data))+data
                receipts.append(dict(kind=kind,file=name,bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
            if self.relocate_portals:packet+=struct.pack('<I',len(offsets))+b''.join(struct.pack('<I',offset) for offset in offsets)
            self.inflight=dict(sequence=self.sequence,index=index,context=context,parts=receipts,packet_sha256=hashlib.sha256(packet).hexdigest(),staged_at=time.time(),
                               window_mapping=self.manifests.get(index,{}).get('window_mapping'),portal_context_offsets=offsets,external_portal_contexts=external,
                               source_token=self.manifests.get(index,{}).get('source_token'),source_executable=self.manifests.get(index,{}).get('source_executable'))
            self.inflight['source_epoch']=self.manifests.get(index,{}).get('source_epoch')
            self.write(packet);self.events.append(dict(action='staged',**self.inflight));return
    def ack(self,sequence):
        if self.inflight is None or sequence!=self.inflight['sequence']:raise ValueError('Native ACK does not match staged commit')
        self.events.append(dict(action='native-ack',ack_at=time.time(),**self.inflight));self.acknowledged+=1
        self.manifests.pop(self.inflight['index'],None);self.inflight=None
        if self.max_commits and self.acknowledged>=self.max_commits:self.finish('commit limit')
    def finish(self,reason):
        self.write(struct.pack('<8I',MAGIC,1,0,0,self.context,self.width,self.height,0));self.done=True
        self.events.append(dict(action='feed-ended',reason=reason,commits=self.acknowledged))
