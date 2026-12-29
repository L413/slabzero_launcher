import re
import shutil
import subprocess

from helpers.cpu_profiles import is_radxa


ADDRESS = re.compile(r"^(?:[0-9A-F]{2}:){5}[0-9A-F]{2}$")


def command(*args, timeout=15):
    if not shutil.which("bluetoothctl"):
        raise RuntimeError("bluetoothctl is not installed")
    try:
        result = subprocess.run(["bluetoothctl", *args], capture_output=True, text=True,
                                timeout=timeout, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"Bluetooth operation failed: {error}") from error
    if ("failed" in result.stdout.lower() or "not available" in result.stdout.lower()
            or "no default controller" in result.stdout.lower()):
        raise RuntimeError(result.stdout.strip())
    return result.stdout


def scan(on_device=None):
    if on_device is None:
        on_device = is_radxa()
    if not on_device:
        return [], True
    command("--timeout", "8", "scan", "on", timeout=12)
    devices = []
    for line in command("devices").splitlines():
        match = re.match(r"^Device ((?:[0-9A-F]{2}:){5}[0-9A-F]{2}) (.+)$", line)
        if not match:
            continue
        address, name = match.groups()
        info = command("info", address)
        if not re.search(r"Icon:\s*audio-|Audio Sink|Headset|Handsfree", info, re.IGNORECASE):
            continue
        devices.append({"address": address, "name": name,
                        "paired": bool(re.search(r"Paired:\s*yes", info)),
                        "connected": bool(re.search(r"Connected:\s*yes", info))})
    return devices, False


def toggle(device, on_device=None):
    if on_device is None:
        on_device = is_radxa()
    if not on_device:
        raise RuntimeError("Bluetooth audio is unavailable in desktop mode")
    address = device["address"]
    if not ADDRESS.fullmatch(address):
        raise ValueError("Invalid Bluetooth address")
    if device["connected"]:
        command("disconnect", address)
    else:
        if not device["paired"]:
            command("--timeout", "20", "pair", address, timeout=25)
            command("trust", address)
        command("--timeout", "20", "connect", address, timeout=25)
