"""CoreDevice Objective-C / DVT client shim and mock iPhone 16 Pro fixture.

Provides pure-Python + Objective-C selector-compatible implementations of:
  - DeviceToken
  - LocalDevice
  - RemoteDevice
  - DeviceHubClient
  - DVTCoreDeviceServicesClient

Exposes one connected, paired, trusted physical iOS 27.0 device ("iPhone 16 Pro",
UDID 00008130-001615562E08801E) so Xcode's run-destination / connected-devices
picker populates cleanly without requiring USB/usbmux hardware or Apple's
privileged CoreDevice daemon.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
import sys
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

DEFAULT_IPHONE_UDID = "00008130-001615562E08801E"
DEFAULT_COREDEVICE_UUID = "8D3A16B0-27B2-4F90-9A16-001615562E08"
DEFAULT_ECID = 0x001615562E08801E
DEFAULT_DEVICE_NAME = "iPhone 16 Pro"
DEFAULT_MODEL_NAME = "iPhone 16 Pro"
DEFAULT_PRODUCT_TYPE = "iPhone17,1"
DEFAULT_HARDWARE_MODEL = "D93AP"
DEFAULT_OS_VERSION = "27.0"
DEFAULT_BUILD_VERSION = "24A335"
DEFAULT_CPU_ARCH = "arm64e"
DEFAULT_PLATFORM_ID = "com.apple.platform.iphoneos"


def is_coredevice_enabled() -> bool:
    """Return True when CoreDevice stubbing is enabled via env or `stub_flags`."""
    env = os.environ.get("LUMENWING_COREDEVICE_STUB")
    if env is not None:
        return env.strip().lower() not in ("0", "false", "no", "off", "")
    try:
        import stub_flags
        return bool(getattr(stub_flags, "LUMENWING_COREDEVICE_STUB", 0))
    except ImportError:
        return True


@dataclass(frozen=True)
class DeviceToken:
    """Opaque CoreDevice identifier token (`CoreDevice.DeviceToken`)."""

    udid: str = DEFAULT_IPHONE_UDID
    coredevice_uuid: str = DEFAULT_COREDEVICE_UUID
    token_type: str = "physical-usb"

    @classmethod
    def alloc(cls) -> "DeviceToken":
        return cls()

    def init(self) -> "DeviceToken":
        return self

    def initWithIdentifier_(self, identifier: str) -> "DeviceToken":
        return DeviceToken(udid=str(identifier), coredevice_uuid=self.coredevice_uuid)

    def identifier(self) -> str:
        return self.udid

    def uuidString(self) -> str:
        return self.coredevice_uuid

    def stringValue(self) -> str:
        return self.udid

    def isValid(self) -> bool:
        return bool(self.udid and self.coredevice_uuid)

    def description(self) -> str:
        return f"<DeviceToken udid={self.udid} uuid={self.coredevice_uuid} type={self.token_type}>"

    def copyWithZone_(self, _zone: Any = None) -> "DeviceToken":
        return DeviceToken(udid=self.udid, coredevice_uuid=self.coredevice_uuid, token_type=self.token_type)

    def isEqualToToken_(self, other: Any) -> bool:
        return isinstance(other, DeviceToken) and self.udid == other.udid and self.coredevice_uuid == other.coredevice_uuid

    def platformIdentifier(self) -> str:
        return DEFAULT_PLATFORM_ID

    def transportType(self) -> str:
        return "wired" if "usb" in self.token_type else "wireless"

    def isWireless(self) -> bool:
        return "wifi" in self.token_type or "wireless" in self.token_type

    def dictionaryRepresentation(self) -> Dict[str, Any]:
        return self.to_dict()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "udid": self.udid,
            "identifier": self.coredevice_uuid,
            "tokenType": self.token_type,
        }


@dataclass
class InstalledAppRecord:
    bundle_id: str
    bundle_path: str
    version: str = "1.0"
    display_name: str = ""
    last_pid: int = 0
    running: bool = False


class LocalDevice:
    """Host-side representation of a locally attached iOS device (`CoreDevice.LocalDevice`)."""

    def __init__(
        self,
        udid: str = DEFAULT_IPHONE_UDID,
        coredevice_uuid: str = DEFAULT_COREDEVICE_UUID,
        name: str = DEFAULT_DEVICE_NAME,
        os_version: str = DEFAULT_OS_VERSION,
        build_version: str = DEFAULT_BUILD_VERSION,
        product_type: str = DEFAULT_PRODUCT_TYPE,
        model_name: str = DEFAULT_MODEL_NAME,
        hardware_model: str = DEFAULT_HARDWARE_MODEL,
        cpu_architecture: str = DEFAULT_CPU_ARCH,
        trusted: bool = True,
        connected: bool = True,
        paired: bool = True,
    ) -> None:
        self.udid = udid
        self.coredevice_uuid = coredevice_uuid
        self.ecid = DEFAULT_ECID
        self.name = name
        self.os = os_version
        self.os_version = os_version
        self.build_version = build_version
        self.product_type = product_type
        self.model_name = model_name
        self.hardware_model = hardware_model
        self.cpu_architecture = cpu_architecture
        self.platform_identifier = DEFAULT_PLATFORM_ID
        self.trusted = trusted
        self.connected = connected
        self.paired = paired
        self.developer_mode_enabled = True
        self.ddi_mounted = True
        self.connection_type = "usb"
        self.companion_link_state = "ready"
        self.token = DeviceToken(udid=udid, coredevice_uuid=coredevice_uuid)
        self._next_pid = 4200
        self.installed_apps: Dict[str, InstalledAppRecord] = {
            "com.apple.Preferences": InstalledAppRecord(
                bundle_id="com.apple.Preferences",
                bundle_path="/Applications/Preferences.app",
                version="27.0",
                display_name="Settings",
            )
        }

    @classmethod
    def alloc(cls) -> "LocalDevice":
        return cls()

    def init(self) -> "LocalDevice":
        return self

    # Objective-C property / selector accessors hit by DVTCoreDevice / IDEiOSSupportCore
    def identifier(self) -> str:
        return self.coredevice_uuid

    def deviceIdentifier(self) -> str:
        return self.udid

    def uniqueDeviceID(self) -> str:
        return self.udid

    def deviceToken(self) -> DeviceToken:
        return self.token

    def deviceName(self) -> str:
        return self.name

    def modelName(self) -> str:
        return self.model_name

    def productType(self) -> str:
        return self.product_type

    def hardwareModel(self) -> str:
        return self.hardware_model

    def operatingSystemVersion(self) -> str:
        return self.os_version

    def productVersion(self) -> str:
        return self.os_version

    def buildVersion(self) -> str:
        return self.build_version

    def cpuArchitecture(self) -> str:
        return self.cpu_architecture

    def nativeArchitecture(self) -> str:
        return self.cpu_architecture

    def platformIdentifier(self) -> str:
        return self.platform_identifier

    def connectionType(self) -> str:
        return self.connection_type

    def isConnected(self) -> bool:
        return self.connected

    def isTrusted(self) -> bool:
        return self.trusted

    def isPaired(self) -> bool:
        return self.paired

    def isAvailableForDevelopment(self) -> bool:
        return bool(self.connected and self.trusted and self.paired and self.developer_mode_enabled)

    def developerModeStatus(self) -> str:
        return "enabled" if self.developer_mode_enabled else "disabled"

    def isDeveloperDiskImageMounted(self) -> bool:
        return self.ddi_mounted

    def serialNumber(self) -> str:
        return "F2L16PRO27X"

    def wifiMACAddress(self) -> str:
        return "a4:83:e7:16:27:01"

    def bluetoothMACAddress(self) -> str:
        return "a4:83:e7:16:27:02"

    def deviceClass(self) -> str:
        return "iPhone"

    def deviceColor(self) -> str:
        return "natural-titanium"

    def totalDiskCapacity(self) -> int:
        return 256 * 1024 * 1024 * 1024

    def availableDiskCapacity(self) -> int:
        return 184 * 1024 * 1024 * 1024

    def batteryLevel(self) -> float:
        return 0.94

    def isBatteryCharging(self) -> bool:
        return True

    def isPasscodeLocked(self) -> bool:
        return False

    def supportedDeviceFamilies(self) -> List[int]:
        return [1]  # UIDeviceFamilyiPhone = 1

    def to_xpc_dict(self) -> Dict[str, Any]:
        """Serialize to CoreDevice's canonical XPC / devicectl dictionary schema."""
        return {
            "identifier": self.coredevice_uuid,
            "udid": self.udid,
            "ecid": self.ecid,
            "name": self.name,
            "connectionProperties": {
                "transportType": "wired",
                "tunnelState": "connected" if self.connected else "disconnected",
                "pairingState": "paired" if self.paired else "unpaired",
                "isMobileDeviceOnly": False,
            },
            "deviceProperties": {
                "name": self.name,
                "osVersionNumber": self.os_version,
                "osBuildUpdate": self.build_version,
                "ddiServicesAvailable": self.ddi_mounted,
                "developerModeStatus": self.developerModeStatus(),
                "bootState": "booted",
            },
            "hardwareProperties": {
                "deviceType": "iPhone",
                "marketingName": self.model_name,
                "productType": self.product_type,
                "hardwareModel": self.hardware_model,
                "cpuArchitecture": self.cpu_architecture,
                "supportedCPUTypes": ["arm64e", "arm64"],
                "platform": "iOS",
                "udid": self.udid,
                "ecid": self.ecid,
                "reality": "physical",
            },
            "visibilityClass": "default",
            "trusted": self.trusted,
            "connected": self.connected,
            "paired": self.paired,
        }


class RemoteDevice:
    """CoreDevice tunnel / remote-control wrapper around a `LocalDevice` (`CoreDevice.RemoteDevice`)."""

    def __init__(self, local: Optional[LocalDevice] = None) -> None:
        self.local: LocalDevice = local or LocalDevice()
        self.tunnel_ip: str = "fd00:ec0d:16::1"
        self.tunnel_port: int = 58783
        self.rsd_port: int = 62078

    @classmethod
    def alloc(cls) -> "RemoteDevice":
        return cls()

    def init(self) -> "RemoteDevice":
        return self

    def localDevice(self) -> LocalDevice:
        return self.local

    def deviceToken(self) -> DeviceToken:
        return self.local.deviceToken()

    def identifier(self) -> str:
        return self.local.identifier()

    def udid(self) -> str:
        return self.local.udid

    def name(self) -> str:
        return self.local.name

    def operatingSystemVersion(self) -> str:
        return self.local.operatingSystemVersion()

    def buildVersion(self) -> str:
        return self.local.buildVersion()

    def productType(self) -> str:
        return self.local.productType()

    def modelName(self) -> str:
        return self.local.modelName()

    def cpuArchitecture(self) -> str:
        return self.local.cpuArchitecture()

    def platformIdentifier(self) -> str:
        return self.local.platformIdentifier()

    def isConnected(self) -> bool:
        return self.local.isConnected()

    def isTrusted(self) -> bool:
        return self.local.isTrusted()

    def isPaired(self) -> bool:
        return self.local.isPaired()

    def isUsableForDebugging(self) -> bool:
        return self.local.isAvailableForDevelopment()

    def remoteServiceDiscoveryAddress(self) -> str:
        return f"[{self.tunnel_ip}]:{self.rsd_port}"

    def openTunnelWithError_(self) -> Dict[str, Any]:
        return {
            "tunnelIP": self.tunnel_ip,
            "tunnelPort": self.tunnel_port,
            "rsdPort": self.rsd_port,
            "interfaceName": "utun6",
            "state": "established",
        }

    def installApplicationAtPath_options_(
        self,
        bundle_path: str,
        options: Optional[Dict[str, Any]] = None,
    ) -> InstalledAppRecord:
        opts = options or {}
        bundle_id = str(opts.get("CFBundleIdentifier") or opts.get("bundleID") or os.path.basename(bundle_path).replace(".app", ""))
        if "." not in bundle_id:
            bundle_id = f"com.macrun.{bundle_id}"
        rec = InstalledAppRecord(
            bundle_id=bundle_id,
            bundle_path=bundle_path,
            version=str(opts.get("CFBundleShortVersionString", "1.0")),
            display_name=str(opts.get("CFBundleDisplayName", bundle_id.split(".")[-1])),
        )
        self.local.installed_apps[bundle_id] = rec
        return rec

    def launchApplicationWithBundleID_arguments_(
        self,
        bundle_id: str,
        arguments: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        _ = arguments
        rec = self.local.installed_apps.get(bundle_id)
        if rec is None:
            rec = InstalledAppRecord(bundle_id=bundle_id, bundle_path=f"/private/var/containers/Bundle/Application/{bundle_id}.app")
            self.local.installed_apps[bundle_id] = rec
        self.local._next_pid += 1
        rec.last_pid = self.local._next_pid
        rec.running = True
        return {
            "pid": rec.last_pid,
            "bundleID": rec.bundle_id,
            "state": "running",
            "executableURL": f"file://{rec.bundle_path}",
        }

    def terminateProcessWithPID_(self, pid: int) -> bool:
        for rec in self.local.installed_apps.values():
            if rec.last_pid == pid and rec.running:
                rec.running = False
                return True
        return False

    def runningProcesses(self) -> List[Dict[str, Any]]:
        procs = [{"pid": 1, "name": "launchd", "bundleID": ""}]
        for rec in self.local.installed_apps.values():
            if rec.running and rec.last_pid > 0:
                procs.append({"pid": rec.last_pid, "name": rec.display_name or rec.bundle_id, "bundleID": rec.bundle_id})
        return procs

    def installedApplicationForBundleID_(self, bundle_id: str) -> Optional[Dict[str, Any]]:
        rec = self.local.installed_apps.get(bundle_id)
        if rec is None:
            return None
        return {
            "bundleID": rec.bundle_id,
            "bundlePath": rec.bundle_path,
            "version": rec.version,
            "running": rec.running,
        }

    def pushFileAtPath_toDestinationPath_(self, local_path: str, remote_path: str) -> Dict[str, Any]:
        files = getattr(self, "_virtual_files", None)
        if files is None:
            files = {}
            self._virtual_files = files
        files[remote_path] = f"staged:{local_path}"
        return {"source": local_path, "destination": remote_path, "bytesTransferred": len(local_path) + 64}

    def pullFileAtRemotePath_toLocalPath_(self, remote_path: str, local_path: str) -> Optional[Dict[str, Any]]:
        files = getattr(self, "_virtual_files", {})
        if remote_path not in files:
            return None
        return {"remotePath": remote_path, "localPath": local_path, "contentTag": files[remote_path]}

    def startDebugServerForBundleID_(self, bundle_id: str) -> Dict[str, Any]:
        return {
            "bundleID": bundle_id,
            "debugServerAddress": f"[{self.tunnel_ip}]:59912",
            "protocol": "gdb-remote",
            "status": "listening",
        }

    def copyDiagnosticLogsWithError_(self) -> List[str]:
        return [
            "/private/var/mobile/Library/Logs/CrashReporter/DiagnosticLogs/sysdiagnose_stub.log",
            "/private/var/logs/CoreDevice/deviced_session.log",
        ]

    def takeScreenshotWithFormat_(self, fmt: str = "png") -> bytes:
        _ = fmt
        # Minimal valid 1x1 PNG signature + IHDR + IEND
        return (
            b"\x89PNG\r\n\x1a\n"
            b"\x00\x00\x00\x0dIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
            b"\x00\x00\x00\x00IEND\xaeB`\x82"
        )

    def to_xpc_dict(self) -> Dict[str, Any]:
        payload = self.local.to_xpc_dict()
        payload["remoteTunnel"] = self.openTunnelWithError_()
        return payload


class DeviceHubClient:
    """CoreDevice `DeviceHubClient` singleton tracking attached `RemoteDevice`s and observers."""

    _shared_lock = threading.Lock()
    _shared_instance: Optional["DeviceHubClient"] = None

    def __init__(self, devices: Optional[List[RemoteDevice]] = None) -> None:
        self._lock = threading.RLock()
        self._devices: List[RemoteDevice] = list(devices) if devices is not None else [RemoteDevice()]
        self._observers: Dict[str, Callable[[str, RemoteDevice], None]] = {}
        self.call_log: List[Tuple[str, Any]] = []

    @classmethod
    def sharedClient(cls) -> "DeviceHubClient":
        with cls._shared_lock:
            if cls._shared_instance is None:
                cls._shared_instance = cls()
            return cls._shared_instance

    @classmethod
    def resetSharedClient(cls) -> None:
        with cls._shared_lock:
            cls._shared_instance = None

    def _record(self, selector: str, detail: Any = None) -> None:
        self.call_log.append((selector, detail))

    def get_devices(self) -> List[RemoteDevice]:
        self._record("get_devices", len(self._devices))
        with self._lock:
            return list(self._devices)

    def devices(self) -> List[RemoteDevice]:
        self._record("devices", len(self._devices))
        with self._lock:
            return list(self._devices)

    def connectedDevices(self) -> List[RemoteDevice]:
        with self._lock:
            res = [d for d in self._devices if d.isConnected()]
        self._record("connectedDevices", len(res))
        return res

    def availableDevices(self) -> List[RemoteDevice]:
        with self._lock:
            res = [d for d in self._devices if d.isUsableForDebugging()]
        self._record("availableDevices", len(res))
        return res

    def listDevicesWithError_(self) -> List[RemoteDevice]:
        self._record("listDevicesWithError:", len(self._devices))
        with self._lock:
            return list(self._devices)

    def deviceForIdentifier_(self, identifier: str) -> Optional[RemoteDevice]:
        self._record("deviceForIdentifier:", identifier)
        with self._lock:
            for dev in self._devices:
                if identifier in (dev.udid(), dev.identifier(), dev.deviceToken().udid):
                    return dev
        return None

    def deviceForToken_(self, token: DeviceToken) -> Optional[RemoteDevice]:
        if token is None:
            return None
        return self.deviceForIdentifier_(token.udid)

    def startObservingDevicesWithHandler_(
        self,
        handler: Callable[[str, RemoteDevice], None],
    ) -> str:
        sub_id = str(uuid.uuid4())
        with self._lock:
            self._observers[sub_id] = handler
            snapshot = list(self._devices)
        self._record("startObservingDevicesWithHandler:", sub_id)
        for dev in snapshot:
            if dev.isConnected():
                handler("deviceAdded", dev)
        return sub_id

    def stopObservingDevicesWithToken_(self, sub_id: str) -> bool:
        self._record("stopObservingDevicesWithToken:", sub_id)
        with self._lock:
            return self._observers.pop(sub_id, None) is not None

    def pairDeviceWithIdentifier_(self, identifier: str) -> bool:
        self._record("pairDeviceWithIdentifier:", identifier)
        dev = self.deviceForIdentifier_(identifier)
        if dev is None:
            return False
        dev.local.paired = True
        dev.local.trusted = True
        self._notify("deviceUpdated", dev)
        return True

    def unpairDeviceWithIdentifier_(self, identifier: str) -> bool:
        self._record("unpairDeviceWithIdentifier:", identifier)
        dev = self.deviceForIdentifier_(identifier)
        if dev is None:
            return False
        dev.local.paired = False
        self._notify("deviceUpdated", dev)
        return True

    def setDeviceConnected_(self, identifier: str, connected: bool) -> bool:
        dev = self.deviceForIdentifier_(identifier)
        if dev is None:
            return False
        dev.local.connected = bool(connected)
        self._notify("deviceAdded" if connected else "deviceRemoved", dev)
        return True

    def wiredDevices(self) -> List[RemoteDevice]:
        with self._lock:
            res = [d for d in self._devices if d.isConnected() and d.local.connectionType() == "usb"]
        self._record("wiredDevices", len(res))
        return res

    def wirelessDevices(self) -> List[RemoteDevice]:
        with self._lock:
            res = [d for d in self._devices if d.isConnected() and d.local.connectionType() != "usb"]
        self._record("wirelessDevices", len(res))
        return res

    def devicesForPlatform_(self, platform_id: str) -> List[RemoteDevice]:
        with self._lock:
            res = [d for d in self._devices if d.platformIdentifier() == platform_id]
        self._record("devicesForPlatform:", platform_id)
        return res

    def refreshDevices(self) -> int:
        with self._lock:
            cnt = len(self._devices)
        self._record("refreshDevices", cnt)
        return cnt

    def registerDevice_(self, device: RemoteDevice) -> bool:
        if device is None:
            return False
        with self._lock:
            for existing in self._devices:
                if existing.udid() == device.udid():
                    return False
            self._devices.append(device)
        self._record("registerDevice:", device.udid())
        self._notify("deviceAdded", device)
        return True

    def removeDeviceWithIdentifier_(self, identifier: str) -> bool:
        with self._lock:
            for idx, existing in enumerate(self._devices):
                if identifier in (existing.udid(), existing.identifier()):
                    removed = self._devices.pop(idx)
                    self._record("removeDeviceWithIdentifier:", identifier)
                    self._notify("deviceRemoved", removed)
                    return True
        return False

    def _notify(self, event: str, dev: RemoteDevice) -> None:
        with self._lock:
            handlers = list(self._observers.values())
        for cb in handlers:
            cb(event, dev)


class DVTCoreDeviceServicesClient:
    """Xcode DVTFoundation / IDEiOSSupportCore bridge (`DVTCoreDeviceServicesClient`)."""

    _shared_lock = threading.Lock()
    _shared_instance: Optional["DVTCoreDeviceServicesClient"] = None

    def __init__(self, hub_client: Optional[DeviceHubClient] = None) -> None:
        self.hub_client: DeviceHubClient = hub_client or DeviceHubClient.sharedClient()
        self._active_assertions: Dict[str, Dict[str, Any]] = {}
        self.call_log: List[Tuple[str, Any]] = []

    @classmethod
    def sharedInstance(cls) -> "DVTCoreDeviceServicesClient":
        with cls._shared_lock:
            if cls._shared_instance is None:
                cls._shared_instance = cls()
            return cls._shared_instance

    @classmethod
    def resetSharedInstance(cls) -> None:
        with cls._shared_lock:
            cls._shared_instance = None

    def _record(self, selector: str, detail: Any = None) -> None:
        self.call_log.append((selector, detail))

    def isCoreDeviceAvailable(self) -> bool:
        self._record("isCoreDeviceAvailable", True)
        return True

    def serviceVersion(self) -> str:
        self._record("serviceVersion", "397.27.0")
        return "397.27.0"

    def get_device_services(self) -> Dict[str, Any]:
        self._record("get_device_services")
        return {
            dev.udid(): {
                "device": dev.to_xpc_dict(),
                "services": [
                    "com.apple.coredevice.service.appinstallation",
                    "com.apple.coredevice.service.processcontrol",
                    "com.apple.coredevice.service.diagnostics",
                    "com.apple.coredevice.service.filetransfer",
                    "com.apple.debugserver.DVTSecureSocketProxy",
                ],
            }
            for dev in self.hub_client.connectedDevices()
        }

    def runDestinations(self) -> List[Dict[str, Any]]:
        """Format run destinations as expected by Xcode's `IDERunDestinationManager`."""
        self._record("runDestinations")
        destinations = []
        for dev in self.hub_client.connectedDevices():
            destinations.append({
                "targetDeviceIdentifier": dev.udid(),
                "coreDeviceIdentifier": dev.identifier(),
                "name": dev.name(),
                "modelName": dev.modelName(),
                "productType": dev.productType(),
                "operatingSystemVersion": dev.operatingSystemVersion(),
                "buildVersion": dev.buildVersion(),
                "architecture": dev.cpuArchitecture(),
                "platform": dev.platformIdentifier(),
                "isEligible": dev.isUsableForDebugging(),
                "isConnected": dev.isConnected(),
                "isTrusted": dev.isTrusted(),
                "isConcreteDevice": True,
            })
        return destinations

    def mountDeveloperDiskImageForDevice_error_(self, identifier: str) -> bool:
        self._record("mountDeveloperDiskImageForDevice:error:", identifier)
        dev = self.hub_client.deviceForIdentifier_(identifier)
        if dev is None:
            return False
        dev.local.ddi_mounted = True
        return True

    def installApplicationAtURL_onDevice_options_error_(
        self,
        bundle_url: str,
        identifier: str,
        options: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        self._record("installApplicationAtURL:onDevice:options:error:", (bundle_url, identifier))
        dev = self.hub_client.deviceForIdentifier_(identifier)
        if dev is None or not dev.isUsableForDebugging():
            return None
        path = bundle_url[7:] if bundle_url.startswith("file://") else bundle_url
        rec = dev.installApplicationAtPath_options_(path, options)
        return {
            "bundleID": rec.bundle_id,
            "installPath": rec.bundle_path,
            "version": rec.version,
            "deviceUDID": dev.udid(),
        }

    def launchApplicationWithBundleIdentifier_onDevice_options_error_(
        self,
        bundle_id: str,
        identifier: str,
        options: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        self._record("launchApplicationWithBundleIdentifier:onDevice:options:error:", (bundle_id, identifier))
        dev = self.hub_client.deviceForIdentifier_(identifier)
        if dev is None or not dev.isUsableForDebugging():
            return None
        args = list((options or {}).get("arguments", []))
        return dev.launchApplicationWithBundleID_arguments_(bundle_id, args)

    def acquireAssertionForDevice_reason_(self, identifier: str, reason: str) -> Optional[str]:
        self._record("acquireAssertionForDevice:reason:", (identifier, reason))
        dev = self.hub_client.deviceForIdentifier_(identifier)
        if dev is None:
            return None
        assertion_id = str(uuid.uuid4())
        self._active_assertions[assertion_id] = {
            "deviceUDID": dev.udid(),
            "reason": reason,
            "acquiredAt": time.time(),
        }
        return assertion_id

    def invalidateAssertion_(self, assertion_id: str) -> bool:
        self._record("invalidateAssertion:", assertion_id)
        return self._active_assertions.pop(assertion_id, None) is not None

    def eligibleRunDestinations(self) -> List[Dict[str, Any]]:
        self._record("eligibleRunDestinations")
        return [d for d in self.runDestinations() if d.get("isEligible")]

    def ineligibleRunDestinations(self) -> List[Dict[str, Any]]:
        self._record("ineligibleRunDestinations")
        res = []
        for dev in self.hub_client.devices():
            if not dev.isUsableForDebugging():
                res.append({
                    "targetDeviceIdentifier": dev.udid(),
                    "name": dev.name(),
                    "isEligible": False,
                    "ineligibilityReason": "Device is unpaired or disconnected",
                })
        return res

    def copyScreenshotFromDevice_error_(self, identifier: str) -> Optional[bytes]:
        self._record("copyScreenshotFromDevice:error:", identifier)
        dev = self.hub_client.deviceForIdentifier_(identifier)
        return dev.takeScreenshotWithFormat_("png") if dev else None

    def fetchDeviceLogsForDevice_error_(self, identifier: str) -> List[str]:
        self._record("fetchDeviceLogsForDevice:error:", identifier)
        dev = self.hub_client.deviceForIdentifier_(identifier)
        return dev.copyDiagnosticLogsWithError_() if dev else []

    def transferFileAtURL_toDevice_destinationPath_error_(
        self,
        file_url: str,
        identifier: str,
        dest_path: str,
    ) -> Optional[Dict[str, Any]]:
        self._record("transferFileAtURL:toDevice:destinationPath:error:", (file_url, identifier, dest_path))
        dev = self.hub_client.deviceForIdentifier_(identifier)
        if dev is None or not dev.isUsableForDebugging():
            return None
        local_path = file_url[7:] if file_url.startswith("file://") else file_url
        return dev.pushFileAtPath_toDestinationPath_(local_path, dest_path)

    def startDebugSessionForBundleID_onDevice_error_(
        self,
        bundle_id: str,
        identifier: str,
    ) -> Optional[Dict[str, Any]]:
        self._record("startDebugSessionForBundleID:onDevice:error:", (bundle_id, identifier))
        dev = self.hub_client.deviceForIdentifier_(identifier)
        if dev is None or not dev.isUsableForDebugging():
            return None
        return dev.startDebugServerForBundleID_(bundle_id)


# Canonical Objective-C selector -> Python method mapping across all 5 classes
OBJC_SELECTOR_MAP: Dict[str, str] = {
    "alloc": "alloc",
    "init": "init",
    "initWithIdentifier:": "initWithIdentifier_",
    "copyWithZone:": "copyWithZone_",
    "isEqualToToken:": "isEqualToToken_",
    "transportType": "transportType",
    "isWireless": "isWireless",
    "dictionaryRepresentation": "dictionaryRepresentation",
    "sharedInstance": "sharedInstance",
    "sharedClient": "sharedClient",
    "identifier": "identifier",
    "uuidString": "uuidString",
    "stringValue": "stringValue",
    "isValid": "isValid",
    "description": "description",
    "deviceIdentifier": "deviceIdentifier",
    "uniqueDeviceID": "uniqueDeviceID",
    "deviceToken": "deviceToken",
    "deviceName": "deviceName",
    "name": "name",
    "udid": "udid",
    "modelName": "modelName",
    "productType": "productType",
    "hardwareModel": "hardwareModel",
    "serialNumber": "serialNumber",
    "wifiMACAddress": "wifiMACAddress",
    "bluetoothMACAddress": "bluetoothMACAddress",
    "deviceClass": "deviceClass",
    "deviceColor": "deviceColor",
    "totalDiskCapacity": "totalDiskCapacity",
    "availableDiskCapacity": "availableDiskCapacity",
    "batteryLevel": "batteryLevel",
    "isBatteryCharging": "isBatteryCharging",
    "isPasscodeLocked": "isPasscodeLocked",
    "supportedDeviceFamilies": "supportedDeviceFamilies",
    "operatingSystemVersion": "operatingSystemVersion",
    "productVersion": "productVersion",
    "buildVersion": "buildVersion",
    "cpuArchitecture": "cpuArchitecture",
    "nativeArchitecture": "nativeArchitecture",
    "platformIdentifier": "platformIdentifier",
    "connectionType": "connectionType",
    "isConnected": "isConnected",
    "isTrusted": "isTrusted",
    "isPaired": "isPaired",
    "isAvailableForDevelopment": "isAvailableForDevelopment",
    "developerModeStatus": "developerModeStatus",
    "isDeveloperDiskImageMounted": "isDeveloperDiskImageMounted",
    "localDevice": "localDevice",
    "isUsableForDebugging": "isUsableForDebugging",
    "remoteServiceDiscoveryAddress": "remoteServiceDiscoveryAddress",
    "openTunnelWithError:": "openTunnelWithError_",
    "runningProcesses": "runningProcesses",
    "installedApplicationForBundleID:": "installedApplicationForBundleID_",
    "pushFileAtPath:toDestinationPath:": "pushFileAtPath_toDestinationPath_",
    "pullFileAtRemotePath:toLocalPath:": "pullFileAtRemotePath_toLocalPath_",
    "startDebugServerForBundleID:": "startDebugServerForBundleID_",
    "copyDiagnosticLogsWithError:": "copyDiagnosticLogsWithError_",
    "takeScreenshotWithFormat:": "takeScreenshotWithFormat_",
    "devices": "devices",
    "connectedDevices": "connectedDevices",
    "availableDevices": "availableDevices",
    "wiredDevices": "wiredDevices",
    "wirelessDevices": "wirelessDevices",
    "devicesForPlatform:": "devicesForPlatform_",
    "refreshDevices": "refreshDevices",
    "registerDevice:": "registerDevice_",
    "removeDeviceWithIdentifier:": "removeDeviceWithIdentifier_",
    "listDevicesWithError:": "listDevicesWithError_",
    "deviceForIdentifier:": "deviceForIdentifier_",
    "deviceForToken:": "deviceForToken_",
    "startObservingDevicesWithHandler:": "startObservingDevicesWithHandler_",
    "stopObservingDevicesWithToken:": "stopObservingDevicesWithToken_",
    "pairDeviceWithIdentifier:": "pairDeviceWithIdentifier_",
    "unpairDeviceWithIdentifier:": "unpairDeviceWithIdentifier_",
    "isCoreDeviceAvailable": "isCoreDeviceAvailable",
    "serviceVersion": "serviceVersion",
    "runDestinations": "runDestinations",
    "eligibleRunDestinations": "eligibleRunDestinations",
    "ineligibleRunDestinations": "ineligibleRunDestinations",
    "mountDeveloperDiskImageForDevice:error:": "mountDeveloperDiskImageForDevice_error_",
    "installApplicationAtURL:onDevice:options:error:": "installApplicationAtURL_onDevice_options_error_",
    "launchApplicationWithBundleIdentifier:onDevice:options:error:": "launchApplicationWithBundleIdentifier_onDevice_options_error_",
    "acquireAssertionForDevice:reason:": "acquireAssertionForDevice_reason_",
    "invalidateAssertion:": "invalidateAssertion_",
    "copyScreenshotFromDevice:error:": "copyScreenshotFromDevice_error_",
    "fetchDeviceLogsForDevice:error:": "fetchDeviceLogsForDevice_error_",
    "transferFileAtURL:toDevice:destinationPath:error:": "transferFileAtURL_toDevice_destinationPath_error_",
    "startDebugSessionForBundleID:onDevice:error:": "startDebugSessionForBundleID_onDevice_error_",
}


def dispatch_objc_selector(receiver: Any, selector: str, *args: Any) -> Any:
    """Dispatch an Objective-C selector string against any CoreDevice shim class or instance."""
    py_name = OBJC_SELECTOR_MAP.get(selector) or selector.replace(":", "_")
    method = getattr(receiver, py_name, None)
    if method is None:
        raise AttributeError(f"{receiver!r} does not implement selector {selector!r}")
    return method(*args)


_REGISTERED = False


def register_coredevice_thunks() -> bool:
    """Idempotently activate the CoreDevice shim and attach XPC `launchd` hooks
    when `LUMENWING_COREDEVICE_STUB` is enabled.
    """
    global _REGISTERED
    if _REGISTERED:
        return True
    if not is_coredevice_enabled():
        return False
    try:
        import xpc_hub_stub
        xpc_hub_stub.register_launchd_hooks()
    except Exception:
        pass
    _REGISTERED = True
    return True


register_coredevice_thunks()
