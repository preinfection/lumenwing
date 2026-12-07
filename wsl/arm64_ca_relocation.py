"""Locate only self-context address fields; Apple's decoder still applies streams.

Portal layout was verified by Claude2 with actual CARenderShow: PortalLayer's
sourceContext follows its source-layer u64, then byte255. Decoder-relative
offsets exclude a header, so verify the full raw-byte neighbourhood: it must occur
exactly as many times as the decoder found such portals. Real Xcode, r58: one commit
after a real click holds two portals onto one source layer, so two real fields.
"""
import hashlib,json,re,struct
from collections import Counter
from pathlib import Path
def locate_context_fields(stream,source_layer,context,expected=1):
    pattern=struct.pack('<QI',source_layer,context)+b'\xff'
    found=[match.start()+8 for match in re.finditer(re.escape(pattern),stream)]
    if len(found)!=expected:raise ValueError(f'Portal context field for layer{source_layer:#x}: {len(found)} matches for {expected} decoded portals')
    return found

def locate_context_field(stream,source_layer,context):
    return locate_context_fields(stream,source_layer,context)[0]

def portal_at(stream,field):
    """True when a context field at this offset is inside a real PortalLayer: type byte 43, int32 flags, vm source, vm source layer, int32 context, int8 255 (PortalLayer::PortalLayer 0x18e09d0fc). The two ids of a run's layers share their high word, measured r73, so count bytes or text ending in the same five bytes do not pass."""
    start=field-21
    if start<0 or stream[start]!=43:return False
    flags,source,layer=struct.unpack_from('<IQQ',stream,start+1)
    return flags<0x10000 and source>>32==layer>>32 and source>>32!=0

def portal_relocations(parts,context):
    import arm64_ca_decode
    attachments=[dict(kind='port' if kind in (0,3,4) else 'ool',data=data) for kind,data,_ in parts[1:]] # Kinds 3 and 4, a real IOSurface and a sync request's right, are port descriptors in the stream too.
    try:decoded=arm64_ca_decode.decode(parts[0][1],attachments)
    except ValueError:
        # This decoder is partial; the real renderer reads every commit itself. r66, real Xcode with the real catalogs: object type 7 in its first commit, not read here. A portal's field is the context id, then byte 255.
        # Without those bytes no portal in this commit can name this context, so there is nothing to relocate. With them, stop: a missed relocation would draw wrongly and say nothing.
        # r73, real Xcode's workspace window: object type 7 before six real portals. So when those bytes are there, each must be a real PortalLayer by its exact layout, or stop.
        stream=parts[0][1];mark=struct.pack('<I',context)+b'\xff';offsets=[]
        # The stream's own header names its context too (after flags, at 4 when the message has descriptors, else at 8: as the feed and the
        # driver read it), and is no portal. Live Xcode 2026-12-06: a commit with a sync descriptor had byte 255 after it, which stopped the renderer.
        header=4 if len(parts)>1 or parts[0][0]!=2 else 8
        def next_mark(start):
            at=stream.find(mark,start)
            return stream.find(mark,at+1) if at==header else at
        at=next_mark(0)
        if at<0:return [],[]
        while at>=0:
            if not portal_at(stream,at):raise
            offsets.append(at);at=next_mark(at+1)
        return offsets,[]
    portals=[]
    def walk(value):
        if isinstance(value,dict):
            if value.get('type')=='PortalLayer':portals.append(value)
            for item in value.values():walk(item)
        elif isinstance(value,(list,tuple)):
            for item in value:walk(item)
    walk(decoded['commands']);offsets=[];external=[]
    own=Counter(portal['other'] for portal in portals if portal['i']==context)
    for source_layer,count in own.items():offsets.extend(locate_context_fields(parts[0][1],source_layer,context,count))
    for portal in portals:
        if portal['i'] not in (0,context):external.append(portal['i'])
    return sorted(set(offsets)),sorted(set(external))


class NativePortalEvidence:
    """Resolve opaque object streams using a completed exact native replay."""
    def __init__(self, directory, context):
        directory=Path(directory)
        status=json.loads((directory/'status.json').read_text())
        if (status.get('status')!='completed' or status.get('context')!=context
                or status.get('portal_context_relocation') is not False
                or status.get('frames')!=status.get('native_tree_dumps')):
            raise ValueError('Portal evidence requires completed exact replay with one native tree dump per frame')
        self.frames={}
        for sequence in range(1,status['frames']+1):
            receipt=json.loads((directory/f'frame-{sequence}-receipt.json').read_text())
            tree=(directory/f'native-tree-{sequence}.txt').read_text()
            if (receipt.get('sequence')!=sequence or receipt.get('source_context')!=context
                    or receipt.get('kind')!='native-quartzcore-companion'):
                raise ValueError(f'Native portal evidence has mismatched frame {sequence}')
            if receipt['source_commit'] in self.frames:
                raise ValueError('Native portal evidence repeats a source commit')
            pattern=r'\(portal-layer (0x[0-9a-f]+)\s*\(sourceLayer (0x[0-9a-f]+)\)\s*\(sourceContext (?:0x)?([0-9a-f]+)\)'
            # CARenderShow prints sourceContext in hex without a 0x prefix.
            portals=[(int(owner,16),int(source,16),int(target,16)) for owner,source,target in re.findall(pattern,tree)]
            if len(portals)!=tree.count('(portal-layer '):
                raise ValueError(f'Unrecognized PortalLayer tree format in evidence frame {sequence}')
            self.frames[receipt['source_commit']]=(receipt['inputs'],portals)

    def offsets(self, index, parts, context, manifest_parts):
        if index not in self.frames:
            return portal_relocations(parts,context)
        expected,portals=self.frames[index]
        if manifest_parts is None:
            actual=[(len(data),hashlib.sha256(data).hexdigest()) for _,data,_ in parts]
        else:  # CommitFeed already verified these hashes against the actual packet.
            actual=[(part['bytes'],part['sha256']) for part in manifest_parts]
        if actual!=[(part['bytes'],part['sha256']) for part in expected]:
            raise ValueError(f'Native portal evidence bytes differ at source commit {index}')
        stream=parts[0][1]; offsets=[]
        for owner,source,target in portals:
            if target!=context:continue
            # Both layer IDs came from the native tree. This also excludes
            # unrelated occurrences of the context's short 4-byte value.
            pattern=struct.pack('<QQI',owner,source,target)+b'\xff'
            matches=[m.start()+16 for m in re.finditer(re.escape(pattern),stream)]
            if len(matches)>1 or any(not portal_at(stream,at) for at in matches):
                raise ValueError(f'Ambiguous native PortalLayer match at source commit {index}')
            offsets.extend(matches)  # Zero is normal for a portal kept from an earlier commit.
        return sorted(set(offsets)),sorted({target for _,_,target in portals if target not in (0,context)})


# The leading context-level commands of a commit stream, by byte length after the opcode (CA::Render::Server::CmdStreamMsg::run,
# 27.2 cache; the table's entries are offsets from 0x18df39b40): 30/31 a time (8), 27/39 an int64 (8), 33 int32+int8, 34/36 an int32.
_LEADING = {30: 8, 31: 8, 27: 8, 39: 8, 33: 5, 34: 4, 36: 4}


def host_restrictions(stream):
    """Offsets of command 34's int32 among the stream's leading commands: Context+0x1a8, the one process allowed to host this
    context. Updater::prepare_layer0 (0x18dec6a50) compares it with the hosting client's and draws nothing on a mismatch; zero skips
    the check. AppKit sets it to its own (guest) pid for macOS 26 glass content windows, menus and alerts (live Xcode 2026-12-07:
    7291, Xcode's pid), so here, hosted by the native renderer, those windows were blank."""
    lead = 4 if stream[:4] == b'\0\0\0\0' else 0
    if len(stream) < lead + 16: return []
    flags = struct.unpack_from('<I', stream, lead)[0]
    if flags & 8: return []  # sanity words after each value: not read here
    sizes = {**_LEADING, 7: 8 if flags & 1 else 4}  # 7: the root layer's id (Decoder vm: an int64 when wide)
    at = lead + 16; found = []
    while at < len(stream):
        op = stream[at]
        if op not in sizes: break
        if op == 34: found.append(at + 1)
        at += 1 + sizes[op]
    return found


def clear_host_restrictions(parts):
    """`parts` with every leading command 34 value set to 0 (anyone may host), and the offsets changed. A guest pid names no
    native process, so the restriction can only hide the window here."""
    kind, data, name = parts[0]
    offsets = [at for at in host_restrictions(data) if at + 4 <= len(data) and struct.unpack_from('<I', data, at)[0]]
    if not offsets: return parts, []
    patched = bytearray(data)
    for at in offsets: struct.pack_into('<I', patched, at, 0)
    return [(kind, bytes(patched), name)] + list(parts[1:]), offsets
