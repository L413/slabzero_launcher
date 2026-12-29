from functools import lru_cache
import math
import os

import pygame

try:
    import numpy as np
except ImportError:
    np = None


@lru_cache(maxsize=8)
def _radial_grid(width, height):
    dx = np.arange(width, dtype=np.float32)[:, None] - (width - 1) / 2
    dy = np.arange(height, dtype=np.float32)[None, :] - (height - 1) / 2
    radius = np.hypot(dx, dy)
    unit_x = np.divide(dx, radius, out=np.zeros_like(radius), where=radius != 0)
    unit_y = np.divide(dy, radius, out=np.zeros_like(radius), where=radius != 0)
    return dx, dy, radius, unit_x, unit_y


if np is not None:
    _radial_grid(200, 120)


class _RadialWarp:
    def __init__(self, frame):
        self.frame = frame
        self.source = None
        if np is not None:
            width, height = frame.get_size()
            factor = min(1.0, 200 / width, 120 / height)
            self.size = (max(1, round(width * factor)), max(1, round(height * factor)))
            small = pygame.transform.smoothscale(frame, self.size)
            self.source = pygame.surfarray.array3d(small)
            self.grid = _radial_grid(*self.size)

    def draw(self, screen, progress, entering, center=None):
        progress = max(0.0, min(1.0, progress))
        eased = progress * progress * (3.0 - 2.0 * progress)
        intensity = (1.0 - eased) if entering else eased
        width, height = screen.get_size()
        if intensity <= 0:
            screen.blit(self.frame, (0, 0))
            return
        if intensity >= 1:
            screen.fill((0, 0, 0))
            return

        envelope = math.sin(math.pi * progress)
        zoom = 1.0 + (0.12 if entering else 0.25) * intensity + 0.08 * envelope
        if self.source is not None:
            dx, dy, radius, unit_x, unit_y = self.grid
            work_width, work_height = self.size
            amplitude = 1.5 * min(work_width / 200, work_height / 120) * envelope
            ripple = np.sin(radius * 0.075 - progress * math.tau * 1.1) * amplitude
            map_x = np.clip((work_width - 1) / 2 + dx / zoom + ripple * unit_x, 0, work_width - 1)
            map_y = np.clip((work_height - 1) / 2 + dy / zoom + ripple * unit_y, 0, work_height - 1)
            left = map_x.astype(np.intp)
            top = map_y.astype(np.intp)
            right = np.minimum(left + 1, work_width - 1)
            bottom = np.minimum(top + 1, work_height - 1)
            fraction_x = (map_x - left.astype(np.float32))[..., None]
            fraction_y = (map_y - top.astype(np.float32))[..., None]
            upper = self.source[left, top] * (1 - fraction_x) + self.source[right, top] * fraction_x
            lower = self.source[left, bottom] * (1 - fraction_x) + self.source[right, bottom] * fraction_x
            pixels = (upper * (1 - fraction_y) + lower * fraction_y).astype(np.uint8)
            warped = pygame.surfarray.make_surface(pixels)
            screen.blit(pygame.transform.smoothscale(warped, (width, height)), (0, 0))
        else:
            center = center or (width // 2, height // 2)
            scaled_width = max(width, round(width * zoom))
            scaled_height = max(height, round(height * zoom))
            image = pygame.transform.scale(self.frame, (scaled_width, scaled_height))
            origin_x = max(0, min(scaled_width - width, round(center[0] * (zoom - 1))))
            origin_y = max(0, min(scaled_height - height, round(center[1] * (zoom - 1))))
            screen.blit(image, (0, 0), (origin_x, origin_y, width, height))
        if intensity > 0.72:
            brightness = max(1, round(255 * (1.0 - (intensity - 0.72) / 0.28)))
            screen.fill((brightness, brightness, brightness), special_flags=pygame.BLEND_RGB_MULT)


def draw_warp(screen, frame, progress, entering, center=None):
    _RadialWarp(frame).draw(screen, progress, entering, center)


def play_warp(screen, entering, center=None, duration_ms=260, presenter=None, fps=60):
    renderer = _RadialWarp(screen.copy())
    clock = pygame.time.Clock()
    start = pygame.time.get_ticks()
    prepare = presenter or (lambda: None)
    while True:
        progress = min(1.0, (pygame.time.get_ticks() - start) / max(1, duration_ms))
        renderer.draw(screen, progress, entering, center)
        prepare()
        pygame.display.flip()
        pygame.event.pump()
        if progress >= 1.0:
            break
        clock.tick(fps)


class WarpPresenter:
    def __init__(self, screen=None, fps=60):
        self.fps = fps
        self.pending = os.environ.get("SLABZERO_LAUNCHER_PARENT") == "1"
        if self.pending and screen is not None:
            screen.fill((0, 0, 0))
            pygame.display.flip()

    def present(self, screen):
        if self.pending:
            self.pending = False
            play_warp(screen, entering=True, fps=self.fps)
        else:
            pygame.display.flip()