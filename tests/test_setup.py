import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SetupTests(unittest.TestCase):
    def test_initial_session_setup_always_provisions_protected_updates(self):
        script = r'''
source "$1"
configure_user_session() { echo user; }
configure_system_session() { echo system; }
configure_device_updates() { echo updater; }
configure_session
'''
        result = subprocess.run(
            ["bash", "-c", script, "test", str(ROOT / "install.sh")],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["user", "system", "updater"])

    def test_device_update_provisioning_grants_only_the_fixed_service(self):
        script = r'''
source "$1"
WORK_DIR="$HOME/work"
mkdir -p "$WORK_DIR"
USER_NAME=device
sudo() {
    printf '%s\n' "$*" >> "$HOME/commands"
    case "${@: -1}" in
        /etc/sudoers.d/slabzero-update) cp "${@: -2:1}" "$HOME/sudoers" ;;
        /etc/slabzero-updater.json) cp "${@: -2:1}" "$HOME/updater.json" ;;
    esac
}
configure_device_updates
'''
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            result = subprocess.run(
                ["bash", "-c", script, "test", str(ROOT / "install.sh")],
                env=dict(os.environ, HOME=directory), capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((home / "sudoers").read_text(),
                             "device ALL=(root) NOPASSWD: /usr/bin/systemctl start slabzero-update.service\n")
            self.assertEqual(json.loads((home / "updater.json").read_text()), {"user": "device"})
            commands = (home / "commands").read_text()
            self.assertIn("visudo -cf", commands)
            self.assertIn("-o root -g root -m 644", commands)
            self.assertIn("systemctl daemon-reload", commands)

    def test_hostname_setup_renames_only_image_defaults(self):
        script = r'''
source "$1"
WORK_DIR="$2/work"
LOG="$2"
mkdir -p "$WORK_DIR"
USER_NAME=device
sudo() {
    printf '%s\n' "$*" >> "$LOG/commands-$current"
    [[ "${@: -1}" != /etc/sudoers.d/slabzero-hostname ]] || cp "${@: -2:1}" "$LOG/sudoers"
}
for current in radxa-zero3 armbian debian my-handheld slabzero; do
    configure_hostname "$current"
done
'''
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                ["bash", "-c", script, "test", str(ROOT / "install.sh"), directory],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rename = "/usr/local/libexec/slabzero-set-hostname slabzero"
            for current in ("radxa-zero3", "armbian", "debian", "my-handheld", "slabzero"):
                commands = (Path(directory) / f"commands-{current}").read_text().splitlines()
                self.assertEqual(rename in commands, current not in ("my-handheld", "slabzero"), current)
                self.assertIn("systemctl enable --now avahi-daemon", commands)
            self.assertEqual((Path(directory) / "sudoers").read_text(),
                             "device ALL=(root) NOPASSWD: /usr/local/libexec/slabzero-set-hostname\n")

    def test_hostname_helper_rejects_bad_names_and_updates_hosts(self):
        helper = str(ROOT / "scripts/set-hostname.sh")
        for name in ("", "Upper", "-a", "a-", "a.b", "a b", "a" * 33, "--help"):
            result = subprocess.run(["bash", helper, name], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, name)
        with tempfile.TemporaryDirectory() as directory:
            hosts = Path(directory) / "hosts"
            for before, after in (
                    ("127.0.0.1 localhost\n127.0.1.1 old old.lan\n::1 localhost\n",
                     "127.0.0.1 localhost\n127.0.1.1\tnew old.lan\n::1 localhost\n"),
                    ("127.0.0.1 localhost\n", "127.0.0.1 localhost\n127.0.1.1\tnew\n")):
                hosts.write_text(before)
                subprocess.run(["bash", "-c", 'source "$1"; update_hosts "$2" old new', "test",
                                helper, str(hosts)], check=True)
                self.assertEqual(hosts.read_text(), after)

    def test_user_session_configuration_never_requests_privilege(self):
        script = r'''
source "$1"
sudo() { echo "Unexpected privileged command" >&2; exit 99; }
configure_user_session
configure_user_session
'''
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            result = subprocess.run(
                ["bash", "-c", script, "test", str(ROOT / "install.sh")],
                env=dict(os.environ, HOME=directory), capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((home / ".local/bin/slabzero-compositor").resolve(),
                             ROOT / "scripts/compositor.sh")
            profile = (home / ".bash_profile").read_text()
            self.assertEqual(profile.count("# BEGIN SLABZERO SWAY AUTOSTART"), 1)

    def test_user_session_replaces_an_older_autostart_block(self):
        script = r'''
source "$1"
configure_user_session
'''
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / ".bash_profile"
            profile.write_text(
                "export KEEP=1\n# BEGIN SLABZERO SWAY AUTOSTART\n"
                "    exec sway\n# END SLABZERO SWAY AUTOSTART\n")
            result = subprocess.run(
                ["bash", "-c", script, "test", str(ROOT / "install.sh")],
                env=dict(os.environ, HOME=directory), capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            contents = profile.read_text()
            self.assertTrue(contents.startswith("export KEEP=1\n"))
            self.assertEqual(contents.count("# BEGIN SLABZERO SWAY AUTOSTART"), 1)
            self.assertNotIn("    exec sway\n", contents)
            self.assertIn("exec systemd-cat -t slabzero-sway sway", contents)

    def test_system_session_configuration_does_not_touch_the_user_home(self):
        script = r'''
source "$1"
WORK_DIR="$2/work"
mkdir -p "$WORK_DIR"
HOME="$2/untouched-home"
USER_NAME=device
sudo() { return 0; }
configure_system_session
[[ ! -e "$HOME" ]]
'''
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                ["bash", "-c", script, "test", str(ROOT / "install.sh"), directory],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_boot_splash_preserves_boot_arguments_and_is_idempotent(self):
        script = r'''
source "$1"
WORK_DIR="$2/work"
mkdir -p "$WORK_DIR"
update-grub() { return 0; }
sudo() {
    printf '%s\n' "$*" >> "$HOME/commands"
    case "$1" in
        apt-get|plymouth-set-default-theme|update-initramfs|update-grub|systemctl) return 0 ;;
        install)
            if [[ "$2" == -d ]]; then
                mkdir -p "$HOME/etc/default/grub.d" "$HOME/etc/systemd/system/plymouth-quit.service.d"
                return 0
            fi
            if [[ "${@: -1}" == /usr/share/plymouth/themes/slabzero/* ]]; then
                return 0
            fi
            ;;
    esac
    command "$@"
}
configure_boot_splash "$HOME/boot" "$HOME/etc"
configure_boot_splash "$HOME/boot" "$HOME/etc"
'''
        for kind in ("armbian", "grub"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                (home / "boot").mkdir()
                (home / "etc/default").mkdir(parents=True)
                if kind == "armbian":
                    target = home / "boot/armbianEnv.txt"
                    original = (
                        "# board settings\nrootdev=UUID=keep-me\nconsole=both\n"
                        "verbosity=7\nbootlogo=true\n"
                        "extraargs=cma=128M loglevel=7 splash=verbose console=tty1 vt.global_cursor_default=1\n"
                    )
                else:
                    target = home / "etc/default/grub"
                    original = 'GRUB_CMDLINE_LINUX_DEFAULT="cma=128M"\n'
                target.write_text(original)
                result = subprocess.run(
                    ["bash", "-c", script, "test", str(ROOT / "install.sh"), directory],
                    env=dict(os.environ, HOME=directory), capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue((home / ".hushlogin").exists())
                commands = (home / "commands").read_text()
                self.assertEqual(commands.count("update-initramfs -u -k all"), 2)
                self.assertEqual(commands.count("plymouth-set-default-theme slabzero"), 2)
                if kind == "armbian":
                    configured = target.read_text()
                    self.assertIn("# board settings\nrootdev=UUID=keep-me\n", configured)
                    # bootlogo=false would make Armbian add splash=verbose.
                    self.assertIn("console=serial\nverbosity=0\nbootlogo=true\n", configured)
                    self.assertNotIn("console=both", configured)
                    self.assertIn("cma=128M", configured)
                    args = configured.split("extraargs=")[1].split()
                    self.assertEqual(args.count("splash"), 1)
                    self.assertNotIn("splash=verbose", args)
                    self.assertNotIn("console=tty1", args)
                    self.assertIn("loglevel=0", args)
                    self.assertIn("vt.global_cursor_default=0", args)
                    self.assertNotIn("loglevel=7", args)
                    self.assertIn("plymouth.ignore-serial-consoles", args)
                    self.assertEqual(len(list(target.parent.glob(target.name + ".slabzero-backup-*"))), 1)
                else:
                    self.assertEqual(target.read_text(), original)
                    configured = home / "etc/default/grub.d/99-slabzero-splash.cfg"
                    sourced = subprocess.run(
                        ["bash", "-c", 'source "$1"; source "$2"; printf "%s" "$GRUB_CMDLINE_LINUX_DEFAULT"',
                         "test", str(target), str(configured)],
                        capture_output=True, text=True, check=True,
                    )
                    self.assertTrue(sourced.stdout.startswith("cma=128M quiet splash "))
                    self.assertEqual(commands.count("update-grub"), 2)

    def test_boot_splash_rejects_unknown_or_ambiguous_boot_configuration(self):
        script = r'''
source "$1"
WORK_DIR="$HOME/work"
mkdir -p "$WORK_DIR"
sudo() { echo "Unexpected privileged command" >&2; exit 99; }
configure_boot_splash "$HOME/boot" "$HOME/etc"
'''
        for content in (None, "extraargs=first\nextraargs=second\n", 'extraargs="cma=128M"\n'):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                (home / "boot").mkdir()
                if content is not None:
                    (home / "boot/armbianEnv.txt").write_text(content)
                result = subprocess.run(
                    ["bash", "-c", script, "test", str(ROOT / "install.sh")],
                    env=dict(os.environ, HOME=directory), capture_output=True, text=True,
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn("Unexpected privileged command", result.stderr)
                self.assertFalse((home / ".hushlogin").exists())
                if content is not None:
                    self.assertEqual((home / "boot/armbianEnv.txt").read_text(), content)

    def test_supported_debian_and_armbian_releases(self):
        cases = [
            ('ID=debian\nVERSION_ID="12"\nVERSION_CODENAME=bookworm\n', True),
            ('ID=debian\nVERSION_ID="13"\nVERSION_CODENAME=trixie\n', True),
            ('ID=armbian\nVERSION_ID="26.11.3"\nVERSION_CODENAME=trixie\n', True),
            ('ID=armbian\nVERSION_ID="26.11.3"\nDEBIAN_CODENAME=bookworm\n', True),
            ('ID=ubuntu\nVERSION_CODENAME=trixie\n', False),
            ('ID=armbian\nVERSION_CODENAME=noble\n', False),
        ]
        with tempfile.TemporaryDirectory() as directory:
            release = Path(directory) / "os-release"
            for content, expected in cases:
                with self.subTest(content=content):
                    release.write_text(content)
                    result = subprocess.run(
                        ["bash", "-c", 'source "$1"; supported_release "$2"',
                         "test", str(ROOT / "install.sh"), str(release)],
                        capture_output=True, text=True)
                    self.assertEqual(result.returncode == 0, expected, result.stderr)

    def test_boot_optimization_records_and_restores_only_enabled_services(self):
        with tempfile.TemporaryDirectory() as directory:
            script = r'''
source "$1"
systemctl() { [[ "$*" == "is-enabled --quiet cups.service" || "$*" == "is-enabled --quiet apt-daily.timer" ]]; }
sudo() { printf '%s\n' "$*" >> "$HOME/commands"; }
configure_boot_optimization
configure_boot_optimization
restore_boot_services
'''
            result = subprocess.run(["bash", "-c", script, "test", str(ROOT / "install.sh")],
                                    env=dict(os.environ, HOME=directory), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            commands = (Path(directory) / "commands").read_text().splitlines()
            self.assertEqual(commands, ["systemctl disable cups.service",
                                        "systemctl disable --now apt-daily.timer",
                                        "systemctl enable cups.service",
                                        "systemctl enable --now apt-daily.timer"])
            self.assertFalse((Path(directory) / ".config/slabzero/boot-services-disabled").exists())

    def test_direct_drm_session_runs_the_stream_between_sway_sessions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # The first Sway run asks for a stream; the second one is the return.
            (root / "sway").write_text(
                '#!/bin/sh\necho "sway $SLABZERO_DRM_SESSION" >> "$LOG"\n'
                '[ -e "$XDG_RUNTIME_DIR/again" ] && exit 0\n'
                'touch "$XDG_RUNTIME_DIR/again" "$XDG_RUNTIME_DIR/slabzero-direct-stream"\n')
            (root / "python3").write_text('#!/bin/sh\necho "stream $2" >> "$LOG"\nexit 3\n')
            for name in ("sway", "python3"):
                (root / name).chmod(0o755)
            log = root / "log"
            env = dict(os.environ, PATH=directory + os.pathsep + os.environ["PATH"],
                       XDG_RUNTIME_DIR=directory, LOG=str(log))
            result = subprocess.run(["bash", str(ROOT / "scripts/session.sh")], env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(log.read_text().splitlines(), ["sway 1", "stream --direct", "sway 1"])
            self.assertEqual((root / "slabzero-direct-status").read_text(), "3\n")

    def test_zram_respects_armbian_and_other_managers(self):
        script = r'''
source "$1"
WORK_DIR="$2"
dpkg-query() {
    [[ "$MODE" == legacy && "$*" == *zram-config ]] && printf installed
    [[ "$MODE" == generator && "$*" == *systemd-zram-generator ]] && printf installed
    return 0
}
systemctl() {
    [[ "$MODE" == armbian && "$3" == armbian-zram-config.service ]] ||
    [[ "$MODE" == conflict && ( "$3" == armbian-zram-config.service || "$3" == zramswap.service ) ]]
}
swapon() {
    [[ "$MODE" != unknown ]] || printf '/dev/zram0\n'
    [[ "$MODE" != inspection_error ]]
}
sudo() {
    printf '%s\n' "$*" >> "$COMMAND_LOG"
    case "$1" in cp|install) command "$@" ;; esac
}
configure_zram "$3"
configure_zram "$3"
'''
        for mode in ("armbian", "conflict", "legacy", "generator", "unknown", "inspection_error", "debian"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                work = root / "work"
                work.mkdir()
                armbian = root / "armbian-zram-config"
                armbian.write_text("ENABLED=true\nZRAM_PERCENTAGE=200\nRAMLOG_ALGORITHM=lz4\n")
                commands_path = root / "commands"
                result = subprocess.run(["bash", "-c", script, "test", str(ROOT / "install.sh"),
                                         str(work), directory],
                                        env=dict(os.environ, MODE=mode, COMMAND_LOG=str(commands_path)),
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                commands = commands_path.read_text() if commands_path.exists() else ""
                self.assertNotIn("restart", commands)
                if mode == "armbian":
                    self.assertIn("ZRAM_PERCENTAGE=50\n", armbian.read_text())
                    self.assertIn("RAMLOG_ALGORITHM=lz4\n", armbian.read_text())
                    self.assertNotIn("apt-get", commands)
                    self.assertEqual(len(list(root.glob("armbian-zram-config.slabzero-backup-*"))), 1)
                elif mode == "debian":
                    self.assertIn("PERCENT=50\n", (root / "zramswap").read_text())
                    self.assertIn("apt-get install -y zram-tools", commands)
                else:
                    self.assertEqual(commands, "")
                    self.assertIn("manually", result.stderr)

    def test_moonlight_falls_back_to_sdl_when_mpp_build_fails(self):
        script = r'''
source "$1"
WORK_DIR="$2"
MOONLIGHT_VERSION=v-test-moonlight
apt-cache() { [[ "$2" != librockchip-mpp-dev ]] || printf '  Candidate: 1\n'; return 0; }
sudo() { return 0; }
git() { return 0; }
cmake() {
    printf '%s\n' "$*" >> "$COMMAND_LOG"
    if [[ "$*" == *CMAKE_DISABLE_FIND_PACKAGE_Rockchip=TRUE* ]]; then touch "$WORK_DIR/fallback"; fi
    if [[ "$1" == --build && ! -f "$WORK_DIR/fallback" ]]; then return 1; fi
    return 0
}
install_moonlight
cat "$WORK_DIR/moonlight-marker"
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            work = root / "work"
            work.mkdir()
            log = root / "commands"
            result = subprocess.run(["bash", "-c", script, "test", str(ROOT / "install.sh"), str(work)],
                                    env=dict(os.environ, COMMAND_LOG=str(log)), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("v-test-moonlight mpp=false", result.stdout)
            self.assertIn("CMAKE_DISABLE_FIND_PACKAGE_Rockchip=TRUE", log.read_text())
            self.assertIn("--parallel 1", log.read_text())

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
    case "$1" in cmp|test) return 1 ;; *) return 0 ;; esac
}
configure_session
configure_session
cat "$WORK_DIR/autologin.conf"
cat "$WORK_DIR/slabzero-power"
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
            self.assertIn("--noissue", result.stdout)
            self.assertIn(
                "/usr/bin/systemctl poweroff, /usr/bin/systemctl reboot",
                result.stdout,
            )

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
        assert not pygame.mouse.get_visible()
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

    def test_scanner_keeps_apps_with_missing_and_corrupt_icons(self):
        driver = r'''
import inspect
import os
from pathlib import Path
import pygame
import runpy
import sys

root = Path(sys.argv[1])
fallback = root / "assets/images/no-icon.png"
fallback.parent.mkdir(parents=True)
pygame.init()
image = pygame.Surface((12, 12), pygame.SRCALPHA)
image.fill((255, 0, 0, 255))
pygame.image.save(image, fallback)
custom = root / "content/Games/valid/custom.png"
image.fill((0, 255, 0, 255))
pygame.image.save(image, custom)
original_load = pygame.image.load
loads = []
def load(path, *args):
    if str(path) == str(fallback):
        loads.append(path)
    return original_load(path, *args)
pygame.image.load = load
original_events = pygame.event.get
checked = False
def events():
    global checked
    result = original_events()
    state = inspect.currentframe().f_back.f_globals
    if not checked and "categories" in state:
        items = {item["name"]: item for category in state["categories"] for item in category["items"]}
        for name in ("no field", "missing", "corrupt"):
            assert items[name]["icon"].get_at((36, 36))[:3] == (255, 0, 0), name
        assert items["valid"]["icon"].get_at((36, 36))[:3] == (0, 255, 0)
        assert len(loads) == 1, loads
        checked = True
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
runpy.run_path(str(root / "launcher.py"), run_name="__main__")
assert checked
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copyfile(ROOT / "src/launcher.py", root / "launcher.py")
            for name, icon in (("no field", None), ("missing", "missing.png"),
                               ("corrupt", "corrupt.png"), ("valid", "custom.png")):
                app = root / "content/Games" / name
                app.mkdir(parents=True)
                manifest = {"name": name, "exec": "example"}
                if icon is not None:
                    manifest["icon"] = icon
                (app / "app.json").write_text(json.dumps(manifest))
                if name == "corrupt":
                    (app / icon).write_text("not an image")
            env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                       SLABZERO_DESKTOP="1", PYGAME_HIDE_SUPPORT_PROMPT="1",
                       PYTHONPATH=str(ROOT))
            result = subprocess.run([sys.executable, "-B", "-c", driver, directory],
                                    cwd=directory, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_moonlight_entry_invokes_sdl_backend(self):
        manifest = json.loads((ROOT / "content/Games/moonlight/app.json").read_text())
        with tempfile.TemporaryDirectory() as directory:
            moonlight = Path(directory) / "moonlight"
            moonlight.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            moonlight.chmod(0o755)
            env = dict(os.environ, PATH=directory + os.pathsep + os.environ["PATH"], HOME=directory)
            result = subprocess.run(manifest["exec"].split(), cwd=ROOT / "content/Games/moonlight",
                                    env=env, capture_output=True, text=True)
            log = (Path(directory) / ".cache/slabzero/moonlight.log").read_text()
        self.assertEqual(result.returncode, 0, result.stderr + log)
        from helpers.settings_store import load_settings
        config = load_settings()["moonlight"]
        expected = ["stream", "-platform", "sdl", "-bitrate", str(config["bitrate"] * 1000),
                    "-fps", str(config["fps"]), "-codec", config["codec"], "-app", config["app"]]
        if config["host"]:
            expected.append(config["host"])
        self.assertEqual([line for line in log.splitlines() if not line.startswith("$ ")], expected)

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
