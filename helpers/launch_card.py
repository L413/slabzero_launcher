"""The "Launching <App>..." card shown until a game's window appears."""
import math

import pygame


ZOOM_MS = 350
CENTER = (400, 205)
ICON_SIZE = 180


class LaunchCard:
    def __init__(self, backdrop, icon, label, origin, background, glow):
        self.backdrop = backdrop
        self.icon = icon
        self.label = label.copy()
        self.origin = origin
        self.background = background
        self.shade = pygame.Surface(backdrop.get_size())
        self.shade.fill(background)
        self.final_icon = pygame.transform.smoothscale(icon, (ICON_SIZE, ICON_SIZE))
        self.glow = pygame.Surface((320, 320), pygame.SRCALPHA)
        for radius in range(158, 80, -4):
            pygame.draw.circle(self.glow, (*glow[:3], round((162 - radius) * 0.9)), (160, 160), radius)

    def draw(self, screen, elapsed_ms):
        progress = max(0.0, min(1.0, elapsed_ms / ZOOM_MS))
        eased = progress * progress * (3 - 2 * progress)
        if progress < 1:
            screen.blit(self.backdrop, (0, 0))
            self.shade.set_alpha(round(255 * eased))
            screen.blit(self.shade, (0, 0))
        else:
            screen.fill(self.background)
        center = tuple(round(start + (end - start) * eased) for start, end in zip(self.origin, CENTER))
        pulse = 0.5 + 0.5 * math.sin(elapsed_ms / 1000 * math.tau * 0.8)
        self.glow.set_alpha(round(eased * (130 + 125 * pulse)))
        screen.blit(self.glow, self.glow.get_rect(center=center))
        if progress < 1:
            size = round(self.icon.get_width() + (ICON_SIZE - self.icon.get_width()) * eased)
            icon = pygame.transform.smoothscale(self.icon, (size, size))
        else:
            icon = self.final_icon
        screen.blit(icon, icon.get_rect(center=center))
        self.label.set_alpha(round(255 * eased))
        screen.blit(self.label, self.label.get_rect(center=(CENTER[0], 360)))
