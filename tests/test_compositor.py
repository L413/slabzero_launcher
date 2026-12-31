import os
import json
import io
import shutil
import signal
import socket
import subprocess
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from compositor_launcher import launcher_pid, main, run_launcher, start_wsl_centering
from helpers.compositor import (
    GameSession, WindowWatcher, game_arguments, get_volume, set_volume, should_start_compositor, sway_command,
    sync_game_audio, window_for_pid, window_for_process_group, window_is_visible, workspace_for_window,
)
from helpers import controller_grab, controller_seat


class CompositorTests(unittest.TestCase):
    def test_device_sway_background_is_dark_theme(self):
        config = (Path(__file__).resolve().parents[1] / "config/sway/config").read_text()
        self.assertIn("output * bg #063235 solid_color", config)
        self.assertNotIn("splash.png", config)

    def test_window_watcher_reports_only_new_windows_in_the_games_process_group(self):
        read_fd, write_fd = os.pipe()
        os.set_blocking(read_fd, False)
        process = Mock(stdout=os.fdopen(read_fd, "rb", buffering=0))
        with patch("helpers.compositor.subprocess.Popen", return_value=process):
            watcher = WindowWatcher()

        def event(change, pid):
            return json.dumps({"change": change, "container": {"id": pid, "pid": pid}}).encode() + b"\n"

        try:
            with patch("helpers.compositor.os.getpgid", side_effect=lambda pid: pid // 10):
                os.write(write_fd, event("focus", 420) + event("new", 990))
                self.assertIsNone(watcher.new_window(42))
                line = event("new", 421)
                os.write(write_fd, line[:10])
                self.assertIsNone(watcher.new_window(42))
                os.write(write_fd, line[10:])
                self.assertEqual(watcher.new_window(42), 421)
        finally:
            watcher.close()
            os.close(write_fd)

    @unittest.skipUnless(shutil.which("sway"), "Sway is unavailable")
    def test_real_sway_monitor_and_game_cursor_requests_without_pointer_capability(self):
        def stop(process):
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)

        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryFile() as log:
            runtime = Path(directory)
            runtime.chmod(0o700)
            env = dict(os.environ, HOME=directory, XDG_RUNTIME_DIR=directory,
                       WLR_BACKENDS="headless", WLR_RENDERER="pixman", WLR_HEADLESS_OUTPUTS="1")
            for name in ("SWAYSOCK", "WAYLAND_DISPLAY", "DISPLAY"):
                env.pop(name, None)
            root = Path(__file__).resolve().parents[1]
            validated = subprocess.run(["sway", "--validate", "-c", str(root / "config/sway/config")],
                                       env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(validated.returncode, 0, validated.stdout + validated.stderr)
            config = runtime / "sway.conf"
            config.write_text("xwayland disable\noutput * mode 800x480\nseat seat0 fallback false\n"
                              "exec_always swaymsg -t send_tick slabzero-controller-seat\n")
            compositor = subprocess.Popen(["sway", "-c", str(config)], env=env,
                                          stdout=log, stderr=subprocess.STDOUT)
            monitor = None
            try:
                deadline = time.monotonic() + 5
                sockets = []
                while time.monotonic() < deadline:
                    if compositor.poll() is not None:
                        log.seek(0)
                        self.fail(log.read(8192).decode(errors="replace"))
                    sockets = list(runtime.glob("sway-ipc.*.sock"))
                    if sockets:
                        break
                    time.sleep(0.05)
                self.assertTrue(sockets, "Sway did not start")
                session_env = dict(env, SWAYSOCK=str(sockets[0]))
                monitor = subprocess.Popen(
                    [sys.executable, "-B", str(root / "compositor_launcher.py"), "--controller-seat"],
                    env=session_env, stdout=log, stderr=subprocess.STDOUT)
                time.sleep(0.15)
                if monitor.poll() is not None:
                    log.seek(0)
                    self.fail(log.read(8192).decode(errors="replace"))
                wayland_socket = next(path for path in runtime.glob("wayland-*") if path.is_socket())
                game = subprocess.run(
                    [sys.executable, "-B", "-c",
                     "import pygame; pygame.display.init(); pygame.display.set_mode((800,480)); "
                     "pygame.mouse.set_visible(True); pygame.display.flip(); "
                     "pygame.event.pump(); pygame.time.wait(100); pygame.quit()"],
                    env=dict(session_env, WAYLAND_DISPLAY=wayland_socket.name, SDL_VIDEODRIVER="wayland"),
                    capture_output=True, text=True, timeout=5)
                self.assertEqual(game.returncode, 0, game.stdout + game.stderr)
                subprocess.run(["swaymsg", "reload"], env=session_env,
                               capture_output=True, text=True, check=True, timeout=2)
                time.sleep(0.1)
                self.assertIsNone(monitor.poll())
                seats = subprocess.run(["swaymsg", "-r", "-t", "get_seats"], env=session_env,
                                       capture_output=True, text=True, check=True, timeout=2)
                self.assertEqual(json.loads(seats.stdout)[0]["capabilities"] & 1, 0)
                stop(compositor)
                self.assertEqual(monitor.wait(timeout=3), 0)
            finally:
                if monitor is not None:
                    stop(monitor)
                stop(compositor)

    def test_controller_seat_attaches_keyboard_and_touch_on_startup_and_hotplug_without_polling(self):
        def packet(data):
            payload = json.dumps(data).encode()
            return b"i3-ipc" + struct.pack("=II", len(payload), 2) + payload
        stream = io.BytesIO(packet({"success": True}) + packet({
            "change": "added", "input": {"type": "touch", "identifier": "touch2"}})
            + packet({"first": False, "payload": "slabzero-controller-seat"})
            + packet({"change": "exit"}))
        keyboard = {"type": "keyboard", "identifier": "keyboard"}
        touch = {"type": "touch", "identifier": "touch"}
        mouse = {"type": "pointer", "identifier": "mouse"}
        with patch.object(controller_seat.socket, "socket") as make_socket, \
             patch.object(controller_seat.subprocess, "run", side_effect=[
                 Mock(stdout=json.dumps([keyboard, touch, mouse])),
                 Mock(stdout=json.dumps([keyboard, touch, mouse, {
                     "type": "touch", "identifier": "touch2"}])),
                 Mock(stdout=json.dumps([keyboard, touch, mouse, {
                     "type": "touch", "identifier": "touch2"}]))]) as run, \
             patch.object(controller_seat, "sway_command") as command, \
             patch.dict(os.environ, {"SWAYSOCK": "/test-sway"}):
            connection = make_socket.return_value.__enter__.return_value
            connection.makefile.return_value = stream
            controller_seat.run_controller_seat()
        self.assertEqual(run.call_count, 3)
        self.assertEqual([call.args[0] for call in command.call_args_list], [
            "seat seat0 fallback false", 'seat seat0 attach "keyboard"', 'seat seat0 attach "touch"',
            'seat seat0 attach "touch2"', "seat seat0 fallback false",
            'seat seat0 attach "keyboard"', 'seat seat0 attach "touch"',
            'seat seat0 attach "touch2"'])
        connection.connect.assert_called_once_with("/test-sway")
        connection.sendall.assert_called_once()
        self.assertEqual(connection.settimeout.call_args.args, (None,))

    def test_controller_seat_excludes_shared_pointer_identifiers_and_resets_stale_attachments(self):
        devices = [{"type": "keyboard", "identifier": "hybrid"},
                   {"type": "pointer", "identifier": "hybrid"},
                   {"type": "touchpad", "identifier": "trackpad"},
                   {"type": "tablet_tool", "identifier": "tablet"},
                   {"type": "keyboard", "identifier": "keys"}]
        with patch.object(controller_seat.subprocess, "run", return_value=Mock(
                stdout=json.dumps(devices))), \
             patch.object(controller_seat, "sway_command") as command, \
             patch("sys.stderr", new_callable=io.StringIO):
            attached = {"hybrid"}
            controller_seat.attach_inputs(attached)
        self.assertEqual([call.args[0] for call in command.call_args_list],
                         ["reload", 'seat seat0 attach "keys"'])
        self.assertEqual(attached, {"keys"})

    def test_controller_seat_reports_invalid_or_truncated_subscription_data(self):
        for data in (b"i3", b"badipc" + struct.pack("=II", 2, 2) + b"{}",
                     b"i3-ipc" + struct.pack("=II", 10, 2) + b"{}"):
            with self.subTest(data=data), self.assertRaises(RuntimeError):
                controller_seat.receive_event(io.BytesIO(data))
        payload = b'{"success":true}'
        with patch.object(controller_seat.socket, "socket") as make_socket, \
             patch.object(controller_seat, "sway_command"), \
             patch.object(controller_seat, "attach_inputs"), \
             patch.dict(os.environ, {"SWAYSOCK": "/test-sway"}):
            connection = make_socket.return_value.__enter__.return_value
            connection.makefile.return_value = io.BytesIO(
                b"i3-ipc" + struct.pack("=II", len(payload), 2) + payload)
            with self.assertRaisesRegex(RuntimeError, "closed before shutdown"):
                controller_seat.run_controller_seat()
        with patch("compositor_launcher.sys.argv", ["compositor_launcher.py", "--controller-seat"]), \
             patch.object(controller_seat, "run_controller_seat", side_effect=OSError("socket unavailable")), \
             patch("sys.stderr", new_callable=io.StringIO) as stderr:
            self.assertEqual(main(), 1)
        self.assertIn("socket unavailable", stderr.getvalue())

    def test_explicit_launcher_close_bypasses_relaunch_and_keeps_desktop(self):
        from helpers.launcher_control import CLOSE_LAUNCHER_EXIT
        with patch("compositor_launcher.subprocess.run", return_value=Mock(
                returncode=CLOSE_LAUNCHER_EXIT)) as run, \
             patch("compositor_launcher.load_settings", return_value={"relaunch_on_close": True}), \
             patch("compositor_launcher.time.sleep") as sleep, \
             patch("compositor_launcher.socket.socket") as make_socket:
            self.assertEqual(run_launcher(), 0)
        run.assert_called_once()
        sleep.assert_not_called()
        make_socket.assert_not_called()

    def test_watchdog_relaunches_clean_exit_when_enabled(self):
        with patch("compositor_launcher.subprocess.run", side_effect=[
                Mock(returncode=0), Mock(returncode=0)]) as run, \
             patch("compositor_launcher.load_settings", side_effect=[
                 {"relaunch_on_close": True}, {"relaunch_on_close": False}]), \
             patch("compositor_launcher.time.sleep"), \
             patch("compositor_launcher.socket.socket") as make_socket, \
             patch.dict(os.environ, {"SWAYSOCK": "/tmp/test-sway"}):
            self.assertEqual(run_launcher(), 0)
        self.assertEqual(run.call_count, 2)
        make_socket.return_value.__enter__.return_value.sendall.assert_called_once()

    def test_watchdog_restarts_crashes_and_honors_clean_exit(self):
        with patch("compositor_launcher.subprocess.run", side_effect=[
                Mock(returncode=1), Mock(returncode=2), Mock(returncode=0)]) as run, \
             patch("compositor_launcher.time.sleep") as sleep, \
             patch("compositor_launcher.socket.socket") as make_socket, \
             patch.dict(os.environ, {"SWAYSOCK": "/tmp/test-sway"}):
            self.assertEqual(run_launcher(), 0)
        self.assertEqual(run.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])
        make_socket.return_value.__enter__.return_value.sendall.assert_called_once()

    def test_wsl_launcher_starts_compositor_only_on_supported_desktop(self):
        env = {"WAYLAND_DISPLAY": "wayland-0"}
        self.assertTrue(should_start_compositor(True, env))
        self.assertFalse(should_start_compositor(False, env))
        for extra in ({"SLABZERO_COMPOSITOR": "1"}, {"SLABZERO_DESKTOP": "1"},
                      {"SDL_VIDEODRIVER": "dummy"}):
            with self.subTest(extra=extra):
                self.assertFalse(should_start_compositor(True, dict(env, **extra)))
        self.assertFalse(should_start_compositor(True, {}))

    def test_direct_command_parsing(self):
        self.assertEqual(game_arguments('python "my game.py" --demo'), ["python", "my game.py", "--demo"])
        for command in ("", "game | other", "game > output", "game $HOME", "game; other"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                game_arguments(command)

    def test_find_nested_windows(self):
        tree = {"nodes": [{"floating_nodes": [
            {"id": 4, "name": "Slab Zero - OS Environment", "pid": 42}
        ]}]}
        self.assertEqual(window_for_pid(tree, 42), 4)
        self.assertEqual(launcher_pid(tree), 42)
        self.assertIsNone(window_for_pid(tree, 99))
        self.assertIsNone(launcher_pid({"nodes": []}))

    def test_find_window_workspace(self):
        tree = {"nodes": [
            {"type": "workspace", "name": "first", "nodes": [{"id": 10, "visible": True}]},
            {"type": "workspace", "name": "second", "floating_nodes": [{"id": 20, "visible": False}]},
        ]}
        self.assertEqual(workspace_for_window(tree, 10), "first")
        self.assertEqual(workspace_for_window(tree, 20), "second")
        self.assertIsNone(workspace_for_window(tree, 30))
        self.assertTrue(window_is_visible(tree, 10))
        self.assertFalse(window_is_visible(tree, 20))

    @patch("helpers.compositor.os.getpgid")
    def test_find_window_belonging_to_game_process_group(self, getpgid):
        tree = {"nodes": [
            {"id": 1, "pid": 8},
            {"floating_nodes": [{"id": 2, "pid": 10}]},
        ]}
        getpgid.side_effect = lambda pid: {8: 8, 10: 42}[pid]
        self.assertEqual(window_for_process_group(tree, 42), 2)
        getpgid.side_effect = ProcessLookupError()
        self.assertIsNone(window_for_process_group(tree, 42))
        tree["nodes"].append({"id": 3, "pid": 42})
        self.assertEqual(window_for_process_group(tree, 42), 3)

    @patch("compositor_launcher.os.kill")
    @patch("compositor_launcher.sway_tree")
    @patch("compositor_launcher.sys.argv", ["compositor_launcher.py", "--toggle-overlay"])
    def test_hotkey_signals_launcher(self, tree, kill):
        tree.return_value = {"nodes": [{"name": "Slab Zero - OS Environment", "pid": 42}]}
        self.assertEqual(main(), 0)
        kill.assert_called_once_with(42, signal.SIGUSR1)

    @patch("compositor_launcher.os.kill")
    @patch("compositor_launcher.sway_tree")
    @patch("compositor_launcher.sys.argv", ["compositor_launcher.py", "--screenshot"])
    def test_screenshot_hotkey_signals_launcher(self, tree, kill):
        tree.return_value = {"nodes": [{"name": "Slab Zero - OS Environment", "pid": 42}]}
        self.assertEqual(main(), 0)
        kill.assert_called_once_with(42, signal.SIGUSR2)

    @patch("compositor_launcher.sys.argv", ["compositor_launcher.py"])
    @patch("compositor_launcher.finish_wsl_centering")
    @patch("compositor_launcher.start_wsl_centering", return_value=(None, (0, 0)))
    @patch("compositor_launcher.subprocess.Popen")
    def test_overlay_hotkey_does_not_repeat(self, popen, start, finish):
        configs = []
        def start_sway(args, **kwargs):
            with open(args[2], encoding="utf-8") as config:
                configs.append(config.read())
            return Mock(wait=lambda: 0)
        popen.side_effect = start_sway
        self.assertEqual(main(), 0)
        self.assertIn("bindsym --no-repeat F12 exec ", configs[0])
        self.assertIn("bindsym --no-repeat Print exec ", configs[0])
        self.assertIn("seat seat0 fallback false", configs[0])
        self.assertIn("--controller-seat", configs[0])

    @patch("compositor_launcher.select.select")
    @patch("compositor_launcher.subprocess.Popen")
    def test_centering_waits_for_windows_helper_snapshot(self, popen, select):
        helper = popen.return_value
        helper.stdout = io.StringIO("READY 1600 960\n")
        select.return_value = ([helper.stdout], [], [])
        self.assertEqual(start_wsl_centering(), (helper, (1600, 960)))
        self.assertEqual(popen.call_args.args[0][:4],
                         ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"])
        helper.terminate.assert_not_called()

    @patch("compositor_launcher.select.select")
    @patch("compositor_launcher.subprocess.Popen")
    def test_invalid_monitor_dimensions_are_reported(self, popen, select):
        helper = popen.return_value
        helper.stdout = io.StringIO("READY 800 0\n")
        helper.communicate.return_value = ("", "")
        select.return_value = ([helper.stdout], [], [])
        with patch("sys.stderr", new_callable=io.StringIO) as stderr:
            self.assertEqual(start_wsl_centering(), (None, (0, 0)))
        self.assertIn("Invalid monitor dimensions", stderr.getvalue())
        helper.terminate.assert_called_once()

    @unittest.skipUnless(shutil.which("powershell.exe"), "Windows PowerShell is unavailable")
    def test_windows_monitor_selection(self):
        helper = Path(__file__).resolve().parents[1] / "helpers" / "center_wsl_window.ps1"
        declarations = helper.read_text(encoding="utf-8").split(
            "\n[SlabZeroWindows]::SetDpiAwareness()", 1
        )[0]
        script = declarations + r"""
$monitors = New-Object 'System.Collections.Generic.List[SlabZeroWindows+MonitorInfo]'
$monitor = New-Object SlabZeroWindows+MonitorInfo
$monitor.Device = '\\.\DISPLAY2'
$rect = New-Object SlabZeroWindows+Rect
$rect.Right = 1600
$rect.Bottom = 960
$monitor.Monitor = $rect
$monitors.Add($monitor)
if ($null -eq [SlabZeroWindows]::MatchingSecond($monitors)) { throw '5:3 display did not match' }
$rect.Right = 1631
$monitor.Monitor = $rect
$monitors[0] = $monitor
if ($null -eq [SlabZeroWindows]::MatchingSecond($monitors)) { throw 'within 2% did not match' }
$rect.Right = 1633
$monitor.Monitor = $rect
$monitors[0] = $monitor
if ($null -ne [SlabZeroWindows]::MatchingSecond($monitors)) { throw 'over 2% matched' }
$rect.Right = 1600
$monitor.Monitor = $rect
$monitor.Flags = 1
$monitors[0] = $monitor
if ($null -ne [SlabZeroWindows]::MatchingSecond($monitors)) { throw 'primary display matched' }
$monitor.Flags = 0
$monitor.Device = '\\.\DISPLAY3'
$monitors[0] = $monitor
if ($null -ne [SlabZeroWindows]::MatchingSecond($monitors)) { throw 'wrong display matched' }
"""
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    @patch("compositor_launcher.sys.argv", ["compositor_launcher.py"])
    @patch.dict(os.environ, {"WSL_DISTRO_NAME": "Debian"})
    @patch("compositor_launcher.finish_wsl_centering")
    @patch("compositor_launcher.start_wsl_centering")
    @patch("compositor_launcher.subprocess.Popen")
    def test_wsl_centering_is_started_before_compositor(self, popen, start, finish):
        events = []
        start.side_effect = lambda: events.append("helper") or ("helper process", (1600, 960))
        def start_sway(args, **kwargs):
            events.append("sway")
            with open(args[2], encoding="utf-8") as config:
                contents = config.read()
                self.assertIn("output * resolution 1600x960", contents)
                self.assertIn("output * scale 2.0000", contents)
            return Mock(wait=lambda: 0)
        popen.side_effect = start_sway
        self.assertEqual(main(), 0)
        self.assertEqual(events, ["helper", "sway"])
        finish.assert_called_once_with("helper process")

    @patch("helpers.compositor.subprocess.run")
    def test_sway_errors_are_reported(self, run):
        run.return_value.stdout = '[{"success": false, "error": "bad command"}]'
        with self.assertRaisesRegex(RuntimeError, "bad command"):
            sway_command("bad command")
        run.side_effect = subprocess.CalledProcessError(1, ["swaymsg"])
        with self.assertRaises(subprocess.CalledProcessError):
            sway_command("bad command")

    @patch("helpers.compositor.subprocess.run")
    def test_volume_is_bounded_and_invalid_output_is_reported(self, run):
        run.return_value.stdout = "front-left: 98% / front-right: 95%"
        self.assertEqual(get_volume(), 98)
        self.assertEqual(set_volume(105), 100)
        self.assertEqual(run.call_args.args[0], ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "100%"])
        self.assertEqual(set_volume(-5), 0)
        run.return_value.stdout = "no volume"
        with self.assertRaisesRegex(ValueError, "Could not read"):
            get_volume()

    @patch("helpers.compositor.os.getpgid", return_value=123)
    @patch("helpers.compositor.subprocess.run")
    def test_background_streams_are_muted_and_restored_without_changing_existing_mutes(self, run, getpgid):
        session = Mock(process=Mock(pid=123), muted_streams={}, muted_restore_ids=set(),
                       seen_streams=set(), audio_id="slabzero.test")
        def stream(index, muted=False, restore_id="sink-input-by-application-id:slabzero.test"):
            return {"index": index, "mute": muted, "properties": {
                "application.process.id": "124", "application.process.host": socket.gethostname(),
                "module-stream-restore.id": restore_id}}
        def set_streams(*streams):
            run.return_value.stdout = json.dumps(streams)
        set_streams(stream(1), stream(2, True))
        sync_game_audio({"game": session}, None)
        self.assertEqual(session.muted_streams, {1: 124})
        self.assertEqual(run.call_args.args[0], ["pactl", "set-sink-input-mute", "1", "1"])
        set_streams(stream(1, True), stream(2, True), stream(3, True))
        sync_game_audio({"game": session}, None)
        self.assertEqual(session.muted_streams, {1: 124, 3: 124})
        sync_game_audio({"game": session}, "game")
        calls = [call.args[0] for call in run.call_args_list if call.args[0][1] == "set-sink-input-mute"]
        self.assertEqual(calls, [
            ["pactl", "set-sink-input-mute", "1", "1"],
            ["pactl", "set-sink-input-mute", "1", "0"],
            ["pactl", "set-sink-input-mute", "3", "0"],
        ])

    @patch("helpers.compositor.os.getpgid", return_value=123)
    @patch("helpers.compositor.subprocess.run")
    def test_unisolated_stream_is_not_muted(self, run, getpgid):
        session = Mock(process=Mock(pid=123), muted_streams={}, muted_restore_ids=set(),
                       seen_streams=set(), audio_id="slabzero.test")
        run.return_value.stdout = json.dumps([{"index": 1, "mute": False, "properties": {
            "application.process.id": "123", "application.process.host": socket.gethostname(),
            "module-stream-restore.id": "sink-input-by-media-role:game"}}])
        with self.assertRaisesRegex(RuntimeError, "Cannot safely mute"):
            sync_game_audio({"game": session}, None)
        self.assertEqual(run.call_count, 1)

    @patch("helpers.compositor.os.killpg")
    @patch("helpers.compositor.subprocess.Popen")
    def test_close_only_managed_process_group(self, popen, killpg):
        process = popen.return_value
        process.pid = 123
        process.poll.return_value = None
        with patch.dict(os.environ, {"SDL_VIDEODRIVER": "wayland", "SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS": "1"}):
            session = GameSession({"exec": "game --start", "dir": "/game"})
        self.assertEqual(popen.call_args.args[0], ["game", "--start"])
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        self.assertNotIn("SDL_VIDEODRIVER", popen.call_args.kwargs["env"])
        self.assertNotIn("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", popen.call_args.kwargs["env"])
        session.close()
        killpg.assert_called_with(123, signal.SIGTERM)
        self.assertTrue(session.closing)
        session.close(force=True)
        killpg.assert_called_with(123, signal.SIGKILL)
        process.poll.return_value = 0
        session.close()
        self.assertEqual(killpg.call_count, 2)

    @patch("helpers.compositor.subprocess.Popen")
    def test_system_session_marks_launcher_parent(self, popen):
        GameSession({"exec": "gallery", "dir": "/gallery", "category": "System"})
        self.assertEqual(popen.call_args.kwargs["env"]["SLABZERO_LAUNCHER_PARENT"], "1")


class ControllerGrabTests(unittest.TestCase):
    def test_grab_waits_for_release_covers_hotplug_and_is_undone_once(self):
        joy = Mock()
        joy.get_numbuttons.return_value = 2
        joy.get_numhats.return_value = 1
        joy.get_hat.return_value = (0, 0)
        links = {"/proc/self/fd/3": "/dev/input/event2", "/proc/self/fd/4": "/dev/null"}
        with patch.object(controller_grab, "_grabbed", False), \
             patch.object(controller_grab.os, "listdir", side_effect=lambda _: [p[-1] for p in links]), \
             patch.object(controller_grab.os, "readlink", side_effect=links.__getitem__), \
             patch.object(controller_grab.fcntl, "ioctl") as ioctl:
            joy.get_button.side_effect = lambda index: index == 1
            controller_grab.capture_controllers(True, [joy])
            ioctl.assert_not_called()
            joy.get_button.side_effect = lambda index: False
            controller_grab.capture_controllers(True, [joy])
            ioctl.assert_called_once_with(3, controller_grab.EVIOCGRAB, 1)
            ioctl.reset_mock()
            links["/proc/self/fd/5"] = "/dev/input/event7"
            joy.get_button.side_effect = lambda index: True
            ioctl.side_effect = [OSError("busy"), None]
            controller_grab.capture_controllers(True, [joy])
            self.assertEqual([c.args for c in ioctl.call_args_list],
                             [(3, controller_grab.EVIOCGRAB, 1), (5, controller_grab.EVIOCGRAB, 1)])
            ioctl.reset_mock(side_effect=True)
            controller_grab.capture_controllers(False, [joy])
            controller_grab.capture_controllers(False, [joy])
            self.assertEqual([c.args[2] for c in ioctl.call_args_list], [0, 0])


if __name__ == "__main__":
    unittest.main()
