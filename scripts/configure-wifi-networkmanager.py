#!/usr/bin/env python3
"""Prepare the existing Netplan wlan0 connection for NetworkManager at next boot."""

from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile


WIFI_RENDERER_CONFIG = (
    b"network:\n  version: 2\n  wifis:\n    wlan0:\n      renderer: NetworkManager\n"
)


def command(args):
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode:
        # Netplan diagnostics can contain lines from credential-bearing YAML.
        raise RuntimeError(f"{args[0]} {args[1]} failed (exit {result.returncode}); "
                           "inspect its diagnostics locally before retrying")
    return result.stdout.strip()


def write_private(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def prepare_handover(root=Path("/")):
    netplan = root / "etc/netplan"
    if not netplan.is_dir():
        raise RuntimeError("No Netplan configuration found; no network changes made")
    generator = next((root / path for path in (
        "usr/libexec/netplan/generate", "usr/lib/netplan/generate", "lib/netplan/generate"
    ) if (root / path).is_file()), None)
    if generator is None:
        raise RuntimeError("Netplan generator not found; no network changes made")
    with tempfile.TemporaryDirectory(prefix="slabzero-wifi-") as directory:
        staging = Path(directory)
        staged_netplan = staging / "etc/netplan"
        staged_netplan.mkdir(parents=True)
        originals = {}
        for path in netplan.glob("*.yaml"):
            if path.is_symlink():
                raise RuntimeError("Symlinked Netplan files require manual setup")
            originals[path] = path.read_bytes()
            write_private(staged_netplan / path.name, originals[path])

        def get(key):
            return command(["netplan", "get", "--root-dir", str(staging), key])

        access_points = get("network.wifis.wlan0.access-points")
        if access_points in ("", "null", "{}"):
            raise RuntimeError("wlan0 has no Wi-Fi credentials in Netplan; "
                               "use a console to configure a saved NetworkManager connection first")
        for key in ("match.name", "set-name"):
            value = get(f"network.wifis.wlan0.{key}").strip("'\"")
            if value not in ("", "null", "wlan0"):
                raise RuntimeError("wlan0 configuration may target other interfaces; manual setup required")
        override = staged_netplan / "99-slabzero-wifi.yaml"
        if override.exists() and override.read_bytes() != WIFI_RENDERER_CONFIG:
            raise RuntimeError("Existing 99-slabzero-wifi.yaml requires manual setup")
        write_private(override, WIFI_RENDERER_CONFIG)
        if (get("network.wifis.wlan0.renderer").strip("'\"") != "NetworkManager"
                or get("network.wifis.wlan0.access-points") != access_points):
            raise RuntimeError("Staged Wi-Fi configuration did not preserve the connection")
        # The CLI's generate command reloads live udev even with --root-dir.
        command([str(generator), "--root-dir", str(staging)])
        staged_files = {netplan / path.name: path.read_bytes()
                        for path in staged_netplan.glob("*.yaml")}
        if not originals.keys() <= staged_files.keys():
            raise RuntimeError("Netplan removed an existing file; no live configuration changes made")
        changes = {path: data for path, data in staged_files.items()
                   if originals.get(path) != data}
        changes[root / "etc/NetworkManager/conf.d/90-slabzero-wifi.conf"] = (
            b"[device-slabzero-wlan0]\nmatch-device=interface-name:wlan0\nmanaged=1\n"
        )
        changes[root / "etc/udev/rules.d/99-slabzero-wifi-managed.rules"] = (
            b'SUBSYSTEM=="net", ACTION=="add|change", KERNEL=="wlan0", ENV{NM_UNMANAGED}="0"\n'
        )
        backup_parent = root / "var/backups/slabzero-wifi"
        backup_parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        backup = Path(tempfile.mkdtemp(dir=backup_parent))
        for path in changes:
            if path.is_symlink():
                raise RuntimeError(f"Manual setup required for symlink: {path}")
            originals[path] = path.read_bytes() if path.exists() else None
        for path, data in originals.items():
            if data is not None:
                destination = backup / path.relative_to(root)
                destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                write_private(destination, data)
        write_private(backup / "created-files.txt",
                      "".join(f"/{path.relative_to(root)}\n" for path in changes
                              if originals[path] is None).encode())
        command(["systemctl", "enable", "NetworkManager.service"])
        written = []
        try:
            for path, data in changes.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                write_private(path, data)
                written.append(path)
        except OSError as error:
            try:
                for path in reversed(written):
                    if originals[path] is None:
                        path.unlink()
                    else:
                        write_private(path, originals[path])
            except OSError as restore_error:
                raise RuntimeError(f"Restore failed: {restore_error}. Backup: {backup}") from error
            raise RuntimeError(f"Configuration restored after write failure. Backup: {backup}") from error
    return backup


def main():
    if os.geteuid() != 0:
        print("Run this one-time setup as root; it does not apply live network changes.", file=sys.stderr)
        return 1
    if not shutil.which("netplan") or not shutil.which("systemctl"):
        print("Netplan and systemd are required; no changes made.", file=sys.stderr)
        return 1
    try:
        backup = prepare_handover()
    except (OSError, RuntimeError) as error:
        print(f"Wi-Fi handover failed: {error}", file=sys.stderr)
        return 1
    print(f"Wi-Fi handover prepared. Private configuration backup: {backup}")
    print("Current Wi-Fi has NOT been restarted. Reboot when ready, then reconnect SSH.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
