"""Preflight kernel, cache and CPU options without starting a guest."""
import argparse
import ctypes
import hashlib
import importlib.machinery
import json
import os
from pathlib import Path
import re
import stat
import sys


def _backend_library(directory):
    folder=Path(directory)
    if not folder.is_absolute():raise ValueError('CPU backend directory must be absolute')
    library=folder.resolve(strict=True)/'libunicorn.so.2'
    data=library.read_bytes()
    try:backend=ctypes.CDLL(str(library))
    except OSError as error:raise ValueError('CPU backend cannot be loaded: '+str(error)) from error
    return library,hashlib.sha256(data).hexdigest(),backend


def validate_cpu_backend(directory):
    library,digest,backend=_backend_library(directory)
    if any(not hasattr(backend,name) for name in ('uc_open','uc_close','uc_emu_start','uc_mem_map_ptr')):
        raise ValueError('Selected library lacks the CPU memory/execution interface')
    return dict(cpu_backend_directory=str(library.parent),cpu_backend_sha256=digest)


def validate_native_quantum(directory,library):
    _,backend_digest,backend=_backend_library(directory)
    if not hasattr(backend,'uc_macrun_set_quantum'):
        raise ValueError('Selected CPU backend lacks translated scheduling checkpoint support')
    path=Path(library)
    if not path.is_absolute():raise ValueError('Native quantum library must be absolute')
    path=path.resolve(strict=True);data=path.read_bytes()
    native=ctypes.CDLL(str(path))
    if not hasattr(native,'macrun_quantum_abi') or not hasattr(native,'macrun_quantum_poll'):
        raise ValueError('Native quantum library lacks its scheduling ABI')
    native.macrun_quantum_abi.argtypes=[];native.macrun_quantum_abi.restype=ctypes.c_uint32
    if native.macrun_quantum_abi()!=1:raise ValueError('Unsupported native quantum ABI')
    return dict(native_quantum_library=str(path),native_quantum_library_sha256=hashlib.sha256(data).hexdigest(),
                native_quantum_backend_sha256=backend_digest,native_quantum_abi=1,translated_cpu_checkpoint=True)


def validate_translation_backend(directory,prewarm=False):
    library,digest,backend=_backend_library(directory)
    required=['uc_macrun_park','uc_macrun_keep_counts']
    if prewarm:required.append('uc_macrun_keep_pages')
    if any(not hasattr(backend,name) for name in required):
        raise ValueError('Selected CPU backend lacks verified translation '+('prewarm' if prewarm else 'reuse')+' support')
    # Loading the host library checks its exports only; no CPU is created and
    # no guest instruction or cache initializer executes during preflight.
    return dict(translation_backend_directory=str(library.parent),
                translation_backend_sha256=digest,
                keep_shared_translations=True,prewarm_kept_translations=bool(prewarm))


def validate_compiled_kernel(directory,source_directory=None):
    folder=Path(directory).resolve(strict=True)
    source=Path(source_directory) if source_directory is not None else Path(__file__).resolve().parents[2]/'wsl'
    manifest_file=folder/'manifest.json'
    raw=manifest_file.read_bytes()
    try:manifest=json.loads(raw)
    except (UnicodeError,ValueError) as error:raise ValueError('Compiled kernel manifest is invalid JSON') from error
    if not isinstance(manifest,dict) or not manifest:raise ValueError('Compiled kernel manifest must contain module source hashes')
    suffix=importlib.machinery.EXTENSION_SUFFIXES[0]
    for name,digest in manifest.items():
        if type(name) is not str or re.fullmatch(r'(?:arm64_[a-z0-9_]+|dyld_cache)',name) is None:
            raise ValueError('Compiled kernel manifest contains an unsupported module name')
        if type(digest) is not str or re.fullmatch('[0-9a-f]{64}',digest) is None:
            raise ValueError('Compiled kernel manifest contains an invalid source hash')
        if not (folder/(name+suffix)).is_file():raise ValueError(f'Compiled kernel module is missing for this interpreter: {name}')
        if hashlib.sha256((source/(name+'.py')).read_bytes()).hexdigest()!=digest:
            raise ValueError(f'Compiled kernel is stale for {name}; rebuild before selecting it')
    return {'compiled_kernel_directory':str(folder),'compiled_kernel_manifest_sha256':hashlib.sha256(raw).hexdigest(),
            'compiled_kernel_modules':sorted(manifest)}


def validate_cached_sweeps():
    source=Path(__file__).resolve().parents[2]/'wsl'
    sys.path.insert(0,str(source))
    try:
        from arm64_dict_watch_support import validate_helper
        return validate_helper()
    finally:sys.path.remove(str(source))


def validate_decoded_cache_root(directory):
    folder=Path(directory)
    if not folder.is_absolute():raise ValueError('Decoded cache requires an absolute artifact root')
    info=folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
        raise ValueError('Decoded cache must be an owner-only directory')
    namespaces=[]
    for entry in folder.iterdir():
        if re.fullmatch('[0-9a-f]{64}',entry.name) is None:continue
        directory_info=entry.lstat()
        if not stat.S_ISDIR(directory_info.st_mode) or directory_info.st_uid!=os.geteuid() or directory_info.st_mode&0o077:
            raise ValueError('Decoded cache namespace must be an owner-only directory')
        manifest=entry/'manifest.json';info=manifest.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o222 or info.st_size>2*1024*1024:
            raise ValueError('Decoded cache manifests must be bounded, immutable regular files')
        namespaces.append(entry.name)
    if not namespaces:raise ValueError('Decoded cache has no completed offline artifacts')
    # The existing Backing checks the exact input signature and file hashes
    # before mapping. Preflight never imports or executes a guest cache.
    return {'decoded_cache_root':str(folder),'decoded_cache_namespace_count':len(namespaces)}


def validate_native_export_trie(library=None):
    source=Path(__file__).resolve().parents[2]/'wsl'
    path=Path(library or os.environ.get('LUMENWING_NATIVE_TRIE_LIB') or source/'native_trie/target/release/liblumenwing_trie.so').resolve(strict=True)
    native=ctypes.CDLL(str(path));abi=native.lw_trie_abi;abi.argtypes=[];abi.restype=ctypes.c_uint32
    if abi()!=1:raise ValueError('Native export trie ABI mismatch')
    if not hasattr(native,'lw_trie_lookup'):raise ValueError('Native export trie lookup symbol is missing')
    return dict(native_export_trie=True,native_export_trie_library=str(path),
        native_export_trie_library_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def validate_cache_headers_root(directory):
    folder=Path(directory)
    if not folder.is_absolute():raise ValueError('Header cache requires an absolute artifact root')
    source=Path(__file__).resolve().parents[2]/'wsl';sys.path.insert(0,str(source))
    try:
        from arm64_cache_headers import owned_directory,open_immutable,MAX_DATA,MAX_MANIFEST
        owned_directory(folder);namespaces=[]
        for entry in folder.iterdir():
            if re.fullmatch('[0-9a-f]{64}',entry.name) is None:continue
            owned_directory(entry);fd=open_immutable(entry/'manifest.json')
            try:
                size=os.fstat(fd).st_size
                if not 0<size<=MAX_MANIFEST:raise ValueError('Header-cache manifest exceeds bounds')
                manifest=json.loads(os.pread(fd,size,0))
            finally:os.close(fd)
            if not isinstance(manifest,dict):raise ValueError('Header-cache manifest must be an object')
            size=manifest.get('size')
            if type(size) is not int or not 0<size<=MAX_DATA:raise ValueError('Header-cache data exceeds bounds')
            fd=open_immutable(entry/'headers.bin',size);os.close(fd);namespaces.append(entry.name)
        if not namespaces:raise ValueError('Header cache has no completed offline artifacts')
        return dict(cache_headers_root=str(folder),cache_headers_namespace_count=len(namespaces))
    finally:sys.path.remove(str(source))


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('directory',type=Path,nargs='?')
    parser.add_argument('--cached-sweeps',action='store_true')
    parser.add_argument('--decoded-cache-root',type=Path)
    parser.add_argument('--cache-headers-root',type=Path)
    parser.add_argument('--native-export-trie',action='store_true')
    parser.add_argument('--translation-backend',type=Path)
    parser.add_argument('--cpu-backend',type=Path)
    parser.add_argument('--native-quantum-library',type=Path)
    parser.add_argument('--prewarm-translations',action='store_true')
    args=parser.parse_args()
    if args.prewarm_translations and args.translation_backend is None:parser.error('Translation prewarm requires an explicit backend')
    if args.native_quantum_library is not None and args.cpu_backend is None and args.translation_backend is None:parser.error('Native scheduling requires an explicit CPU backend')
    if args.directory is None and not args.cached_sweeps and not args.native_export_trie and args.decoded_cache_root is None and args.cache_headers_root is None and args.translation_backend is None and args.cpu_backend is None:parser.error('Select a compiled snapshot, cached sweeps, cache artifacts, native trie or CPU backend')
    try:
        receipt=validate_compiled_kernel(args.directory) if args.directory is not None else {}
        if args.cached_sweeps:receipt.update(validate_cached_sweeps())
        if args.decoded_cache_root is not None:receipt.update(validate_decoded_cache_root(args.decoded_cache_root))
        if args.cache_headers_root is not None:receipt.update(validate_cache_headers_root(args.cache_headers_root))
        if args.native_export_trie:receipt.update(validate_native_export_trie())
        if args.translation_backend is not None:receipt.update(validate_translation_backend(args.translation_backend,args.prewarm_translations))
        if args.cpu_backend is not None:receipt.update(validate_cpu_backend(args.cpu_backend))
        if args.native_quantum_library is not None:receipt.update(validate_native_quantum(args.cpu_backend or args.translation_backend,args.native_quantum_library))
    except (ImportError,OSError,AttributeError,ValueError) as error:parser.error(str(error))
    print(json.dumps(receipt))


if __name__=='__main__':main()
