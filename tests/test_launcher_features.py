import json
import math
import struct
from concurrent.futures import Future
from contextlib import redirect_stderr
from datetime import datetime
from fractions import Fraction
import io
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import pygame

from helpers.aero_theme import AeroBackground, night_active
from helpers.battery_monitor import DischargeEstimator, format_runtime, is_low_battery, read_battery
from helpers.library_state import load_library_state, save_library_state
from helpers.storage_stats import scan_storage
from helpers.theme import color, load_theme
from helpers.visual_preview import VideoAsset, VideoPreview, VisualPreview, decode_preview


class AeroBackgroundTests(unittest.TestCase):
    def test_mp4_without_pyav_falls_back_and_reports_error(self):
        errors = io.StringIO()
        with patch.dict(sys.modules, {"av": None}), redirect_stderr(errors):
            video = VideoPreview(Path("preview.mp4"), 32)
            video.thread.join(timeout=3)
        self.assertFalse(video.thread.is_alive())
        self.assertTrue(video.failed.is_set())
        self.assertIsNone(video.take_frame())
        self.assertIn("python3-av", errors.getvalue())

    def test_mp4_with_unsupported_codec_falls_back_and_reports_error(self):
        container = MagicMock()
        container.__enter__.return_value.streams.video = [SimpleNamespace(codec_context=None)]
        fake_av = SimpleNamespace(open=lambda _path: container)
        errors = io.StringIO()
        with patch.dict(sys.modules, {"av": fake_av}), redirect_stderr(errors):
            video = VideoPreview(Path("preview.mp4"), 32)
            video.thread.join(timeout=3)
        self.assertFalse(video.thread.is_alive())
        self.assertTrue(video.failed.is_set())
        self.assertIsNone(video.take_frame())
        self.assertIn("codec is unsupported", errors.getvalue())

    def test_theme_validation_and_configurable_menu_color(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "theme.json"
            colors = json.loads((Path(__file__).resolve().parents[1] / "helpers/theme.json").read_text())
            colors["text_on_accent"] = [12, 34, 56]
            path.write_text(json.dumps(colors))
            self.assertEqual(load_theme(path)["text_on_accent"], (12, 34, 56))
            del colors["text"]
            path.write_text(json.dumps(colors))
            with self.assertRaises(ValueError):
                load_theme(path)
        self.assertEqual(len(color("text_on_accent")), 3)

    def test_animated_preview_decodes_frames_and_missing_asset_falls_back(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow unavailable")
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(decode_preview(directory, 120), [])
            images = [Image.new("RGB", (20, 10), value) for value in ("red", "blue")]
            images[0].save(Path(directory) / "preview.gif", save_all=True,
                           append_images=images[1:], duration=[100, 150], loop=0)
            frames = decode_preview(directory, 120)
            self.assertEqual([frame[2] for frame in frames], [100, 150])
            self.assertNotEqual(frames[0][0], frames[1][0])

    def test_preview_waits_then_fades_and_loops(self):
        red = bytes((255, 0, 0, 255)) * 4
        blue = bytes((0, 0, 255, 255)) * 4
        future = Future()
        future.set_result([(red, (2, 2), 100), (blue, (2, 2), 100)])
        preview = VisualPreview(8)
        try:
            with patch.object(preview.worker, "submit", return_value=future) as submit:
                preview.update("/game", 0)
                preview.update("/game", 1500)
                submit.assert_not_called()
                preview.update("/game", 1501)
                submit.assert_called_once()
                preview.update("/game", 1502)
                preview.update("/game", 1503)
                canvas = pygame.Surface((8, 8), pygame.SRCALPHA)
                preview.draw(canvas, (4, 4), 1902)
                self.assertEqual(canvas.get_at((4, 4))[:3], (255, 0, 0))
                canvas.fill((0, 0, 0, 0))
                preview.draw(canvas, (4, 4), 2002)
                self.assertEqual(canvas.get_at((4, 4))[:3], (0, 0, 255))
        finally:
            preview.close()

    def test_video_preview_waits_five_seconds_after_focus(self):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first"
            second = Path(directory) / "second"
            first.mkdir()
            second.mkdir()
            (first / "preview.mp4").touch()
            (second / "preview.mp4").touch()
            preview = VisualPreview(8)
            try:
                with patch.object(preview.worker, "submit", return_value=Future()) as submit:
                    preview.update(str(first), 0)
                    preview.update(str(first), 4999)
                    submit.assert_not_called()
                    preview.update(str(first), 5000)
                    submit.assert_called_once_with(decode_preview, str(first), (8, 8))
            finally:
                preview.close()
            preview = VisualPreview(8)
            try:
                with patch.object(preview.worker, "submit", return_value=Future()) as submit:
                    preview.update(str(first), 0)
                    preview.update(str(second), 4000)
                    preview.update(str(second), 8999)
                    submit.assert_not_called()
                    preview.update(str(second), 9000)
                    submit.assert_called_once_with(decode_preview, str(second), (8, 8))
            finally:
                preview.close()

    def test_preview_fades_out_across_the_background_after_focus_changes(self):
        red = bytes((255, 0, 0, 255)) * 64
        future = Future()
        future.set_result([(red, (8, 8), 100)])
        preview = VisualPreview((8, 8))
        try:
            with patch.object(preview.worker, "submit", return_value=future):
                preview.update("/game", 0)
                preview.update("/game", 1501)
                preview.update("/game", 1502)
                canvas = pygame.Surface((8, 8), pygame.SRCALPHA)
                preview.draw(canvas, (4, 4), 1902)
                self.assertEqual(canvas.get_at((0, 0))[:3], (255, 0, 0))
                preview.update("/other", 1902)
                canvas.fill((0, 0, 0, 0))
                preview.draw(canvas, (4, 4), 2002)
                self.assertGreater(canvas.get_at((0, 0)).a, 0)
                preview.draw(canvas, (4, 4), 2102)
                self.assertIsNone(preview.fading_frame)
        finally:
            preview.close()

    def test_video_letterboxing_fades_with_the_preview(self):
        for dimensions, bar in (((8, 4), (4, 0)), ((4, 8), (0, 4))):
            with self.subTest(dimensions=dimensions):
                preview = VisualPreview((8, 8))
                try:
                    raw = bytes((255, 0, 0, 255)) * (dimensions[0] * dimensions[1])
                    preview.focus = "/game"
                    preview.video_frame = preview.prepare_video_frame(raw, dimensions)
                    preview.fade_start = 0
                    canvas = pygame.Surface((8, 8))
                    canvas.fill((255, 255, 255))
                    preview.draw(canvas, (4, 4), 400)
                    self.assertEqual(canvas.get_at(bar)[:3], (0, 0, 0))
                    self.assertEqual(canvas.get_at((4, 4))[:3], (255, 0, 0))
                    preview.update(None, 400)
                    canvas.fill((255, 255, 255))
                    preview.draw(canvas, (4, 4), 500)
                    self.assertTrue(120 <= canvas.get_at(bar).r <= 135)
                    canvas.fill((255, 255, 255))
                    preview.draw(canvas, (4, 4), 600)
                    self.assertEqual(canvas.get_at(bar)[:3], (255, 255, 255))
                finally:
                    preview.close()

    def test_night_schedule_spans_midnight(self):
        settings = {"night_mode": True, "night_start": "22:00", "night_end": "07:00"}
        self.assertTrue(night_active(settings, datetime(2026, 1, 1, 23)))
        self.assertTrue(night_active(settings, datetime(2026, 1, 1, 6, 59)))
        self.assertFalse(night_active(settings, datetime(2026, 1, 1, 7)))
        settings["night_mode"] = False
        self.assertFalse(night_active(settings, datetime(2026, 1, 1, 23)))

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


@unittest.skipUnless(importlib.util.find_spec("av"), "PyAV unavailable")
class VideoPreviewTests(unittest.TestCase):
    @staticmethod
    def write_video(path, colors, rate):
        import av
        with av.open(str(path), mode="w") as output:
            stream = output.add_stream("mpeg4", rate=rate)
            stream.width, stream.height, stream.pix_fmt = 16, 16, "yuv420p"
            for rgb in colors:
                frame = av.VideoFrame(16, 16, "rgb24")
                frame.planes[0].update(bytes(rgb) * 256)
                for packet in stream.encode(frame):
                    output.mux(packet)
            for packet in stream.encode():
                output.mux(packet)

    def test_mp4_duration_limit_includes_80_seconds(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preview.mp4"
            self.write_video(path, [(255, 0, 0)] * 80, 1)
            self.assertIsInstance(decode_preview(directory, 120), VideoAsset)
            video = VideoPreview(path, 120)
            try:
                deadline = time.monotonic() + 3
                frame = None
                while frame is None and not video.failed.is_set() and time.monotonic() < deadline:
                    frame = video.take_frame()
                    time.sleep(0.01)
                self.assertIsNotNone(frame)
                self.assertFalse(video.failed.is_set())
            finally:
                video.stop()
                video.thread.join(timeout=3)
            self.assertFalse(video.thread.is_alive())

            self.write_video(path, [(255, 0, 0)] * 81, 1)
            errors = io.StringIO()
            with redirect_stderr(errors):
                video = VideoPreview(path, 120)
                video.thread.join(timeout=3)
            self.assertFalse(video.thread.is_alive())
            self.assertTrue(video.failed.is_set())
            self.assertIsNone(video.take_frame())
            self.assertIn("exceeds 80 seconds", errors.getvalue())

    def test_mp4_audio_crossfades_and_stops_on_focus_change(self):
        import av
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preview.mp4"
            with av.open(str(path), mode="w") as output:
                video_stream = output.add_stream("mpeg4", rate=5)
                video_stream.width, video_stream.height, video_stream.pix_fmt = 16, 16, "yuv420p"
                audio_stream = output.add_stream("aac", rate=44100)
                audio_stream.layout = "mono"
                for rgb in ((255, 0, 0), (0, 0, 255)):
                    frame = av.VideoFrame(16, 16, "rgb24")
                    frame.planes[0].update(bytes(rgb) * 256)
                    for packet in video_stream.encode(frame):
                        output.mux(packet)
                for packet in video_stream.encode():
                    output.mux(packet)
                for offset in range(0, 17640, 1024):
                    count = min(1024, 17640 - offset)
                    frame = av.AudioFrame(format="fltp", layout="mono", samples=count)
                    frame.sample_rate = 44100
                    frame.time_base = Fraction(1, 44100)
                    frame.pts = offset
                    samples = [0.2 * math.sin(2 * math.pi * 440 * (offset + i) / 44100)
                               for i in range(count)]
                    frame.planes[0].update(struct.pack(f"{count}f", *samples))
                    for packet in audio_stream.encode(frame):
                        output.mux(packet)
                for packet in audio_stream.encode():
                    output.mux(packet)

            already_initialized = pygame.mixer.get_init()
            if not already_initialized:
                pygame.mixer.init(44100, -16, 2, 512)
                self.addCleanup(pygame.mixer.quit)
            channel = pygame.mixer.Channel(0)
            pygame.mixer.music.set_volume(0.23)
            preview = VisualPreview((32, 16), channel, bgm_volume=0.23)
            try:
                started = time.monotonic()
                preview.update(directory, 0)
                preview.update(directory, 5000)
                while preview.audio_sound is None and time.monotonic() - started < 5:
                    now = 5000 + int((time.monotonic() - started) * 1000)
                    preview.update(directory, now)
                    time.sleep(0.01)
                self.assertIsNotNone(preview.audio_sound)
                self.assertTrue(channel.get_busy())
                self.assertAlmostEqual(preview.audio_sound.get_length(), 0.4, delta=0.05)
                self.assertTrue(any(preview.audio_sound.get_raw()))
                preview.update(directory, now + 400)
                self.assertAlmostEqual(pygame.mixer.music.get_volume(), 0, delta=0.01)
                canvas = pygame.Surface((32, 16), pygame.SRCALPHA)
                preview.draw(canvas, (16, 8), now + 400)
                self.assertEqual(canvas.get_at((0, 8)), (0, 0, 0, 255))
                self.assertGreater(canvas.get_at((8, 0)).a, 0)
                video = preview.video
                time.sleep(0.35)
                self.assertAlmostEqual(channel.get_volume(), 0.5, delta=0.02)
                preview.update(None, now + 401)
                self.assertIsNone(preview.audio_sound)
                self.assertTrue(preview.music_controlled)
                self.assertTrue(channel.get_busy())
                preview.update(None, now + 601)
                self.assertAlmostEqual(pygame.mixer.music.get_volume(), 0.23, delta=0.02)
                deadline = time.monotonic() + 0.75
                while channel.get_busy() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertFalse(channel.get_busy())
                video.thread.join(timeout=3)
                self.assertFalse(video.thread.is_alive())
            finally:
                preview.close()
                channel.stop()

    def test_stopping_during_silent_start_cannot_leave_audio_looping(self):
        if not pygame.mixer.get_init():
            pygame.mixer.init(44100, -16, 2, 512)
            self.addCleanup(pygame.mixer.quit)
        channel = pygame.mixer.Channel(0)
        sound = pygame.mixer.Sound(buffer=bytes(17640 * 4))
        preview = VisualPreview(32, channel)
        try:
            channel.play(sound, loops=-1, fade_ms=200)
            preview.audio_sound = sound
            preview.clear_preview(0)
            self.assertFalse(channel.get_busy())
        finally:
            channel.stop()
            preview.close()

    def test_invalid_mp4_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preview.mp4"
            path.write_bytes(b"not an mp4")
            errors = io.StringIO()
            with redirect_stderr(errors):
                video = VideoPreview(path, 32)
                video.thread.join(timeout=3)
            self.assertFalse(video.thread.is_alive())
            self.assertTrue(video.failed.is_set())
            self.assertIsNone(video.take_frame())
            self.assertIn("Preview unavailable", errors.getvalue())

    def test_mp4_loops_and_stops_when_focus_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            self.write_video(Path(directory) / "preview.mp4", [(255, 0, 0), (0, 0, 255)], 5)
            preview = VisualPreview(32)
            seen = []
            started = time.monotonic()
            try:
                preview.update(directory, 0)
                preview.update(directory, 5000)
                deadline = started + 3
                previous = None
                while time.monotonic() < deadline and len(seen) < 3:
                    now = 5000 + int((time.monotonic() - started) * 1000)
                    preview.update(directory, now)
                    if preview.video_frame is not None:
                        pixel = preview.video_frame.get_at((16, 16))
                        current = "red" if pixel.r > pixel.b else "blue"
                        if current != previous:
                            seen.append(current)
                            previous = current
                    time.sleep(0.01)
                self.assertEqual(seen, ["red", "blue", "red"])
                video = preview.video
                preview.update(None, now)
                self.assertIsNone(preview.video_frame)
                video.thread.join(timeout=3)
                self.assertFalse(video.thread.is_alive())
            finally:
                preview.close()


class BatteryTests(unittest.TestCase):
    def test_rolling_discharge_resets_when_charging_or_soc_rises(self):
        estimator = DischargeEstimator()
        battery = {"percent": 50, "status": "Discharging", "external_power": False}
        self.assertIsNone(estimator.update(battery, 0))
        battery["percent"] = 49
        self.assertEqual(estimator.update(battery, 120), 5880)
        battery["external_power"] = True
        self.assertIsNone(estimator.update(battery, 180))
        battery["external_power"] = False
        self.assertIsNone(estimator.update(battery, 240))
        battery["percent"] = 50
        self.assertIsNone(estimator.update(battery, 360))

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
