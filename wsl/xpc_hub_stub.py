class CoreDeviceXPCService:
    def __init__(self, service_name):
        self.service_name = service_name
    def handle_request(self, request):
        return {"status": "ok", "service": self.service_name}
