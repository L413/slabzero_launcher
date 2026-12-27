import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SetupTests(unittest.TestCase):
    def test_boot_optimization_records_and_restores_only_enabled_services(self):
        with tempfile.TemporaryDirectory() as directory:
            script = r'''
source "$1"
systemctl() { [[ "$*" == "is-enabled --quiet cups.service" ]]; }
sudo() { printf '%s\n' "$*" >> "$HOME/commands"; }
configure_boot_optimization
configure_boot_optimization
restore_boot_services
'''
            result = subprocess.run(["bash", "-c", script, "test", str(ROOT / "install.sh")],
                                    env=dict(os.environ, HOME=directory), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = (Path(directory) / "commands").read_text().splitlines()
            self.assertEqual(commands, ["-A systemctl disable cups.service", "-A systemctl enable cups.service"])
            self.assertFalse((Path(directory) / ".config/slabzero/boot-services-disabled").exists())

    def test_session_setup_is_idempotent_and_backs_up_existing_config(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            sway = home / ".config/sway"
            sway.mkdir(parents=True)
            (sway / "config").write_text("existing configuration\n")
            (home / ".bash_profile").write_text("echo existing\n")
            work = home / "work"
            work.mkdir()
            script = r'''
source "$1"
WORK_DIR="$2"
sudo() {
    case "$2" in cmp|test) return 1 ;; *) return 0 ;; esac
}
configure_session
configure_session
cat "$WORK_DIR/autologin.conf"
'''
            result = subprocess.run(["bash", "-c", script, "test", str(ROOT / "install.sh"), str(work)],
                                    env=dict(os.environ, HOME=directory), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((sway / "config").read_text(), (ROOT / "config/sway/config").read_text())
            backups = list(sway.glob("config.slabzero-backup-*"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(), "existing configuration\n")
            profile = (home / ".bash_profile").read_text()
            self.assertTrue(profile.startswith("echo existing\n"))
            self.assertEqual(profile.count("# BEGIN SLABZERO SWAY AUTOSTART"), 1)
            self.assertEqual((home / ".local/bin/slabzero-compositor").resolve(),
                             ROOT / "scripts/compositor.sh")
            self.assertIn(f"--autologin {pwd.getpwuid(os.getuid()).pw_name}", result.stdout)

    def test_launcher_starts_from_another_directory_and_loads_assets_and_apps(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

root = sys.argv[1]
sys.path.insert(0, root)
original_get = pygame.event.get
checked = False
def events():
    global checked
    result = original_get()
    caller = inspect.currentframe().f_back.f_globals
    if not checked and "categories" in caller:
        names = {item["name"] for category in caller["categories"] for item in category["items"]}
        assert {"PokeMMO", "Moonlight"} <= names, names
        assert caller["startup_sfx"] is not None
        assert caller["transition_logo"].get_width() == 96
        checked = True
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
runpy.run_path(os.path.join(root, "launcher.py"), run_name="__main__")
assert checked
"""
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                   SLABZERO_DESKTOP="1", PYGAME_HIDE_SUPPORT_PROMPT="1")
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(ROOT)],
                                    cwd=directory, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Logo asset unavailable", result.stderr)
        self.assertNotIn("Cannot load sound", result.stderr)

    def test_moonlight_entry_invokes_sdl_backend(self):
        manifest = json.loads((ROOT / "content/Games/moonlight/app.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            moonlight = Path(directory) / "moonlight"
            moonlight.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            moonlight.chmod(0o755)
            env = dict(os.environ, PATH=directory + os.pathsep + os.environ["PATH"])
            result = subprocess.run(manifest["exec"].split(), cwd=ROOT / "content/Games/moonlight",
                                    env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        from helpers.settings_store import load_settings
        config = load_settings()["moonlight"]
        expected = ["stream", "-platform", "sdl", "-bitrate", str(config["bitrate"] * 1000),
                    "-fps", str(config["fps"]), "-codec", config["codec"]]
        if config["host"]:
            expected.append(config["host"])
        self.assertEqual(result.stdout.splitlines(), expected)

    def test_pokemmo_entry_uses_configured_client_and_reports_missing_client(self):
        manifest = json.loads((ROOT / "content/Games/pokemmo/app.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, POKEMMO_DIR=directory)
            command = manifest["exec"].split()
            cwd = ROOT / "content/Games/pokemmo"
            result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PokeMMO client not found", result.stderr)
            (Path(directory) / "PokeMMO.sh").write_text('printf "started in %s\\n" "$PWD"\n')
            result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), f"started in {directory}")


if __name__ == "__main__":
    unittest.main()
