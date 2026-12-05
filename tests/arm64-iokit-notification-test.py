"""IOKit io_service_add_notification_bin (2884) and the shared matching rules, on the request real 27.2 Metal sent.

Request bytes: client-codex-live-c8 (MTLCopyAllDevices -> IOServiceAddMatchingNotification, IOServicePublish of
{IOProviderClass: IOAccelerator}). This machine has no GPU, so the answer is an empty notification iterator.
"""
import os, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'wsl'))
from arm64_iokit import IOKit, kIOReturnNoDevice, kIOReturnNotFound

MEASURED = bytes.fromhex(
    '0100000003a30000000000000000140000000000010000000000000011000000494f536572766963655075626c69736800000000'
    '30000000d30000000100008110000008494f50726f7669646572436c617373000d000089494f416363656c657261746f72000000'
    '030000000000000000000000841a1294010000004055710100600000')

class Kernel:
    """Only the port table and record calls IOKit makes; no replies are produced here."""
    def __init__(self):
        self.ports = {}; self.next = 0x1003; self.records = []
    def new_port(self, kind, **fields):
        name = self.next; self.next += 0x100
        self.ports[name] = dict(kind=kind, urefs=1, **fields); return name
    def send_right(self, name):
        self.ports[name]['urefs'] += 1; return name
    def record(self, item):
        self.records.append(item)

def osserialize_dict(key, value):
    raw_key = key.encode() + bytes(1); raw_value = value.encode() + bytes(1)
    out = bytes((0xd3, 0, 0, 0)) + struct.pack('<I', 0x81000001)
    out += struct.pack('<I', 0x08000000 | len(raw_key)) + raw_key + bytes((-len(raw_key)) & 3)
    out += struct.pack('<I', 0x89000000 | len(raw_value)) + raw_value + bytes((-len(raw_value)) & 3)
    return out

def main():
    kernel = Kernel(); iokit = IOKit(kernel); master = kernel.ports[iokit.master]
    complex_, reply = iokit.rpc(master, iokit.master, 2884, 0, MEASURED)
    assert complex_ and len(reply) == 16, reply.hex()
    count, notification, _, _, disposition, _ = struct.unpack('<IIIHBB', reply)
    assert count == 1 and disposition == 17
    port = kernel.ports[notification]
    assert port['kind'] == 'iokit_iterator' and port['items'] == []
    info = port['notification']
    assert info['type'] == 'IOServicePublish' and info['matching'] == {'IOProviderClass': 'IOAccelerator'}
    assert info['wake_port'] == 0xa303 and info['reference'] == (0, 0x194121a84, 0x600001715540)
    # The notification's iterator is exhausted at once: io_iterator_next answers kIOReturnNoDevice.
    complex_, reply = iokit.rpc(port, notification, 2802, 0, bytes((0, 0, 0, 0, 1, 0, 0, 0)))
    assert not complex_ and struct.unpack_from('<i', reply, 8)[0] == kIOReturnNoDevice

    # Malformed: trailing byte after the reference array stops.
    try: iokit.rpc(master, iokit.master, 2884, 0, MEASURED + bytes(4)); raise AssertionError('accepted malformed')
    except ValueError as error: assert 'Malformed' in str(error)
    # An unknown notification type stops by name.
    other = MEASURED.replace(b'IOServicePublish', b'IOServiceXXXXXXX')
    try: iokit.rpc(master, iokit.master, 2884, 0, other); raise AssertionError('accepted unknown type')
    except ValueError as error: assert 'IOServiceXXXXXXX' in str(error)

    # Shared matching: 2880 for the accelerator is kIOReturnNotFound; IOSurfaceRoot is found; a kernel class stops.
    def single(matching):
        data = osserialize_dict(*next(iter(matching.items())))
        return iokit.rpc(master, iokit.master, 2880, 0, bytes((0, 0, 0, 0, 1, 0, 0, 0)) + struct.pack('<I', len(data)) + data + bytes((-len(data)) & 3))
    complex_, reply = single({'IOProviderClass': 'IOAccelerator'})
    assert not complex_ and struct.unpack_from('<i', reply, 8)[0] == kIOReturnNotFound
    complex_, reply = single({'BSD Name': 'macrun-view'}) # No disk media here: the same not-found answer.
    assert not complex_ and struct.unpack_from('<i', reply, 8)[0] == kIOReturnNotFound
    bsd_iomedia = bytes.fromhex(
        '000000000100000048000000d30000000200008109000008425344204e616d65000000000b0000096d616372756e2d7669657700'
        '10000008494f50726f7669646572436c6173730007000089494f4d6564696100')
    complex_, reply = iokit.rpc(master, iokit.master, 2880, 0, bsd_iomedia)
    assert not complex_ and struct.unpack_from('<i', reply, 8)[0] == kIOReturnNotFound
    complex_, reply = single({'IONameMatch': 'IOSurfaceRoot'})
    assert complex_ and kernel.ports[struct.unpack_from('<I', reply, 4)[0]]['object']['cls'] == 'IOSurfaceRoot'
    try: single({'IOProviderClass': 'IOPMrootDomain'}); raise AssertionError('claimed a kernel class absent')
    except ValueError as error: assert 'IOPMrootDomain' in str(error)
    # r70: the registry root exists, and this machine has no serial number on it. Real AppleSystemInfo asks; nothing is invented.
    def from_path(path):
        data = path.encode() + bytes(1)
        return iokit.rpc(master, iokit.master, 2809, 0, bytes(8) + struct.pack('<II', 0, len(data)) + data + bytes((-len(data)) & 3))
    complex_, reply = from_path('IOService:/')
    assert complex_
    root = struct.unpack_from('<I', reply, 4)[0]
    assert kernel.ports[root]['object']['cls'] == 'IORegistryRoot'
    def name(text):
        data = text.encode() + bytes(1)
        return struct.pack('<II', 0, len(data)) + data + bytes((-len(data)) & 3)
    complex_, reply = iokit.rpc(kernel.ports[root], root, 2889, 0, bytes(8) + name('IOService') + name('IOPlatformSerialNumber') + bytes(20))
    assert not complex_ and struct.unpack_from('<i', reply, 8)[0] == kIOReturnNotFound
    complex_, reply = iokit.rpc(master, iokit.master, 2827, 0, b'')
    assert complex_ and kernel.ports[struct.unpack_from('<I', reply, 4)[0]]['object'] is kernel.ports[root]['object']
    complex_, reply = from_path('IOPower:/IOPowerConnection/IOPMrootDomain')
    assert complex_ and struct.unpack_from('<I', reply, 4)[0] == 0
    complex_, reply = from_path('IOService:/IOResources/IOHIDSystem')
    assert complex_ and struct.unpack_from('<I', reply, 4)[0] == 0
    try: from_path('IOPower:/Other'); raise AssertionError('accepted another power path')
    except ValueError as error: assert 'needs implementation' in str(error)
    # IOPMLib's IORegisterForSystemPower: find root, open type 0, register interest.
    # The simulator has a power domain that never sleeps; existing Mac runs keep their registry.
    from unittest.mock import patch
    with patch.dict(os.environ, {'LUMENWING_SIM_PROCESSES':'1'}):
        complex_, reply = from_path('IOPower:/IOPowerConnection/IOPMrootDomain')
        root_power = struct.unpack_from('<I', reply, 4)[0]
        assert complex_ and root_power
        power_port = kernel.ports[root_power]
        assert power_port['object']['cls'] == 'IOPMrootDomain'
        complex_, reply = single({'IOProviderClass':'IOPMrootDomain'})
        assert complex_ and kernel.ports[struct.unpack_from('<I',reply,4)[0]]['object'] is power_port['object']
        request = struct.pack('<I',2)+bytes(52)
        complex_, reply = iokit.rpc(power_port,root_power,2862,0,request)
        assert complex_ and struct.unpack_from('<i',reply,24)[0] == 0
        connection = struct.unpack_from('<I',reply,4)[0]
        assert kernel.ports[connection]['client']['cls'] == 'RootDomainUserClient'
        interest=b'IOAppPowerStateInterest\0'
        request = struct.pack('<II',1,0x123)+bytes(8)+bytes((0,0,0,0,1,0,0,0))
        request += struct.pack('<II',0,len(interest))+interest+bytes((-len(interest))&3)+struct.pack('<I3Q',3,0,0x456,0x789)
        complex_, reply = iokit.rpc(power_port,root_power,2869,0,request)
        notification = struct.unpack_from('<I',reply,4)[0]
        assert complex_ and kernel.ports[notification]['wake_port'] == 0x123
        assert kernel.ports[notification]['reference'] == (0,0x456,0x789)
        try: iokit.rpc(power_port,root_power,2869,0,request[:-1]); raise AssertionError('accepted truncated power interest')
        except ValueError as error: assert 'Malformed' in str(error)
    try: from_path('IOService:/IOResources'); raise AssertionError('accepted a path below the root')
    except ValueError as error: assert 'needs implementation' in str(error)
    complex_, reply = single({'IOProviderClass': 'IOResources'})
    assert complex_ and kernel.ports[struct.unpack_from('<I', reply, 4)[0]]['object']['cls'] == 'IOResources'
    # The platform expert device exists, once, on every Mac (real MobileGestalt asks); nothing about it is invented, so a request on it stops by name.
    complex_, reply = single({'IOProviderClass': 'IOPlatformExpertDevice'})
    assert complex_
    platform = struct.unpack_from('<I', reply, 4)[0]
    assert kernel.ports[platform]['object']['cls'] == 'IOPlatformExpertDevice'
    complex_, reply = single({'IOProviderClass': 'IOPlatformExpertDevice'})
    assert kernel.ports[struct.unpack_from('<I', reply, 4)[0]]['object'] is kernel.ports[platform]['object']
    try: iokit.rpc(kernel.ports[platform], platform, 2812, 0, bytes(8)); raise AssertionError('answered a request on the platform device')
    except ValueError as error: assert 'needs implementation' in str(error)
    # Real MobileGestalt's request, as measured in r39: nothing on this device, so kIOReturnNotFound, and no identity invented.
    asked = bytes.fromhex('0000000001000000000000000100000000000000000000000c000000726567696f6e2d696e666f0000000000d8ca1f00700000000008000000000000')
    complex_, reply = iokit.rpc(kernel.ports[platform], platform, 2889, 0, asked)
    assert not complex_ and struct.unpack_from('<i', reply, 8)[0] == kIOReturnNotFound and len(reply) == 12
    try: iokit.rpc(kernel.ports[platform], platform, 2889, 0, asked[:-4]); raise AssertionError('accepted a short request')
    except ValueError as error: assert 'Malformed' in str(error)
    print('arm64-iokit-notification-test: ok')

if __name__ == '__main__':
    main()
