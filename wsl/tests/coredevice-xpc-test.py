#!/usr/bin/env python3
"""Unit and Mach/XPC v5 wire tests for `wsl/xpc_hub_stub.py`."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

WSL_DIR = Path(__file__).resolve().parent.parent
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

from coredevice_shim import DEFAULT_IPHONE_UDID, DeviceHubClient
from xpc_hub_stub import COREDEVICE_XPC_SERVICES, CoreDeviceXPCHub, CoreDeviceXPCService, register_launchd_hooks


class CoreDeviceXPCHubTests(unittest.TestCase):
    def setUp(self) -> None:
        self.hub_client = DeviceHubClient()
        self.xpc_hub = CoreDeviceXPCHub(hub_client=self.hub_client)

    def test_01_all_required_xpc_services_registered(self) -> None:
        self.assertIn("com.apple.coredevice.deviced", COREDEVICE_XPC_SERVICES)
        self.assertIn("com.apple.dt.CoreDeviceService", COREDEVICE_XPC_SERVICES)
        for svc in COREDEVICE_XPC_SERVICES:
            resp = self.xpc_hub.dispatch(svc, {"command": "ping"})
            self.assertEqual(resp["status"], "ok")
            self.assertEqual(resp["error"], 0)

    def test_02_deviced_list_devices_returns_iphone_16_pro(self) -> None:
        resp = self.xpc_hub.dispatch("com.apple.coredevice.deviced", {"command": "listDevices"})
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(len(resp["devices"]), 1)
        dev = resp["devices"][0]
        self.assertEqual(dev["udid"], DEFAULT_IPHONE_UDID)
        self.assertEqual(dev["name"], "iPhone 16 Pro")
        self.assertEqual(dev["deviceProperties"]["osVersionNumber"], "27.0")
        self.assertTrue(dev["trusted"])
        self.assertTrue(dev["connected"])

    def test_03_coredevice_service_get_device_info_and_unknown_udid(self) -> None:
        ok_resp = self.xpc_hub.dispatch(
            "com.apple.dt.CoreDeviceService",
            {"command": "getDeviceInfo", "udid": DEFAULT_IPHONE_UDID},
        )
        self.assertEqual(ok_resp["status"], "ok")
        self.assertEqual(ok_resp["device"]["hardwareProperties"]["productType"], "iPhone17,1")

        bad_resp = self.xpc_hub.dispatch(
            "com.apple.dt.CoreDeviceService",
            {"command": "getDeviceInfo", "udid": "00000000-DEAD"},
        )
        self.assertEqual(bad_resp["status"], "error")
        self.assertEqual(bad_resp["error"], 404)

    def test_04_usbmuxd_attached_device_list_compat(self) -> None:
        resp = self.xpc_hub.dispatch("com.apple.usbmuxd", {"MessageType": "ListDevices"})
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(len(resp["DeviceList"]), 1)
        self.assertEqual(resp["DeviceList"][0]["Properties"]["SerialNumber"], DEFAULT_IPHONE_UDID)

    def test_05_xpc_install_list_launch_terminate_and_uninstall_app(self) -> None:
        svc = CoreDeviceXPCService("com.apple.dt.CoreDeviceService", hub_client=self.hub_client)
        inst = svc.handle_request({
            "command": "installApp",
            "udid": DEFAULT_IPHONE_UDID,
            "bundlePath": "/tmp/SwiftUIApp.app",
            "CFBundleIdentifier": "com.macrun.SwiftUIApp",
        })
        self.assertEqual(inst["status"], "ok")
        self.assertEqual(inst["installedApp"]["bundleID"], "com.macrun.SwiftUIApp")

        listed = svc.handle_request({"command": "listApps", "udid": DEFAULT_IPHONE_UDID})
        bundle_ids = [a["bundleID"] for a in listed["apps"]]
        self.assertIn("com.macrun.SwiftUIApp", bundle_ids)

        launched = svc.handle_request({
            "command": "launchApp",
            "udid": DEFAULT_IPHONE_UDID,
            "bundleID": "com.macrun.SwiftUIApp",
        })
        self.assertEqual(launched["status"], "ok")
        pid = launched["process"]["pid"]

        term = svc.handle_request({"command": "terminateApp", "udid": DEFAULT_IPHONE_UDID, "pid": pid})
        self.assertTrue(term["terminated"])

        uninst = svc.handle_request({
            "command": "uninstallApp",
            "udid": DEFAULT_IPHONE_UDID,
            "bundleID": "com.macrun.SwiftUIApp",
        })
        self.assertTrue(uninst["removed"])

    def test_06_xpc_tunnel_ddi_assertion_and_event_subscription(self) -> None:
        svc = CoreDeviceXPCService("com.apple.coredevice.deviced", hub_client=self.hub_client)
        tun = svc.handle_request({"command": "openTunnel", "udid": DEFAULT_IPHONE_UDID})
        self.assertEqual(tun["tunnel"]["state"], "established")

        ddi = svc.handle_request({"command": "mountDDI", "udid": DEFAULT_IPHONE_UDID})
        self.assertTrue(ddi["ddiMounted"])

        asrt = svc.handle_request({"command": "acquireAssertion", "reason": "XcodeRun"})
        self.assertTrue(asrt["assertionID"])

        sub = svc.handle_request({"command": "subscribeDeviceEvents"})
        self.assertTrue(sub["subscriptionID"].startswith("sub-"))
        self.assertEqual(len(sub["initialDevices"]), 1)

    def test_07_unknown_xpc_probe_returns_graceful_ok(self) -> None:
        resp = self.xpc_hub.dispatch(
            "com.apple.coredevice.deviced",
            {"command": "futureXcode28CapabilityProbe"},
        )
        self.assertEqual(resp["status"], "ok")
        self.assertEqual(resp["error"], 0)
        self.assertEqual(resp["handledCommand"], "futureXcode28CapabilityProbe")

    def test_08_real_mach_xpc_v5_wire_handshake_and_roundtrip(self) -> None:
        """Verify end-to-end XPC v5 binary encoding, w00t peer handshake, and Launchd lookup."""
        import arm64_launchd
        import arm64_xpc_peer

        class MockMachKernel:
            SELF = 1
            daemon_audit = None

            def __init__(self) -> None:
                self.ports = {}
                self.special_ports = {}
                self.records = []
                self._next_port = 0x100

            def new_port(self, kind: str, **attrs) -> int:
                p = self._next_port
                self._next_port += 1
                self.ports[p] = {"kind": kind, **attrs}
                return p

            def _port(self, _name: int) -> None:
                pass

            def _copyout_right(self, _right) -> None:
                pass

            def port_deallocate(self, _task: int, name: int) -> None:
                self.ports.pop(name, None)

            def record(self, item) -> None:
                self.records.append(item)

        register_launchd_hooks()
        kernel = MockMachKernel()
        launchd = arm64_launchd.Launchd(kernel)
        hub = CoreDeviceXPCHub(kernel, hub_client=self.hub_client)
        launchd.coredevice_hub = hub
        launchd.services.update(hub.service_ports())

        for svc_name in ("com.apple.coredevice.deviced", "com.apple.dt.CoreDeviceService"):
            self.assertIn(svc_name, launchd.services)

        listener = hub.listeners["com.apple.coredevice.deviced"]
        server_recv = kernel.new_port("guest", receive=True, send=True)
        client_reply = kernel.new_port("guest", receive=True, send=True)

        # 1. Perform libxpc w00t peer handshake
        handshake_msg = {
            "id": arm64_xpc_peer.W00T,
            "body": b"",
            "descriptors": [
                {"kind": "port", "name": server_recv, "disposition": 16},
                {"kind": "port", "name": client_reply, "disposition": 17},
            ],
        }
        self.assertIsNone(listener.handshake(handshake_msg))
        self.assertIn(server_recv, listener.connections)

        # 2. Send binary XPC v5 `listDevices` request and decode binary XPC v5 reply
        req_body, req_ports = arm64_xpc_peer.encode({"command": "listDevices"})
        raw_reply = listener.deliver(
            server_recv,
            {"id": 0x10000000, "remote": client_reply, "body": req_body, "descriptors": req_ports},
        )
        self.assertIsNotNone(raw_reply)
        decoded = arm64_xpc_peer.decode(raw_reply["body"], raw_reply["descriptors"])
        self.assertEqual(decoded["status"], "ok")
        self.assertEqual(decoded["error"], 0)
        self.assertEqual(len(decoded["devices"]), 1)
        self.assertEqual(decoded["devices"][0]["udid"], DEFAULT_IPHONE_UDID)
        self.assertEqual(decoded["devices"][0]["name"], "iPhone 16 Pro")

    def test_09_xpc_file_push_and_pull_roundtrip(self) -> None:
        push = self.xpc_hub.dispatch(
            "com.apple.dt.CoreDeviceService",
            {"command": "pushFile", "sourcePath": "/tmp/payload.plist", "destinationPath": "/Documents/payload.plist"},
        )
        self.assertEqual(push["status"], "ok")
        pull = self.xpc_hub.dispatch(
            "com.apple.dt.CoreDeviceService",
            {"command": "pullFile", "remotePath": "/Documents/payload.plist", "localPath": "/tmp/out.plist"},
        )
        self.assertEqual(pull["status"], "ok")
        self.assertEqual(pull["pull"]["contentTag"], "staged:/tmp/payload.plist")

    def test_10_xpc_screenshot_and_debug_server(self) -> None:
        shot = self.xpc_hub.dispatch("com.apple.coredevice.deviced", {"command": "takeScreenshot"})
        self.assertEqual(shot["status"], "ok")
        self.assertTrue(shot["pngBytes"].startswith(b"\x89PNG"))

        dbg = self.xpc_hub.dispatch(
            "com.apple.dt.CoreDeviceService",
            {"command": "startDebugServer", "bundleID": "com.preinfection.App"},
        )
        self.assertEqual(dbg["status"], "ok")
        self.assertEqual(dbg["debugSession"]["protocol"], "gdb-remote")

    def test_11_xpc_diagnostics_and_battery_status(self) -> None:
        diag = self.xpc_hub.dispatch("com.apple.coredevice.deviced", {"command": "copyDiagnostics"})
        self.assertEqual(diag["status"], "ok")
        self.assertGreaterEqual(len(diag["logPaths"]), 2)

        bat = self.xpc_hub.dispatch("com.apple.coredevice.deviced", {"command": "batteryStatus"})
        self.assertEqual(bat["status"], "ok")
        self.assertEqual(bat["batteryLevel"], 94)
        self.assertTrue(bat["isCharging"])

    def test_12_unregistered_service_returns_xpc_124(self) -> None:
        miss = self.xpc_hub.dispatch("com.apple.nonexistent.service", {"command": "ping"})
        self.assertEqual(miss["status"], "error")
        self.assertEqual(miss["error"], 124)


if __name__ == "__main__":
    unittest.main(verbosity=2)
