import json
import os
import sys

import pygame


SFX_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sfx")
AUDIO_CONFIG = os.path.join(os.path.dirname(SFX_DIR), "config", "audio_mixer.json")

DEFAULT_VOLUMES = {
    "launcher": {
        "startup": 0.6, "shutdown": 0.6, "move": 0.3, "select": 0.6,
        "resume": 0.6, "minor_select": 0.7, "minor_back": 0.5,
        "overlay_open": 0.6, "submenu_open": 0.6, "back": 0.4,
        "capture": 0.6, "volume": 0.4, "close_confirm": 0.6,
        "game_close": 0.6, "return_home": 0.6,
    },
    "system_apps": {
        "move": 0.2, "minor_select": 0.5, "select": 0.6,
        "minor_back": 1.0, "back": 0.4,
    },
}


def load_sfx_volumes(scope):
    volumes = DEFAULT_VOLUMES[scope].copy()
    try:
        with open(AUDIO_CONFIG, encoding="utf-8") as file:
            config = json.load(file)
    except (OSError, UnicodeError, ValueError) as error:
        print(f"Cannot read audio mixer config {AUDIO_CONFIG}: {error}; using default volumes", file=sys.stderr)
        return volumes
    if not isinstance(config, dict):
        print(f"Invalid audio mixer config {AUDIO_CONFIG}: expected an object; using default volumes", file=sys.stderr)
        return volumes
    for key in config.keys() - DEFAULT_VOLUMES.keys():
        print(f"Unknown audio mixer section {key!r} in {AUDIO_CONFIG}", file=sys.stderr)
    section = config.get(scope, {})
    if not isinstance(section, dict):
        print(f"Invalid audio mixer section {scope!r} in {AUDIO_CONFIG}; using default volumes", file=sys.stderr)
        return volumes
    for name, value in section.items():
        if name not in volumes:
            print(f"Unknown sound {scope}.{name} in {AUDIO_CONFIG}", file=sys.stderr)
        elif isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
            print(f"Invalid volume for {scope}.{name} in {AUDIO_CONFIG}: expected a number from 0 to 1", file=sys.stderr)
        else:
            volumes[name] = value
    return volumes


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
        volumes = load_sfx_volumes("system_apps")
        if not pygame.mixer.get_init():
            try:
                pygame.mixer.init()
            except pygame.error as error:
                print(f"Audio unavailable; continuing without sound: {error}", file=sys.stderr)
        self.move = load_sfx("move", volumes["move"])
        self.select = load_sfx("minor_select", volumes["minor_select"]) or load_sfx("select", volumes["select"])
        self.back = load_sfx("minor_back", volumes["minor_back"]) or load_sfx("back", volumes["back"]) or self.move

    def play(self, name):
        sound = getattr(self, name)
        if sound:
            sound.play()

    def exit(self):
        if self.back:
            self.back.play()
            pygame.time.wait(min(250, round(self.back.get_length() * 1000)))
