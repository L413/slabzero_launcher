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


def _remap(source, size, grid, ripple, zoom):
    """Bilinear radial displacement of a (width, height, 3) array."""
    dx, dy, _, unit_x, unit_y = grid
    width, height = size
    map_x = np.clip((width - 1) / 2 + dx / zoom + ripple * unit_x, 0, width - 1)
    map_y = np.clip((height - 1) / 2 + dy / zoom + ripple * unit_y, 0, height - 1)
    left = map_x.astype(np.intp)
    top = map_y.astype(np.intp)
    right = np.minimum(left + 1, width - 1)
    bottom = np.minimum(top + 1, height - 1)
    fraction_x = (map_x - left.astype(np.float32))[..., None]
    fraction_y = (map_y - top.astype(np.float32))[..., None]
    upper = source[left, top] * (1 - fraction_x) + source[right, top] * fraction_x
    lower = source[left, bottom] * (1 - fraction_x) + source[right, bottom] * fraction_x
    return upper * (1 - fraction_y) + lower * fraction_y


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
            work_width, work_height = self.size
            amplitude = 1.5 * min(work_width / 200, work_height / 120) * envelope
            ripple = np.sin(self.grid[2] * 0.075 - progress * math.tau * 1.1) * amplitude
            pixels = _remap(self.source, self.size, self.grid, ripple, zoom).astype(np.uint8)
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


EXIT_MS, MORPH_MS, ENTER_MS = 220, 130, 280
RIPPLE_PIXELS = 2.5  # peak displacement in the quarter-size working image
RIPPLE_LIGHT = 16    # crest highlight, so the wave still reads on a blurred image


def _ease(progress):
    return progress * progress * (3.0 - 2.0 * progress)


class BlurRipple:
    """A frame that can be blurred and rippled at once; blurs are made only here."""

    def __init__(self, frame):
        width, height = frame.get_size()
        self.size = (max(2, width // 4), max(2, height // 4))
        self.frame = pygame.Surface((width, height), 0, 32)
        self.frame.blit(frame, (0, 0))
        self.small = pygame.transform.smoothscale(self.frame, self.size)
        tiny = pygame.transform.smoothscale(self.small, (self.size[0] // 2, self.size[1] // 2))
        self.soft = pygame.transform.smoothscale(tiny, self.size)
        self.blurred = pygame.transform.smoothscale(tiny, (width, height))

    def draw(self, screen, blur, progress):
        """blur is 0..1; progress 0..1 moves the wave outward, fading it in and out."""
        blur = max(0.0, min(1.0, blur))
        wave = math.sin(math.pi * max(0.0, min(1.0, progress)))
        if wave < 1e-6 and blur in (0.0, 1.0):
            screen.blit(self.blurred if blur else self.frame, (0, 0))
            return
        mix = self.small.copy()
        self.soft.set_alpha(round(255 * blur))
        mix.blit(self.soft, (0, 0))
        width, height = self.size
        if np is not None:
            grid = _radial_grid(width, height)
            field = np.sin(grid[2] * 0.09 - progress * math.tau * 1.5) * wave
            pixels = _remap(pygame.surfarray.array3d(mix), self.size, grid,
                            field * (RIPPLE_PIXELS * min(width / 200, height / 120)), 1 + 0.04 * wave)
            pixels += field[..., None] * RIPPLE_LIGHT
            image = pygame.surfarray.make_surface(np.clip(pixels, 0, 255).astype(np.uint8))
        else:
            zoom = 1 + 0.1 * wave
            crop = pygame.Rect(0, 0, round(width / zoom), round(height / zoom))
            crop.center = (width // 2, height // 2)
            image = mix.subsurface(crop)
        screen.blit(pygame.transform.smoothscale(image, self.frame.get_size()), (0, 0))
        if blur < 0.5:
            # Hides the drop to the working resolution while the image is still sharp.
            self.frame.set_alpha(round(255 * (1 - 2 * blur)))
            screen.blit(self.frame, (0, 0))
            self.frame.set_alpha(None)


def _animate(screen, draw, total_ms, present, fps):
    clock = pygame.time.Clock()
    start = pygame.time.get_ticks()
    while True:
        elapsed = min(total_ms, pygame.time.get_ticks() - start)
        draw(elapsed)
        present()
        pygame.display.flip()
        pygame.event.pump()
        if elapsed >= total_ms:
            break
        clock.tick(fps)


def play_morph(screen, outgoing, incoming, present, fps=30):
    """Ripple and blur out, crossfade while blurred, then ripple and unblur in."""
    source, target = BlurRipple(outgoing), BlurRipple(incoming)

    def draw(elapsed):
        if elapsed < EXIT_MS:
            progress = elapsed / EXIT_MS
            source.draw(screen, _ease(progress), progress)
        elif elapsed < EXIT_MS + MORPH_MS:
            screen.blit(source.blurred, (0, 0))
            target.blurred.set_alpha(round(255 * _ease((elapsed - EXIT_MS) / MORPH_MS)))
            screen.blit(target.blurred, (0, 0))
            target.blurred.set_alpha(None)
        else:
            progress = min(1.0, (elapsed - EXIT_MS - MORPH_MS) / ENTER_MS)
            target.draw(screen, 1 - _ease(progress), progress)

    _animate(screen, draw, EXIT_MS + MORPH_MS + ENTER_MS, present, fps)


def play_settle(screen, incoming, background, present, fps=30):
    """Ripple and unblur into a frame, lifting out of the background colour."""
    target = BlurRipple(incoming)
    shade = pygame.Surface(screen.get_size())
    shade.fill(background)

    def draw(elapsed):
        progress = elapsed / ENTER_MS
        target.draw(screen, 1 - _ease(progress), progress)
        if progress < 0.4:
            shade.set_alpha(round(255 * (1 - progress / 0.4)))
            screen.blit(shade, (0, 0))

    _animate(screen, draw, ENTER_MS, present, fps)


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