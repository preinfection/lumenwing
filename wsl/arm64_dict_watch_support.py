"""Require the optional dictionary helper to match its reviewed source."""
import hashlib
from pathlib import Path
import arm64_dict_watch as native


def validate_helper(module=native,source=None):
    source=Path(source) if source is not None else Path(__file__).with_name('arm64_dict_watch.cpp')
    try:digest=hashlib.sha256(source.read_bytes()).hexdigest()
    except OSError as error:raise ImportError('Dictionary helper source is unavailable; use ordinary scans') from error
    if getattr(module,'ABI_VERSION',None)!=1 or getattr(module,'source_sha256',None)!=digest:
        raise ImportError('Dictionary helper does not match its source; rebuild before using cached scans')
    return {'dictionary_watch_abi':1,'dictionary_watch_source_sha256':digest}


receipt=validate_helper()
