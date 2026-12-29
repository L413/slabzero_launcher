import sys

import pygame

from helpers.settings_store import DEFAULTS, load_settings


IDLE_DELAY_MS = 5000


def activity_frame_rate(settings, last_activity, now, animating=False):
    if animating or now - last_activity < IDLE_DELAY_MS:
        return settings["launcher_fps"]
    return settings["idle_fps"]


def meaningful_input(event, deadzone=0.55):
    if event.type == pygame.JOYAXISMOTION:
        return event.axis in (0, 1) and abs(event.value) > deadzone
    if event.type == pygame.JOYHATMOTION:
        return any(event.value)
    return event.type in (
        pygame.KEYDOWN, pygame.KEYUP, pygame.TEXTINPUT,
        pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP,
        pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEWHEEL,
        pygame.WINDOWFOCUSGAINED,
    )


class MenuFramePacer:
    def __init__(self, settings=None):
        if settings is None:
            try:
                settings = load_settings()
            except (OSError, ValueError) as error:
                print(f"Cannot load menu FPS settings: {error}; using defaults", file=sys.stderr)
                settings = DEFAULTS
        self.settings = settings
        self.last_activity = pygame.time.get_ticks()

    def rate(self, events=(), active=False):
        now = pygame.time.get_ticks()
        if any(meaningful_input(event, self.settings["deadzone"]) for event in events) or active:
            self.last_activity = now
        return activity_frame_rate(self.settings, self.last_activity, now)
