import unittest
from unittest.mock import Mock, patch

import pygame
from helpers.controller_support import refresh_joysticks


class ControllerHotplugTests(unittest.TestCase):
    @patch("helpers.controller_support.pygame.joystick")
    def test_connect_and_disconnect(self, joystick):
        pad = Mock()
        joystick.Joystick.return_value = pad
        joystick.get_count.return_value = 1

        connected = refresh_joysticks([])
        self.assertEqual(connected, [pad])
        pad.init.assert_called_once()
        self.assertIs(refresh_joysticks(connected), connected)

        joystick.get_count.return_value = 0
        self.assertEqual(refresh_joysticks(connected), [])

    @patch("helpers.controller_support.pygame.joystick")
    def test_replacement_at_same_device_count(self, joystick):
        old = Mock()
        replacement = Mock()
        joystick.get_count.return_value = 1
        joystick.Joystick.return_value = replacement

        removed = pygame.event.Event(pygame.JOYDEVICEREMOVED, instance_id=1)
        added = pygame.event.Event(pygame.JOYDEVICEADDED, device_index=0)
        self.assertEqual(refresh_joysticks([old], [removed, added]), [replacement])
        replacement.init.assert_called_once()


if __name__ == "__main__":
    unittest.main()
