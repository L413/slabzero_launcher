"""Now-playing card: title, artist and progress, plus its floating overlay window."""
import pygame

from helpers.compositor import NOW_PLAYING_TITLE
from helpers.theme import color as theme_color


CARD_SIZE = (480, 66)
CARD_TOP = 8
SCROLL_SPEED = 40  # pixels per second
SCROLL_PAUSE_MS = 2000
SCROLL_GAP = 48


def active(state):
    return state if state and state["status"] != "stopped" else None


def scroll_offset(text_width, width, now_ms):
    """Pixels to shift text left; it rests at the start before each loop."""
    if text_width <= width:
        return 0
    distance = text_width + SCROLL_GAP
    period = SCROLL_PAUSE_MS + distance * 1000 // SCROLL_SPEED
    return max(0, now_ms % period - SCROLL_PAUSE_MS) * SCROLL_SPEED // 1000


def _draw_line(surface, text, font, color, rect, now_ms):
    image = font.render(text, True, color)
    previous = surface.get_clip()
    surface.set_clip(rect.clip(previous))
    if image.get_width() <= rect.width:
        surface.blit(image, image.get_rect(midtop=rect.midtop))
    else:
        x = rect.x - scroll_offset(image.get_width(), rect.width, now_ms)
        surface.blit(image, (x, rect.y))
        surface.blit(image, (x + image.get_width() + SCROLL_GAP, rect.y))
    surface.set_clip(previous)
    return image.get_width() > rect.width


def draw(surface, rect, state, title_font, artist_font, now_ms):
    """Draw the track inside rect and return whether any text is scrolling."""
    title = state["title"]
    if state["status"] != "playing":
        title = f"{state['status'].title()}: {title}"
    scrolling = _draw_line(surface, title, title_font, theme_color("text"),
                           pygame.Rect(rect.x, rect.y, rect.width, title_font.get_height()), now_ms)
    scrolling |= _draw_line(surface, state["artist"], artist_font, theme_color("text_muted"),
                            pygame.Rect(rect.x, rect.y + 21, rect.width, artist_font.get_height()), now_ms)
    track = pygame.Rect(rect.x, rect.bottom - 5, rect.width, 5)
    pygame.draw.rect(surface, theme_color("surface_light"), track, border_radius=2)
    if state["duration"] > 0:
        filled = round(track.width * max(0, min(1, state["position"] / state["duration"])))
        if filled:
            pygame.draw.rect(surface, theme_color("accent_alt"),
                             (track.x, track.y, filled, track.height), border_radius=2)
    return scrolling


class FloatingCard:
    """A second window, so the card can sit at the top while the overlay menu stays docked."""

    def __init__(self, sway_command):
        self.sway_command = sway_command
        self.window = None
        self.renderer = None
        self.rules_added = False

    def show(self, surface):
        from pygame._sdl2 import video
        if self.window is None:
            if not self.rules_added:
                criteria = f'[title="^{NOW_PLAYING_TITLE}$"]'
                left = (800 - CARD_SIZE[0]) // 2
                # Without no_focus the card would take input away from the overlay menu.
                self.sway_command(f"no_focus {criteria}")
                for rule in ("floating enable", "border none", "opacity 0.9",
                             f"move position {left} {CARD_TOP}"):
                    self.sway_command(f"for_window {criteria} {rule}")
                self.rules_added = True
            self.window = video.Window(NOW_PLAYING_TITLE, size=CARD_SIZE)
            self.renderer = video.Renderer(self.window)
        texture = video.Texture.from_surface(self.renderer, surface)
        self.renderer.clear()
        texture.draw()
        self.renderer.present()

    def close(self):
        if self.window is not None:
            self.window.destroy()
            self.window = self.renderer = None
