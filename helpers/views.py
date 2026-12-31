"""Menu screens that run inside the launcher loop or as standalone scripts.

A view has rate(events) -> fps, step(events), draw() (never flips), close(),
`running` and `exit_code`. Its module exposes create_view(screen, sounds).
"""
from functools import lru_cache
import importlib.util
import os

import pygame

from helpers import menu_sounds
from helpers.controller_support import refresh_joysticks
from helpers.frame_pacing import MenuFramePacer
from helpers.render_cache import CachedFont
from helpers.warp_transition import WarpPresenter


SIZE = (800, 480)
TRANSITION_MS = 200
SLIDE_PIXELS = 80


@lru_cache(maxsize=None)
def font(size):
    """Fonts shared by every view until pygame quits."""
    pygame.register_quit(font.cache_clear)
    return CachedFont(pygame.font.Font(None, size))


class View:
    running = True
    exit_code = 0

    def __init__(self, screen, sounds):
        self.screen = screen
        self.sounds = sounds
        self.pacer = MenuFramePacer()
        self.joysticks = refresh_joysticks([])

    def rate(self, events):
        return self.pacer.rate(events)

    def close(self):
        pass


def load_view(path):
    """Execute the module afresh so every opening starts with clean state."""
    name = "slabzero_view_" + os.path.basename(os.path.dirname(path))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.create_view


def run_standalone(create_view, caption):
    pygame.init()
    pygame.joystick.init()
    sounds = menu_sounds.MenuSounds()
    screen = pygame.display.set_mode(SIZE)
    pygame.mouse.set_visible(False)
    presenter = WarpPresenter(screen)
    pygame.display.set_caption(caption)
    clock = pygame.time.Clock()
    view = None
    try:
        view = create_view(screen, sounds)
        presenter.fps = view.pacer.settings["launcher_fps"]
        while view.running:
            events = pygame.event.get()
            clock.tick(view.rate(events))
            view.step(events)
            if view.running:
                view.draw()
                presenter.present(screen)
    finally:
        try:
            if view is not None:
                view.close()
        finally:
            try:
                sounds.exit()
            finally:
                pygame.quit()
    return view.exit_code


def snapshot(screen):
    """An opaque copy, so it can be faded with surface alpha."""
    copy = pygame.Surface(screen.get_size())
    copy.blit(screen, (0, 0))
    return copy


def transition(screen, outgoing, incoming, present, slide=0, fps=30, duration_ms=TRANSITION_MS):
    """Crossfade between two frames; slide=1 enters from the right, -1 from the left."""
    clock = pygame.time.Clock()
    start = pygame.time.get_ticks()
    while True:
        progress = min(1.0, (pygame.time.get_ticks() - start) / duration_ms)
        eased = progress * progress * (3 - 2 * progress)
        screen.blit(outgoing, (0, 0))
        incoming.set_alpha(round(255 * eased))
        screen.blit(incoming, (round(slide * SLIDE_PIXELS * (1 - eased)), 0))
        present()
        pygame.display.flip()
        pygame.event.pump()
        if progress >= 1.0:
            break
        clock.tick(fps)
    incoming.set_alpha(None)
