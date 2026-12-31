"""Drawing primitives and animation timing for the control-centre overlay."""
from functools import lru_cache

import pygame

from helpers.render_cache import rounded_panel
from helpers.theme import color as theme_color


BAR_HEIGHT = 84
SLIDE_PIXELS = 24
DURATION = 0.18  # seconds
FOCUS_SCALE = 1.12
LABEL_FADE_MS = 150


def ease_out(progress):
    return 1 - (1 - max(0.0, min(1.0, progress))) ** 3


class Fade:
    """Open/close progress that can reverse part-way through."""

    def __init__(self):
        self.progress = 0.0
        self.opening = False
        self.last = 0

    def open(self, now_ms):
        self.opening = True
        self.last = now_ms

    def close(self, now_ms):
        self.opening = False
        self.last = now_ms

    def step(self, now_ms):
        delta = (now_ms - self.last) / (DURATION * 1000)
        self.last = now_ms
        self.progress = max(0.0, min(1.0, self.progress + (delta if self.opening else -delta)))
        return ease_out(self.progress)

    @property
    def closed(self):
        return not self.opening and self.progress <= 0

    @property
    def moving(self):
        return self.progress < 1 if self.opening else self.progress > 0


def build_scrim(size):
    """Translucent tint: a light fade at the top, clear middle, darkest along the dock."""
    width, height = size
    scrim = pygame.Surface(size, pygame.SRCALPHA)
    for y in range(height):
        top = 110 * max(0.0, 1 - y / 130) ** 2
        bottom = max(0.0, (y - height * 0.35) / (height * 0.65))
        bottom = 168 * bottom * bottom * (3 - 2 * bottom)
        pygame.draw.line(scrim, theme_color("surface_dark", round(max(top, bottom))), (0, y), (width - 1, y))
    return scrim


def build_strip(size):
    """Opaque backdrop for the in-game window, which cannot be per-pixel transparent."""
    width, height = size
    strip = pygame.Surface(size)
    base = theme_color("surface_dark")[:3]
    for y in range(height):
        shade = 1.0 - 0.5 * y / max(1, height - 1)
        pygame.draw.line(strip, [round(value * shade) for value in base], (0, y), (width - 1, y))
    return strip


def glass(surface, rect, radius, fill=150, border=50, tint="surface_dark"):
    panel = rounded_panel(rect.size, theme_color(tint, fill), theme_color("glass", border), radius)
    # On an empty transparent layer a normal blit would darken the tint; copy it instead.
    flags = pygame.BLEND_RGBA_MAX if surface.get_at(rect.center).a == 0 else 0
    surface.blit(panel, rect.topleft, special_flags=flags)


@lru_cache(maxsize=1)
def focus_glow():
    """Soft ring behind the focused dock icon."""
    glow = pygame.Surface((58, 58), pygame.SRCALPHA)
    center = (29, 29)
    for radius, alpha in ((29, 18), (27, 34), (25, 55)):
        pygame.draw.circle(glow, theme_color("accent", alpha), center, radius)
    pygame.draw.circle(glow, theme_color("accent", 80), center, 23)
    pygame.draw.circle(glow, theme_color("glass", 140), center, 23, 1)
    return glow


@lru_cache(maxsize=8)
def dock_icon(index, focused):
    """Borderless icon for Game (0), Capture (1), Sound (2) or Music (3)."""
    icon = pygame.Surface((32, 32), pygame.SRCALPHA)
    color = theme_color("text" if focused else "text_overlay_icon")
    cx = cy = 16
    if index == 0:
        pygame.draw.lines(icon, color, False, [(cx - 11, cy), (cx, cy - 10), (cx + 11, cy)], 3)
        pygame.draw.lines(icon, color, False, [(cx - 8, cy), (cx - 8, cy + 10),
                                               (cx + 8, cy + 10), (cx + 8, cy)], 3)
        pygame.draw.line(icon, color, (cx, cy + 4), (cx, cy + 10), 3)
    elif index == 1:
        pygame.draw.rect(icon, color, (cx - 12, cy - 7, 24, 16), 2, border_radius=3)
        pygame.draw.rect(icon, color, (cx - 7, cy - 10, 7, 4), border_radius=1)
        pygame.draw.circle(icon, color, (cx + 1, cy + 1), 5, 2)
    elif index == 2:
        pygame.draw.polygon(icon, color, [(cx - 12, cy - 4), (cx - 7, cy - 4),
                                          (cx, cy - 10), (cx, cy + 10),
                                          (cx - 7, cy + 4), (cx - 12, cy + 4)])
        pygame.draw.arc(icon, color, (cx - 1, cy - 9, 15, 18), -0.9, 0.9, 2)
    else:
        pygame.draw.line(icon, color, (cx - 4, cy + 6), (cx - 4, cy - 8), 2)
        pygame.draw.line(icon, color, (cx + 9, cy + 3), (cx + 9, cy - 11), 2)
        pygame.draw.line(icon, color, (cx - 4, cy - 8), (cx + 9, cy - 11), 4)
        pygame.draw.ellipse(icon, color, (cx - 11, cy + 3, 9, 7))
        pygame.draw.ellipse(icon, color, (cx + 2, cy, 9, 7))
    if focused:
        size = round(32 * FOCUS_SCALE)
        return pygame.transform.smoothscale(icon, (size, size))
    icon.set_alpha(190)
    return icon
