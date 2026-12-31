import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import pygame
import moonlight
import settings_app
import settings_services as service
from src.setup_wizard import SetupWizard
from helpers import bluetooth_audio, controller_support, file_drop, portal_hostname
from helpers.backup import backup_config
from helpers.cpu_profiles import apply_profile
from helpers.settings_store import load_settings, save_settings
from osk import OnScreenKeyboard


class SettingsServicesTests(unittest.TestCase):
    def test_installer_progress_snapshot_is_bounded_and_errors_are_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "progress.json"
            with patch.object(service, "DEVICE_UPDATE_PROGRESS", path):
                self.assertIsNone(service.read_update_progress())
                path.write_text(json.dumps({"invocation": "a" * 32, "line": "Building package"}))
                self.assertEqual(service.read_update_progress(), ("a" * 32, "Building package"))
                for data in ('{"line":"missing invocation"}', 'invalid json', "x" * 32769):
                    path.write_text(data)
                    with self.assertRaisesRegex(RuntimeError, "Cannot read installer output"):
                        service.read_update_progress()

    def test_launcher_autostart_block_is_enabled_and_removed_safely(self):
        with tempfile.TemporaryDirectory() as directory:
            profile = Path(directory) / ".bash_profile"
            profile.write_text('export EXAMPLE=1\n', encoding="utf-8")
            self.assertTrue(service.set_launcher_autostart(True, profile))
            enabled = profile.read_text(encoding="utf-8")
            self.assertIn(service.AUTOSTART_BEGIN, enabled)
            self.assertIn("exec systemd-cat -t slabzero-sway sway", enabled)
            self.assertFalse(service.set_launcher_autostart(True, profile))
            self.assertTrue(service.set_launcher_autostart(False, profile))
            self.assertEqual(profile.read_text(encoding="utf-8"), "export EXAMPLE=1\n")
            self.assertFalse(service.set_launcher_autostart(False, profile))

    def test_minimal_system_command_failures_are_reported(self):
        with patch.object(service.subprocess, "run", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(RuntimeError, "nmcli could not be started"):
                service.run(["nmcli"])
        with patch.object(bluetooth_audio.shutil, "which", return_value="/usr/bin/bluetoothctl"), \
             patch.object(bluetooth_audio.subprocess, "run", return_value=Mock(
                 stdout="No default controller available", stderr="")):
            with self.assertRaisesRegex(RuntimeError, "No default controller"):
                bluetooth_audio.command("devices")

    def test_bluetooth_lists_audio_and_connects_or_disconnects(self):
        with patch.object(bluetooth_audio, "command", side_effect=[
                "Powered: yes", "", "Device AA:BB:CC:DD:EE:FF Earbuds\nDevice 00:11:22:33:44:55 Mouse",
                "Icon: audio-headset\nPaired: yes\nConnected: no", "Icon: input-mouse"]):
            state = bluetooth_audio.scan(on_device=True)
        self.assertFalse(state.mock)
        self.assertEqual(len(state.devices), 2)
        self.assertTrue(state.devices[0]["audio"])
        with patch.object(bluetooth_audio, "command") as command, \
             patch.object(bluetooth_audio, "device_info", side_effect=[
                 state.devices[0], dict(state.devices[0], connected=True, trusted=True),
                 dict(state.devices[0], connected=True), state.devices[0]]):
            bluetooth_audio.toggle(state.devices[0], on_device=True)
            self.assertEqual(command.call_args.args[-2:], ("connect", "AA:BB:CC:DD:EE:FF"))
            bluetooth_audio.toggle(dict(state.devices[0], connected=True), on_device=True)
            self.assertEqual(command.call_args.args[0], "disconnect")
        self.assertTrue(bluetooth_audio.scan(on_device=False).mock)

    def test_unnamed_bluetooth_devices_are_listed_after_named_ones(self):
        with patch.object(bluetooth_audio, "command", side_effect=[
                "Powered: yes",
                "Device 59:4C:91:06:A4:51 59-4C-91-06-A4-51\nDevice AA:BB:CC:DD:EE:FF Zed Pad",
                "Alias: 59-4C-91-06-A4-51", "Alias: Zed Pad"]):
            state = bluetooth_audio.scan(on_device=True, discover=False)
        self.assertEqual([item["name"] for item in state.devices], ["Zed Pad", "59-4C-91-06-A4-51"])

    def test_setup_wizard_saves_deadzone_favorites_and_default(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            library = root / "library.json"
            game = {"name": "Game", "dir": str(root / "game"), "exec": "game", "category": "Games"}
            with patch("src.setup_wizard.service.scan_wifi", return_value=service.WifiState(
                    [], "Offline", "Unavailable", True)), \
                 patch("src.setup_wizard.MenuSounds") as sounds:
                wizard = SetupWizard([{"id": "games", "items": [game]}], settings, library)
                try:
                    wizard.future.result(timeout=3)
                    wizard.poll()
                    wizard.action("select")
                    wizard.action("right")
                    wizard.action("select")
                    wizard.action("select")
                    wizard.action("right")
                    wizard.action("down")
                    wizard.action("select")
                    self.assertTrue(wizard.done)
                    saved = load_settings(settings)
                    self.assertTrue(saved["setup_completed"])
                    self.assertEqual(saved["deadzone"], 0.6)
                    self.assertEqual(saved["default_app"], str(root / "game"))
                    self.assertEqual(wizard.library["favorites"], [str(root / "game")])
                    self.assertEqual([call.args[0] for call in sounds.return_value.play.call_args_list],
                                     ["minor_select", "move", "minor_select", "minor_select",
                                      "minor_select", "move", "select"])
                finally:
                    wizard.close()

    def test_keyboard_sound_mapping(self):
        from helpers.menu_sounds import keyboard_sound
        keyboard = OnScreenKeyboard("Test", "abc")
        self.assertEqual(keyboard_sound(keyboard, "right"), "move")
        self.assertEqual(keyboard_sound(keyboard, "select"), "minor_select")
        self.assertEqual(keyboard_sound(keyboard, "back"), "back")
        keyboard.row, keyboard.column = 4, 3
        self.assertEqual(keyboard_sound(keyboard, "select"), "back")

    def test_power_confirmation_waits_for_shutdown_sound(self):
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        events = Mock()
        app.sounds = events.sounds
        app.submit = events.submit
        for action in ("reboot", "shutdown"):
            with self.subTest(action=action):
                events.reset_mock()
                app.confirm = action
                app.confirm_action()
                self.assertEqual(events.mock_calls[:2], [call.sounds.play("select"),
                                                         call.sounds.play_wait("shutdown")])
                self.assertEqual(events.mock_calls[2].args[0], "power")
                self.assertEqual(events.mock_calls[2].args[1:], (
                    service.request_power, action
                ))

    def test_power_requests_use_noninteractive_scoped_systemctl_commands(self):
        for action, systemctl_action in (("reboot", "reboot"), ("shutdown", "poweroff")):
            with self.subTest(action=action), patch.object(service, "run") as run:
                service.request_power(action)
                run.assert_called_once_with(
                    ["sudo", "-n", "/usr/bin/systemctl", systemctl_action]
                )

    def test_file_drop_authenticates_and_confines_uploads(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_dir = root / "state"
            with patch.object(file_drop, "ROOT", root), patch.object(file_drop, "STATE_DIR", state_dir), \
                 patch.object(file_drop, "STATE", state_dir / "state.json"):
                server = threading.Thread(target=file_drop.serve, args=("127.0.0.1", 0))
                server.start()
                try:
                    deadline = time.monotonic() + 5
                    while not file_drop.STATE.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    state = file_drop.status()
                    url = f'http://127.0.0.1:{state["port"]}/upload'
                    def upload(name, code):
                        request = Request(url, data=b"rom", headers={"X-Code": code, "X-Filename": name})
                        return urlopen(request, timeout=2)
                    with self.assertRaises(HTTPError) as denied:
                        upload("game.rom", "wrong")
                    self.assertEqual(denied.exception.code, 403)
                    with self.assertRaises(HTTPError) as traversal:
                        upload("..%2Fconfig.json", state["code"])
                    self.assertEqual(traversal.exception.code, 400)
                    with upload("game.rom", state["code"]) as response:
                        self.assertEqual(response.status, 201)
                    self.assertEqual((root / "uploads/game.rom").read_bytes(), b"rom")
                    with self.assertRaises(HTTPError) as collision:
                        upload("game.rom", state["code"])
                    self.assertEqual(collision.exception.code, 409)
                finally:
                    if file_drop.STATE.exists():
                        file_drop.stop()
                    server.join(timeout=5)
                self.assertFalse(server.is_alive())

    def test_cpu_profiles_apply_only_supported_governors_and_stub_off_device(self):
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / "policy0"
            policy.mkdir()
            (policy / "scaling_available_governors").write_text("powersave schedutil performance")
            governor = policy / "scaling_governor"
            governor.write_text("schedutil")
            self.assertIn("Desktop", apply_profile("Turbo", directory, on_device=False))
            self.assertEqual(governor.read_text(), "schedutil")
            apply_profile("Turbo", directory, on_device=True)
            self.assertEqual(governor.read_text(), "performance")
            (policy / "scaling_available_governors").write_text("performance")
            with self.assertRaises(RuntimeError):
                apply_profile("Battery Saver", directory, on_device=True)
            self.assertEqual(governor.read_text(), "performance")

    def test_cpu_profile_rolls_back_after_partial_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("policy0", "policy1"):
                policy = root / name
                policy.mkdir()
                (policy / "scaling_available_governors").write_text("schedutil performance")
                (policy / "scaling_governor").write_text("schedutil")
            original = Path.write_text
            def failing_write(path, data, *args, **kwargs):
                if path == root / "policy1/scaling_governor" and data == "performance":
                    raise PermissionError("test denial")
                return original(path, data, *args, **kwargs)
            with patch.object(Path, "write_text", failing_write), self.assertRaises(RuntimeError):
                apply_profile("Turbo", root, on_device=True)
            self.assertEqual((root / "policy0/scaling_governor").read_text(), "schedutil")

    def test_nmcli_escaped_networks_and_arguments(self):
        def fake_run(args, timeout=15):
            if args[1:3] == ["radio", "wifi"]:
                return "enabled"
            if "list" in args:
                return r"*:Cafe\: Guest:89:WPA2" + "\n:Open:40:--"
            if "status" in args:
                return "wlan0:wifi:connected"
            if "GENERAL.CON-UUID" in args:
                return "uuid1"
            if "802-11-wireless.ssid" in args:
                return "Cafe: Guest"
            if "IP4.ADDRESS" in args:
                return "192.168.1.4/24"
            return "uuid1:802-11-wireless"
        with patch.object(service, "run", side_effect=fake_run), patch.object(service, "is_wsl", return_value=False):
            state = service.scan_wifi()
        self.assertEqual((state.ssid, state.ip, state.mock), ("Cafe: Guest", "192.168.1.4", False))
        with patch.object(service, "run") as run:
            service.connect_wifi(dict(state.networks[0], uuid=""), "p'; $word")
        run.assert_called_once_with(["nmcli", "--wait", "40", "dev", "wifi", "connect", "Cafe: Guest",
                                     "password", "p'; $word", "ifname", "wlan0"], timeout=45)

    def test_wsl_missing_tools_and_audio_fallback(self):
        with patch.object(service.shutil, "which", return_value=None), patch.object(service, "is_wsl", return_value=True):
            self.assertTrue(service.scan_wifi().mock)
            self.assertTrue(service.query_display()[1])
        with patch.object(service, "run", side_effect=[RuntimeError("no amixer"), ""]) as run:
            service.set_audio(volume=40)
        self.assertEqual(run.call_args.args[0], ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "40%"])
        with patch.object(service, "run", side_effect=RuntimeError("missing")):
            with self.assertRaises(RuntimeError):
                service.set_audio(mute=True)

    def test_display_rejection_does_not_persist_and_success_does(self):
        values = {"resolution": "1280x720", "rotation": "90", "scale": "1.25"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "display.conf"
            with patch.object(service, "run", return_value='[{"success": false}]'):
                with self.assertRaises(RuntimeError):
                    service.apply_display(values, path)
                self.assertFalse(path.exists())
            with patch.object(service, "run", return_value='[{"success": true}]') as run:
                service.apply_display(values, path)
            self.assertEqual(path.read_text(), "output * resolution 1280x720 transform 90 scale 1.25\n")
            self.assertEqual(run.call_args.args[0][0:2], ["swaymsg", "-r"])
            if shutil.which("sway"):
                result = subprocess.run(["sway", "--validate", "--config", str(path)],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_settings_validation_and_moonlight_uses_saved_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            data = load_settings(path)
            data["moonlight"] = {"host": "192.168.0.5", "bitrate": 25, "fps": 30, "codec": "h264"}
            save_settings(data, path)
            with patch.object(moonlight, "load_settings", return_value=load_settings(path)), \
                 patch.object(moonlight, "redirect_output"), \
                 patch.object(moonlight.shutil, "which", return_value="/usr/bin/moonlight"), \
                 patch.object(moonlight.os, "execvp") as execute, \
                 patch.dict(os.environ, {"SDL_VIDEO_X11_WMCLASS": "launcher.py"}):
                os.environ.pop("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", None)
                moonlight.main()
                self.assertNotIn("SDL_VIDEO_X11_WMCLASS", os.environ)
                self.assertEqual(os.environ["SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS"], "1")
                self.assertEqual(execute.call_args.args[1], ["moonlight", "stream", "-platform", "sdl",
                                 "-bitrate", "25000", "-fps", "30", "-codec", "h264",
                                 "-app", "Desktop", "192.168.0.5"])
                moonlight.main(["--direct"])
                self.assertEqual(execute.call_args.args[1][2:4], ["-platform", "rk"])
            data["moonlight"]["host"] = "-help"
            with self.assertRaises(ValueError):
                save_settings(data, path)
            self.assertEqual(load_settings(path)["moonlight"]["host"], "192.168.0.5")

    def test_launcher_frame_limits_have_defaults_and_reject_out_of_range_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text('{"brightness": 75}')
            values = load_settings(path)
            self.assertEqual((values["idle_fps"], values["launcher_fps"]), (5, 30))
            values.update(idle_fps=15, launcher_fps=60)
            save_settings(values, path)
            for key, invalid in (("idle_fps", 16), ("launcher_fps", 61),
                                 ("idle_fps", 0), ("launcher_fps", -1),
                                 ("idle_fps", True), ("launcher_fps", 30.5)):
                with self.subTest(key=key, invalid=invalid), self.assertRaises(ValueError):
                    save_settings(dict(values, **{key: invalid}), path)
            saved = load_settings(path)
            self.assertEqual((saved["idle_fps"], saved["launcher_fps"]), (15, 60))

    def test_global_swap_reverses_events_and_held_buttons(self):
        with patch.object(controller_support, "_swap_ab", False), \
             patch.object(controller_support, "load_settings", return_value={"swap_ab": True}):
            controller_support.reload_button_preferences()
            event = pygame.event.Event(pygame.JOYBUTTONDOWN, button=0)
            self.assertEqual(controller_support.button_for_event(event, []), 1)

    def test_update_uses_fast_forward_only(self):
        with patch.object(service, "device_updates_enabled", return_value=False), \
             patch.object(service, "run", side_effect=["old", "", "", "", "new"]) as run:
            self.assertTrue(service.update_repository())
        self.assertEqual(run.call_args_list[3].args[0], ["git", "-C", str(ROOT), "pull", "--ff-only"])
        self.assertEqual(run.call_args_list[3].kwargs["timeout"], 120)
        with patch.object(service, "device_updates_enabled", return_value=False), \
             patch.object(service, "run", side_effect=["same", "", "", "", "same"]):
            self.assertFalse(service.update_repository())

    def test_controller_update_without_provisioning_never_downloads_or_runs_installer(self):
        with patch.object(service, "device_updates_enabled", return_value=False), \
             patch.object(service, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "--enable-device-updates"):
                service.update_repository(require_managed=True)
            run.assert_not_called()

    def test_update_check_fetches_and_compares_upstream_without_pulling(self):
        with patch.object(service, "device_updates_enabled", return_value=False), \
             patch.object(service, "run", side_effect=["", "old", "new", "v9.1.0"]) as run:
            result = service.check_for_updates()
        self.assertTrue(result)
        self.assertEqual(result.target, "v9.1.0")
        self.assertEqual(run.call_args_list[-1].args[0][-2:], ["show", "new:VERSION"])
        self.assertEqual(run.call_args_list[0].args[0],
                         ["git", "-C", str(ROOT), "fetch", "--quiet", "origin"])
        self.assertNotIn("pull", [call.args[0][3] for call in run.call_args_list if len(call.args[0]) > 3])

    def test_update_check_tolerates_missing_target_version_and_offline(self):
        with patch.object(service, "device_updates_enabled", return_value=False):
            with patch.object(service, "run",
                              side_effect=["", "old", "new", RuntimeError("no VERSION")]):
                result = service.check_for_updates()
            self.assertTrue(result)
            self.assertIsNone(result.target)
            self.assertIn("version unknown", result.message)
            with patch.object(service, "run", side_effect=RuntimeError("could not resolve host")):
                with self.assertRaisesRegex(RuntimeError, "offline"):
                    service.check_for_updates()

    def test_protected_update_uses_service_then_exact_installed_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            revision = Path(directory) / "revision"
            revision.write_text("a" * 40 + "\n")
            with patch.object(service, "device_updates_enabled", return_value=True), \
                 patch.object(service, "DEVICE_UPDATE_REVISION", revision), \
                 patch.object(service, "DEVICE_USER_REVISION", Path(directory) / "user-applied"), \
                 patch.object(service, "run", side_effect=["", "old", "", "", "", "", "a" * 40, ""]) as run:
                self.assertTrue(service.update_repository())
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(commands[0],
                             ["sudo", "-n", "/usr/bin/systemctl", "start", "slabzero-update.service"])
            self.assertEqual(commands[4][-2:],
                             ["https://github.com/L413/slabzero_launcher.git", "refs/heads/main"])
            self.assertEqual(commands[5][-3:], ["merge", "--ff-only", "a" * 40])
            self.assertEqual(commands[7], ["bash", str(ROOT / "install.sh"), "--user-session"])
            self.assertEqual(len([command for command in commands if command[0] == "sudo"]), 1)

    def test_protected_update_failure_or_bad_revision_never_merges_local_code(self):
        with patch.object(service, "device_updates_enabled", return_value=True), \
             patch.object(service, "run", side_effect=RuntimeError("service failed")) as run:
            with self.assertRaisesRegex(RuntimeError, "journalctl"):
                service.update_repository()
            self.assertEqual(run.call_count, 1)
        with tempfile.TemporaryDirectory() as directory:
            revision = Path(directory) / "revision"
            revision.write_text("not-a-revision")
            with patch.object(service, "device_updates_enabled", return_value=True), \
                 patch.object(service, "DEVICE_UPDATE_REVISION", revision), \
                 patch.object(service, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "revision is invalid"):
                    service.update_repository()
                self.assertEqual(run.call_count, 1)

    def test_protected_update_check_uses_fixed_main_not_local_remote_configuration(self):
        with patch.object(service, "device_updates_enabled", return_value=True), \
             patch.object(service, "run", side_effect=["", "old", "new", "1.1.0"]) as run:
            result = service.check_for_updates()
        self.assertTrue(result)
        self.assertEqual(result.target, "v1.1.0")
        self.assertEqual(run.call_args_list[0].args[0][-2:],
                         ["https://github.com/L413/slabzero_launcher.git", "refs/heads/main"])
        self.assertEqual(run.call_args_list[-2].args[0][-1], "FETCH_HEAD")

    def test_protected_update_reoffers_same_revision_after_failed_user_setup(self):
        with tempfile.TemporaryDirectory() as directory:
            applied = Path(directory) / "user-applied"
            with patch.object(service, "device_updates_enabled", return_value=True), \
                 patch.object(service, "DEVICE_USER_REVISION", applied), \
                 patch.object(service, "run", side_effect=["", "same", "same", "v1.0.0"]):
                self.assertTrue(service.check_for_updates())
            applied.write_text("same\n")
            with patch.object(service, "device_updates_enabled", return_value=True), \
                 patch.object(service, "DEVICE_USER_REVISION", applied), \
                 patch.object(service, "run", side_effect=["", "same", "same"]):
                self.assertFalse(service.check_for_updates())

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_protected_update_with_real_git_preserves_local_commits(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                                     "GIT_TERMINAL_PROMPT": "0"}):
            root = Path(directory)
            remote, checkout = root / "remote", root / "checkout"
            def git(*args):
                return subprocess.run(["git", *map(str, args)], check=True, capture_output=True,
                                      text=True).stdout.strip()
            git("init", "--initial-branch=main", remote)
            git("-C", remote, "config", "user.name", "Test")
            git("-C", remote, "config", "user.email", "test@example.invalid")
            (remote / "app.txt").write_text("initial")
            git("-C", remote, "add", ".")
            git("-C", remote, "commit", "-m", "initial")
            git("clone", remote, checkout)
            (remote / "app.txt").write_text("installed revision")
            git("-C", remote, "commit", "-am", "installed")
            installed = git("-C", remote, "rev-parse", "HEAD")
            revision = root / "revision"
            revision.write_text(installed)
            original_run = service.run
            def run(args, **kwargs):
                if args[0] in ("sudo", "bash"):
                    return ""
                return original_run(args, **kwargs)
            with patch.object(service, "ROOT", checkout), \
                 patch.object(service, "DEVICE_UPDATE_REPOSITORY", str(remote)), \
                 patch.object(service, "DEVICE_UPDATE_REVISION", revision), \
                 patch.object(service, "DEVICE_USER_REVISION", root / "applied"), \
                 patch.object(service, "device_updates_enabled", return_value=True), \
                 patch.object(service, "run", side_effect=run):
                self.assertTrue(service.update_repository())
                self.assertEqual(git("-C", checkout, "rev-parse", "HEAD"), installed)
                git("-C", checkout, "config", "user.name", "Test")
                git("-C", checkout, "config", "user.email", "test@example.invalid")
                (checkout / "app.txt").write_text("local customization")
                git("-C", checkout, "commit", "-am", "local commit")
                local = git("-C", checkout, "rev-parse", "HEAD")
                with self.assertRaisesRegex(RuntimeError, "local commits were not overwritten"):
                    service.update_repository()
                self.assertEqual(git("-C", checkout, "rev-parse", "HEAD"), local)
                self.assertEqual((checkout / "app.txt").read_text(), "local customization")

    def test_backup_includes_config_and_saves_without_following_symlinks(self):
        from zipfile import ZipFile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config").mkdir()
            (root / "config/settings.json").write_text("{}")
            saves = root / "content/Games/game/saves"
            saves.mkdir(parents=True)
            (saves / "save.dat").write_text("save")
            (saves / "link").symlink_to(root / "config/settings.json")
            archive = backup_config(root)
            self.assertEqual(archive.stat().st_mode & 0o777, 0o600)
            with ZipFile(archive) as output:
                self.assertEqual(set(output.namelist()),
                                 {"config/settings.json", "content/Games/game/saves/save.dat"})

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_update_preserves_runtime_data_and_replaces_generated_bytecode(self):
        for managed, blocked in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(managed=managed, blocked=blocked), tempfile.TemporaryDirectory() as directory, \
                 patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                                         "GIT_TERMINAL_PROMPT": "0"}):
                root = Path(directory)
                remote, checkout = root / "remote", root / "checkout"

                def git(*args):
                    return subprocess.run(["git", *map(str, args)], check=True,
                                          capture_output=True, text=True).stdout.strip()

                git("init", "--initial-branch=main", remote)
                git("-C", remote, "config", "user.name", "Test")
                git("-C", remote, "config", "user.email", "test@example.invalid")
                library = "config/library_state.json"
                settings = "config/settings_config.json"
                stats = "content/Games/doom/stats.json"
                new_stats = "content/Games/new game/stats.json"
                cache = "helpers/__pycache__/module.pyc"
                for name, value in ((settings, '{"brightness": 80}'),
                                    (library, "old library"), (stats, "old stats"),
                                    (cache, "old bytecode"), ("app.txt", "old code"),
                                    ("notes.txt", "old notes")):
                    path = remote / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(value)
                (remote / ".gitignore").write_text("__pycache__/\n")
                git("-C", remote, "add", ".")
                git("-C", remote, "add", "-f", cache)
                git("-C", remote, "commit", "-m", "initial")
                git("clone", remote, checkout)
                initial = git("-C", checkout, "rev-parse", "HEAD")
                (checkout / "notes.txt").write_text("previous stash")
                git("-C", checkout, "stash", "push", "--", "notes.txt")
                previous = git("-C", checkout, "stash", "list", "--format=%H")
                (checkout / "notes.txt").write_text("unrelated edit")
                (checkout / settings).write_text('{"brightness": 60}')
                for name, value in ((library, "device library"), (stats, "device stats"),
                                    (new_stats, "device new stats"), (cache, "device bytecode")):
                    path = checkout / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(value)
                for name, value in ((settings, '{"brightness": 75}'),
                                    (library, "upstream library"), (stats, "upstream stats"),
                                    (new_stats, "upstream new stats"), (cache, "upstream bytecode"),
                                    ("app.txt", "new code")):
                    path = remote / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(value)
                git("-C", remote, "add", ".")
                git("-C", remote, "commit", "-m", "update")
                installed = git("-C", remote, "rev-parse", "HEAD")
                revision = root / "revision"
                revision.write_text(installed)
                if blocked:
                    (checkout / "app.txt").write_text("local code")
                original_run = service.run

                def run(args, **kwargs):
                    if args[0] in ("sudo", "bash"):
                        return ""
                    return original_run(args, **kwargs)

                with patch.object(service, "ROOT", checkout), \
                     patch.object(service, "DEVICE_UPDATE_REPOSITORY", str(remote)), \
                     patch.object(service, "DEVICE_UPDATE_REVISION", revision), \
                     patch.object(service, "DEVICE_USER_REVISION", root / "state/applied"), \
                     patch.object(service, "device_updates_enabled", return_value=managed), \
                     patch.object(service, "run", side_effect=run):
                    if blocked:
                        with self.assertRaisesRegex(RuntimeError, "Device runtime stash retained"):
                            service.update_repository()
                        self.assertEqual(git("-C", checkout, "rev-parse", "HEAD"), initial)
                        self.assertEqual((checkout / "app.txt").read_text(), "local code")
                        self.assertIn(previous, git("-C", checkout, "stash", "list", "--format=%H"))
                    else:
                        self.assertTrue(service.update_repository())
                        self.assertEqual(git("-C", checkout, "rev-parse", "HEAD"), installed)
                        self.assertEqual((checkout / cache).read_text(), "upstream bytecode")
                        self.assertEqual(git("-C", checkout, "stash", "list", "--format=%H"), previous)
                    for name, value in ((library, "device library"), (stats, "device stats"),
                                        (new_stats, "device new stats")):
                        self.assertEqual((checkout / name).read_text(), value)
                        backups = list((root / "state/update-backups").glob(f"runtime-*/{name}"))
                        self.assertEqual(len(backups), 1)
                        self.assertEqual(backups[0].read_text(), value)
                    self.assertEqual(json.loads((checkout / settings).read_text())["brightness"], 60)
                    self.assertEqual((checkout / "notes.txt").read_text(), "unrelated edit")
                    if not blocked:
                        for name in (library, stats, new_stats, cache):
                            (remote / name).write_text("another upstream update")
                        git("-C", remote, "commit", "-am", "another update")
                        revision.write_text(git("-C", remote, "rev-parse", "HEAD"))
                        self.assertTrue(service.update_repository())
                        self.assertEqual((checkout / library).read_text(), "device library")
                        self.assertEqual((checkout / stats).read_text(), "device stats")
                        self.assertEqual((checkout / new_stats).read_text(), "device new stats")
                        self.assertEqual((checkout / cache).read_text(), "another upstream update")
                        self.assertEqual(git("-C", checkout, "stash", "list", "--format=%H"), previous)

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_runtime_preservation_refuses_staged_or_symlinked_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            path = root / "config/library_state.json"
            path.parent.mkdir()
            path.write_text("device data")
            subprocess.run(["git", "-C", str(root), "add", str(path)], check=True)
            with patch.object(service, "ROOT", root):
                with self.assertRaisesRegex(RuntimeError, "staged"):
                    with service._preserve_device_runtime():
                        self.fail("staged data should block the update")
                subprocess.run(["git", "-C", str(root), "rm", "--cached", "-q", str(path)], check=True)
                path.unlink()
                path.symlink_to(root / "elsewhere")
                with self.assertRaisesRegex(RuntimeError, "symlinked"):
                    with service._preserve_device_runtime():
                        self.fail("symlinked data should block the update")

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_runtime_preservation_does_not_overwrite_concurrent_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkout = root / "checkout"

            def git(*args):
                return subprocess.run(["git", *map(str, args)], check=True,
                                      capture_output=True, text=True).stdout.strip()

            git("init", "--initial-branch=main", checkout)
            git("-C", checkout, "config", "user.name", "Test")
            git("-C", checkout, "config", "user.email", "test@example.invalid")
            library = checkout / "config/library_state.json"
            library.parent.mkdir()
            library.write_text("original")
            git("-C", checkout, "add", ".")
            git("-C", checkout, "commit", "-m", "initial")
            library.write_text("before update")
            with patch.object(service, "ROOT", checkout), \
                 patch.object(service, "DEVICE_USER_REVISION", root / "state/applied"):
                with self.assertRaisesRegex(RuntimeError, "changed during update"):
                    with service._preserve_device_runtime():
                        library.write_text("changed during update")
            self.assertEqual(library.read_text(), "changed during update")
            backup = next((root / "state/update-backups").glob("runtime-*/config/library_state.json"))
            self.assertEqual(backup.read_text(), "before update")
            self.assertEqual(git("-C", checkout, "show", "stash@{0}:config/library_state.json"),
                             "before update")

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_only_modified_tracked_bytecode_is_temporarily_stashed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return subprocess.run(["git", "-C", str(root), *args], check=True,
                                      capture_output=True, text=True).stdout.strip()

            subprocess.run(["git", "init", "-q", str(root)], check=True)
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.invalid")
            (root / ".gitignore").write_text("__pycache__/\n")
            cache = root / "__pycache__/module.pyc"
            cache.parent.mkdir()
            cache.write_text("tracked")
            git("add", ".gitignore")
            git("add", "-f", "__pycache__/module.pyc")
            git("commit", "-m", "initial")
            cache.write_text("generated")
            other = cache.parent / "other.pyc"
            other.write_text("untracked ignored")
            with patch.object(service, "ROOT", root):
                with service._preserve_device_runtime():
                    self.assertEqual(cache.read_text(), "tracked")
                    self.assertEqual(other.read_text(), "untracked ignored")
            self.assertEqual(cache.read_text(), "tracked")
            self.assertEqual(other.read_text(), "untracked ignored")
            self.assertEqual(git("stash", "list"), "")

    @unittest.skipUnless(shutil.which("git"), "requires Git")
    def test_real_updates_preserve_settings_stashes_and_unrelated_changes(self):
        for managed, blocked in ((True, False), (False, False), (True, True), (False, True)):
            with self.subTest(managed=managed, blocked=blocked), tempfile.TemporaryDirectory() as directory, \
                 patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                                         "GIT_TERMINAL_PROMPT": "0"}):
                root = Path(directory)
                remote, checkout = root / "remote", root / "checkout"
                def git(*args):
                    return subprocess.run(["git", *map(str, args)], check=True, capture_output=True,
                                          text=True).stdout.strip()
                git("init", "--initial-branch=main", remote)
                git("-C", remote, "config", "user.name", "Test")
                git("-C", remote, "config", "user.email", "test@example.invalid")
                (remote / "config").mkdir()
                relative = "config/settings_config.json"
                (remote / relative).write_text('{"brightness":80,"moonlight":{"host":""}}')
                (remote / "app.txt").write_text("initial")
                (remote / "notes.txt").write_text("initial notes")
                git("-C", remote, "add", ".")
                git("-C", remote, "commit", "-m", "initial")
                git("clone", remote, checkout)
                initial = git("-C", checkout, "rev-parse", "HEAD")
                (checkout / "notes.txt").write_text("previous stash")
                git("-C", checkout, "stash", "push", "--", "notes.txt")
                previous_stashes = git("-C", checkout, "stash", "list", "--format=%H")
                (checkout / "notes.txt").write_text("keep local notes")
                saved = {"brightness": 60, "idle_fps": 7, "launcher_fps": 37,
                         "moonlight": {"host": "192.168.1.8"}}
                (checkout / relative).write_text(json.dumps(saved))
                defaults = {"brightness": 75, "idle_fps": 5, "launcher_fps": 30,
                            "new_default": True, "moonlight": {"host": "", "bitrate": 20}}
                (remote / relative).write_text(json.dumps(defaults))
                (remote / "app.txt").write_text("updated")
                git("-C", remote, "commit", "-am", "update")
                installed = git("-C", remote, "rev-parse", "HEAD")
                revision = root / "revision"
                revision.write_text(installed)
                if blocked:
                    (checkout / "app.txt").write_text("keep local code")
                original_run = service.run
                def run(args, **kwargs):
                    if args[0] in ("sudo", "bash"):
                        if args[0] == "bash":
                            self.assertEqual(json.loads((checkout / relative).read_text())["brightness"], 60)
                        return ""
                    return original_run(args, **kwargs)
                with patch.object(service, "ROOT", checkout), \
                     patch.object(service, "DEVICE_UPDATE_REPOSITORY", str(remote)), \
                     patch.object(service, "DEVICE_UPDATE_REVISION", revision), \
                     patch.object(service, "DEVICE_USER_REVISION", root / "state/applied"), \
                     patch.object(service, "device_updates_enabled", return_value=managed), \
                     patch.object(service, "run", side_effect=run):
                    if blocked:
                        with self.assertRaisesRegex(RuntimeError, "Device settings backup"):
                            service.update_repository()
                        self.assertEqual(git("-C", checkout, "rev-parse", "HEAD"), initial)
                        self.assertEqual(json.loads((checkout / relative).read_text()), saved)
                        self.assertEqual((checkout / "app.txt").read_text(), "keep local code")
                    else:
                        self.assertTrue(service.update_repository())
                        restored = json.loads((checkout / relative).read_text())
                        self.assertEqual((restored["brightness"], restored["idle_fps"],
                                          restored["launcher_fps"]), (60, 7, 37))
                        self.assertEqual(restored["moonlight"], {"host": "192.168.1.8", "bitrate": 20})
                        self.assertTrue(restored["new_default"])
                        self.assertEqual(git("-C", checkout, "rev-parse", "HEAD"), installed)
                        self.assertEqual(json.loads(git("-C", checkout, "show", f"HEAD:{relative}")), defaults)
                        git("-C", checkout, "add", relative)
                        with self.assertRaisesRegex(RuntimeError, "staged"):
                            service.update_repository()
                        self.assertEqual(json.loads(git("-C", checkout, "show", f":{relative}")), restored)
                    self.assertEqual((checkout / "notes.txt").read_text(), "keep local notes")
                    self.assertEqual(git("-C", checkout, "stash", "list", "--format=%H"), previous_stashes)
                    backups = list((root / "state/update-backups").glob("settings-*.json"))
                    self.assertEqual(len(backups), 1)
                    self.assertEqual(json.loads(backups[0].read_text()), saved)
                    self.assertEqual(backups[0].stat().st_mode & 0o777, 0o600)
                    if not managed and not blocked:
                        git("-C", checkout, "restore", "--staged", "--", relative)
                        original_settings = (checkout / relative).read_bytes()
                        defaults["brightness"] = 25
                        (remote / relative).write_text(json.dumps(defaults))
                        git("-C", remote, "commit", "-am", "bootstrap update")
                        recovery = subprocess.run(["bash", "-c", """
git diff --quiet -- config/settings_config.json || (
    git stash push -m "SlabZero settings backup" -- config/settings_config.json &&
    git pull --ff-only --no-autostash &&
    git restore --source='stash@{0}' --worktree -- config/settings_config.json
)
"""], cwd=checkout, capture_output=True, text=True)
                        self.assertEqual(recovery.returncode, 0, recovery.stdout + recovery.stderr)
                        self.assertEqual((checkout / relative).read_bytes(), original_settings)
                        self.assertEqual(git("-C", checkout, "rev-parse", "HEAD"),
                                         git("-C", remote, "rev-parse", "HEAD"))
                        self.assertIn(previous_stashes, git("-C", checkout, "stash", "list", "--format=%H"))

    def test_keyboard_masks_and_edits(self):
        keyboard = OnScreenKeyboard("Password", secret=True)
        keyboard.action("select")
        self.assertEqual(keyboard.value, "1")
        keyboard.text("aB!")
        keyboard.row, keyboard.column = 4, 3
        keyboard.action("select")
        self.assertEqual(keyboard.value, "1aB")
        keyboard.column = 4
        self.assertEqual(keyboard.action("select"), "done")


class ConnectivityServicesTests(unittest.TestCase):
    def test_hud_reads_live_signal_and_does_not_treat_interface_up_as_full_signal(self):
        from helpers.wifi_status import read_wifi_status
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = root / "net/wlx123"
            (adapter / "wireless").mkdir(parents=True)
            (adapter / "operstate").write_text("up")
            (adapter / "carrier").write_text("1")
            wireless = root / "wireless"
            with patch("helpers.wifi_status.shutil.which", return_value=None):
                for dbm, strength in ((-95, 10), (-75, 50), (-60, 80), (-40, 100)):
                    wireless.write_text(f"header\nheader\nwlx123: 0000 70. {dbm}. -256.\n")
                    self.assertEqual(read_wifi_status(root / "net", wireless), (True, strength))
                (adapter / "carrier").write_text("0")
                self.assertEqual(read_wifi_status(root / "net", wireless), (False, None))
                (adapter / "carrier").write_text("1")
                wireless.write_text("header\nheader\nwlx123: 0000 0. 0. 0.\n")
                self.assertEqual(read_wifi_status(root / "net", wireless), (True, None))
                (adapter / "operstate").write_text("down")
                self.assertEqual(read_wifi_status(root / "net", wireless), (False, None))
            (adapter / "operstate").write_text("up")
            with patch("helpers.wifi_status.shutil.which", return_value="/usr/sbin/iw"), \
                 patch("helpers.wifi_status.subprocess.run", return_value=Mock(
                     stdout="Connected to aa:bb:cc:dd:ee:ff\nsignal: -82.00 dBm\n")) as run:
                self.assertEqual(read_wifi_status(root / "net", wireless), (True, 36))
            self.assertEqual(run.call_args.args[0], ["iw", "dev", "wlx123", "link"])

    def test_wifi_icon_signal_thresholds_and_unknown_marker(self):
        from helpers.wifi_status import draw_wifi_icon
        from helpers.theme import color
        pygame.font.init()
        screen = pygame.Surface((80, 60))
        font = pygame.font.Font(None, 18)
        for strength, active in ((0, 0), (24, 0), (25, 1), (49, 1),
                                 (50, 2), (74, 2), (75, 3), (100, 3), (None, 0)):
            with self.subTest(strength=strength), \
                 patch("pygame.draw.arc", wraps=pygame.draw.arc) as arc:
                draw_wifi_icon(screen, 30, 30, True, strength, font)
            self.assertEqual(sum(call.args[1] == color("accent") for call in arc.call_args_list), active)
        with patch("pygame.draw.arc") as arc:
            draw_wifi_icon(screen, 30, 30, False, None, font)
        arc.assert_not_called()

    def test_wifi_reads_active_ssid_not_profile_name_or_scan_marker(self):
        with patch.object(service, "is_wsl", return_value=False), \
             patch.object(service, "run", side_effect=[
                 "enabled", "eth0:ethernet:connected\nwlan0:wifi:connected (externally)",
                 "home-uuid", "Actual SSID", "192.168.1.8/24", "home-uuid:wifi",
                 "Actual SSID", ":Actual SSID:30:WPA2\n:Other:90:--\n:Actual SSID:80:WPA2"]):
            state = service.scan_wifi()
        self.assertEqual((state.ssid, state.ip, state.device), ("Actual SSID", "192.168.1.8", "wlan0"))
        self.assertEqual(len(state.networks), 2)
        self.assertEqual(state.networks[0]["signal"], "80")
        self.assertTrue(state.networks[0]["active"])
        self.assertEqual(state.networks[0]["uuid"], "home-uuid")

    def test_wifi_failed_scan_preserves_connected_status_and_reports_error(self):
        with patch.object(service, "is_wsl", return_value=False), \
             patch.object(service, "run", side_effect=[
                 "enabled", "wlan0:wifi:connected", "home-uuid", "Hidden SSID",
                 "192.168.1.8/24", "", RuntimeError("Scan denied")]):
            state = service.scan_wifi()
        self.assertEqual((state.ssid, state.ip, state.error), ("Hidden SSID", "192.168.1.8", "Scan denied"))
        self.assertTrue(state.networks[0]["active"])
        self.assertEqual(state.networks[0]["uuid"], "home-uuid")

    def test_wifi_off_missing_and_unmanaged_adapters_do_not_scan(self):
        for radio, devices, message in (
                ("disabled", "wlan0:wifi:unavailable", ""),
                ("enabled", "", "No Wi-Fi adapter"),
                ("enabled", "wlan0:wifi:unmanaged", "next-boot Wi-Fi setup")):
            with self.subTest(devices=devices), patch.object(service, "is_wsl", return_value=False), \
                 patch.object(service.shutil, "which", return_value=None), \
                 patch.object(service, "run", side_effect=[radio, devices]) as run:
                state = service.scan_wifi()
                self.assertIn(message, state.error)
                self.assertEqual(run.call_count, 2)

    def test_unmanaged_wifi_displays_external_connection_without_changing_ownership(self):
        with patch.object(service, "is_wsl", return_value=False), \
             patch.object(service.shutil, "which", return_value="/usr/bin/tool"), \
             patch.object(service, "run", side_effect=[
                 "enabled", "wlan0:wifi:unmanaged",
                 "Connected to aa:bb:cc:dd:ee:ff\n\tSSID: Home Wi-Fi\n",
                 '[{"addr_info": [{"family": "inet", "local": "192.168.1.8"}]}]',
             ]) as run:
            state = service.scan_wifi()
        self.assertEqual((state.ssid, state.ip), ("Home Wi-Fi", "192.168.1.8"))
        self.assertIn("next-boot", state.error)
        self.assertEqual(run.call_count, 4)
        self.assertFalse(state.networks)

    def test_saved_wifi_reuses_credentials_and_radio_actions_are_scoped(self):
        network = dict(ssid="Home", security="WPA2", uuid="saved-uuid", device="wlan0")
        with patch.object(service, "run") as run:
            service.connect_wifi(network, None)
            service.set_wifi_power(False)
            service.disconnect_wifi("wlan0")
        self.assertEqual(run.call_args_list, [
            call(["nmcli", "--wait", "40", "connection", "up", "uuid", "saved-uuid",
                  "ifname", "wlan0"], timeout=45),
            call(["nmcli", "radio", "wifi", "off"]),
            call(["nmcli", "--wait", "15", "device", "disconnect", "wlan0"], timeout=20)])
        with patch.object(service, "run") as run:
            service.connect_wifi(network, "new secret")
        self.assertEqual(run.call_args_list, [
            call(["nmcli", "connection", "modify", "uuid", "saved-uuid",
                  "802-11-wireless-security.psk", "new secret"]),
            call(["nmcli", "--wait", "40", "connection", "up", "uuid", "saved-uuid",
                  "ifname", "wlan0"], timeout=45)])
        with patch.object(service, "run") as run:
            with self.assertRaisesRegex(ValueError, "password"):
                service.connect_wifi(network, "")
            with self.assertRaisesRegex(RuntimeError, "Enterprise"):
                service.connect_wifi(dict(network, uuid="", security="WPA2 802.1X"), "secret")
            run.assert_not_called()

    def test_nmcli_parsing_uses_a_stable_locale(self):
        with patch.object(service.subprocess, "run", return_value=Mock(stdout=" Cafe: Guest \n")) as run:
            self.assertEqual(service.run(["nmcli", "--escape", "no", "-g", "802-11-wireless.ssid",
                                          "connection", "show", "uuid", "home"]), " Cafe: Guest ")
        self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")

    def test_same_ssid_with_different_security_has_only_one_connected_row(self):
        with patch.object(service, "is_wsl", return_value=False), \
             patch.object(service, "run", side_effect=[
                 "enabled", "wlan0:wifi:connected", "home-uuid", "Home",
                 "192.168.1.8/24", "", ":Home:90:--\n*:Home:20:WPA2"]):
            state = service.scan_wifi()
        self.assertEqual([item["security"] for item in state.networks if item["active"]], ["WPA2"])

    def test_bluetooth_pairing_registers_agent_and_trusts_before_connect(self):
        device = dict(address="AA:BB:CC:DD:EE:FF", name="Controller", paired=False, connected=False)
        with patch.object(bluetooth_audio, "command") as command, \
             patch.object(bluetooth_audio, "pair_device") as pair, \
             patch.object(bluetooth_audio, "device_info", side_effect=[
                 device, dict(device, paired=True), dict(device, paired=True, connected=True, trusted=True)]):
            self.assertEqual(bluetooth_audio.toggle(device, on_device=True), "Connected to Controller")
        pair.assert_called_once_with(device["address"])
        self.assertEqual(command.call_args_list, [
            call("power", "on"),
            call("pairable", "on"),
            call("trust", device["address"]),
            call("connect", device["address"], timeout=25)])
        with patch.object(bluetooth_audio, "command") as command, \
             patch.object(bluetooth_audio, "pair_device"), \
             patch.object(bluetooth_audio, "device_info", return_value=device):
            with self.assertRaisesRegex(RuntimeError, "Pairing did not complete"):
                bluetooth_audio.toggle(device, on_device=True)
        self.assertFalse(any("connect" in args.args for args in command.call_args_list))

    def test_bluetooth_pairing_keeps_agent_alive_and_reports_failures(self):
        script = """\
#!/usr/bin/python3
import os
import select
import sys

if sys.argv[1:] != ["--agent", "NoInputNoOutput"]:
    raise SystemExit(2)
mode = os.environ["PAIR_TEST_MODE"]
if mode == "agent-error":
    print("Failed to register agent: org.bluez.Error.Failed", flush=True)
elif mode == "exit":
    with open(os.environ["PAIR_TEST_DONE"], "w") as marker:
        marker.write("closed")
    raise SystemExit(1)
elif mode != "timeout":
    if select.select([sys.stdin], [], [], 0.05)[0]:
        raise SystemExit(4)
    sys.stdout.write("\\x1b[0;32mAgent reg")
    sys.stdout.flush()
    sys.stdout.write("istered\\x1b[0m\\n")
    sys.stdout.flush()
    if sys.stdin.readline() != "pair AA:BB:CC:DD:EE:FF\\n":
        raise SystemExit(3)
    if mode == "success":
        print("Pairing successful", flush=True)
    elif mode == "pair-error":
        print("Failed to pair: org.bluez.Error.AuthenticationFailed", flush=True)
    elif mode == "pin":
        print("[agent] Enter PIN code:", flush=True)
    elif mode == "confirmation":
        print("[agent] Accept pairing (yes/no):", flush=True)
extra = sys.stdin.read()
with open(os.environ["PAIR_TEST_DONE"], "w") as marker:
    marker.write("closed" + extra)
"""
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "bluetoothctl"
            executable.write_text(script)
            executable.chmod(0o755)
            marker = Path(directory) / "done"
            for mode, expected in (("success", None), ("agent-error", "Failed to register agent"),
                                   ("pair-error", "AuthenticationFailed"),
                                   ("pin", "confirmation or a PIN"),
                                   ("confirmation", "confirmation or a PIN"),
                                   ("exit", "stopped unexpectedly"), ("timeout", "timed out")):
                with self.subTest(mode=mode), \
                     patch.dict(os.environ, {"PATH": directory, "PAIR_TEST_MODE": mode,
                                             "PAIR_TEST_DONE": str(marker)}):
                    if marker.exists():
                        marker.unlink()
                    if expected:
                        with self.assertRaisesRegex(RuntimeError, expected):
                            bluetooth_audio.pair_device("AA:BB:CC:DD:EE:FF", timeout=0.5)
                    else:
                        bluetooth_audio.pair_device("AA:BB:CC:DD:EE:FF", timeout=2)
                    self.assertEqual(marker.read_text(), "closed")
        with patch.object(bluetooth_audio.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "not installed"):
                bluetooth_audio.pair_device("AA:BB:CC:DD:EE:FF")
        with self.assertRaisesRegex(ValueError, "Invalid Bluetooth address"):
            bluetooth_audio.pair_device("AA:BB:CC:DD:EE:FF\nconfirm yes")

    def test_bluetooth_refresh_does_not_scan_and_stale_pairing_is_not_removed(self):
        device = dict(address="AA:BB:CC:DD:EE:FF", name="Controller", paired=False, connected=False)
        with patch.object(bluetooth_audio, "command", side_effect=[
                "Powered: yes", f'Device {device["address"]} Controller',
                "Alias: Controller\nIcon: input-gaming\nPaired: yes\nConnected: yes\nTrusted: yes"]) as command:
            state = bluetooth_audio.scan(on_device=True, discover=False)
        self.assertTrue(state.devices[0]["connected"])
        self.assertFalse(state.devices[0]["audio"])
        self.assertFalse(any("scan" in args.args for args in command.call_args_list))
        with patch.object(bluetooth_audio, "command") as command, \
             patch.object(bluetooth_audio, "device_info", side_effect=[
                 dict(device, paired=True), dict(device, paired=True, connected=True, trusted=True)]):
            bluetooth_audio.toggle(device, on_device=True)
        self.assertFalse(any("pair" in args.args for args in command.call_args_list))

    def test_bluetooth_zero_exit_errors_and_unconfirmed_connection_are_reported(self):
        with patch.object(bluetooth_audio.shutil, "which", return_value="/usr/bin/bluetoothctl"), \
             patch.object(bluetooth_audio.subprocess, "run", return_value=Mock(
                 stdout="\x1b[0;31mFailed to connect: org.bluez.Error.Failed\x1b[0m", stderr="")):
            with self.assertRaisesRegex(RuntimeError, "Failed to connect"):
                bluetooth_audio.command("connect", "AA:BB:CC:DD:EE:FF")
        device = dict(address="AA:BB:CC:DD:EE:FF", name="Headset", paired=True, connected=False)
        with patch.object(bluetooth_audio, "command"), \
             patch.object(bluetooth_audio, "device_info", return_value=device):
            with self.assertRaisesRegex(RuntimeError, "did not connect"):
                bluetooth_audio.toggle(device, on_device=True)
        with patch.object(bluetooth_audio, "command", side_effect=["", "Powered: no"]):
            with self.assertRaisesRegex(RuntimeError, "power did not change"):
                bluetooth_audio.set_power(True)

    def test_bluetooth_audio_routes_existing_streams_and_reports_missing_output(self):
        device = {"address": "AA:BB:CC:DD:EE:FF"}
        sink = "bluez_output.AA_BB_CC_DD_EE_FF.1"
        with patch.object(service, "run", side_effect=[
                '[{"name":"wired"},{"name":"' + sink + '","properties":{}}]',
                '[{"index":7}]', "", "", ""]) as run:
            service.select_bluetooth_audio(device)
        self.assertEqual(run.call_args_list[-3:], [
            call(["pactl", "set-default-sink", sink]), call(["pactl", "move-sink-input", "7", sink]),
            call(["pactl", "set-sink-mute", sink, "0"])])
        for level, raised in ((0, True), (20000, False)):
            listing = json.dumps([{"name": sink, "volume": {"front-left": {"value": level}}}])
            with patch.object(service, "run", side_effect=[listing, "[]", "", "", ""]) as run:
                service.select_bluetooth_audio(device)
            self.assertEqual(call(["pactl", "set-sink-volume", sink, "40%"]) in run.call_args_list, raised)
        with patch.object(service, "run", return_value="[]"):
            with self.assertRaisesRegex(RuntimeError, "No Bluetooth audio output"):
                service.select_bluetooth_audio(device)

    def test_connecting_headphones_switches_audio_once_the_output_appears(self):
        device = {"address": "AA:BB:CC:DD:EE:FF", "name": "Buds", "connected": False}
        with patch.object(service.bluetooth_audio, "toggle", return_value="Connected to Buds"), \
             patch.object(service.bluetooth_audio, "device_info", return_value={"audio": True}) as info, \
             patch.object(service.time, "sleep"), \
             patch.object(service, "select_bluetooth_audio",
                          side_effect=[RuntimeError("not yet"), None]) as select:
            self.assertEqual(service.toggle_bluetooth(device), "Connected to Buds")
            self.assertEqual(select.call_count, 2)
            select.side_effect = RuntimeError("no output")
            self.assertIn("audio was not switched: no output", service.toggle_bluetooth(device))
            select.reset_mock()
            info.return_value = {"audio": False}
            service.toggle_bluetooth(device)
            service.toggle_bluetooth(dict(device, connected=True))
            select.assert_not_called()


class SettingsUiTests(unittest.TestCase):
    def test_submitting_update_resets_progress_before_starting_the_worker(self):
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.future = None
        app.worker = Mock()
        app.update_progress = "An earlier installation"
        baseline = ("a" * 32, "Old installer line")
        with patch.object(service, "read_update_progress", return_value=baseline):
            self.assertTrue(app.submit("update", service.update_repository, True))
        self.assertEqual(app.update_progress, "Waiting for installer output...")
        self.assertEqual(app.update_progress_baseline, baseline)
        app.worker.submit.assert_called_once_with(service.update_repository, True)

    def test_update_status_uses_latest_line_not_previous_run_and_polls_at_most_twice_per_second(self):
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.future = Mock()
        app.future.done.return_value = False
        app.future_kind = "update"
        app.next_update_progress = 0
        app.update_progress_baseline = ("a" * 32, "Old installer line")
        app.update_progress = "Waiting for installer output..."
        app.notify = Mock()
        with patch.object(settings_app.time, "monotonic", return_value=10), \
             patch.object(service, "read_update_progress", return_value=app.update_progress_baseline) as read:
            app.poll()
            app.poll()
        read.assert_called_once()
        self.assertEqual(app.update_progress, "Waiting for installer output...")
        with patch.object(settings_app.time, "monotonic", return_value=11), \
             patch.object(service, "read_update_progress",
                          return_value=("a" * 32, "New line from already-running installer")):
            app.poll()
        self.assertEqual(app.update_progress, "New line from already-running installer")
        with patch.object(settings_app.time, "monotonic", return_value=12), \
             patch.object(service, "read_update_progress", return_value=("b" * 32, "Building package A")):
            app.poll()
        self.assertEqual(app.update_progress, "Building package A")
        with patch.object(settings_app.time, "monotonic", return_value=13), \
             patch.object(service, "read_update_progress", return_value=("b" * 32, "Configuring package B")):
            app.poll()
        self.assertEqual(app.update_progress, "Configuring package B")
        for now in (14, 15):
            with patch.object(settings_app.time, "monotonic", return_value=now), \
                 patch.object(service, "read_update_progress",
                              side_effect=RuntimeError("Cannot read installer output: denied")):
                app.poll()
        self.assertEqual(app.update_progress, "Cannot read installer output: denied")
        app.notify.assert_called_once_with("Cannot read installer output: denied")

    def test_installer_latest_line_is_drawn_in_the_working_status_position(self):
        with patch.object(service, "scan_wifi", return_value=service.WifiState()):
            app = settings_app.SettingsApp()
            try:
                app.future.result(timeout=3)
                app.poll()
                app.future = Mock()
                app.future_kind = "update"
                app.update_progress = "Linking launcher components"
                app.update_target = "v1.1.0"
                with patch.object(app, "text", wraps=app.text) as text:
                    app.draw()
                text.assert_any_call("Updating to v1.1.0...  Linking launcher components",
                                     20, 447, 760, app.small)
                self.assertFalse(any(call.args[0] == "Working..." for call in text.call_args_list))
            finally:
                app.worker.shutdown(wait=True, cancel_futures=True)
                pygame.quit()

    def test_long_installer_line_is_clipped_with_bounded_font_work(self):
        pygame.font.init()
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.screen = pygame.Surface((800, 480))
        font = Mock(wraps=pygame.font.Font(None, 20))
        value = "Building a very long command " * 200
        app.text(value, 20, 447, 760, font)
        self.assertLessEqual(font.size.call_count, 16)
        rendered = font.render.call_args.args[0]
        self.assertLessEqual(font.size(rendered)[0], 760)
        self.assertGreater(font.size(value[:len(rendered) + 1])[0], 760)

    def test_organized_categories_and_confirmed_launcher_controls(self):
        from helpers.launcher_control import CLOSE_LAUNCHER_EXIT, RESTART_LAUNCHER_EXIT
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.settings = load_settings(Path("/nonexistent/slabzero-test-settings.json"))
        app.file_drop_state, app.ip = None, "Unavailable"
        app.portal_host = "slabzero"
        app.sounds, app.notify = Mock(), Mock()
        app.future, app.confirm, app.osk = None, None, None
        app.testing_controller, app.panel, app.running = False, False, True
        app.category = 0
        app.action("down")
        self.assertEqual(app.category, 6)
        app.action("down")
        self.assertEqual(app.category, 1)
        app.category = 5
        self.assertEqual({row[1] for row in app.rows()}, {
            "critical_battery", "cpu_profile", "idle_fps", "launcher_fps", "reboot", "shutdown"})
        app.category = 8
        self.assertIn("update", {row[1] for row in app.rows()})
        self.assertNotIn("shutdown", {row[1] for row in app.rows()})
        app.category = 7
        self.assertEqual({row[1] for row in app.rows()}, {
            "auto_start_launcher", "relaunch_on_close", "restart_launcher", "close_launcher"})
        for action, code in (("restart_launcher", RESTART_LAUNCHER_EXIT),
                             ("close_launcher", CLOSE_LAUNCHER_EXIT)):
            app.running, app.exit_code = True, 0
            app.activate(action, None)
            self.assertEqual(app.confirm, action)
            self.assertTrue(app.running)
            app.action("back")
            self.assertIsNone(app.confirm)
            self.assertTrue(app.running)
            app.activate(action, None)
            app.action("select")
            self.assertFalse(app.running)
            self.assertEqual(app.exit_code, code)
        app.running, app.exit_code, app.future = True, 0, Mock()
        app.activate("close_launcher", None)
        self.assertIsNone(app.confirm)
        self.assertTrue(app.running)
        app.notify.assert_called_with("Please wait for the current operation")

    def test_portal_name_is_sanitized_saved_and_reports_missing_permission(self):
        for raw, expected in (("  My Slab_2! ", "my-slab-2"), ("--", "slabzero"), ("", "slabzero"),
                              ("a" * 31 + "-b", "a" * 31)):
            self.assertEqual(portal_hostname.sanitize(raw), expected)

        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.settings = load_settings(Path("/nonexistent/slabzero-test-settings.json"))
        app.sounds, app.save, app.submit = Mock(), Mock(return_value=True), Mock()
        app.testing_controller, app.confirm = False, None
        app.osk = OnScreenKeyboard("Portal name", "Den Slab")
        app.osk.row, app.osk.column = 4, 4
        app.osk_target = ("portal_hostname", None)
        with patch.object(settings_app.pygame.key, "stop_text_input"):
            app.action("select")
        self.assertEqual(app.save.call_args.args[0]["portal_hostname"], "den-slab")
        app.submit.assert_called_once_with("hostname", portal_hostname.apply, "den-slab")

        denied = subprocess.CompletedProcess([], 1, "", "sudo: a password is required\n")
        with patch.object(portal_hostname.os.path, "exists", return_value=True), \
             patch.object(portal_hostname.subprocess, "run", return_value=denied):
            with self.assertRaisesRegex(RuntimeError, "no permission"):
                portal_hostname.apply("den-slab")

    def test_active_hostname_prefers_the_name_avahi_publishes(self):
        published = subprocess.CompletedProcess([], 0, 's "slabzero-2.local"\n', "")
        with patch.object(portal_hostname.socket, "gethostname", return_value="slabzero"):
            with patch.object(portal_hostname.subprocess, "run", return_value=published):
                self.assertEqual(portal_hostname.active_hostname(), "slabzero-2")
            with patch.object(portal_hostname.subprocess, "run", side_effect=FileNotFoundError):
                self.assertEqual(portal_hostname.active_hostname(), "slabzero")

    def test_settings_are_not_saved_during_an_update(self):
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.future_kind = "update"
        app.notify = Mock()
        with patch.object(settings_app, "save_settings") as save:
            self.assertFalse(app.save({"brightness": 60}))
        save.assert_not_called()
        app.notify.assert_called_once_with("Please wait for the update before saving settings")

    def test_controller_adjusts_and_saves_launcher_frame_limits_with_caps(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            with patch.object(service, "scan_wifi", return_value=service.WifiState()), \
                 patch.object(settings_app, "load_settings", side_effect=lambda: load_settings(path)), \
                 patch.object(settings_app, "save_settings",
                              side_effect=lambda values: save_settings(values, path)):
                app = settings_app.SettingsApp()
                try:
                    app.future.result(timeout=3)
                    app.poll()
                    app.category, app.panel = 5, True
                    for key, default, maximum in (("idle_fps", 5, 15), ("launcher_fps", 30, 60)):
                        app.selected = next(i for i, row in enumerate(app.rows()) if row[1] == key)
                        app.action(app.event_action(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT)))
                        self.assertEqual(load_settings(path)[key], default + 1)
                        app.settings[key] = maximum
                        app.action("right")
                        self.assertEqual(load_settings(path)[key], maximum)
                        app.settings[key] = 1
                        app.action("left")
                        self.assertEqual(load_settings(path)[key], 1)
                finally:
                    app.worker.shutdown(wait=True, cancel_futures=True)
                    pygame.quit()

    def test_wifi_controller_menu_displays_connection_and_reuses_saved_password(self):
        active = dict(ssid="Home", signal="80", security="WPA2", active=True, uuid="home", device="wlan0")
        saved = dict(active, ssid="Guest", active=False, uuid="guest")
        state = service.WifiState([active, saved], "Home", "192.168.1.8", enabled=True, device="wlan0")
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(service, "scan_wifi", return_value=state), \
             patch.object(service, "connect_wifi") as connect, \
             patch.object(settings_app, "load_settings",
                          side_effect=lambda: load_settings(Path(directory) / "settings.json")):
            app = settings_app.SettingsApp()
            try:
                app.future.result(timeout=3)
                app.poll()
                app.panel = True
                app.action("select")
                self.assertIsNone(app.osk)
                self.assertIn("Already connected to Home", app.toast)
                with patch.object(app, "text", wraps=app.text) as text:
                    app.draw()
                self.assertIn("SSID: Home   IP: 192.168.1.8", [item.args[0] for item in text.call_args_list])
                self.assertIn("Saved: Guest", app.rows()[1][0])
                app.action("down")
                app.action("select")
                app.future.result(timeout=3)
                app.poll()
                connect.assert_called_once_with(saved, None)
                app.future.result(timeout=3)
                app.poll()
                app.activate("wifi_password", saved)
                self.assertTrue(app.osk.secret)
                app.next_connectivity = 0
                app.poll()
                self.assertIsNone(app.future)
            finally:
                app.worker.shutdown(wait=True, cancel_futures=True)
                pygame.quit()

    def test_bluetooth_controller_menu_routes_audio_disconnects_and_confirms_forgetting(self):
        device = dict(name="Headset", address="AA:BB:CC:DD:EE:FF", paired=True,
                      connected=True, audio=True, trusted=True)
        states = [bluetooth_audio.BluetoothState([device], powered=True),
                  bluetooth_audio.BluetoothState([dict(device, connected=False)], powered=True),
                  bluetooth_audio.BluetoothState(powered=True)]
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(service, "scan_wifi", return_value=service.WifiState()), \
             patch.object(settings_app, "load_settings",
                          side_effect=lambda: load_settings(Path(directory) / "settings.json")), \
             patch.object(bluetooth_audio, "read_state", side_effect=states) as refresh, \
             patch.object(bluetooth_audio, "scan") as scan, \
             patch.object(bluetooth_audio, "toggle", return_value="Disconnected") as toggle, \
             patch.object(bluetooth_audio, "forget", return_value=None) as forget, \
             patch.object(service, "select_bluetooth_audio") as audio:
            app = settings_app.SettingsApp()
            try:
                app.future.result(timeout=3)
                app.poll()
                app.category = 6
                app.enter_category()
                app.future.result(timeout=3)
                app.poll()
                self.assertTrue(app.bluetooth_powered)
                app.selected = next(i for i, row in enumerate(app.rows()) if row[1] == "bluetooth_audio")
                app.action("select")
                app.future.result(timeout=3)
                app.poll()
                audio.assert_called_once_with(device)
                app.selected = next(i for i, row in enumerate(app.rows()) if row[1] == "bluetooth_device")
                app.action("select")
                app.future.result(timeout=3)
                app.poll()
                app.future.result(timeout=3)
                app.poll()
                toggle.assert_called_once_with(device)
                self.assertEqual(refresh.call_count, 2)
                scan.assert_not_called()
                self.assertFalse(app.bluetooth_devices[0]["connected"])
                self.assertFalse(any(row[1] == "bluetooth_audio" for row in app.rows()))
                app.selected = next(i for i, row in enumerate(app.rows()) if row[1] == "bluetooth_forget")
                app.action("select")
                self.assertEqual(app.confirm, "forget Bluetooth device")
                forget.assert_not_called()
                app.draw()
                app.action("select")
                app.future.result(timeout=3)
                app.poll()
                forget.assert_called_once_with(dict(device, connected=False))
                app.future.result(timeout=3)
                app.poll()
                self.assertEqual(app.bluetooth_devices, [])
            finally:
                app.worker.shutdown(wait=True, cancel_futures=True)
                pygame.quit()

    def test_protected_update_restarts_without_opening_a_terminal_installer(self):
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.future = Mock()
        app.future.result.return_value = True
        app.future_kind = "update"
        app.pending_query = None
        app.notify = Mock()
        app.running = True
        with patch.object(service, "device_updates_enabled", return_value=True):
            app.poll()
        self.assertEqual(app.exit_code, settings_app.RESTART_EXIT)
        self.assertFalse(app.running)
        app.notify.assert_called_once_with("Device update installed; restarting")

    def test_missing_protected_updater_keeps_settings_open_and_reports_setup(self):
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.future = Mock()
        app.future.result.side_effect = RuntimeError(
            "Protected updater is not installed. Run ./install.sh --enable-device-updates once over SSH.")
        app.future_kind = "update"
        app.pending_query = None
        app.notify = Mock()
        app.running = True
        app.exit_code = 0
        app.poll()
        self.assertTrue(app.running)
        self.assertEqual(app.exit_code, 0)
        self.assertIn("--enable-device-updates", app.notify.call_args.args[0])

    def test_update_requires_confirmation_before_running_protected_update(self):
        app = settings_app.SettingsApp.__new__(settings_app.SettingsApp)
        app.sounds = Mock()
        app.submit = Mock()
        app.confirm = "update"
        app.confirm_action()
        app.submit.assert_called_once_with("update_check", service.check_for_updates)

        app.confirm = "install update"
        app.submit.reset_mock()
        app.confirm_action()
        app.submit.assert_called_once_with("update", service.update_repository, True)

    def test_launcher_behavior_settings_persist_and_apply_autostart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            with patch.object(service, "scan_wifi",
                              return_value=service.WifiState([], "none", "none")), \
                 patch.object(service, "set_launcher_autostart") as autostart, \
                 patch.object(settings_app, "load_settings",
                              side_effect=lambda: load_settings(path)), \
                 patch.object(settings_app, "save_settings",
                              side_effect=lambda values: save_settings(values, path)):
                app = settings_app.SettingsApp()
                try:
                    self.assertFalse(pygame.mouse.get_visible())
                    app.category, app.panel = 5, True
                    app.change("auto_start_launcher", 1)
                    self.assertFalse(load_settings(path)["auto_start_launcher"])
                    autostart.assert_called_once_with(False)
                    app.change("relaunch_on_close", 1)
                    self.assertTrue(load_settings(path)["relaunch_on_close"])
                finally:
                    app.worker.shutdown(wait=True, cancel_futures=True)
                    pygame.quit()

    def test_launcher_started_settings_warps_in_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            with patch.dict(os.environ, {"SLABZERO_LAUNCHER_PARENT": "1"}), \
                 patch.object(service, "scan_wifi", return_value=service.WifiState([], "none", "none")), \
                 patch.object(settings_app, "load_settings", side_effect=lambda: load_settings(path)), \
                 patch("helpers.warp_transition.play_warp") as warp:
                app = settings_app.SettingsApp()
                try:
                    app.draw()
                    app.draw()
                    warp.assert_called_once_with(app.screen, entering=True, fps=30)
                finally:
                    app.worker.shutdown(wait=True, cancel_futures=True)
                    pygame.quit()

    def test_long_lists_show_more_rows_and_indicate_scroll_position(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            with patch.object(service, "scan_wifi", return_value=service.WifiState([], "none", "none")), \
                 patch.object(settings_app, "load_settings", side_effect=lambda: load_settings(path)):
                app = settings_app.SettingsApp()
                try:
                    app.future.result(timeout=3)
                    app.poll()
                    app.category, app.panel = 5, True
                    rows = app.rows()

                    def draw_and_capture():
                        with patch.object(app, "text", wraps=app.text) as text, \
                             patch.object(pygame.draw, "polygon", wraps=pygame.draw.polygon) as arrows:
                            app.draw()
                        labels = [call.args[0] for call in text.call_args_list]
                        colors = [call.args[1] for call in arrows.call_args_list]
                        return labels, colors, text.call_args_list

                    labels, arrows, calls = draw_and_capture()
                    self.assertTrue(all(row[0] in labels for row in rows[:5]))
                    self.assertNotIn(rows[5][0], labels)
                    self.assertEqual(arrows, [settings_app.theme_color("accent_dim"),
                                              settings_app.theme_color("accent")])
                    row_calls = [call for call in calls if call.args[0] in [row[0] for row in rows]]
                    self.assertLessEqual(max(call.args[2] + 32 for call in row_calls), 429)

                    for _ in range(5):
                        app.action("down")
                    labels, arrows, _ = draw_and_capture()
                    self.assertEqual(app.scroll, 1)
                    self.assertEqual(round(app.highlight_y), 173 + 4 * 48)
                    self.assertNotIn(rows[0][0], labels)
                    self.assertIn(rows[5][0], labels)
                    self.assertEqual(arrows, [settings_app.theme_color("accent"),
                                              settings_app.theme_color("accent_dim")])

                    app.selected = len(rows) - 1
                    labels, arrows, _ = draw_and_capture()
                    self.assertIn(rows[-1][0], labels)
                    self.assertEqual(round(app.highlight_y), 173 + 4 * 48)
                    self.assertEqual(arrows, [settings_app.theme_color("accent"),
                                              settings_app.theme_color("accent_dim")])
                    app.action("down")
                    labels, _, _ = draw_and_capture()
                    self.assertEqual(app.scroll, 0)
                    self.assertEqual(round(app.highlight_y), 173)
                    self.assertIn(rows[0][0], labels)

                    app.networks = [{"ssid": f"Network {i}", "signal": "80",
                                     "security": "", "active": False} for i in range(8)]
                    app.category, app.selected, app.scroll = 0, 0, 0
                    wifi_rows = app.rows()
                    labels, arrows, _ = draw_and_capture()
                    self.assertTrue(all(row[0] in labels for row in wifi_rows[:5]))
                    self.assertNotIn(wifi_rows[5][0], labels)
                    self.assertEqual(len(arrows), 2)
                    app.selected = len(wifi_rows) - 1
                    labels, _, _ = draw_and_capture()
                    self.assertIn("Refresh networks", labels)
                    app.networks = []
                    labels, arrows, _ = draw_and_capture()
                    self.assertEqual((app.selected, app.scroll), (1, 0))
                    self.assertIn("Refresh networks", labels)
                    self.assertFalse(arrows)

                    app.bluetooth_devices = [{"name": f"Headset {i}", "connected": False,
                                              "paired": False} for i in range(6)]
                    app.category, app.selected, app.scroll = 2, 0, 0
                    audio_rows = app.rows()
                    labels, arrows, _ = draw_and_capture()
                    self.assertTrue(all(row[0] in labels for row in audio_rows[:6]))
                    self.assertNotIn(audio_rows[6][0], labels)
                    self.assertEqual(len(arrows), 2)
                    app.selected = len(audio_rows) - 1
                    labels, _, _ = draw_and_capture()
                    self.assertIn(audio_rows[-1][0], labels)
                    app.bluetooth_devices = []
                    labels, arrows, _ = draw_and_capture()
                    self.assertEqual((app.selected, app.scroll), (3, 0))
                    self.assertFalse(arrows)

                    app.category = 4
                    labels, arrows, _ = draw_and_capture()
                    self.assertTrue(all(row[0] in labels for row in app.rows()))
                    self.assertFalse(arrows)
                finally:
                    app.worker.shutdown(wait=True, cancel_futures=True)
                    pygame.quit()

    def test_encrypted_wifi_password_is_sent_async_without_being_saved(self):
        network = {"ssid": "Network", "signal": "80", "security": "WPA2", "active": False}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            with patch.object(service, "scan_wifi", return_value=service.WifiState([network], "none", "none")), \
                 patch.object(service, "connect_wifi") as connect, \
                 patch.object(settings_app, "load_settings", side_effect=lambda: load_settings(path)):
                app = settings_app.SettingsApp()
                try:
                    app.future.result(timeout=3)
                    app.poll()
                    app.enter_category()
                    app.future.result(timeout=3)
                    app.poll()
                    app.action("select")
                    self.assertTrue(app.osk.secret)
                    app.osk.text("secret")
                    app.osk.row, app.osk.column = 4, 4
                    app.action("select")
                    app.future.result(timeout=3)
                    app.poll()
                    connect.assert_called_once_with(network, "secret")
                    self.assertNotIn("secret", app.toast)
                    self.assertFalse(path.exists())
                finally:
                    app.worker.shutdown(wait=True, cancel_futures=True)
                    pygame.quit()

    def test_launcher_opens_settings_tile_with_gamepad_select(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys
root = sys.argv[1]
original_get = pygame.event.get
state = {"selected": False, "launched": False, "closed": False, "back_sfx": False}
def events():
    result = original_get()
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or "categories" not in g:
        return result
    if not state["selected"]:
        for i, category in enumerate(g["categories"]):
            for j, item in enumerate(category["items"]):
                if item["name"] == "Settings":
                    g["cat_idx"] = i
                    g["item_indices"][i] = j
                    g["library_state"] = None
                    g["record_app_launch"] = lambda *args: None
                    def launch(*args, **kwargs):
                        raise AssertionError("Settings must not start a second process")
                    g["subprocess"].run = launch
                    state["selected"] = True
                    result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, button=0))
                    return result
    if not state["launched"] and g.get("active_view") is not None:
        assert g["active_view"].screen is g["screen"]
        state["launched"] = True
        class Back:
            def play(self):
                # On the press itself: the app is still up and nothing has been closed.
                state["back_sfx"] = g["active_view"] is not None and g["view_transition"] is None
            def get_num_channels(self):
                return 0
        g["back_sfx"] = Back()
        result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, button=1))
    elif (state["launched"] and g["active_view"] is None
            and pygame.time.get_ticks() >= g["input_lockout_until"]):
        state["closed"] = True
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
runpy.run_path(os.path.join(root, "launcher.py"), run_name="__main__")
assert all(state.values()), state
"""
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                   SLABZERO_DESKTOP="1", PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, "-B", "-c", driver, str(ROOT)], cwd=ROOT,
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_event_loop_gamepad_navigation_and_host_keyboard(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            events = [
                pygame.event.Event(pygame.JOYHATMOTION, value=(0, -1)),
                pygame.event.Event(pygame.JOYHATMOTION, value=(0, -1)),
                pygame.event.Event(pygame.JOYHATMOTION, value=(0, -1)),
                pygame.event.Event(pygame.JOYHATMOTION, value=(0, -1)),
                pygame.event.Event(pygame.JOYBUTTONDOWN, button=0),
                pygame.event.Event(pygame.JOYBUTTONDOWN, button=0),
                pygame.event.Event(pygame.TEXTINPUT, text="10.0.0.2"),
            ] + [pygame.event.Event(pygame.JOYHATMOTION, value=(0, -1)) for _ in range(4)] + [
                pygame.event.Event(pygame.JOYHATMOTION, value=(1, 0)) for _ in range(4)
            ] + [
                pygame.event.Event(pygame.JOYBUTTONDOWN, button=0),
                pygame.event.Event(pygame.JOYBUTTONDOWN, button=1),
                pygame.event.Event(pygame.JOYBUTTONDOWN, button=1),
            ]
            with patch.object(service.shutil, "which", return_value=None), \
                 patch.object(service, "is_wsl", return_value=True), \
                 patch.object(settings_app, "load_settings", side_effect=lambda: load_settings(path)), \
                 patch.object(settings_app, "save_settings", side_effect=lambda values: save_settings(values, path)), \
                 patch.object(settings_app, "reload_button_preferences"), \
                 patch.object(controller_support, "_swap_ab", False):
                app = settings_app.SettingsApp()
                app.future.result(timeout=3)
                app.poll()
                with patch.object(pygame.event, "get", side_effect=lambda: [events.pop(0)] if events else [
                        pygame.event.Event(pygame.QUIT)]):
                    self.assertEqual(app.run(), 0)
            self.assertEqual(load_settings(path)["moonlight"]["host"], "10.0.0.2")
            self.assertFalse(events)

    def test_all_tabs_keyboard_and_save_with_missing_tools(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            with patch.object(service.shutil, "which", return_value=None), \
                 patch.object(service, "is_wsl", return_value=True), \
                 patch.object(settings_app, "load_settings", side_effect=lambda: load_settings(path)), \
                 patch.object(settings_app, "save_settings", side_effect=lambda values: save_settings(values, path)), \
                 patch.object(settings_app, "reload_button_preferences"), \
                 patch.object(service, "run", side_effect=RuntimeError("tool unavailable")):
                app = settings_app.SettingsApp()
                try:
                    app.future.result(timeout=3)
                    app.poll()
                    for category in range(6):
                        app.category = category
                        app.action("select")
                        if app.future:
                            try:
                                app.future.result(timeout=3)
                            except RuntimeError:
                                pass
                            app.poll()
                        app.draw()
                        if category == 0:
                            self.assertTrue(app.wifi_mock)
                            app.action("select")
                            self.assertIn("cannot be connected", app.toast)
                        elif category == 1:
                            app.action("right")
                            self.assertIn("not applied", app.toast)
                        elif category == 2:
                            app.action("right")
                            self.assertIn("unavailable", app.toast)
                        elif category == 3:
                            app.action("select")
                            self.assertIsNotNone(app.osk)
                            app.osk.text("192.168.1.9")
                            app.osk.row, app.osk.column = 4, 4
                            app.action("select")
                            self.assertEqual(load_settings(path)["moonlight"]["host"], "192.168.1.9")
                            app.action("down")
                            app.action("right")
                            self.assertEqual(load_settings(path)["moonlight"]["bitrate"], 11)
                        elif category == 4:
                            app.action("select")
                            self.assertTrue(app.testing_controller)
                            self.assertIsNone(app.event_action(pygame.event.Event(pygame.JOYBUTTONDOWN, button=0)))
                            app.action(app.event_action(pygame.event.Event(pygame.JOYBUTTONDOWN, button=7)))
                            self.assertFalse(app.testing_controller)
                            app.action("down")
                            app.action("select")
                            self.assertTrue(load_settings(path)["swap_ab"])
                        elif category == 5:
                            while app.rows()[app.selected][1] != "reboot":
                                app.action("down")
                            app.action("select")
                            self.assertEqual(app.confirm, "reboot")
                            app.action("back")
                            self.assertIsNone(app.confirm)
                        app.action("back")
                        self.assertFalse(app.panel)
                    app.action("back")
                    self.assertFalse(app.running)
                finally:
                    app.worker.shutdown(wait=True, cancel_futures=True)
                    pygame.quit()


if __name__ == "__main__":
    unittest.main()
