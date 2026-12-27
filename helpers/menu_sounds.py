import json
import os
import sys

import pygame


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SFX_DIR = os.path.join(ROOT, "assets", "sfx")
AUDIO_CONFIG = os.path.join(ROOT, "config", "audio_mixer.json")

BALANCED_VOLUMES = {
    "move": 0.35, "minor_select": 0.55, "minor_back": 0.55,
    "select": 0.65, "resume": 0.65, "screenshot": 0.90,
    "startup": 0.70, "superstartup": 0.70, "shutdown": 0.70, "bgm": 0.35,
    "overlay_open": 0.55, "submenu_open": 0.55, "back": 0.55,
    "capture": 0.90, "volume": 0.35, "close_confirm": 0.55,
    "game_close": 0.65, "return_home": 0.55,
}
DEFAULT_VOLUMES = {scope: BALANCED_VOLUMES.copy() for scope in ("launcher", "system_apps")}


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


def sound_paths(filename):
    for ext in (".wav", ".mp3", ".ogg"):
        path = os.path.join(SFX_DIR, filename + ext)
        if os.path.isfile(path):
            yield path


def load_sfx(filename, volume=0.5):
    if not pygame.mixer.get_init():
        return None
    for path in sound_paths(filename):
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
        self.select = load_sfx("select", volumes["select"])
        self.minor_select = load_sfx("minor_select", volumes["minor_select"]) or self.select
        self.select = self.select or self.minor_select
        self.back = load_sfx("minor_back", volumes["minor_back"]) or load_sfx("back", volumes["back"]) or self.move
        self.shutdown = load_sfx("shutdown", volumes["shutdown"])

    def play(self, name):
        sound = getattr(self, name)
        if sound:
            sound.play()

    def exit(self):
        if self.back and os.environ.get("SLABZERO_LAUNCHER_PARENT") != "1":
            self.back.play()
            pygame.time.wait(min(250, round(self.back.get_length() * 1000)))

    def play_wait(self, name):
        sound = getattr(self, name)
        if sound:
            channel = sound.play()
            if channel:
                pygame.time.wait(round(sound.get_length() * 1000))
            else:
                print(f"Cannot play {name}: no audio channel available", file=sys.stderr)


def keyboard_sound(keyboard, action):
    if action == "back" or (action == "select" and keyboard.rows[keyboard.row][keyboard.column] == "DELETE"):
        return "back"
    if action == "select":
        return "minor_select"
    return "move"
