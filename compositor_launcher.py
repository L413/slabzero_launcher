import os
from pathlib import Path
import select
import shlex
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from helpers import music
from helpers.compositor import sway_tree
from helpers.launcher_control import CLOSE_LAUNCHER_EXIT, DIRECT_STREAM_EXIT
from helpers.settings_store import load_settings


ROOT = Path(__file__).resolve().parent
LAUNCHER_TITLE = "Slab Zero - OS Environment"


def start_wsl_centering():
    process = None
    try:
        script = (ROOT / "helpers" / "center_wsl_window.ps1").read_text(encoding="utf-8")
        process = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        ready, _, _ = select.select([process.stdout], [], [], 10)
        if not ready:
            raise RuntimeError("Windows centering helper did not start")
        response = process.stdout.readline().strip().split()
        if len(response) != 3 or response[0] != "READY":
            raise RuntimeError("Windows centering helper did not start")
        width, height = map(int, response[1:])
        if width < 0 or height < 0 or (width == 0) != (height == 0):
            raise ValueError("Invalid monitor dimensions")
        return process, (width, height)
    except (OSError, ValueError, RuntimeError) as error:
        if process is not None:
            process.terminate()
            _, stderr = process.communicate()
            if stderr.strip():
                print(stderr.strip(), file=sys.stderr)
        print(f"Cannot center WSLg window: {error}", file=sys.stderr)
        return None, (0, 0)


def finish_wsl_centering(process):
    if process is None:
        return
    try:
        _, stderr = process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        process.terminate()
        _, stderr = process.communicate()
        print("Cannot center WSLg window: helper timed out", file=sys.stderr)
        return
    if process.returncode:
        print(f"Cannot center WSLg window: {stderr.strip() or 'helper failed'}", file=sys.stderr)


def launcher_pid(tree):
    if tree.get("name") == LAUNCHER_TITLE and tree.get("pid"):
        return tree["pid"]
    for child in tree.get("nodes", []) + tree.get("floating_nodes", []):
        pid = launcher_pid(child)
        if pid is not None:
            return pid
    return None


def run_launcher():
    delay = 1
    while True:
        started = time.monotonic()
        result = subprocess.run([sys.executable, str(ROOT / "launcher.py")], cwd=ROOT, check=False)
        if result.returncode == CLOSE_LAUNCHER_EXIT:
            music.stop()
            return 0
        try:
            relaunch_on_close = load_settings()["relaunch_on_close"]
        except (OSError, ValueError) as error:
            print(f"Cannot read relaunch setting: {error}", file=sys.stderr)
            relaunch_on_close = False
        if result.returncode == DIRECT_STREAM_EXIT or (result.returncode == 0 and not relaunch_on_close):
            break
        if time.monotonic() - started >= 60:
            delay = 1
        print(f"Launcher exited with {result.returncode}; restarting in {delay}s", file=sys.stderr)
        time.sleep(delay)
        delay = min(delay * 2, 30)
    music.stop()
    command = b"exit"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(5)
        connection.connect(os.environ["SWAYSOCK"])
        connection.sendall(b"i3-ipc" + struct.pack("=II", len(command), 0) + command)
        try:
            connection.recv(14)
        except ConnectionResetError:
            pass
    return result.returncode


def main():
    if sys.argv[1:] == ["--controller-seat"]:
        from helpers.controller_seat import run_controller_seat
        try:
            run_controller_seat()
            return 0
        except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            print(f"Cannot configure controller/touch-only input: {error}", file=sys.stderr)
            return 1
    if sys.argv[1:] == ["--run-launcher"]:
        return run_launcher()
    if sys.argv[1:] in (["--toggle-overlay"], ["--screenshot"]):
        try:
            pid = launcher_pid(sway_tree())
            if pid is None:
                raise RuntimeError("Launcher window not found")
            os.kill(pid, signal.SIGUSR1 if sys.argv[1] == "--toggle-overlay" else signal.SIGUSR2)
            return 0
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            print(f"Cannot toggle the overlay: {error}", file=sys.stderr)
            return 1
    if sys.argv[1:]:
        print("Usage: python3 compositor_launcher.py [--run-launcher|--controller-seat|--toggle-overlay|--screenshot]", file=sys.stderr)
        return 2
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} --run-launcher"
    toggle_command = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} --toggle-overlay"
    screenshot_command = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} --screenshot"
    seat_command = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} --controller-seat"
    is_wsl = bool(os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP")) or "microsoft" in os.uname().release.lower()
    centering, (display_width, display_height) = (
        start_wsl_centering() if is_wsl else (None, (0, 0))
    )
    scale = (f"output * scale {min(display_width / 800, display_height / 480):.4f}\n"
             if display_width else "")
    resolution = f"{display_width}x{display_height}" if display_width else "800x480"
    config = f"""\
{"xwayland disable" if is_wsl else "xwayland enable"}
output * resolution {resolution}
output * bg #063235 solid_color
{scale}\
default_border none
default_floating_border none
focus_follows_mouse no
include ~/.config/sway/config.d/*
seat seat0 fallback false
exec {seat_command}
exec_always swaymsg -t send_tick slabzero-controller-seat
for_window [title="^Slab Zero - OS Environment$"] floating enable, move position 0 0
for_window [title="^Slab Zero - Gallery$"] fullscreen enable, focus
bindsym --no-repeat F12 exec {toggle_command}
bindsym --no-repeat Print exec {screenshot_command}
exec {command}
"""
    env = os.environ.copy()
    env["SLABZERO_COMPOSITOR"] = "1"
    env["SDL_VIDEODRIVER"] = "wayland"
    env["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"] = "1"
    if is_wsl:
        env.pop("DISPLAY", None)
        env.setdefault("WLR_RENDERER", "pixman")
    with tempfile.TemporaryDirectory(prefix="slabzero-compositor-") as directory:
        config_path = Path(directory) / "sway.conf"
        config_path.write_text(config, encoding="utf-8")
        try:
            process = subprocess.Popen(["sway", "-c", str(config_path)], cwd=ROOT, env=env)
        except OSError as error:
            if centering is not None:
                centering.terminate()
                centering.communicate()
            print(f"Cannot start the compositor: {error}", file=sys.stderr)
            return 1
        finish_wsl_centering(centering)
        return process.wait()


if __name__ == "__main__":
    sys.exit(main())
