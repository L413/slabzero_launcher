#!/usr/bin/env python3
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile


REPOSITORY = "https://github.com/L413/slabzero_launcher.git"
BRANCH = "main"
STATE = Path("/var/lib/slabzero-updater")
CONFIG = Path("/etc/slabzero-updater.json")


def protected_path(path, directory=False):
    info = path.lstat()
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected_type(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError(f"{path} must be root-owned and not writable by other users")


def update():
    if os.geteuid() != 0:
        raise PermissionError("The device updater must run through its root-owned system service")
    protected_path(CONFIG)
    protected_path(STATE, directory=True)
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    user = config.get("user") if isinstance(config, dict) else None
    if not isinstance(user, str) or not re.fullmatch(r"[a-z_][a-z0-9_-]*", user):
        raise ValueError("Invalid launcher user in the protected updater configuration")
    if pwd.getpwnam(user).pw_uid == 0:
        raise ValueError("The launcher user must not be root")

    env = {
        "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": str(STATE),
        "LANG": "C.UTF-8",
        "DEBIAN_FRONTEND": "noninteractive",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }
    with tempfile.TemporaryDirectory(prefix="update-", dir=STATE) as directory:
        source = Path(directory) / "source"
        subprocess.run(
            ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never",
             "clone", "--depth", "1", "--single-branch", "--branch", BRANCH,
             REPOSITORY, str(source)],
            env=env, cwd=directory, check=True,
        )
        revision = subprocess.run(
            ["/usr/bin/git", "-C", str(source), "rev-parse", "HEAD"],
            env=env, cwd=directory, check=True, capture_output=True, text=True,
        ).stdout.strip()
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision):
            raise ValueError("The trusted checkout returned an invalid revision")
        subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", str(source / "install.sh"),
             "--system-update", user],
            env=env, cwd=source, check=True,
        )
        pending = None
        try:
            with tempfile.NamedTemporaryFile("w", dir=STATE, delete=False, encoding="ascii") as output:
                pending = Path(output.name)
                output.write(revision + "\n")
                output.flush()
                os.fchmod(output.fileno(), 0o644)
            pending.replace(STATE / "revision")
            pending = None
        finally:
            if pending is not None:
                pending.unlink()
    print(f"Installed trusted SlabZero revision {revision}", flush=True)


def main():
    try:
        if len(sys.argv) != 1:
            raise ValueError("The device updater does not accept arguments")
        update()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Device update failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
