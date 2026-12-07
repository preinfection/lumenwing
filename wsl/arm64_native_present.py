"""Verified metadata for GPU pixels retained by the native Windows presenter."""
import hashlib
from dataclasses import dataclass

IDENTITY=('sequence','presentation_sequence','width','height','stride','source_epoch','source_token','window_id','source_commit')

def validate_metadata(meta,*,allow_test=False):
    test=meta.get('source')=='synthetic' and allow_test
    if not test and (meta.get('source')!='guest' or meta.get('source_epoch_verified') is not True):
        raise ValueError('Native presentation requires a verified guest frame')
    for name in ('sequence','presentation_sequence','width','height','stride','source_epoch','window_id'):
        if type(meta.get(name)) is not int or meta[name]<=0:raise ValueError('Invalid native presentation identity')
    if type(meta.get('source_commit')) is not int or meta['source_commit']<0:raise ValueError('Invalid native source commit')
    if meta['width']>4096 or meta['height']>4096 or meta['stride']!=meta['width']*4:raise ValueError('Invalid native presentation extent')
    token=meta.get('source_token')
    if not isinstance(token,str) or not token.startswith(str(meta['source_epoch'])+':') or len(token)>256:
        raise ValueError('Invalid native source token')
    if meta.get('flip_y') is not True:raise ValueError('Native Metal presentation requires its explicit row transform')
    if 'window_tiles' in meta:
        tiles=meta['window_tiles']
        if meta['window_id']!=0x7fffffff or not isinstance(tiles,list) or len(tiles)>63:
            raise ValueError('Invalid native window atlas')
        seen=set()
        for tile in tiles:
            if not isinstance(tile,dict) or any(type(tile.get(key)) is not int for key in ('window','x','y','width','height')):
                raise ValueError('Invalid native window tile')
            ident,x,y,w,h=(tile[key] for key in ('window','x','y','width','height'))
            if not (0<ident<0x7fffffff and ident not in seen and x>=0 and y>=0 and
                    0<w<=meta['width']-x and 0<h<=meta['height']-y):
                raise ValueError('Native window tile outside its render target or duplicate ID')
            seen.add(ident)
    return meta['stride']*meta['height']

@dataclass(frozen=True)
class NativeFrame:
    metadata:dict
    sha256:str
    nonzero:int
    alpha_nonzero:int
    rgb_nonzero_bytes:int
    presenter_pid:int
    sampled_pixels_verified:bool
    input_enabled:bool

    def __len__(self):return self.metadata['stride']*self.metadata['height']

    @classmethod
    def verified_reply(cls,expected,reply,blobs):
        size=validate_metadata(expected)
        if not isinstance(reply,dict) or reply.get('kind')!='windows-owned-native-gpu-frame':raise ValueError('Missing actual native GPU frame proof')
        if any(reply.get(name)!=expected[name] for name in IDENTITY):raise ValueError('Native GPU frame identity changed')
        digest=reply.get('sha256')
        if not isinstance(digest,str) or len(digest)!=64 or any(ch not in '0123456789abcdef' for ch in digest):raise ValueError('Invalid native frame digest')
        if type(reply.get('presenter_pid')) is not int or reply['presenter_pid']<=0:raise ValueError('Invalid native presenter process')
        if type(reply.get('input_enabled')) is not bool:raise ValueError('Invalid native input state')
        counts=[reply.get(name) for name in ('nonzero','alpha_nonzero','rgb_nonzero_bytes')]
        if any(type(value) is not int or value<0 for value in counts):raise ValueError('Invalid native frame counts')
        nonzero,alpha,rgb=counts
        if alpha>size//4 or rgb>size*3//4 or nonzero!=alpha+rgb:raise ValueError('Native frame counts exceed actual extent')
        sampled=False
        if 'sample_blob' in reply:
            index=reply['sample_blob']
            if type(index) is not int or not 0<=index<len(blobs):raise ValueError('Invalid native frame sample')
            sample=blobs[index]
            if len(sample)!=size or hashlib.sha256(sample).hexdigest()!=digest:raise ValueError('Native frame sample differs from its proof')
            sampled=True
        return cls(dict(expected),digest,nonzero,alpha,rgb,reply['presenter_pid'],sampled,reply['input_enabled'])
