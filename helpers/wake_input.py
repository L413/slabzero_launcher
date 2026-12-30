import pygame


# Sticks and triggers jitter while untouched; only a clear movement should wake.
AXIS_WAKE_DELTA = 0.35
# Powering off the output can itself generate pointer motion.
MOUSE_SETTLE_MS = 2000
INPUT_TYPES = (
    pygame.KEYDOWN, pygame.KEYUP, pygame.TEXTINPUT, pygame.JOYBUTTONDOWN,
    pygame.JOYBUTTONUP, pygame.JOYAXISMOTION, pygame.JOYHATMOTION,
    pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION,
    pygame.MOUSEWHEEL, pygame.FINGERDOWN, pygame.FINGERUP, pygame.FINGERMOTION,
)


def wake_input(event):
    if event.type == pygame.JOYHATMOTION:
        return any(event.value)
    return event.type in (
        pygame.KEYDOWN, pygame.JOYBUTTONDOWN, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
        pygame.MOUSEWHEEL, pygame.FINGERDOWN, pygame.FINGERUP, pygame.FINGERMOTION,
    )


class WakeInputFilter:
    def __init__(self, deadzone):
        self.deadzone = deadzone
        self.keys = set()
        self.buttons = set()
        self.axes = set()
        self.hats = set()
        self.mouse_buttons = set()
        self.fingers = set()
        self.rest_axes = {}
        self.slept_at = 0

    def arm(self, now, joysticks):
        self.slept_at = now
        # Triggers rest at -1, so movement is measured from where each axis was.
        self.rest_axes = {(joy.get_instance_id(), axis): joy.get_axis(axis)
                          for joy in joysticks for axis in range(joy.get_numaxes())}

    def wakes(self, event, now):
        if event.type == pygame.JOYAXISMOTION:
            key = (getattr(event, "instance_id", getattr(event, "joy", None)), event.axis)
            return abs(event.value - self.rest_axes.get(key, 0)) > AXIS_WAKE_DELTA
        if event.type == pygame.MOUSEMOTION:
            return now - self.slept_at >= MOUSE_SETTLE_MS and any(event.rel)
        return wake_input(event)

    @staticmethod
    def without_input(events):
        return [event for event in events if event.type not in INPUT_TYPES]

    @property
    def blocks_direction(self):
        return bool(self.keys or self.axes or self.hats)

    def consume_wake_events(self, events):
        for event in events:
            if wake_input(event) or event.type == pygame.JOYAXISMOTION:
                if event.type == pygame.KEYDOWN:
                    self.keys.add(event.key)
                elif event.type == pygame.JOYBUTTONDOWN:
                    self.buttons.add((getattr(event, "instance_id", getattr(event, "joy", None)),
                                      event.button))
                elif event.type == pygame.JOYAXISMOTION:
                    if event.axis in (0, 1) and abs(event.value) > self.deadzone:
                        self.axes.add((getattr(event, "instance_id", getattr(event, "joy", None)),
                                       event.axis))
                    else:
                        self._blocked(event)
                elif event.type == pygame.JOYHATMOTION:
                    self.hats.add((getattr(event, "instance_id", getattr(event, "joy", None)),
                                   getattr(event, "hat", 0)))
                elif event.type == pygame.MOUSEBUTTONDOWN:
                    self.mouse_buttons.add(event.button)
                elif event.type in (pygame.FINGERDOWN, pygame.FINGERMOTION):
                    self.fingers.add(getattr(event, "finger_id", None))
            else:
                self._blocked(event)
            if event.type in (pygame.MOUSEBUTTONUP, pygame.FINGERUP):
                self._blocked(event)
        return self.without_input(events)

    def _blocked(self, event):
        device = getattr(event, "instance_id", getattr(event, "joy", None))
        if event.type in (pygame.KEYDOWN, pygame.KEYUP) and event.key in self.keys:
            if event.type == pygame.KEYUP:
                self.keys.discard(event.key)
            return True
        if event.type in (pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP):
            key = (device, event.button)
            if key in self.buttons:
                if event.type == pygame.JOYBUTTONUP:
                    self.buttons.discard(key)
                return True
        if event.type == pygame.JOYAXISMOTION:
            key = (device, event.axis)
            if key in self.axes:
                if abs(event.value) <= self.deadzone:
                    self.axes.discard(key)
                return True
        if event.type == pygame.JOYHATMOTION:
            key = (device, getattr(event, "hat", 0))
            if key in self.hats:
                if not any(event.value):
                    self.hats.discard(key)
                return True
        if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            if event.button in self.mouse_buttons or (self.fingers and getattr(event, "touch", False)):
                if event.type == pygame.MOUSEBUTTONUP:
                    self.mouse_buttons.discard(event.button)
                return True
        if event.type in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP):
            finger = getattr(event, "finger_id", None)
            if finger in self.fingers:
                if event.type == pygame.FINGERUP:
                    self.fingers.discard(finger)
                return True
        if event.type == pygame.JOYDEVICEREMOVED:
            self.buttons = {key for key in self.buttons if key[0] != device}
            self.axes = {key for key in self.axes if key[0] != device}
            self.hats = {key for key in self.hats if key[0] != device}
        return False

    def filter(self, events):
        return [event for event in events if not self._blocked(event)]
