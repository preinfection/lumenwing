"""Optional task_info(3405) VM replies. The caller owns Mach headers and rights."""
import struct

from arm64_task_metrics import REV0, VOLATILE, validate

NDR = bytes.fromhex('0000000001000000')
INVALID = 4
UNAVAILABLE = 46
BASE = struct.Struct('<Qii16Q')
assert BASE.size == 36 * 4


def _error(status):
    return False, NDR + struct.pack('<i', status)


def try_task_info(kernel, port, message, body):
    if (message != 3405 or not isinstance(port, dict)
            or port.get('kind') not in ('task', 'task_name')
            or not isinstance(body, (bytes, bytearray)) or len(body) < 12):
        return None
    flavor, = struct.unpack_from('<I', body, 8)
    if flavor not in (22, 23):
        return None
    if len(body) != 16 or body[:8] != NDR:
        return _error(INVALID)
    capacity, = struct.unpack_from('<I', body, 12)
    if capacity < 36:
        return _error(INVALID)
    store = getattr(kernel, 'task_metrics_store', None)
    pid = port.get('pid')
    binding = port.get('metrics_binding')
    if (store is None or type(pid) is not int or not 1 <= pid <= 0x7fffffff
            or binding is None):
        return _error(UNAVAILABLE)
    try:
        s = validate(store.read(pid, binding)).copy()
    except (ValueError, TypeError, OSError):
        return _error(UNAVAILABLE)
    if flavor == 22:
        # XNU initializes these three fields to zero and queries only for 23.
        s.update(dict.fromkeys(VOLATILE, 0))
    values = [s[k] for k in REV0]
    if None in values or (capacity >= 38 and s['phys_footprint'] is None):
        return _error(UNAVAILABLE)
    data = BASE.pack(*values)
    if capacity >= 38:
        data += struct.pack('<Q', s['phys_footprint'])
    return False, NDR + struct.pack('<iI', 0, len(data) // 4) + data
