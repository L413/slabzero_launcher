import json
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave


ROOT = Path(__file__).resolve().parents[1]

DRIVER = r"""
import json
import os
import platform
import pygame
import runpy
import subprocess
import sys

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
os.environ["SLABZERO_DESKTOP"] = "1"
platform.system = lambda: "Windows"
sys.path.insert(0, sys.argv[1])
state = {"seen": set(), "frame": 0, "step": 0, "pads": [], "sounds": [], "key": None, "warps": 0,
         "rates": set(), "measuring": False, "renders": 0, "flips": 0, "idle_at": None,
         "opened": 0, "terminated": 0, "killed": 0, "waits": [], "menu_error": None}
import time
begun = time.monotonic()
original_clock = pygame.time.Clock
class Clock:
    def __init__(self): self.clock = original_clock()
    def tick(self, rate=0):
        state["rates"].add(rate)
        if rate == 5 and state["idle_at"] is None:
            state["idle_at"] = pygame.time.get_ticks()
        return self.clock.tick(rate)
    def __getattr__(self, name): return getattr(self.clock, name)
pygame.time.Clock = Clock
original_flip = pygame.display.flip
def flip():
    if state["measuring"]: state["flips"] += 1
    return original_flip()
pygame.display.flip = flip
from helpers import menu_sounds, warp_transition
original_warp = warp_transition.play_warp
def record_warp(*args, **kwargs):
    state["warps"] += 1
    original_warp(*args, **kwargs)
warp_transition.play_warp = record_warp
class Sounds:
    def play(self, name): state["sounds"].append(name)
    def exit(self): state["sounds"].append("exit")
menu_sounds.MenuSounds = Sounds
if sys.argv[3] == "sounds":
    class Keys:
        def __getitem__(self, key): return key == state["key"]
    pygame.key.get_pressed = Keys

class Pad:
    def __init__(self, instance_id, name, x, y):
        self.instance_id, self.name, self.axes = instance_id, name, (x, y)
        self.opened = False
    def init(self):
        self.opened = True
        state["opened"] += 1
    def get_instance_id(self): return self.instance_id
    def get_name(self): return self.name
    def get_numaxes(self): return 2
    def get_axis(self, index): return self.axes[index]
    def get_numbuttons(self): return 0

pygame.joystick.get_count = lambda: len(state["pads"])
pygame.joystick.Joystick = lambda index: state["pads"][index]
if sys.argv[3] in ("web-pad", "web-shutdown", "web-hat"):
    state["pads"].append(Pad(1, "Built-in", 0, 0))
font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        state["seen"].add(text)
        if state["measuring"]: state["renders"] += 1
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name):
        return getattr(self.font, name)
pygame.font.Font = RecordingFont

class FakeProcess:
    def poll(self): return None
    def terminate(self): state["terminated"] += 1
    def kill(self): state["killed"] += 1
    def wait(self, timeout=None):
        state["waits"].append(timeout)
        if sys.argv[3] == "web-shutdown" and not state["killed"]:
            raise subprocess.TimeoutExpired("web-server", timeout)
        return 0
subprocess.Popen = lambda *args, **kwargs: FakeProcess()
if sys.argv[3] == "web-error":
    from helpers.aero_theme import AeroBackground
    def fail_draw(*args):
        raise RuntimeError("Injected menu draw failure")
    AeroBackground.draw = fail_draw
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    if "file_manager" in sys.argv[2] or "web_manager" in sys.argv[2]:
        assert not pygame.mouse.get_visible()
    state["frame"] += 1
    state["key"] = None
    if sys.argv[3].startswith("web-"):
        mode = sys.argv[3]
        if mode == "web-hotplug" and state["frame"] == 1:
            state["pads"].append(Pad(1, "Hot-plugged", 0, 0))
            result.append(pygame.event.Event(pygame.JOYDEVICEADDED, device_index=0))
        elif state["frame"] >= 2:
            if mode in ("web-pad", "web-hotplug", "web-shutdown") and state["pads"][0].opened:
                result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, button=1, instance_id=1))
            elif mode == "web-hat":
                result.append(pygame.event.Event(pygame.JOYHATMOTION, hat=0, value=(1, 0), instance_id=1))
            elif mode == "web-touch":
                result.append(pygame.event.Event(pygame.FINGERDOWN, touch_id=1, finger_id=1, x=0.5, y=0.5))
    elif sys.argv[3] == "idle":
        if not state["measuring"] and time.monotonic() - begun >= 6:
            state["measuring"] = True
            state["start"] = time.monotonic()
            state["cpu_start"] = time.process_time()
        elif state["measuring"] and time.monotonic() - state["start"] >= 2:
            state["cpu"] = 100 * (time.process_time() - state["cpu_start"]) / (
                time.monotonic() - state["start"])
            result.append(pygame.event.Event(pygame.QUIT))
    elif sys.argv[3] == "sounds":
        if state["frame"] < 3:
            return result
        keys = (pygame.K_DOWN, pygame.K_RETURN, pygame.K_ESCAPE)
        if state["step"] < len(keys):
            state["key"] = keys[state["step"]]
            result.append(pygame.event.Event(pygame.KEYDOWN, key=state["key"]))
        else:
            result.append(pygame.event.Event(pygame.QUIT))
        state["step"] += 1
    elif sys.argv[3] == "hotplug":
        step = state["step"]
        if step == 0 and "No Gamepad Detected" in state["seen"]:
            state["pads"].append(Pad(1, "Built-in", 0, 0))
            result.append(pygame.event.Event(pygame.JOYDEVICEADDED, device_index=0))
        elif step == 1 and "Controller 1/1: Built-in" in state["seen"]:
            state["pads"].append(Pad(2, "USB Controller", 0.75, -0.25))
            result.append(pygame.event.Event(pygame.JOYDEVICEADDED, device_index=1))
        elif step == 2 and "Controller 2/2: USB Controller" in state["seen"]:
            result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, button=4))
        elif step == 3 and "Controller 1/2: Built-in" in state["seen"]:
            state["pads"].pop(0)
            result.append(pygame.event.Event(pygame.JOYDEVICEREMOVED, instance_id=1))
        elif step == 4 and "Controller 1/1: USB Controller" in state["seen"]:
            result.append(pygame.event.Event(pygame.QUIT))
        else:
            return result
        state["step"] += 1
    elif state["frame"] > 4:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], sys.argv[2]), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
except RuntimeError as exc:
    if sys.argv[3] != "web-error":
        raise
    state["menu_error"] = str(exc)
print("RESULT:" + json.dumps({"seen": sorted(state["seen"]), "step": state["step"],
                              "sounds": state["sounds"], "warps": state["warps"],
                              "rates": sorted(state["rates"]), "renders": state["renders"],
                              "flips": state["flips"], "idle_at": state["idle_at"],
                              "cpu": state.get("cpu"), "opened": state["opened"],
                              "terminated": state["terminated"], "killed": state["killed"],
                              "waits": state["waits"], "menu_error": state["menu_error"],
                              "frame": state["frame"]}))
"""

MANAGER_DRIVER = r"""
import json
import os
import pygame
import runpy
import sys

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])
from helpers import storage_stats
state = {"seen": set(), "step": 0, "key": None, "scans": 0}
original_scan = storage_stats.scan_storage
def scan(sources):
    state["scans"] += 1
    return original_scan(sources)
storage_stats.scan_storage = scan
font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        state["seen"].add(text)
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name):
        return getattr(self.font, name)
pygame.font.Font = RecordingFont
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    state["key"] = None
    step = state["step"]
    if step == 0 and "SLAB FILE MANAGER" in state["seen"]:
        result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, button=3))
    elif step == 1 and "Example  ·  Games" in state["seen"]:
        state["key"] = pygame.K_x
    elif step == 2:
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
    elif step == 3 and state["scans"] >= 2:
        state["key"] = pygame.K_x
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    elif step == 4:
        state["key"] = pygame.K_x
    elif step == 5:
        pass
    elif step == 6:
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
    elif step == 7:
        state["key"] = pygame.K_DOWN
    elif step == 8:
        state["key"] = pygame.K_x
    elif step == 9:
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    elif step == 10:
        result.append(pygame.event.Event(pygame.QUIT))
    else:
        return result
    state["step"] += 1
    return result
pygame.event.get = events
class PressedKeys:
    def __getitem__(self, key):
        return key == state["key"]
pygame.key.get_pressed = PressedKeys
try:
    runpy.run_path(os.path.join(sys.argv[1], "content", "System", "file_manager", "run.py"),
                   run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps({"seen": sorted(state["seen"]), "scans": state["scans"],
                              "step": state["step"]}))
"""


class SystemAppScreenTests(unittest.TestCase):
    def test_web_manager_exits_with_existing_and_hotplugged_controllers(self):
        for mode in ("web-pad", "web-hotplug"):
            with self.subTest(mode=mode):
                result = self.run_app(Path("content/System/web_manager/run.py"), mode)
                self.assertGreaterEqual(result["opened"], 1, result)
                self.assertEqual(result["frame"], 2, result)
                self.assertEqual(result["terminated"], 1, result)

    def test_web_manager_exits_with_dpad_or_touch(self):
        for mode in ("web-hat", "web-touch"):
            with self.subTest(mode=mode):
                result = self.run_app(Path("content/System/web_manager/run.py"), mode)
                self.assertEqual(result["frame"], 2, result)
                self.assertEqual(result["terminated"], 1, result)

    def test_web_manager_bounds_shutdown_and_cleans_up_after_menu_failure(self):
        for mode in ("web-shutdown", "web-error"):
            with self.subTest(mode=mode):
                result = self.run_app(Path("content/System/web_manager/run.py"), mode)
                self.assertEqual(result["terminated"], 1, result)
                self.assertIn("exit", result["sounds"], result)
                if mode == "web-shutdown":
                    self.assertEqual(result["killed"], 1, result)
                    self.assertEqual(result["waits"], [1, 1], result)
                else:
                    self.assertEqual(result["menu_error"], "Injected menu draw failure", result)

    def test_five_second_idle_boundary_and_input_noise(self):
        import pygame
        from helpers.frame_pacing import MenuFramePacer, activity_frame_rate
        settings = {"idle_fps": 7, "launcher_fps": 37, "deadzone": 0.55}
        self.assertEqual(activity_frame_rate(settings, 100, 5099), 37)
        self.assertEqual(activity_frame_rate(settings, 100, 5100), 7)
        self.assertEqual(activity_frame_rate(settings, 100, 5100, animating=True), 37)
        with patch("pygame.time.get_ticks", return_value=100):
            pacer = MenuFramePacer(settings)
        with patch("pygame.time.get_ticks", return_value=5100):
            noise = [pygame.event.Event(pygame.JOYAXISMOTION, axis=0, value=0.03),
                     pygame.event.Event(pygame.MOUSEMOTION, pos=(0, 0)),
                     pygame.event.Event(pygame.JOYHATMOTION, value=(0, 0))]
            self.assertEqual(pacer.rate(noise), 7)
            self.assertEqual(pacer.rate([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT)]), 37)
        with patch("pygame.time.get_ticks", return_value=10100):
            self.assertEqual(pacer.rate(), 7)
            self.assertEqual(pacer.rate(active=True), 37)

    def test_bundled_menus_idle_at_five_fps_without_repeated_font_rendering(self):
        for folder, filename in (("file_manager", "run.py"), ("web_manager", "run.py"),
                                 ("gallery", "app.py")):
            with self.subTest(app=folder):
                result = self.run_app(Path("content") / "System" / folder / filename, "idle")
                self.assertEqual(result["rates"], [5, 30], result)
                self.assertGreaterEqual(result["idle_at"], 5000, result)
                self.assertLess(result["idle_at"], 5500, result)
                self.assertLessEqual(result["flips"], 14, result)
                self.assertEqual(result["renders"], 0, result)

    def test_wifi_handover_is_staged_and_rejects_missing_credentials(self):
        spec = importlib.util.spec_from_file_location(
            "wifi_handover", ROOT / "scripts/configure-wifi-networkmanager.py")
        handover = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(handover)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            netplan = root / "etc/netplan"
            netplan.mkdir(parents=True)
            generator = root / "usr/libexec/netplan/generate"
            generator.parent.mkdir(parents=True)
            generator.touch()
            original = b"network:\n  version: 2\n"
            config = netplan / "50-cloud-init.yaml"
            config.write_bytes(original)
            calls = []
            def command(args):
                calls.append(args)
                if args[0] == "netplan":
                    staging = Path(args[args.index("--root-dir") + 1])
                    if args[1] == "get":
                        if args[-1].endswith("access-points"):
                            return "Example: {}"
                        if args[-1].endswith("renderer"):
                            return "NetworkManager"
                        return "null"
                return ""
            with patch.object(handover, "command", side_effect=command):
                backup = handover.prepare_handover(root)
            self.assertEqual((backup / "etc/netplan/50-cloud-init.yaml").read_bytes(), original)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
            self.assertEqual(config.read_bytes(), original)
            override = netplan / "99-slabzero-wifi.yaml"
            self.assertEqual(override.stat().st_mode & 0o777, 0o600)
            self.assertIn(b"NetworkManager", override.read_bytes())
            self.assertEqual(calls[-1], ["systemctl", "enable", "NetworkManager.service"])
            self.assertTrue(all("--root-dir" in call for call in calls[:-1]))
            prepared = config.read_bytes()
            with patch.object(handover, "command", return_value="null"):
                with self.assertRaisesRegex(RuntimeError, "no Wi-Fi credentials"):
                    handover.prepare_handover(root)
            self.assertEqual(config.read_bytes(), prepared)
            def invalid_staging(args):
                if args[0] == str(generator):
                    raise RuntimeError("Invalid staged config")
                return command(args)
            with patch.object(handover, "command", side_effect=invalid_staging):
                with self.assertRaisesRegex(RuntimeError, "Invalid staged config"):
                    handover.prepare_handover(root)
            self.assertEqual(config.read_bytes(), prepared)

    def test_launcher_started_system_apps_warp_in_once(self):
        with patch.dict(os.environ, {"SLABZERO_LAUNCHER_PARENT": "1"}):
            for folder in ("file_manager", "web_manager"):
                with self.subTest(app=folder):
                    result = self.run_app(Path("content") / "System" / folder / "run.py")
                    self.assertEqual(result["warps"], 1)

    def test_exit_sound_is_silent_when_returning_to_launcher(self):
        from helpers.menu_sounds import MenuSounds
        sounds = MenuSounds.__new__(MenuSounds)
        sounds.back = Mock()
        sounds.back.get_length.return_value = 0.1
        with patch.dict(os.environ, {"SLABZERO_LAUNCHER_PARENT": "1"}), \
             patch("pygame.time.wait") as wait:
            sounds.exit()
            sounds.back.play.assert_not_called()
            wait.assert_not_called()
        with patch.dict(os.environ, {"SLABZERO_LAUNCHER_PARENT": "0"}), \
             patch("pygame.time.wait") as wait:
            sounds.exit()
            sounds.back.play.assert_called_once_with()
            wait.assert_called_once_with(100)

    def test_audio_resolution_order_and_balanced_defaults(self):
        from helpers.menu_sounds import DEFAULT_VOLUMES, load_sfx, load_sfx_volumes, sound_paths
        names = ("move", "select", "minor_select", "minor_back", "resume", "screenshot",
                 "startup", "superstartup", "shutdown", "bgm")
        for scope in ("launcher", "system_apps"):
            volumes = load_sfx_volumes(scope)
            self.assertTrue(all(name in volumes and name in DEFAULT_VOLUMES[scope] for name in names))
            self.assertLess(volumes["move"], min(volumes[name] for name in
                                                ("select", "minor_select", "minor_back", "resume", "screenshot")))
        with tempfile.TemporaryDirectory() as directory:
            for ext in (".wav", ".mp3", ".ogg"):
                (Path(directory) / ("startup" + ext)).touch()
            with patch("helpers.menu_sounds.SFX_DIR", directory), \
                 patch("pygame.mixer.get_init", return_value=(44100, -16, 2)), \
                 patch("pygame.mixer.Sound") as sound:
                self.assertEqual([Path(path).suffix for path in sound_paths("startup")],
                                 [".wav", ".mp3", ".ogg"])
                load_sfx("startup", 0.7)
                self.assertTrue(sound.call_args.args[0].endswith("startup.wav"))
                (Path(directory) / "startup.wav").unlink()
                load_sfx("startup", 0.7)
                self.assertTrue(sound.call_args.args[0].endswith("startup.mp3"))
                (Path(directory) / "startup.mp3").unlink()
                load_sfx("startup", 0.7)
                self.assertTrue(sound.call_args.args[0].endswith("startup.ogg"))

    def test_minor_wav_and_mp3_files_load_and_play(self):
        script = """
import os
import sys
import json
import pygame
from helpers import menu_sounds
pygame.mixer.init()
menu_sounds.SFX_DIR = sys.argv[1]
menu_sounds.AUDIO_CONFIG = os.path.join(sys.argv[1], "audio_mixer.json")
sounds = menu_sounds.MenuSounds()
assert sounds.move and sounds.minor_select and sounds.back
assert abs(sounds.move.get_volume() - 0.22) < 0.01
assert abs(sounds.minor_select.get_volume() - 0.78) < 0.01
assert abs(sounds.back.get_volume() - 0.91) < 0.01
sounds.play("minor_select")
assert pygame.mixer.get_busy()
sounds.play("back")
sounds.exit()
with open(menu_sounds.AUDIO_CONFIG, "w") as config:
    json.dump({"system_apps": {"minor_select": 0}}, config)
assert menu_sounds.MenuSounds().minor_select.get_volume() == 0
pygame.mixer.quit()
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            (Path(temp_dir) / "audio_mixer.json").write_text(json.dumps({
                "system_apps": {"move": 0.22, "minor_select": 0.78, "minor_back": 0.91}
            }))
            with wave.open(str(Path(temp_dir) / "minor_select.wav"), "wb") as sound:
                sound.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
                sound.writeframes(b"\0\0" * 4410)
            shutil.copyfile(ROOT / "assets" / "sfx" / "move.wav", Path(temp_dir) / "minor_back.mp3")
            shutil.copyfile(ROOT / "assets" / "sfx" / "move.wav", Path(temp_dir) / "move.mp3")
            env = dict(os.environ, SDL_AUDIODRIVER="dummy", PYGAME_HIDE_SUPPORT_PROMPT="1")
            result = subprocess.run([sys.executable, "-B", "-c", script, temp_dir], cwd=ROOT, env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_minor_sounds_use_optional_files_and_fall_back_to_existing_sounds(self):
        from helpers.menu_sounds import MenuSounds
        effects = {name: object() for name in ("move", "select", "back", "minor_select", "minor_back")}
        with patch("pygame.mixer.get_init", return_value=(44100, -16, 2)), \
             patch("helpers.menu_sounds.load_sfx", side_effect=lambda name, volume: effects.get(name)):
            sounds = MenuSounds()
        self.assertIs(sounds.select, effects["select"])
        self.assertIs(sounds.minor_select, effects["minor_select"])
        self.assertIs(sounds.back, effects["minor_back"])

        del effects["minor_select"], effects["minor_back"]
        with patch("pygame.mixer.get_init", return_value=(44100, -16, 2)), \
             patch("helpers.menu_sounds.load_sfx", side_effect=lambda name, volume: effects.get(name)):
            sounds = MenuSounds()
        self.assertIs(sounds.minor_select, effects["select"])
        self.assertIs(sounds.back, effects["back"])

    def test_audio_mixer_config_validation_and_missing_file(self):
        from helpers.menu_sounds import DEFAULT_VOLUMES, load_sfx_volumes
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "audio_mixer.json"
            config.write_text(json.dumps({
                "launcher": {
                    "startup": 0, "shutdown": 1, "move": -0.1,
                    "minor_back": True, "capture": "loud", "unknown": 0.5,
                },
                "system_apps": {"move": 0.14},
                "unknown_section": {},
            }))
            with patch("helpers.menu_sounds.AUDIO_CONFIG", str(config)), \
                 patch("sys.stderr", new_callable=io.StringIO) as stderr:
                launcher = load_sfx_volumes("launcher")
                system = load_sfx_volumes("system_apps")
            self.assertEqual((launcher["startup"], launcher["shutdown"], system["move"]), (0, 1, 0.14))
            self.assertEqual(system["bgm"], DEFAULT_VOLUMES["system_apps"]["bgm"])
            self.assertEqual(system["superstartup"], DEFAULT_VOLUMES["system_apps"]["superstartup"])
            for name in ("move", "minor_back", "capture"):
                self.assertEqual(launcher[name], DEFAULT_VOLUMES["launcher"][name])
                self.assertIn(f"launcher.{name}", stderr.getvalue())
            self.assertIn("launcher.unknown", stderr.getvalue())
            self.assertIn("unknown_section", stderr.getvalue())
            with patch("helpers.menu_sounds.AUDIO_CONFIG", str(config) + ".missing"), \
                 patch("sys.stderr", new_callable=io.StringIO) as stderr:
                self.assertEqual(load_sfx_volumes("launcher"), DEFAULT_VOLUMES["launcher"])
            self.assertIn("Cannot read audio mixer config", stderr.getvalue())

    def test_existing_sound_assets_play_with_dummy_audio(self):
        script = """
import pygame
from helpers.menu_sounds import MenuSounds
pygame.mixer.init()
sounds = MenuSounds()
assert sounds.move and sounds.select and sounds.back
sounds.play("move")
assert pygame.mixer.get_busy()
sounds.play("select")
sounds.exit()
pygame.mixer.quit()
"""
        env = dict(os.environ, SDL_AUDIODRIVER="dummy", PYGAME_HIDE_SUPPORT_PROMPT="1")
        result = subprocess.run([sys.executable, "-B", "-c", script], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_system_sounds_report_unavailable_audio_and_continue(self):
        import pygame
        from helpers.menu_sounds import MenuSounds
        with patch("pygame.mixer.get_init", return_value=None), \
             patch("pygame.mixer.init", side_effect=pygame.error("no audio")), \
             patch("sys.stderr", new_callable=io.StringIO) as stderr:
            sounds = MenuSounds()
            sounds.play("move")
            sounds.exit()
        self.assertIn("Audio unavailable", stderr.getvalue())

    def run_app(self, app_path, mode="smoke"):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / app_path
            app.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / app_path, app)
            result = subprocess.run(
                [sys.executable, "-B", "-c", DRIVER, str(root), str(app_path), mode],
                cwd=root, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            lines = [line for line in result.stdout.splitlines() if line.startswith("RESULT:")]
            self.assertEqual(len(lines), 1, result.stdout + result.stderr)
            return json.loads(lines[0][len("RESULT:"):])

    def test_controller_hotplug_selection_and_disconnect(self):
        result = self.run_app(Path("content") / "System" / "gamepad_tester" / "app.py", "hotplug")
        self.assertEqual(result["step"], 5)
        self.assertIn("X: 0.750   Y: -0.250", result["seen"])
        self.assertIn("Controller 1/2: Built-in", result["seen"])
        self.assertIn("Controller 1/1: USB Controller", result["seen"])

    def test_system_screens_render(self):
        apps = (
            ("display_config", "app.py", "Display & Power"),
            ("wifi_setup", "app.py", "Network Settings"),
            ("file_manager", "run.py", "SLAB FILE MANAGER"),
            ("web_manager", "run.py", "Wireless Content Manager"),
        )
        for folder, filename, title in apps:
            with self.subTest(app=folder):
                result = self.run_app(Path("content") / "System" / folder / filename)
                self.assertIn(title, result["seen"])

    def test_file_and_web_managers_hide_the_cursor(self):
        for folder in ("file_manager", "web_manager"):
            with self.subTest(app=folder):
                self.run_app(Path("content") / "System" / folder / "run.py")

    def test_system_screens_play_menu_sounds(self):
        apps = (
            ("display_config", "app.py", ("move", "exit")),
            ("wifi_setup", "app.py", ("move", "minor_select", "back", "exit")),
            ("file_manager", "run.py", ("move", "minor_select", "back", "exit")),
            ("gamepad_tester", "app.py", ("move", "exit")),
            ("web_manager", "run.py", ("exit",)),
        )
        for folder, filename, expected in apps:
            with self.subTest(app=folder):
                result = self.run_app(Path("content") / "System" / folder / filename, "sounds")
                for sound in expected:
                    self.assertIn(sound, result["sounds"])

    def test_file_manager_storage_view_refresh_and_return(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            manager = root / "content" / "System" / "file_manager"
            manager.mkdir(parents=True)
            shutil.copyfile(ROOT / "content" / "System" / "file_manager" / "run.py", manager / "run.py")
            game = root / "content" / "Games" / "example"
            game.mkdir(parents=True)
            (game / "app.json").write_text(json.dumps({"name": "Example"}))
            payload = game / "save.sav"
            payload.write_bytes(b"test save")
            result = subprocess.run(
                [sys.executable, "-B", "-c", MANAGER_DRIVER, str(root)],
                cwd=root, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
            observed = json.loads(line[len("RESULT:"):])
            self.assertEqual(observed["step"], 11)
            self.assertGreaterEqual(observed["scans"], 2)
            self.assertIn("Storage Overview", observed["seen"])
            self.assertIn("Example  ·  Games", observed["seen"])
            self.assertIn("Confirm Permanent Deletion", observed["seen"])
            self.assertFalse(any(text.startswith("PROTECTED:") for text in observed["seen"]))
            self.assertTrue(payload.exists())


if __name__ == "__main__":
    unittest.main()
