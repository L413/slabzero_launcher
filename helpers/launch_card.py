"""The "Launching <App>..." card shown until a game's window appears."""
import math

import pygame

from helpers.warp_transition import RIPPLE_OUT_EASE, RIPPLE_OUT_MS, BlurRipple


ZOOM_MS = RIPPLE_OUT_MS
CENTER = (400, 205)
ICON_SIZE = 180
TINT_ALPHA = 105


def _tint(size, color):
    """An even tint that deepens towards the edges."""
    vignette = pygame.Surface((40, 24), pygame.SRCALPHA)
    for x in range(40):
        for y in range(24):
            edge = min(1.0, max(0.0, math.hypot((x - 19.5) / 20, (y - 11.5) / 12) - 0.45) / 0.8)
            vignette.set_at((x, y), (*color[:3], round(TINT_ALPHA + 90 * edge)))
    return pygame.transform.smoothscale(vignette, size)


class LaunchCard:
    def __init__(self, backdrop, icon, label, origin, background, glow, fade_icon=False):
        self.fade_icon = fade_icon
        self.ripple = BlurRipple(backdrop)
        self.backdrop = self.ripple.frame
        self.shade = _tint(backdrop.get_size(), background)
        # Composed once, so holding the card costs no blurring.
        self.hold = self.ripple.blurred.copy()
        self.hold.blit(self.shade, (0, 0))
        self.icon = icon
        self.label = label.copy()
        self.origin = origin
        self.final_icon = pygame.transform.smoothscale(icon, (ICON_SIZE, ICON_SIZE))
        self.glow = pygame.Surface((320, 320), pygame.SRCALPHA)
        for radius in range(158, 80, -4):
            pygame.draw.circle(self.glow, (*glow[:3], round((162 - radius) * 0.9)), (160, 160), radius)

    def draw(self, screen, elapsed_ms):
        progress = max(0.0, min(1.0, elapsed_ms / ZOOM_MS))
        eased = RIPPLE_OUT_EASE(progress)
        if progress < 1 and self.ripple is not None:
            self.ripple.draw(screen, eased, progress, eased)
            self.shade.set_alpha(round(255 * eased))
            screen.blit(self.shade, (0, 0))
        else:
            self.ripple = None
            screen.blit(self.hold, (0, 0))
        center = tuple(round(start + (end - start) * eased) for start, end in zip(self.origin, CENTER))
        pulse = 0.5 + 0.5 * math.sin(elapsed_ms / 1000 * math.tau * 0.8)
        self.glow.set_alpha(round(eased * (130 + 125 * pulse)))
        screen.blit(self.glow, self.glow.get_rect(center=center))
        if progress < 1:
            size = round(self.icon.get_width() + (ICON_SIZE - self.icon.get_width()) * eased)
            icon = pygame.transform.smoothscale(self.icon, (size, size))
        else:
            icon = self.final_icon
        if self.fade_icon:
            icon.set_alpha(round(255 * eased))
        screen.blit(icon, icon.get_rect(center=center))
        self.label.set_alpha(round(255 * eased))
        screen.blit(self.label, self.label.get_rect(center=(CENTER[0], 360)))
