#!/usr/bin/env python3
"""Unit tests for `wsl/coredevice_shim.py` (no Darling runtime required)."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest

WSL_DIR = Path(__file__).resolve().parent.parent
if str(WSL_DIR) not in sys.path:
    sys.path.insert(0, str(WSL_DIR))

import coredevice_shim
from coredevice_shim import (
    DEFAULT_COREDEVICE_UUID,
    DEFAULT_IPHONE_UDID,
    DVTCoreDeviceServicesClient,
    DeviceHubClient,
    DeviceToken,
    LocalDevice,
    OBJC_SELECTOR_MAP,
    RemoteDevice,
    dispatch_objc_selector,
    is_coredevice_enabled,
)
import stub_flags


class CoreDeviceShimTests(unittest.TestCase):
    def setUp(self) -> None:
        DeviceHubClient.resetSharedClient()
        DVTCoreDeviceServicesClient.resetSharedInstance()

    def test_01_stub_flags_and_env_toggle(self) -> None:
        self.assertEqual(stub_flags.LUMENWING_COREDEVICE_STUB, 1)
        old = os.environ.pop("LUMENWING_COREDEVICE_STUB", None)
        try:
            self.assertTrue(is_coredevice_enabled())
            os.environ["LUMENWING_COREDEVICE_STUB"] = "0"
            self.assertFalse(is_coredevice_enabled())
            os.environ["LUMENWING_COREDEVICE_STUB"] = "1"
            self.assertTrue(is_coredevice_enabled())
        finally:
            if old is not None:
                os.environ["LUMENWING_COREDEVICE_STUB"] = old
            else:
                os.environ.pop("LUMENWING_COREDEVICE_STUB", None)

    def test_02_device_token_selectors(self) -> None:
        tok = dispatch_objc_selector(DeviceToken, "alloc")
        tok = dispatch_objc_selector(tok, "init")
        self.assertEqual(dispatch_objc_selector(tok, "identifier"), DEFAULT_IPHONE_UDID)
        self.assertEqual(dispatch_objc_selector(tok, "uuidString"), DEFAULT_COREDEVICE_UUID)
        self.assertTrue(dispatch_objc_selector(tok, "isValid"))

        custom = dispatch_objc_selector(tok, "initWithIdentifier:", "00008130-CUSTOM")
        self.assertEqual(custom.identifier(), "00008130-CUSTOM")
        self.assertEqual(custom.to_dict()["udid"], "00008130-CUSTOM")

    def test_03_mock_iphone_16_pro_local_device_fixture(self) -> None:
        dev = LocalDevice()
        self.assertEqual(dev.udid, DEFAULT_IPHONE_UDID)
        self.assertEqual(dev.deviceName(), "iPhone 16 Pro")
        self.assertEqual(dev.modelName(), "iPhone 16 Pro")
        self.assertEqual(dev.productType(), "iPhone17,1")
        self.assertEqual(dev.operatingSystemVersion(), "27.0")
        self.assertEqual(dev.buildVersion(), "24A335")
        self.assertEqual(dev.cpuArchitecture(), "arm64e")
        self.assertEqual(dev.platformIdentifier(), "com.apple.platform.iphoneos")
        self.assertTrue(dev.isConnected())
        self.assertTrue(dev.isTrusted())
        self.assertTrue(dev.isPaired())
        self.assertTrue(dev.isAvailableForDevelopment())
        self.assertEqual(dev.developerModeStatus(), "enabled")

    def test_04_remote_device_tunnel_and_xpc_schema(self) -> None:
        rdev = RemoteDevice()
        self.assertEqual(dispatch_objc_selector(rdev, "udid"), DEFAULT_IPHONE_UDID)
        self.assertEqual(dispatch_objc_selector(rdev, "name"), "iPhone 16 Pro")
        self.assertTrue(dispatch_objc_selector(rdev, "isUsableForDebugging"))
        tunnel = dispatch_objc_selector(rdev, "openTunnelWithError:")
        self.assertEqual(tunnel["state"], "established")
        self.assertIn("fd00:ec0d:16::1", rdev.remoteServiceDiscoveryAddress())

        xpc = rdev.to_xpc_dict()
        self.assertEqual(xpc["hardwareProperties"]["productType"], "iPhone17,1")
        self.assertEqual(xpc["deviceProperties"]["osVersionNumber"], "27.0")
        self.assertEqual(xpc["connectionProperties"]["pairingState"], "paired")

    def test_05_device_hub_client_enumeration_and_lookup(self) -> None:
        hub = dispatch_objc_selector(DeviceHubClient, "sharedClient")
        devices = dispatch_objc_selector(hub, "listDevicesWithError:")
        self.assertEqual(len(devices), 1)
        by_udid = dispatch_objc_selector(hub, "deviceForIdentifier:", DEFAULT_IPHONE_UDID)
        by_uuid = dispatch_objc_selector(hub, "deviceForIdentifier:", DEFAULT_COREDEVICE_UUID)
        self.assertIsNotNone(by_udid)
        self.assertIs(by_udid, by_uuid)
        self.assertIsNone(dispatch_objc_selector(hub, "deviceForIdentifier:", "NONEXISTENT"))

    def test_06_device_hub_observer_notifications_and_hotplug(self) -> None:
        hub = DeviceHubClient()
        events = []
        sub = hub.startObservingDevicesWithHandler_(lambda ev, d: events.append((ev, d.udid())))
        self.assertEqual(events, [("deviceAdded", DEFAULT_IPHONE_UDID)])

        hub.setDeviceConnected_(DEFAULT_IPHONE_UDID, False)
        self.assertEqual(len(hub.connectedDevices()), 0)
        hub.setDeviceConnected_(DEFAULT_IPHONE_UDID, True)
        self.assertEqual(len(hub.connectedDevices()), 1)
        self.assertEqual([e[0] for e in events], ["deviceAdded", "deviceRemoved", "deviceAdded"])

        self.assertTrue(hub.stopObservingDevicesWithToken_(sub))
        hub.setDeviceConnected_(DEFAULT_IPHONE_UDID, False)
        self.assertEqual(len(events), 3)

    def test_07_pair_and_unpair_transitions(self) -> None:
        hub = DeviceHubClient()
        self.assertTrue(hub.unpairDeviceWithIdentifier_(DEFAULT_IPHONE_UDID))
        self.assertEqual(len(hub.availableDevices()), 0)
        self.assertTrue(hub.pairDeviceWithIdentifier_(DEFAULT_IPHONE_UDID))
        self.assertEqual(len(hub.availableDevices()), 1)

    def test_08_dvt_coredevice_run_destinations(self) -> None:
        dvt = dispatch_objc_selector(DVTCoreDeviceServicesClient, "sharedInstance")
        self.assertTrue(dispatch_objc_selector(dvt, "isCoreDeviceAvailable"))
        dests = dispatch_objc_selector(dvt, "runDestinations")
        self.assertEqual(len(dests), 1)
        d0 = dests[0]
        self.assertEqual(d0["targetDeviceIdentifier"], DEFAULT_IPHONE_UDID)
        self.assertEqual(d0["name"], "iPhone 16 Pro")
        self.assertEqual(d0["operatingSystemVersion"], "27.0")
        self.assertTrue(d0["isEligible"])
        self.assertTrue(d0["isConcreteDevice"])

    def test_09_dvt_app_install_launch_and_terminate_lifecycle(self) -> None:
        hub = DeviceHubClient()
        dvt = DVTCoreDeviceServicesClient(hub)
        installed = dispatch_objc_selector(
            dvt,
            "installApplicationAtURL:onDevice:options:error:",
            "file:///Users/root/Build/Products/Debug-iphoneos/DemoApp.app",
            DEFAULT_IPHONE_UDID,
            {"CFBundleIdentifier": "com.preinfection.DemoApp", "CFBundleShortVersionString": "2.1"},
        )
        self.assertIsNotNone(installed)
        self.assertEqual(installed["bundleID"], "com.preinfection.DemoApp")

        launched = dispatch_objc_selector(
            dvt,
            "launchApplicationWithBundleIdentifier:onDevice:options:error:",
            "com.preinfection.DemoApp",
            DEFAULT_IPHONE_UDID,
            {"arguments": ["--uitest"]},
        )
        self.assertEqual(launched["state"], "running")
        pid = launched["pid"]
        self.assertGreater(pid, 4200)
        self.assertTrue(hub.deviceForIdentifier_(DEFAULT_IPHONE_UDID).terminateProcessWithPID_(pid))

    def test_10_dvt_assertions_and_ddi_mount(self) -> None:
        dvt = DVTCoreDeviceServicesClient(DeviceHubClient())
        self.assertTrue(dispatch_objc_selector(dvt, "mountDeveloperDiskImageForDevice:error:", DEFAULT_IPHONE_UDID))
        aid = dispatch_objc_selector(dvt, "acquireAssertionForDevice:reason:", DEFAULT_IPHONE_UDID, "DebugSession")
        self.assertTrue(aid)
        self.assertTrue(dispatch_objc_selector(dvt, "invalidateAssertion:", aid))
        self.assertFalse(dispatch_objc_selector(dvt, "invalidateAssertion:", aid))

    def test_11_selector_coverage_table_completeness(self) -> None:
        self.assertGreaterEqual(len(OBJC_SELECTOR_MAP), 80)
        import arm64_thunks_init  # noqa: F401
        self.assertTrue(coredevice_shim.register_coredevice_thunks())

    def test_12_token_copy_equality_and_transport_selectors(self) -> None:
        tok = DeviceToken()
        cloned = dispatch_objc_selector(tok, "copyWithZone:", None)
        self.assertTrue(dispatch_objc_selector(tok, "isEqualToToken:", cloned))
        self.assertEqual(dispatch_objc_selector(tok, "transportType"), "wired")
        self.assertFalse(dispatch_objc_selector(tok, "isWireless"))
        self.assertEqual(dispatch_objc_selector(tok, "dictionaryRepresentation")["udid"], DEFAULT_IPHONE_UDID)

    def test_13_local_device_hardware_storage_and_battery_selectors(self) -> None:
        dev = LocalDevice()
        self.assertEqual(dispatch_objc_selector(dev, "serialNumber"), "F2L16PRO27X")
        self.assertEqual(dispatch_objc_selector(dev, "deviceClass"), "iPhone")
        self.assertEqual(dispatch_objc_selector(dev, "deviceColor"), "natural-titanium")
        self.assertGreater(dispatch_objc_selector(dev, "totalDiskCapacity"), dispatch_objc_selector(dev, "availableDiskCapacity"))
        self.assertAlmostEqual(dispatch_objc_selector(dev, "batteryLevel"), 0.94)
        self.assertTrue(dispatch_objc_selector(dev, "isBatteryCharging"))
        self.assertFalse(dispatch_objc_selector(dev, "isPasscodeLocked"))
        self.assertEqual(dispatch_objc_selector(dev, "supportedDeviceFamilies"), [1])

    def test_14_remote_device_file_push_pull_debugserver_and_screenshot(self) -> None:
        rdev = RemoteDevice()
        pushed = dispatch_objc_selector(rdev, "pushFileAtPath:toDestinationPath:", "/tmp/a.txt", "/Documents/a.txt")
        self.assertGreater(pushed["bytesTransferred"], 0)
        pulled = dispatch_objc_selector(rdev, "pullFileAtRemotePath:toLocalPath:", "/Documents/a.txt", "/tmp/back.txt")
        self.assertIsNotNone(pulled)
        self.assertIsNone(dispatch_objc_selector(rdev, "pullFileAtRemotePath:toLocalPath:", "/missing", "/tmp/m"))

        dbg = dispatch_objc_selector(rdev, "startDebugServerForBundleID:", "com.preinfection.App")
        self.assertEqual(dbg["protocol"], "gdb-remote")
        png = dispatch_objc_selector(rdev, "takeScreenshotWithFormat:", "png")
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_15_device_hub_register_remove_and_platform_filtering(self) -> None:
        hub = DeviceHubClient()
        self.assertEqual(len(dispatch_objc_selector(hub, "wiredDevices")), 1)
        self.assertEqual(len(dispatch_objc_selector(hub, "wirelessDevices")), 0)
        self.assertEqual(len(dispatch_objc_selector(hub, "devicesForPlatform:", "com.apple.platform.iphoneos")), 1)

        extra = RemoteDevice(LocalDevice(udid="00008130-SECOND", coredevice_uuid="11111111-2222-3333-4444-555555555555"))
        extra.local.connection_type = "wifi"
        self.assertTrue(dispatch_objc_selector(hub, "registerDevice:", extra))
        self.assertEqual(len(dispatch_objc_selector(hub, "wirelessDevices")), 1)
        self.assertEqual(dispatch_objc_selector(hub, "refreshDevices"), 2)
        self.assertTrue(dispatch_objc_selector(hub, "removeDeviceWithIdentifier:", "00008130-SECOND"))
        self.assertEqual(dispatch_objc_selector(hub, "refreshDevices"), 1)

    def test_16_dvt_eligibility_screenshot_logs_transfer_and_debug_session(self) -> None:
        hub = DeviceHubClient()
        dvt = DVTCoreDeviceServicesClient(hub)
        self.assertEqual(len(dispatch_objc_selector(dvt, "eligibleRunDestinations")), 1)
        self.assertEqual(len(dispatch_objc_selector(dvt, "ineligibleRunDestinations")), 0)

        hub.unpairDeviceWithIdentifier_(DEFAULT_IPHONE_UDID)
        self.assertEqual(len(dispatch_objc_selector(dvt, "ineligibleRunDestinations")), 1)
        hub.pairDeviceWithIdentifier_(DEFAULT_IPHONE_UDID)

        png = dispatch_objc_selector(dvt, "copyScreenshotFromDevice:error:", DEFAULT_IPHONE_UDID)
        self.assertTrue(png and png.startswith(b"\x89PNG"))
        logs = dispatch_objc_selector(dvt, "fetchDeviceLogsForDevice:error:", DEFAULT_IPHONE_UDID)
        self.assertEqual(len(logs), 2)
        xfer = dispatch_objc_selector(
            dvt, "transferFileAtURL:toDevice:destinationPath:error:",
            "file:///tmp/test.xctestconfiguration", DEFAULT_IPHONE_UDID, "/tmp/test.xctestconfiguration"
        )
        self.assertIsNotNone(xfer)
        dbg = dispatch_objc_selector(dvt, "startDebugSessionForBundleID:onDevice:error:", "com.apple.Preferences", DEFAULT_IPHONE_UDID)
        self.assertEqual(dbg["status"], "listening")


if __name__ == "__main__":
    unittest.main(verbosity=2)
