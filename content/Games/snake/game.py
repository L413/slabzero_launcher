"""Controller-friendly Snake test game for the 800x480 display."""
import json
import os
from pathlib import Path
import random
import sys

import pygame

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from helpers.aero_theme import AeroBackground, draw_glass_row, draw_header
from helpers.controller_support import button_for_event, refresh_joysticks
from helpers.menu_sounds import load_sfx
from helpers.render_cache import CachedFont, filled_surface
from helpers.theme import color as theme_color


WIDTH, HEIGHT = 800, 480
CELL = 20
TOP = 60
COLUMNS, ROWS = WIDTH // CELL, (HEIGHT - TOP) // CELL
DEADZONE = 0.55
DIRECTIONS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


def score_file():
    return Path.home() / ".local" / "share" / "slabzero" / "snake.json"


def load_high_score():
    try:
        return max(0, int(json.loads(score_file().read_text(encoding="utf-8"))["high_score"]))
    except (OSError, ValueError, TypeError, KeyError):
        return 0


def save_high_score(score):
    try:
        score_file().parent.mkdir(parents=True, exist_ok=True)
        score_file().write_text(json.dumps({"high_score": score}), encoding="utf-8")
    except OSError as error:
        print(f"Cannot save high score: {error}", file=sys.stderr)


class Snake:
    def __init__(self, high_score=0, rng=random):
        self.rng = rng
        self.high_score = high_score
        self.reset()

    def reset(self):
        x, y = COLUMNS // 2, ROWS // 2
        self.body = [(x, y), (x - 1, y), (x - 2, y)]
        self.previous = list(self.body)
        self.direction = DIRECTIONS["right"]
        self.turns = []
        self.score = 0
        self.over = False
        self.food = self.spawn_food()

    def spawn_food(self):
        occupied = set(self.body)
        free = [(x, y) for x in range(COLUMNS) for y in range(ROWS) if (x, y) not in occupied]
        return self.rng.choice(free) if free else None

    def turn(self, name):
        direction = DIRECTIONS[name]
        current = self.turns[-1] if self.turns else self.direction
        # Queue quick double turns; ignore repeats and reversing into the neck.
        if len(self.turns) < 2 and direction not in (current, (-current[0], -current[1])):
            self.turns.append(direction)

    def step_time(self):
        return max(65, 135 - self.score * 3)

    def step(self):
        """Advance one cell and return "eat", "over" or None."""
        if self.over:
            return None
        if self.turns:
            self.direction = self.turns.pop(0)
        head = (self.body[0][0] + self.direction[0], self.body[0][1] + self.direction[1])
        eating = head == self.food
        # The tail cell is free on this step unless the snake is growing.
        obstacles = self.body if eating else self.body[:-1]
        if not (0 <= head[0] < COLUMNS and 0 <= head[1] < ROWS) or head in obstacles:
            self.over = True
            self.previous = list(self.body)
            return "over"
        self.previous = list(self.body)
        self.body.insert(0, head)
        if not eating:
            self.body.pop()
            return None
        self.previous.append(self.previous[-1])
        self.score += 1
        self.high_score = max(self.high_score, self.score)
        self.food = self.spawn_food()
        if self.food is None:
            self.over = True
            return "over"
        return "eat"


def draw_game(screen, game, progress, paused, aero, fonts):
    title_font, font, small = fonts
    aero.draw(screen)
    screen.blit(filled_surface((WIDTH, HEIGHT - TOP), theme_color("surface_dark", 170)), (0, TOP))
    draw_header(screen, "Snake", title_font, "Start pause   B back   D-pad move", small)
    score = font.render(f"Score {game.score}     High score {game.high_score}", True, theme_color("text"))
    screen.blit(score, score.get_rect(center=(WIDTH // 2, 30)))

    if game.food:
        center = (game.food[0] * CELL + CELL // 2, TOP + game.food[1] * CELL + CELL // 2)
        pygame.draw.circle(screen, theme_color("accent_warning"), center, CELL // 2 - 2)
        pygame.draw.circle(screen, theme_color("specular"), (center[0] - 3, center[1] - 3), 2)
    for index in range(len(game.body) - 1, -1, -1):
        (x, y), (old_x, old_y) = game.body[index], game.previous[index]
        rect = pygame.Rect(round((old_x + (x - old_x) * progress) * CELL) + 1,
                           TOP + round((old_y + (y - old_y) * progress) * CELL) + 1, CELL - 2, CELL - 2)
        pygame.draw.rect(screen, theme_color("accent_alt" if index == 0 else "accent"), rect, border_radius=6)
        # Fill the corner that interpolation would otherwise open on turns.
        if index:
            corner = pygame.Rect(x * CELL + 1, TOP + y * CELL + 1, CELL - 2, CELL - 2)
            pygame.draw.rect(screen, theme_color("accent"), corner, border_radius=6)

    if game.over or paused:
        panel = pygame.Rect(200, 160, 400, 180)
        screen.blit(filled_surface((WIDTH, HEIGHT - TOP), theme_color("surface_dark", 150)), (0, TOP))
        draw_glass_row(screen, panel)
        lines = [(title_font, "Game Over" if game.over else "Paused", "text"),
                 (font, f"Score {game.score}     High score {game.high_score}", "text"),
                 (font, "Press A or Start to Restart" if game.over else "Press A or Start to resume", "text"),
                 (small, "B to exit", "text_muted")]
        for (line_font, text, color), y in zip(lines, (196, 238, 278, 314)):
            image = line_font.render(text, True, theme_color(color))
            screen.blit(image, image.get_rect(center=(WIDTH // 2, y)))


def main():
    pygame.init()
    pygame.joystick.init()
    flags = 0 if os.environ.get("SDL_VIDEODRIVER") == "dummy" else pygame.FULLSCREEN
    screen = pygame.display.set_mode((WIDTH, HEIGHT), flags)
    pygame.display.set_caption("Snake")
    pygame.mouse.set_visible(False)
    sounds = {"eat": load_sfx("minor_select", 0.6), "over": load_sfx("game_close", 0.6)}
    fonts = tuple(CachedFont(pygame.font.Font(None, size)) for size in (34, 24, 19))
    aero = AeroBackground()
    clock = pygame.time.Clock()
    game = Snake(load_high_score())
    saved_high_score = game.high_score
    paused = False
    focused = True
    elapsed = 0
    running = True
    joysticks = refresh_joysticks([])
    held_axes = set()
    keys = {pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left", pygame.K_RIGHT: "right",
            pygame.K_RETURN: "start", pygame.K_ESCAPE: "back"}
    buttons = {0: "confirm", 1: "back", 7: "start", 8: "up", 9: "down", 10: "left", 11: "right"}
    while running:
        delta = clock.tick(60)
        events = pygame.event.get()
        joysticks = refresh_joysticks(joysticks, events)
        for event in events:
            action = None
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.WINDOWFOCUSLOST:
                focused = False
                paused = not game.over
            elif event.type == pygame.WINDOWFOCUSGAINED:
                focused = True
            elif event.type == pygame.KEYDOWN:
                action = keys.get(event.key)
            elif not focused:
                # The compositor delivers pad input in the background; it belongs to the overlay.
                continue
            elif event.type == pygame.JOYBUTTONDOWN:
                action = buttons.get(button_for_event(event, joysticks))
            elif event.type == pygame.JOYHATMOTION:
                if event.value[0]:
                    action = "right" if event.value[0] > 0 else "left"
                elif event.value[1]:
                    action = "up" if event.value[1] > 0 else "down"
            elif event.type == pygame.JOYAXISMOTION and event.axis in (0, 1):
                if abs(event.value) <= DEADZONE:
                    held_axes.discard(event.axis)
                elif event.axis not in held_axes:
                    action = ("right" if event.value > 0 else "left") if event.axis == 0 else (
                        "down" if event.value > 0 else "up")
                    held_axes.add(event.axis)

            if action in ("start", "confirm"):
                if game.over:
                    game.reset()
                    paused, elapsed = False, 0
                elif paused or action == "start":
                    paused = not paused
            elif action == "back":
                if game.over or paused:
                    running = False
                else:
                    paused = True
            elif action in DIRECTIONS and not (paused or game.over):
                game.turn(action)

        if not (paused or game.over):
            elapsed += min(delta, 100)
            while elapsed >= game.step_time() and not game.over:
                elapsed -= game.step_time()
                result = game.step()
                if result and sounds[result]:
                    sounds[result].play()
        if game.high_score > saved_high_score and (game.over or paused or not running):
            save_high_score(game.high_score)
            saved_high_score = game.high_score
        progress = 1 if game.over else min(1, elapsed / game.step_time())
        draw_game(screen, game, progress, paused, aero, fonts)
        pygame.display.flip()
    if game.high_score > saved_high_score:
        save_high_score(game.high_score)
    pygame.quit()


if __name__ == "__main__":
    main()
