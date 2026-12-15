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
    attachments=[dict(kind='port' if kind in (0,3,4,5,6) else 'ool',data=data) for kind,data,_ in parts[1:]] # Surface, sync, null and context-client parts are port descriptors too.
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
            if portal_at(stream,at):
                offsets.append(at)
            elif at>=21 and stream[at-21]!=43 and stream[at-16:at]==bytes(16):
                # A zero pair of IDs with no PortalLayer tag cannot be a
                # self-reference. Xcode's second workspace also contains
                # scalar words followed by ff matching this context ID.
                # Leave those bytes to QuartzCore. Reject ambiguous matches.
                pass
            else:raise
            at=next_mark(at+1)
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


def host_restrictions(stream, *, references=False):
    """Offsets of command 34's int32 among the stream's leading commands: Context+0x1a8, the one process allowed to host this
    context. Updater::prepare_layer0 (0x18dec6a50) compares it with the hosting client's and draws nothing on a mismatch; zero skips
    the check. AppKit sets it to its own (guest) pid for macOS 26 glass content windows, menus and alerts (live Xcode 2026-12-07:
    7291, Xcode's pid), so here, hosted by the native renderer, those windows were blank."""
    lead = 4 if stream[:4] == b'\0\0\0\0' else 0
    if len(stream) < lead + 16: return []
    flags = struct.unpack_from('<I', stream, lead)[0]
    if flags & 8: return []  # sanity words after each value: not read here
    sizes = {**_LEADING, 7: 8 if flags & 1 else 4}  # 7: the root layer's id (Decoder vm: an int64 when wide)
    if references:
        # Decoder op 1 carries a VM reference and int32, 3 a VM reference.
        # Alert contexts can put several before their root/owner commands.
        sizes.update({1: sizes[7] + 4, 3: sizes[7]})
    at = lead + 16; found = []
    while at < len(stream):
        op = stream[at]
        if op not in sizes: break
        if op == 34: found.append(at + 1)
        at += 1 + sizes[op]
    return found


def center_clipped_bezel(parts, mapping, anchors):
    """Keep a SwiftUI bezel's content centered during slow guest animations.

    The captured DVTBezelAlertContentView starts with its single anchor at
    the window origin. A short-lived alert can disappear before SwiftUI
    sends a centered frame. Only relocate that zero-sized container in the
    presentation copy. The original title, icon and filters remain native.
    """
    kind,data,name=parts[0]
    if kind!=2 or not mapping or not mapping.get('ordered'):return parts,None
    key=(mapping.get('context'),mapping.get('window'))
    w,h=mapping.get('width'),mapping.get('height')
    if not w or w!=h or w>1024:return parts,None
    marker=data.find(b'DVTBezelAlertContentView')
    if marker>=0:
        anchors.pop(key,None)
        # Hosting layer bounds followed by one child and its 64-bit id.
        pattern=struct.pack('<dd',w,h)+bytes.fromhex('00010100000001000000')
        pos=data.rfind(pattern,max(0,marker-180),marker)
        if pos<0 or b'NSHostingView' not in data[pos:marker]:return parts,None
        ident=data[pos+len(pattern):pos+len(pattern)+8]
        if len(ident)!=8 or not any(ident):return parts,None
        anchors[key]=(ident,w)
    if key not in anchors or anchors[key][1]!=w:return parts,None
    ident=anchors[key][0]
    # Require the observed container record and 6 doubles: position and
    # zero bounds. Other layer types and encodings pass through verbatim.
    at=data.find(ident)
    if at<0:return parts,None
    xy=at+57
    if xy+48>len(data) or data[xy-20:xy-8]!=bytes.fromhex('ff000101119f0f0000600280'):
        return parts,None
    if data[xy-8:xy] not in (bytes.fromhex('4080010512000000'),bytes.fromhex('7080010112000000')):
        return parts,None
    x,y,left,top,width,height=struct.unpack_from('<6d',data,xy)
    if any((left,top,width,height)) or x!=y or not 0<=x<w/2:return parts,None
    adjusted=data[:xy]+struct.pack('<dd',w/2,h/2)+data[xy+16:]
    return [(kind,adjusted,name),*parts[1:]],xy


def clear_host_restrictions(parts):
    """`parts` with every leading command 34 value set to 0 (anyone may host), and the offsets changed. A guest pid names no
    native process, so the restriction can only hide the window here."""
    kind, data, name = parts[0]
    offsets = [at for at in host_restrictions(data) if at + 4 <= len(data) and struct.unpack_from('<I', data, at)[0]]
    if not offsets: return parts, []
    patched = bytearray(data)
    for at in offsets: struct.pack_into('<I', patched, at, 0)
    return [(kind, bytes(patched), name)] + list(parts[1:]), offsets


def relocate_reference_host(parts, source_pid, renderer_pid):
    """Translate a verified self-host PID after reference commands in the presentation copy."""
    if not (0 < source_pid <= 0x7fffffff and 0 < renderer_pid <= 0x7fffffff) or source_pid == renderer_pid:
        return parts, []
    kind, data, name = parts[0]
    head = 4 if data[:4] == bytes(4) else 0
    # Keep the old path for ordinary contexts. Never scan arbitrary object bodies.
    if kind not in (1, 2) or len(data) <= head + 16 or data[head + 16] not in (1, 3):
        return parts, []
    offsets = [at for at in host_restrictions(data, references=True)
               if at + 4 <= len(data) and struct.unpack_from('<I', data, at)[0] == source_pid]
    if not offsets:
        return parts, []
    patched = bytearray(data)
    for at in offsets:
        struct.pack_into('<I', patched, at, renderer_pid)
    return [(kind, bytes(patched), name), *parts[1:]], offsets
