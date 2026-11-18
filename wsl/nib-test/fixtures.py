#!/usr/bin/env python3
"""Original small NIBArchive fixtures; no third-party assets redistributed."""
import struct
from pathlib import Path
out=Path('/root/macrun-tools/nib-fixtures'); out.mkdir(parents=True,exist_ok=True)
def var(n):
    b=bytearray()
    while n>127: b.append(n&127); n>>=7
    return bytes(b)+bytes([n|128])
keys=[b'integer',b'true',b'false',b'float',b'double',b'bytes',b'nil']
values=[bytes([0])+struct.pack('<b',-7),bytes([5]),bytes([4]),bytes([6])+struct.pack('<f',1.25),bytes([7])+struct.pack('<d',3.5),bytes([8])+var(3)+b'abc',bytes([9])]
obj=var(0)+var(0)+var(len(keys))
kt=b''.join(var(len(k))+k for k in keys)
vt=b''.join(var(i)+v for i,v in enumerate(values))
ct=var(9)+var(0)+b'NSObject\0'
parts=[obj,kt,vt,ct]; offset=50; h=[]
for count,part in zip([1,len(keys),len(values),1],parts): h += [count,offset]; offset+=len(part)
valid=b'NIBArchive'+struct.pack('<II',1,1000)+struct.pack('<8I',*h)+b''.join(parts)
(out/'valid.nib').write_bytes(valid)
for i in [0,10,49,50,len(valid)-1]: (out/f'truncated-{i}.nib').write_bytes(valid[:i])
for name,pos,value in [('zero-root',18,0),('huge-count',18,0xffffffff),('bad-offset',22,0xffffffff)]:
    b=bytearray(valid); struct.pack_into('<I',b,pos,value); (out/f'{name}.nib').write_bytes(b)
b=bytearray(valid); b[50:53]=b'\x80\x80\xff'; (out/'bad-values.nib').write_bytes(b)
# A shared array refers to itself and to a string: exercises object caching.
keys=[b'left',b'right',b'UINibEncoderEmptyKey',b'NS.bytes']
values=[var(0)+bytes([10])+struct.pack('<I',1),var(1)+bytes([10])+struct.pack('<I',1),var(2)+bytes([10])+struct.pack('<I',1),var(2)+bytes([10])+struct.pack('<I',2),var(3)+bytes([8])+var(5)+b'hello']
obj=b''.join(var(c)+var(first)+var(count) for c,first,count in [(0,0,2),(1,2,2),(2,4,1)])
kt=b''.join(var(len(k))+k for k in keys)
vt=b''.join(values)
ct=b''.join(var(len(n)+1)+var(0)+n+b'\0' for n in [b'NSObject',b'NSArray',b'NSString'])
parts=[obj,kt,vt,ct]; offset=50; h=[]
for count,part in zip([3,4,5,3],parts): h += [count,offset]; offset+=len(part)
(out/'graph.nib').write_bytes(b'NIBArchive'+struct.pack('<II',1,1000)+struct.pack('<8I',*h)+b''.join(parts))
