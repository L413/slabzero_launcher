import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pygame

from helpers.aero_theme import AeroBackground
from helpers.battery_monitor import format_runtime, is_low_battery, read_battery
from helpers.library_state import load_library_state, save_library_state
from helpers.storage_stats import scan_storage


class AeroBackgroundTests(unittest.TestCase):
    def test_wave_lines_move_between_frames(self):
        background = AeroBackground(800, 480)
        background.bubbles = []
        frames = []
        for tick in (0, 1200):
            surface = pygame.Surface((800, 480))
            with patch("helpers.aero_theme.pygame.time.get_ticks", return_value=tick):
                background.draw(surface)
            frames.append(pygame.image.tostring(surface, "RGB"))

        self.assertNotEqual(frames[0], frames[1])


class BatteryTests(unittest.TestCase):
    def test_discharge_estimate_and_warning_threshold(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            battery = Path(temp_dir) / "BAT0"
            battery.mkdir()
            for name, value in {
                "type": "Battery", "capacity": "15", "status": "Discharging",
                "energy_now": "6000000", "power_now": "4000000",
            }.items():
                (battery / name).write_text(value)
            reading = read_battery(temp_dir)
            self.assertEqual(reading["runtime_seconds"], 5400)
            self.assertEqual(format_runtime(reading["runtime_seconds"]), "1h 30m")
            self.assertTrue(is_low_battery(reading))
            (battery / "capacity").write_text("16")
            self.assertFalse(is_low_battery(read_battery(temp_dir)))
            (battery / "capacity").write_text("15")
            (battery / "status").write_text("Charging")
            reading = read_battery(temp_dir)
            self.assertIsNone(reading["runtime_seconds"])
            self.assertFalse(is_low_battery(reading))
            (battery / "status").write_text("Discharging")
            adapter = Path(temp_dir) / "AC"
            adapter.mkdir()
            (adapter / "type").write_text("Mains")
            (adapter / "online").write_text("1")
            reading = read_battery(temp_dir)
            self.assertFalse(is_low_battery(reading))
            self.assertIsNone(reading["runtime_seconds"])

    def test_unavailable_runtime_and_invalid_battery(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            battery = Path(temp_dir) / "BAT0"
            battery.mkdir()
            for name, value in {
                "type": "Battery", "capacity": "10", "status": "Discharging",
                "charge_now": "4000", "current_now": "0",
            }.items():
                (battery / name).write_text(value)
            reading = read_battery(temp_dir)
            self.assertIsNone(reading["runtime_seconds"])
            self.assertTrue(is_low_battery(reading))
            (battery / "current_now").write_text("-2000")
            self.assertEqual(read_battery(temp_dir)["runtime_seconds"], 7200)
            (battery / "capacity").write_text("invalid")
            self.assertIsNone(read_battery(temp_dir))


class LibraryStateTests(unittest.TestCase):
    def test_round_trip_and_invalid_data_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "library.json")
            state = load_library_state(path)
            state["favorites"].append("game")
            state["recent"]["game"] = 123.0
            save_library_state(path, state)
            self.assertEqual(load_library_state(path), state)
            Path(path).write_text("{broken")
            with self.assertRaises(ValueError):
                load_library_state(path)
            self.assertEqual(Path(path).read_text(), "{broken")

    def test_failed_save_preserves_previous_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "library.json")
            original = {"favorites": ["game"], "recent": {}}
            save_library_state(path, original)
            with patch("helpers.library_state.os.replace", side_effect=PermissionError("read-only")):
                with self.assertRaises(PermissionError):
                    save_library_state(path, {"favorites": [], "recent": {}})
            self.assertEqual(load_library_state(path), original)
            self.assertEqual(os.listdir(temp_dir), ["library.json"])


class StorageTests(unittest.TestCase):
    def test_sorted_sizes_include_saves_and_exclude_system(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            for category, name, size in (("Games", "Small", 5), ("Games", "Big", 100),
                                         ("System", "Utility", 1000)):
                app = root / category / name
                app.mkdir(parents=True)
                (app / "app.json").write_text(json.dumps({"name": name}))
                (app / "saves").mkdir()
                (app / "saves" / "data.bin").write_bytes(b"x" * size)
            games, errors = scan_storage([str(root)])
            self.assertEqual(errors, [])
            self.assertEqual([game["name"] for game in games], ["Big", "Small"])
            self.assertEqual(games[0]["bytes"], 100 + (root / "Games" / "Big" / "app.json").stat().st_size)

    def test_unreadable_file_reports_incomplete_size(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            app = Path(temp_dir) / "Games" / "Broken"
            app.mkdir(parents=True)
            (app / "app.json").write_text('{"name": "Broken"}')
            missing = app / "data"
            missing.write_bytes(b"data")
            original_stat = os.stat

            def failing_stat(path, *args, **kwargs):
                if os.fspath(path) == str(missing):
                    raise PermissionError("test inaccessible file")
                return original_stat(path, *args, **kwargs)

            with patch("helpers.storage_stats.os.stat", side_effect=failing_stat):
                games, errors = scan_storage([temp_dir])
            self.assertTrue(games[0]["incomplete"])
            self.assertTrue(any("test inaccessible file" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
