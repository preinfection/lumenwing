"""Read-only ordered saved-commit feed. No layer decoder or rasterizer here."""
import hashlib,json,os,re,struct,time
from collections import OrderedDict
from pathlib import Path
MAGIC=0x4d524341
MAX_BYTES=64*1024*1024
class CommitFeed:
    def __init__(self,source,root,context,width,height,max_commits=0,idle_seconds=0,relocate_portals=False,expected_epoch=0,portal_evidence=None,*,memory_packets=False):
        self.source=Path(source).resolve();self.root=Path(root).resolve();self.context=context
        # context 0: every window's context, in source order (a compositor of the whole display); otherwise only that one.
        self.wanted=(lambda c:True) if context==0 else (lambda c:c==context)
        self.width=width;self.height=height;self.max_commits=max_commits;self.idle_seconds=idle_seconds
        self.relocate_portals=relocate_portals
        self.portal_evidence=portal_evidence
        self.expected_epoch=expected_epoch;self.wait_reason=None
        self.index=0;self.sequence=0;self.acknowledged=0;self.inflight=None;self.last_change=time.monotonic();self.done=False
        self.memory_packets=memory_packets
        self.packet=None
        if not self.memory_packets:
            (self.root/'codex-live').mkdir(parents=True,exist_ok=True)
            # A previous DONE packet must not stop a new native process.
            (self.root/'codex-live/next.bin').unlink(missing_ok=True)
        self.events=[]
        self.bezel_anchors={}
        self.manifests={}
        self.staged_ns=None
        self.blobs=OrderedDict();self.blob_bytes=0;self.blob_limit=64*1024*1024
        self.blob_stats=dict(hits=0,misses=0,read_bytes=0,reused_bytes=0)
    def verified_blob(self,path,size,digest):
        """Reuse verified immutable bytes while the source file's identity is unchanged."""
        stamp=path.stat()
        signature=(stamp.st_dev,stamp.st_ino,stamp.st_size,stamp.st_mtime_ns,stamp.st_ctime_ns)
        key=(str(path),size,digest)
        saved=self.blobs.get(key)
        if saved is not None and saved[0]==signature:
            self.blobs.move_to_end(key);self.blob_stats['hits']+=1
            self.blob_stats['reused_bytes']+=size
            return saved[1]
        if saved is not None:self.blob_bytes-=len(self.blobs.pop(key)[1])
        with path.open('rb') as handle:
            before=os.fstat(handle.fileno())
            value=handle.read(size+1)
            after=os.fstat(handle.fileno())
        stable=lambda st:(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
        if len(value)!=size or hashlib.sha256(value).hexdigest()!=digest:
            raise ValueError(f'Capture manifest integrity mismatch: {path.name}')
        self.blob_stats['misses']+=1;self.blob_stats['read_bytes']+=len(value)
        # An atomic replacement or concurrent write never enters the cache.
        if size<=self.blob_limit and signature==stable(before)==stable(after)==stable(path.stat()):
            while self.blobs and (self.blob_bytes+size>self.blob_limit or len(self.blobs)>=4096):
                _,(_,previous)=self.blobs.popitem(last=False);self.blob_bytes-=len(previous)
            self.blobs[key]=(signature,value);self.blob_bytes+=size
        return value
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
            if self.expected_epoch and format and format.get('source_epoch')==self.expected_epoch:
                context=manifest.get('context')
                if type(context) is int and 0<context<=0xffffffff and not self.wanted(context):
                    # This live follower renders one context. Unrelated windows
                    # cannot stall its feed while their attachments are written.
                    return context,()
            if manifest.get('capture_skipped') and not self.wanted(manifest.get('context')):
                return manifest['context'],()  # lean capture: a context this companion does not render, kept only in order
            parts=manifest.get('parts',[])
            if not 1<=len(parts)<=128:raise ValueError(f'Invalid manifest descriptor count{index}')
            data=[];packet_bytes=0
            for part in parts:
                name=part['file'];kind={'port':0,'ool':1,'inline':2,'surface':3,'sync':4,'null':5,'context-client':6}.get(part['kind'])
                if kind is None or not isinstance(name,str) or Path(name).name!=name or '/' in name or '\\' in name:raise ValueError('Capture manifest path/kind is invalid')
                path=self.source/name
                if not path.is_file():return None
                expected_size=part['bytes']
                if type(expected_size) is not int or not 0<expected_size<=MAX_BYTES:
                    raise ValueError(f'Invalid capture attachment size: {name}')
                packet_bytes+=expected_size
                if packet_bytes>MAX_BYTES:raise ValueError('Capture manifest exceeds companion64MiB packet budget')
                value=self.verified_blob(path,expected_size,part['sha256'])
                if kind==6 and (len(value)!=4 or not struct.unpack('<I',value)[0]):
                    raise ValueError('Invalid context-client attachment')
                data.append((kind,value,name))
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
        if self.memory_packets:
            self.packet=data
        else:
            path=self.root/'codex-live/next.bin';temporary=path.with_suffix('.tmp');temporary.write_bytes(data);os.replace(temporary,path)
    def ready_successor(self):
        """A bounded lookahead, validating bytes without consuming any commit.

        A compositor may apply several already queued transactions before a
        draw. Missing bytes, the accepted-prefix boundary, or the commit limit
        must force drawing now; they must never strand an applied transaction.
        """
        if self.done or self.inflight is None:return False
        if self.max_commits and self.acknowledged+1>=self.max_commits:return False
        reason=self.wait_reason
        try:
            for index in range(self.index,self.index+32):
                record=self.descriptors(index)
                if record is None:return False
                if self.wanted(record[0]):return True
                self.manifests.pop(index,None)
            return False
        finally:self.wait_reason=reason
    def pump(self):
        if self.done or self.inflight:return
        while True:
            record=self.descriptors(self.index)
            if record is None:
                if self.idle_seconds and time.monotonic()-self.last_change>=self.idle_seconds:self.finish('idle limit')
                return
            context,parts=record;index=self.index;self.index+=1;self.last_change=time.monotonic()
            if not self.wanted(context):
                self.manifests.pop(index,None) # Disk is the history; don't retain skipped menu metadata forever.
                continue
            self.sequence+=1
            manifest=self.manifests.get(index,{})
            verified_parts=manifest.get('parts')
            offsets=[];external=[]
            if self.portal_evidence is not None:
                offsets,external=self.portal_evidence.offsets(index,parts,context,verified_parts)
            elif self.relocate_portals:
                from arm64_ca_relocation import portal_relocations
                offsets,external=portal_relocations(parts,context)
            # A guest pid that alone may host this context (command 34): no native process has it, so it only hid the
            # window (glass menus and alerts). Same length, so the portal offsets above still hold.
            from arm64_ca_relocation import clear_host_restrictions,center_clipped_bezel
            parts,centered=center_clipped_bezel(parts,manifest.get('window_mapping'),self.bezel_anchors)
            if centered is not None:
                verified_parts=None
                self.events.append(dict(action='center clipped bezel',index=index,context=context,offset=centered))
            if self.expected_epoch and self.expected_epoch == manifest.get('source_epoch'):
                from arm64_ca_relocation import relocate_reference_host
                parts,relocated=relocate_reference_host(parts,self.expected_epoch,os.getpid())
                if relocated:
                    verified_parts=None
                    self.events.append(dict(action='reference host relocated',index=index,context=context,offsets=relocated))
            parts,restrictions=clear_host_restrictions(parts)
            if restrictions:
                verified_parts=None  # the receipts' hashes are of the bytes sent
                self.events.append(dict(action='host restriction cleared',index=index,context=context,offsets=restrictions))
            packet=bytearray(struct.pack('<8I',MAGIC,2 if self.relocate_portals else 1,self.sequence,index,context,self.width,self.height,len(parts)))
            receipts=[]
            for ordinal,(kind,data,name) in enumerate(parts):
                packet.extend(struct.pack('<II',kind,len(data)))
                packet.extend(data)
                digest=verified_parts[ordinal]['sha256'] if verified_parts else hashlib.sha256(data).hexdigest()
                receipts.append(dict(kind=kind,file=name,bytes=len(data),sha256=digest))
            if self.relocate_portals:packet+=struct.pack('<I',len(offsets))+b''.join(struct.pack('<I',offset) for offset in offsets)
            self.inflight=dict(sequence=self.sequence,index=index,context=context,parts=receipts,packet_sha256=hashlib.sha256(packet).hexdigest(),staged_at=time.time(),
                               window_mapping=manifest.get('window_mapping'),portal_context_offsets=offsets,external_portal_contexts=external,
                               source_token=manifest.get('source_token'),source_executable=manifest.get('source_executable'),source_epoch=manifest.get('source_epoch'),
                               source_received_ns=manifest.get('source_received_ns'))
            self.write(packet);self.staged_ns=time.monotonic_ns()
            self.events.append(dict(action='staged',**self.inflight));return
    def ack(self,sequence):
        if self.inflight is None or sequence!=self.inflight['sequence']:raise ValueError('Native ACK does not match staged commit')
        self.events.append(dict(action='native-ack',ack_at=time.time(),**self.inflight));self.acknowledged+=1
        self.manifests.pop(self.inflight['index'],None);self.inflight=None;self.staged_ns=None
        self.packet=None
        if self.max_commits and self.acknowledged>=self.max_commits:self.finish('commit limit')
    def finish(self,reason):
        self.write(struct.pack('<8I',MAGIC,1,0,0,self.context,self.width,self.height,0));self.done=True
        self.events.append(dict(action='feed-ended',reason=reason,commits=self.acknowledged))
