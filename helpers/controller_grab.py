"""Keep controller input away from games while the launcher's menus are up.

Games such as Moonlight read controllers whether or not they have focus. An
exclusive evdev grab on the launcher's own SDL file handles stops that, while
the launcher keeps receiving events. The kernel drops the grab if we exit.
"""
import fcntl
import os

import pygame


EVIOCGRAB = 0x40044590
_grabbed = False


def _event_devices():
    """This process's open evdev handles; under Sway those are only SDL's controllers."""
    for name in os.listdir("/proc/self/fd"):
        try:
            if os.readlink(f"/proc/self/fd/{name}").startswith("/dev/input/event"):
                yield int(name)
        except OSError:
            continue


def _held(joy):
    try:
        return (any(joy.get_button(index) for index in range(joy.get_numbuttons()))
                or any(any(joy.get_hat(index)) for index in range(joy.get_numhats())))
    except pygame.error:
        return False


def capture_controllers(wanted, joysticks):
    """Call every frame, so controllers plugged in while capturing are included."""
    global _grabbed
    if not wanted and not _grabbed:
        return
    devices = list(_event_devices())
    # Start between presses, so the game still sees the release of what opened the menu.
    if wanted and not _grabbed and (not devices or any(_held(joy) for joy in joysticks)):
        return
    for device in devices:
        try:
            fcntl.ioctl(device, EVIOCGRAB, int(wanted))
        except OSError:
            pass  # Already in the requested state, or unplugged.
    _grabbed = wanted
