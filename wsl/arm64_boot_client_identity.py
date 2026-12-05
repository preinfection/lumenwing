"""Bind the explicitly selected native boot client to its executable and device."""
import hashlib
import os
from pathlib import Path
import re
import uuid

FLAG='LUMENWING_NATIVE_ASYNC_BOOT'
PATH='LUMENWING_NATIVE_ASYNC_BOOT_PATH'
SHA='LUMENWING_NATIVE_ASYNC_BOOT_SHA256'
DEVICE='LUMENWING_NATIVE_ASYNC_BOOT_DEVICE'

def validate_boot_client(path,arguments,device,expected_path=None,environment=None):
    env=os.environ if environment is None else environment
    try: canonical=str(uuid.UUID(device)).upper()
    except (ValueError,TypeError,AttributeError): raise ValueError('Invalid native boot device') from None
    if device!=canonical: raise ValueError('Native boot device must be canonical')
    actual=Path(path)
    if not actual.is_absolute(): raise ValueError('Native boot executable must be absolute')
    if expected_path is not None and actual.resolve()!=Path(expected_path).resolve():
        raise ValueError('Native boot executable differs from the bound executable')
    mode=env.get(FLAG,'0')
    if mode=='0':
        if actual.name!='simctl' or list(arguments)!=['bootstatus',device,'-b']:
            raise ValueError('Native boot requires exact simctl bootstatus arguments')
        return 'simctl'
    if mode!='1': raise ValueError('Invalid native asynchronous boot option')
    target=Path(env.get(PATH,'')); sha=env.get(SHA,'')
    if not target.is_absolute() or actual.resolve()!=target.resolve() or env.get(DEVICE)!=device:
        raise ValueError('Native asynchronous boot executable or device differs')
    if list(arguments)!=['--device',device]: raise ValueError('Native asynchronous boot arguments differ')
    if not re.fullmatch('[0-9a-f]{64}',sha): raise ValueError('Native asynchronous boot digest is invalid')
    if not actual.is_file() or hashlib.sha256(actual.read_bytes()).hexdigest()!=sha:
        raise ValueError('Native asynchronous boot executable digest differs')
    return 'native-async'
