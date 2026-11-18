"""Locate only self-context address fields; Apple's decoder still applies streams.

Portal layout was verified by Claude2 with actual CARenderShow: PortalLayer's
sourceContext follows its source-layer u64, then byte255. Decoder-relative
offsets exclude a header, so verify the full raw-byte neighbourhood: it must occur
exactly as many times as the decoder found such portals. Real Xcode, r58: one commit
after a real click holds two portals onto one source layer, so two real fields.
"""
import re,struct
from collections import Counter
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
        stream=parts[0][1];mark=struct.pack('<I',context)+b'\xff';offsets=[];at=stream.find(mark)
        if at<0:return [],[]
        while at>=0:
            if not portal_at(stream,at):raise
            offsets.append(at);at=stream.find(mark,at+1)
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
