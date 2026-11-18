#!/usr/bin/env python3
"""Read-only Xcode compatibility inventory. Does not install or launch software.

Usage: python3 xcode-audit.py /path/to/Xcode.app --darling /usr/local/libexec/darling --output report.json
Library presence is never reported as API implementation or working functionality.
"""
import argparse, collections, json, os, plistlib, struct, sys
from pathlib import Path

CPUS={7:'i386',0x1000007:'x86_64',12:'arm',0x100000c:'arm64',0x200000c:'arm64_32'}
PLATFORMS={1:'macos',2:'ios',3:'tvos',4:'watchos',6:'maccatalyst',7:'iossimulator',8:'tvossimulator',9:'watchossimulator',10:'driverkit',11:'visionos',12:'visionossimulator'}
LOADS={0xc,0x80000018,0x8000001f,0x20,0x80000023}
MAGICS={b'\xcf\xfa\xed\xfe':('<',True),b'\xce\xfa\xed\xfe':('<',False),b'\xfe\xed\xfa\xcf':('>',True),b'\xfe\xed\xfa\xce':('>',False)}
FATS={b'\xca\xfe\xba\xbe':('>',False),b'\xbe\xba\xfe\xca':('<',False),b'\xca\xfe\xba\xbf':('>',True),b'\xbf\xba\xfe\xca':('<',True)}

def read_at(file,offset,size):
    if offset<0 or size<0 or size>4*1024*1024: raise ValueError('Invalid or oversized Mach-O header')
    file.seek(offset); data=file.read(size)
    if len(data)!=size: raise ValueError('Truncated Mach-O header')
    return data

def text(data,offset):
    if offset<8 or offset>=len(data): raise ValueError('Invalid load-command string offset')
    end=data.find(b'\0',offset)
    if end<0: raise ValueError('Unterminated load-command string')
    return data[offset:end].decode('utf8','replace')

def version(v): return f'{v>>16}.{(v>>8)&255}.{v&255}'

def thin(file,base,limit):
    magic=read_at(file,base,4)
    if magic not in MAGICS: raise ValueError('Invalid Mach-O slice magic')
    endian,wide=MAGICS[magic]; header=32 if wide else 28
    if limit<header: raise ValueError('Truncated Mach-O slice')
    h=struct.unpack(endian+'7I',read_at(file,base,28))
    cpu,kind,ncmds,size=h[1],h[3],h[4],h[5]
    if header+size>limit or ncmds>size//8: raise ValueError('Load commands exceed the Mach-O slice')
    commands=read_at(file,base+header,size)
    out=dict(arch=CPUS.get(cpu,hex(cpu)),cpuSubtype=h[2],arm64e=cpu==0x100000c and (h[2]&0xffffff)==2,fileType=kind,libraries=[],rpaths=[],minOS=None,platform=None,encrypted=False)
    offset=0
    for _ in range(ncmds):
        if offset+8>len(commands): raise ValueError('Truncated load command')
        cmd,length=struct.unpack_from(endian+'II',commands,offset)
        if length<8 or offset+length>len(commands): raise ValueError('Invalid load-command length')
        data=commands[offset:offset+length]
        if cmd in LOADS:
            if length<24: raise ValueError('Truncated dylib load command')
            name,marker=struct.unpack_from(endian+'II',data,8); flags=0
            # struct dylib_use_command in the SDK's mach-o/loader.h: independent DYLIB_USE_* flags on LC_LOAD_{,WEAK_}DYLIB.
            if cmd in (0xc,0x80000018) and name==28 and marker==0x1a741800 and length>=28: flags=struct.unpack_from(endian+'I',data,24)[0]
            reexport=cmd==0x8000001f or bool(flags&2)
            # dyld's JustInTimeLoader::loadDependents clears weak and delay-init on a re-export.
            out['libraries'].append(dict(path=text(data,name),weak=(cmd==0x80000018 or bool(flags&1)) and not reexport,upward=cmd==0x80000023 or bool(flags&4),reexport=reexport,delay=bool(flags&8) and not reexport))
        elif cmd==0x8000001c:
            if length<12: raise ValueError('Truncated rpath command')
            out['rpaths'].append(text(data,struct.unpack_from(endian+'I',data,8)[0]))
        elif cmd==0x32:
            if length<24: raise ValueError('Truncated build-version command')
            platform,minimum=struct.unpack_from(endian+'II',data,8)
            out['platform']=PLATFORMS.get(platform,str(platform)); out['minOS']=version(minimum)
        elif cmd==0x24:
            if length<16: raise ValueError('Truncated minimum-version command')
            out['platform']='macos'; out['minOS']=version(struct.unpack_from(endian+'I',data,8)[0])
        elif cmd in (0x21,0x2c):
            if length<20: raise ValueError('Truncated encryption command')
            out['encrypted']=bool(struct.unpack_from(endian+'I',data,16)[0])
        offset+=length
    return out

def read_macho(path):
    with Path(path).open('rb') as file:
        length=os.fstat(file.fileno()).st_size
        magic=file.read(4)
        if magic in MAGICS: return [thin(file,0,length)]
        if magic not in FATS: return None
        endian,wide=FATS[magic]
        count=struct.unpack(endian+'I',read_at(file,4,4))[0]
        # Java class files share the 32-bit fat magic.
        if count==0 or count>30: return None
        stride=32 if wide else 20
        entries=read_at(file,8,count*stride); slices=[]
        for i in range(count):
            if wide: cpu,sub,offset,size,align,reserved=struct.unpack_from(endian+'IIQQII',entries,i*stride)
            else: cpu,sub,offset,size,align=struct.unpack_from(endian+'IIIII',entries,i*stride)
            if offset<8+count*stride or offset+size>length: raise ValueError('Fat slice exceeds file bounds')
            slices.append(thin(file,offset,size))
        return slices

def expand(path,loader,executable):
    if path=='@loader_path' or path.startswith('@loader_path/'):
        return str(loader.parent)+path[len('@loader_path'):]
    if path=='@executable_path' or path.startswith('@executable_path/'):
        return str(executable.parent)+path[len('@executable_path'):]
    return path

def resolve_library(name,loader,executable,rpaths,bundle,darling):
    expanded=expand(name,loader,executable)
    if name.startswith('@rpath/'):
        candidates=[]
        for r in rpaths:
            if r.startswith('@rpath'): continue
            candidate=Path(expand(r,loader,executable))/name[len('@rpath/'):]
            if str(candidate).startswith(('/System/','/usr/lib/','/Library/')):
                candidate=darling/str(candidate).lstrip('/')
            candidates.append(candidate)
        for candidate in candidates:
            if candidate.is_file(): return candidate.resolve(),'bundled'
        return None,'unresolved-rpath'
    if expanded.startswith('@'): return None,'unresolved-relative'
    path=Path(expanded)
    if path.is_absolute():
        # Install-name paths anchored at /Applications/Xcode.app map to this bundle.
        if name.startswith('/Applications/Xcode.app/'):
            candidate=bundle/name[len('/Applications/Xcode.app/'):]
            return (candidate.resolve(),'bundled') if candidate.is_file() else (None,'missing-bundled')
        if name.startswith(('/System/','/usr/lib/','/Library/')):
            candidate=darling/name.lstrip('/')
            return (candidate.resolve(),'system-present-untested') if candidate.is_file() else (None,'missing-system')
        return (path.resolve(),'bundled') if path.is_file() else (None,'missing-absolute')
    return None,'relative-to-launch-directory'

def role(relative):
    p=relative.lower()
    if 'simulator' in p or '.simruntime/' in p: return 'simulator'
    if '/toolchains/' in p or '/developer/usr/' in p: return 'toolchain'
    if '/plugins/' in p or '/plug-ins/' in p: return 'plugin'
    if '/frameworks/' in p or '/sharedframeworks/' in p: return 'framework'
    return 'ide-or-helper'

def audit(bundle,darling):
    bundle=Path(bundle).resolve(); darling=Path(darling).resolve()
    info_path=bundle/'Contents/Info.plist'
    with info_path.open('rb') as f: info=plistlib.load(f)
    executable=bundle/'Contents/MacOS'/info.get('CFBundleExecutable','Xcode')
    if not executable.is_file(): raise ValueError('The bundle executable is missing')
    report=dict(bundle=str(bundle),version=info.get('CFBundleShortVersionString'),build=info.get('CFBundleVersion'),bundleID=info.get('CFBundleIdentifier'),executable=str(executable),darling=str(darling),binaries=[],errors=[],limitations=['Read-only static inventory; no runtime launch or symbol/method behavior was tested.','Embedded plugins may be loaded dynamically. Static library presence does not establish implementation coverage.','Rpath resolution uses the image and main executable paths; inherited loader-chain rpaths can require runtime verification.'])
    main=read_macho(executable)
    if not main: raise ValueError('The bundle executable is not a Mach-O file')
    main_x86=next((s for s in main if s['arch']=='x86_64'),None)
    inspection=main_x86 or next((s for s in main if s['arch']=='arm64'),main[0])
    report['inspectionArchitecture']=inspection['arch']
    report['executionArchitectures']=['x86_64','i386']
    report['mainArchitectures']=[s['arch'] for s in main]
    report['architectureBlocker']=main_x86 is None
    main_rpaths=[expand(r,executable,executable) for r in inspection['rpaths']]
    library_architectures={}
    excluded={'Documentation','DocumentationCache','DocumentationSets','.git','ManPages'}
    for root,dirs,files in os.walk(bundle,followlinks=False):
        dirs[:]=[d for d in dirs if d not in excluded and not d.endswith(('.sdk','.simruntime','.dSYM'))]
        for name in files:
            path=Path(root)/name
            if path.is_symlink(): continue
            try: slices=read_macho(path)
            except (OSError,ValueError,struct.error) as exc:
                report['errors'].append(dict(binary=str(path.relative_to(bundle)),error=str(exc))); continue
            if not slices: continue
            relative=path.relative_to(bundle).as_posix()
            entry=dict(binary=relative,role=role('/'+relative),architectures=[s['arch'] for s in slices],dependencies=[])
            chosen=next((s for s in slices if s['arch']==inspection['arch']),None)
            if chosen:
                entry.update(minOS=chosen['minOS'],platform=chosen['platform'],encrypted=chosen['encrypted'],arm64e=chosen['arm64e'])
                for library in chosen['libraries']:
                    resolved,state=resolve_library(library['path'],path,executable,chosen['rpaths']+main_rpaths,bundle,darling)
                    available=None
                    if resolved:
                        if resolved not in library_architectures:
                            try:
                                parsed=read_macho(resolved)
                                library_architectures[resolved]=[s['arch'] for s in parsed] if parsed else []
                            except (OSError,ValueError,struct.error): library_architectures[resolved]=[]
                        available=library_architectures[resolved]
                        if not available: state='invalid-library-image'
                        elif inspection['arch'] not in available: state='architecture-mismatch'
                    entry['dependencies'].append(dict(**library,state=state,resolved=str(resolved) if resolved else None,availableArchitectures=available))
            report['binaries'].append(entry)
    groups=collections.defaultdict(set)
    for binary in report['binaries']:
        for dependency in binary['dependencies']:
            if dependency['state']!='bundled' and dependency['state']!='system-present-untested':
                groups[(dependency['path'],dependency['state'],dependency['weak'])].add(binary['binary'])
    report['dependencyGaps']=[dict(path=k[0],state=k[1],weak=k[2],requiredBy=sorted(v)) for k,v in sorted(groups.items())]
    report['summary']=dict(binaryCount=len(report['binaries']),roles=dict(collections.Counter(b['role'] for b in report['binaries'])),dependencyGaps=len(groups),runtimeStatus='not-tested',symbolStatus='not-tested')
    return report

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle'); parser.add_argument('--darling',default='/usr/local/libexec/darling'); parser.add_argument('--output')
    args=parser.parse_args()
    try:
        report=audit(args.bundle,args.darling)
        rendered=json.dumps(report,indent=2)
        if args.output: Path(args.output).write_text(rendered+'\n',encoding='utf8')
        else: print(rendered)
        return 0
    except (OSError,ValueError,plistlib.InvalidFileException,struct.error) as exc:
        print(f'Xcode audit: {exc}',file=sys.stderr); return 2
if __name__=='__main__': sys.exit(main())
