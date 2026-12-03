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
    def test_overlay_menu_button_requires_release_before_toggling_again(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import compositor, controller_support
compositor.sync_game_audio = lambda sessions, audible: None
controller_support._button_mapping = lambda joy: {6: 8, 7: 9}
controller_support._button_mapping.cache_clear = lambda: None
class Pad:
    def __init__(self, instance_id): self.instance_id = instance_id
    def init(self): pass
    def get_instance_id(self): return self.instance_id
    def get_numhats(self): return 0
    def get_numaxes(self): return 0
pads = [Pad(42), Pad(43)]
pygame.joystick.get_count = lambda: len(pads)
pygame.joystick.Joystick = lambda index: pads[index]
class Session:
    item = {"category": "Games"}
    class Process:
        def poll(self): return None
    process = Process()
state = {"done": False, "commands": [], "resumes": 0}
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or not frame.f_globals.get("running") or state["done"]:
        return result
    g = frame.f_globals
    g["compositor_games"]["game"] = Session()
    g["compositor_active"] = "game"
    g["compositor_view"] = "game"
    g["compositor_launcher_command"] = state["commands"].append
    g["sway_tree"] = lambda: {"id": 1, "pid": os.getpid(), "visible": True}
    def show_overlay():
        g["compositor_view"] = "overlay"
    def resume(key):
        assert key == "game"
        state["resumes"] += 1
        g["compositor_view"] = "game"
    g["compositor_show_overlay"] = show_overlay
    g["compositor_resume"] = resume
    def down(instance):
        return pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=instance, button=8)
    def up(instance):
        return pygame.event.Event(pygame.JOYBUTTONUP, instance_id=instance, button=8)
    focus = pygame.event.Event(pygame.WINDOWFOCUSGAINED)
    g["compositor_handle_events"]([down(42), down(42), focus, down(42), down(42)])
    assert state["commands"] == ["scratchpad show"] and g["compositor_view"] == "overlay"
    assert state["resumes"] == 0
    g["compositor_handle_events"]([up(42), down(42), down(42)])
    assert state["resumes"] == 1 and g["compositor_view"] == "game"
    assert state["commands"] == ["scratchpad show"]
    g["compositor_handle_events"]([down(43)])
    assert state["commands"] == ["scratchpad show", "scratchpad show"]
    g["compositor_handle_events"]([pygame.event.Event(pygame.JOYDEVICEREMOVED, instance_id=43), down(43)])
    assert len(state["commands"]) == 3
    g["compositor_games"].clear()
    g["compositor_view"] = "home"
    state["done"] = True
    result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["done"]
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            result = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(root)],
                cwd=root, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_arrow_keys_navigate_without_a_controller(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                  SLABZERO_COMPOSITOR=sys.argv[2], SLABZERO_DESKTOP="1")
sys.path.insert(0, sys.argv[1])
pygame.joystick.get_count = lambda: 0
class Keys:
    def __getitem__(self, key):
        return False
pygame.key.get_pressed = lambda: Keys()
state = {"step": 0, "frames": 0}
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or not frame.f_globals.get("running"):
        return result
    g = frame.f_globals
    assert not g["joysticks"]
    state["frames"] += 1
    if state["frames"] > 100:
        raise RuntimeError(f"Stalled at step {state['step']}")
    step = state["step"]
    if step == 0:
        assert g["cat_idx"] == 0 and g["item_indices"][0] == 0
        key = pygame.K_RIGHT
    elif step == 1:
        assert g["item_indices"][0] == 1
        key = pygame.K_RIGHT
    elif step == 2:
        assert g["item_indices"][0] == 2
        key = pygame.K_LEFT
    elif step == 3:
        assert g["item_indices"][0] == 1
        key = pygame.K_DOWN
    elif step == 4:
        assert g["cat_idx"] == 1
        key = pygame.K_UP
    elif step == 5:
        assert g["cat_idx"] == 0
        key = pygame.K_RETURN
    elif step == 6:
        assert g["modal_view"] == "menu" and g["modal_selection"] == 0
        key = pygame.K_DOWN
    elif step == 7:
        assert g["modal_selection"] == 1
        key = pygame.K_UP
    elif step == 8:
        assert g["modal_selection"] == 0
        key = pygame.K_ESCAPE
    elif step == 9:
        assert g["modal_view"] is None
        state["step"] += 1
        result.append(pygame.event.Event(pygame.QUIT))
        return result
    else:
        return result
    state["step"] += 1
    result.extend((pygame.event.Event(pygame.KEYDOWN, key=key),
                   pygame.event.Event(pygame.KEYUP, key=key)))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["step"] == 10
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            for category, names in (("Games", ("First", "Second", "Third")), ("System", ("Settings",))):
                for name in names:
                    app = root / "content" / category / name
                    app.mkdir(parents=True)
                    (app / "app.json").write_text(json.dumps({"name": name, "exec": "example"}))
            for compositor_mode in ("0", "1"):
                with self.subTest(compositor_mode=compositor_mode):
                    result = subprocess.run(
                        [sys.executable, "-B", "-c", driver, str(root), compositor_mode],
                        cwd=root, capture_output=True, text=True, timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_running_game_can_be_closed_from_launcher_without_closing_other_games(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import compositor
compositor.sync_game_audio = lambda sessions, audible: None
state = {"step": 0, "frames": 0, "close_calls": [], "keys": set()}
class Keys:
    def __getitem__(self, key):
        return key in state["keys"]
pygame.key.get_pressed = lambda: Keys()
class Session:
    def __init__(self, item):
        self.item = item
        self.process = self
        self.closing = False
        self.exited = False
    def poll(self):
        return 0 if self.exited else None
    def elapsed(self):
        return 1
    def close(self, force=False):
        state["close_calls"].append((self.item["name"], force))
        self.closing = True
        self.exited = force
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or not frame.f_globals.get("running"):
        return result
    g = frame.f_globals
    state["keys"].clear()
    state["frames"] += 1
    if state["frames"] > 150:
        raise RuntimeError(f"Stalled at step {state['step']}")
    item = g["categories"][g["cat_idx"]]["items"][g["item_indices"][g["cat_idx"]]]
    step = state["step"]
    event = None
    if step == 0 and g["icon_hitboxes"]:
        items = [app for category in g["categories"] for app in category["items"]]
        other = next(app for app in items if g["app_key"](app) != g["app_key"](item))
        assert g["menu_options"](item) == ("Start", "App Info", "Add to Favorites", "Cancel")
        for app in (item, other):
            g["compositor_games"][g["app_key"](app)] = Session(app)
        state["first"] = g["app_key"](item)
        state["other"] = g["app_key"](other)
        g["compositor_active"] = state["other"]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(266, 240))
    elif step == 1 and g["modal_view"] == "menu":
        assert g["menu_options"](item) == ("Resume", "Close Game", "App Info", "Add to Favorites", "Cancel")
        rects = g["menu_button_rects"](item)
        assert all(rects[i].bottom < rects[i + 1].top for i in range(len(rects) - 1))
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=rects[1].center)
    elif step == 2 and g["modal_confirm_close"]:
        assert not state["close_calls"]
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)
    elif step == 3 and g["modal_view"] is None:
        assert not g["modal_confirm_close"] and not state["close_calls"]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(266, 240))
    elif step == 4 and g["modal_view"] == "menu":
        state["keys"].add(pygame.K_DOWN)
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_DOWN)
    elif step == 5 and g["modal_selection"] == 1:
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)
    elif step == 6 and g["modal_confirm_close"]:
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["menu_button_rects"](item)[1].center)
    elif step == 7 and state["close_calls"]:
        assert state["close_calls"] == [(item["name"], False)]
        assert g["compositor_games"][state["first"]].closing
        assert not g["modal_confirm_close"]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["menu_button_rects"](item)[1].center)
    elif step == 8 and g["modal_confirm_close"]:
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["menu_button_rects"](item)[1].center)
    elif step == 9 and state["first"] not in g["compositor_games"]:
        assert state["close_calls"] == [(item["name"], False), (item["name"], True)]
        assert state["other"] in g["compositor_games"]
        assert g["compositor_active"] == state["other"]
        assert "Close Game" not in g["menu_options"](item)
        assert g["compositor_view"] == "home"
        g["compositor_games"].clear()
        event = pygame.event.Event(pygame.QUIT)
    if event is not None:
        state["step"] += 1
        result.append(event)
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["step"] == 10
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("First", "Second"):
                app = root / "content" / "Games" / name
                app.mkdir(parents=True)
                (app / "app.json").write_text(json.dumps({"name": name, "exec": "example"}))
            result = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(root)],
                cwd=root, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_compositor_switches_between_game_workspaces_and_restores_failed_launch(self):
        driver = r"""
import inspect
import json
import os
import pygame
import runpy
import sys

os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import compositor
state = {"workspace": "home", "games": {}, "commands": [], "done": False}
class Process:
    def __init__(self, pid):
        self.pid = pid
    def poll(self):
        return None
class Session:
    def __init__(self, item):
        if item["name"] == "Broken":
            raise FileNotFoundError("missing game")
        self.process = Process(300000 + len(state["games"]))
        state["games"][self.process.pid] = state["workspace"]
        self.item = item
def tree():
    workspaces = set(state["games"].values()) | {state["workspace"]}
    return {"nodes": [
        {"type": "workspace", "name": workspace, "nodes":
            ([{"id": 1, "pid": os.getpid()}] if workspace == state["workspace"] else []) +
            [{"id": pid, "pid": pid} for pid, location in state["games"].items() if location == workspace]}
        for workspace in workspaces
    ]}
def command(value):
    state["commands"].append(value)
    if "; workspace " in value:
        state["workspace"] = json.loads(value.split("; workspace ", 1)[1])
compositor.GameSession = Session
compositor.sway_tree = tree
compositor.sway_command = command
compositor.sync_game_audio = lambda sessions, audible: None
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or not frame.f_globals.get("running") or state["done"]:
        return result
    g = frame.f_globals
    g["start_bgm"] = lambda: None
    first = {"name": "First", "dir": os.path.join(sys.argv[1], "first")}
    second = {"name": "Second", "dir": os.path.join(sys.argv[1], "second")}
    broken = {"name": "Broken", "dir": os.path.join(sys.argv[1], "broken")}
    g["compositor_launch"](first)
    first_workspace = state["workspace"]
    g["compositor_show_home"]()
    g["compositor_launch"](second)
    second_workspace = state["workspace"]
    assert first_workspace != second_workspace
    assert state["games"] == {300000: first_workspace, 300001: second_workspace}
    g["compositor_show_home"]()
    g["compositor_resume"](g["app_key"](first))
    assert state["workspace"] == first_workspace
    assert state["commands"][-1] == "[con_id=300000] fullscreen enable, focus"
    g["compositor_show_home"]()
    try:
        g["compositor_launch"](broken)
        raise AssertionError("Missing game should fail")
    except FileNotFoundError:
        pass
    assert state["workspace"] == first_workspace
    assert g["compositor_view"] == "home"
    assert len(g["compositor_games"]) == 2
    g["compositor_games"].clear()
    state["done"] = True
    result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["done"]
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            result = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(root)],
                cwd=root, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_compositor_overlay_controller_and_game_lifecycle(self):
        driver = r"""
import inspect
import json
import os
import pygame
import runpy
import sys

os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import compositor
from helpers import controller_support
state = {"step": 0, "commands": [], "closed": False, "waiting": 0, "music_restarts": 0, "launcher_visible": True,
         "captures": 0, "volumes": [], "audio": [], "labels": [], "setup": False,
         "sounds": {name: 0 for name in ("move", "resume", "overlay_open", "submenu_open",
                    "back", "capture", "volume", "close_confirm", "game_close", "return_home")}}
class Pad:
    def init(self): pass
    def get_instance_id(self): return 42
    def get_numhats(self): return 0
    def get_numaxes(self): return 0
pygame.joystick.get_count = lambda: 1
pygame.joystick.Joystick = lambda index: Pad()
controller_support._button_mapping = lambda joy: {0: 1, 1: 2, 6: 8, 7: 9}
controller_support._button_mapping.cache_clear = lambda: None
class Process:
    pid = 12345
    def poll(self):
        return (17 if sys.argv[2] == "crash" else 0) if state["closed"] else None
class Session:
    def __init__(self, item):
        self.item = item
        self.process = Process()
        self.closing = False
    def elapsed(self):
        return 1
    def close(self, force=False):
        state["closed"] = True
compositor.GameSession = Session
compositor.get_volume = lambda: 50
def set_volume(value):
    value = max(0, min(100, round(value)))
    state["volumes"].append(value)
    return value
compositor.set_volume = set_volume
compositor.sync_game_audio = lambda sessions, audible: state["audio"].append(audible)
compositor.sway_tree = lambda: {"nodes": [{"type": "workspace", "name": "test-home", "nodes": [
    {"id": 1, "pid": os.getpid(), "visible": state["launcher_visible"]}, {"id": 2, "pid": 12345}
]}]}
compositor.sway_command = lambda command: state["commands"].append(command)
original_get = pygame.event.get
def events(*args, **kwargs):
    result = original_get(*args, **kwargs)
    caller = inspect.currentframe().f_back
    if caller.f_code.co_name != "<module>" or "compositor_view" not in caller.f_globals:
        return result
    g = caller.f_globals
    if not g.get("running"):
        return result
    if not state["setup"]:
        original_draw = g["draw_shadow_text"]
        def record_text(surface, text, *args, **kwargs):
            if g["compositor_view"] == "overlay":
                state["labels"].append(text)
            return original_draw(surface, text, *args, **kwargs)
        class Effect:
            def __init__(self, name):
                self.name = name
            def play(self):
                if self.name == "return_home" or g["compositor_view"] in ("game", "overlay"):
                    state["sounds"][self.name] += 1
        g["draw_shadow_text"] = record_text
        for name in state["sounds"]:
            g[name + "_sfx"] = None if sys.argv[2] == "silent" else Effect(name)
        g["start_bgm"] = lambda: state.update(music_restarts=state["music_restarts"] + 1)
        state["setup"] = True
    g["compositor_screenshot"] = lambda: state.update(captures=state["captures"] + 1)
    step = state["step"]
    view = g["compositor_view"]
    state["waiting"] += 1
    if state["waiting"] > 300:
        raise RuntimeError(f"Stalled at step {step}, view={view}, modal={g['modal_view']}")
    event = None
    if step == 0 and view == "home" and g["icon_hitboxes"]:
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(266, 240))
    elif step == 1 and g["modal_view"] == "menu":
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(400, 202))
    elif step == 2 and view == "game":
        state["launcher_visible"] = False
        g["compositor_handle_events"]([pygame.event.Event(pygame.WINDOWFOCUSGAINED)])
        assert g["compositor_view"] == "game"
        state["launcher_visible"] = True
        result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=9))
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=8)
    elif step == 3 and view == "game":
        assert sum("scratchpad show" in command for command in state["commands"]) == 1
        result.append(pygame.event.Event(pygame.JOYBUTTONUP, instance_id=42, button=8))
        event = pygame.event.Event(pygame.WINDOWFOCUSGAINED)
    elif step == 4 and view == "overlay":
        event = pygame.event.Event(pygame.JOYHATMOTION, value=(1, 0))
    elif step == 5 and g["compositor_selection"] == 1:
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=1)
    elif step == 6 and g["compositor_submenu"] == 1:
        event = pygame.event.Event(pygame.JOYAXISMOTION, axis=0, value=0.9)
    elif step == 7 and g["compositor_submenu"] == 1 and g["compositor_selection"] == 1:
        event = pygame.event.Event(pygame.JOYAXISMOTION, axis=0, value=0.95)
    elif step == 8 and g["compositor_submenu"] == 1 and g["compositor_selection"] == 1:
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=1)
    elif step == 9 and state["captures"] == 1:
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=2)
    elif step == 10 and g["compositor_submenu"] is None:
        event = pygame.event.Event(pygame.JOYHATMOTION, value=(1, 0))
    elif step == 11 and g["compositor_selection"] == 2:
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=1)
    elif step == 12 and g["compositor_submenu"] == 2:
        event = pygame.event.Event(pygame.JOYHATMOTION, value=(-1, 0))
    elif step == 13 and state["volumes"] == [45]:
        event = pygame.event.Event(pygame.JOYHATMOTION, value=(1, 0))
    elif step == 14 and state["volumes"] == [45, 50]:
        slider = g["compositor_slider_rect"]()
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(slider.left + slider.width // 4, slider.centery))
    elif step == 15 and state["volumes"] == [45, 50, 25]:
        slider = g["compositor_slider_rect"]()
        result.append(pygame.event.Event(pygame.MOUSEMOTION, pos=(slider.right + 20, slider.centery),
                                         rel=(20, 0), buttons=(1, 0, 0)))
        result.append(pygame.event.Event(pygame.MOUSEMOTION, pos=(slider.left - 20, slider.centery),
                                         rel=(-20, 0), buttons=(1, 0, 0)))
        result.append(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=(slider.left - 20, slider.centery)))
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=2)
    elif step == 16 and g["compositor_submenu"] is None:
        event = pygame.event.Event(pygame.JOYHATMOTION, value=(-1, 0))
    elif step == 17 and g["compositor_selection"] == 1:
        event = pygame.event.Event(pygame.JOYHATMOTION, value=(-1, 0))
    elif step == 18 and g["compositor_selection"] == 0:
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=1)
    elif step == 19 and g["compositor_submenu"] == 0:
        event = pygame.event.Event(pygame.JOYHATMOTION, value=(0, -1))
    elif step == 20 and g["compositor_option"] == 1:
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=1)
    elif step == 21 and view == "home" and g["compositor_games"]:
        assert state["music_restarts"] == 1
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(266, 240))
    elif step == 22 and g["modal_view"] == "menu":
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(400, 202))
    elif step == 23 and view == "game":
        g["compositor_request_toggle"](None, None)
        event = pygame.event.Event(pygame.USEREVENT)
    elif step == 24 and view == "game":
        event = pygame.event.Event(pygame.WINDOWFOCUSGAINED)
    elif step == 25 and view == "overlay":
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["compositor_button_rects"]()[0].center)
    elif step == 26 and g["compositor_submenu"] == 0:
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=1)
    elif step == 27 and view == "game":
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=8)
    elif step == 28 and view == "game":
        result.append(pygame.event.Event(pygame.JOYBUTTONUP, instance_id=42, button=8))
        event = pygame.event.Event(pygame.WINDOWFOCUSGAINED)
    elif step == 29 and view == "overlay":
        result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=9))
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=8)
    elif step == 30 and view == "game":
        assert sum("scratchpad show" in command for command in state["commands"]) == 3
        result.append(pygame.event.Event(pygame.JOYBUTTONUP, instance_id=42, button=8))
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=8)
    elif step == 31 and view == "game":
        event = pygame.event.Event(pygame.WINDOWFOCUSGAINED)
    elif step == 32 and view == "overlay":
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["compositor_button_rects"]()[0].center)
    elif step == 33 and g["compositor_submenu"] == 0:
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["compositor_option_rects"]()[2].center)
    elif step == 34 and view == "overlay" and g["compositor_confirm_close"]:
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["compositor_option_rects"]()[2].center)
    elif step == 35 and view == "home" and not g["compositor_games"]:
        assert state["music_restarts"] == 2
        event = pygame.event.Event(pygame.QUIT)
    if event is not None:
        state["step"] += 1
        state["waiting"] = 0
        result.append(event)
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as exc:
    if exc.code not in (0, None):
        raise
print("RESULT:" + json.dumps(state))
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / "content" / "Games" / "example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            for mode in ("sound", "silent", "crash"):
                with self.subTest(mode=mode):
                    result = subprocess.run(
                        [sys.executable, "-B", "-c", driver, str(root), mode],
                        cwd=root, capture_output=True, text=True, timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
                    observed = json.loads(line[len("RESULT:"):])
                    self.assertEqual(observed["step"], 36)
                    self.assertTrue(observed["closed"])
                    self.assertEqual(observed["music_restarts"], 2)
                    self.assertEqual(observed["captures"], 1)
                    self.assertEqual(observed["volumes"], [45, 50, 25, 100, 0])
                    self.assertIn(None, observed["audio"])
                    self.assertTrue(any(value is not None for value in observed["audio"]))
                    self.assertIn("Unsaved progress may be lost", observed["labels"])
                    self.assertTrue(any("opacity 0.78" in command for command in observed["commands"]))
                    self.assertTrue(any("opacity 1" in command for command in observed["commands"]))
                    self.assertTrue(any("move container to workspace" in command for command in observed["commands"]))
                    self.assertTrue(any("Battery" in text for text in observed["labels"]))
                    self.assertTrue(any("Wi-Fi" in text and "Playtime" in text for text in observed["labels"]))
                    self.assertTrue(any(text.startswith("Free storage ") for text in observed["labels"]))
                    self.assertNotIn("Status", observed["labels"])
                    for name, count in observed["sounds"].items():
                        with self.subTest(effect=name):
                            self.assertEqual(count, 0) if mode == "silent" else self.assertGreater(count, 0)

    def test_overlay_test_game_can_start_and_exit(self):
        driver = r"""
import os
import pygame
import runpy
import sys
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])
original_get = pygame.event.get
frames = 0
def events():
    global frames
    frames += 1
    result = original_get()
    if frames == 3:
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    return result
pygame.event.get = events
runpy.run_path(os.path.join(sys.argv[1], "content", "Games", "overlay_demo", "game.py"))
print("RESULT:" + str(frames))
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", driver, str(ROOT)],
            cwd=ROOT, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("RESULT:3", result.stdout)

    def test_ps5_select_opens_menu_instead_of_exiting(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / "content" / "Games" / "example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            driver = SYSTEM_MENU_DRIVER.replace(
                'state = {"ready": False, "opened": False, "label": None}',
                '''state = {"ready": False, "opened": False, "label": None}
from helpers import controller_support
class Pad:
    def init(self): pass
    def get_instance_id(self): return 42
    def get_numhats(self): return 0
    def get_numaxes(self): return 0
pygame.joystick.get_count = lambda: 1
pygame.joystick.Joystick = lambda index: Pad()
controller_support._button_mapping = lambda joy: {0: 1, 1: 2, 2: 0, 3: 3}
controller_support._button_mapping.cache_clear = lambda: None''',
            ).replace(
                'pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)',
                'pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=1)',
            )
            result = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(root)],
                cwd=root, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            line = next(line for line in result.stdout.splitlines() if line.startswith("RESULT:"))
            self.assertEqual(json.loads(line[len("RESULT:"):]), "Start")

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
