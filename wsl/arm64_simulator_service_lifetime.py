"""Narrow native-client lifetime policy; no guest result or clock is changed."""
import os,uuid
from pathlib import Path

DEVICE_KEY='LUMENWING_BOOTSTATUS_KEEP_DEVICE'
PATH_KEY='LUMENWING_BOOTSTATUS_KEEP_PATH'
TIMEOUT_TEXT='Timed out waiting for remote invocation callback'

def retain_native_boot_services(process,path,arguments,exit_code,stderr):
    device=os.environ.get(DEVICE_KEY)
    expected_path=os.environ.get(PATH_KEY)
    if not device and not expected_path:return False
    if not device or not expected_path:raise ValueError('Incomplete native boot lifetime policy')
    try:canonical=str(uuid.UUID(device)).upper()
    except ValueError:raise ValueError('Invalid native boot lifetime device') from None
    if device!=canonical or not Path(expected_path).is_absolute():raise ValueError('Invalid native boot lifetime binding')
    if exit_code!=60 or TIMEOUT_TEXT not in stderr:return False
    if Path(path).resolve()!=Path(expected_path).resolve() or Path(path).name!='simctl':return False
    if list(arguments or ())!=['bootstatus',device,'-b']:return False
    if process is None or process.child_report is not None or not process.spawn_children or process.world is None or not process.world.links:return False
    from arm64_codesign import executable_of
    from owned_child_cleanup import identity
    # A still-live, birth-pinned native server is required. A failed or reaped
    # server never becomes a reason to keep an otherwise failed CLI alive.
    for pid,child in process.children.items():
        expected=child.get('host_identity')
        if not expected or child.get('status') is not None:continue
        current=identity(pid)
        if current!=expected or current['parent']!=os.getpid():continue
        try:state=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()[0]
        except OSError:continue
        if state in 'XZ':continue
        actual=executable_of(pid)
        if actual and Path(actual).name=='com.apple.CoreSimulator.CoreSimulatorService':return True
    return False
