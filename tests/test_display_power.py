import os
from collections import defaultdict
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import pygame

from helpers.display_power import DisplayPower
from helpers.input_activity import EVENT, InputActivity, can_wake
from helpers.input_repeat import HeldRepeat
from helpers.wake_input import WakeInputFilter


ROOT = Path(__file__).resolve().parents[1]


class DisplayPowerTests(unittest.TestCase):
    def test_power_transitions_restore_backlights_and_do_not_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            brightness = root / "panel/brightness"
            power = root / "other/bl_power"
            brightness.parent.mkdir()
            power.parent.mkdir()
            brightness.write_text("37\n")
            power.write_text("0")
            controller = DisplayPower(root)
            with patch.dict(os.environ, {"SWAYSOCK": "/tmp/sway"}), \
                 patch("helpers.display_power.subprocess.run") as run:
                controller.sleep()
                controller.sleep()
                self.assertEqual(brightness.read_text(), "0")
                self.assertEqual(power.read_text(), "4")
                controller.wake()
                controller.wake()
            self.assertEqual(brightness.read_text(), "37")
            self.assertEqual(power.read_text(), "0")
            self.assertEqual([call.args[0] for call in run.call_args_list],
                             [["swaymsg", "output * power off"],
                              ["swaymsg", "output * power on"]])

    def test_missing_sway_and_backlight_errors_do_not_prevent_wake(self):
        with tempfile.TemporaryDirectory() as directory:
            brightness = Path(directory) / "panel/brightness"
            brightness.parent.mkdir()
            brightness.write_text("42")
            controller = DisplayPower(directory)
            with patch.dict(os.environ, {"SWAYSOCK": "/tmp/sway"}), \
                 patch("helpers.display_power.subprocess.run", side_effect=FileNotFoundError("swaymsg")), \
                 patch("sys.stderr"):
                controller.sleep()
                self.assertEqual(brightness.read_text(), "0")
                controller.wake()
            self.assertEqual(brightness.read_text(), "42")
            self.assertFalse(controller.sleeping)

    def test_power_fallback_when_brightness_is_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            panel = Path(directory) / "panel"
            panel.mkdir()
            (panel / "brightness").write_text("invalid")
            (panel / "bl_power").write_text("0")
            controller = DisplayPower(directory)
            with patch.dict(os.environ, {"SWAYSOCK": ""}), patch("sys.stderr"):
                controller.sleep()
                self.assertEqual((panel / "bl_power").read_text(), "4")
                controller.wake()
            self.assertEqual((panel / "bl_power").read_text(), "0")

    def test_failed_restore_is_reported_and_can_be_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            brightness = Path(directory) / "panel/brightness"
            brightness.parent.mkdir()
            brightness.write_text("8")
            controller = DisplayPower(directory)
            with patch.dict(os.environ, {"SWAYSOCK": ""}), patch("sys.stderr"):
                controller.sleep()
                with patch.object(Path, "write_text", side_effect=PermissionError("denied")):
                    controller.wake()
                self.assertEqual(brightness.read_text(), "0")
                controller.wake()
            self.assertEqual(brightness.read_text(), "8")

    def test_failed_sway_wake_is_retried_on_cleanup(self):
        controller = DisplayPower("/nonexistent")
        with patch.dict(os.environ, {"SWAYSOCK": "/tmp/sway"}), \
             patch("helpers.display_power.subprocess.run",
                   side_effect=[None, subprocess.TimeoutExpired("swaymsg", 3), None]) as run, \
             patch("sys.stderr"):
            controller.sleep()
            controller.wake()
            self.assertTrue(controller.sway_restore_pending)
            controller.wake()
        self.assertFalse(controller.sway_restore_pending)
        self.assertEqual([call.args[0][-1] for call in run.call_args_list],
                         ["output * power off", "output * power on", "output * power on"])


class DeepSleepInputTests(unittest.TestCase):
    def test_evdev_presses_count_and_releases_do_not(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertFalse(can_wake(directory))
            path = os.path.join(directory, "event0")
            os.mkfifo(path)
            activity = InputActivity(directory)
            self.assertFalse(activity.poll())
            writer = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
            try:
                os.write(writer, EVENT.pack(0, 0, 1, 304, 0))
                self.assertFalse(activity.poll())
                os.write(writer, EVENT.pack(0, 0, 1, 304, 1))
                self.assertTrue(activity.poll())
                self.assertTrue(can_wake(directory))
            finally:
                os.close(writer)
                activity.close()

    def test_held_direction_repeats_after_a_delay(self):
        joystick = Mock()
        joystick.get_numhats.return_value = 1
        joystick.get_hat.return_value = (0, -1)
        joystick.get_numaxes.return_value = 0
        repeat = HeldRepeat()
        with patch("pygame.key.get_pressed", return_value=defaultdict(bool)), \
             patch("pygame.display.get_init", return_value=True), \
             patch("pygame.time.get_ticks", side_effect=[0, 300, 350, 400, 460, 500, 600]):
            values = [[event.value for event in repeat.events([joystick])] for _ in range(5)]
            self.assertEqual(values, [[], [], [(0, -1)], [], [(0, -1)]])
            joystick.get_hat.return_value = (0, 0)
            self.assertEqual(repeat.events([joystick]), [])
            joystick.get_hat.return_value = (0, -1)
            self.assertEqual(repeat.events([joystick]), [])


class WakeInputTests(unittest.TestCase):
    def test_wake_sources_include_all_axes_and_small_movements(self):
        events = [
            pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN),
            pygame.event.Event(pygame.JOYBUTTONDOWN, button=0),
            pygame.event.Event(pygame.JOYAXISMOTION, instance_id=4, axis=3, value=0.8),
            pygame.event.Event(pygame.MOUSEMOTION, rel=(1, 0)),
            pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1),
            pygame.event.Event(pygame.FINGERDOWN, x=0.5, y=0.5),
        ]
        guard = WakeInputFilter(0.55)
        guard.arm(1000, [])
        self.assertTrue(all(guard.wakes(event, 5000) for event in events))

    def test_jitter_and_power_off_pointer_motion_do_not_wake(self):
        joystick = Mock()
        joystick.get_instance_id.return_value = 4
        joystick.get_numaxes.return_value = 3
        joystick.get_axis.side_effect = [0.05, -0.6, -1.0].__getitem__
        guard = WakeInputFilter(0.55)
        guard.arm(1000, [joystick])

        def axis(number, value):
            return pygame.event.Event(pygame.JOYAXISMOTION, instance_id=4, axis=number, value=value)

        motion = pygame.event.Event(pygame.MOUSEMOTION, rel=(3, 0))
        for event in (axis(0, 0.1), axis(1, -0.62), axis(2, -0.98), motion):
            self.assertFalse(guard.wakes(event, 1500), event)
        self.assertFalse(guard.wakes(pygame.event.Event(pygame.MOUSEMOTION, rel=(0, 0)), 5000))
        self.assertTrue(guard.wakes(motion, 3000))
        self.assertTrue(guard.wakes(axis(0, 0.9), 1500))
        self.assertTrue(guard.wakes(axis(2, 0.0), 1500))

    def test_wake_batch_and_held_inputs_are_consumed_until_release(self):
        guard = WakeInputFilter(0.55)
        key = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT)
        axis = pygame.event.Event(pygame.JOYAXISMOTION, instance_id=4, axis=0, value=0.9)
        quit_event = pygame.event.Event(pygame.QUIT)
        self.assertEqual(guard.consume_wake_events([key, axis, quit_event]), [quit_event])
        self.assertTrue(guard.blocks_direction)
        self.assertEqual(guard.filter([key, axis]), [])
        self.assertEqual(guard.filter([
            pygame.event.Event(pygame.KEYUP, key=pygame.K_RIGHT),
            pygame.event.Event(pygame.JOYAXISMOTION, instance_id=4, axis=0, value=0),
        ]), [])
        self.assertFalse(guard.blocks_direction)
        self.assertEqual(guard.filter([key]), [key])

    def test_button_release_and_disconnect_clear_wake_latches(self):
        guard = WakeInputFilter(0.55)
        button = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=4, button=0)
        hat = pygame.event.Event(pygame.JOYHATMOTION, instance_id=4, hat=0, value=(1, 0))
        guard.consume_wake_events([button, hat])
        self.assertEqual(guard.filter([button]), [])
        removed = pygame.event.Event(pygame.JOYDEVICEREMOVED, instance_id=4)
        self.assertEqual(guard.filter([removed]), [removed])
        self.assertFalse(guard.blocks_direction)
        self.assertEqual(guard.filter([button]), [button])

    def test_non_navigation_axis_does_not_block_menu_navigation(self):
        guard = WakeInputFilter(0.55)
        guard.consume_wake_events([
            pygame.event.Event(pygame.JOYAXISMOTION, instance_id=4, axis=3, value=1),
        ])
        self.assertFalse(guard.blocks_direction)

    def test_wake_click_and_touch_emulation_are_consumed_until_release(self):
        guard = WakeInputFilter(0.55)
        click = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1)
        up = pygame.event.Event(pygame.MOUSEBUTTONUP, button=1)
        guard.consume_wake_events([click])
        self.assertEqual(guard.filter([click, up]), [])
        self.assertEqual(guard.filter([click]), [click])

        guard.consume_wake_events([pygame.event.Event(pygame.FINGERDOWN, finger_id=7)])
        touch_click = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, touch=True)
        touch_up = pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, touch=True)
        self.assertEqual(guard.filter([touch_click, touch_up]), [])
        self.assertEqual(guard.filter([pygame.event.Event(pygame.FINGERUP, finger_id=7)]), [])
        self.assertEqual(guard.filter([click]), [click])


LAUNCHER_DRIVER = r"""
import glob, inspect, os, pygame, runpy, signal, sys
sys.path.insert(0, sys.argv[1])
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
from helpers import battery_monitor, display_power, warp_transition
battery_monitor.read_battery = lambda: None
warp_transition.play_warp = lambda *args, **kwargs: None
original_glob = glob.glob
glob.glob = lambda pattern, *args, **kwargs: ([] if pattern == "/sys/class/backlight/*"
                                                else original_glob(pattern, *args, **kwargs))
original = display_power.DisplayPower
class Power(original):
    def __init__(self): super().__init__(sys.argv[2])
    def _sway_power(self, enabled):
        with open(os.path.join(sys.argv[2], "commands"), "a") as out:
            out.write(("on" if enabled else "off") + "\n")
        return True
display_power.DisplayPower = Power
if sys.argv[3] == "sleep":
    from helpers import input_activity
    input_activity.can_wake = lambda: True
    def replaced(path, args):
        print("REPLACED", os.path.basename(args[1]), flush=True)
        os._exit(0)
    os.execv = replaced
state = {"step": 0}
original_events = pygame.event.get
def events():
    result = original_events()
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or not g.get("running") or g.get("startup_music_pending"):
        return result
    if sys.argv[3] == "sleep":
        g["sleep_idle_since"] = pygame.time.get_ticks() - g["IDLE_BLANK_MS"] - 100
        return []
    if state["step"] == 0:
        g["last_input_time"] = pygame.time.get_ticks() - g["IDLE_BLANK_MS"] - 100
        state["step"] = 1
    elif state["step"] == 1 and (g["is_blanked"] or state.get("jittered")):
        if sys.argv[3] == "quit":
            result.append(pygame.event.Event(pygame.QUIT))
            state["step"] = 3
            return result
        if sys.argv[3] != "wake":
            os.kill(os.getpid(), getattr(signal, sys.argv[3]))
        if sys.argv[3] == "wake" and not state.get("jittered"):
            result.append(pygame.event.Event(pygame.JOYAXISMOTION, instance_id=0, axis=2, value=0.1))
            result.append(pygame.event.Event(pygame.MOUSEMOTION, pos=(1, 1), rel=(1, 1), buttons=(0, 0, 0)))
            state["jittered"] = True
            return result
        assert g["is_blanked"], "jitter woke the display"
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
        state["step"] = 2
    elif state["step"] == 2:
        assert not g["is_blanked"] and g["modal_view"] is None
        assert (open(os.path.join(sys.argv[2], "panel", "brightness")).read() == "37")
        result.append(pygame.event.Event(pygame.QUIT))
        state["step"] = 3
    return result
pygame.event.get = events
runpy.run_path(os.path.join(sys.argv[1], "src", "launcher.py"), run_name="__main__")
"""


class LauncherDisplayPowerTests(unittest.TestCase):
    def test_timeout_wake_and_signal_cleanup(self):
        for mode in ("wake", "quit", "SIGTERM", "SIGINT", "sleep"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "launcher"
                (root / "src").mkdir(parents=True)
                shutil.copyfile(ROOT / "src/launcher.py", root / "src/launcher.py")
                shutil.copytree(ROOT / "helpers", root / "helpers",
                                ignore=shutil.ignore_patterns("__pycache__"))
                hardware = Path(directory) / "hardware"
                hardware.mkdir()
                panel = hardware / "panel"
                panel.mkdir()
                brightness = panel / "brightness"
                brightness.write_text("37")
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
                result = subprocess.run(
                    [sys.executable, "-B", "-c", LAUNCHER_DRIVER, str(root), str(hardware), mode],
                    cwd=root, env=env, capture_output=True, text=True, timeout=25,
                )
                self.assertEqual(result.returncode, 0 if mode in ("wake", "quit", "sleep")
                                 else 128 + getattr(signal, mode),
                                 result.stdout + result.stderr)
                if mode == "sleep":
                    # The launcher closed down and handed over to the waiter.
                    self.assertIn("REPLACED deep_sleep.py", result.stdout, result.stderr)
                    continue
                self.assertEqual(brightness.read_text(), "37")
                self.assertEqual((hardware / "commands").read_text().splitlines(), ["off", "on"])
