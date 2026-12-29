import json
import os
import socket
import struct
import subprocess
import sys

from helpers.compositor import sway_command


def receive_event(stream):
    header = stream.read(14)
    if not header:
        return None
    if len(header) != 14:
        raise RuntimeError("Incomplete Sway input event header")
    magic, size, _ = struct.unpack("=6sII", header)
    if magic != b"i3-ipc" or size > 1024 * 1024:
        raise RuntimeError("Invalid Sway input event header")
    payload = stream.read(size)
    if len(payload) != size:
        raise RuntimeError("Incomplete Sway input event")
    event = json.loads(payload)
    if not isinstance(event, dict):
        raise ValueError("Invalid Sway input event")
    return event


def attach_inputs(attached):
    result = subprocess.run(["swaymsg", "-r", "-t", "get_inputs"],
                            capture_output=True, text=True, check=True, timeout=5)
    devices = json.loads(result.stdout)
    if not isinstance(devices, list) or any(
            not isinstance(device, dict)
            or not isinstance(device.get("type"), str)
            or not isinstance(device.get("identifier"), str)
            or not device["identifier"] for device in devices):
        raise ValueError("Invalid Sway input device list")
    allowed_types = {"keyboard", "touch", "switch"}
    blocked = {device["identifier"] for device in devices if device["type"] not in allowed_types}
    allowed = {device["identifier"] for device in devices
               if device["type"] in allowed_types and device["identifier"] not in blocked}
    # Older Sway versions attach by identifier, not device type. Shared IDs
    # must be excluded too, or a keyboard attachment also attaches its mouse.
    if attached & blocked:
        sway_command("reload")
        attached.clear()
        print("Excluded a shared keyboard/pointer device to keep the cursor hidden", file=sys.stderr)
    for identifier in sorted(allowed - attached):
        sway_command(f"seat seat0 attach {json.dumps(identifier, ensure_ascii=False)}")
        attached.add(identifier)


def run_controller_seat():
    attached = set()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(5)
        connection.connect(os.environ["SWAYSOCK"])
        payload = b'["input","shutdown","tick"]'
        connection.sendall(b"i3-ipc" + struct.pack("=II", len(payload), 2) + payload)
        with connection.makefile("rb") as stream:
            response = receive_event(stream)
            if response is None or response.get("success") is not True:
                raise RuntimeError("Cannot subscribe to Sway input events")
            connection.settimeout(None)
            sway_command("seat seat0 fallback false")
            attach_inputs(attached)
            while True:
                event = receive_event(stream)
                if event is None:
                    raise RuntimeError("Sway input connection closed before shutdown")
                if event.get("change") == "exit":
                    return
                if event.get("payload") == "slabzero-controller-seat":
                    attached.clear()
                    sway_command("seat seat0 fallback false")
                    attach_inputs(attached)
                elif "input" in event and event.get("change") in ("added", "removed"):
                    attach_inputs(attached)
