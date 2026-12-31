"""Moonlight log, failure messages and the Direct DRM handoff to scripts/session.sh."""
import os
from pathlib import Path
import re
import shutil


LOG_FILE = Path.home() / ".cache" / "slabzero" / "moonlight.log"
RK_LIBRARIES = tuple(Path(directory) / "libmoonlight-rk.so" for directory in
                     ("/usr/local/lib", "/usr/local/lib/aarch64-linux-gnu",
                      "/usr/lib/aarch64-linux-gnu", "/usr/lib"))
# File names shared with scripts/session.sh.
REQUEST_NAME = "slabzero-direct-stream"
STATUS_NAME = "slabzero-direct-status"


def is_moonlight(item):
    return "run-moonlight" in item.get("exec", "")


def direct_unavailable_reason(env=None):
    env = os.environ if env is None else env
    if env.get("SLABZERO_DRM_SESSION") != "1" or not env.get("XDG_RUNTIME_DIR"):
        return "run ./install.sh once, then reboot"
    if shutil.which("moonlight") is None:
        return "moonlight is not installed"
    if not any(path.is_file() for path in RK_LIBRARIES):
        return "Moonlight was built without Rockchip MPP"
    return None


def request_direct_stream():
    (Path(os.environ["XDG_RUNTIME_DIR"]) / REQUEST_NAME).touch()


def take_direct_status():
    """Exit status of the Direct DRM stream that just ended, or None."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        return None
    path = Path(runtime) / STATUS_NAME
    try:
        status = int(path.read_text(encoding="ascii"))
        path.unlink()
    except (OSError, ValueError):
        return None
    return status


def failure_message(log_file=None):
    try:
        with open(log_file or LOG_FILE, "rb") as file:
            file.seek(max(0, file.seek(0, os.SEEK_END) - 8192))
            lines = file.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return "Moonlight failed to start (no log)"
    text = "\n".join(lines)
    app = re.search(r"Can't find app (.*)", text)
    if app:
        reason = f"host has no app '{app[1]}' (Settings > Moonlight > App)"
    elif "You must pair" in text:
        reason = "not paired. Over SSH: moonlight pair <host>"
    elif "Autodiscovery failed" in text:
        reason = "no host found. Set Host in Settings > Moonlight"
    elif "Can't connect to server" in text or "Failed to connect" in text:
        reason = "cannot reach the host PC"
    else:
        reason = next((line.strip() for line in reversed(lines)
                       if line.strip() and not line.startswith("$ ")), "exited with an error")
    return f"Moonlight: {reason}"
