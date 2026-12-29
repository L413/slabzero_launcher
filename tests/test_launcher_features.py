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

from helpers.app_icons import AppIconLoader, cached_icon_scale, draw_visible_icon
from helpers.aero_theme import AeroBackground, copy_frame_to_display, draw_glass_row, night_active
from helpers.battery_monitor import DischargeEstimator, format_runtime, is_low_battery, read_battery
from helpers.library_state import load_library_state, save_library_state
from helpers.storage_stats import scan_storage
from helpers.theme import color, load_theme
from helpers.visual_preview import VideoAsset, VideoPreview, VisualPreview, decode_preview
from helpers import warp_transition
from helpers.warp_transition import WarpPresenter, draw_warp, play_warp


class WarpTransitionTests(unittest.TestCase):
    def test_warp_endpoints_are_black_and_original_frame(self):
        frame = pygame.Surface((80, 48))
        frame.fill((30, 80, 120))
        screen = pygame.Surface((80, 48))
        for entering, progress, expected in ((True, 0, (0, 0, 0)), (True, 1, (30, 80, 120)),
                                             (False, 0, (30, 80, 120)), (False, 1, (0, 0, 0))):
            with self.subTest(entering=entering, progress=progress):
                draw_warp(screen, frame, progress, entering)
                self.assertEqual(screen.get_at((40, 24))[:3], expected)

    @unittest.skipIf(warp_transition.np is None, "NumPy unavailable")
    def test_warp_uses_downsampled_vectorized_remap(self):
        frame = pygame.Surface((120, 80))
        frame.fill((30, 80, 120))
        pygame.draw.rect(frame, (250, 80, 30), (10, 5, 25, 70))
        pygame.draw.rect(frame, (20, 230, 160), (60, 10, 45, 50))
        outgoing = pygame.Surface(frame.get_size())
        incoming = pygame.Surface(frame.get_size())
        with patch.object(pygame.surfarray, "make_surface", wraps=pygame.surfarray.make_surface) as make_surface:
            draw_warp(outgoing, frame, 0.5, entering=False)
            self.assertEqual(make_surface.call_count, 1)
            self.assertEqual(make_surface.call_args.args[0].shape, (120, 80, 3))
        draw_warp(incoming, frame, 0.5, entering=True)
        self.assertNotEqual(pygame.image.tobytes(outgoing, "RGB"), pygame.image.tobytes(incoming, "RGB"))
        self.assertNotEqual(pygame.image.tobytes(outgoing, "RGB"), pygame.image.tobytes(frame, "RGB"))

    def test_intermediate_warp_frames_cover_all_edges(self):
        frame = pygame.Surface((800, 480))
        frame.fill((255, 255, 255))
        screen = pygame.Surface(frame.get_size())
        for use_numpy in (False, True):
            if use_numpy and warp_transition.np is None:
                continue
            with patch.object(warp_transition, "np", warp_transition.np if use_numpy else None):
                renderer = warp_transition._RadialWarp(frame)
                for center in (None, (266, 240), (0, 0), (800, 480)):
                    for entering in (False, True):
                        for step in range(1, 100):
                            with self.subTest(numpy=use_numpy, center=center, entering=entering, step=step):
                                renderer.draw(screen, step / 100, entering, center)
                                uncovered = pygame.mask.from_threshold(screen, (0, 0, 0), (1, 1, 1, 255))
                                self.assertEqual(uncovered.count(), 0)

    @unittest.skipIf(warp_transition.np is None, "NumPy unavailable")
    def test_warp_applies_spatial_ripple(self):
        frame = pygame.Surface((120, 80))
        frame.fill((30, 80, 120))
        for x in range(0, 120, 10):
            pygame.draw.line(frame, (255, 255, 255), (x, 0), (x, 79), 2)
        rippled = pygame.Surface(frame.get_size())
        flat = pygame.Surface(frame.get_size())
        draw_warp(rippled, frame, 0.5, entering=False)
        with patch("helpers.warp_transition.np.sin", return_value=0):
            draw_warp(flat, frame, 0.5, entering=False)
        self.assertNotEqual(pygame.image.tobytes(rippled, "RGB"), pygame.image.tobytes(flat, "RGB"))

    @unittest.skipIf(warp_transition.np is None, "NumPy unavailable")
    def test_radial_remap_interpolates_subpixel_positions(self):
        frame = pygame.Surface((200, 120))
        frame.fill((0, 0, 0))
        pygame.draw.rect(frame, (255, 255, 255), (100, 0, 100, 120))
        renderer = warp_transition._RadialWarp(frame)
        screen = pygame.Surface(frame.get_size())
        with patch.object(pygame.surfarray, "make_surface", wraps=pygame.surfarray.make_surface) as make_surface:
            renderer.draw(screen, 0.5, False)
            pixels = make_surface.call_args.args[0]
        self.assertTrue(((pixels > 0) & (pixels < 255)).any())

    @unittest.skipIf(warp_transition.np is None, "NumPy unavailable")
    def test_radial_wave_peak_displacement_is_reduced(self):
        frame = pygame.Surface((200, 120))
        renderer = warp_transition._RadialWarp(frame)
        screen = pygame.Surface(frame.get_size())
        with patch.object(warp_transition.np, "sin", return_value=0), \
             patch.object(warp_transition.np, "clip", wraps=warp_transition.np.clip) as clipped:
            renderer.draw(screen, 0.5, False)
            flat_x = clipped.call_args_list[0].args[0].copy()
        with patch.object(warp_transition.np, "sin", return_value=1), \
             patch.object(warp_transition.np, "clip", wraps=warp_transition.np.clip) as clipped:
            renderer.draw(screen, 0.5, False)
            ripple_x = clipped.call_args_list[0].args[0].copy()
        displacement = warp_transition.np.max(warp_transition.np.abs(ripple_x - flat_x))
        self.assertAlmostEqual(float(displacement), 1.5, delta=0.02)

    @unittest.skipIf(warp_transition.np is None, "NumPy unavailable")
    def test_radial_grid_and_source_are_reused(self):
        frame = pygame.Surface((800, 480))
        renderer = warp_transition._RadialWarp(frame)
        screen = pygame.Surface(frame.get_size())
        with patch.object(warp_transition.np, "hypot", side_effect=AssertionError("grid rebuilt")), \
             patch.object(pygame.surfarray, "array3d", side_effect=AssertionError("source reloaded")):
            renderer.draw(screen, 0.3, False)
            renderer.draw(screen, 0.6, False)
        self.assertIs(renderer.grid, warp_transition._radial_grid(200, 120))

    @unittest.skipIf(warp_transition.np is None, "NumPy unavailable")
    def test_radial_wave_travels_outward(self):
        frame = pygame.Surface((200, 120))
        renderer = warp_transition._RadialWarp(frame)
        screen = pygame.Surface(frame.get_size())
        with patch.object(warp_transition.np, "sin", wraps=warp_transition.np.sin) as sine:
            renderer.draw(screen, 0.3, False)
            first = sine.call_args.args[0].copy()
            renderer.draw(screen, 0.6, False)
            second = sine.call_args.args[0].copy()
        warp_transition.np.testing.assert_allclose(second - first, -0.3 * math.tau * 1.1, atol=1e-5)

    def test_fallback_without_numpy(self):
        frame = pygame.Surface((80, 48))
        frame.fill((30, 80, 120))
        screen = pygame.Surface(frame.get_size())
        with patch.object(warp_transition, "np", None), \
             patch.object(pygame.surfarray, "array3d", side_effect=AssertionError("NumPy used")):
            renderer = warp_transition._RadialWarp(frame)
            renderer.draw(screen, 0.5, entering=False)
            self.assertEqual(screen.get_at((0, 24))[:3], (30, 80, 120))
            renderer.draw(screen, 1.0, entering=True)
            self.assertEqual(pygame.image.tobytes(screen, "RGB"), pygame.image.tobytes(frame, "RGB"))

    def test_module_imports_without_numpy(self):
        spec = importlib.util.spec_from_file_location("warp_without_numpy", warp_transition.__file__)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"numpy": None}):
            spec.loader.exec_module(module)
            self.assertIsNone(module.np)
            frame = pygame.Surface((80, 48))
            frame.fill((30, 80, 120))
            screen = pygame.Surface(frame.get_size())
            module.draw_warp(screen, frame, 0.5, entering=False)
            self.assertEqual(screen.get_at((0, 24))[:3], (30, 80, 120))

    def test_warp_has_no_ghosts_or_dependency_on_previous_frame(self):
        frame = pygame.Surface((80, 48))
        frame.fill((0, 0, 255))
        pygame.draw.rect(frame, (255, 0, 0), (10, 4, 25, 30))
        screen = pygame.Surface(frame.get_size())
        screen.fill((255, 0, 255))
        draw_warp(screen, frame, 0.5, entering=False)
        first = pygame.image.tobytes(screen, "RGB")
        screen.fill((0, 255, 0))
        draw_warp(screen, frame, 0.5, entering=False)
        self.assertEqual(pygame.image.tobytes(screen, "RGB"), first)

    def test_warp_duration_and_clean_final_frame(self):
        for entering in (False, True):
            with self.subTest(entering=entering):
                screen = pygame.Surface((80, 48))
                screen.fill((30, 80, 120))
                original = pygame.image.tobytes(screen, "RGB")
                with patch("helpers.warp_transition.pygame.time.get_ticks", side_effect=[0, 0, 130, 260]), \
                     patch("helpers.warp_transition.pygame.time.Clock"), \
                     patch("helpers.warp_transition.pygame.display.flip") as flip, \
                     patch("helpers.warp_transition.pygame.event.pump"):
                    play_warp(screen, entering)
                self.assertEqual(flip.call_count, 3)
                expected = original if entering else bytes(len(original))
                self.assertEqual(pygame.image.tobytes(screen, "RGB"), expected)

    def test_system_app_warps_once_when_launched_from_home(self):
        screen = pygame.Surface((80, 48))
        screen.fill((30, 80, 120))
        with patch.dict(os.environ, {"SLABZERO_LAUNCHER_PARENT": "1"}), \
             patch("helpers.warp_transition.play_warp") as warp, \
             patch("helpers.warp_transition.pygame.display.flip") as flip:
            presenter = WarpPresenter(screen)
            self.assertEqual(screen.get_at((40, 24))[:3], (0, 0, 0))
            presenter.present(screen)
            presenter.present(screen)
            warp.assert_called_once_with(screen, entering=True)
            self.assertEqual(flip.call_count, 2)


class AppIconTests(unittest.TestCase):
    def test_offscreen_icon_skips_alpha_and_blit(self):
        class RecordingIcon(pygame.Surface):
            def __init__(self):
                super().__init__((20, 20), pygame.SRCALPHA)
                self.alpha_changes = 0

            def set_alpha(self, value, flags=0):
                self.alpha_changes += 1
                return super().set_alpha(value, flags)

        icon = RecordingIcon()
        surface = pygame.Surface((800, 480))
        viewport = pygame.Rect(0, 0, 800, 480)
        self.assertFalse(draw_visible_icon(
            surface, icon, pygame.Rect(-100, 100, 20, 20), 120, viewport
        ))
        self.assertEqual(icon.alpha_changes, 0)
        self.assertTrue(draw_visible_icon(
            surface, icon, pygame.Rect(100, 100, 20, 20), 120, viewport
        ))
        self.assertEqual(icon.alpha_changes, 1)

    def test_scaled_icons_are_reused_for_unchanged_focus(self):
        item = {"icon": pygame.Surface((72, 72), pygame.SRCALPHA)}
        with patch.object(pygame.transform, "smoothscale",
                          wraps=pygame.transform.smoothscale) as smoothscale:
            first = cached_icon_scale(item, (52, 52))
            second = cached_icon_scale(item, (52, 52))
            smoothscale.assert_called_once_with(item["icon"], (52, 52))
            self.assertIs(first, second)
            cached_icon_scale(item, (120, 120))
            self.assertEqual(smoothscale.call_count, 2)

    def test_custom_and_fallback_icons_are_fitted_and_cached(self):
        pygame.display.init()
        pygame.display.set_mode((1, 1))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fallback = root / "fallback.png"
            custom = root / "custom.png"
            for path, color in ((fallback, (255, 0, 0, 128)), (custom, (0, 255, 0, 128))):
                image = pygame.Surface((24, 12), pygame.SRCALPHA)
                image.fill(color)
                pygame.image.save(image, path)
            (root / "broken.png").write_text("not an image")
            loader = AppIconLoader(str(fallback), (12, 20))
            with patch.object(pygame.image, "load", wraps=pygame.image.load) as load:
                normal, active = loader.load({}, str(root))
                missing, _ = loader.load({"icon": "missing.png"}, str(root))
                broken, _ = loader.load({"icon": "broken.png"}, str(root))
                valid, _ = loader.load({"icon": "custom.png"}, str(root))
                self.assertEqual(load.call_count, 3)
                self.assertEqual([call.args[0] for call in load.call_args_list].count(str(fallback)), 1)
            self.assertEqual(active.get_size(), (20, 20))
            for surface in (normal, missing, broken):
                self.assertEqual(surface.get_at((6, 6)), (255, 0, 0, 128))
                self.assertEqual(surface.get_at((0, 0)).a, 0)
            self.assertEqual(valid.get_at((6, 6)), (0, 255, 0, 128))
            normal.set_alpha(20)
            self.assertNotEqual(normal.get_alpha(), missing.get_alpha())

    def test_unavailable_fallback_returns_placeholder_signal(self):
        pygame.display.init()
        pygame.display.set_mode((1, 1))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "unreadable.png").write_text("not an image")
            for name in ("absent.png", "unreadable.png"):
                with self.subTest(name=name):
                    loader = AppIconLoader(str(root / name), (12, 20))
                    with patch.object(pygame.image, "load", wraps=pygame.image.load) as load:
                        self.assertIsNone(loader.load({}, directory))
                        self.assertIsNone(loader.load({"icon": "missing.png"}, directory))
                        self.assertEqual(load.call_count, 1)

    def test_valid_custom_icon_does_not_load_fallback(self):
        pygame.display.init()
        pygame.display.set_mode((1, 1))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = pygame.Surface((12, 12), pygame.SRCALPHA)
            image.fill((0, 255, 0, 255))
            pygame.image.save(image, root / "custom.png")
            loader = AppIconLoader(str(root / "fallback.png"), (12, 20))
            with patch.object(pygame.image, "load", wraps=pygame.image.load) as load:
                icons = loader.load({"icon": "custom.png"}, directory)
                self.assertIsNotNone(icons)
                load.assert_called_once_with(str(root / "custom.png"))
                self.assertFalse(loader.fallback_loaded)
                self.assertEqual(icons[0].get_at((0, 0)), (0, 255, 0, 255))

    def test_icon_fit_preserves_aspect_ratio_and_edges(self):
        pygame.display.init()
        pygame.display.set_mode((1, 1))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "wide.png"
            image = pygame.Surface((24, 12), pygame.SRCALPHA)
            image.fill((255, 0, 0, 255))
            image.fill((0, 255, 0, 128), (6, 0, 12, 12))
            pygame.image.save(image, path)
            loader = AppIconLoader(str(path), (12,))
            icon, = loader.load({"icon": "wide.png"}, directory)
            self.assertEqual(icon.get_at((6, 6)), (0, 255, 0, 128))
            self.assertEqual(icon.get_at((1, 6)), (255, 0, 0, 255))
            self.assertEqual(icon.get_at((0, 0)).a, 0)


class AeroBackgroundTests(unittest.TestCase):
    def test_display_copy_clears_outer_area_and_preserves_logical_frame(self):
        frame = pygame.Surface((800, 480))
        frame.fill((12, 34, 56))
        display = pygame.Surface((1000, 600))
        display.fill((255, 0, 255))
        copy_frame_to_display(display, frame)
        self.assertEqual(display.get_at((400, 240))[:3], (12, 34, 56))
        self.assertEqual(display.get_at((900, 240))[:3], (0, 0, 0))
        self.assertEqual(display.get_at((400, 550))[:3], (0, 0, 0))
        self.assertEqual(
            pygame.image.tobytes(display.subsurface(frame.get_rect()), "RGB"),
            pygame.image.tobytes(frame, "RGB"),
        )

    def test_offscreen_charging_bubbles_are_not_drawn(self):
        background = AeroBackground(800, 480)
        background.bubbles = []
        background.charging_bubbles = [[-20, 100, 5, 0], [100, 100, 5, 0]]
        surface = pygame.Surface((800, 480))
        with patch("helpers.aero_theme.random.random", return_value=1), \
             patch.object(pygame.draw, "circle", wraps=pygame.draw.circle) as circle:
            background.draw(surface, charging=True)
        self.assertEqual(circle.call_count, 2)
        self.assertEqual([call.args[2] for call in circle.call_args_list],
                         [(100, 100), (98, 98)])

    def test_glass_rows_cull_only_when_fully_outside_viewport(self):
        surface = pygame.Surface((1000, 600))
        surface.fill((10, 20, 30))
        original = pygame.image.tobytes(surface, "RGB")
        self.assertFalse(draw_glass_row(surface, (900, 20, 40, 40)))
        self.assertEqual(pygame.image.tobytes(surface, "RGB"), original)
        self.assertTrue(draw_glass_row(surface, (790, 20, 40, 40)))
        self.assertNotEqual(surface.get_at((795, 30))[:3], (10, 20, 30))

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
    def test_missing_gauge_and_max17048_supply(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertIsNone(read_battery(root / "missing"))
            self.assertIsNone(read_battery(root))
            gauge = root / "max170xx_battery"
            gauge.mkdir()
            (gauge / "type").write_text("Battery")
            (gauge / "capacity").write_text("73")
            self.assertEqual(read_battery(root)["percent"], 73)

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
