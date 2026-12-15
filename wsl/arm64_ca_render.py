"""A real pending inbox for asynchronous QuartzCore rendering submissions.

40002's sender uses MACH_SEND_MSG only (QuartzCore 0x18dd0dbb4..dbd0).
Receipt is not render completion. Keep exact bytes until decoded and rendered;
never acknowledge completion, create pixels, or advertise a GPU here.

A commit can carry shared memory entries: QuartzCore's real backing stores. Their bytes are read as they are at receipt and, with
LUMENWING_CA_CAPTURE_DIR set, or a file ca-capture-on in a live run's folder (then into its ca-commits/), saved for inspection, each distinct content once. Which layer each one belongs to is not decoded here yet.

40003 (r49, real Xcode, from -[NSApplication runModalForWindow:]) is the same one-way commit too large to go inline: chosen with 40002 in CA::Render::Encoder::send_message (0x18e006060..70). Its body is empty and
its bytes are out of line. Inferred from that: the first out-of-line block is the stream 40002 carries inline, and the others are attachments, kept whole and unread.

Nothing here ever drains the inbox, and a budget stop inside a Mach message ends the run. Measured on r56, real Xcode: every click drew five empty commits, one per context, so about ten clicks would have ended a run
waiting for its user. A capturing run already keeps each commit's exact bytes on disk, where the native companion reads them, so it holds no copy in memory and has the far larger MAX_CAPTURED_MESSAGES. No render
completion is synthesized in either case. A run that does not capture keeps the original budget: its memory copy is the only one.
"""
import hashlib,json,os,struct,time
from pathlib import Path

SURFACE_HEADER=24
def surface_record(surface,pixels):
    """The companion's kind 3 part. Six u32: width, height, bytes per row, pixel format, bytes per element, bytes that follow."""
    return struct.pack('<6I',surface.width,surface.height,surface.stride,surface.pixel_format,surface.bytes_per_element,len(pixels))+pixels


class Manager:
    MAX_BYTES=8*1024*1024
    MAX_MESSAGES=64
    MAX_CAPTURED_MESSAGES=200000 # About 12 KB of disk each.
    def __init__(self,kernel):
        self.kernel=kernel;self.pending=[];self.pending_bytes=0

    def capture_folder(self):
        folder=os.environ.get('LUMENWING_CA_CAPTURE_DIR')
        if folder:return folder
        live=os.environ.get('LUMENWING_LIVE_DIR')
        return os.path.join(live,'ca-commits') if live and os.path.exists(os.path.join(live,'ca-capture-on')) else None

    def save(self,label,data,digest):
        folder=self.capture_folder()
        if not folder:return None
        root=Path(folder);root.mkdir(parents=True,exist_ok=True)
        self.capture_epoch(root)
        paths=self.__dict__.setdefault('saved_paths',{});key=(str(root.resolve()),digest)
        if key in paths and (root/paths[key]).is_file():return paths[key]
        name=f'{len(self.pending)}-{label}.bin'
        self.atomic_capture(root/name,data)
        paths[key]=name;self.__dict__.setdefault('saved_digests',set()).add(digest)
        return name

    def capture_epoch(self,root):
        """A restored producer owns a shorter real prefix than stale future
        files left by its old host process. Publish the current valid boundary
        before any new bytes; never let a reader replay past that boundary."""
        root=Path(root);path=root/'capture-format.json';key=str(root.resolve());pid=os.getpid()
        epochs=self.__dict__.setdefault('capture_epochs',{})
        if epochs.get(key)!=pid or not path.exists():
            old=json.loads(path.read_text()) if path.exists() else {}
            header=dict(version=1,first_manifest_index=old.get('first_manifest_index',len(self.pending)),source_epoch=pid,valid_count=len(self.pending))
            self.atomic_capture(path,json.dumps(header).encode());epochs[key]=pid

    @staticmethod
    def atomic_capture(path,data):
        temporary=path.with_suffix(path.suffix+'.tmp');temporary.write_bytes(data)
        for attempt in range(25):
            try:os.replace(temporary,path);return
            except PermissionError:
                if attempt==24:raise
                time.sleep(.01)

    def capture_manifest(self,folder,context,message,body,block_files,memory,inline_file,received_ns,memory_updates=None,digests=None):
        """Exact saved descriptor references, including deduplicated bytes. A
        final atomic manifest is the commit-ready marker for a companion.
        Capturing does not acknowledge, render, or change a guest context."""
        parts=[]
        if message['id']==40002:
            parts.append(dict(kind='inline',file=inline_file,bytes=len(body),sha256=digests[0] if digests else hashlib.sha256(body).hexdigest()))
        block=0;entries=iter(memory)
        for descriptor in message['descriptors']:
            if descriptor.get('kind')=='ool':
                data=bytes(descriptor['data']);name=block_files[block];kind='ool'
                digest=digests[1][block] if digests else hashlib.sha256(data).hexdigest();block+=1
                parts.append(dict(kind=kind,file=name,bytes=len(data),sha256=digest))
            else:
                entry=next(entries)
                parts.append(dict(kind=entry.get('part','port'),file=entry['capture_file'],bytes=entry['bytes'],sha256=entry['sha256']))
        server=getattr(getattr(self.kernel,'launchd',None),'windowserver',None)
        match=next(((number,window) for number,window in (server.windows.items() if server else ()) if window.get('layer_context')==context['id']),None)
        mapping=None
        if match:
            number,window=match
            bounds=server.region_bounds(window.get('regions',{}).get('SetWindowShape',b''))
            mapping=dict(context=context['id'],window=number,ordered=bool(window.get('ordered')),
                         width=bounds[2] if bounds else None,height=bounds[3] if bounds else None,
                         proof='Actual WindowServer window.layer_context and SetWindowShape at commit receipt')
        from arm64_source_identity import source_token
        manifest=dict(version=1,index=len(self.pending),message=message['id'],context=context['id'],parts=parts,window_mapping=mapping,source_epoch=os.getpid(),source_received_ns=received_ns,
                      source_token=source_token(self.kernel),source_executable=str(getattr(self.kernel,'main_path','') or ''))
        if memory_updates:
            manifest['memory_updates']=memory_updates
        self.flush_stub_manifests(folder)
        self.atomic_capture(Path(folder)/f'{len(self.pending)}-commit.json',json.dumps(manifest,separators=(',',':')).encode())
        self.publish_valid_count(folder)

    def flush_stub_manifests(self,folder):
        held=self.__dict__.pop('held_stubs',None)
        if held:
            for index,data in held:self.atomic_capture(Path(folder)/f'{index}-commit.json',data)

    def publish_valid_count(self,folder):
        path=Path(folder)/'capture-format.json'
        if os.environ.get('LUMENWING_CA_LEAN_CAPTURE')=='1':  # this process owns the header: keep it instead of re-reading it
            header=self.__dict__.get('lean_header')
            if header is None or header.get('source_epoch')!=os.getpid():header=self.lean_header=json.loads(path.read_text())
        else:header=json.loads(path.read_text())
        header.update(source_epoch=os.getpid(),valid_count=len(self.pending)+1)
        self.atomic_capture(path,json.dumps(header).encode())

    def capture_stub_manifest(self,folder,context,message,received_ns):
        """Lean capture: the commit of a context the live renderer does not draw. Its index stays in order; no bytes are kept."""
        self.capture_epoch(Path(folder))
        manifest=dict(version=1,index=len(self.pending),message=message['id'],context=context['id'],parts=[],capture_skipped=True,
                      source_epoch=os.getpid(),source_received_ns=received_ns)
        data=json.dumps(manifest,separators=(',',':')).encode()
        if os.environ.get('LUMENWING_CA_DEFER_STUBS')=='1':  # written with the next drawn commit, which publishes the count
            self.__dict__.setdefault('held_stubs',[]).append((len(self.pending),data));return
        self.atomic_capture(Path(folder)/f'{len(self.pending)}-commit.json',data)
        self.publish_valid_count(folder)

    def shared_memory(self,descriptor,contexts=None):
        """One port descriptor of a commit: a shared memory entry or a real IOSurface. Anything else stops by name."""
        name=descriptor.get('name');obj=self.kernel.ports.get(name)
        if descriptor.get('kind')=='port' and obj and obj.get('kind')=='iosurface':return self.surface_part(name,obj)
        if descriptor.get('kind')=='port' and descriptor.get('disposition')==18 and obj and obj.get('receive'):return self.sync_part(name)
        if descriptor.get('kind')=='port' and name==0 and descriptor.get('disposition')==17:return self.null_part()
        if descriptor.get('kind')=='port' and descriptor.get('disposition')==17 and obj and obj.get('kind')=='guest':
            # A context's own client receive endpoint can itself be encoded in
            # a layer transaction. Match the real 40205 setup, never classify
            # arbitrary guest ports as memory or anonymous synchronization.
            matches=[c for c in (contexts or {}).values() if len(c.get('client_rights',()))==3 and c['client_rights'][1]==name]
            if len(matches)==1 and obj.get('receive'):
                return self.context_client_part(name,matches[0]['id'])
        if descriptor.get('kind')!='port' or not obj or 'shared_address' not in obj:
            raise ValueError(f'QuartzCore commit descriptor is not a shared memory entry: {str(descriptor)[:120]}, object kind {obj["kind"] if obj else None}')
        offset=obj.get('data_offset',0);address=obj['shared_address']+offset;size=obj['size']-offset
        data=bytes(self.kernel.read(address,size))
        info=dict(name=hex(name),address=hex(address),bytes=size,sha256=hashlib.sha256(data).hexdigest(),nonzero=size-data.count(0))
        captured=self.save(f'{name:x}',data,info['sha256'])
        if captured is not None:info['capture_file']=captured
        self.__dict__.setdefault('memory_bytes',{})[name]=data # For the live view only; dropped after this commit.
        if os.environ.get('LUMENWING_TRACK_SHARED_CA')=='1' and size>=4096:
            self.__dict__.setdefault('tracked_memory',{})[name]=(address,size,info['sha256'])
        return info

    def context_client_part(self,name,context):
        data=struct.pack('<I',context);digest=hashlib.sha256(data).hexdigest()
        info=dict(name=hex(name),bytes=4,sha256=digest,part='context-client',context=context)
        captured=self.save(f'context-client-{context}',data,digest)
        if captured is not None:info['capture_file']=captured
        self.__dict__.setdefault('memory_bytes',{})[name]=b''
        return info

    def changed_shared_memory(self):
        """Observe backing stores reused by later QuartzCore commits without a new port descriptor.

        The guest can mutate a mapped store after its first send. Keep exact snapshots
        with the real receipt; only capture when explicitly requested for profiling.
        """
        if os.environ.get('LUMENWING_TRACK_SHARED_CA')!='1':return []
        tracked=self.__dict__.get('tracked_memory',{})
        updates=[]
        for name,(address,size,previous) in tuple(tracked.items()):
            try:data=bytes(self.kernel.read(address,size))
            except (ValueError,MemoryError):
                tracked.pop(name,None)
                continue
            digest=hashlib.sha256(data).hexdigest()
            if digest==previous:continue
            captured=self.save(f'update-{name:x}',data,digest)
            tracked[name]=(address,size,digest)
            updates.append(dict(name=hex(name),address=hex(address),bytes=size,sha256=digest,file=captured))
        return updates

    def sync_part(self,name):
        """r72: a commit's send-once right, from real CA::Render::encode_sync_request, op 38. Read, real CA::Context::commit_transaction 0x18def4810: after the commit it does a blocking receive with no timeout on that port, for each one, for up to 92 bytes, and does not read what it gets. So the real server's reply is what lets it go on.
        Saved as a marker, because the companion makes its own right for its own real server. The reply here is sent when the commit is accepted, in enqueue, not when it is drawn: the renderer is another process. So real code may go on before the pixels exist."""
        data=b'\1'
        info=dict(name=hex(name),bytes=1,sha256=hashlib.sha256(data).hexdigest(),part='sync',nonzero=1)
        captured=self.save(f'sync-{name:x}',data,info['sha256']+name.to_bytes(8,'little').hex())
        if captured is not None:info['capture_file']=captured
        self.__dict__.setdefault('memory_bytes',{})[name]=b''
        return info

    def null_part(self):
        """2026-11-29, real Xcode after New Project: a commit port descriptor that names MACH_PORT_NULL (copy-send of no port). Legal Mach; the receiver
        gets no port in that slot. Saved as a one-byte marker so the companion sends a null port in the same position."""
        data=b'\0'
        info=dict(name='0x0',bytes=1,sha256=hashlib.sha256(data).hexdigest(),part='null',nonzero=0)
        captured=self.save('null-port',data,info['sha256'])
        if captured is not None:info['capture_file']=captured
        self.__dict__.setdefault('memory_bytes',{})[0]=b''
        return info

    def answer_sync(self,memory):
        """The real server's answer to each sync request of an accepted commit. Empty, as real code reads none of it."""
        from arm64_ipc import Message
        for entry in memory:
            if entry.get('part')!='sync':continue
            name=int(entry['name'],16);port=self.kernel.ports.get(name)
            if port is None or not port.get('receive'):continue # The waiter's port is gone: nothing to tell.
            port['transit_refs']=max(0,port.get('transit_refs',0)-1)
            self.kernel._enqueue(name,Message(0,name,0,0,0,b'',destination_type=18,sender_audit=bytes(32)))
            self.kernel.record(dict(kind='ca-render',action='sync reply',port=hex(name)))

    def surface_part(self,name,port):
        """r68: a commit's image can be a real IOSurface, sent by real CA::Render::copy_image for a real catalog image. Saved as its real shape and bytes at commit time, for the companion
        to make an IOSurface of its own: the two are separate processes. Later writes to the surface are not seen; for a surface that keeps changing, this would show the old pixels."""
        surface=self.kernel.iosurfaces.get(port['surface_id'])
        if surface is None:raise ValueError(f'QuartzCore commit names IOSurface {port["surface_id"]}, which does not exist')
        data=surface_record(surface,bytes(self.kernel.read(surface.address,surface.alloc_size)))
        info=dict(name=hex(name),surface=surface.id,address=hex(surface.address),bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),nonzero=surface.alloc_size-data[SURFACE_HEADER:].count(0),part='surface')
        captured=self.save(f'{name:x}',data,info['sha256'])
        if captured is not None:info['capture_file']=captured
        self.__dict__.setdefault('memory_bytes',{})[name]=data[SURFACE_HEADER:]
        return info

    def live_view(self,context,message,body):
        """Opt-in (LUMENWING_CA_VIEW_DIR): decode this commit by QuartzCore's own rules (arm64_ca_decode), keep the context's objects
        across commits, composite real rasters by the real layer tree (arm64_ca_composite) and publish a viewer frame. Read only:
        nothing here answers the guest or changes its state. A decode or composite stop is recorded, never raised."""
        folder=os.environ.get('LUMENWING_CA_VIEW_DIR')
        if not folder:return
        import json,arm64_ca_decode,arm64_ca_composite
        memory=self.__dict__.pop('memory_bytes',{})
        try:
            attachments=[]
            skip_stream_descriptor = message['id'] == 40003
            for d in message['descriptors']:
                if d.get('kind')=='ool':
                    if skip_stream_descriptor:
                        skip_stream_descriptor = False
                        continue
                    attachments.append(dict(kind='ool',data=bytes(d['data'])))
                else:attachments.append(dict(kind='port',data=memory[d.get('name')]))
            state=self.__dict__.setdefault('view_state',{}).setdefault(context['id'],dict(objects={},root=None,frames=0))
            result=arm64_ca_decode.decode(body,attachments)
            for c in result['commands']:
                if c['op']==7:state['root']=c['layer_id']
                elif c['op']==2 and c.get('object') is not None:state['objects'][c['id']]=c['object']
                elif c['op']==1:state['objects'].pop(c['id'],None)
            commands=[dict(op=7,layer_id=state['root'])]+[dict(op=2,id=i,object=o) for i,o in state['objects'].items()]
            frame,width,height,report=arm64_ca_composite.composite(dict(commands=commands),lambda a:a['data'],
                int(os.environ.get('LUMENWING_CA_VIEW_WIDTH','0')) or None,int(os.environ.get('LUMENWING_CA_VIEW_HEIGHT','0')) or None)
            state['frames']+=1;Path(folder).mkdir(parents=True,exist_ok=True)
            name=f"frame-ca-{context['id']}-{state['frames']}.bgra";(Path(folder)/name).write_bytes(frame) # The viewer reads only frame-*.bgra.
            server=getattr(getattr(self.kernel,'launchd',None),'windowserver',None) # The WindowServer window showing this context, so viewer clicks reach it.
            window=next((w for w,v in (server.windows.items() if server else ()) if v.get('layer_context')==context['id']),None)
            meta=dict(version=1,source='guest',kind='ca-commit-composite',surface_id=context['id'],window_id=window or context['id'],window_mapped=window is not None,sequence=state['frames'],width=width,height=height,
                      stride=width*4,pixel_format='BGRA',frame=name,note='Real rasters placed by the decoded real layer tree; not drawn: '
                      +', '.join(sorted(set(report['skipped']))))
            (Path(folder)/'current.tmp').write_text(json.dumps(meta));os.replace(Path(folder)/'current.tmp',Path(folder)/'current.json')
            self.kernel.record(dict(kind='ca-render',action='view',context=context['id'],frame=name,drawn=len(report['drawn']),skipped=sorted(set(report['skipped']))))
        except Exception as error: # Decoder or compositor limits: record and keep the guest running.
            self.kernel.record(dict(kind='ca-render',action='view-stopped',context=context['id'],error=str(error)[:300]))

    def enqueue(self,contexts,message):
        received_ns=time.monotonic_ns()
        if message['id'] not in (40002,40003) or message.get('remote'):
            raise ValueError('QuartzCore rendering inbox supports only one-way 40002 and 40003; no sync form or completion is implemented')
        blocks=[bytes(d['data']) for d in message['descriptors'] if d.get('kind')=='ool']
        # r53, real Xcode with Liquid Glass off: 40002 can also carry descriptors. Its stream is then still the inline body, and every out-of-line block is an attachment.
        if message['id']==40002 and not message['body']:raise ValueError('Empty QuartzCore inline commit')
        if message['id']==40003 and (message['body'] or not blocks):raise ValueError('Malformed QuartzCore out-of-line commit')
        context=next((c for c in contexts.values() if c['port']==message['local']),None)
        if context is None:raise ValueError('QuartzCore rendering submission addressed an unknown layer context')
        # Lean capture of a context the live renderer never draws: its shared memory and IOSurfaces are neither read,
        # hashed nor saved (whole window stores, every commit). Only its sync requests matter: they are answered below.
        lean_target=os.environ.get('LUMENWING_CA_CAPTURE_CONTEXT') if os.environ.get('LUMENWING_CA_LEAN_CAPTURE')=='1' else None
        undrawn=bool(lean_target and self.capture_folder() is not None and context['id']!=int(lean_target))
        if undrawn:
            memory=[]
            for d in message['descriptors']:
                if d.get('kind')=='ool':continue
                obj=self.kernel.ports.get(d.get('name'))
                if d.get('kind')=='port' and d.get('disposition')==18 and obj and obj.get('receive') and obj.get('kind')!='iosurface':
                    memory.append(self.sync_part(d['name']))
                else:memory.append(dict(name=hex(d.get('name') or 0),part='not-captured'))
            memory_updates=[]
        else:
            memory=[self.shared_memory(d,contexts) for d in message['descriptors'] if d.get('kind')!='ool']
            memory_updates=self.changed_shared_memory() if self.capture_folder() else []
        body=bytes(message['body']) if message['id']==40002 else blocks[0]
        if not body:raise ValueError('Empty QuartzCore rendering submission')
        attachments=blocks if message['id']==40002 else blocks[1:];held=len(body)+sum(map(len,attachments))
        captured=self.capture_folder() is not None
        if len(self.pending)>=(self.MAX_CAPTURED_MESSAGES if captured else self.MAX_MESSAGES) or not captured and self.pending_bytes+held>self.MAX_BYTES:
            raise ValueError('Pending QuartzCore render inbox reached its implementation budget; no render completion was synthesized')
        entry=dict(context=context['id'],sha256=hashlib.sha256(body).hexdigest(),status='pending decode/render',memory=memory,bytes=len(body))
        if captured:held=0
        else:entry.update(body=body,attachments=attachments)
        # Lean capture (opt-in): commits of contexts the live renderer never draws get a minimal manifest only, and the
        # capture skips its legacy order file and per-commit header re-read. The rendered context is captured in full.
        lean=os.environ.get('LUMENWING_CA_LEAN_CAPTURE')=='1'
        target=os.environ.get('LUMENWING_CA_CAPTURE_CONTEXT')
        skipped=bool(lean and captured and target and context['id']!=int(target))
        if skipped:block_files=[];inline_file=None
        else:
            block_digests=[hashlib.sha256(data).hexdigest() for data in blocks]  # computed once: the manifest reuses them
            block_files=[self.save(f'block{index}',data,block_digests[index]) for index,data in enumerate(blocks)]
            inline_file=self.save('inline',body,entry['sha256']) if message['id']==40002 else None
        folder=self.capture_folder()
        if folder: # Descriptor order, which the decoder's attachment list follows (decode_port / decode_data_async take them in order).
            if not lean:
                Path(folder).mkdir(parents=True,exist_ok=True)
                (Path(folder)/f'{len(self.pending)}-order.txt').write_text(' '.join('ool' if d.get('kind')=='ool' else f"port:{d.get('name',0):x}" for d in message['descriptors']))
            elif not self.__dict__.get('lean_folder_ready'):
                Path(folder).mkdir(parents=True,exist_ok=True);self.lean_folder_ready=True
            if skipped:self.capture_stub_manifest(folder,context,message,received_ns)
            else:self.capture_manifest(folder,context,message,body,block_files,memory,inline_file,received_ns,memory_updates,
                                       digests=(entry['sha256'],block_digests))
        self.live_view(context,message,body)
        self.pending.append(entry);self.pending_bytes+=held
        self.answer_sync(memory)
        self.kernel.record(dict(kind='ca-render',action='enqueue',context=context['id'],bytes=len(body),sha256=entry['sha256'],
                                status=entry['status'],pending=len(self.pending),memory=memory,attachments=[len(data) for data in attachments]))
        return None
