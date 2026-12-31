import json
import math
from concurrent.futures import Future, wait
from contextlib import redirect_stderr
from datetime import datetime
import io
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import pygame

from helpers.app_icons import AppIconLoader, cached_icon_scale, draw_visible_icon
from helpers.aero_theme import AeroBackground, copy_frame_to_display, draw_glass_row, night_active
from helpers.battery_monitor import (
    DischargeEstimator, format_runtime, is_low_battery, read_battery, read_external_power,
)
from helpers.library_state import load_library_state, save_library_state
from helpers.storage_stats import scan_storage
from helpers.theme import color, load_theme
from helpers.render_cache import CachedFont
from helpers.visual_preview import VisualPreview, load_preview_image, preview_paths
from helpers import curtain as curtain_module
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
        for entering, fps in ((False, 30), (True, 60)):
            with self.subTest(entering=entering, fps=fps):
                screen = pygame.Surface((80, 48))
                screen.fill((30, 80, 120))
                original = pygame.image.tobytes(screen, "RGB")
                with patch("helpers.warp_transition.pygame.time.get_ticks", side_effect=[0, 0, 130, 260]), \
                     patch("helpers.warp_transition.pygame.time.Clock") as clock, \
                     patch("helpers.warp_transition.pygame.display.flip") as flip, \
                     patch("helpers.warp_transition.pygame.event.pump"):
                    play_warp(screen, entering, fps=fps)
                self.assertEqual(flip.call_count, 3)
                self.assertEqual([args.args for args in clock.return_value.tick.call_args_list],
                                 [(fps,), (fps,)])
                expected = original if entering else bytes(len(original))
                self.assertEqual(pygame.image.tobytes(screen, "RGB"), expected)

    def test_app_transition_loads_only_behind_the_shown_blur_then_warps_in(self):
        outgoing = pygame.Surface((800, 480))
        incoming = pygame.Surface((800, 480))
        for x in range(0, 800, 40):
            pygame.draw.rect(outgoing, (250, 80, 30), (x, 0, 20, 480))
            pygame.draw.rect(incoming, (20, 230, 160), (0, x, 800, 20))
        source = warp_transition.BlurRipple(outgoing)
        screen = pygame.Surface((800, 480))
        shown, loaded_after = [], []

        def load():
            loaded_after.append(shown[-1])
            transition.reveal(lambda: incoming)

        # A 500 ms hitch on every frame must not skip any of the ripple.
        out_frames = -(-warp_transition.RIPPLE_OUT_MS // warp_transition.MAX_STEP_MS)
        with patch("helpers.curtain.BlurRipple", wraps=warp_transition.BlurRipple) as blur:
            transition = curtain_module.Transition(outgoing, load)
            while transition.state != curtain_module.DONE:
                if transition.step(screen, 500):
                    shown.append(pygame.image.tobytes(screen, "RGB"))
                else:
                    self.assertEqual(len(shown), out_frames)  # all of the warp out came first
        self.assertEqual(blur.call_count, 2)  # one blur per screen, none per frame

        blurred = pygame.image.tobytes(source.blurred, "RGB")
        self.assertNotEqual(shown[0], pygame.image.tobytes(outgoing, "RGB"))
        self.assertEqual(len(set(shown[:out_frames])), out_frames)
        self.assertEqual(loaded_after, [blurred])
        warm_up = shown[out_frames:out_frames + warp_transition.WARM_UP_FRAMES]
        self.assertEqual(warm_up, [blurred] * warp_transition.WARM_UP_FRAMES)
        self.assertEqual(shown[-1], pygame.image.tobytes(incoming, "RGB"))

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
            warp.assert_called_once_with(screen, entering=True, fps=60)
            self.assertEqual(flip.call_count, 2)


class CurtainTests(unittest.TestCase):
    def curtain(self, shown):
        card = SimpleNamespace(draw=lambda screen, ms: shown.append(ms))
        return curtain_module.Curtain(card, lambda: None, lambda: None, fps=60)

    def setUp(self):
        pygame.display.init()
        pygame.display.set_mode((80, 48))
        self.screen = pygame.Surface((80, 48))

    def test_loads_only_after_cover_is_complete_then_reveals_in_order(self):
        shown, seen, states = [], [], []
        curtain = self.curtain(shown)
        task = curtain.cover(self.screen, lambda cancel: seen.extend(shown) or "ready")
        self.assertEqual((task.result, seen[-1]), ("ready", curtain_module.ZOOM_MS))
        self.assertEqual(curtain.state, curtain_module.HOLD_LOAD)
        incoming = pygame.Surface((80, 48))
        incoming.fill((200, 100, 50))
        curtain.present = lambda: states.append((curtain.state, self.screen.get_at((40, 24))[:3]))
        self.screen.fill((0, 255, 0))  # the home loop draws here before revealing
        curtain.reveal(self.screen, incoming)
        self.assertLess(states[0][1][1], 128)
        self.assertEqual(list(dict.fromkeys(state for state, _pixel in states)),
                         [curtain_module.WARM_UP, curtain_module.CROSSFADE_IN,
                          curtain_module.IN_DEBLUR])
        self.assertEqual(curtain.state, curtain_module.DONE)
        self.assertEqual(self.screen.get_at((40, 24))[:3], (200, 100, 50))

    def test_a_load_that_never_finishes_times_out_and_is_cancelled(self):
        curtain = self.curtain([])
        task = curtain.cover(self.screen, lambda cancel: cancel.wait(10), timeout=0.1)
        self.assertTrue(curtain.timed_out)
        self.assertTrue(task.cancel.is_set())

    @unittest.skipIf(warp_transition.np is None, "NumPy unavailable")
    def test_unmix_recovers_what_is_under_a_see_through_window(self):
        def filled(color):
            surface = pygame.Surface((8, 8), 0, 32)
            surface.fill(color)
            return surface

        opacity = curtain_module.PEEK_OPACITY
        above, below = (20, 200, 90), (240, 30, 90)
        mixed = tuple(round(a * opacity + b * (1 - opacity)) for a, b in zip(above, below))
        under = curtain_module.unmix(filled(mixed), filled(above), opacity)
        for found, expected in zip(under.get_at((4, 4))[:3], below):
            self.assertAlmostEqual(found, expected, delta=6)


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
    def test_text_cache_reuses_render_and_measurements_without_losing_alpha(self):
        pygame.font.init()
        font = MagicMock(wraps=pygame.font.Font(None, 20))
        cached = CachedFont(font)
        first = cached.render("Label", True, (255, 255, 255))
        first.set_alpha(110)
        self.assertIs(cached.render("Label", True, (255, 255, 255)), first)
        first.set_alpha(255)
        self.assertEqual(first.get_alpha(), 255)
        self.assertEqual(cached.size("Label"), cached.size("Label"))
        self.assertEqual(font.render.call_count, 1)
        self.assertEqual(font.size.call_count, 1)

    def test_background_motion_matches_elapsed_time_at_idle_and_active_rates(self):
        positions = []
        for interval in (1000 / 60, 1000 / 15):
            background = AeroBackground(800, 480)
            bubble = background.bubbles[0]
            bubble.update(x=300, y=300, speed=0.5, vx=0, vy=0)
            background.bubbles = [bubble]
            surface = pygame.Surface((800, 480))
            background.last_draw = 0
            with patch("helpers.aero_theme.math.sin", side_effect=AssertionError("Wave points recomputed")):
                for index in range(1, round(1000 / interval) + 1):
                    with patch("helpers.aero_theme.pygame.time.get_ticks", return_value=round(index * interval)):
                        background.draw(surface)
            positions.append(bubble["y"])
        self.assertAlmostEqual(positions[0], positions[1], delta=0.1)
        self.assertAlmostEqual(positions[0], 270, delta=0.1)

    def test_display_copy_scales_uniformly_and_clears_outer_area(self):
        frame = pygame.Surface((800, 480))
        frame.fill((12, 34, 56))
        display = pygame.Surface((1000, 600))
        display.fill((255, 0, 255))
        copy_frame_to_display(display, frame)
        self.assertEqual(display.get_at((400, 240))[:3], (12, 34, 56))
        self.assertEqual(display.get_at((0, 240))[:3], (12, 34, 56))
        self.assertEqual(display.get_at((999, 240))[:3], (12, 34, 56))
        self.assertEqual(display.get_at((400, 550))[:3], (12, 34, 56))
        self.assertEqual(display.get_at((0, 0))[:3], (12, 34, 56))

    def test_display_copy_letterboxes_without_stretching(self):
        frame = pygame.Surface((800, 480))
        frame.fill((12, 34, 56))
        display = pygame.Surface((1000, 700))
        copy_frame_to_display(display, frame)
        self.assertEqual(display.get_at((0, 49))[:3], (0, 0, 0))
        self.assertEqual(display.get_at((0, 50))[:3], (12, 34, 56))
        self.assertEqual(display.get_at((999, 649))[:3], (12, 34, 56))
        self.assertEqual(display.get_at((999, 650))[:3], (0, 0, 0))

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


class ImagePreviewTests(unittest.TestCase):
    def setUp(self):
        from PIL import Image
        self.Image = Image
        pygame.display.init()
        pygame.display.set_mode((8, 8))
        self.addCleanup(pygame.display.quit)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.images = self.root / "previews"
        self.images.mkdir()
        self.preview = VisualPreview((8, 8))
        self.addCleanup(self.preview.close)

    def image(self, name, color, size=(20, 10)):
        path = self.images / name
        self.Image.new("RGB", size, color).save(path)
        return path

    def settle(self, now, directory=None):
        directory = str(directory or self.root)
        self.preview.update(directory, now)
        for _ in range(6):
            if self.preview.future is None:
                break
            done, pending = wait([self.preview.future], timeout=3)
            self.assertFalse(pending, "Preview worker timed out")
            self.preview.update(directory, now)

    def pixel(self, now):
        canvas = pygame.Surface((8, 8))
        canvas.fill((20, 30, 40))
        self.preview.draw(canvas, (4, 4), now)
        return canvas.get_at((4, 4))[:3]

    def test_primary_folder_and_fallback_selection_are_alphabetical(self):
        names = ("02.jpg", "01.png", "04.webp", "03.jpeg", "05.PNG")
        for name in names:
            self.image(name, "red")
        (self.images / "movie.mp4").touch()
        (self.root / "preview_fallback.png").touch()
        self.assertEqual([path.name for path in preview_paths(self.root)], sorted(names))
        for path in self.images.iterdir():
            path.unlink()
        self.assertEqual(preview_paths(self.root), [])
        self.images.rmdir()
        (self.root / "preview.png").touch()
        (self.root / "preview_old.gif").touch()
        (self.root / "preview_b.JPEG").touch()
        self.assertEqual([path.name for path in preview_paths(self.root)],
                         ["preview_b.JPEG", "preview_fallback.png"])
        self.assertEqual(preview_paths(self.root / "missing"), [])

    def test_cover_fit_crops_wide_and_tall_images_without_black_bars(self):
        for size, box in (((30, 10), (10, 0, 20, 10)), ((10, 30), (0, 10, 10, 20))):
            with self.subTest(size=size):
                path = self.images / "cover.png"
                image = self.Image.new("RGB", size, "red")
                image.paste("lime", box)
                image.save(path)
                fitted = pygame.image.frombytes(load_preview_image(path, (8, 8)), (8, 8), "RGB")
                self.assertEqual(fitted.get_at((4, 4))[:3], (0, 255, 0))
                for point in ((0, 0), (7, 0), (0, 7), (7, 7)):
                    self.assertGreater(fitted.get_at(point).g, 200)

    def test_first_image_hold_crossfade_endpoints_and_loop(self):
        self.image("01.png", "red")
        self.image("02.png", "blue")
        self.settle(0)
        self.preview.update(str(self.root), 4999)
        self.assertIsNone(self.preview.current)
        self.preview.update(str(self.root), 5000)
        self.assertEqual(self.pixel(5000), (20, 30, 40))
        self.assertTrue(self.preview.animating(5000))
        middle = self.pixel(5300)
        self.assertTrue(136 <= middle[0] <= 139 and 14 <= middle[1] <= 16
                        and 19 <= middle[2] <= 21, middle)
        self.preview.update(str(self.root), 5600)
        self.assertEqual(self.pixel(5600), (255, 0, 0))
        self.assertFalse(self.preview.animating(8099))
        self.preview.update(str(self.root), 8100)
        self.assertEqual(self.pixel(8100), (255, 0, 0))
        self.assertTrue(self.preview.animating(8100))
        self.preview.update(str(self.root), 8400)
        middle = self.pixel(8400)
        self.assertTrue(126 <= middle[0] <= 129 and 126 <= middle[2] <= 129, middle)
        self.preview.update(str(self.root), 8700)
        self.assertEqual(self.pixel(8700), (0, 0, 255))
        self.assertFalse(self.preview.animating(8700))
        self.preview.update(str(self.root), 8800)
        self.preview.update(str(self.root), 11200)
        self.preview.update(str(self.root), 11800)
        self.assertEqual(self.pixel(11800), (255, 0, 0))

    def test_missing_and_single_image_are_static_without_reloading_during_draw(self):
        self.settle(2000)
        self.assertEqual(self.pixel(2000), (20, 30, 40))
        self.preview.update(None, 2000)
        self.image("only.png", "lime")
        self.settle(2000)
        self.settle(7000)
        with patch.object(pygame.image, "load", side_effect=AssertionError("Loaded during draw")), \
             patch.object(pygame.transform, "smoothscale", side_effect=AssertionError("Scaled during draw")), \
             patch.object(self.preview.worker, "submit", side_effect=AssertionError("Reloaded cached image")):
            self.preview.update(str(self.root), 20000)
            self.assertEqual(self.pixel(20000), (0, 255, 0))
            self.assertFalse(self.preview.animating(20000))

    def test_initial_fade_starts_when_a_late_image_finishes_loading(self):
        image = self.image("01.png", "red")
        self.preview.focus = str(self.root)
        self.preview.paths = [image]
        pending = Future()
        with patch.object(self.preview.worker, "submit", return_value=pending):
            self.preview.update(str(self.root), 0)
            self.preview.update(str(self.root), 6000)
            self.assertIsNone(self.preview.current)
            pending.set_result(load_preview_image(image, (8, 8)))
            self.preview.update(str(self.root), 8000)
            self.assertEqual(self.pixel(8000), (20, 30, 40))
            self.assertTrue(self.preview.animating(8000))
            self.preview.update(str(self.root), 8600)
            self.assertEqual(self.pixel(8600), (255, 0, 0))

    def test_bad_images_are_reported_once_and_valid_images_continue(self):
        (self.images / "00.png").write_bytes(b"invalid image")
        self.image("01.png", "red")
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.settle(0)
            self.settle(5000)
            self.preview.update(str(self.root), 5600)
        self.assertEqual(self.pixel(5600), (255, 0, 0))
        self.assertEqual(errors.getvalue().count("Preview unavailable:"), 1)
        self.assertEqual([path.name for path in self.preview.paths], ["01.png"])

    def test_focus_change_and_stop_reset_without_accepting_stale_worker_results(self):
        self.image("01.png", "red")
        self.settle(0)
        self.settle(5000)
        self.preview.update(None, 5500)
        self.assertIsNone(self.preview.current)
        self.assertEqual(len(self.preview.cache), 0)
        stale = Future()
        stale.set_running_or_notify_cancel()
        fresh = Future()
        fresh.set_result([])
        with patch.object(self.preview.worker, "submit", side_effect=[stale, fresh]):
            self.preview.update("old", 5500)
            self.preview.update("new", 5501)
            stale.set_result([self.images / "01.png"])
            self.preview.update("new", 5502)
        self.assertEqual(self.preview.paths, [])
        self.assertIsNone(self.preview.current)
        self.settle(6500)
        self.settle(11500)
        self.preview.update(str(self.root), 12100)
        self.assertEqual(self.preview.index, 0)
        self.assertEqual(self.pixel(12100), (255, 0, 0))

    def test_cache_is_bounded_at_24_and_evicted_images_reload_when_looping(self):
        for index in range(26):
            self.image(f"{index:02}.png", (index, 0, 0))
        with patch("helpers.visual_preview.load_preview_image", wraps=load_preview_image) as load:
            self.settle(0)
            self.settle(5000)
            start = 5600
            for _ in range(26):
                self.settle(start + 100)
                self.preview.update(str(self.root), start + 2500)
                self.preview.update(str(self.root), start + 3100)
                start += 3100
                self.assertLessEqual(len(self.preview.cache), 24)
            self.assertEqual(self.preview.index, 0)
            first_loads = [call for call in load.call_args_list if call.args[0].name == "00.png"]
            self.assertEqual(len(first_loads), 2)
            self.assertEqual(len(self.preview.cache), 24)

    def test_late_image_load_starts_a_full_fade_instead_of_skipping_it(self):
        first, second = self.image("01.png", "red"), self.image("02.png", "blue")
        self.preview.focus = str(self.root)
        self.preview.paths = [first, second]
        self.preview.cache[first] = pygame.image.frombytes(load_preview_image(first, (8, 8)), (8, 8), "RGB")
        pending = Future()
        with patch.object(self.preview.worker, "submit", return_value=pending):
            self.preview.update(str(self.root), 5000)
            self.preview.update(str(self.root), 8100)
            self.assertEqual(self.pixel(8100), (255, 0, 0))
            pending.set_result(load_preview_image(second, (8, 8)))
            self.preview.update(str(self.root), 9000)
            self.assertEqual(self.pixel(9000), (255, 0, 0))
            self.assertTrue(self.preview.animating(9000))
            self.preview.update(str(self.root), 9300)
            self.assertTrue(126 <= self.pixel(9300)[2] <= 129)

    def test_supported_formats_decode_and_transparency_is_composited(self):
        for extension in (".png", ".jpg", ".jpeg", ".webp"):
            with self.subTest(extension=extension):
                path = self.root / ("preview_01" + extension)
                self.Image.new("RGB", (20, 10), (240, 20, 30)).save(path)
                image = pygame.image.frombytes(load_preview_image(path, (8, 8)), (8, 8), "RGB")
                self.assertTrue(all(abs(actual - expected) <= 4 for actual, expected
                                    in zip(image.get_at((4, 4))[:3], (240, 20, 30))))
        path = self.root / "transparent.png"
        self.Image.new("RGBA", (8, 8), (255, 0, 0, 0)).save(path)
        image = pygame.image.frombytes(load_preview_image(path, (8, 8)), (8, 8), "RGB")
        self.assertEqual(image.get_at((4, 4))[:3], (0, 0, 0))

    def test_custom_timing_and_input_image_limits(self):
        preview = VisualPreview(8, hold_sec=0.5, fade_sec=0.2)
        self.addCleanup(preview.close)
        first, second = self.image("01.png", "red"), self.image("02.png", "blue")
        preview.focus = str(self.root)
        preview.focus_since = -5000
        preview.paths = [first, second]
        for path in preview.paths:
            preview.cache[path] = pygame.image.frombytes(load_preview_image(path, (8, 8)), (8, 8), "RGB")
        preview.update(str(self.root), 0)
        preview.update(str(self.root), 700)
        self.assertTrue(preview.animating(700))
        preview.update(str(self.root), 900)
        self.assertEqual(preview.index, 1)
        for hold, fade in ((0, 0.6), (2.5, 0), (float("inf"), 0.6)):
            with self.subTest(hold=hold, fade=fade), self.assertRaises(ValueError):
                VisualPreview(8, hold_sec=hold, fade_sec=fade)
        with patch("helpers.visual_preview.MAX_IMAGE_BYTES", 1):
            with self.assertRaisesRegex(ValueError, "16 MiB"):
                load_preview_image(first, (8, 8))
        with patch("helpers.visual_preview.MAX_IMAGE_PIXELS", 1):
            with self.assertRaisesRegex(ValueError, "16 megapixels"):
                load_preview_image(first, (8, 8))


class BatteryTests(unittest.TestCase):
    def test_tcpm_offline_is_unknown_until_a_connected_sink_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            supplies = root / "power_supply"
            supply = supplies / "tcpm-source-psy-3-0022"
            supply.mkdir(parents=True)
            (supply / "type").write_text("USB")
            (supply / "online").write_text("0")
            port = root / "typec/port0"
            port.mkdir(parents=True)
            (port / "power_role").write_text("source [sink]")
            self.assertIsNone(read_external_power(supplies))
            (root / "typec/port0-partner").mkdir()
            self.assertTrue(read_external_power(supplies))
            (port / "power_role").write_text("[source] sink")
            self.assertIsNone(read_external_power(supplies))
            (supply / "online").write_text("2")
            self.assertTrue(read_external_power(supplies))

    def test_charging_without_capacity_and_peripheral_batteries(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            gauge = root / "battery"
            gauge.mkdir()
            (gauge / "type").write_text("Battery")
            (gauge / "status").write_text("Charging")
            self.assertTrue(read_external_power(root))
            self.assertIsNone(read_battery(root))
            (gauge / "scope").write_text("Device")
            (gauge / "capacity").write_text("60")
            self.assertIsNone(read_external_power(root))
            self.assertIsNone(read_battery(root))

    def test_external_power_is_detected_without_a_battery_gauge(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertFalse(read_external_power(root / "missing"))
            adapter = root / "usb"
            adapter.mkdir()
            for kind in ("Mains", "USB", "USB_PD"):
                with self.subTest(kind=kind):
                    (adapter / "type").write_text(kind)
                    (adapter / "online").write_text("1")
                    self.assertTrue(read_external_power(root))
                    self.assertIsNone(read_battery(root))
                    (adapter / "online").write_text("0")
                    self.assertFalse(read_external_power(root))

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
