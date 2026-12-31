import os
import re
import socket
import subprocess
import sys


DEFAULT = "slabzero"
HELPER = "/usr/local/libexec/slabzero-set-hostname"


def sanitize(name):
    name = re.sub(r"[\s_]+", "-", str(name).strip().lower())
    name = re.sub(r"[^a-z0-9-]", "", name).strip("-")
    return name[:32].rstrip("-") or DEFAULT


def active_hostname():
    """Return the name this device answers to as <name>.local."""
    # Avahi publishes e.g. slabzero-2 on a name collision without changing the
    # system host name, so ask it first.
    try:
        result = subprocess.run(
            ["busctl", "--system", "call", "org.freedesktop.Avahi", "/",
             "org.freedesktop.Avahi.Server", "GetHostNameFqdn"],
            capture_output=True, text=True, timeout=1)
        match = re.fullmatch(r's "([^".]+)\.local\.?"', result.stdout.strip())
        if result.returncode == 0 and match:
            return match.group(1)
    except (OSError, subprocess.SubprocessError):
        pass
    return socket.gethostname().split(".")[0] or DEFAULT


def apply(name):
    """Rename the device through the helper installed by install.sh."""
    if sys.platform != "linux" or not os.path.exists(HELPER):
        raise RuntimeError("Name saved, not applied: run install.sh once to allow renaming")
    try:
        result = subprocess.run(["sudo", "-n", HELPER, sanitize(name)],
                                capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(f"Name saved, not applied: {error}") from error
    if result.returncode:
        detail = (result.stderr.strip().splitlines() or ["unknown error"])[-1]
        if "password is required" in detail or "not allowed" in detail:
            detail = "no permission; run install.sh again"
        raise RuntimeError(f"Name saved, not applied: {detail}")
    return sanitize(name)
