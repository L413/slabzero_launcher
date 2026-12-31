"""Hold-to-repeat for menus, matching the home screen's icon carousel."""
import pygame


INITIAL_DELAY_MS = 350
REPEAT_MS = 110

_HATS = {"left": (-1, 0), "right": (1, 0), "up": (0, 1), "down": (0, -1)}
_KEYS = (("left", pygame.K_LEFT), ("right", pygame.K_RIGHT),
         ("up", pygame.K_UP), ("down", pygame.K_DOWN))


def held_direction(joysticks, deadzone):
    if pygame.display.get_init():
        keys = pygame.key.get_pressed()
        for direction, key in _KEYS:
            if keys[key]:
                return direction
    for joy in joysticks:
        for index in range(joy.get_numhats()):
            x, y = joy.get_hat(index)
            if x:
                return "right" if x > 0 else "left"
            if y:
                return "up" if y > 0 else "down"
        if joy.get_numaxes() >= 2:
            x, y = joy.get_axis(0), joy.get_axis(1)
            if max(abs(x), abs(y)) > deadzone:
                if abs(x) >= abs(y):
                    return "right" if x > 0 else "left"
                return "down" if y > 0 else "up"
    return None


class HeldRepeat:
    """The first press is handled from its event; this only supplies the repeats."""

    def __init__(self):
        self.direction = None
        self.next_at = 0

    def events(self, joysticks, deadzone=0.6):
        """Synthetic D-pad events for a direction that is still held."""
        direction = held_direction(joysticks, deadzone)
        now = pygame.time.get_ticks()
        if direction != self.direction:
            self.direction, self.next_at = direction, now + INITIAL_DELAY_MS
        elif direction and now >= self.next_at:
            self.next_at = now + REPEAT_MS
            return [pygame.event.Event(pygame.JOYHATMOTION, value=_HATS[direction])]
        return []
