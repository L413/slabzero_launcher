from functools import lru_cache
import os
import sys
import time

import pygame
from pygame._sdl2 import controller
from helpers.settings_store import load_settings


BUTTON_NAMES = ("a", "b", "x", "y", "leftshoulder", "rightshoulder", "back", "start",
                "dpup", "dpdown", "dpleft", "dpright")
_last_wsl_device_check = 0.0
_wsl_device_signature = None
_swap_ab = False


def reload_button_preferences():
    global _swap_ab
    try:
        _swap_ab = load_settings()["swap_ab"]
    except (OSError, ValueError) as error:
        print(f"Cannot load controller preferences: {error}", file=sys.stderr)


def _logical_button(button):
    return 1 - button if _swap_ab and button in (0, 1) else button


reload_button_preferences()


def _wsl_input_devices():
    devices = []
    try:
        entries = os.scandir("/dev/input")
    except FileNotFoundError:
        return ()
    with entries:
        for entry in entries:
            if not ((entry.name.startswith("event") and entry.name[5:].isdigit()) or
                    (entry.name.startswith("js") and entry.name[2:].isdigit())):
                continue
            try:
                stat = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            devices.append((entry.name, stat.st_dev, stat.st_ino, stat.st_rdev, stat.st_ctime_ns))
    return tuple(sorted(devices))


@lru_cache(maxsize=32)
def _button_mapping(joy):
    if not controller.get_init():
        controller.init()
    if not controller.is_controller(joy.get_id()):
        return None
    gamepad = controller.Controller.from_joystick(joy)
    try:
        mapping = gamepad.get_mapping()
    finally:
        gamepad.quit()
    return {
        index: int(value[1:])
        for index, name in enumerate(BUTTON_NAMES)
        if (value := mapping.get(name, "")).startswith("b") and value[1:].isdigit()
    }


def button_for_event(event, joysticks):
    instance_id = getattr(event, "instance_id", None)
    if instance_id is None:
        return _logical_button(event.button)
    joy = next((joy for joy in joysticks if joy.get_instance_id() == instance_id), None)
    if joy is None:
        return None
    mapping = _button_mapping(joy)
    if mapping is None:
        return _logical_button(event.button)
    return _logical_button(next((button for button, physical in mapping.items() if physical == event.button), None))


def button_is_pressed(joy, button):
    mapping = _button_mapping(joy)
    button = _logical_button(button)
    physical = button if mapping is None else mapping.get(button)
    return physical is not None and physical < joy.get_numbuttons() and joy.get_button(physical)


def refresh_joysticks(joysticks, events=()):
    global _last_wsl_device_check, _wsl_device_signature
    now = time.monotonic()
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        if now - _last_wsl_device_check >= 1:
            _last_wsl_device_check = now
            signature = _wsl_input_devices()
            if _wsl_device_signature is not None and signature != _wsl_device_signature:
                if controller.get_init():
                    controller.quit()
                pygame.joystick.quit()
                pygame.joystick.init()
                _button_mapping.cache_clear()
                joysticks = []
                print("WSL input devices changed; refreshing controllers.", file=sys.stderr)
            _wsl_device_signature = signature
    count = pygame.joystick.get_count()
    changed = any(
        event.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED)
        for event in events
    )
    if len(joysticks) != count or changed:
        _button_mapping.cache_clear()
        joysticks = [pygame.joystick.Joystick(index) for index in range(count)]
        for joy in joysticks:
            joy.init()
    return joysticks
