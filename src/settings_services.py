import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
RESOLUTIONS = ("800x480", "1280x720", "1920x1080")
ROTATIONS = ("normal", "90", "180", "270")
SCALES = ("1.0", "1.25", "1.5", "2.0")
AUTOSTART_BEGIN = "# BEGIN SLABZERO SWAY AUTOSTART"
AUTOSTART_END = "# END SLABZERO SWAY AUTOSTART"
DEVICE_UPDATE_UNIT = Path("/etc/systemd/system/slabzero-update.service")
DEVICE_UPDATE_REVISION = Path("/var/lib/slabzero-updater/revision")
DEVICE_USER_REVISION = Path.home() / ".local/state/slabzero/device-update-revision"
DEVICE_UPDATE_REPOSITORY = "https://github.com/L413/slabzero_launcher.git"
AUTOSTART_BLOCK = f"""\
{AUTOSTART_BEGIN}
if [ -z "${{WAYLAND_DISPLAY:-}}" ] && [ "$(tty)" = "/dev/tty1" ]; then
    exec sway
fi
{AUTOSTART_END}
"""


def is_wsl():
    return bool(os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP")
                or "microsoft" in platform.release().lower())


def set_launcher_autostart(enabled, path=None):
    path = Path(path or Path.home() / ".bash_profile")
    contents = path.read_text(encoding="utf-8") if path.exists() else ""
    pattern = re.compile(
        rf"(?ms)^{re.escape(AUTOSTART_BEGIN)}\n.*?^{re.escape(AUTOSTART_END)}\n?"
    )
    updated, matches = pattern.subn("", contents)
    if enabled:
        updated = updated.rstrip()
        if updated:
            updated += "\n\n"
        updated += AUTOSTART_BLOCK
    elif matches == 0:
        return False
    else:
        updated = updated.rstrip()
        if updated:
            updated += "\n"
    if updated == contents:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", dir=path.parent, encoding="utf-8", delete=False
        ) as file:
            temp = file.name
            file.write(updated)
        os.replace(temp, path)
    except OSError as error:
        raise RuntimeError(f"Cannot update launcher autostart: {error}") from error
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)
    return True


def run(args, timeout=15):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=True)
    except FileNotFoundError as error:
        raise RuntimeError(f"{args[0]} is not installed") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{args[0]} timed out") from error
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"{args[0]} failed: {error.stderr.strip() or 'command failed'}") from error
    except OSError as error:
        raise RuntimeError(f"{args[0]} could not be started: {error}") from error
    return result.stdout.strip()


def split_nmcli(line):
    return re.split(r"(?<!\\):", line.replace("\\\\", "\0")) if line else []


def unescape(value):
    return value.replace("\\:", ":").replace("\0", "\\")


def scan_wifi():
    if not shutil.which("nmcli") and is_wsl():
        return ([{"ssid": "WSL Demo Network", "signal": "75", "security": "WPA2", "active": False}],
                "WSL mock data", "Unavailable", True)
    output = run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list"])
    networks = []
    for line in output.splitlines():
        fields = [unescape(value) for value in split_nmcli(line)]
        if len(fields) == 4 and fields[1]:
            networks.append(dict(active=fields[0] == "*", ssid=fields[1],
                                 signal=fields[2], security=fields[3]))
    current = next((net["ssid"] for net in networks if net["active"]), "Not connected")
    address = "Unavailable"
    devices = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device", "status"])
    for line in devices.splitlines():
        fields = [unescape(value) for value in split_nmcli(line)]
        if len(fields) == 3 and fields[1] == "wifi" and fields[2] == "connected":
            address = run(["nmcli", "-g", "IP4.ADDRESS", "device", "show", fields[0]]).splitlines()
            address = address[0].split("/")[0] if address else "Unavailable"
            break
    return networks, current, address, False


def connect_wifi(network, password):
    args = ["nmcli", "dev", "wifi", "connect", network["ssid"]]
    if network["security"] not in ("", "--"):
        args += ["password", password]
    run(args, timeout=45)


def query_display():
    if (not shutil.which("swaymsg") or not os.environ.get("SWAYSOCK")) and is_wsl():
        return {"resolution": "800x480", "rotation": "normal", "scale": "1.0"}, True
    try:
        outputs = json.loads(run(["swaymsg", "-t", "get_outputs", "-r"]))
        output = next(item for item in outputs if item.get("active"))
        mode = output["current_mode"]
        resolution = f'{mode["width"]}x{mode["height"]}'
        scale = str(float(output["scale"]))
        rotation = output["transform"]
        return {"resolution": resolution, "rotation": rotation, "scale": scale}, False
    except (ValueError, KeyError, TypeError, StopIteration) as error:
        raise RuntimeError(f"Cannot read active Sway output: {error}") from error


def apply_display(values, path=None):
    resolution, rotation, scale = (values[key] for key in ("resolution", "rotation", "scale"))
    if resolution not in RESOLUTIONS or rotation not in ROTATIONS or scale not in SCALES:
        raise ValueError("Unsupported display setting")
    command = f"output * resolution {resolution} transform {rotation} scale {scale}"
    try:
        replies = json.loads(run(["swaymsg", "-r", command]))
    except (ValueError, TypeError) as error:
        raise RuntimeError(f"Invalid Sway response: {error}") from error
    if (not isinstance(replies, list) or not replies
            or any(not isinstance(item, dict) or not item.get("success") for item in replies)):
        raise RuntimeError(f"Sway rejected display settings: {replies}")
    path = Path(path or Path.home() / ".config/sway/config.d/display.conf")
    temp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as file:
            temp = file.name
            file.write(command + "\n")
        os.replace(temp, path)
    except OSError as error:
        raise RuntimeError(f"Display changed live, but could not save {path}: {error}") from error
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)


def set_audio(volume=None, mute=None):
    errors = []
    commands = []
    if volume is not None:
        commands = [["amixer", "sset", "Master", f"{volume}%"],
                    ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{volume}%"]]
    else:
        commands = [["amixer", "sset", "Master", "mute" if mute else "unmute"],
                    ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1" if mute else "0"]]
    for command in commands:
        try:
            run(command)
            return
        except RuntimeError as error:
            errors.append(str(error))
    raise RuntimeError("; ".join(errors))


def request_power(action):
    commands = {
        "reboot": ["sudo", "-n", "/usr/bin/systemctl", "reboot"],
        "shutdown": ["sudo", "-n", "/usr/bin/systemctl", "poweroff"],
    }
    if action not in commands:
        raise ValueError(f"Unsupported power action: {action}")
    run(commands[action])


def read_audio():
    errors = []
    for command in (["amixer", "sget", "Master"], ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"]):
        try:
            output = run(command)
            if command[0] == "amixer":
                volume = re.search(r"\[(\d+)%\]", output)
                state = re.search(r"\[(on|off)\]", output)
                if volume:
                    return int(volume.group(1)), bool(state and state.group(1) == "off")
            else:
                match = re.search(r"Volume:\s*([0-9.]+)", output)
                if match:
                    return max(0, min(100, round(float(match.group(1)) * 100))), "[MUTED]" in output
            errors.append(f"{command[0]} returned an unrecognized volume")
        except RuntimeError as error:
            errors.append(str(error))
    raise RuntimeError("; ".join(errors))


def system_info():
    try:
        temp = f"{int(Path('/sys/class/thermal/thermal_zone0/temp').read_text().strip()) / 1000:.1f} C"
    except (OSError, ValueError):
        temp = "Unavailable"
    try:
        memory = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                memory[key] = int(value.split()[0])
        ram = f'{(memory["MemTotal"] - memory["MemAvailable"]) / 1048576:.1f} / {memory["MemTotal"] / 1048576:.1f} GiB'
    except (OSError, ValueError, KeyError, IndexError):
        ram = "Unavailable"
    disk = shutil.disk_usage("/")
    return temp, ram, f"{disk.used / 2**30:.1f} / {disk.total / 2**30:.1f} GiB", platform.machine()


def device_updates_enabled():
    return DEVICE_UPDATE_UNIT.is_file()


def update_repository():
    managed = device_updates_enabled()
    if managed:
        try:
            run(["sudo", "-n", "/usr/bin/systemctl", "start", "slabzero-update.service"], timeout=3700)
        except RuntimeError as error:
            raise RuntimeError(f"Device update failed; check journalctl -u slabzero-update.service: {error}") from error
        try:
            revision = DEVICE_UPDATE_REVISION.read_text(encoding="ascii").strip()
        except (OSError, UnicodeError) as error:
            raise RuntimeError(f"Cannot read the installed device revision: {error}") from error
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision):
            raise RuntimeError("The installed device revision is invalid")
    before = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
    if managed:
        run(["git", "-C", str(ROOT), "fetch", "--quiet",
             DEVICE_UPDATE_REPOSITORY, "refs/heads/main"], timeout=120)
        run(["git", "-C", str(ROOT), "merge", "--ff-only", revision], timeout=120)
    else:
        run(["git", "-C", str(ROOT), "pull", "--ff-only"], timeout=120)
    after = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
    if managed:
        if after != revision:
            raise RuntimeError("Local checkout does not match the installed revision; local commits were not overwritten")
        run(["bash", str(ROOT / "install.sh"), "--user-session"], timeout=30)
        DEVICE_USER_REVISION.parent.mkdir(parents=True, exist_ok=True)
        DEVICE_USER_REVISION.write_text(revision + "\n", encoding="ascii")
    return managed or before != after


def check_for_updates():
    if device_updates_enabled():
        run(["git", "-C", str(ROOT), "fetch", "--quiet",
             DEVICE_UPDATE_REPOSITORY, "refs/heads/main"], timeout=120)
        local = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
        upstream = run(["git", "-C", str(ROOT), "rev-parse", "FETCH_HEAD"])
        try:
            applied = DEVICE_USER_REVISION.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            applied = None
        return local != upstream or applied != upstream
    run(["git", "-C", str(ROOT), "fetch", "--quiet", "origin"], timeout=120)
    local = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
    upstream = run(["git", "-C", str(ROOT), "rev-parse", "@{upstream}"])
    return local != upstream


def hide_terminal_console():
    try:
        descriptor = os.open("/dev/tty1", os.O_WRONLY | os.O_NOCTTY)
    except OSError:
        return
    try:
        os.write(descriptor, b"\033[2J\033[H\033[?25l")
    finally:
        os.close(descriptor)
