import math
import random

import pygame


class AeroBackground:
    def __init__(self, width=800, height=480):
        self.width = width
        self.height = height
        self.background = pygame.Surface((width, height))
        top, bottom = (15, 70, 122), (9, 94, 103)
        for y in range(height):
            blend = y / height
            color = tuple(int(a * (1 - blend) + b * blend) for a, b in zip(top, bottom))
            pygame.draw.line(self.background, color, (0, y), (width, y))

        atmosphere = pygame.Surface((width, height), pygame.SRCALPHA)
        pygame.draw.ellipse(atmosphere, (150, 233, 255, 18), (-180, -250, 1000, 480))
        pygame.draw.ellipse(atmosphere, (122, 240, 216, 15), (130, 300, 900, 360))
        self.background.blit(atmosphere, (0, 0))
        self.base_background = self.background.copy()
        static_waves = pygame.Surface((width, height), pygame.SRCALPHA)
        for offset in range(3):
            points = [(x, int(350 + offset * 14 + 24 * math.sin(x / 180 + offset * 0.6)))
                      for x in range(0, width + 1, 8)]
            pygame.draw.lines(static_waves, (185, 250, 255, 25 - offset * 5), False, points, 2)
        self.background.blit(static_waves, (0, 0))
        self.wave_layer = pygame.Surface((width, height), pygame.SRCALPHA)

        self.bubbles = []
        for _ in range(30):
            radius = random.randint(5, 20)
            image = pygame.Surface((radius * 2 + 2, radius * 2 + 2), pygame.SRCALPHA)
            center = (radius + 1, radius + 1)
            pygame.draw.circle(image, (183, 238, 255, 18), center, radius)
            pygame.draw.circle(image, (221, 252, 255, 115), center, radius, 1)
            pygame.draw.arc(image, (255, 255, 255, 190),
                            (4, 4, radius * 2 - 6, radius * 2 - 6), 0.9, 2.4, 2)
            self.bubbles.append({
                "x": random.uniform(0, width), "y": random.uniform(0, height),
                "radius": radius, "speed": random.uniform(0.18, 0.55),
                "vx": 0.0, "vy": 0.0, "image": image,
            })

    def draw(self, surface, delta_x=0, delta_y=0):
        surface.blit(self.base_background, (0, 0))
        self.wave_layer.fill((0, 0, 0, 0))
        phase = pygame.time.get_ticks() * 0.00065
        for offset in range(3):
            points = [(x, int(350 + offset * 14 + 24 * math.sin(x / 180 + offset * 0.6 - phase)))
                      for x in range(0, self.width + 1, 8)]
            pygame.draw.lines(self.wave_layer, (185, 250, 255, 25 - offset * 5), False, points, 2)
        surface.blit(self.wave_layer, (0, 0))

        for bubble in self.bubbles:
            force = bubble["radius"] * 0.0036
            bubble["vx"] -= delta_x * force
            bubble["vy"] -= delta_y * force
            bubble["x"] += bubble["vx"]
            bubble["y"] += bubble["vy"] - bubble["speed"]
            bubble["vx"] *= 0.85
            bubble["vy"] *= 0.85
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
            surface.blit(bubble["image"], (int(bubble["x"] - radius), int(bubble["y"] - radius)))


def draw_header(surface, title, title_font, hint, hint_font):
    width = surface.get_width()
    header = pygame.Surface((width, 60), pygame.SRCALPHA)
    header.fill((9, 41, 75, 120))
    surface.blit(header, (0, 0))
    pygame.draw.line(surface, (106, 183, 205), (20, 59), (width - 20, 59))
    surface.blit(title_font.render(title, True, (240, 252, 255)), (24, 15))
    text = hint_font.render(hint, True, (195, 234, 243))
    surface.blit(text, (width - text.get_width() - 24, 22))


def draw_glass_row(surface, rect, selected=False):
    rect = pygame.Rect(rect)
    panel = pygame.Surface(rect.size, pygame.SRCALPHA)
    color = (150, 229, 244, 110) if selected else (8, 48, 77, 130)
    border = (217, 252, 255, 210) if selected else (127, 207, 225, 85)
    pygame.draw.rect(panel, color, panel.get_rect(), border_radius=18)
    pygame.draw.rect(panel, border, panel.get_rect(), width=1, border_radius=18)
    surface.blit(panel, rect)
