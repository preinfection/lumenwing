"""Read the build field with the standard parser without retaining other fields."""
import plistlib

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
