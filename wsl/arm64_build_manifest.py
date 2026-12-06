"""Read the build field with the standard parser without retaining other fields."""
import json,os,plistlib

def cache_path():
    """Where parsed build values persist between processes: LUMENWING_BUILD_MANIFEST_CACHE, else the user's cache folder."""
    return os.environ.get('LUMENWING_BUILD_MANIFEST_CACHE') or os.path.join(
        os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache'),'lumenwing','build-manifest.json')

def cached_product_build_version(path,compact=False):
    """ProductBuildVersion of the manifest at path, parsed once per file identity (size, mtime_ns, inode, device) and then
    read from a small JSON cache. A changed file has a new identity and is parsed again; an unreadable or corrupt cache is
    simply ignored, so the answer is always the parser's own."""
    path=str(path);info=os.stat(path)
    key=f'{os.path.realpath(path)}|{info.st_size}|{info.st_mtime_ns}|{info.st_ino}|{info.st_dev}'
    store=cache_path()
    try:
        with open(store) as stream:entries=json.load(stream)
        if isinstance(entries,dict) and key in entries:
            value=entries[key]
            if value is None or isinstance(value,str):return value
    except (OSError,ValueError):entries={}
    with open(path,'rb') as stream:value=product_build_version(stream) if compact else plistlib.load(stream).get('ProductBuildVersion')
    if value is None or isinstance(value,str): # only a plain value is cached; anything else is parsed every time, as before
        try:
            entries=entries if isinstance(entries,dict) else {}
            entries={k:v for k,v in entries.items() if not k.startswith(os.path.realpath(path)+'|')};entries[key]=value
            os.makedirs(os.path.dirname(store),exist_ok=True);temporary=f'{store}.{os.getpid()}'
            with open(temporary,'w') as stream:json.dump(entries,stream)
            os.replace(temporary,store) # atomic: concurrent processes never read a half-written cache
        except OSError:pass
    return value

class _BuildFields(dict):
    def __setitem__(self,key,value):
        # Preserve dict's key validation even for a value that is not retained.
        hash(key)
        if key=='ProductBuildVersion':super().__setitem__(key,value)

def product_build_version(stream):
    """Consume/validate the complete plist. The caller owns the seekable stream.

    The ordinary build value is a string (or absent). For a nonstandard value,
    repeat the original parser so its complete value and type remain unchanged.
    No source file, native value, parser validation, or guest memory is changed.
    """
    start=stream.tell()
    value=plistlib.load(stream,dict_type=_BuildFields).get('ProductBuildVersion')
    if value is None or isinstance(value,str):return value
    stream.seek(start)
    return plistlib.load(stream).get('ProductBuildVersion')
