import unittest
from unittest.mock import Mock, patch

import pygame
from helpers import controller_support
from helpers.controller_support import button_for_event, button_is_pressed, refresh_joysticks


class ControllerHotplugTests(unittest.TestCase):
    @patch.dict("helpers.controller_support.os.environ", {"WSL_DISTRO_NAME": "Debian"})
    @patch("helpers.controller_support.time.monotonic", return_value=10)
    @patch("helpers.controller_support._wsl_input_devices", return_value=(("event0", 1, 2, 3, 4),))
    @patch("helpers.controller_support.controller")
    @patch("helpers.controller_support.pygame.joystick")
    def test_wsl_reopens_changed_controller_without_hotplug_event(self, joystick, controller, devices, clock):
        old = Mock()
        replacement = Mock()
        joystick.get_count.return_value = 1
        joystick.Joystick.return_value = replacement
        controller.get_init.return_value = True
        with patch.object(controller_support, "_last_wsl_device_check", 0), \
                patch.object(controller_support, "_wsl_device_signature", (("event0", 1, 1, 3, 1),)):
            self.assertEqual(refresh_joysticks([old]), [replacement])
        controller.quit.assert_called_once()
        joystick.quit.assert_called_once()
        joystick.init.assert_called_once()
        replacement.init.assert_called_once()

    @patch.dict("helpers.controller_support.os.environ", {"WSL_DISTRO_NAME": "Debian"})
    @patch("helpers.controller_support.time.monotonic", return_value=10)
    @patch("helpers.controller_support._wsl_input_devices", return_value=(("event0", 1, 2, 3, 4),))
    @patch("helpers.controller_support.controller")
    @patch("helpers.controller_support.pygame.joystick")
    def test_wsl_rescans_when_controller_is_attached_after_disconnect(self, joystick, controller, devices, clock):
        replacement = Mock()
        joystick.get_count.return_value = 1
        joystick.Joystick.return_value = replacement
        controller.get_init.return_value = False
        with patch.object(controller_support, "_last_wsl_device_check", 0), \
                patch.object(controller_support, "_wsl_device_signature", ()):
            self.assertEqual(refresh_joysticks([]), [replacement])
        joystick.quit.assert_called_once()
        joystick.init.assert_called_once()
        replacement.init.assert_called_once()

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


class ControllerButtonTests(unittest.TestCase):
    @patch("helpers.controller_support._button_mapping")
    def test_mapped_buttons_and_held_delete_use_correct_device(self, mapping):
        pad = Mock()
        pad.get_instance_id.return_value = 10
        pad.get_numbuttons.return_value = 4
        pad.get_button.side_effect = lambda button: button == 2
        mapping.return_value = {0: 1, 1: 2, 2: 0, 3: 3, 6: 8, 7: 9}

        def event(button):
            return pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=10, button=button)

        self.assertEqual(button_for_event(event(1), [pad]), 0)
        self.assertEqual(button_for_event(event(2), [pad]), 1)
        self.assertEqual(button_for_event(event(0), [pad]), 2)
        self.assertEqual(button_for_event(event(8), [pad]), 6)
        self.assertEqual(button_for_event(event(9), [pad]), 7)
        self.assertIsNone(button_for_event(event(10), [pad]))
        self.assertIsNone(button_for_event(event(1), []))
        self.assertFalse(button_is_pressed(pad, 2))
        self.assertTrue(button_is_pressed(pad, 1))

    @patch("helpers.controller_support._button_mapping", return_value=None)
    def test_unmapped_controller_keeps_raw_buttons(self, mapping):
        pad = Mock()
        pad.get_instance_id.return_value = 4
        pad.get_numbuttons.return_value = 4
        pad.get_button.return_value = True
        event = pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=4, button=1)
        self.assertEqual(button_for_event(event, [pad]), 1)
        self.assertTrue(button_is_pressed(pad, 2))


if __name__ == "__main__":
    unittest.main()
