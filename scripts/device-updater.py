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
import uuid


REPOSITORY = "https://github.com/L413/slabzero_launcher.git"
BRANCH = "main"
STATE = Path("/var/lib/slabzero-updater")
CONFIG = Path("/etc/slabzero-updater.json")
ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*?(?:\x07|\x1b\\))")


def publish_progress(invocation, line):
    line = "".join(char for char in ANSI_ESCAPE.sub("", line).expandtabs(4)
                   if char.isprintable()).strip()
    if not line:
        return
    pending = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=STATE, prefix=".progress-", delete=False,
                                         encoding="utf-8") as output:
            pending = Path(output.name)
            json.dump({"invocation": invocation, "line": line[:4096]}, output, ensure_ascii=False)
            output.flush()
            os.fchmod(output.fileno(), 0o644)
        pending.replace(STATE / "progress.json")
        pending = None
    finally:
        if pending is not None:
            pending.unlink()


def run_logged(args, *, env, cwd, report):
    with subprocess.Popen(args, env=env, cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, errors="replace",
                          bufsize=1) as process:
        if process.stdout is None:
            raise RuntimeError("Installer output pipe is unavailable")
        try:
            for line in process.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                report(line)
        except (OSError, RuntimeError, ValueError):
            process.stdout.close()
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise
        returncode = process.wait()
        if returncode:
            raise subprocess.CalledProcessError(returncode, args)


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
    invocation = os.environ.get("INVOCATION_ID") or uuid.uuid4().hex

    def report(line):
        publish_progress(invocation, line)

    report("Preparing trusted device update...")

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
        run_logged(
            ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never",
             "clone", "--depth", "1", "--single-branch", "--branch", BRANCH,
             REPOSITORY, str(source)],
            env=env, cwd=directory, report=report,
        )
        revision = subprocess.run(
            ["/usr/bin/git", "-C", str(source), "rev-parse", "HEAD"],
            env=env, cwd=directory, check=True, capture_output=True, text=True,
        ).stdout.strip()
        if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision):
            raise ValueError("The trusted checkout returned an invalid revision")
        run_logged(
            ["/bin/bash", "--noprofile", "--norc", str(source / "install.sh"),
             "--system-update", user],
            env=env, cwd=source, report=report,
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
    message = f"Installed trusted SlabZero revision {revision}"
    report(message)
    print(message, flush=True)


def main():
    try:
        if len(sys.argv) != 1:
            raise ValueError("The device updater does not accept arguments")
        update()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Device update failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
