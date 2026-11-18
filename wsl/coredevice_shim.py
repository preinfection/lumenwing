import json
class DeviceToken:
    def __init__(self, udid): self.udid = udid
class LocalDevice:
    def __init__(self):
        self.udid = "00008130-001615562E08801E"
        self.name = "MacRun-iPhone-16-Pro"
        self.os = "27.0"
        self.trusted = True
        self.connected = True
class RemoteDevice:
    def __init__(self): self.local = LocalDevice()
class DeviceHubClient:
    def get_devices(self): return [RemoteDevice()]
class DVTCoreDeviceServicesClient:
    def get_device_services(self): return {}
