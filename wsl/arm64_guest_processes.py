"""Darwin process enumeration over this run's actual guest tasks.

Wire contract: xnu/bsd/kern/proc_info.c proc_listpids. Native libproc
proc_listchildpids uses proc_info(1, 6, parent, 0, buffer, size).
"""
import json
import os
import struct
from pathlib import Path


def host_identity(pid):
    try:
        fields = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()
        return (Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                int(fields[19]))
    except (OSError, ValueError, IndexError):
        return None


def own_task(kernel):
    return dict(version=1, host_pid=os.getpid(), guest_pid=kernel.guest_pid,
                parent=kernel.guest_ppid, group=kernel.guest_pgid,
                uid=os.getuid(), euid=os.geteuid(), identity=host_identity(os.getpid()),
                controlling_tty=None, kernel_debug=False)


def register_task(kernel):
    registry = os.environ.get('LUMENWING_PROC_REGISTRY')
    if not registry:
        return
    folder = Path(registry) / '.guest-tasks'
    folder.mkdir(parents=True, exist_ok=True)
    record = own_task(kernel)
    if record['identity'] is None:
        raise ValueError('Cannot publish a guest task without its host birth identity')
    temporary = folder / ('.' + str(record['host_pid']) + '.tmp')
    temporary.write_text(json.dumps(record))
    temporary.replace(folder / (str(record['host_pid']) + '.json'))


def tasks(kernel):
    own = own_task(kernel)
    found = {own['guest_pid']: own}
    registry = os.environ.get('LUMENWING_PROC_REGISTRY')
    folder = Path(registry) / '.guest-tasks' if registry else None
    if folder is None or not folder.is_dir():
        return list(found.values())
    for index, path in enumerate(folder.iterdir()):
        if index >= 4096:
            raise ValueError('Guest process registry exceeds the supported task bound')
        if path.suffix != '.json' or not path.stem.isdecimal():
            continue
        try:
            if path.is_symlink() or path.stat().st_size > 4096:
                continue
            record = json.loads(path.read_text())
            pid = int(path.stem)
            if record['version'] != 1 or record['host_pid'] != pid:
                continue
            if tuple(record['identity']) != host_identity(pid):
                continue
            if any(type(record[key]) is not int or not 0 <= record[key] <= 0x7fffffff
                   for key in ('guest_pid', 'parent', 'group', 'uid', 'euid')):
                continue
            found.setdefault(record['guest_pid'], record)
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return list(found.values())


def signal_group(kernel, group, number):
    """Probe or cancel a separate group in this guest's registry.

    Publish a request per live member. An exec preserves the process birth
    identity, while a PID reused between enumeration and publication must
    never inherit the request. Only child tasks poll termination mailboxes.
    """
    from arm64_process import ProcessSupport
    if group <= 1 or number not in (0, 9, 15):
        return 22, 0
    if number and group == kernel.guest_pgid:
        return 1, 0
    count = 0
    denied = False
    for row in tasks(kernel):
        if row['group'] != group:
            continue
        pid = row['host_pid']
        if pid <= 1 or ProcessSupport.task_ended(pid):
            continue
        if row['euid'] != os.geteuid() or (number and pid == os.getpid()):
            denied = True
            continue
        if not number or ProcessSupport.request_kill(
                pid, number, kernel.guest_pid, expected_start=row['identity'][1]):
            count += 1
    return (0 if count else 1 if denied else 3), count


def list_pids(kernel, kind, value, buffer, size):
    records = tasks(kernel)
    # XNU sizes a null-buffer query for the whole table, with growth room,
    # before applying a selection filter. No filtered count is invented.
    if not buffer:
        return (len(records) + 20) * 4, 0
    if size < 4:
        return 0, 12  # ENOMEM
    selectors = {
        1: lambda row: True,
        2: lambda row: row['group'] == value,
        3: lambda row: row['controlling_tty'] == value,
        4: lambda row: row['euid'] == value,
        5: lambda row: row['uid'] == value,
        6: lambda row: row['parent'] == value,
        7: lambda row: row['kernel_debug'],
    }
    selected = selectors.get(kind, lambda row: False)
    pids = [row['guest_pid'] for row in records if selected(row)][:size // 4]
    data = struct.pack('<' + str(len(pids)) + 'i', *pids)
    if data and not kernel.writable_pointer(buffer, len(data)):
        return 0, 14  # EFAULT
    if data:
        kernel.machine.mem_write(buffer, data)
    return len(data), 0
