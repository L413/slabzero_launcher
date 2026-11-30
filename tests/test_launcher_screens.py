import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]

DRIVER = r"""
import json
import os
import runpy
import sys
import pygame
import controller_support

os.environ["SLABZERO_PREVIEW"] = "1"
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
sys.path.insert(0, sys.argv[1])

state = {"seen": set(), "fps": False, "key": None, "index": 0,
         "transition": None, "injected": set(), "hotplug": set()}
steps = [pygame.K_DOWN, None]
for _ in range(int(sys.argv[2])):
    steps.extend((pygame.K_RIGHT, None))
steps.append(pygame.K_RETURN)

font_class = pygame.font.Font
class RecordingFont:
    def __init__(self, *args, **kwargs):
        self.font = font_class(*args, **kwargs)
    def render(self, text, *args, **kwargs):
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
                              "hotplug": sorted(state["hotplug"])}))
"""


class LauncherScreenTests(unittest.TestCase):
    def test_startup_fps_and_power_screens(self):
        for right_presses, expected in ((5, "Shutting down"), (6, "Restart requested")):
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
                self.assertIn("Closing the launcher", seen)
                self.assertTrue(any(text.endswith(" FPS") and text[:-4].isdigit() for text in seen), seen)
                self.assertEqual(observed["hotplug"], sorted(["Starting up", expected]))


if __name__ == "__main__":
    unittest.main()
