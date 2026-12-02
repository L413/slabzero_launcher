import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]

DRIVER = r"""
import json
import os
import runpy
import sys
import pygame
from helpers import controller_support

os.environ["SLABZERO_DESKTOP"] = "1"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])

state = {"seen": set(), "fps": False, "key": None, "index": 0,
         "transition": None, "injected": set(), "hotplug": set(), "menu_labels": set()}
steps = [pygame.K_DOWN, None]
for _ in range(int(sys.argv[2])):
    steps.extend((pygame.K_RIGHT, None))
steps.extend((pygame.K_RETURN, None, pygame.K_RETURN))

font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        if len(args) > 1 and args[1] == (13, 57, 78):
            state["menu_labels"].add(text)
        if text.endswith(" FPS"):
            state["fps"] = True
            state["seen"].add(text)
        if text in ("Starting up", "Shutting down", "Restart requested", "Closing the launcher"):
            state["seen"].add(text)
        if text in ("Starting up", "Shutting down", "Restart requested"):
            state["transition"] = text
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name):
        return getattr(self.font, name)
pygame.font.Font = RecordingFont

original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    state["key"] = None
    transition = state["transition"]
    if transition is not None and transition not in state["injected"]:
        result.append(pygame.event.Event(pygame.JOYDEVICEREMOVED, instance_id=999))
        state["injected"].add(transition)
    if state["fps"] and state["index"] < len(steps):
        key = steps[state["index"]]
        state["index"] += 1
        if key is not None:
            result.append(pygame.event.Event(pygame.KEYDOWN, key=key))
            state["key"] = key
    return result
pygame.event.get = events

original_refresh = controller_support.refresh_joysticks
def refresh(joysticks, events=()):
    if any(event.type == pygame.JOYDEVICEREMOVED for event in events):
        state["hotplug"].add(state["transition"])
    return original_refresh(joysticks, events)
controller_support.refresh_joysticks = refresh

class PressedKeys:
    def __getitem__(self, key):
        return key == state["key"]
pygame.key.get_pressed = PressedKeys

try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps({"seen": sorted(state["seen"]),
                              "hotplug": sorted(state["hotplug"]),
                              "menu_labels": sorted(state["menu_labels"])}))
"""

SYSTEM_MENU_DRIVER = r"""
import json
import os
import pygame
import runpy
import sys

os.environ["SLABZERO_DESKTOP"] = "1"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])
state = {"ready": False, "opened": False, "label": None}
font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        if text.endswith(" FPS"):
            state["ready"] = True
        if len(args) > 1 and args[1] == (13, 57, 78):
            state["label"] = text
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name):
        return getattr(self.font, name)
pygame.font.Font = RecordingFont
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    if state["ready"] and not state["opened"]:
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
        state["opened"] = True
    elif state["label"] is not None:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps(state["label"]))
"""

MODAL_DRIVER = r"""
import json
import os
import runpy
import subprocess
import sys
import pygame

os.environ["SLABZERO_DESKTOP"] = "1"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])
state = {"seen": set(), "step": 0, "launches": 0, "launch_time": None}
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

def fake_run(*args, **kwargs):
    state["launches"] += 1
    state["launch_time"] = pygame.time.get_ticks()
subprocess.run = fake_run
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    step = state["step"]
    if step == 0 and any(text.endswith(" FPS") for text in state["seen"]):
        pos = (266, 240)  # app icon
    elif step == 1 and "Select an action" in state["seen"]:
        pos = (400, 242)  # app info
    elif step == 2 and "AVG. SESSION" in state["seen"]:
        pos = (400, 336)  # back
    elif step == 3:
        pos = (400, 322)  # cancel
    elif step == 4:
        pos = (266, 240)  # reopen
    elif step == 5:
        pos = (400, 202)  # start
    else:
        pos = None
    if pos is not None:
        result.append(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos))
        state["step"] += 1
    if state["launch_time"] is not None and pygame.time.get_ticks() - state["launch_time"] > 800:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps({"seen": sorted(state["seen"]), "launches": state["launches"]}))
"""

FAVORITES_DRIVER = r"""
import json
import os
import runpy
import subprocess
import sys
import pygame

os.environ["SLABZERO_DESKTOP"] = "1"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])
state = {"seen": set(), "step": 0, "launch_time": None, "launches": 0}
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
def fake_run(*args, **kwargs):
    state["launches"] += 1
    state["launch_time"] = pygame.time.get_ticks()
subprocess.run = fake_run
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    step = state["step"]
    mode = sys.argv[2]
    label = "Add to Favorites" if mode == "add" else "Remove Favorite"
    if step == 0 and any(text.endswith(" FPS") for text in state["seen"]):
        pos = (266, 240)
    elif step == 1 and label in state["seen"]:
        pos = (400, 282)
    elif step == 2 and mode == "add" and "Added to Favorites" in state["seen"]:
        pos = (266, 240)
    elif step == 3 and mode == "add":
        pos = (400, 202)
    else:
        pos = None
    if pos is not None:
        result.append(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos))
        state["step"] += 1
    if mode == "remove" and "Removed from Favorites" in state["seen"]:
        result.append(pygame.event.Event(pygame.QUIT))
    if state["launch_time"] is not None and pygame.time.get_ticks() - state["launch_time"] > 800:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps({"seen": sorted(state["seen"]), "launches": state["launches"]}))
"""

RECENT_DRIVER = r"""
import json
import os
import runpy
import subprocess
import sys
import pygame

os.environ["SLABZERO_DESKTOP"] = "1"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])
state = {"fps": False, "step": 0, "key": None, "cwd": None, "launch_time": None}
font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        if text.endswith(" FPS"):
            state["fps"] = True
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name):
        return getattr(self.font, name)
pygame.font.Font = RecordingFont
def fake_run(*args, **kwargs):
    state["cwd"] = kwargs["cwd"]
    state["launch_time"] = pygame.time.get_ticks()
subprocess.run = fake_run
original_events = pygame.event.get
steps = [pygame.K_UP, None, pygame.K_RETURN, None, pygame.K_RETURN]
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    state["key"] = None
    if state["fps"] and state["step"] < len(steps):
        state["key"] = steps[state["step"]]
        state["step"] += 1
        if state["key"] is not None:
            result.append(pygame.event.Event(pygame.KEYDOWN, key=state["key"]))
    if state["launch_time"] is not None and pygame.time.get_ticks() - state["launch_time"] > 800:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
class PressedKeys:
    def __getitem__(self, key):
        return key == state["key"]
pygame.key.get_pressed = PressedKeys
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps({"cwd": state["cwd"]}))
"""

BATTERY_DRIVER = r"""
import glob
import json
import os
import runpy
import sys
import pygame

os.environ["SLABZERO_DESKTOP"] = "1"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])
from helpers import battery_monitor
state = {"reads": 0, "seen": [], "plugged": False}
def battery():
    state["reads"] += 1
    return {"percent": 15, "status": "Discharging",
            "runtime_seconds": 3600 if state["reads"] == 1 else None,
            "external_power": state["reads"] > 1}
battery_monitor.read_battery = battery
original_glob = glob.glob
def safe_glob(pattern, *args, **kwargs):
    if pattern.startswith(("/sys/class/backlight/", "/media/", "/mnt/")):
        return []
    return original_glob(pattern, *args, **kwargs)
glob.glob = safe_glob
sys.platform = "linux"
font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        if text.startswith("LOW BATTERY") or text == "Plugged in":
            state["seen"].append([state["reads"], text])
        if text == "Plugged in":
            state["plugged"] = True
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name):
        return getattr(self.font, name)
pygame.font.Font = RecordingFont
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    if state["plugged"]:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps(state["seen"]))
"""

LEGACY_STORAGE_DRIVER = r"""
import inspect
import json
import os
import pygame
import runpy
import sys

os.environ["SLABZERO_DESKTOP"] = "1"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])
state = {"ready": False, "items": []}
font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        if text.endswith(" FPS"):
            state["ready"] = True
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name):
        return getattr(self.font, name)
pygame.font.Font = RecordingFont
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    if state["ready"]:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
original_quit = pygame.quit
def quit_and_record():
    caller = inspect.currentframe().f_back
    state["items"] = [item["name"] for category in caller.f_globals["categories"]
                      for item in category["items"]]
    original_quit()
pygame.quit = quit_and_record
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps(state["items"]))
"""


class LauncherScreenTests(unittest.TestCase):
    def test_wsl_launch_with_and_without_audio(self):
        for audio_driver in ("dummy", "slabzero-invalid-driver"):
            with self.subTest(audio_driver=audio_driver), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
                shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
                app = root / "content" / "Games" / "example"
                app.mkdir(parents=True)
                (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
                driver = MODAL_DRIVER.replace(
                    'os.environ["SLABZERO_DESKTOP"] = "1"',
                    'os.environ.pop("SLABZERO_DESKTOP", None)\nos.environ["WSL_DISTRO_NAME"] = "Test"',
                ).replace(
                    'os.environ["SDL_AUDIODRIVER"] = "dummy"',
                    f'os.environ["SDL_AUDIODRIVER"] = "{audio_driver}"',
                ).replace('pygame.time.get_ticks() - state["launch_time"] > 800',
                          'pygame.time.get_ticks() - state["launch_time"] > 2000')
                result = subprocess.run(
                    [sys.executable, "-B", "-c", driver, str(root)],
                    cwd=root, capture_output=True, text=True, timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
                self.assertEqual(json.loads(line[len("RESULT:"):])["launches"], 1)
                if audio_driver == "dummy":
                    self.assertNotIn("Audio unavailable", result.stderr)
                else:
                    self.assertIn("Audio unavailable; continuing without sound:", result.stderr)

    def test_wsl_power_action_without_audio(self):
        driver = DRIVER.replace(
            'os.environ["SLABZERO_DESKTOP"] = "1"',
            'os.environ.pop("SLABZERO_DESKTOP", None)\nos.environ["WSL_DISTRO_NAME"] = "Test"',
        ).replace(
            'os.environ["SDL_AUDIODRIVER"] = "dummy"',
            'os.environ["SDL_AUDIODRIVER"] = "slabzero-invalid-driver"',
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", driver, str(ROOT), "5"],
            cwd=ROOT, capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
        self.assertIn("Shutting down", json.loads(line[len("RESULT:"):])["seen"])
        self.assertIn("Audio unavailable; continuing without sound:", result.stderr)

    def test_system_menu_action_labels(self):
        for name, command, expected in (
            ("File Manager", "python run.py", "Open"),
            ("shutdown", "", "Shut Down"),
            ("reboot", "", "Restart"),
            ("exit", "", "Exit"),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
                shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
                app = root / "content" / "System" / "example"
                app.mkdir(parents=True)
                (app / "app.json").write_text(json.dumps({"name": name, "exec": command}))
                result = subprocess.run(
                    [sys.executable, "-B", "-c", SYSTEM_MENU_DRIVER, str(root)],
                    cwd=root, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
                self.assertEqual(json.loads(line[len("RESULT:"):]), expected)

    def test_startup_fps_and_power_screens(self):
        for right_presses, expected, label in ((5, "Shutting down", "Shut Down"),
                                              (6, "Restart requested", "Restart")):
            with self.subTest(screen=expected):
                result = subprocess.run(
                    [sys.executable, "-B", "-c", DRIVER, str(ROOT), str(right_presses)],
                    cwd=ROOT, capture_output=True, text=True, timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                lines = [line for line in result.stdout.splitlines() if line.startswith("RESULT:")]
                self.assertEqual(len(lines), 1, result.stdout + result.stderr)
                observed = json.loads(lines[0][len("RESULT:"):])
                seen = observed["seen"]
                self.assertIn("Starting up", seen)
                self.assertIn(expected, seen)
                self.assertIn(label, observed["menu_labels"])
                self.assertNotIn("Start", observed["menu_labels"])
                self.assertIn("Closing the launcher", seen)
                self.assertTrue(any(text.endswith(" FPS") and text[:-4].isdigit() for text in seen), seen)
                self.assertEqual(observed["hotplug"], sorted(["Starting up", expected]))

    def test_mouse_app_menu_info_cancel_and_start(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / "content" / "Games" / "example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({
                "name": "Example", "author": "Maker", "exec": "example"
            }))
            (app / "stats.json").write_text(json.dumps({
                "total_time_seconds": 7200, "launches": 4
            }))
            result = subprocess.run(
                [sys.executable, "-B", "-c", MODAL_DRIVER, str(root)],
                cwd=root, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            lines = [line for line in result.stdout.splitlines() if line.startswith("RESULT:")]
            self.assertEqual(len(lines), 1, result.stdout + result.stderr)
            observed = json.loads(lines[0][len("RESULT:"):])
            self.assertEqual(observed["launches"], 1)
            for label in ("Start", "App Info", "Cancel", "PLAYTIME", "2h 0m",
                          "RUNS", "4", "AVG. SESSION", "30m", "Category: Games", "Maker"):
                self.assertIn(label, observed["seen"])
            self.assertFalse(any(text.startswith("Played:") for text in observed["seen"]))
            stats = json.loads((app / "stats.json").read_text())
            self.assertEqual(stats["launches"], 5)

    def test_favorites_and_recent_persist_across_restart(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / "content" / "Games" / "example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            for mode in ("add", "remove"):
                with self.subTest(mode=mode):
                    result = subprocess.run(
                        [sys.executable, "-B", "-c", FAVORITES_DRIVER, str(root), mode],
                        cwd=root, capture_output=True, text=True, timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
                    observed = json.loads(line[len("RESULT:"):])
                    state = json.loads((root / "config" / "library_state.json").read_text())
                    key = os.path.normcase(os.path.abspath(app))
                    self.assertIn(key, state["recent"])
                    if mode == "add":
                        self.assertEqual(observed["launches"], 1)
                        self.assertIn(key, state["favorites"])
                        self.assertIn("Favorites", observed["seen"])
                        self.assertIn("Recent", observed["seen"])
                    else:
                        self.assertEqual(observed["launches"], 0)
                        self.assertNotIn(key, state["favorites"])
                        self.assertIn("Remove Favorite", observed["seen"])

    def test_recent_row_starts_most_recent_available_app(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            games = []
            for name in ("Alpha", "Beta"):
                app = root / "content" / "Games" / name
                app.mkdir(parents=True)
                (app / "app.json").write_text(json.dumps({"name": name, "exec": "example"}))
                games.append(os.path.normcase(os.path.abspath(app)))
            (root / "config").mkdir()
            (root / "config" / "library_state.json").write_text(json.dumps({
                "favorites": [], "recent": {games[0]: 1, games[1]: 2, "unplugged": 3}
            }))
            result = subprocess.run(
                [sys.executable, "-B", "-c", RECENT_DRIVER, str(root)],
                cwd=root, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
            self.assertEqual(os.path.normcase(json.loads(line[len("RESULT:"):])["cwd"]), games[1])

    def test_existing_install_does_not_show_legacy_storage_manager(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            for category, folder, name in (
                ("System", "storage_manager", "Storage Manager"),
                ("System", "file_manager", "File Manager"),
                ("Games", "storage_manager", "Unrelated Game"),
            ):
                app = root / "content" / category / folder
                app.mkdir(parents=True)
                (app / "app.json").write_text(json.dumps({"name": name, "exec": "example"}))
            result = subprocess.run(
                [sys.executable, "-B", "-c", LEGACY_STORAGE_DRIVER, str(root)],
                cwd=root, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
            items = json.loads(line[len("RESULT:"):])
            self.assertIn("File Manager", items)
            self.assertIn("Unrelated Game", items)
            self.assertNotIn("Storage Manager", items)
            self.assertTrue((root / "content" / "System" / "storage_manager" / "app.json").exists())

    def test_low_battery_warning_clears_when_plugged_in(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            result = subprocess.run(
                [sys.executable, "-B", "-c", BATTERY_DRIVER, str(root)],
                cwd=root, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
            seen = json.loads(line[len("RESULT:"):])
            self.assertTrue(any(read == 1 and text.startswith("LOW BATTERY 15%") for read, text in seen))
            self.assertIn([2, "Plugged in"], seen)
            self.assertFalse(any(read >= 2 and text.startswith("LOW BATTERY") for read, text in seen))


if __name__ == "__main__":
    unittest.main()
