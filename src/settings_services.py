import json
from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

from helpers import bluetooth_audio
from helpers.settings_store import load_settings, save_settings
from helpers.version import parse_version, read_version


ROOT = Path(__file__).resolve().parents[1]
RESOLUTIONS = ("800x480", "1280x720", "1920x1080")
ROTATIONS = ("normal", "90", "180", "270")
SCALES = ("1.0", "1.25", "1.5", "2.0")
AUTOSTART_BEGIN = "# BEGIN SLABZERO SWAY AUTOSTART"
AUTOSTART_END = "# END SLABZERO SWAY AUTOSTART"
DEVICE_UPDATE_UNIT = Path("/etc/systemd/system/slabzero-update.service")
DEVICE_UPDATE_REVISION = Path("/var/lib/slabzero-updater/revision")
DEVICE_UPDATE_PROGRESS = Path("/var/lib/slabzero-updater/progress.json")
DEVICE_USER_REVISION = Path.home() / ".local/state/slabzero/device-update-revision"
DEVICE_UPDATE_REPOSITORY = "https://github.com/L413/slabzero_launcher.git"
AUTOSTART_BLOCK = f"""\
{AUTOSTART_BEGIN}
if [ -z "${{WAYLAND_DISPLAY:-}}" ] && [ "$(tty)" = "/dev/tty1" ]; then
    if [ -x "$HOME/.local/bin/slabzero-session" ]; then
        exec systemd-cat -t slabzero-sway "$HOME/.local/bin/slabzero-session"
    fi
    exec systemd-cat -t slabzero-sway sway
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


def run(args, timeout=15, *, raw=False):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=True,
                                env={**os.environ, "LC_ALL": "C"})
    except FileNotFoundError as error:
        raise RuntimeError(f"{args[0]} is not installed") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"{args[0]} timed out") from error
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"{args[0]} failed: {error.stderr.strip() or 'command failed'}") from error
    except OSError as error:
        raise RuntimeError(f"{args[0]} could not be started: {error}") from error
    if raw:
        return result.stdout
    return result.stdout.rstrip("\r\n") if args[0] == "nmcli" else result.stdout.strip()


def split_nmcli(line):
    return re.split(r"(?<!\\):", line.replace("\\\\", "\0")) if line else []


def unescape(value):
    return value.replace("\\:", ":").replace("\0", "\\")


@dataclass
class WifiState:
    networks: list = field(default_factory=list)
    ssid: str = "Not connected"
    ip: str = "Unavailable"
    mock: bool = False
    enabled: bool = False
    device: str = ""
    error: str = ""


def scan_wifi(rescan=True):
    if not shutil.which("nmcli") and is_wsl():
        return WifiState([{"ssid": "WSL Demo Network", "signal": "75", "security": "WPA2",
                           "active": False}], "WSL mock data", mock=True)
    state = WifiState(enabled=run(["nmcli", "radio", "wifi"]) == "enabled")
    devices = []
    for line in run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device", "status"]).splitlines():
        fields = [unescape(value) for value in split_nmcli(line)]
        if len(fields) == 3 and fields[1] == "wifi":
            devices.append(fields)
    if not devices:
        state.error = "No Wi-Fi adapter found"
        return state
    device = next((item for item in devices if item[2].startswith("connected")), devices[0])
    state.device = device[0]
    current_uuid = ""
    if device[2].startswith("connected"):
        current_uuid = run(["nmcli", "-g", "GENERAL.CON-UUID", "device", "show", state.device])
        state.ssid = run(["nmcli", "--escape", "no", "-g", "802-11-wireless.ssid", "connection", "show",
                          "uuid", current_uuid])
        addresses = run(["nmcli", "-g", "IP4.ADDRESS", "device", "show", state.device]).splitlines()
        state.ip = addresses[0].split("/")[0] if addresses else "Unavailable"
    if device[2] == "unmanaged":
        state.ssid = "Managed outside NetworkManager"
        state.error = f"{state.device} unmanaged: use next-boot Wi-Fi setup (README)"
        if shutil.which("iw"):
            try:
                link = run(["iw", "dev", state.device, "link"])
                for line in link.splitlines():
                    if line.lstrip().startswith("SSID: "):
                        state.ssid = line.lstrip()[6:]
            except RuntimeError as error:
                print(f"Cannot read externally managed Wi-Fi: {error}", file=sys.stderr)
        if shutil.which("ip"):
            try:
                addresses = json.loads(run(["ip", "-j", "address", "show", "dev", state.device]))
                state.ip = next((address["local"] for item in addresses
                                 for address in item.get("addr_info", [])
                                 if address.get("family") == "inet"), "Unavailable")
            except (RuntimeError, ValueError, KeyError, TypeError) as error:
                print(f"Cannot read externally managed Wi-Fi address: {error}", file=sys.stderr)
        return state
    if not state.enabled:
        return state
    profiles = {}
    try:
        for line in run(["nmcli", "-t", "-f", "UUID,TYPE", "connection", "show"]).splitlines():
            fields = [unescape(value) for value in split_nmcli(line)]
            if len(fields) == 2 and fields[1] in ("802-11-wireless", "wifi"):
                ssid = run(["nmcli", "--escape", "no", "-g", "802-11-wireless.ssid", "connection", "show",
                            "uuid", fields[0]])
                if ssid not in profiles or fields[0] == current_uuid:
                    profiles[ssid] = fields[0]
        output = run(["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "dev", "wifi", "list",
                      "ifname", state.device, "--rescan", "yes" if rescan else "no"], timeout=30)
    except RuntimeError as error:
        state.error = str(error)
        output = ""
    networks = {}
    in_use_key = None
    for line in output.splitlines():
        fields = [unescape(value) for value in split_nmcli(line)]
        if len(fields) == 4 and fields[1]:
            network = dict(active=fields[1] == state.ssid and device[2].startswith("connected"), ssid=fields[1],
                           signal=fields[2], security=fields[3], device=state.device,
                           uuid=profiles.get(fields[1], ""))
            key = (network["ssid"], network["security"])
            if fields[0] == "*" and network["active"]:
                in_use_key = key
            if key not in networks or int(network["signal"]) > int(networks[key]["signal"]):
                networks[key] = network
    matches = [item for item in networks.values() if item["active"]]
    active = next((item for item in matches if (item["ssid"], item["security"]) == in_use_key), None)
    if active is None and matches:
        active = max(matches, key=lambda item: int(item["signal"]))
    for item in networks.values():
        item["active"] = item is active
    state.networks = sorted(networks.values(), key=lambda item: (
        not item["active"], not bool(item["uuid"]), -int(item["signal"]), item["ssid"]))
    if current_uuid and not any(item["active"] for item in state.networks):
        state.networks.insert(0, dict(active=True, ssid=state.ssid, signal="--", security="Saved",
                                     device=state.device, uuid=current_uuid))
    return state


def connect_wifi(network, password):
    secured = network["security"] not in ("", "--")
    if not (network.get("uuid") and password is None):
        if "802.1X" in network["security"].upper() or "EAP" in network["security"].upper():
            raise RuntimeError("Enterprise Wi-Fi needs a configured NetworkManager profile")
        if secured and not password:
            raise ValueError("Enter the Wi-Fi password")
    if network.get("uuid"):
        if secured and password is not None:
            secret = "wep-key0" if network["security"] == "WEP" else "psk"
            run(["nmcli", "connection", "modify", "uuid", network["uuid"],
                 f"802-11-wireless-security.{secret}", password])
        args = ["nmcli", "--wait", "40", "connection", "up", "uuid", network["uuid"]]
    else:
        args = ["nmcli", "--wait", "40", "dev", "wifi", "connect", network["ssid"]]
        if secured:
            args += ["password", password]
    if network.get("device"):
        args += ["ifname", network["device"]]
    run(args, timeout=45)


def set_wifi_power(enabled):
    run(["nmcli", "radio", "wifi", "on" if enabled else "off"])


def disconnect_wifi(device):
    if not device:
        raise ValueError("No Wi-Fi adapter selected")
    run(["nmcli", "--wait", "15", "device", "disconnect", device], timeout=20)


def toggle_bluetooth(device):
    message = bluetooth_audio.toggle(device)
    if device["connected"]:
        return message
    try:
        if not bluetooth_audio.device_info(device["address"])["audio"]:
            return message
        # PipeWire creates the output a moment after BlueZ reports the connection.
        for attempt in range(16):
            try:
                select_bluetooth_audio(device)
                return message
            except RuntimeError:
                if attempt == 15:
                    raise
                time.sleep(0.5)
    except (OSError, ValueError, RuntimeError) as error:
        return f"{message}, but audio was not switched: {error}"


def select_bluetooth_audio(device):
    address = device["address"].upper()
    sinks = json.loads(run(["pactl", "-f", "json", "list", "sinks"]))
    if not isinstance(sinks, list) or any(not isinstance(item, dict) for item in sinks):
        raise ValueError("Invalid PipeWire audio output list")
    sink = next((item for item in sinks if (
        item.get("properties", {}).get("api.bluez5.address", "").upper() == address
        or item.get("properties", {}).get("device.string", "").upper() == address
        or item.get("name", "").startswith("bluez_output." + address.replace(":", "_")))), None)
    if sink is None:
        raise RuntimeError("No Bluetooth audio output yet; check PipeWire/WirePlumber and the audio profile")
    streams = json.loads(run(["pactl", "-f", "json", "list", "sink-inputs"]))
    if not isinstance(streams, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("index"), int) for item in streams):
        raise ValueError("Invalid PipeWire audio stream list")
    run(["pactl", "set-default-sink", sink["name"]])
    for stream in streams:
        run(["pactl", "move-sink-input", str(stream["index"]), sink["name"]])
    # Headphones can report zero volume on connect, which sounds like a dead link.
    run(["pactl", "set-sink-mute", sink["name"], "0"])
    channels = sink.get("volume", {}).values()
    if channels and all(channel.get("value") == 0 for channel in channels):
        run(["pactl", "set-sink-volume", sink["name"], "40%"])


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


@contextmanager
def _preserve_device_settings():
    relative = "config/settings_config.json"
    path = ROOT / relative
    if not path.is_file() or not run(["git", "-C", str(ROOT), "status", "--porcelain", "--", relative]):
        yield
        return
    if path.is_symlink():
        raise RuntimeError("Cannot automatically update a symlinked settings file")
    if run(["git", "-C", str(ROOT), "diff", "--cached", "--name-only", "--", relative]):
        raise RuntimeError("Settings have staged changes; unstage them before updating")
    contents = path.read_bytes()
    saved = json.loads(contents)
    load_settings(path)
    destination = DEVICE_USER_REVISION.parent / "update-backups"
    destination.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", dir=destination, prefix="settings-", suffix=".json",
                                     delete=False) as file:
        file.write(contents)
        backup = Path(file.name)
    previous = run(["git", "-C", str(ROOT), "stash", "list", "--format=%H"]).splitlines()
    stash = None
    completed = False
    try:
        run(["git", "-C", str(ROOT), "stash", "push", "--include-untracked",
             "--message", "SlabZero device settings", "--", relative], timeout=30)
        entries = run(["git", "-C", str(ROOT), "stash", "list", "--format=%H"]).splitlines()
        if not entries or (previous and entries[0] == previous[0]):
            raise RuntimeError("Git did not create a settings stash")
        stash = entries[0]
        yield
        completed = True
    except (OSError, ValueError, RuntimeError) as error:
        raise RuntimeError(f"{error}\nDevice settings backup: {backup}") from error
    finally:
        try:
            updated = saved
            if completed:
                updated = json.loads(path.read_bytes()) if path.exists() else {}
                if not isinstance(updated, dict):
                    raise ValueError("Updated settings must be a JSON object")
                moonlight = {**updated.get("moonlight", {}), **saved.get("moonlight", {})}
                updated.update(saved)
                updated["moonlight"] = moonlight
            save_settings(updated, path)
        except (OSError, ValueError, TypeError) as error:
            try:
                save_settings(saved, path)
            except (OSError, ValueError) as restore_error:
                raise RuntimeError(f"Cannot restore device settings; backup: {backup}: {restore_error}") from restore_error
            raise RuntimeError(f"Original settings restored, but updated defaults could not be merged; "
                               f"backup: {backup}: {error}") from error
        if stash is not None:
            try:
                entries = run(["git", "-C", str(ROOT), "stash", "list", "--format=%H"]).splitlines()
                if entries and entries[0] == stash:
                    run(["git", "-C", str(ROOT), "stash", "drop", "stash@{0}"])
                else:
                    print(f"Settings restored; retaining stash {stash} because the stash list changed", file=sys.stderr)
            except RuntimeError as error:
                raise RuntimeError(f"Settings restored, but stash cleanup failed; backup: {backup}: {error}") from error
        print(f"Device settings preserved; backup: {backup}", file=sys.stderr)


@contextmanager
def _preserve_device_runtime():
    def runtime_path(relative):
        relative_path = Path(relative)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise RuntimeError(f"Invalid device runtime path: {relative}")
        if any((ROOT / part).is_symlink()
               for part in (relative_path, *relative_path.parents[:-1])):
            raise RuntimeError(f"Cannot automatically update a symlinked runtime file: {relative}")
        return ROOT / relative_path

    patterns = [
        ":(literal)config/library_state.json",
        ":(glob)content/**/stats.json",
        ":(glob)**/__pycache__/*.pyc",
    ]
    git = ["git", "-C", str(ROOT)]
    status = run(git + ["status", "--porcelain=v1", "-z", "--untracked-files=all", "--", *patterns],
                 raw=True)
    if not status:
        yield
        return

    files = []
    for entry in status.rstrip("\0").split("\0"):
        state, relative = entry[:2], entry[3:]
        if state not in (" M", "??"):
            raise RuntimeError(f"Device runtime file has staged, deleted, or unsupported changes: {relative}")
        path = runtime_path(relative)
        if not path.is_file():
            raise RuntimeError(f"Cannot preserve runtime file: {relative}")
        is_cache = path.suffix == ".pyc" and path.parent.name == "__pycache__"
        files.append((relative, state == "??", is_cache, path.stat().st_mode & 0o777))

    previous = run(git + ["stash", "list", "--format=%H"]).splitlines()
    try:
        run(git + ["stash", "push", "--all", "--message", "SlabZero device runtime",
                   "--", *(f":(literal){relative}" for relative, _, _, _ in files)], timeout=30)
    except RuntimeError as error:
        entries = run(git + ["stash", "list", "--format=%H"]).splitlines()
        if entries and (not previous or entries[0] != previous[0]):
            raise RuntimeError(f"{error}\nDevice runtime stash retained: {entries[0]}") from error
        raise
    entries = run(git + ["stash", "list", "--format=%H"]).splitlines()
    if not entries or (previous and entries[0] == previous[0]):
        raise RuntimeError("Git did not create a device runtime stash")
    stash = entries[0]
    saved = []
    backup = None
    completed = False
    try:
        for relative, untracked, is_cache, mode in files:
            if is_cache:
                continue
            source = f"{stash}{'^3' if untracked else ''}:{relative}"
            try:
                contents = subprocess.run(git + ["show", source], capture_output=True,
                                          check=True, timeout=30).stdout
            except (OSError, subprocess.SubprocessError) as error:
                raise RuntimeError(f"Cannot read stashed device data {relative}: {error}") from error
            if backup is None:
                destination = DEVICE_USER_REVISION.parent / "update-backups"
                destination.mkdir(mode=0o700, parents=True, exist_ok=True)
                backup = Path(tempfile.mkdtemp(prefix="runtime-", dir=destination))
            backup_path = backup / relative
            backup_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            backup_path.write_bytes(contents)
            saved.append((relative, backup_path, mode))
        yield
        completed = True
    except (OSError, ValueError, RuntimeError) as error:
        raise RuntimeError(f"{error}\nDevice runtime stash retained: {stash}"
                           + (f"\nDevice runtime backup: {backup}" if backup else "")) from error
    finally:
        for relative, backup_path, mode in saved:
            temp = None
            try:
                path = runtime_path(relative)
                if run(git + ["status", "--porcelain", "--", f":(literal){relative}"]):
                    raise RuntimeError("device data changed during update")
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as file:
                    temp = file.name
                    file.write(backup_path.read_bytes())
                os.chmod(temp, mode)
                os.replace(temp, path)
            except (OSError, RuntimeError) as error:
                raise RuntimeError(f"Cannot restore device data {relative}; backup: {backup}; "
                                   f"stash retained: {stash}: {error}") from error
            finally:
                if temp and os.path.exists(temp):
                    os.unlink(temp)
        if completed:
            try:
                entries = run(git + ["stash", "list", "--format=%H"]).splitlines()
                if entries and entries[0] == stash:
                    run(git + ["stash", "drop", "stash@{0}"])
                else:
                    print(f"Device data restored; retaining stash {stash} because the stash list changed",
                          file=sys.stderr)
            except RuntimeError as error:
                raise RuntimeError(f"Device data restored, but stash cleanup failed; "
                                   f"backup: {backup}; stash: {stash}: {error}") from error
        if backup:
            print(f"Device runtime data preserved; backup: {backup}", file=sys.stderr)


def read_update_progress():
    try:
        with DEVICE_UPDATE_PROGRESS.open(encoding="utf-8") as file:
            content = file.read(32769)
        if len(content) > 32768:
            raise ValueError("Progress snapshot is too large")
        progress = json.loads(content)
        if (not isinstance(progress, dict)
                or not isinstance(progress.get("invocation"), str)
                or not re.fullmatch(r"[0-9a-f]{32}", progress["invocation"])
                or not isinstance(progress.get("line"), str)
                or not progress["line"] or len(progress["line"]) > 4096):
            raise ValueError("Invalid progress snapshot")
        return progress["invocation"], progress["line"]
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, ValueError) as error:
        raise RuntimeError(f"Cannot read installer output: {error}") from error


def update_repository(require_managed=False):
    managed = device_updates_enabled()
    if require_managed and not managed:
        raise RuntimeError("Protected updater is not installed. Run ./install.sh "
                           "--enable-device-updates once over SSH as the launcher user.")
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
    with _preserve_device_settings(), _preserve_device_runtime():
        if managed:
            run(["git", "-C", str(ROOT), "fetch", "--quiet",
                 DEVICE_UPDATE_REPOSITORY, "refs/heads/main"], timeout=120)
            run(["git", "-C", str(ROOT), "merge", "--ff-only", revision], timeout=120)
        else:
            run(["git", "-C", str(ROOT), "pull", "--ff-only"], timeout=120)
        after = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
        if managed and after != revision:
            raise RuntimeError("Local checkout does not match the installed revision; local commits were not overwritten")
    if managed:
        run(["bash", str(ROOT / "install.sh"), "--user-session"], timeout=30)
        DEVICE_USER_REVISION.parent.mkdir(parents=True, exist_ok=True)
        DEVICE_USER_REVISION.write_text(revision + "\n", encoding="ascii")
    return managed or before != after


@dataclass(frozen=True)
class UpdateCheck:
    available: bool
    installed: str = None
    target: str = None

    def __bool__(self):
        return self.available

    @property
    def message(self):
        installed = self.installed or "unknown version"
        if self.target is None:
            return f"Update available: {installed} → version unknown"
        if self.target == self.installed:
            return f"Update available: {installed} (new build)"
        return f"Update available: {installed} → {self.target}"


def _update_check(available, revision):
    target = None
    if available:
        try:
            target = parse_version(run(["git", "-C", str(ROOT), "show", f"{revision}:VERSION"]))
        except RuntimeError as error:
            print(f"Target version unavailable: {error}", file=sys.stderr)
    return UpdateCheck(available, read_version(ROOT / "VERSION"), target)


def _fetch_for_check(source):
    try:
        run(["git", "-C", str(ROOT), "fetch", "--quiet", *source], timeout=120)
    except RuntimeError as error:
        raise RuntimeError(f"Cannot check for updates (offline?): {error}") from error


def check_for_updates():
    if device_updates_enabled():
        _fetch_for_check([DEVICE_UPDATE_REPOSITORY, "refs/heads/main"])
        local = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
        upstream = run(["git", "-C", str(ROOT), "rev-parse", "FETCH_HEAD"])
        try:
            applied = DEVICE_USER_REVISION.read_text(encoding="ascii").strip()
        except FileNotFoundError:
            applied = None
        return _update_check(local != upstream or applied != upstream, upstream)
    _fetch_for_check(["origin"])
    local = run(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
    upstream = run(["git", "-C", str(ROOT), "rev-parse", "@{upstream}"])
    return _update_check(local != upstream, upstream)


def hide_terminal_console():
    try:
        descriptor = os.open("/dev/tty1", os.O_WRONLY | os.O_NOCTTY)
    except OSError:
        return
    try:
        os.write(descriptor, b"\033[2J\033[H\033[?25l")
    finally:
        os.close(descriptor)
