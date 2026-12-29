from dataclasses import dataclass, field
import os
import re
import shutil
import subprocess

from helpers.cpu_profiles import is_radxa


ADDRESS = re.compile(r"^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}$", re.IGNORECASE)
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


@dataclass
class BluetoothState:
    devices: list = field(default_factory=list)
    powered: bool = False
    mock: bool = False


def command(*args, timeout=15):
    if not shutil.which("bluetoothctl"):
        raise RuntimeError("bluetoothctl is not installed")
    try:
        result = subprocess.run(["bluetoothctl", *args], capture_output=True, text=True,
                                stdin=subprocess.DEVNULL, timeout=timeout, check=True,
                                env={**os.environ, "LC_ALL": "C"})
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("Bluetooth operation timed out; put the device in pairing mode and retry") from error
    except subprocess.CalledProcessError as error:
        detail = ANSI.sub("", (error.stderr or "") + (error.stdout or "")).strip()
        raise RuntimeError(f"Bluetooth operation failed: {detail or 'command failed'}") from error
    except OSError as error:
        raise RuntimeError(f"Bluetooth operation could not be started: {error}") from error
    output = ANSI.sub("", result.stdout)
    errors = ANSI.sub("", result.stderr or "") + output
    if re.search(r"(?im)^(?:Failed to|Error:|No default controller|Device .*not available)"
                 r"|org\.bluez\.Error", errors):
        raise RuntimeError(errors.strip())
    return output


def device_info(address, name=None):
    if not ADDRESS.fullmatch(address):
        raise ValueError("Invalid Bluetooth address")
    info = command("info", address)
    alias = re.search(r"(?m)^\s*Alias:\s*(.+)$", info)
    return {"address": address, "name": alias.group(1) if alias else name or address,
            "paired": bool(re.search(r"Paired:\s*yes", info)),
            "trusted": bool(re.search(r"Trusted:\s*yes", info)),
            "connected": bool(re.search(r"Connected:\s*yes", info)),
            "audio": bool(re.search(r"Icon:\s*audio-|Audio Sink|Headset|Handsfree", info, re.IGNORECASE))}


def scan(on_device=None, discover=True):
    if on_device is None:
        on_device = is_radxa()
    if not on_device:
        return BluetoothState(mock=True)
    powered = bool(re.search(r"Powered:\s*yes", command("show")))
    if discover:
        if not powered:
            raise RuntimeError("Bluetooth is off; turn it on before scanning")
        command("--timeout", "8", "scan", "on", timeout=12)
    devices = []
    for line in command("devices").splitlines():
        match = re.match(r"^Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2}) (.+)$", line, re.IGNORECASE)
        if match:
            devices.append(device_info(*match.groups()))
    devices.sort(key=lambda item: (not item["connected"], not item["paired"], item["name"].lower()))
    return BluetoothState(devices, powered)


def read_state():
    return scan(discover=False)


def set_power(enabled):
    command("power", "on" if enabled else "off")
    powered = bool(re.search(r"Powered:\s*yes", command("show")))
    if powered != enabled:
        raise RuntimeError("Bluetooth power did not change; check rfkill and the Bluetooth service")


def toggle(device, on_device=None):
    if on_device is None:
        on_device = is_radxa()
    if not on_device:
        raise RuntimeError("Bluetooth is unavailable in desktop mode")
    address = device["address"]
    current = device_info(address, device["name"])
    if device["connected"]:
        command("disconnect", address)
        if device_info(address)["connected"]:
            raise RuntimeError("Bluetooth device is still connected; retry disconnecting")
        return f'Disconnected from {device["name"]}'
    command("power", "on")
    if not current["paired"]:
        command("--agent", "NoInputNoOutput", "--timeout", "30", "pair", address, timeout=35)
        current = device_info(address, device["name"])
        if not current["paired"]:
            raise RuntimeError("Pairing did not complete; use pairing mode. PIN/passkey devices need system pairing")
    command("trust", address)
    if not current["connected"]:
        command("--timeout", "20", "connect", address, timeout=25)
    connected = device_info(address, device["name"])
    if not connected["connected"]:
        raise RuntimeError("Bluetooth device did not connect; check pairing mode and supported profiles")
    if not connected["trusted"]:
        raise RuntimeError("Device connected but was not trusted; automatic reconnection is unavailable")
    return f'Connected to {device["name"]}'


def forget(device):
    if not ADDRESS.fullmatch(device["address"]):
        raise ValueError("Invalid Bluetooth address")
    command("remove", device["address"])
