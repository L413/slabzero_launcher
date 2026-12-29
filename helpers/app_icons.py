import os

import pygame


def cached_icon_scale(item, dimensions):
    cache = item.setdefault("_scaled_icons", {})
    icon = cache.get(dimensions)
    if icon is None:
        icon = pygame.transform.smoothscale(item["icon"], dimensions)
        cache[dimensions] = icon
    return icon


def draw_visible_icon(surface, icon, rect, alpha, screen_rect):
    bounds = pygame.Rect(rect)
    if not screen_rect.colliderect(bounds):
        return False
    if icon.get_alpha() != alpha:
        icon.set_alpha(alpha)
    surface.blit(icon, bounds)
    return True


class AppIconLoader:
    def __init__(self, fallback_path, sizes):
        self.fallback_path = fallback_path
        self.sizes = sizes
        self.fallback_loaded = False
        self.fallback_icons = None

    def _load(self, path):
        try:
            image = pygame.image.load(path).convert_alpha()
            width, height = image.get_size()
            icons = []
            for size in self.sizes:
                scale = size / max(width, height)
                dimensions = (max(1, round(width * scale)), max(1, round(height * scale)))
                scaled = pygame.transform.smoothscale(image, dimensions)
                icon = pygame.Surface((size, size), pygame.SRCALPHA)
                icon.blit(scaled, scaled.get_rect(center=(size // 2, size // 2)))
                icons.append(icon)
            return tuple(icons)
        except (OSError, ValueError, pygame.error):
            return None

    def load(self, manifest, app_dir):
        icon = manifest.get("icon")
        if isinstance(icon, str) and icon.strip():
            path = os.path.join(app_dir, icon)
            if os.path.isfile(path):
                icons = self._load(path)
                if icons is not None:
                    return icons
        if not self.fallback_loaded:
            self.fallback_icons = self._load(self.fallback_path)
            self.fallback_loaded = True
        if self.fallback_icons is None:
            return None
        return tuple(icon.copy() for icon in self.fallback_icons)