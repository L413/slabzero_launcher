import os
import sys

import pygame


SFX_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sfx")


def load_sfx(filename, volume=0.5):
    if not pygame.mixer.get_init():
        return None
    for ext in (".wav", ".mp3", ".ogg"):
        path = os.path.join(SFX_DIR, filename + ext)
        if os.path.exists(path):
            try:
                sound = pygame.mixer.Sound(path)
                sound.set_volume(volume)
                return sound
            except (OSError, pygame.error) as error:
                print(f"Cannot load sound {path}: {error}", file=sys.stderr)
    return None


class MenuSounds:
    def __init__(self):
        if not pygame.mixer.get_init():
            try:
                pygame.mixer.init()
            except pygame.error as error:
                print(f"Audio unavailable; continuing without sound: {error}", file=sys.stderr)
        self.move = load_sfx("move", 0.4)
        self.select = load_sfx("select", 0.6)
        self.back = load_sfx("back", 0.4) or self.move

    def play(self, name):
        sound = getattr(self, name)
        if sound:
            sound.play()

    def exit(self):
        if self.back:
            self.back.play()
            pygame.time.wait(min(250, round(self.back.get_length() * 1000)))
