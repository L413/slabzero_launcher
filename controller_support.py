import pygame


def refresh_joysticks(joysticks, events=()):
    count = pygame.joystick.get_count()
    changed = any(
        event.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED)
        for event in events
    )
    if len(joysticks) != count or changed:
        joysticks = [pygame.joystick.Joystick(index) for index in range(count)]
        for joy in joysticks:
            joy.init()
    return joysticks
