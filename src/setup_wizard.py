import copy
import os
from concurrent.futures import ThreadPoolExecutor

import pygame

from helpers.aero_theme import draw_glass_row, draw_header
from helpers.controller_support import button_for_event
from helpers.input_repeat import HeldRepeat
from helpers.library_state import load_library_state, save_library_state
from helpers.menu_sounds import MenuSounds, keyboard_sound
from helpers.settings_store import load_settings, save_settings
from helpers.theme import color
from src.osk import OnScreenKeyboard
from src import settings_services as service


class SetupWizard:
    def __init__(self, categories, settings_path, library_path):
        self.settings_path = settings_path
        self.library_path = library_path
        self.settings = load_settings(settings_path)
        self.library = copy.deepcopy(load_library_state(library_path))
        self.apps = [item for category in categories if not category["id"].startswith("__")
                     for item in category["items"]
                     if item.get("exec")]
        self.step = 0
        self.selected = 0
        self.networks = []
        self.wifi_mock = False
        self.message = "Scanning Wi-Fi..."
        self.keyboard = None
        self.sounds = MenuSounds()
        self.network = None
        self.held_axes = set()
        self.repeat = HeldRepeat()
        self.done = False
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.future_kind = "scan"
        self.future = self.worker.submit(service.scan_wifi)

    def poll(self, joysticks=()):
        for event in self.repeat.events(joysticks):
            self.event(event, joysticks)
        if self.future is None or not self.future.done():
            return
        future, kind = self.future, self.future_kind
        self.future = None
        try:
            result = future.result()
            if kind == "scan":
                self.networks, self.wifi_mock = result.networks, result.mock
                self.message = result.error or f"Current: {result.ssid}" + (" (demo)" if self.wifi_mock else "")
            else:
                self.message = "Connected"
        except (OSError, RuntimeError, ValueError) as error:
            self.message = str(error)

    def submit(self, kind, function, *args):
        if self.future is not None:
            self.message = "Please wait for Wi-Fi"
            return
        self.future_kind = kind
        self.future = self.worker.submit(function, *args)
        self.message = "Working..."

    def event(self, event, joysticks):
        if self.keyboard and event.type == pygame.TEXTINPUT:
            self.keyboard.text(event.text)
            self.sounds.play("minor_select")
            return
        if self.keyboard and event.type == pygame.KEYDOWN and event.key == pygame.K_BACKSPACE:
            self.keyboard.value = self.keyboard.value[:-1]
            self.sounds.play("back")
            return
        action = None
        if event.type == pygame.KEYDOWN:
            action = {pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left",
                      pygame.K_RIGHT: "right", pygame.K_RETURN: "select", pygame.K_KP_ENTER: "select",
                      pygame.K_ESCAPE: "back"}.get(event.key)
        elif event.type == pygame.JOYBUTTONDOWN:
            action = {0: "select", 1: "back", 8: "up", 9: "down", 10: "left", 11: "right"}.get(
                button_for_event(event, joysticks))
        elif event.type == pygame.JOYHATMOTION:
            x, y = event.value
            action = ("right" if x > 0 else "left") if x else ("up" if y > 0 else "down") if y else None
        elif event.type == pygame.JOYAXISMOTION and event.axis in (0, 1):
            axis = (getattr(event, "instance_id", 0), event.axis)
            if abs(event.value) < 0.4:
                self.held_axes.discard(axis)
            elif abs(event.value) > 0.6 and axis not in self.held_axes:
                self.held_axes.add(axis)
                action = (("right" if event.value > 0 else "left") if event.axis == 0
                          else ("down" if event.value > 0 else "up"))
        if action:
            self.action(action)

    def action(self, action):
        if self.keyboard:
            self.sounds.play(keyboard_sound(self.keyboard, action))
            result = self.keyboard.action(action)
            if result in ("done", "cancel"):
                password = self.keyboard.value
                self.keyboard = None
                pygame.key.stop_text_input()
                if result == "done":
                    self.submit("connect", service.connect_wifi, self.network, password)
            return
        if action == "back" and self.step:
            self.sounds.play("back")
            self.step -= 1
            self.selected = 0
            return
        if self.step == 1:
            if action in ("left", "right"):
                self.sounds.play("move")
                delta = -0.05 if action == "left" else 0.05
                self.settings["deadzone"] = round(max(0.05, min(0.95, self.settings["deadzone"] + delta)), 2)
            elif action == "select":
                self.sounds.play("minor_select")
                self.step, self.selected = 2, 0
            return
        choices = self.networks if self.step == 0 else self.apps
        if action in ("up", "down"):
            self.sounds.play("move")
            self.selected = (self.selected + (-1 if action == "up" else 1)) % (len(choices) + 1)
        elif self.step == 2 and self.selected < len(choices) and action in ("left", "right"):
            self.sounds.play("minor_select")
            path = os.path.normcase(os.path.abspath(choices[self.selected]["dir"]))
            self.settings["default_app"] = path if action == "right" else ""
        elif action == "select":
            if self.selected == len(choices):
                if self.step == 0:
                    self.sounds.play("minor_select")
                    self.step, self.selected = 1, 0
                else:
                    self.finish()
                    if self.done:
                        self.sounds.play("select")
            elif self.step == 0:
                self.sounds.play("minor_select")
                network = choices[self.selected]
                if self.wifi_mock:
                    self.message = "Demo network cannot be connected"
                elif network["active"]:
                    self.message = f'Already connected to {network["ssid"]}'
                elif network.get("uuid"):
                    self.submit("connect", service.connect_wifi, network, None)
                elif network["security"] not in ("", "--"):
                    self.network = network
                    self.keyboard = OnScreenKeyboard("Wi-Fi password", secret=True)
                    pygame.key.start_text_input()
                else:
                    self.submit("connect", service.connect_wifi, network, "")
            else:
                self.sounds.play("minor_select")
                path = os.path.normcase(os.path.abspath(choices[self.selected]["dir"]))
                favorites = self.library["favorites"]
                if path in favorites:
                    favorites.remove(path)
                else:
                    favorites.append(path)

    def finish(self):
        self.settings["setup_completed"] = True
        try:
            save_library_state(self.library_path, self.library)
            save_settings(self.settings, self.settings_path)
        except (OSError, ValueError) as error:
            self.settings["setup_completed"] = False
            self.message = f"Cannot save setup: {error}"
            return
        self.done = True

    def draw(self, screen, font, small, title, joysticks):
        draw_header(screen, "First-time setup", title, f"Step {self.step + 1} / 3", small)
        draw_glass_row(screen, (55, 80, 690, 330))
        if self.step == 1:
            screen.blit(title.render("Analog stick / deadzone", True, color("text")), (80, 105))
            axes = []
            if joysticks:
                joy = joysticks[0]
                axes = [joy.get_axis(i) for i in range(min(2, joy.get_numaxes()))]
            detail = "  ".join(f"{axis:+.2f}" for axis in axes) if axes else "No controller detected"
            lines = [f"Stick: {detail}", f'Deadzone: {self.settings["deadzone"]:.2f}',
                     "Left/right adjusts the deadzone; A/Enter continues."]
            for index, line in enumerate(lines):
                screen.blit(font.render(line, True, color("text")), (80, 160 + index * 45))
        else:
            choices = self.networks if self.step == 0 else self.apps
            heading = "Connect Wi-Fi" if self.step == 0 else "Favorites and default app"
            screen.blit(title.render(heading, True, color("text")), (80, 95))
            start = max(0, min(self.selected - 3, max(0, len(choices) - 4)))
            for row, index in enumerate(range(start, min(len(choices) + 1, start + 5))):
                rect = pygame.Rect(75, 135 + row * 48, 650, 42)
                draw_glass_row(screen, rect, index == self.selected)
                if index == len(choices):
                    label = "Next / Skip" if self.step == 0 else "Finish setup"
                elif self.step == 0:
                    label = choices[index]["ssid"]
                else:
                    item = choices[index]
                    path = os.path.normcase(os.path.abspath(item["dir"]))
                    label = ("* " if path in self.library["favorites"] else "") + item["name"]
                    if path == self.settings["default_app"]:
                        label += " (default)"
                screen.blit(font.render(label[:55], True, color("text")), (90, rect.y + 10))
            if self.step == 2:
                screen.blit(small.render("A: favorite   Right: default   Left: clear", True, color("text_muted")),
                            (80, 378))
        screen.blit(small.render(self.message[:90], True, color("text_muted")), (65, 430))
        if self.keyboard:
            self.keyboard.draw(screen, font, small)

    def close(self):
        self.worker.shutdown(wait=False, cancel_futures=True)
