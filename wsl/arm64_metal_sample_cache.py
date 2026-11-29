"""Optional sampled-only buffer texture upload cache for the Metal probe.

Native buffer clones own the source storage independently of recyclable guest
tokens. Every bind compares actual host bytes; changed bytes are uploaded before
the draw. Non-sampled textures continue through the original linear path.
"""
import ctypes as c
import struct


class SampleCache:
    def __init__(self, device, clone, contents, length, texture_new, upload,
                 texture_release, buffer_release, limit=64*1024*1024):
        self.device,self.clone,self.contents,self.length=device,clone,contents,length
        self.new,self.upload=texture_new,upload
        self.drop_texture,self.drop_buffer=texture_release,buffer_release
        self.limit,self.allocated=limit,0
        self.entries={}
        self.stats=dict(created=0,uploads=0,unchanged_binds=0,compared_bytes=0,uploaded_bytes=0,disabled=0)
        self.compare=c.CDLL(None).memcmp
        self.compare.argtypes=[c.c_void_p,c.c_void_p,c.c_size_t]
        self.compare.restype=c.c_int

    def add(self, token, parent_token, parent, descriptor, offset, row, resource_identity):
        fields=struct.unpack('<10Q',descriptor)
        kind,pixel,width,height,depth,mips,samples,array,options,usage=fields
        count=row*height
        if (kind!=2 or pixel not in (1,70,80,115) or (depth,mips,samples,array)!=(1,1,1,1)
                or usage!=1 or not row or not count or offset+count>self.length(parent)
                or self.allocated+count>self.limit):return False
        owned=self.clone(parent)
        if not owned:raise RuntimeError('Cannot retain sampled texture source buffer')
        texture=None
        try:
            texture=self.new(self.device,c.create_string_buffer(descriptor))
            if not texture:raise RuntimeError('Cannot create sampled texture cache image')
            snapshot=c.create_string_buffer(count)
            self.entries[token]=dict(parent_token=parent_token,original_parent=parent,parent=owned,
                resource_identity=resource_identity,
                texture=texture,offset=offset,row=row,count=count,width=width,height=height,
                snapshot=snapshot,initialized=False)
            self.allocated+=count
            self.stats['created']+=1
        except BaseException:
            if texture:self.drop_texture(texture)
            self.drop_buffer(owned)
            raise
        return True

    def bind(self, token, resources, sync, mirror_source=lambda token:None):
        entry=self.entries.get(token)
        if entry is None:return None
        current=resources.get(entry['parent_token'])
        mirror=None
        if current is entry['resource_identity']:
            mirror=mirror_source(entry['parent_token'])
            if mirror is not None and entry['offset']+entry['count']>mirror[1]:mirror=None
            if mirror is None:sync(entry['parent_token'],entry['original_parent'])
        pointer=mirror[0] if mirror is not None else self.contents(entry['parent'])
        if not pointer:raise RuntimeError('Retained sampled buffer has no CPU mapping')
        source=pointer+entry['offset']
        count=entry['count']
        self.stats['compared_bytes']+=count
        if entry['initialized'] and self.compare(entry['snapshot'],source,count)==0:
            self.stats['unchanged_binds']+=1
            return entry['texture']
        if mirror is not None:
            sync(entry['parent_token'],entry['original_parent'],entry['offset'],count)
        if not self.upload(entry['texture'],0,0,0,entry['width'],entry['height'],1,0,0,
                           source,entry['row'],0):
            raise RuntimeError('Sampled texture cache upload failed')
        c.memmove(entry['snapshot'],source,count)
        entry['initialized']=True
        self.stats['uploads']+=1
        self.stats['uploaded_bytes']+=count
        return entry['texture']

    def remove(self,token):
        entry=self.entries.pop(token,None)
        if entry is None:return
        self.drop_texture(entry['texture'])
        self.drop_buffer(entry['parent'])
        self.allocated-=entry['count']

    def disable(self,token):
        if token in self.entries:
            self.stats['disabled']+=1
            self.remove(token)

    def disable_buffer(self,handle):
        for token,entry in tuple(self.entries.items()):
            if entry['original_parent']==handle:self.disable(token)

    def close(self):
        for token in tuple(self.entries):self.remove(token)
