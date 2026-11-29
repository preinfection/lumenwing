"""Stand-in XPC daemon hub for Apple CoreDevice (`xpc_hub_stub`).

Serves the XPC Mach services queried by Xcode 27.2 during device discovery,
run-destination population, developer disk verification, and device debugging:
  - `com.apple.coredevice.deviced`
  - `com.apple.dt.CoreDeviceService`
  - `com.apple.CoreDevice.CoreDeviceService`
  - `com.apple.usbmuxd` (CoreDevice companion fallback)

Works in two modes:
  1. Pure-Python in-memory XPC request/reply dictionary & JSON dispatch
     (no Unicorn or Darling runtime required for unit tests).
  2. Live Mach/XPC v5 wire protocol peer listener (`arm64_xpc_peer.XPCPeerListener`),
     automatically attached to `arm64_launchd.Launchd` when `LUMENWING_COREDEVICE_STUB=1`
     without modifying `wsl/arm64_launchd.py`.
"""
from __future__ import annotations

import os
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from coredevice_shim import (
    DEFAULT_IPHONE_UDID,
    DVTCoreDeviceServicesClient,
    DeviceHubClient,
    is_coredevice_enabled,
)

COREDEVICE_XPC_SERVICES: Tuple[str, ...] = (
    "com.apple.coredevice.deviced",
    "com.apple.dt.CoreDeviceService",
    "com.apple.CoreDevice.CoreDeviceService",
    "com.apple.usbmuxd",
)


def _normalize_command(request: Any) -> Tuple[str, Dict[str, Any]]:
    """Extract canonical command name and payload dictionary from varied XPC shapes."""
    if isinstance(request, str):
        return request, {}
    if not isinstance(request, dict):
        return "unknown", {}
    for key in ("command", "cmd", "action", "operation", "MessageType", "requestType", "method"):
        val = request.get(key)
        if isinstance(val, str) and val:
            return val, request
    # Heuristic fallback from CoreDevice XPC keys
    if "bundlePath" in request or "bundleURL" in request:
        return "installApp", request
    if "bundleID" in request and request.get("launch"):
        return "launchApp", request
    if "deviceIdentifier" in request or "udid" in request:
        return "getDeviceInfo", request
    return "listDevices", request


def _to_xpc_wire_compatible(obj: Any, bool_cls: Any) -> Any:
    """Recursively wrap Python `bool` into `arm64_xpc_peer.Bool` for XPC v5 wire encoding."""
    if isinstance(obj, bool):
        return bool_cls(obj)
    if isinstance(obj, dict):
        return {str(k): _to_xpc_wire_compatible(v, bool_cls) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_xpc_wire_compatible(v, bool_cls) for v in obj]
    if isinstance(obj, (int, str, bytes, bytearray)) or obj is None:
        return obj
    return str(obj)


class CoreDeviceXPCService:
    """Single named CoreDevice / usbmuxd XPC service endpoint."""

    def __init__(
        self,
        service_name: str,
        hub_client: Optional[DeviceHubClient] = None,
        dvt_client: Optional[DVTCoreDeviceServicesClient] = None,
    ) -> None:
        self.service_name = service_name
        self.hub_client = hub_client or DeviceHubClient.sharedClient()
        self.dvt_client = dvt_client or DVTCoreDeviceServicesClient(self.hub_client)
        self.request_history: List[Dict[str, Any]] = []
        self._subscriptions: List[str] = []

    def handle_request(self, request: Any) -> Dict[str, Any]:
        """Process a decoded XPC dictionary (or shorthand string command) and return reply dict."""
        cmd, payload = _normalize_command(request)
        self.request_history.append({"service": self.service_name, "command": cmd, "payload": dict(payload)})

        norm = cmd.strip().lower()
        target_id = str(
            payload.get("identifier")
            or payload.get("deviceIdentifier")
            or payload.get("udid")
            or DEFAULT_IPHONE_UDID
        )

        # 1. Ping / version / check-in
        if norm in ("ping", "hello", "version", "getversion", "handshake"):
            return {
                "status": "ok",
                "error": 0,
                "service": self.service_name,
                "protocolVersion": 27,
                "serviceVersion": self.dvt_client.serviceVersion(),
            }

        # 2. usbmuxd Listen / ListDevices compatibility
        if self.service_name == "com.apple.usbmuxd" or norm in ("listdevices", "get_devices", "devices.list", "list"):
            devices = [d.to_xpc_dict() for d in self.hub_client.connectedDevices()]
            reply: Dict[str, Any] = {
                "status": "ok",
                "error": 0,
                "service": self.service_name,
                "devices": devices,
                "runDestinations": self.dvt_client.runDestinations(),
            }
            if self.service_name == "com.apple.usbmuxd":
                reply["DeviceList"] = [
                    {
                        "DeviceID": idx + 1,
                        "MessageType": "Attached",
                        "Properties": {
                            "ConnectionSpeed": 480000000,
                            "ConnectionType": "USB",
                            "DeviceID": idx + 1,
                            "ProductID": 0x12A8,
                            "SerialNumber": d["udid"],
                            "UDID": d["udid"],
                        },
                    }
                    for idx, d in enumerate(devices)
                ]
            return reply

        # 3. Single device inquiry
        if norm in ("getdeviceinfo", "device.info", "inquiredevice", "querydevice"):
            dev = self.hub_client.deviceForIdentifier_(target_id)
            if dev is None:
                return {"status": "error", "error": 404, "errorMessage": f"Unknown device: {target_id}"}
            return {
                "status": "ok",
                "error": 0,
                "service": self.service_name,
                "device": dev.to_xpc_dict(),
            }

        # 4. Pair / Trust / Unpair
        if norm in ("pairdevice", "device.pair", "pair"):
            ok = self.hub_client.pairDeviceWithIdentifier_(target_id)
            return {"status": "ok" if ok else "error", "error": 0 if ok else 404, "paired": ok, "trusted": ok}

        if norm in ("unpairdevice", "device.unpair", "unpair"):
            ok = self.hub_client.unpairDeviceWithIdentifier_(target_id)
            return {"status": "ok" if ok else "error", "error": 0 if ok else 404, "paired": False}

        # 5. Mount Developer Disk Image (DDI)
        if norm in ("mountddi", "device.mountdeveloperdiskimage", "mountdeveloperdiskimage"):
            ok = self.dvt_client.mountDeveloperDiskImageForDevice_error_(target_id)
            return {
                "status": "ok" if ok else "error",
                "error": 0 if ok else 404,
                "ddiMounted": ok,
                "ddiServicesAvailable": ok,
            }

        # 6. Open RemoteXPC / RSD tunnel
        if norm in ("opentunnel", "tunnel.open", "starttunnel"):
            dev = self.hub_client.deviceForIdentifier_(target_id)
            if dev is None:
                return {"status": "error", "error": 404, "errorMessage": f"Unknown device: {target_id}"}
            return {
                "status": "ok",
                "error": 0,
                "tunnel": dev.openTunnelWithError_(),
            }

        # 7. List installed apps
        if norm in ("listapps", "apps.list", "listinstalledapplications"):
            dev = self.hub_client.deviceForIdentifier_(target_id)
            if dev is None:
                return {"status": "error", "error": 404, "apps": []}
            apps = [
                {
                    "bundleID": r.bundle_id,
                    "bundlePath": r.bundle_path,
                    "version": r.version,
                    "displayName": r.display_name,
                    "running": r.running,
                    "pid": r.last_pid,
                }
                for r in dev.local.installed_apps.values()
            ]
            return {"status": "ok", "error": 0, "apps": apps}

        # 8. Install / Uninstall app
        if norm in ("installapp", "apps.install", "installapplication"):
            bundle_url = str(payload.get("bundleURL") or payload.get("bundlePath") or "/tmp/App.app")
            info = self.dvt_client.installApplicationAtURL_onDevice_options_error_(
                bundle_url, target_id, payload.get("options") if isinstance(payload.get("options"), dict) else payload
            )
            if info is None:
                return {"status": "error", "error": 404}
            return {"status": "ok", "error": 0, "installedApp": info}

        if norm in ("uninstallapp", "apps.uninstall", "uninstallapplication"):
            dev = self.hub_client.deviceForIdentifier_(target_id)
            bundle_id = str(payload.get("bundleID") or "")
            removed = dev.local.installed_apps.pop(bundle_id, None) is not None if dev else False
            return {"status": "ok" if removed else "error", "error": 0 if removed else 404, "removed": removed}

        # 9. Launch / Terminate process
        if norm in ("launchapp", "process.launch", "launchapplication"):
            bundle_id = str(payload.get("bundleID") or "com.macrun.SampleApp")
            proc = self.dvt_client.launchApplicationWithBundleIdentifier_onDevice_options_error_(
                bundle_id, target_id, payload
            )
            if proc is None:
                return {"status": "error", "error": 404}
            return {"status": "ok", "error": 0, "process": proc}

        if norm in ("terminateapp", "process.terminate", "killprocess"):
            dev = self.hub_client.deviceForIdentifier_(target_id)
            pid = int(payload.get("pid") or 0)
            ok = dev.terminateProcessWithPID_(pid) if dev else False
            return {"status": "ok" if ok else "error", "error": 0 if ok else 404, "terminated": ok}

        # 10. Assertions & Device Event Subscriptions
        if norm in ("acquireassertion", "assertion.acquire"):
            reason = str(payload.get("reason") or "Xcode Debugging")
            aid = self.dvt_client.acquireAssertionForDevice_reason_(target_id, reason)
            return {
                "status": "ok" if aid else "error",
                "error": 0 if aid else 404,
                "assertionID": aid or "",
            }

        if norm in ("subscribedeviceevents", "events.subscribe", "listen"):
            sub_id = f"sub-{len(self._subscriptions) + 1}"
            self._subscriptions.append(sub_id)
            return {
                "status": "ok",
                "error": 0,
                "subscriptionID": sub_id,
                "initialDevices": [d.to_xpc_dict() for d in self.hub_client.connectedDevices()],
            }

        # 11. File transfer, screenshot, debugserver, diagnostics & battery status
        if norm in ("pushfile", "files.push", "transferfile"):
            src = str(payload.get("sourcePath") or payload.get("fileURL") or "/tmp/input.bin")
            dst = str(payload.get("destinationPath") or "/private/var/mobile/Media/input.bin")
            res = self.dvt_client.transferFileAtURL_toDevice_destinationPath_error_(src, target_id, dst)
            return {"status": "ok" if res else "error", "error": 0 if res else 404, "transfer": res or {}}

        if norm in ("pullfile", "files.pull"):
            dev = self.hub_client.deviceForIdentifier_(target_id)
            rpath = str(payload.get("remotePath") or "")
            lpath = str(payload.get("localPath") or "/tmp/out.bin")
            pulled = dev.pullFileAtRemotePath_toLocalPath_(rpath, lpath) if dev else None
            return {"status": "ok" if pulled else "error", "error": 0 if pulled else 404, "pull": pulled or {}}

        if norm in ("takescreenshot", "device.screenshot", "screenshot"):
            png = self.dvt_client.copyScreenshotFromDevice_error_(target_id)
            return {"status": "ok" if png else "error", "error": 0 if png else 404, "pngBytes": png or b""}

        if norm in ("startdebugserver", "debug.start"):
            bid = str(payload.get("bundleID") or "com.macrun.SampleApp")
            dbg = self.dvt_client.startDebugSessionForBundleID_onDevice_error_(bid, target_id)
            return {"status": "ok" if dbg else "error", "error": 0 if dbg else 404, "debugSession": dbg or {}}

        if norm in ("copydiagnostics", "diagnostics.logs"):
            logs = self.dvt_client.fetchDeviceLogsForDevice_error_(target_id)
            return {"status": "ok", "error": 0, "logPaths": logs}

        if norm in ("batterystatus", "device.battery"):
            dev = self.hub_client.deviceForIdentifier_(target_id)
            if dev is None:
                return {"status": "error", "error": 404}
            return {
                "status": "ok",
                "error": 0,
                "batteryLevel": int(dev.local.batteryLevel() * 100),
                "isCharging": dev.local.isBatteryCharging(),
            }

        # Graceful fallback for unmodeled CoreDevice XPC probes so Xcode never aborts
        return {
            "status": "ok",
            "error": 0,
            "service": self.service_name,
            "handledCommand": cmd,
            "timestampNs": int(time.time() * 1e9),
        }


class CoreDeviceXPCHub:
    """Multi-service CoreDevice XPC daemon hub attachable to `macrun`'s Mach `Kernel` / `Launchd`."""

    def __init__(
        self,
        kernel: Any = None,
        service_names: Iterable[str] = COREDEVICE_XPC_SERVICES,
        hub_client: Optional[DeviceHubClient] = None,
    ) -> None:
        self.kernel = kernel
        self.hub_client = hub_client or DeviceHubClient.sharedClient()
        self.dvt_client = DVTCoreDeviceServicesClient(self.hub_client)
        self.services: Dict[str, CoreDeviceXPCService] = {
            name: CoreDeviceXPCService(name, self.hub_client, self.dvt_client)
            for name in service_names
        }
        self.listeners: Dict[str, Any] = {}
        if kernel is not None:
            self._bind_kernel_listeners(kernel)

    def _bind_kernel_listeners(self, kernel: Any) -> None:
        import arm64_xpc_peer
        for name, svc in self.services.items():
            def _make_handler(target_svc: CoreDeviceXPCService):
                def _on_msg(_connection: Dict[str, Any], message: Dict[str, Any], request: Dict[str, Any]):
                    resp_dict = target_svc.handle_request(request)
                    if not message.get("remote"):
                        return None
                    wire_dict = _to_xpc_wire_compatible(resp_dict, arm64_xpc_peer.Bool)
                    return arm64_xpc_peer.reply(wire_dict, kernel)
                return _on_msg

            self.listeners[name] = arm64_xpc_peer.XPCPeerListener(kernel, name, _make_handler(svc))

    def dispatch(self, service_name: str, request: Any) -> Dict[str, Any]:
        svc = self.services.get(service_name)
        if svc is None:
            return {"status": "error", "error": 124, "errorMessage": f"Service not registered: {service_name}"}
        return svc.handle_request(request)

    def service_ports(self) -> Dict[str, int]:
        return {name: listener.port for name, listener in self.listeners.items()}


_LAUNCHD_HOOKED = False


def register_launchd_hooks() -> bool:
    """Non-invasively wrap `arm64_launchd.Launchd.attach` so every guest launchd
    exposes `com.apple.coredevice.deviced` and `com.apple.dt.CoreDeviceService`
    whenever `LUMENWING_COREDEVICE_STUB=1`.
    """
    global _LAUNCHD_HOOKED
    if _LAUNCHD_HOOKED:
        return True
    if not is_coredevice_enabled():
        return False
    try:
        import arm64_launchd
    except ImportError:
        return False

    orig_attach = arm64_launchd.Launchd.attach

    def _wrapped_attach(self):
        bootstrap_port = orig_attach(self)
        if is_coredevice_enabled():
            hub = CoreDeviceXPCHub(self.kernel)
            self.coredevice_hub = hub
            self.services.update(hub.service_ports())
        return bootstrap_port

    arm64_launchd.Launchd.attach = _wrapped_attach
    _LAUNCHD_HOOKED = True
    return True
