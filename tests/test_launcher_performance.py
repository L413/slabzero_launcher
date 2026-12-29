import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
DRIVER = r'''
import cProfile
import inspect
import json
import os
import pygame
import runpy
import sys
import time

sys.path.insert(0, sys.argv[1])
from helpers import cpu_profiles, warp_transition
cpu_profiles.is_radxa = lambda: False
warp_transition.play_warp = lambda *args, **kwargs: None
state = {"start": None, "cpu": 0, "frames": 0, "renders": 0, "scales": 0, "loads": 0, "rates": [],
         "moved": False}
original_clock = pygame.time.Clock
class Clock:
    def __init__(self):
        self.clock = original_clock()
    def tick(self, rate=0):
        if state["start"] is not None:
            state["rates"].append(rate)
        return self.clock.tick(rate)
    def __getattr__(self, name):
        return getattr(self.clock, name)
pygame.time.Clock = Clock
original_font = pygame.font.Font
class Font:
    def __init__(self, *args, **kwargs):
        self.font = original_font(*args, **kwargs)
    def render(self, *args, **kwargs):
        if state["start"] is not None:
            state["renders"] += 1
        return self.font.render(*args, **kwargs)
    def __getattr__(self, name):
        return getattr(self.font, name)
pygame.font.Font = Font
original_flip = pygame.display.flip
def flip():
    if state["start"] is not None:
        state["frames"] += 1
    return original_flip()
pygame.display.flip = flip
original_scale = pygame.transform.smoothscale
def scale(*args, **kwargs):
    if state["start"] is not None:
        state["scales"] += 1
    return original_scale(*args, **kwargs)
pygame.transform.smoothscale = scale
original_load = pygame.image.load
def load(*args, **kwargs):
    if state["start"] is not None:
        state["loads"] += 1
    return original_load(*args, **kwargs)
pygame.image.load = load
original_events = pygame.event.get
profiler = cProfile.Profile()
def events(*args, **kwargs):
    result = original_events(*args, **kwargs)
    frame = inspect.currentframe().f_back
    if frame.f_code.co_name == "show_transition_screen":
        return result
    if frame.f_code.co_name == "<module>" and frame.f_globals.get("running"):
        g = frame.f_globals
        if (state["start"] is None and not g["startup_music_pending"]
                and g["current_time"] - g["last_input_time"] >= 5500):
            state["start"] = time.monotonic()
            state["cpu_start"] = time.process_time()
            if sys.argv[2] == "blank":
                g["is_blanked"] = True
            profiler.enable()
        elif state["start"] is not None:
            elapsed = time.monotonic() - state["start"]
            if sys.argv[2] == "noise":
                result.append(pygame.event.Event(pygame.JOYAXISMOTION, axis=0, value=0.03))
            if sys.argv[2] == "input" and not state["moved"] and elapsed > 1:
                result.append(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT))
                state["moved"] = True
            if elapsed >= 4:
                profiler.disable()
                state["cpu"] = 100 * (time.process_time() - state["cpu_start"]) / elapsed
                state["elapsed"] = elapsed
                state["index"] = g["item_indices"][g["cat_idx"]]
                state["scroll"] = g["row_scroll_x"][g["cat_idx"]]
                g["shutdown_sfx"] = None
                result.append(pygame.event.Event(pygame.QUIT))
    return result
pygame.event.get = events
begun = time.monotonic()
try:
    runpy.run_path(os.path.join(sys.argv[1], "launcher.py"), run_name="__main__")
except SystemExit as error:
    if error.code not in (0, None):
        raise
if sys.argv[2] == "profile":
    import pstats
    pstats.Stats(profiler).strip_dirs().sort_stats("tottime").print_stats(18)
print("RESULT:" + json.dumps(state))
'''


class LauncherPerformanceTests(unittest.TestCase):
    def run_launcher(self, mode, root=ROOT):
        env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy",
                   SLABZERO_DESKTOP="1", PYGAME_HIDE_SUPPORT_PROMPT="1")
        result = subprocess.run([sys.executable, "-B", "-c", DRIVER, str(root), mode],
                                cwd=root, env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(next(line[7:] for line in result.stdout.splitlines() if line.startswith("RESULT:")))

    def test_idle_rendering_is_paced_and_reuses_text_images_and_scaling(self):
        result = self.run_launcher("idle")
        self.assertLessEqual(result["frames"], result["elapsed"] * 6 + 2, result)
        self.assertIn(5, result["rates"], result)
        self.assertLessEqual(max(result["rates"]), 30, result)
        self.assertLess(result["renders"], 100, result)
        self.assertEqual(result["scales"], 0, result)
        self.assertEqual(result["loads"], 0, result)

    def test_idle_input_wakes_scrolling_and_settles_at_the_exact_target(self):
        result = self.run_launcher("input")
        self.assertEqual(result["index"], 1, result)
        self.assertEqual(result["scroll"], 150, result)
        self.assertIn(30, result["rates"], result)
        self.assertLessEqual(max(result["rates"]), 30, result)

    def test_blanked_display_is_presented_once_not_every_idle_iteration(self):
        result = self.run_launcher("blank")
        self.assertLessEqual(result["frames"], 2, result)

    def test_controller_deadzone_noise_does_not_keep_idle_rendering_at_active_fps(self):
        result = self.run_launcher("noise")
        self.assertLessEqual(result["frames"], result["elapsed"] * 6 + 2, result)
        self.assertEqual(result["index"], 0, result)

    def test_saved_limits_are_used_for_actual_idle_and_active_clock_ticks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copyfile(ROOT / "src/launcher.py", root / "launcher.py")
            shutil.copytree(ROOT / "helpers", root / "helpers", ignore=shutil.ignore_patterns("__pycache__"))
            (root / "config").mkdir()
            (root / "config/settings_config.json").write_text(
                json.dumps({"idle_fps": 7, "launcher_fps": 37}))
            for index in range(2):
                game = root / "content/Games" / str(index)
                game.mkdir(parents=True)
                (game / "app.json").write_text(json.dumps({"name": f"Game {index}", "exec": "example"}))
            result = self.run_launcher("input", root)
            self.assertEqual(set(result["rates"]), {7, 37}, result)
            self.assertEqual(result["scroll"], 150, result)
