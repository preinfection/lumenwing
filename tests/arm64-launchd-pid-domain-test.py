"""launchd routine 802 (pid-domain bundle registration) on the request real 27.2 libxpc sent in client-claude3-c10.

The 27.2 OS image shows no XPCServices in either named framework, so success registers nothing. Other shapes stop.
"""
import json, os, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'wsl'))
import arm64_launchd as L

MEASURED = bytes.fromhex(
    '435058400500000000f000003c0100000500000068616e646c650000004000001e02000000000000656e7669726f6e6d656e740000f0000004'
    '00000000000000706174687300000000f00000b4000000020000002f53797374656d2f4c6962726172792f5375624672616d65776f726b732f'
    '55495574696c69746965732e6672616d65776f726b2f56657273696f6e732f412f55495574696c697469657300000040000002000000000000'
    '002f53797374656d2f4c6962726172792f5375624672616d65776f726b732f466f637573456e67696e652e6672616d65776f726b2f56657273'
    '696f6e732f412f466f637573456e67696e6500000040000002000000000000006f726967696e000000900000220000002f746d702f746d7064'
    '716d70776673672f4170704b6974436c69656e742e6170700000007479706500000000004000000500000000000000')

class Kernel:
    def __init__(self, pid): self.pid = pid; self.records = []
    def _audit(self): return struct.pack('<8I', 0, 501, 20, 501, 20, self.pid, 100, 1)
    def record(self, item): self.records.append(item)

def main():
    request = L.decode_dictionary(MEASURED)
    assert request['handle'] == 542 and request['type'] == 5 and request['environment'] == {}
    assert sorted(request['paths']) == ['/System/Library/SubFrameworks/FocusEngine.framework/Versions/A/FocusEngine',
                                        '/System/Library/SubFrameworks/UIUtilities.framework/Versions/A/UIUtilities']
    launchd = L.Launchd(Kernel(542))
    reply = launchd.handle(dict(id=0x40000322, body=MEASURED, descriptors=[]))
    answer = L.decode_dictionary(reply['body'])
    assert reply['id'] == 0x20000000 and answer['error'] == 0 and answer['req_pid'] == 542, answer
    assert launchd.pid_domain_origin == '/tmp/tmpdqmpwfsg/AppKitClient.app' and len(launchd.pid_domain_bundles) == 2
    assert not launchd.services
    # Another process's handle stops rather than being registered.
    try: L.Launchd(Kernel(543)).handle(dict(id=0x40000322, body=MEASURED, descriptors=[])); raise AssertionError('accepted')
    except ValueError as error: assert 'measured shape' in str(error)
    # Routine 800 arrives with its dictionary out of line (empty inline body, measured in client-claude3-c11).
    def xpc_dict(values):
        # XPC v5 dictionary payload: u32 byte length, u32 count, key/value pairs (uint64 0x4000, dictionary 0xf000).
        content = struct.pack('<I', len(values))
        for key, value in values.items():
            raw = key.encode() + bytes(1); content += raw + bytes((-len(raw)) & 3)
            content += xpc_dict(value) if isinstance(value, dict) else struct.pack('<IQ', 0x4000, value)
        return struct.pack('<II', 0xf000, len(content)) + content
    def routine_800(paths, pid=542):
        body = struct.pack('<II', L.MAGIC, 5) + xpc_dict({'type': 5, 'handle': pid, 'paths': {p: 1 for p in paths}})
        return dict(id=0x40000320, body=b'', descriptors=[dict(kind='ool', data=body + bytes(64))])
    plain = ['/System/Library/PrivateFrameworks/SkyLight.framework/Versions/A/SkyLight', '/usr/lib/libobjc.A.dylib']
    reply = launchd.handle(routine_800(plain))
    assert L.decode_dictionary(reply['body'])['error'] == 0 and sorted(launchd.pid_domain_paths) == sorted(plain)
    assert not getattr(launchd, 'pid_domain_services', {})  # Neither SkyLight nor a plain dylib embeds XPC services.
    # AppKit embeds 14 XPC services in the 27.2 image: they join the pid domain, as real launchd registers them.
    appkit = '/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit'
    launchd.handle(routine_800(plain + [appkit]))
    services = launchd.pid_domain_services
    assert len(services) == 14 and services['com.apple.appkit.xpc.openAndSavePanelService']['image'] == appkit, sorted(services)
    lookup = L.encode_dictionary({'type': L.UInt(7), 'handle': L.UInt(0), 'name': 'com.apple.appkit.xpc.openAndSavePanelService'})
    # Looking one up: registered, but this system cannot launch a service process, so the client sees it unavailable (124),
    # and the trace says why.
    assert L.decode_dictionary(launchd.handle(dict(id=0x40000324, body=lookup, descriptors=[]))['body'])['error'] == 124
    assert services['com.apple.appkit.xpc.openAndSavePanelService']['lookups'] == 1
    assert launchd.kernel.records[-1]['action'] == 'pid-domain service not launchable here'
    # An unregistered name is still absent (error 124).
    absent = L.encode_dictionary({'type': L.UInt(7), 'handle': L.UInt(0), 'name': 'com.apple.spotlight.IndexAgent'})
    assert L.decode_dictionary(launchd.handle(dict(id=0x40000324, body=absent, descriptors=[]))['body'])['error'] == 124
    # A full image list (c12 sent hundreds of paths, over 16 KB out of line) decodes; the count is bounded by length.
    many = [f'/usr/lib/lib{i:04d}.dylib' for i in range(600)]
    assert L.decode_dictionary(launchd.handle(routine_800(many))['body'])['error'] == 0 and len(launchd.pid_domain_paths) >= 600
    # Routine 803, c13's exact bytes but with this test's pid: completes the registration; another shape stops.
    done = L.encode_dictionary({'handle': L.UInt(542), 'type': L.UInt(5)})
    assert L.decode_dictionary(launchd.handle(dict(id=0x40000323, body=done, descriptors=[]))['body'])['error'] == 0 and launchd.pid_domain_complete
    measured_803 = bytes.fromhex('435058400500000000f000002c0000000200000068616e646c650000004000003a020000000000007479706500000000004000000500000000000000')
    assert L.Launchd(Kernel(570)).handle(dict(id=0x40000323, body=measured_803, descriptors=[]))['id'] == 0x20000000
    try: launchd.handle(dict(id=0x40000323, body=measured_803, descriptors=[])); raise AssertionError('accepted another pid')
    except ValueError as error: assert '803' in str(error)
    # A path outside the measured image stops.
    try: launchd.handle(routine_800(['/tmp/x.app/Contents/MacOS/x'])); raise AssertionError('accepted')
    except ValueError as error: assert '/tmp/x.app' in str(error)
    print('arm64-launchd-pid-domain-test: ok')

if __name__ == '__main__':
    main()
