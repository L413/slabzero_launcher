from functools import lru_cache

import pygame


class CachedFont:
    def __init__(self, font):
        self.font = font
        self.render = lru_cache(maxsize=256)(font.render)
        self.size = lru_cache(maxsize=256)(font.size)

    def __getattr__(self, name):
        return getattr(self.font, name)


@lru_cache(maxsize=12)
def filled_surface(size, color):
    surface = pygame.Surface(size, pygame.SRCALPHA)
    surface.fill(color)
    return surface


@lru_cache(maxsize=24)
def rounded_panel(size, color, border, radius, border_width=1):
    surface = pygame.Surface(size, pygame.SRCALPHA)
    pygame.draw.rect(surface, color, surface.get_rect(), border_radius=radius)
    pygame.draw.rect(surface, border, surface.get_rect(), width=border_width, border_radius=radius)
    return surface
