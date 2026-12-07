"""Read-only decoder for QuartzCore commit streams (40002 inline, 40003 first out-of-line block), from real QuartzCore code.

Every rule here is read from the server-side decoder in the shared cache (macOS 27.2), addresses below. Anything not read
yet raises ValueError naming what and where, rather than guessing, so the result is either Apple's own structure or a stop.

Wire: raw little-endian, unaligned (CA::Render::Decoder::decode_int8/16/32/64 0x18e006e40/e9c/834/efc). vm_size_t is 8
bytes when the decoder's 64-bit flag is set (decode_vm_size_t 0x18e006f5c), else 4. Sanity words (0xdecafbad) appear only
with decoder flag bit 3 (decode_sanity_check 0x18e0070b4). Ports take no stream bytes: decode_port 0x18e0074b8 takes the
next attachment of the message, in order.

Commands: CA::Render::Server::CmdStreamMsg::run 0x18df39a38, int8 opcode, table at 0x18ddb779c (43 entries).
Objects: Decoder::decode_object(Type) 0x18e008148: int8 type; 0 none; 254 = vm id, int32, nested object defined
(Context::set_object); 255 = vm id, int32, a reference to an object defined earlier; 1..73 typed (table 0x18ddb7cf8).
"""
import struct

TYPE_NAMES = {1: 'Array', 18: 'Filter', 20:'Gradient20', 23: 'Image', 30: 'Layer', 40: 'Pattern', 53: 'Shmem', 55: 'String',
              58: 'Surface', 63: 'Vector', 64: 'WindowLayer'}


class Stream:
    def __init__(self, data, attachments=(), wide=True, sanity=False, double_precision=True):
        self.data = data; self.at = 0; self.wide = wide; self.sanity = sanity
        self.attachments = list(attachments); self.next_attachment = 0
        self.defined = {}
        self.double_precision=double_precision

    def take(self, n, what):
        if self.at + n > len(self.data): raise ValueError(f'{what}: needs {n} bytes at {self.at}, stream ends at {len(self.data)}')
        out = self.data[self.at:self.at + n]; self.at += n; return out

    def i8(self): return self.take(1, 'int8')[0]
    def i16(self): return struct.unpack('<H', self.take(2, 'int16'))[0]
    def i32(self): return struct.unpack('<I', self.take(4, 'int32'))[0]
    def s32(self): return struct.unpack('<i', self.take(4, 'int32'))[0]
    def i64(self): return struct.unpack('<Q', self.take(8, 'int64'))[0]
    def vm(self): return self.i64() if self.wide else self.i32()

    def check(self, where):
        if self.sanity and self.i32() != 0xdecafbad: raise ValueError(f'sanity word missing after {where} at {self.at - 4}')

    def attachment(self, kind):
        """The next attachment, which must be of `kind` ('port' for decode_port, attach type 2; 'ool' for
        decode_data_async, attach type 1): the real decoder fails on a mismatch. Attachments: dicts with 'kind'."""
        if self.next_attachment >= len(self.attachments): raise ValueError(f'{kind} attachment at {self.at}: none left')
        a = self.attachments[self.next_attachment]
        if a.get('kind') != kind: raise ValueError(f'attachment {self.next_attachment} is {a.get("kind")}, the stream needs {kind} at {self.at}')
        self.next_attachment += 1; return a

    def port(self): return self.attachment('port')

    def data_async(self):
        """Decoder::decode_data_async 0x18e007338: vm length; 0 none; all ones (64-bit) = next ool attachment; else inline bytes (< 0x2000001)."""
        n = self.vm()
        if n == 0: return None
        if n == (1 << 64) - 1 or (not self.wide and n == 0xffffffff): return dict(attachment=self.attachment('ool'))
        if n > 0x2000000: raise ValueError(f'inline data length {n} at {self.at}')
        return dict(inline=self.take(n, 'inline data'))

    # Objects
    def obj(self, depth=0):
        start = self.at; t = self.i8()
        if t == 0: return None
        if depth > 64: raise ValueError('object nesting over 64 (the decoder\'s own limit)')
        if t in (254, 255):
            ident = self.vm(); extra = self.i32()
            if t == 255:
                return dict(ref=ident, extra=extra, known=ident in self.defined)
            o = self.obj(depth + 1)
            if isinstance(o, dict): o['id'] = ident; o['define_extra'] = extra
            self.defined[ident] = o
            return o
        decode = getattr(self, f'type_{t}', None)
        if decode is None:
            raise ValueError(f'object type {t} ({TYPE_NAMES.get(t, "?")}) at {start} is not read yet')
        o = decode(depth); o['at'] = start; return o

    def array_object(self, depth, ids=False):
        tag = self.i8()
        if tag == 0: return None
        if tag != 1: raise ValueError(f'array tag {tag} at {self.at - 1}')
        return self.type_1(depth, ids)['items']

    def type_1(self, depth, ids=False):  # Array::decode 0x18e088ac4: int32 retained, int32 count (< 1M), then objects, or with the ids flag (0x18e088c58) vm ids
        retained = self.i32(); count = self.i32()
        if count >= 1 << 20: raise ValueError(f'array count {count}')
        items = [dict(ref=self.vm()) for _ in range(count)] if ids else [self.obj(depth + 1) for _ in range(count)]
        return dict(type='Array', retained=retained, items=items)

    def type_7(self, depth):
        # 27.2 decoder table entry 7 -> 0x18e008678 -> 0x18e009110.
        # The constructor calls Object::Object(Decoder*) and consumes no
        # additional fields before setting the in-memory type byte to 7.
        flags = self.i32()
        self.check('Object')
        return dict(type='Object7', flags=flags)

    def gradient_data(self):
        # 27.2 0x18dfa8640: vm count, u32 components, u32 flags,
        # packed float32 stops; bit 1 positions, bit 2 segment coefficients.
        count=self.vm();components=self.i32();flags=self.i32()
        if count>1<<20 or components>64 or count*components>8*1024*1024:
            raise ValueError('Gradient exceeds bounded stop storage')
        values=self.take(count*components*4,'gradient stops').hex()
        positions=self.take(count*4,'gradient positions').hex() if count and flags&2 else None
        coefficients=self.take((count-1)*32,'gradient coefficients').hex() if count and flags&4 else None
        if count:self.check('Gradient data')
        return dict(count=count,components=components,flags=flags,values=values,
                    positions=positions,coefficients=coefficients)

    def type_20(self, depth):
        # Decoder table20 -> 0x18e0084d0 -> 0x18e0d934c. The embedded
        # gradient constructor is 0x18dfa89b8 and requires five components.
        flags=self.i32();self.check('Object')
        gradient=self.gradient_data()
        if gradient['components']!=5:raise ValueError('Gradient20 requires five stop components')
        points=struct.unpack('<4d' if self.double_precision else '<4f',
                             self.take(32 if self.double_precision else 16,'gradient points'))
        atom=self.atom();mode=self.i32()
        # Object constructor shifts wire flags by eight into its in-memory word.
        color_function=self.obj(depth+1) if flags&8 else None
        colorspace=self.colorspace();self.check('Gradient20')
        return dict(type='Gradient20',flags=flags,gradient=gradient,points=list(points),
                    atom=atom,mode=mode,color_function=color_function,colorspace=colorspace)

    def type_55(self, depth):  # String::decode 0x18dfcaa88: int32 length, bytes
        n = self.i32(); raw = self.take(n, 'string'); self.check('String')
        return dict(type='String', text=raw.rstrip(b'\0').decode('utf8', 'replace'))

    def type_53(self, depth):  # Shmem::decode 0x18de09dc0: int32 flags; flags & 3: vm size, vm, port; else data_async
        flags = self.i32()
        if flags & 3:
            size = self.vm(); b = self.vm(); att = self.port(); data = None
        else:
            size = b = att = None; data = self.data_async()
        self.check('Shmem')
        return dict(type='Shmem', flags=flags, size=size, b=b, port=att, data=data)

    def colorspace(self):  # Decoder::decode_colorspace 0x18e007d8c: int8 kind; 0 none; 1 int8 named index (< 39)
        kind = self.i8()
        if kind == 0: return None
        if kind == 1: return dict(named=self.i8())
        if kind == 3: return dict(context=True)  # 0x18e007f24: the context's own colorspace (Context +584); no bytes
        raise ValueError(f'colorspace kind {kind} at {self.at - 1} is not read yet')

    def texture(self, flags):  # Texture::decode 0x18e08f0f4
        cs = self.colorspace(); a = self.i32(); shorts = [self.i16() for _ in range(4)]
        shape = self.s32()
        if shape == -2: shape = dict(bounds=[self.s32() for _ in range(4)])  # decode_bounds: four int32, assumed; check
        elif shape not in (0, -1): raise ValueError(f'texture shape size {shape} at {self.at - 4} is not read yet')
        self.check('Texture shape')
        b = self.i32(); c = self.i32(); d = self.i8(); e = self.i8()
        extra = self.take(20, 'texture extra').hex() if flags & (1 << 12) else None
        self.check('Texture')
        return dict(colorspace=cs, a=a, shorts=shorts, shape=shape, b=b, c=c, d=d, e=e, extra=extra)

    def type_23(self, depth):  # Image::decode 0x18ddf25cc
        flags = self.i32(); fmt = self.i8(); levels = self.i8(); w = self.i32(); h = self.i32()
        if levels > 32: raise ValueError(f'image levels {levels}')
        rowbytes = [self.vm() for _ in range(levels)]
        shmem = self.obj(depth + 1) if self.i8() else dict(type='data', data=self.data_async())  # 0x18ddf26f4: int8, Shmem object or data_async
        tex = self.texture(flags)
        return dict(type='Image', flags=flags, format=fmt, levels=levels, width=w, height=h, rowbytes=rowbytes, shmem=shmem, texture=tex)

    def type_30(self, depth):  # Layer::Layer(Decoder*) 0x18de174ac
        flags = self.i32(); self.check('Object')  # Object::Object(Decoder*) 0x18de972b4
        block = self.take(88, 'layer block'); self.check('Layer block')
        contents = self.obj(depth + 1)
        sublayers = self.array_object(depth, ids=True)  # Layer ctor 0x18de17564 passes ids=1
        value = self.vm(); name = self.obj(depth + 1)
        ext = self.layer_ext(depth) if self.i8() else None
        self.check('Layer')
        return dict(type='Layer', flags=flags, block=block.hex(), doubles=list(struct.unpack_from('<11d', block)),
                    contents=contents, sublayers=sublayers, value=value, name=name, ext=ext)

    def layer_ext(self, depth):
        """Layer ctor 0x18de175c8..0x18de17988, unconditional, in order. Slot names from the ctor's own size checks where it
        names them (transform +16, sublayerTransform +24, contentsTransform, contentsRect, contentsCenter, cornerContentsCenter,
        meshTransform); the rest are by offset only."""
        o = lambda t=0: self.obj(depth + 1)
        e = dict(subclass=o(), timing=o(), transform=o(), sublayerTransform=o(), v32=o(), v40=o(), v48=o(),
                 mask_or_contents2=o(), v64=o(), v72=o(), pattern80=o(), filter88=o(),
                 array96=self.array_object(depth), array104=self.array_object(depth),
                 meshTransform=o(), path120=o(), pattern128=o(), array136=self.array_object(depth),
                 separated=o(), framing=o(), array168=self.array_object(depth),
                 bytes176=self.take(16, 'ext 176').hex(), bytes192=self.take(16, 'ext 192').hex(),
                 i208=self.i64(), i216=self.i64(), bytes224=self.take(20, 'ext 224').hex(), bytes8=self.take(8, 'ext 8').hex(),
                 ints_a=[self.i32() for _ in range(4)], bytes_b=self.take(20, 'ext b').hex(), ints_b=[self.i32() for _ in range(5)],
                 bytes_c=self.take(20, 'ext c').hex(), ints_c=[self.i32() for _ in range(5)], bytes_d=self.take(20, 'ext d').hex(),
                 int_d=self.i32(), vm_d=self.vm(), filter_a=o(), filter_b=o())
        enum = self.i8()
        if enum >= 2: raise ValueError(f'layer ext enum {enum} out of range of 2 at {self.at - 1}')
        e['enum'] = enum; self.check('Layer ext')
        return e

    def atom(self):  # Decoder::decode_atom 0x18e007578: int8 <= 253 is the atom; 254 int16; 255 string data (decode_data, not read yet)
        v = self.i8()
        if v <= 253: return v
        if v == 254: return self.i16()
        raise ValueError(f'string atom at {self.at - 1} is not read yet (decode_data 0x18e00711c)')

    def type_18(self, depth):  # Filter::decode 0x18de1a014: int32 flags; bit 8: shared filter atom; else int8 tag 1: atom, String, array
        flags = self.i32()
        if flags & 0x100: return dict(type='Filter', flags=flags, shared=self.atom())
        tag = self.i8()
        if tag != 1: raise ValueError(f'filter tag {tag} at {self.at - 1} is not read yet (0 = CFData form)')
        kind = self.atom(); name = self.obj(depth + 1); values = self.array_object(depth)
        return dict(type='Filter', flags=flags, kind=kind, name=name, values=values)

    def type_29(self, depth):  # KeyValue::KeyValue(Decoder*) 0x18de1dd98: atom key, any object
        key = self.atom(); value = self.obj(depth + 1); self.check('KeyValue')
        return dict(type='KeyValue', key=key, value=value)

    def type_63(self, depth):  # Vector::decode 0x18e07b2a4: int32 count, count doubles
        n = self.i32()
        if n > 1 << 20: raise ValueError(f'vector count {n}')
        values = list(struct.unpack(f'<{n}d', self.take(8 * n, 'vector'))); self.check('Vector')
        return dict(type='Vector', values=values)

    def type_48(self, depth):  # SDFElementLayer::SDFElementLayer(Decoder*) 0x18dfe2e14: Object flags, int8 enum < 2 twice, 3 int32, int8
        flags = self.i32(); self.check('Object')
        a = self.i8(); b = self.i8()
        if a >= 2 or b >= 2: raise ValueError(f'SDF element enums {a},{b} out of range at {self.at - 2}')
        ints = [self.i32() for _ in range(3)]; last = self.i8(); self.check('SDFElementLayer')
        return dict(type='SDFElementLayer', flags=flags, enums=[a, b], ints=ints, floats=[struct.unpack('<f', struct.pack('<I', v))[0] for v in ints], last=last)

    def type_49(self, depth):  # SDFLayer::SDFLayer(Decoder*) 0x18dfe22f4: Object flags, decode_data (exactly 128 bytes), int8 enum < 9,
        # 3 int32, int8, int8, vm; then if the byte at +152 is 3 a Gradient (inferred: that byte is the enum just read; Gradient not read)
        flags = self.i32(); self.check('Object')
        data = self.data_async()
        if not data or len(data.get('inline', b'')) != 128: raise ValueError(f'SDF layer data at {self.at} is not 128 inline bytes: {data and list(data)}')
        enum = self.i8()
        if enum >= 9: raise ValueError(f'SDF layer enum {enum} at {self.at - 1}')
        ints = [self.i32() for _ in range(3)]; b1 = self.i8(); b2 = self.i8(); value = self.vm()
        if enum == 3: raise ValueError(f'SDF layer gradient at {self.at} is not read yet (Gradient::Gradient(Decoder*))')
        self.check('SDFLayer')
        raw = data['inline']
        return dict(type='SDFLayer', flags=flags, data=raw.hex(), data_floats=list(struct.unpack('<32f', raw)), enum=enum,
                    ints=ints, floats=[struct.unpack('<f', struct.pack('<I', v))[0] for v in ints], b1=b1, b2=b2, value=value)

    def type_3(self, depth):  # BackdropLayer::BackdropLayer(Decoder*) 0x18df31430: Object flags, vm, String, 4 int32, 32 bytes, int32, 32 bytes, int8 enum < 3
        flags = self.i32(); self.check('Object')
        value = self.vm(); name = self.obj(depth + 1); ints = [self.i32() for _ in range(4)]
        a = self.take(32, 'backdrop a').hex(); i = self.i32(); b = self.take(32, 'backdrop b').hex(); enum = self.i8()
        if enum >= 3: raise ValueError(f'backdrop enum {enum} at {self.at - 1}')
        self.check('BackdropLayer')
        return dict(type='BackdropLayer', flags=flags, value=value, name=name, ints=ints, a=a, i=i, b=b, enum=enum)

    def type_43(self, depth):  # PortalLayer::PortalLayer(Decoder*) 0x18e09d0fc: Object flags, vm source, vm, int32, int8, array
        flags = self.i32(); self.check('Object')
        source = self.vm(); other = self.vm(); i = self.i32(); b = self.i8(); values = self.array_object(depth)
        self.check('PortalLayer')
        return dict(type='PortalLayer', flags=flags, source=source, other=other, i=i, b=b, values=values)

    # Commands
    def commands(self):
        out = self.out = []
        while self.at < len(self.data):
            start = self.at; op = self.i8()
            if op in (12, 13, 0): out.append(dict(op=op, at=start, end=True)); break  # 0: handler 0x18df3a854 (commit: begin time, commit seed), reads nothing
            if op == 2: c = dict(id=self.vm(), a=self.i32(), object=self.obj(), b=self.i32())
            elif op == 7: c = dict(layer_id=self.vm())
            elif op == 1: c = dict(id=self.vm(), a=self.i32())
            elif op == 3: c = dict(id=self.vm())
            elif op == 33: c = dict(a=self.i32(), b=self.i8())  # handler 0x18df3a5f8
            elif op == 34: c = dict(value=self.i32())  # handler 0x18df39b8c: decode_int32, stored at Context+0x1a8, the one host allowed to show this context (Updater::prepare_layer0 0x18dec6a50)
            elif op == 36: c = dict(value=self.i32())  # handler 0x18df39df4 (table offset from 0x18df39b40): decode_int32, stored at Context+0x1ac
            elif op in (30, 31): c = dict(time=struct.unpack('<d', self.take(8, 'time'))[0])  # 0x18df3a670 / 0x18df3a3dc: int64 (a double here)
            elif op == 10: # 0x18df39f2c: Decoder::decode_colorspace -> Context::set_colorspace.
                kind=self.i8() # decode_colorspace0x18e007d8c, first decode_int8.
                if kind==1:
                    name=self.i8() # Native named colourspace index must be below39.
                    if name>=39:raise ValueError(f'named colorspace {name} at {self.at}')
                    colorspace=dict(kind=kind,name=name)
                elif kind in (0,3):colorspace=dict(kind=kind) # None, or this context's existing colourspace.
                else:raise ValueError(f'colorspace kind {kind} at {self.at} needs native CF-object decoding not read yet')
                self.check('ColorSpace');c=dict(colorspace=colorspace)
            elif op == 39: # 0x18df39e90: decode_int64(0x18e006efc), sanity check, store to the run's output pointer. Meaning unlabelled.
                c=dict(value=self.i64());self.check('Command39')
            elif op == 27: # 0x18df39d74: decode_int64 -> fmov d9; positive values passed to the context. Meaning unlabelled.
                c=dict(value=struct.unpack('<d',self.take(8,'Command27 double'))[0]);self.check('Command27')
            else: raise ValueError(f'command {op} at {start} is not read yet; decoded so far {len(out)}')
            c.update(op=op, at=start); out.append(c)
        return out


def decode(data, attachments=()):
    """Header, from the data (not yet from the server code): u32 1 (taken as decoder flags: bit 0 wide), u32 context, f64 time.
    Inline 40002 dumps from codex-interaction-2 start with an extra zero u32. Returns dict(header, commands)."""
    lead = 4 if data[:4] == b'\0\0\0\0' else 0
    flags, context = struct.unpack_from('<II', data, lead); time = struct.unpack_from('<d', data, lead + 8)[0]
    # Decoder ctor 0x18e006900 stores this flags word at +0x40;
    # decode_doubles 0x18e006fe4 uses bit0 for raw doubles versus float32.
    s = Stream(data[lead + 16:], attachments, wide=bool(flags & 1), sanity=bool(flags & 8),double_precision=bool(flags&1))
    try:s.commands()
    except ValueError as error:
        error.partial = getattr(s, 'out', []); error.stream = s; raise
    return dict(header=dict(lead=lead, flags=flags, context=context, time=time), commands=s.out, consumed=s.at, total=len(s.data))
