import unittest
from xpc_hub_stub import CoreDeviceXPCService
class CoreDeviceXPCTests(unittest.TestCase):
    def test_xpc_stub(self):
        service = CoreDeviceXPCService("com.apple.coredevice.deviced")
        resp = service.handle_request("get_devices")
        self.assertEqual(resp["status"], "ok")
if __name__ == '__main__':
    unittest.main()
