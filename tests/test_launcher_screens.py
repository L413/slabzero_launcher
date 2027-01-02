import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave


ROOT = Path(__file__).resolve().parents[1]


def prepare_power_test(root):
    shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
    shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
    game = root / "content" / "Games" / "example"
    game.mkdir(parents=True)
    (game / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
    for folder in ("shutdown", "reboot"):
        app = root / "content" / "System" / folder
        app.mkdir(parents=True)
        shutil.copyfile(ROOT / "content" / "System" / folder / "app.json", app / "app.json")
    sfx = root / "assets" / "sfx"
    sfx.mkdir(parents=True)
    for name in ("startup.wav", "shutdown.wav"):
        with wave.open(str(sfx / name), "wb") as sound:
            sound.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
            sound.writeframes(b"\0\0" * 4410)
    shutil.copyfile(ROOT / "assets" / "sfx" / "bgm.wav", sfx / "bgm.wav")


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
from helpers.theme import color as theme_color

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
        if len(args) > 1 and args[1] == theme_color("text_on_accent"):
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
from helpers.theme import color as theme_color
state = {"ready": False, "opened": False, "label": None}
font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        if text.endswith(" FPS"):
            state["ready"] = True
        if (len(args) > 1 and args[1] == theme_color("text_on_accent")
                and inspect.currentframe().f_back.f_code.co_name == "draw_app_modal"):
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
    def test_settings_close_restart_and_legacy_exit_are_handled_without_installer(self):
        driver = r'''
import inspect, os, pygame, runpy, subprocess, sys
os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                  SLABZERO_DESKTOP="1", SLABZERO_COMPOSITOR=sys.argv[2])
sys.path.insert(0, sys.argv[1])
requested_exit = int(sys.argv[3])
state = {"step": 0, "calls": 0, "restarted": False}
original_events = pygame.event.get
original_run = subprocess.run
def legacy_settings(args, **kwargs):
    assert args == "settings-test", args
    state["calls"] += 1
    return subprocess.CompletedProcess(args, requested_exit)
def no_restart(*args):
    assert requested_exit == 79, requested_exit
    assert args[1] == [sys.executable, os.path.join(sys.argv[1], "launcher.py")], args
    state["restarted"] = True
    raise SystemExit(0)
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or not g.get("running"):
        return result
    if g["current_time"] > 7000:
        raise AssertionError((state, g["startup_music_pending"], g["modal_view"],
                              [[item["name"] for item in category["items"]]
                               for category in g["categories"]]))
    if state["step"] == 0:
        if g["current_time"] < g["input_lockout_until"] or g["startup_music_pending"]:
            return result
        for index, category in enumerate(g["categories"]):
            for item_index, item in enumerate(category["items"]):
                if item["name"] == "Settings":
                    g["cat_idx"] = index
                    g["item_indices"][index] = item_index
        subprocess.run = legacy_settings
        os.execv = no_restart
        g["play_launch_transition"] = lambda *args: None
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
        state["step"] = 1
    elif state["step"] == 1 and state["calls"] and requested_exit == 77:
        assert "--enable-device-updates" in g["library_notice"], g["library_notice"]
        assert state["calls"] == 1
        subprocess.run = original_run
        state["step"] = 2
    elif state["step"] == 2 and g["current_time"] >= g["input_lockout_until"]:
        result.append(pygame.event.Event(pygame.QUIT))
        state["step"] = 3
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    assert error.code in ((78,) if requested_exit == 78 else (0, None)), error
assert state["calls"] == 1, state
assert state["restarted"] == (requested_exit == 79), state
if requested_exit == 77:
    assert state["step"] == 3, state
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepare_power_test(root)
            settings = root / "content/System/settings"
            settings.mkdir()
            (settings / "app.json").write_text(
                json.dumps({"name": "Settings", "exec": "settings-test"}))
            for compositor in ("0", "1"):
                for requested_exit in (77, 78, 79):
                    with self.subTest(compositor=compositor, requested_exit=requested_exit):
                        result = subprocess.run(
                            [sys.executable, "-B", "-c", driver, str(root), compositor, str(requested_exit)],
                            cwd=root, capture_output=True, text=True, timeout=15,
                        )
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_returning_from_app_plays_resume(self):
        driver = r"""
import inspect, os, pygame, runpy, subprocess, sys
from types import SimpleNamespace
os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
if sys.argv[2] == "compositor":
    os.environ["SLABZERO_COMPOSITOR"] = "1"
else:
    os.environ["SLABZERO_DESKTOP"] = "1"
sys.path.insert(0, sys.argv[1])
from helpers import compositor
compositor.sync_game_audio = lambda sessions, audible: None
state = {"step": 0, "launched": False, "resumes": 0, "unpauses": 0, "warps": [], "dark": False,
         "hud_ready": False, "lockout_frames": 0, "held": False, "moves": 0}
class Channel:
    busy = True
    def get_busy(self): return self.busy
channel = Channel()
class Resume:
    def play(self):
        state["resumes"] += 1
        return channel
original_unpause = pygame.mixer.music.unpause
def unpause():
    assert channel.busy and state["resumes"] == 1, "Music and resume sound did not start together"
    state["unpauses"] += 1
    original_unpause()
pygame.mixer.music.unpause = unpause
class Keys:
    def __getitem__(self, key): return state["held"] and key == pygame.K_RIGHT
pygame.key.get_pressed = lambda: Keys()
class Move:
    def play(self): state["moves"] += 1
def launch(*args, **kwargs):
    assert kwargs["env"]["SLABZERO_LAUNCHER_PARENT"] == "1"
    inspect.currentframe().f_back.f_globals["hover_start_time"] = -1000000
    state["launched"] = True
    return SimpleNamespace(returncode=0)
subprocess.run = launch
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or not g.get("running"):
        return result
    if state["step"] == 0 and g["icon_hitboxes"]:
        g["resume_sfx"] = Resume()
        g["move_sfx"] = Move()
        original_launch = g["play_launch_transition"]
        original_fade = g["fade_home"]
        original_record = g["record_app_launch"]
        original_hud = g["update_hud_stats"]
        original_aero_draw = g["aero"].draw
        def launch_card(*args):
            state["warps"].append("out")
            original_launch(*args)
        def fade_home():
            state["warps"].append("in")
            assert state["dark"] and state["hud_ready"] and state["resumes"] == state["unpauses"] == 1
            assert any(g["screen"].get_at((x, 240))[:3] != (6, 50, 53) for x in (100, 266, 400))
            original_fade()
        def hud():
            if state["launched"]:
                assert g["screen"].get_at((400, 240))[:3] == (6, 50, 53)
                state["hud_ready"] = True
            return original_hud()
        def aero_draw(*args, **kwargs):
            locked = state["launched"] and not g["home_warp_pending"] and pygame.time.get_ticks() < g["input_lockout_until"]
            before = g["aero"].bubbles[0]["y"]
            result = original_aero_draw(*args, **kwargs)
            if locked:
                assert g["aero"].bubbles[0]["y"] != before
                state["lockout_frames"] += 1
            return result
        def record(*args):
            assert g["screen"].get_at((400, 240))[:3] == (6, 50, 53)
            assert state["resumes"] == 0
            state["dark"] = True
            return original_record(*args)
        g["play_launch_transition"] = launch_card
        g["fade_home"] = fade_home
        g["record_app_launch"] = record
        g["update_hud_stats"] = hud
        g["aero"].draw = aero_draw
        state["step"] = 1
        result.append(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(266, 240)))
    elif state["step"] == 1 and g["modal_view"] == "menu":
        state["step"] = 2
        result.append(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(400, 202)))
    elif state["step"] == 2 and state["launched"] and g["input_lockout_until"]:
        assert state["resumes"] == 1, state
        assert not g["bgm_paused"] and state["unpauses"] == 1, state
        assert g["hover_start_time"] > 0 and not g["preview_tried"]
        state["held"] = True
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT))
        state["step"] = 3
    elif state["step"] == 3 and not g["bgm_paused"] and pygame.time.get_ticks() >= g["input_lockout_until"]:
        assert state["unpauses"] == 1 and channel.busy and state["warps"] == ["out", "in"], state
        assert state["lockout_frames"] > 0 and state["moves"] == 0, state
        state["held"] = False
        state["step"] = 4
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None): raise
assert state["step"] == 4, state
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / "content" / "System" / "example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            sfx = root / "assets" / "sfx"
            sfx.mkdir(parents=True)
            with wave.open(str(sfx / "bgm.wav"), "wb") as sound:
                sound.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
                sound.writeframes(b"\0\0" * 4410)
            for mode in ("desktop", "compositor"):
                with self.subTest(mode=mode):
                    result = subprocess.run([sys.executable, "-B", "-c", driver, str(root), mode],
                                            cwd=root, capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_compositor_game_exit_starts_music_with_resume_sound(self):
        driver = r"""
import inspect, os, pygame, runpy, sys
from types import SimpleNamespace
os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
state = {"checked": False, "unpaused": 0, "warps": []}
class Channel:
    busy = True
    def get_busy(self): return self.busy
channel = Channel()
class Resume:
    def play(self): return channel
def unpause():
    assert channel.busy
    state["unpaused"] += 1
pygame.mixer.music.unpause = unpause
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name == "<module>" and g.get("running") and g.get("icon_hitboxes") and not state["checked"]:
        g["bgm_started"], g["bgm_paused"] = True, True
        g["resume_sfx"] = Resume()
        g["compositor_launcher_command"] = lambda *args: None
        g["compositor_update_audio"] = lambda **kwargs: None
        g["record_app_launch"] = lambda *args: None
        g["rescan_categories"] = lambda: None
        g["fade_home"] = lambda: state["warps"].append(True)
        session = SimpleNamespace(process=SimpleNamespace(poll=lambda: 0),
                                  item={"dir": sys.argv[1], "name": "Game"}, elapsed=lambda: 1)
        g["compositor_games"] = {"game": session}
        g["compositor_active"], g["compositor_view"] = "game", "game"
        g["compositor_poll_games"]()
        assert g["compositor_view"] == "home" and g["bgm_paused"] and g["home_warp_pending"]
        assert g["screen"].get_at((400, 240))[:3] == (6, 50, 53)
        g["present_home_frame"]()
        assert g["compositor_view"] == "home" and not g["bgm_paused"]
        assert channel.busy and state["unpaused"] == 1 and state["warps"] == [True]
        state["checked"] = True
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None): raise
assert state["checked"]
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / "content" / "Games" / "example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_row_labels_draw_above_overlapping_icons(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
state = {"phase": 0, "configured": False}
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or not frame.f_globals.get("running"):
        return result
    g = frame.f_globals
    if not state["configured"]:
        items = g["categories"][0]["items"]
        for item in items:
            item["icon"].fill((255, 0, 0, 255))
            item["active_icon"].fill((0, 255, 0, 255))
        g["active_glow"].fill((0, 0, 0, 0))
        state["configured"] = True
    if state["phase"] == 0:
        g["item_indices"][0] = 1
        g["row_scroll_x"][0] = g["SPACING_X"]
    elif state["phase"] == 1:
        g["item_indices"][0] = 0
        g["row_scroll_x"][0] = g["SPACING_X"]
    else:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
original_flip = pygame.display.flip
def flip():
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name == "<module>" and state["configured"] and state["phase"] < 2:
        g = frame.f_globals
        screen = g["screen"]
        x_pos = 116 if state["phase"] == 0 else int(266 - 150 * (1 - g["LERP_SPEED"]))
        icon_size = g["ICON_SIZE"] if state["phase"] == 0 else g["ACTIVE_ICON_SIZE"]
        left = max(0, x_pos - icon_size // 2)
        right = min(126, x_pos + icon_size // 2)
        pixels = [screen.get_at((x, y)) for x in range(left, right) for y in range(240, 265)]
        if state["phase"] == 0:
            assert any(r > 240 and g < 10 and b < 10 for r, g, b, _ in pixels), "No overlapping red icon"
        else:
            assert any(g > 240 and r < 10 and b < 10 for r, g, b, _ in pixels), "No overlapping green icon"
        assert any(g > 180 and b > 180 for _, g, b, _ in pixels), "Row label was covered by icon"
        state["phase"] += 1
    return original_flip()
pygame.display.flip = flip
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["phase"] == 2
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("First", "Second"):
                app = root / "content" / "Games" / name
                app.mkdir(parents=True)
                (app / "app.json").write_text(json.dumps({"name": name, "exec": "example"}))
            result = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(root)],
                cwd=root, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_included_transition_sounds_load_and_play(self):
        script = """
import pygame
from helpers.menu_sounds import load_sfx, sound_paths
pygame.mixer.init()
for name in ("move", "select", "minor_select", "minor_back", "resume", "screenshot",
             "startup", "superstartup", "shutdown"):
    sound = load_sfx(name, 0.6)
    assert sound is not None and sound.get_length() > 0
    channel = sound.play()
    assert channel is not None and channel.get_busy()
    channel.stop()
path = next(sound_paths("bgm"))
assert path.endswith(".wav")
pygame.mixer.music.load(path)
pygame.mixer.music.play(-1)
assert pygame.mixer.music.get_busy()
pygame.mixer.music.stop()
pygame.mixer.quit()
"""
        env = dict(os.environ, SDL_AUDIODRIVER="dummy", PYGAME_HIDE_SUPPORT_PROMPT="1")
        result = subprocess.run([sys.executable, "-B", "-c", script], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_launcher_boot_uses_buffered_audio_matching_the_session(self):
        driver = r"""
import collections, inspect, os, pygame, runpy, sys
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
os.environ.pop("WSL_INTEROP", None)
os.environ.pop("WSL_DISTRO_NAME", None)
if sys.argv[2] == "wsl":
    os.environ["WSL_DISTRO_NAME"] = "Test"
else:
    original_uname = os.uname()
    Uname = collections.namedtuple("Uname", "sysname nodename release version machine")
    os.uname = lambda: Uname(original_uname.sysname, original_uname.nodename,
                             "native-linux", original_uname.version, original_uname.machine)
if sys.argv[2] == "compositor":
    os.environ["SLABZERO_COMPOSITOR"] = "1"
sys.path.insert(0, sys.argv[1])
from helpers import cpu_profiles
cpu_profiles.is_radxa = lambda: False
pre_init = pygame.mixer.pre_init
calls = []
def record_pre_init(*args, **kwargs):
    calls.append((args, kwargs))
    return pre_init(*args, **kwargs)
pygame.mixer.pre_init = record_pre_init
original_events = pygame.event.get
checked = False
def events(*args, **kwargs):
    global checked
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name == "show_transition_screen" and frame.f_locals["title"] == "Starting up":
        assert pygame.mixer.get_busy()
        checked = True
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None): raise
assert checked
assert calls[0][0] == (48000 if sys.argv[2] == "compositor" else 44100, -16, 2, 2048), calls
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            sfx = root / "assets" / "sfx"
            sfx.mkdir(parents=True)
            shutil.copyfile(ROOT / "assets" / "sfx" / "startup.wav", sfx / "startup.wav")
            for mode in ("wsl", "native", "compositor"):
                with self.subTest(mode=mode):
                    result = subprocess.run([sys.executable, "-B", "-c", driver, str(root), mode],
                                            cwd=root, capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_background_music_pauses_for_launch_and_resumes(self):
        driver = r"""
import inspect, os, pygame, runpy, sys
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
events = pygame.event.get
checked = False
def next_events():
    global checked
    result = events()
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name == "<module>" and g.get("running") and g.get("bgm_started") and not checked:
        checked = True
        assert pygame.mixer.music.get_busy()
        item = g["categories"][g["cat_idx"]]["items"][g["item_indices"][g["cat_idx"]]]
        g["play_launch_transition"](item, 400, 240)
        assert g["bgm_paused"] and not pygame.mixer.music.get_busy()
        g["start_bgm"]()
        assert not g["bgm_paused"] and pygame.mixer.music.get_busy()
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = next_events
try: runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None): raise
assert checked
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            prepare_power_test(root)
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)], cwd=root,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_startup_and_shutdown_sounds_and_music_timing(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

mode = sys.argv[2]
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy",
                  SDL_AUDIODRIVER="slabzero-invalid-driver" if mode == "no_audio" else "dummy")
if mode in ("updated", "super_missing"):
    os.environ["SLABZERO_UPDATED"] = "1"
sys.path.insert(0, sys.argv[1])
from helpers import menu_sounds
if mode == "first_boot":
    from helpers import cpu_profiles
    cpu_profiles.is_radxa = lambda: True
state = {"events": [], "step": 0, "warp_frames": 0}
def record(name):
    state["events"].append((name, pygame.time.get_ticks()))
class Effect:
    def __init__(self, name): self.name = name
    def play(self):
        record(self.name)
        return object()
    def get_length(self): return 1.6
effects = {name: Effect(name) for name in ("startup", "superstartup", "shutdown", "select", "minor_select")}
if mode == "super_missing":
    del effects["superstartup"]
menu_sounds.load_sfx = lambda name, volume=0.5: None if mode in ("missing", "no_audio") else effects.get(name)
class Music:
    def load(self, path): pass
    def set_volume(self, value): pass
    def play(self, *args, **kwargs): record("music")
    def stop(self): record("music_stop")
    def fadeout(self, duration): pass
pygame.mixer.music = Music()
original_flip = pygame.display.flip
def flip():
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name == "play_warp" and frame.f_locals.get("entering"):
        state["warp_frames"] += 1
        if not any(name == "home" for name, _ in state["events"]):
            record("home")
    elif frame.f_code.co_name == "<module>" and frame.f_globals.get("running"):
        if not any(name == "home" for name, _ in state["events"]):
            record("home")
    return original_flip()
pygame.display.flip = flip
original_quit = pygame.quit
def quit():
    record("quit")
    original_quit()
pygame.quit = quit
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if mode in ("startup_quit", "first_boot") and frame.f_code.co_name == "show_transition_screen":
        if frame.f_locals["title"] == "Starting up":
            result.append(pygame.event.Event(pygame.QUIT))
    elif frame.f_code.co_name == "<module>" and frame.f_globals.get("running"):
        if any(name == "home" for name, _ in state["events"]):
            if mode in ("power", "restart", "exit") and state["step"] < 2:
                result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
                state["step"] += 1
            elif mode in ("quit", "missing", "no_audio", "updated", "special", "super_missing") and state["step"] == 0:
                result.append(pygame.event.Event(pygame.QUIT))
                state["step"] += 1
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
names = [name for name, _ in state["events"]]
times = dict(state["events"])
if mode in ("startup_quit", "first_boot"):
    assert names == ["superstartup" if mode == "first_boot" else "startup", "quit"], names
else:
    assert names.count("home") == 1, names
    assert state["warp_frames"] > 1, state
    if mode == "no_audio":
        assert "music" not in names
    else:
        assert names.count("music") == 1 and names.index("home") < names.index("music"), names
    if mode in ("missing", "no_audio"):
        assert "startup" not in names and "shutdown" not in names
    else:
        boot = "superstartup" if mode in ("updated", "special") else "startup"
        assert names.index(boot) < names.index("home")
        assert times["home"] - times[boot] >= 1600
        assert names.index("music_stop") < names.index("shutdown") < names.index("quit"), names
        assert times["quit"] - times["shutdown"] >= 1600
    if mode in ("power", "restart"):
        assert names.count("minor_select") == 1 and names.count("select") == 1, names
    elif mode == "exit":
        assert names.count("minor_select") == 1 and names.count("select") == 1, names
"""
        for mode in ("power", "restart", "exit", "quit", "missing", "no_audio", "startup_quit",
                     "updated", "special", "first_boot", "super_missing"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
                shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
                app = root / "content" / "System" / "power"
                app.mkdir(parents=True)
                name = {"restart": "Restart", "exit": "Exit"}.get(mode, "Shut Down")
                (app / "app.json").write_text(json.dumps({"name": name, "exec": ""}))
                if mode == "special":
                    config = root / "config"
                    config.mkdir()
                    (config / "settings_config.json").write_text(json.dumps({"superstartup": True}))
                sfx = root / "assets" / "sfx"
                sfx.mkdir(parents=True)
                (sfx / "bgm.mp3").touch()
                result = subprocess.run(
                    [sys.executable, "-B", "-c", driver, str(root), mode],
                    cwd=root, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_power_menus_hide_info_and_favorites_without_invisible_buttons(self):
        driver = r"""
import inspect
import json
import os
import pygame
import runpy
import sys

os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
state = {"step": 0, "frames": 0}
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or not frame.f_globals.get("running"):
        return result
    g = frame.f_globals
    state["frames"] += 1
    if state["frames"] > 100:
        raise RuntimeError(f"Stalled at step {state['step']}")
    item = g["categories"][g["cat_idx"]]["items"][g["item_indices"][g["cat_idx"]]]
    step = state["step"]
    event = None
    if step == 0:
        assert list(g["menu_options"](item)) == json.loads(sys.argv[2])
        assert len(g["menu_button_rects"](item)) == len(g["menu_options"](item))
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)
    elif step == 1 and g["modal_view"] == "menu":
        rects = g["menu_button_rects"](item)
        if len(rects) < 4:
            event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                       pos=(400, rects[-1].bottom + 15))
        else:
            state["step"] += 1
    elif step == 2 and g["modal_view"] == "menu":
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                   pos=g["menu_button_rects"](item)[-1].center)
    elif step == 3 and g["modal_view"] is None:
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
assert state["step"] == 4
"""
        cases = (
            ("Shut Down", "", ["Shut Down", "Cancel"]),
            ("shutdown", "", ["Shut Down", "Cancel"]),
            ("Restart", "restart", ["Restart", "Cancel"]),
            ("reboot", "restart", ["Restart", "Cancel"]),
            ("Exit", "", ["Exit", "App Info", "Cancel"]),
            ("Example", "example", ["Open", "App Info", "Add to Favorites", "Cancel"]),
        )
        for name, command, expected in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
                shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
                app = root / "content" / "System" / "example"
                app.mkdir(parents=True)
                (app / "app.json").write_text(json.dumps({"name": name, "exec": command}))
                if name == "Restart":
                    config = root / "config"
                    config.mkdir()
                    (config / "library_state.json").write_text(
                        json.dumps({"favorites": [str(app)], "recent": {}})
                    )
                result = subprocess.run(
                    [sys.executable, "-B", "-c", driver, str(root), json.dumps(expected)],
                    cwd=root, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                if name == "Restart":
                    self.assertEqual(json.loads((config / "library_state.json").read_text())["favorites"], [str(app)])

    def test_minor_sounds_for_secondary_actions_and_overlay_resume(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import compositor, menu_sounds
compositor.sync_game_audio = lambda sessions, audible: None
state = {"step": 0, "frames": 0, "played": [], "launched": False, "volumes": {}, "captures": 0}
class Effect:
    def __init__(self, name): self.name = name
    def play(self): state["played"].append(self.name)
effects = {name: Effect(name) for name in ("select", "resume", "minor_select", "minor_back",
                                          "screenshot", "capture")}
if sys.argv[2] != "screenshot":
    del effects["screenshot"]
if sys.argv[2] == "default":
    del effects["capture"]
def load_sfx(name, volume=0.5):
    state["volumes"][name] = volume
    return effects.get(name)
menu_sounds.load_sfx = load_sfx
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or not frame.f_globals.get("running"):
        return result
    g = frame.f_globals
    state["frames"] += 1
    if state["frames"] > 100:
        raise RuntimeError(f"Stalled at step {state['step']}")
    step = state["step"]
    event = None
    if step == 0 and g["icon_hitboxes"]:
        assert g["submenu_open_sfx"] is effects["minor_select"]
        assert state["volumes"]["move"] == 0.17
        assert state["volumes"]["minor_select"] == 0.82
        assert state["volumes"]["minor_back"] == 0.93
        assert state["volumes"]["startup"] == 0.11
        assert state["volumes"]["shutdown"] == 0.13
        assert state["volumes"]["select"] == 0.34
        assert state["volumes"]["screenshot"] == 0.24
        expected_capture = {"screenshot": "screenshot", "legacy": "capture", "default": "select"}[sys.argv[2]]
        assert g["capture_sfx"] is effects[expected_capture]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(266, 240))
    elif step == 1 and g["modal_view"] == "menu":
        assert state["played"] == ["minor_select"]
        item = g["categories"][g["cat_idx"]]["items"][g["item_indices"][g["cat_idx"]]]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["menu_button_rects"](item)[1].center)
    elif step == 2 and g["modal_view"] == "info":
        assert state["played"] == ["minor_select", "minor_select"]
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)
    elif step == 3 and g["modal_view"] == "menu":
        assert state["played"][-1] == "minor_back"
        item = g["categories"][g["cat_idx"]]["items"][g["item_indices"][g["cat_idx"]]]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["menu_button_rects"](item)[-1].center)
    elif step == 4 and g["modal_view"] is None:
        assert state["played"][-1] == "minor_back"
        class Process:
            pid = 12345
            def poll(self): return None
        class Session:
            process = Process()
            item = {"name": "Example"}
            closing = False
            def elapsed(self): return 0
        g["compositor_games"]["game"] = Session()
        g["compositor_active"] = "game"
        # The real overlay window is a short strip; it must be filled edge to edge, not shrunk.
        window = g["display_surface"]
        g["display_surface"] = pygame.Surface((800, 84))
        g["compositor_submenu"] = None
        g["compositor_present_overlay"]()
        strip = g["overlay_strip"]
        top = strip.get_at((0, strip.get_height() - 84))[:3]
        assert top != (0, 0, 0)
        assert all(g["display_surface"].get_at((x, 0))[:3] == top for x in (0, 400, 799))
        g["display_surface"] = window
        g["sway_tree"] = lambda: {"type": "workspace", "name": "game", "nodes": [
            {"id": 1, "pid": os.getpid()}, {"id": 2, "pid": 12345}]}
        g["sway_command"] = lambda command: None
        g["compositor_view"] = "overlay"
        g["compositor_submenu"] = 1
        g["compositor_screenshot"] = lambda: state.update(captures=state["captures"] + 1)
        g["compositor_handle_events"]([pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)])
        expected_capture = {"screenshot": "screenshot", "legacy": "capture", "default": "select"}[sys.argv[2]]
        assert state["captures"] == 1 and state["played"][-1] == expected_capture
        g["compositor_resume"]("game")
        assert state["played"][-1] == "resume"
        g["compositor_view"] = "home"
        g["compositor_resume"]("game")
        assert state["played"][-1] == "resume"
        g["minor_back_sfx"] = None
        g["compositor_view"] = "overlay"
        g["compositor_resume"]("game")
        assert state["played"][-1] == "resume"
        g["compositor_games"].clear()
        g["compositor_view"] = "home"
        g["compositor_request_screenshot"](None, None)
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(266, 240))
    elif step == 5 and g["modal_view"] == "menu":
        expected_capture = {"screenshot": "screenshot", "legacy": "capture", "default": "select"}[sys.argv[2]]
        assert state["captures"] == 2 and state["played"][-2:] == ["minor_select", expected_capture]
        g["play_launch_transition"] = lambda *args: None
        g["compositor_launch"] = lambda item: state.update(launched=True)
        item = g["categories"][g["cat_idx"]]["items"][g["item_indices"][g["cat_idx"]]]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["menu_button_rects"](item)[0].center)
    elif step == 6 and state["launched"]:
        assert state["played"][-1] == "select"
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
assert state["step"] == 7
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            config = root / "config"
            config.mkdir()
            (config / "audio_mixer.json").write_text(json.dumps({"launcher": {
                "move": 0.17, "minor_select": 0.82, "minor_back": 0.93,
                "startup": 0.11, "shutdown": 0.13, "select": 0.34, "screenshot": 0.24, "capture": 0.24,
            }}))
            app = root / "content" / "Games" / "example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            for mode in ("screenshot", "legacy", "default"):
                with self.subTest(mode=mode):
                    result = subprocess.run(
                        [sys.executable, "-B", "-c", driver, str(root), mode],
                        cwd=root, capture_output=True, text=True, timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            result = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(root)],
                cwd=root, capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_preview_background_is_rendered_behind_carousel(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", SLABZERO_DESKTOP="1")
sys.path.insert(0, sys.argv[1])
from helpers.visual_preview import VisualPreview

state = {"drawn": False, "captured": False}
def draw_background(self, surface, center, now):
    surface.fill((245, 0, 0))
    state["drawn"] = True
VisualPreview.draw = draw_background
flip = pygame.display.flip
def capture():
    caller = inspect.currentframe().f_back
    warping = caller.f_code.co_name == "play_warp" and caller.f_locals["progress"] < 1
    if state["drawn"] and not state["captured"] and not warping:
        screen = pygame.display.get_surface()
        assert screen.get_at((10, 120))[:3] == (245, 0, 0)
        assert screen.get_at((266, 240))[:3] != (245, 0, 0)
        state["captured"] = True
        pygame.event.post(pygame.event.Event(pygame.QUIT))
    flip()
pygame.display.flip = capture
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["captured"]
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            prepare_power_test(root)
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)], cwd=root,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_image_slideshow_is_rendered_by_the_launcher_and_resets_for_app_menu(self):
        driver = r'''
import inspect, os, pygame, runpy, sys
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import visual_preview, warp_transition
visual_preview.START_DELAY_SEC = 0
original_preview = visual_preview.VisualPreview
visual_preview.VisualPreview = lambda size: original_preview(size, hold_sec=0.1, fade_sec=0.1)
warp_transition.play_warp = lambda *args, **kwargs: None
state = {"colors": set(), "menu": False, "done": False, "rates": set(), "volume": None}
events = pygame.event.get
def next_events():
    result = events()
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or not g.get("running"):
        return result
    pixel = g["screen"].get_at((400, 150))[:3]
    if pixel in ((255, 0, 0), (0, 0, 255)):
        state["colors"].add(pixel)
        volume = pygame.mixer.music.get_volume()
        if state["volume"] is None:
            state["volume"] = volume
        assert volume == state["volume"], state
    state["rates"].add(g["frame_rate"])
    if len(state["colors"]) == 2 and 5 in state["rates"] and not state["menu"]:
        state["menu"] = True
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
    elif state["menu"] and g["modal_view"] == "menu" and g["visual_preview"].current is None:
        state["done"] = True
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = next_events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["done"] and state["colors"] == {(255, 0, 0), (0, 0, 255)}, state
assert 5 in state["rates"] and 30 in state["rates"], state
'''
        from PIL import Image
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepare_power_test(root)
            images = root / "content/Games/example/previews"
            images.mkdir()
            Image.new("RGB", (20, 10), "red").save(images / "01.png")
            Image.new("RGB", (10, 20), "blue").save(images / "02.png")
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)], cwd=root,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_home_back_is_ignored_but_closes_app_menu(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                  SLABZERO_COMPOSITOR=sys.argv[2], SLABZERO_DESKTOP="1")
sys.path.insert(0, sys.argv[1])
from helpers import battery_monitor
battery_monitor.read_battery = lambda: None
state = {"step": 0}
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or not g.get("running"):
        return result
    step = state["step"]
    if step == 0:
        if sys.argv[2] == "1":
            from types import SimpleNamespace
            g["compositor_games"] = {"background": SimpleNamespace(closing=False)}
            g["compositor_poll_games"] = lambda: None
            g["compositor_update_audio"] = lambda *a, **k: None
        g["hover_start_time"] = -123
        g["preview_tried"] = True
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    elif step == 1:
        assert g["modal_view"] is None and g["hover_start_time"] == -123 and g["preview_tried"]
        assert not g["compositor_notice"]
        result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, button=1))
    elif step == 2:
        assert g["modal_view"] is None and g["hover_start_time"] == -123 and g["preview_tried"]
        assert not g["compositor_notice"]
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
    elif step == 3:
        assert g["modal_view"] == "menu"
        result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, button=1))
    elif step == 4:
        assert g["modal_view"] is None
        g["compositor_games"] = {}
        result.append(pygame.event.Event(pygame.QUIT))
    state["step"] += 1
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["step"] >= 5, state
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / "content/Games/example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            for compositor_mode in ("0", "1"):
                with self.subTest(compositor_mode=compositor_mode):
                    result = subprocess.run(
                        [sys.executable, "-B", "-c", driver, str(root), compositor_mode],
                        cwd=root, capture_output=True, text=True, timeout=15,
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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
state = {"step": 0, "frames": 0, "close_calls": [], "keys": set(), "resumes": 0, "selects": 0}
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
        class Resume:
            def play(self): state["resumes"] += 1
        class Select:
            def play(self): state["selects"] += 1
        g["resume_sfx"] = Resume()
        g["select_sfx"] = Select()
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
        assert state["resumes"] == 1  # Back on the home screen.
        assert state["selects"] == 0
        assert state["close_calls"] == [(item["name"], False)]
        assert g["compositor_games"][state["first"]].closing
        assert not g["modal_confirm_close"]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["menu_button_rects"](item)[1].center)
    elif step == 8 and g["modal_confirm_close"]:
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["menu_button_rects"](item)[1].center)
    elif step == 9 and state["first"] not in g["compositor_games"]:
        assert state["resumes"] == 2
        assert state["selects"] == 0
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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
    assert not pygame.mouse.get_visible()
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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
         "sounds": {name: 0 for name in ("move", "resume", "select", "overlay_open", "submenu_open",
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
    if not g["icon_hitboxes"]:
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
                if self.name in ("return_home", "resume") or g["compositor_view"] in ("game", "overlay"):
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
        state["resume_before_home"] = state["sounds"]["resume"]
        state["select_before_home"] = state["sounds"]["select"]
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=1)
    elif step == 21 and view == "home" and g["compositor_games"] and not g["home_warp_pending"]:
        assert state["music_restarts"] == 1
        assert state["sounds"]["resume"] == state["resume_before_home"] + (sys.argv[2] != "silent")
        assert state["sounds"]["select"] == state["select_before_home"]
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
        state["resume_before_close"] = state["sounds"]["resume"]
        state["select_before_close"] = state["sounds"]["select"]
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=g["compositor_option_rects"]()[2].center)
    elif step == 35 and view == "home" and not g["compositor_games"] and not g["home_warp_pending"]:
        assert state["music_restarts"] == 2
        assert state["sounds"]["resume"] == state["resume_before_close"] + (sys.argv[2] != "silent")
        assert state["sounds"]["select"] == state["select_before_close"]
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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
                            if mode == "silent" or name in ("select", "game_close", "return_home"):
                                self.assertEqual(count, 0)
                            else:
                                self.assertGreater(count, 0)

    def test_home_overlay_hides_game_actions_and_keeps_tools(self):
        driver = r"""
import inspect
import os
import pygame
import runpy
import sys

os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import compositor, controller_support
class Pad:
    def init(self): pass
    def get_instance_id(self): return 42
    def get_numhats(self): return 0
    def get_numaxes(self): return 0
pygame.joystick.get_count = lambda: 1
pygame.joystick.Joystick = lambda index: Pad()
controller_support._button_mapping = lambda joy: {0: 1, 1: 2, 6: 8}
controller_support._button_mapping.cache_clear = lambda: None
commands, volumes, labels = [], [], []
compositor.sway_command = commands.append
compositor.get_volume = lambda: 50
compositor.set_volume = lambda value: volumes.append(value) or value
state = {"step": 0, "frames": 0}
def key(value):
    return pygame.event.Event(pygame.KEYDOWN, key=value)
def press(button):
    return pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=42, button=button)
original_get = pygame.event.get
def events(*args, **kwargs):
    result = original_get(*args, **kwargs)
    caller = inspect.currentframe().f_back
    g = caller.f_globals
    if caller.f_code.co_name != "<module>" or not g.get("running") or not g.get("icon_hitboxes"):
        return result
    state["frames"] += 1
    assert state["frames"] < 400, f"Stalled at step {state['step']}"
    step, overlay = state["step"], g["home_overlay"]
    selected = (g["cat_idx"], list(g["item_indices"]))
    shown = overlay is not None and overlay["fade"].progress >= 1
    event = None
    if step == 0:
        original = g["draw_shadow_text"]
        def record(surface, text, *args, **kwargs):
            if g["home_overlay"] is not None:
                labels.append(text)
            return original(surface, text, *args, **kwargs)
        g["draw_shadow_text"] = record
        state["selected"] = selected
        event = key(pygame.K_F12)
    elif step == 1 and shown:
        assert list(g["overlay_menus"]()) == [1, 2, 3]
        assert len(g["compositor_button_rects"]()) == 3
        assert g["compositor_selection"] == 1
        event = key(pygame.K_LEFT)
    elif step == 2:
        assert g["compositor_selection"] == 3, "navigation must wrap past the hidden Game menu"
        event = key(pygame.K_RIGHT)
    elif step == 3:
        assert g["compositor_selection"] == 1
        event = key(pygame.K_RETURN)
    elif step == 4 and g["compositor_submenu"] == 1:
        event = key(pygame.K_RETURN)
    elif step == 5:
        saved = os.listdir(os.path.join(sys.argv[1], "screenshots"))
        assert len(saved) == 1 and saved[0].endswith(".png"), saved
        event = key(pygame.K_ESCAPE)
    elif step == 6:
        event = key(pygame.K_RIGHT)
    elif step == 7:
        assert g["compositor_selection"] == 2
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                   pos=g["compositor_button_rects"]()[1].center)
    elif step == 8 and g["compositor_submenu"] == 2:
        event = key(pygame.K_LEFT)
    elif step == 9:
        assert volumes == [45]
        event = press(8)
    elif step == 10 and overlay is None:
        result.append(pygame.event.Event(pygame.JOYBUTTONUP, instance_id=42, button=8))
        assert selected == state["selected"] and g["modal_view"] is None
        event = press(8)
    elif step == 11 and shown:
        result.append(pygame.event.Event(pygame.JOYBUTTONUP, instance_id=42, button=8))
        event = press(2)
    elif step == 12 and overlay is None:
        g["compositor_request_toggle"](None, None)
        event = pygame.event.Event(pygame.USEREVENT)
    elif step == 13 and shown:
        g["last_input_time"] -= g["OVERLAY_IDLE_CLOSE_MS"]
        event = pygame.event.Event(pygame.USEREVENT)
    elif step == 14 and overlay is None:
        event = pygame.event.Event(pygame.QUIT)
    if event is not None:
        state["step"] += 1
        result.append(event)
    return result
pygame.event.get = events
runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
assert state["step"] == 15, state
assert not commands, commands
assert any("Battery" in text for text in labels) and "Capture" in labels
assert not {"Game", "Resume game", "Return to launcher", "Close game"} & set(labels), labels
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            app = root / "content" / "Games" / "example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            result = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(root)],
                cwd=root, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
                shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            prepare_power_test(root)
            result = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(root), "0"],
                cwd=root, capture_output=True, text=True, timeout=20,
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
                shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
        for right_presses, expected, label in ((0, "Shutting down", "Shut Down"),
                                              (1, "Restart requested", "Restart")):
            with self.subTest(screen=expected), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                prepare_power_test(root)
                result = subprocess.run(
                    [sys.executable, "-B", "-c", DRIVER, str(root), str(right_presses)],
                    cwd=root, capture_output=True, text=True, timeout=20,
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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
                        self.assertNotIn("Recent", observed["seen"])
                    else:
                        self.assertEqual(observed["launches"], 0)
                        self.assertNotIn(key, state["favorites"])
                        self.assertIn("Remove Favorite", observed["seen"])

    def test_recent_row_starts_most_recent_available_app(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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

    def test_hud_charging_bolt_and_radxa_temperature_warning_boundaries(self):
        driver = r'''
import builtins, inspect, io, os, pygame, runpy, sys
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import battery_monitor, cpu_profiles, warp_transition, wifi_status
from helpers.theme import color
cpu_profiles.is_radxa = lambda: False
warp_transition.play_warp = lambda *args, **kwargs: None
wifi_status.read_wifi_status = lambda: (False, None)
cases = [(69, "Discharging", False), (70, "Charging", False), (79, "Full", True),
         (80, None, True), (82, "Discharging", False), (None, None, False), (55, None, None),
         (56, "Unknown", None)]
state = {"phase": 0, "installed": False, "colors": {}, "bolts": set(), "questions": set()}
original_font = pygame.font.Font
class Font:
    def __init__(self, *args, **kwargs): self.font = original_font(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        if text == "?":
            state["questions"].add(cases[state["phase"]][0])
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name): return getattr(self.font, name)
pygame.font.Font = Font
def battery():
    _, status, plugged = cases[state["phase"]]
    return ({"percent": 50, "status": status, "external_power": plugged, "runtime_seconds": None}
            if status is not None else None)
battery_monitor.read_battery = battery
battery_monitor.read_external_power = lambda: cases[state["phase"]][2]
original_open = builtins.open
def open_file(path, *args, **kwargs):
    if str(path) == "/sys/class/thermal/thermal_zone0/temp":
        return io.StringIO("unreadable")
    return original_open(path, *args, **kwargs)
builtins.open = open_file
original_polygon = pygame.draw.polygon
def polygon(surface, shade, points, *args, **kwargs):
    if shade == color("specular") and len(points) == 6 and all(22 <= y <= 33 for x, y in points):
        g = inspect.currentframe().f_back.f_globals
        state["bolts"].add(str(g["cpu_temp_c"]))
    return original_polygon(surface, shade, points, *args, **kwargs)
pygame.draw.polygon = polygon
original_events = pygame.event.get
def events():
    result = original_events()
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or not g.get("running"):
        return result
    if not state["installed"]:
        original_update = g["update_hud_stats"]
        original_draw = g["draw_shadow_text"]
        def draw(surface, text, *args, **kwargs):
            if text.endswith("°C"):
                state["colors"]["None" if text == "--°C" else text[:-2]] = kwargs["color"]
            return original_draw(surface, text, *args, **kwargs)
        g["draw_shadow_text"] = draw
        def update():
            original_update()
            g["cpu_temp_c"] = cases[state["phase"]][0]
        g["update_hud_stats"] = update
        g["hud_last_update"] = -10000
        state["installed"] = True
    elif str(cases[state["phase"]][0]) in state["colors"]:
        state["phase"] += 1
        if state["phase"] == len(cases):
            g["shutdown_sfx"] = None
            result.append(pygame.event.Event(pygame.QUIT))
        else:
            state["colors"].pop(str(cases[state["phase"]][0]), None)
            g["hud_last_update"] = -10000
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["phase"] == len(cases), state
assert state["bolts"] == {"70", "79", "80"}, state
assert state["questions"] == {55}, state
expected = {"69": color("accent"), "70": (255, 165, 0), "79": (255, 165, 0),
            "80": (255, 64, 64), "82": (255, 64, 64), "None": color("text_muted"),
            "55": color("accent"), "56": color("accent")}
assert state["colors"] == expected, state
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepare_power_test(root)
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)], cwd=root,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Cannot read SoC temperature", result.stderr)

    def test_low_battery_warning_clears_when_plugged_in(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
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

    def test_critical_battery_defaults_to_dismiss_without_shutdown(self):
        driver = r"""
import os, runpy, sys, pygame
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import battery_monitor
battery_monitor.read_battery = lambda: {"percent": 3, "status": "Discharging",
    "runtime_seconds": None, "external_power": False}
state = {"warning": False, "dismissed": False, "shutdown": False}
font = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs): self.font = font(*args, **kwargs)
    def render(self, text, *args, **kwargs):
        if text == "CRITICAL BATTERY: 3%": state["warning"] = True
        return self.font.render(text, *args, **kwargs)
    def __getattr__(self, name): return getattr(self.font, name)
pygame.font.Font = RecordingFont
events = pygame.event.get
def next_events():
    result = events()
    if state["warning"] and not state["dismissed"]:
        state["dismissed"] = True
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
    elif state["dismissed"]:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = next_events
import subprocess
def unexpected_shutdown(*args, **kwargs):
    state["shutdown"] = True
    raise AssertionError("Unexpected shutdown")
subprocess.Popen = unexpected_shutdown
try: runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None): raise
assert state == {"warning": True, "dismissed": True, "shutdown": False}, state
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)], cwd=root,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_screensaver_wakes_on_button(self):
        driver = r"""
import inspect, os, runpy, sys, pygame
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import battery_monitor
battery_monitor.read_battery = lambda: None
state = {"idle": False, "shown": False, "awake": False, "resume": False}
events = pygame.event.get
def next_events():
    result = events()
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name == "<module>" and "is_screensaver" in g:
        if not state["idle"]:
            g["last_input_time"] = pygame.time.get_ticks() - 180001
            state["idle"] = True
        elif g["is_screensaver"] and not state["shown"]:
            state["shown"] = True
            class Resume:
                def play(self): state["resume"] = True
            g["resume_sfx"] = Resume()
            result.append(pygame.event.Event(pygame.JOYBUTTONDOWN, button=0))
        elif state["shown"] and not g["is_screensaver"]:
            state["awake"] = True
            result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = next_events
try: runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None): raise
assert all(state.values()), state
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)], cwd=root,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_critical_warning_interrupts_and_restores_compositor_views(self):
        driver = r"""
import inspect, os, runpy, sys, pygame
os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import battery_monitor
state = {"step": 0, "critical": False, "commands": []}
battery_monitor.read_battery = lambda: {"percent": 3 if state["step"] else 50,
    "status": "Discharging", "runtime_seconds": None, "external_power": False}
events = pygame.event.get
def next_events():
    result = events()
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or not g.get("running") or not g.get("icon_hitboxes"):
        return result
    if state["step"] == 0:
        g["compositor_view"] = sys.argv[2]
        from types import SimpleNamespace
        g["compositor_games"] = {"game": SimpleNamespace(closing=False, elapsed=lambda: 0)}
        g["compositor_active"] = "game"
        g["compositor_poll_games"] = lambda: None
        g["compositor_update_audio"] = lambda *a, **k: None
        g["draw_compositor_overlay"] = lambda: None
        g["compositor_launcher_command"] = lambda command: state["commands"].append(command)
        g["compositor_resume"] = lambda key: g.update(compositor_view="game")
        g["compositor_show_overlay"] = lambda: g.update(compositor_view="overlay")
        g["hud_last_update"] = -10000
        state["step"] = 1
    elif state["step"] == 1 and g["compositor_view"] == "critical":
        state["critical"] = True
        state["step"] = 2
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    elif state["step"] == 2 and g["compositor_view"] == sys.argv[2]:
        state["step"] = 3
        g["compositor_games"] = {}
        g["compositor_view"] = "home"
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = next_events
try: runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None): raise
assert state["step"] == 3 and state["critical"], state
assert any("width 800 height 480" in cmd for cmd in state["commands"]), state
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            for view in ("game", "overlay"):
                with self.subTest(view=view):
                    result = subprocess.run([sys.executable, "-B", "-c", driver, str(root), view],
                                            cwd=root, capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_first_boot_wizard_completes_and_focuses_default(self):
        driver = r"""
import inspect, json, os, runpy, sys, pygame
os.environ.update(SLABZERO_DESKTOP="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import cpu_profiles, battery_monitor, warp_transition
cpu_profiles.is_radxa = lambda: True
battery_monitor.read_battery = lambda: None
from src import setup_wizard
setup_wizard.service.scan_wifi = lambda: setup_wizard.service.WifiState([], "Offline", "Unavailable", True)
state = {"step": 0, "ticks": 0, "home_warps": 0}
original_warp = warp_transition.play_warp
def warp(screen, entering, **kwargs):
    if entering:
        assert state["step"] == 6
        state["home_warps"] += 1
    return original_warp(screen, entering, **kwargs)
warp_transition.play_warp = warp
events = pygame.event.get
def next_events():
    result = events()
    frame = inspect.currentframe().f_back
    g = frame.f_globals
    if frame.f_code.co_name != "<module>" or not g.get("running"):
        return result
    state["ticks"] += 1
    if state["ticks"] > 300:
        raise RuntimeError(f"Wizard stalled: {state}, wizard={g.get('wizard')}, notice={g.get('library_notice')}")
    wizard = g.get("wizard")
    key = None
    if wizard is not None:
        step = state["step"]
        if step == 0 and wizard.future is None:
            key = pygame.K_RETURN
        elif step == 1 and wizard.step == 1:
            key = pygame.K_RETURN
        elif step == 2 and wizard.step == 2:
            key = pygame.K_RETURN
        elif step == 3 and wizard.step == 2:
            key = pygame.K_RIGHT
        elif step == 4 and wizard.step == 2:
            key = pygame.K_DOWN
        elif step == 5 and wizard.step == 2:
            key = pygame.K_RETURN
        if key is not None:
            state["step"] += 1
            result.append(pygame.event.Event(pygame.KEYDOWN, key=key))
    elif state["step"] == 6 and g["system_config"].get("setup_completed"):
        assert g["categories"][g["cat_idx"]]["items"][g["item_indices"][g["cat_idx"]]]["name"] == "Example"
        if state["home_warps"]:
            state["step"] = 7
            result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = next_events
try: runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None): raise
assert state["step"] == 7 and state["home_warps"] == 1, state
settings = json.load(open(os.path.join(sys.argv[1], "config", "settings_config.json")))
assert settings["setup_completed"] and settings["default_app"].endswith("/example"), settings
"""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            shutil.copyfile(ROOT / "src/launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            (root / "src").mkdir()
            for name in ("setup_wizard.py", "settings_services.py", "osk.py"):
                shutil.copyfile(ROOT / "src" / name, root / "src" / name)
            app = root / "content/Games/example"
            app.mkdir(parents=True)
            (app / "app.json").write_text(json.dumps({"name": "Example", "exec": "example"}))
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)], cwd=root,
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
