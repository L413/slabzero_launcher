import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]

DRIVER = r"""
import inspect
import json
import os
from pathlib import Path
import pygame
import runpy
import sys

os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import menu_sounds
state = {"step": 0, "frames": 0, "sounds": []}
class Sounds:
    def play(self, name): state["sounds"].append(name)
    def exit(self): state["sounds"].append("exit")
menu_sounds.MenuSounds = Sounds
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    view = inspect.currentframe().f_back.f_locals.get("view")
    if view is None:
        return result
    gallery = view.gallery
    state["frames"] += 1
    if state["frames"] > 150:
        raise RuntimeError(f"Gallery stalled at step {state['step']}")
    step = state["step"]
    if step == 0:
        assert [p.name for p in gallery.files] == ["20261202-2.png", "20261202-1.png"]
        event = pygame.event.Event(pygame.JOYHATMOTION, value=(1, 0))
    elif step == 1:
        assert gallery.selected == 1
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, button=0)
    elif step == 2:
        assert gallery.fullscreen
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_LEFT)
    elif step == 3:
        assert gallery.selected == 0 and gallery.fullscreen
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, button=1)
    elif step == 4:
        assert not gallery.fullscreen
        event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(145, 130))
    elif step == 5:
        assert gallery.selected == 1
        Path(sys.argv[1], "screenshots", "20261202-3.png").write_bytes(b"not an image")
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_r)
    elif step == 6:
        assert len(gallery.files) == 3 and gallery.selected == 2
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_LEFT)
    elif step == 7:
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_LEFT)
    elif step == 8:
        assert gallery.image is None and "Cannot open" in gallery.error
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, button=1)
    else:
        return result
    state["step"] += 1
    result.append(event)
    return result
pygame.event.get = events
runpy.run_path(os.path.join(sys.argv[1], "content", "System", "gallery", "app.py"), run_name="__main__")
print("RESULT:" + json.dumps(state))
"""

EMPTY_DRIVER = r"""
import inspect
import os
import pygame
import runpy
import sys
os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    view = inspect.currentframe().f_back.f_locals.get("view")
    if view is not None:
        gallery = view.gallery
        assert not gallery.files and not gallery.error
        result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    return result
pygame.event.get = events
runpy.run_path(os.path.join(sys.argv[1], "content", "System", "gallery", "app.py"), run_name="__main__")
print("EMPTY_OK")
"""

DELETE_DRIVER = r"""
import inspect
import os
from pathlib import Path
import pygame
import runpy
import sys
os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
state = {"step": 0}
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    view = inspect.currentframe().f_back.f_locals.get("view")
    if view is None:
        return result
    gallery = view.gallery
    screenshots = Path(sys.argv[1], "screenshots")
    if state["step"] == 0:
        assert len(gallery.files) == 2 and not gallery.confirm_delete
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_DELETE)
    elif state["step"] == 1:
        assert gallery.confirm_delete and (screenshots / "20261202-2.png").exists()
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)
    elif state["step"] == 2:
        assert not gallery.confirm_delete and len(gallery.files) == 2
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, button=2)
    elif state["step"] == 3:
        assert gallery.confirm_delete
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, button=1)
    elif state["step"] == 4:
        assert not gallery.confirm_delete and len(gallery.files) == 2
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, button=2)
    elif state["step"] == 5:
        assert gallery.confirm_delete
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, button=0)
    elif state["step"] == 6:
        assert not gallery.confirm_delete and len(gallery.files) == 1
        assert gallery.files[0].name == "20261202-1.png"
        assert not (screenshots / "20261202-2.png").exists()
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)
    else:
        return result
    state["step"] += 1
    result.append(event)
    return result
pygame.event.get = events
runpy.run_path(os.path.join(sys.argv[1], "content", "System", "gallery", "app.py"), run_name="__main__")
print("DELETE_OK")
"""

LAUNCHER_DRIVER = r"""
import inspect
import json
import os
import pygame
import runpy
import sys
os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import compositor
compositor.sync_game_audio = lambda sessions, audible: None
state = {"step": 0, "frames": 0, "launched": False, "game_still_running": False}
class Game:
    closing = False
    class Process:
        def poll(self): return None
    process = Process()
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or "compositor_games" not in frame.f_globals:
        return result
    g = frame.f_globals
    if not g.get("running"):
        return result
    state["frames"] += 1
    if state["frames"] > 200:
        raise RuntimeError(f"Launcher stalled at step {state['step']}")
    if state["step"] == 0 and g["icon_hitboxes"]:
        g["compositor_games"]["background"] = Game()
        def launch(item):
            raise AssertionError("Gallery must open inside the launcher")
        g["compositor_launch"] = launch
        result.append(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(266, 240)))
        state["step"] = 1
    elif state["step"] == 1 and g["modal_view"] == "menu":
        result.append(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(400, 202)))
        state["step"] = 2
    elif state["step"] == 2 and g["active_view"] is not None:
        state["launched"] = g["active_view_item"]["name"] == "Gallery"
        state["game_still_running"] = "background" in g["compositor_games"]
        g["compositor_games"].clear()
        result.append(pygame.event.Event(pygame.QUIT))
        state["step"] = 3
    elif (state["step"] == 3 and g["active_view"] is None
            and pygame.time.get_ticks() >= g["input_lockout_until"]):
        result.append(pygame.event.Event(pygame.QUIT))
        state["step"] = 4
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
print("RESULT:" + json.dumps(state))
"""

NO_SYSTEM_OVERLAY_DRIVER = r"""
import inspect
import os
import pygame
import runpy
import sys
os.environ.update(SLABZERO_COMPOSITOR="1", SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
sys.path.insert(0, sys.argv[1])
from helpers import compositor
compositor.sync_game_audio = lambda sessions, audible: None
state = {"step": 0, "commands": []}
class Session:
    item = {"category": "System", "name": "Gallery"}
    class Process:
        def poll(self): return None
    process = Process()
original_events = pygame.event.get
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name != "<module>" or not frame.f_globals.get("running"):
        return result
    g = frame.f_globals
    if state["step"] == 0:
        g["compositor_games"]["gallery"] = Session()
        g["compositor_active"] = "gallery"
        g["compositor_view"] = "game"
        g["compositor_launcher_command"] = state["commands"].append
        g["compositor_handle_events"]([
            pygame.event.Event(pygame.JOYBUTTONDOWN, button=g["OVERLAY_BUTTON"]),
            pygame.event.Event(pygame.WINDOWFOCUSGAINED),
        ])
        assert not state["commands"] and g["compositor_view"] == "game"
        g["compositor_request_toggle"](None, None)
        state["step"] = 1
    elif state["step"] == 1:
        assert not g["compositor_toggle_requested"]
        assert not state["commands"] and g["compositor_view"] == "game"
        g["compositor_games"].clear()
        g["compositor_view"] = "home"
        state["step"] = 2
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
assert state["step"] == 2
"""


class GalleryTests(unittest.TestCase):
    def prepare(self, root):
        shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
        app = root / "content" / "System" / "gallery"
        app.mkdir(parents=True)
        shutil.copyfile(ROOT / "content" / "System" / "gallery" / "app.py", app / "app.py")

    def test_launcher_started_gallery_warps_in_once(self):
        driver = r'''
import os, pygame, runpy, sys
os.environ.update(SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy", SLABZERO_LAUNCHER_PARENT="1")
sys.path.insert(0, sys.argv[1])
from helpers import warp_transition
warps = []
original = warp_transition.play_warp
def warp(screen, entering, fps=60):
    warps.append(entering)
    assert fps == 30
    original(screen, entering, fps=fps)
warp_transition.play_warp = warp
events = pygame.event.get
def get_events():
    result = events()
    assert not pygame.mouse.get_visible()
    if warps:
        result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = get_events
runpy.run_path(os.path.join(sys.argv[1], "content/System/gallery/app.py"), run_name="__main__")
assert warps == [True], warps
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.prepare(root)
            result = subprocess.run([sys.executable, "-B", "-c", driver, str(root)],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_gallery_browsing_refresh_and_unreadable_screenshot(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.prepare(root)
            screenshots = root / "screenshots"
            screenshots.mkdir()
            image_script = (
                "import pygame,sys; pygame.init(); "
                "s=pygame.Surface((20,10)); s.fill((10,80,150)); "
                "pygame.image.save(s,sys.argv[1]); pygame.image.save(s,sys.argv[2])"
            )
            env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
            subprocess.run([sys.executable, "-B", "-c", image_script,
                            str(screenshots / "20261202-1.png"), str(screenshots / "20261202-2.png")],
                           env=env, check=True, capture_output=True, timeout=10)
            before = (screenshots / "20261202-1.png").read_bytes()
            result = subprocess.run([sys.executable, "-B", "-c", DRIVER, str(root)],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('"step": 9', result.stdout)
            self.assertIn('"sounds": ["move", "minor_select", "move", "back", "move", "minor_select", "move", "move", "exit"]',
                          result.stdout)
            self.assertIn("Cannot open 20261202-3.png", result.stderr)
            self.assertEqual((screenshots / "20261202-1.png").read_bytes(), before)

    def test_missing_screenshot_directory_is_empty(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.prepare(root)
            result = subprocess.run([sys.executable, "-B", "-c", EMPTY_DRIVER, str(root)],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("EMPTY_OK", result.stdout)
            self.assertFalse((root / "screenshots").exists())

    def test_screenshot_delete_requires_confirmation_and_refreshes_gallery(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.prepare(root)
            screenshots = root / "screenshots"
            screenshots.mkdir()
            image_script = (
                "import pygame,sys; pygame.init(); "
                "s=pygame.Surface((20,10)); s.fill((10,80,150)); "
                "pygame.image.save(s,sys.argv[1]); pygame.image.save(s,sys.argv[2])"
            )
            env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
            subprocess.run([sys.executable, "-B", "-c", image_script,
                            str(screenshots / "20261202-1.png"), str(screenshots / "20261202-2.png")],
                           env=env, check=True, capture_output=True, timeout=10)
            result = subprocess.run([sys.executable, "-B", "-c", DELETE_DRIVER, str(root)],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("DELETE_OK", result.stdout)
            self.assertTrue((screenshots / "20261202-1.png").exists())
            self.assertFalse((screenshots / "20261202-2.png").exists())

    def test_gallery_can_launch_while_game_is_running(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.prepare(root)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            shutil.copyfile(ROOT / "content" / "System" / "gallery" / "app.json",
                            root / "content" / "System" / "gallery" / "app.json")
            result = subprocess.run([sys.executable, "-B", "-c", LAUNCHER_DRIVER, str(root)],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('"launched": true', result.stdout)
            self.assertIn('"game_still_running": true', result.stdout)

    def test_system_apps_do_not_open_game_overlay(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            self.prepare(root)
            shutil.copyfile(ROOT / "src" / "launcher.py", root / "launcher.py")
            result = subprocess.run([sys.executable, "-B", "-c", NO_SYSTEM_OVERLAY_DRIVER, str(root)],
                                    cwd=root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
