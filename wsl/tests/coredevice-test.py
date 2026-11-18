import unittest
from coredevice_shim import LocalDevice
class CoreDeviceTests(unittest.TestCase):
    def test_mock_device(self):
        dev = LocalDevice()
        self.assertEqual(dev.udid, "00008130-001615562E08801E")
        self.assertTrue(dev.trusted)
if __name__ == '__main__':
    unittest.main()
