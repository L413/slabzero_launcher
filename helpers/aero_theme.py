import math
import os
import random
import sys
from datetime import datetime
from functools import lru_cache

import pygame
from helpers.render_cache import filled_surface, rounded_panel
from helpers.theme import color as theme_color


BUBBLE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "assets", "images", "bubble.png")


@lru_cache(maxsize=1)
def _bubble_source():
    try:
        return pygame.image.load(BUBBLE_PATH)
    except (OSError, pygame.error) as error:
        print(f"Cannot load bubble image: {error}", file=sys.stderr)
        image = pygame.Surface((256, 256), pygame.SRCALPHA)
        pygame.draw.circle(image, theme_color("glass", 115), (128, 128), 128, 8)
        return image


@lru_cache(maxsize=64)
def bubble_image(diameter):
    return pygame.transform.smoothscale(_bubble_source(), (diameter, diameter))


def night_active(settings, now=None):
    if not settings.get("night_mode", False):
        return False
    now = now or datetime.now()
    current = now.hour * 60 + now.minute
    start = settings.get("night_start", "22:00")
    end = settings.get("night_end", "07:00")
    try:
        start = int(start[:2]) * 60 + int(start[3:])
        end = int(end[:2]) * 60 + int(end[3:])
    except (ValueError, TypeError):
        return False
    return start <= current < end if start < end else current >= start or current < end


def copy_frame_to_display(display_surface, frame):
    display_surface.fill((0, 0, 0))
    display_width, display_height = display_surface.get_size()
    frame_width, frame_height = frame.get_size()
    scale = min(display_width / frame_width, display_height / frame_height)
    target_size = (max(1, round(frame_width * scale)),
                  max(1, round(frame_height * scale)))
    if target_size == frame.get_size():
        rendered = frame
    else:
        rendered = pygame.transform.smoothscale(frame, target_size)
    display_surface.blit(
        rendered,
        ((display_width - target_size[0]) // 2,
         (display_height - target_size[1]) // 2),
    )


class AeroBackground:
    def __init__(self, width=800, height=480):
        self.width = width
        self.height = height
        self.background = pygame.Surface((width, height))
        top, bottom = theme_color("gradient_top"), theme_color("gradient_bottom")
        for y in range(height):
            blend = y / height
            color = tuple(int(a * (1 - blend) + b * blend) for a, b in zip(top, bottom))
            pygame.draw.line(self.background, color, (0, y), (width, y))

        atmosphere = pygame.Surface((width, height), pygame.SRCALPHA)
        pygame.draw.ellipse(atmosphere, theme_color("glass", 18), (-180, -250, 1000, 480))
        pygame.draw.ellipse(atmosphere, theme_color("accent_alt", 15), (130, 300, 900, 360))
        self.background.blit(atmosphere, (0, 0))
        self.base_background = self.background.copy()
        self.night_background = self.base_background.copy()
        night = pygame.Surface((width, height), pygame.SRCALPHA)
        for y in range(height):
            alpha = int(125 * (1 - y / height))
            pygame.draw.line(night, theme_color("night_tint", alpha), (0, y), (width, y))
        self.night_background.blit(night, (0, 0))
        static_waves = pygame.Surface((width, height), pygame.SRCALPHA)
        for offset in range(3):
            points = [(x, int(350 + offset * 14 + 24 * math.sin(x / 180 + offset * 0.6)))
                      for x in range(0, width + 1, 8)]
            pygame.draw.lines(static_waves, theme_color("glass", 25 - offset * 5), False, points, 2)
        self.background.blit(static_waves, (0, 0))
        self.wave_layer = pygame.Surface((width, height), pygame.SRCALPHA)
        self.wave_points = [
            [[(x, int(350 + offset * 14 + 24 * math.sin(x / 180 + offset * 0.6 - phase * math.tau / 180)))
               for x in range(0, width + 1, 8)] for offset in range(3)]
            for phase in range(180)
        ]
        self.last_draw = None

        self.bubbles = []
        self.charging_bubbles = []
        for _ in range(30):
            radius = random.randint(5, 20)
            image = bubble_image(radius * 2 + 2)
            self.bubbles.append({
                "x": random.uniform(0, width), "y": random.uniform(0, height),
                "radius": radius, "speed": random.uniform(0.18, 0.55),
                "vx": 0.0, "vy": 0.0, "image": image,
            })

    def draw(self, surface, delta_x=0, delta_y=0, charging=False, night=False):
        now = pygame.time.get_ticks()
        steps = min(60, max(0, (now - self.last_draw) * 60 / 1000)) if self.last_draw is not None else 1
        self.last_draw = now
        surface.blit(self.night_background if night else self.base_background, (0, 0))
        self.wave_layer.fill(theme_color("transparent"))
        phase = int(now * 0.00065 * 180 / math.tau) % 180
        for offset in range(3):
            points = self.wave_points[phase][offset]
            pygame.draw.lines(self.wave_layer, theme_color("glass", 25 - offset * 5), False, points, 2)
        surface.blit(self.wave_layer, (0, 0))
        screen_rect = pygame.Rect(0, 0, self.width, self.height)

        for bubble in self.bubbles:
            force = bubble["radius"] * 0.0036
            bubble["vx"] -= delta_x * force
            bubble["vy"] -= delta_y * force
            decay = 0.85 ** steps
            displacement = (1 - decay) / 0.15
            bubble["x"] += bubble["vx"] * displacement
            bubble["y"] += bubble["vy"] * displacement - bubble["speed"] * steps
            bubble["vx"] *= decay
            bubble["vy"] *= decay
            radius = bubble["radius"]
            if bubble["y"] + radius < 0:
                bubble["y"] = self.height + radius
                bubble["x"] = random.uniform(0, self.width)
            elif bubble["y"] - radius > self.height:
                bubble["y"] = -radius
            if bubble["x"] + radius < 0:
                bubble["x"] = self.width + radius
            elif bubble["x"] - radius > self.width:
                bubble["x"] = -radius
            bubble_rect = bubble["image"].get_rect(
                topleft=(int(bubble["x"] - radius), int(bubble["y"] - radius))
            )
            if not screen_rect.colliderect(bubble_rect):
                continue
            surface.blit(bubble["image"], bubble_rect)

        if charging and len(self.charging_bubbles) < 20 and random.random() < 1 - 0.88 ** steps:
            self.charging_bubbles.append([random.randrange(self.width), self.height + 8,
                                          random.randint(3, 7), random.uniform(0.7, 1.5)])
        for bubble in self.charging_bubbles[:]:
            bubble[1] -= bubble[3] * steps
            if bubble[1] < -bubble[2]:
                self.charging_bubbles.remove(bubble)
                continue
            x, y, radius, _ = bubble
            bubble_rect = pygame.Rect(
                int(x - radius), int(y - radius), radius * 2 + 2, radius * 2 + 2
            )
            if not screen_rect.colliderect(bubble_rect):
                continue
            pygame.draw.circle(surface, theme_color("charge_bubble"), (int(x), int(y)), radius, 1)
            pygame.draw.circle(surface, theme_color("charge_specular"), (int(x - radius / 3), int(y - radius / 3)), 1)


def draw_header(surface, title, title_font, hint, hint_font):
    width = surface.get_width()
    header = filled_surface((width, 60), theme_color("surface", 120))
    surface.blit(header, (0, 0))
    pygame.draw.line(surface, theme_color("border"), (20, 59), (width - 20, 59))
    surface.blit(title_font.render(title, True, theme_color("text")), (24, 15))
    text = hint_font.render(hint, True, theme_color("text_muted"))
    surface.blit(text, (width - text.get_width() - 24, 22))


def draw_glass_row(surface, rect, selected=False):
    rect = pygame.Rect(rect)
    screen_rect = pygame.Rect(0, 0, min(800, surface.get_width()), min(480, surface.get_height()))
    if not screen_rect.colliderect(rect):
        return False
    color = theme_color("accent", 110) if selected else theme_color("surface_light", 130)
    border = theme_color("glass", 210) if selected else theme_color("border", 85)
    panel = rounded_panel(tuple(rect.size), color, border, 18)
    surface.blit(panel, rect)
    return True
