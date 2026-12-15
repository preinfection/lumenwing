"""Guest idle-sleep assertions. The virtual Mac has no automatic sleep timer."""
import plistlib
import struct

NDR = bytes.fromhex("0000000001000000")


class PowerAssertions:
    LABEL='com.apple.PowerManagement.control'

    def __init__(self,kernel):
        self.active = {}
        self.next_id = 1
        self.port = kernel.new_port('service', receive=True, send=False, handler=self.handle)
        kernel._port(self.port)

    def handle(self,message):
        # IOKit 27.2 io_pm_assertion_create and io_pm_assertion_retain_release
        # consume 52-byte MIG success replies and 36-byte errors.
        routine = message['id']
        body = message['body']

        def reply(*words):
            return dict(id=routine + 100, body=NDR + struct.pack('<' + 'I'*len(words), *words))

        if routine == 73007:
            descriptors = message.get('descriptors', [])
            if len(descriptors) != 1 or descriptors[0].get('kind') != 'ool':
                return reply(4)
            data = descriptors[0]['data']
            if body != NDR + struct.pack('<I', len(data)) or not data.startswith(b'bplist00'):
                return reply(4)
            try:
                properties = plistlib.loads(data)
            except plistlib.InvalidFileException:
                return reply(4)
            if not isinstance(properties, dict):
                return reply(4)
            if properties.get('AssertType') != 'PreventUserIdleSystemSleep':
                return reply(0xe00002c7)  # kIOReturnUnsupported
            identifier = self.next_id
            self.next_id += 1
            self.active[identifier] = 1
            return reply(0, identifier, 0, 0, 0)
        if routine == 73009:
            if len(body) != 16 or body[:8] != NDR:
                return reply(4)
            identifier, delta = struct.unpack_from('<Ii', body, 8)
            if identifier not in self.active or delta not in (-1, 1):
                return reply(4)
            count = self.active[identifier] + delta
            if count:
                self.active[identifier] = count
            else:
                del self.active[identifier]
            return reply(0, count, 0, 0, 0)
        return reply(0xe00002c7)
