#!/usr/bin/env python3
"""Streaming XAR/pbzx/newc extractor for large Xcode .xip archives.
Uses bounded chunks, retains framework symlinks/hardlinks, and checks the XAR
Content checksum. This does not verify Apple's signing certificate chain.
"""
import argparse, hashlib, json, lzma, os, stat, struct, sys, time, zlib
from pathlib import Path
from xml.etree import ElementTree

MAX_CHUNK=64*1024*1024

def exact(file,n):
    data=file.read(n)
    if len(data)!=n: raise ValueError('Truncated archive')
    return data

class PBZX:
    def __init__(self,file,offset,size,checksum,allow_gzip=False):
        self.file=file; self.left=size; self.total=size; self.checksum=checksum; self.allow_gzip=allow_gzip
        self.hash=hashlib.sha1(); self.file.seek(offset); self.last_progress=0
    def read(self,n):
        if n>self.left: raise ValueError('pbzx chunk exceeds Content bounds')
        data=exact(self.file,n); self.left-=n; self.hash.update(data); return data
    def chunks(self):
        magic=self.read(4)
        if self.allow_gzip and magic[:2]==b'\x1f\x8b': yield from self.gzip_chunks(magic)
        elif magic==b'pbzx': yield from self.pbzx_chunks()
        else: raise ValueError('Content is not pbzx')
        if self.checksum and self.hash.hexdigest().lower()!=self.checksum.lower():
            raise ValueError('XAR Content SHA-1 mismatch')
    def gzip_chunks(self,pending):
        # Some component packages carry a gzip cpio Payload rather than pbzx.
        decoder=zlib.decompressobj(16+zlib.MAX_WBITS)
        while not decoder.eof:
            if not pending:
                if not self.left:
                    data=decoder.flush()
                    if data: yield data
                    if not decoder.eof: raise ValueError('Truncated gzip Payload')
                    break
                pending=self.read(min(self.left,1024*1024))
            data=decoder.decompress(pending,MAX_CHUNK); pending=decoder.unconsumed_tail
            if data: yield data
        if decoder.unused_data or self.left: raise ValueError('Trailing data after gzip Payload')
    def pbzx_chunks(self):
        self.read(8)
        while self.left:
            if self.left<16: raise ValueError('Truncated pbzx chunk header')
            flags,length=struct.unpack('>QQ',self.read(16))
            if length>MAX_CHUNK: raise ValueError('pbzx chunk exceeds bounded memory limit')
            data=self.read(length)
            if data.startswith(b'\xfd7zXZ\x00'):
                decoder=lzma.LZMADecompressor()
                decoded=decoder.decompress(data,max_length=MAX_CHUNK+1)
                if len(decoded)>MAX_CHUNK or not decoder.eof or decoder.unused_data:
                    raise ValueError('Invalid or oversized pbzx XZ chunk')
                data=decoded
            now=time.monotonic()
            if now-self.last_progress>3:
                print(f'pbzx {100*(self.total-self.left)/self.total:.1f}%',flush=True); self.last_progress=now
            yield data

class ChunkReader:
    def __init__(self,chunks): self.chunks=iter(chunks); self.buffer=b''; self.offset=0
    def read(self,n):
        parts=[]
        for part in self.take(n): parts.append(part)
        return b''.join(parts)
    def take(self,n):
        while n:
            if self.offset==len(self.buffer):
                self.buffer=next(self.chunks,b''); self.offset=0
                if not self.buffer: raise ValueError('Truncated cpio stream')
            count=min(n,len(self.buffer)-self.offset)
            part=self.buffer[self.offset:self.offset+count]; self.offset+=count; n-=count
            yield part
    def finish(self):
        for unused in self.chunks: pass

def xar_content(file,entry_name='Content'):
    header=exact(file,28)
    magic,size,version,compressed,uncompressed,algorithm=struct.unpack('>IHHQQI',header)
    if magic!=0x78617221 or size<28 or compressed>16*1024*1024 or uncompressed>64*1024*1024:
        raise ValueError('Invalid XAR header')
    file.seek(size); decoder=zlib.decompressobj()
    xml=decoder.decompress(exact(file,compressed),64*1024*1024+1)
    if len(xml)!=uncompressed or not decoder.eof: raise ValueError('Invalid XAR table')
    tree=ElementTree.fromstring(xml)
    for entry in tree.findall('.//file'):
        if entry.findtext('name')!=entry_name: continue
        data=entry.find('data')
        if data is None: break
        encoding=data.find('encoding')
        if encoding is not None and encoding.get('style') not in (None,'application/octet-stream'):
            raise ValueError('Unsupported XAR Content encoding')
        offset=int(data.findtext('offset')); length=int(data.findtext('length'))
        checksum=data.find('archived-checksum')
        if offset<0 or length<12: raise ValueError('Invalid XAR Content range')
        expected=checksum.text if checksum is not None and checksum.get('style')=='sha1' else None
        return size+compressed+offset,length,expected
    raise ValueError('No XAR Content entry')

def safe_path(root,name):
    if name in ('.','./'): return root
    if '\x00' in name or name.startswith('/') or '..' in Path(name).parts:
        raise ValueError('Archive path escapes destination')
    target=root/name
    if not target.parent.resolve().is_relative_to(root):
        raise ValueError('Archive path traverses an escaping symlink')
    return target

def unpack(source,destination,entry_name='Content'):
    source=Path(source).resolve(); destination=Path(destination).resolve()
    if destination.exists(): raise ValueError('Destination already exists; select a fresh extraction directory')
    destination.mkdir(parents=True)
    count=0; hardlinks={}; hardlink_placeholders=0; started=time.monotonic()
    with source.open('rb') as file:
        offset,length,checksum=xar_content(file,entry_name)
        if offset+length>os.fstat(file.fileno()).st_size: raise ValueError('Content exceeds archive length')
        payload=PBZX(file,offset,length,checksum,allow_gzip=entry_name=='Payload'); reader=ChunkReader(payload.chunks())
        while True:
            magic=reader.read(6)
            if magic==b'070707':
                header=magic+reader.read(70)
                widths=[6,6,6,6,6,6,6,11,6,11]
                fields=[]; position=6
                for width in widths:
                    fields.append(int(header[position:position+width],8)); position+=width
                dev,ino,mode,uid,gid,nlink,rdev,mtime,namesize,size=fields
                devmajor,devminor=dev>>8,dev&255
                alignment=1; check=0
            elif magic in (b'070701',b'070702'):
                header=magic+reader.read(104)
                fields=[int(header[6+i*8:14+i*8],16) for i in range(13)]
                ino,mode,uid,gid,nlink,mtime,size,devmajor,devminor,rmajor,rminor,namesize,check=fields
                alignment=4
            else:
                raise ValueError('Unsupported cpio header')
            if namesize<1 or namesize>1024*1024: raise ValueError('Invalid cpio name length')
            namebytes=reader.read(namesize)
            if namebytes[-1:]!=b'\0': raise ValueError('Unterminated cpio path')
            name=namebytes[:-1].decode('utf8','surrogateescape')
            reader.read((-(len(header)+namesize))%alignment)
            if name=='TRAILER!!!':
                if size: raise ValueError('Invalid cpio trailer')
                if any(group['expected'] and group['digest'] is None for group in hardlinks.values()):
                    raise ValueError('Hardlink placeholder has no real data carrier')
                reader.finish(); break
            target=safe_path(destination,name)
            target.parent.mkdir(parents=True,exist_ok=True)
            data_sum=0
            if stat.S_ISDIR(mode):
                if size: raise ValueError('Unexpected directory payload')
                target.mkdir(exist_ok=True)
            elif stat.S_ISLNK(mode):
                if size>1024*1024: raise ValueError('Oversized symlink')
                data=reader.read(size); data_sum=sum(data)&0xffffffff
                if target.exists() or target.is_symlink(): raise ValueError('Duplicate symlink path')
                os.symlink(data.decode('utf8','surrogateescape'),target)
            elif stat.S_ISREG(mode):
                if target.exists() or target.is_symlink(): raise ValueError('Duplicate regular-file path')
                key=(devmajor,devminor,ino)
                group=hardlinks.get(key) if nlink>1 else None
                if group:
                    if group['nlink']!=nlink: raise ValueError('Inconsistent archive hardlink count')
                    os.link(group['path'],target)
                else:
                    target.touch()
                    if nlink>1:
                        group=dict(path=target,nlink=nlink,seen=0,digest=None,expected=0)
                        hardlinks[key]=group
                head=reader.read(min(size,64))
                # Xcode's sorted/deduplicated cpio stores full-size NULLcanary
                # payloads for hardlinks. Consume and validate these placeholders;
                # never write them through an already populated hardlinked inode.
                canary=group is not None and head.startswith(b'NULLcanary') and not head[10:].strip(b'\0')
                digest=hashlib.sha256() if group is not None and size and not canary else None
                output=target.open('wb') if not canary and (group is None or (size and group['digest'] is None)) else None
                try:
                    if output is not None: output.write(head)
                    if digest is not None: digest.update(head)
                    if header[:6]==b'070702': data_sum=sum(head)&0xffffffff
                    for part in reader.take(size-len(head)):
                        if canary and part.count(0)!=len(part): raise ValueError('Malformed hardlink canary payload')
                        if output is not None: output.write(part)
                        if digest is not None: digest.update(part)
                        if header[:6]==b'070702': data_sum=(data_sum+sum(part))&0xffffffff
                finally:
                    if output is not None: output.close()
                if group is not None:
                    if canary:
                        hardlink_placeholders+=1
                        if group['expected'] and group['expected']!=size: raise ValueError('Hardlink placeholder size differs from data carrier')
                        group['expected']=size
                    elif size:
                        actual=digest.hexdigest()
                        if group['expected'] and group['expected']!=size: raise ValueError('Inconsistent hardlink payload size')
                        if group['digest'] is not None and group['digest']!=actual: raise ValueError('Inconsistent hardlink payload contents')
                        group['digest']=actual; group['expected']=size
                    group['seen']+=1
                    if group['seen']==nlink:
                        if group['expected'] and group['digest'] is None: raise ValueError('Hardlink placeholder has no real data carrier')
                        del hardlinks[key]
                os.chmod(target,mode&0o777)
            else:
                raise ValueError(f'Unsupported cpio entry type: {name}')
            if header[:6]==b'070702' and data_sum!=check: raise ValueError('cpio entry checksum mismatch')
            reader.read((-size)%alignment)
            count+=1
    result=dict(source=str(source),destination=str(destination),entry=entry_name,files=count,hardlinkPlaceholders=hardlink_placeholders,seconds=round(time.monotonic()-started,2),contentSHA1=payload.hash.hexdigest(),contentChecksumVerified=bool(checksum),appleSignatureVerified=False)
    (destination/'.macrun-xip-extraction.json').write_text(json.dumps(result,indent=2)+'\n')
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('source'); parser.add_argument('destination')
    parser.add_argument('--entry',default='Content',choices=['Content','Payload'])
    args=parser.parse_args()
    try: print(json.dumps(unpack(args.source,args.destination,args.entry),indent=2)); return 0
    except (OSError,ValueError,lzma.LZMAError,ElementTree.ParseError,zlib.error) as exc:
        print(f'XIP extraction failed: {exc}',file=sys.stderr); return 1
if __name__=='__main__': sys.exit(main())
