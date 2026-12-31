import copy
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
for _path in (str(ROOT), str(ROOT / "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import pygame
from helpers.aero_theme import AeroBackground, draw_glass_row, draw_header, night_active
from helpers.backup import backup_config
from helpers import bluetooth_audio, file_drop, moonlight_support, portal_hostname, views
from helpers.controller_support import button_for_event, refresh_joysticks, reload_button_preferences
from helpers.cpu_profiles import PROFILES, apply_profile
from helpers.menu_sounds import MenuSounds, keyboard_sound
from helpers.launcher_control import CLOSE_LAUNCHER_EXIT, RESTART_LAUNCHER_EXIT
from helpers.frame_pacing import MenuFramePacer
from helpers.input_repeat import HeldRepeat
from helpers.render_cache import CachedFont, filled_surface
from helpers.settings_store import FPS_LIMITS, load_settings, save_settings
from helpers.theme import color as theme_color
from helpers.version import read_version
from helpers.warp_transition import WarpPresenter
from osk import OnScreenKeyboard
import settings_services as service


CATEGORIES = ("Wi-Fi", "Display", "Audio", "Moonlight", "Controller Test",
              "Power & Performance", "Bluetooth", "Launcher", "Maintenance")
CATEGORY_ORDER = (0, 6, 1, 2, 3, 4, 5, 7, 8)
SIDEBAR_SPACING = 38
ROW_HINTS = {
    "restart_launcher": "Reload the menu; the device stays on",
    "close_launcher": "Return to the desktop; the device stays on",
    "reboot": "Restart the entire device",
    "shutdown": "Power off the entire device",
    "update": "Install trusted repository updates",
    "backup": "Save a copy of device configuration",
    "app": "Must match an app name on the host PC",
    "direct_drm": "Closes the desktop while streaming",
}
RESTART_EXIT = 75
SETUP_EXIT = 76


class HostedPresenter:
    """The launcher flips the shared screen when Settings runs inside it."""
    fps = 30

    def present(self, screen):
        pass


class SettingsApp:
    def __init__(self, screen=None, sounds=None):
        if screen is None:
            pygame.init()
            pygame.joystick.init()
            self.screen = pygame.display.set_mode((800, 480))
            pygame.mouse.set_visible(False)
            self.warp_presenter = WarpPresenter(self.screen)
            pygame.display.set_caption("Slab Zero - Settings")
        else:
            self.screen = screen
            self.warp_presenter = HostedPresenter()
        self.font = views.font(25)
        self.small = views.font(20)
        self.title_font = views.font(32)
        self.version = read_version()
        self.update_target = None
        self.update_message = ""
        self.aero = AeroBackground()
        self.sounds = sounds or MenuSounds()
        self.clock = pygame.time.Clock()
        self.joysticks = refresh_joysticks([])
        self.controller_index = 0
        self.testing_controller = False
        self.held_axes = set()
        self.repeat = HeldRepeat()
        self.category = 0
        self.panel = False
        self.selected = 0
        self.scroll = 0
        self.highlight_y = 75.0
        self.highlight_panel = False
        self.highlight_animating = False
        self.frame_rate = 30
        self.osk = None
        self.osk_target = None
        self.confirm = None
        self.confirm_data = None
        self.running = True
        self.exit_code = 0
        self.toast = ""
        self.toast_until = 0
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self.future_kind = None
        self.update_progress = ""
        self.update_progress_baseline = None
        self.next_update_progress = 0
        self.pending_query = None
        self.networks = []
        self.ssid = "Loading..."
        self.ip = "Unavailable"
        self.wifi_mock = False
        self.wifi_enabled = False
        self.wifi_device = ""
        self.wifi_error = ""
        self.wifi_ready = False
        self.next_connectivity = time.monotonic() + 10
        self.display = {"resolution": "800x480", "rotation": "normal", "scale": "1.0"}
        self.display_mock = False
        self.display_ready = False
        self.volume = None
        self.muted = False
        self.bluetooth_devices = []
        self.bluetooth_mock = False
        self.bluetooth_powered = False
        self.bluetooth_ready = False
        self.bluetooth_error = ""
        self.file_drop_state = None
        self.portal_host = portal_hostname.DEFAULT
        self.info = service.system_info()
        self.next_info = time.monotonic() + 3
        try:
            self.settings = load_settings()
            self.settings_error = None
        except (OSError, ValueError) as error:
            self.settings = None
            self.settings_error = str(error)
            self.notify(f"Cannot load settings: {error}")
        self.submit("wifi", service.scan_wifi)
        self.pacer = MenuFramePacer(self.settings)
        self.warp_presenter.fps = self.pacer.settings["launcher_fps"]

    def notify(self, message):
        self.toast = message
        self.toast_until = time.monotonic() + 7
        print(message, file=sys.stderr)

    def submit(self, kind, function, *args):
        if self.future is not None:
            self.notify("Please wait for the current operation")
            return False
        self.future_kind = kind
        if kind == "update":
            self.update_progress = "Waiting for installer output..."
            self.next_update_progress = 0
            self.update_progress_baseline = None
            try:
                self.update_progress_baseline = service.read_update_progress()
            except RuntimeError as error:
                self.update_progress = str(error)
                self.notify(str(error))
        self.future = self.worker.submit(function, *args)
        return True

    def poll(self):
        if self.future is None:
            if (self.panel and not self.osk and not self.confirm
                    and time.monotonic() >= self.next_connectivity):
                if self.category == 0:
                    self.submit("wifi", service.scan_wifi, False)
                elif self.category == 6:
                    self.submit("bluetooth_read", bluetooth_audio.read_state)
                elif self.category == 8:
                    self.portal_host = portal_hostname.active_hostname()
                self.next_connectivity = time.monotonic() + 10
            return
        if not self.future.done():
            if self.future_kind == "update" and time.monotonic() >= self.next_update_progress:
                self.next_update_progress = time.monotonic() + 0.5
                try:
                    progress = service.read_update_progress()
                    if progress is not None and progress != self.update_progress_baseline:
                        self.update_progress = progress[1]
                except RuntimeError as error:
                    if self.update_progress != str(error):
                        self.update_progress = str(error)
                        self.notify(str(error))
            return
        kind, future = self.future_kind, self.future
        self.future = None
        self.future_kind = None
        try:
            result = future.result()
            if kind == "wifi":
                self.networks, self.ssid, self.ip, self.wifi_mock = (
                    result.networks, result.ssid, result.ip, result.mock)
                self.wifi_enabled, self.wifi_device = result.enabled, result.device
                self.wifi_error, self.wifi_ready = result.error, True
                self.next_connectivity = time.monotonic() + 10
                if result.error:
                    self.notify(result.error)
            elif kind in ("connect", "wifi_power", "wifi_disconnect"):
                self.notify("Connected; refreshing Wi-Fi" if kind == "connect" else "Wi-Fi updated")
                self.submit("wifi", service.scan_wifi, False)
            elif kind == "display":
                self.display, self.display_mock = result
                self.display_ready = True
            elif kind == "display_apply":
                self.display = result
                self.notify("Display applied and saved")
            elif kind == "audio_read":
                self.volume, self.muted = result
            elif kind == "volume":
                self.volume = result
            elif kind == "mute":
                self.muted = result
            elif kind == "update_check":
                if result:
                    self.confirm = "install update"
                    self.update_target = result.target
                    self.update_message = result.message
                    self.notify(result.message)
                else:
                    self.notify(f"Already up to date ({result.installed or 'version unknown'})")
            elif kind == "update":
                if result:
                    self.notify("Device update installed; restarting")
                    self.exit_code = RESTART_EXIT
                    self.running = False
                else:
                    self.notify("Repository did not change; nothing to install")
            elif kind == "backup":
                self.notify(f"Backup saved: {result.name}")
            elif kind == "cpu_profile":
                values = copy.deepcopy(self.settings)
                values["cpu_profile"], message = result
                if self.save(values):
                    self.notify(message)
            elif kind in ("bluetooth_scan", "bluetooth_read"):
                self.bluetooth_devices, self.bluetooth_mock = result.devices, result.mock
                self.bluetooth_powered, self.bluetooth_ready = result.powered, True
                self.bluetooth_error = ""
                self.next_connectivity = time.monotonic() + 10
                if kind == "bluetooth_scan" or result.mock:
                    self.notify("Bluetooth unavailable on desktop" if result.mock
                                else f"Found {len(result.devices)} Bluetooth device(s)")
            elif kind in ("bluetooth_toggle", "bluetooth_power", "bluetooth_forget"):
                self.notify(result or "Bluetooth updated")
                self.submit("bluetooth_read", bluetooth_audio.read_state)
            elif kind == "bluetooth_audio":
                self.notify("Bluetooth audio output selected")
            elif kind in ("file_drop_status", "file_drop_start", "file_drop_stop"):
                self.file_drop_state = result
                if kind == "file_drop_start":
                    self.notify("File drop started; trusted networks only (HTTP)")
                elif kind == "file_drop_stop":
                    self.notify("File drop stopped")
            elif kind == "hostname":
                self.portal_host = portal_hostname.active_hostname()
                # Avahi needs a moment to settle any name collision.
                self.next_connectivity = time.monotonic() + 3
                self.notify(f"Device renamed to {result}.local")
            elif kind == "power":
                self.notify("Power request sent")
        except (OSError, ValueError, RuntimeError) as error:
            if kind == "wifi":
                self.wifi_error = str(error)
                self.wifi_ready = False
            elif kind.startswith("bluetooth_"):
                self.bluetooth_error = str(error)
            self.notify(str(error))
        if self.pending_query and self.future is None:
            kind, function = self.pending_query
            self.pending_query = None
            self.submit(kind, function)

    def save(self, values):
        if self.future_kind == "update":
            self.notify("Please wait for the update before saving settings")
            return False
        if self.settings is None:
            self.notify(f"Settings not saved: {self.settings_error}")
            return False
        try:
            save_settings(values)
        except (OSError, ValueError) as error:
            self.notify(f"Cannot save settings: {error}")
            return False
        self.settings = values
        reload_button_preferences()
        return True

    def enter_category(self):
        self.panel = True
        self.selected = 0
        self.scroll = 0
        queries = {
            0: ("wifi", service.scan_wifi),
            1: ("display", service.query_display),
            2: ("audio_read", service.read_audio),
            8: ("file_drop_status", file_drop.status),
            6: ("bluetooth_read", bluetooth_audio.read_state),
        }
        query = queries.get(self.category)
        if self.category == 8:
            self.portal_host = portal_hostname.active_hostname()
        if self.category == 1:
            self.display_ready = False
        if query:
            if self.future is not None:
                self.pending_query = query if self.future_kind != query[0] else None
            else:
                self.pending_query = None
                self.submit(*query)
        else:
            self.pending_query = None

    def rows(self):
        s = self.settings
        if self.category == 0:
            rows = [(f'{"Connected" if n["active"] else "Saved" if n.get("uuid") else "Join"}: '
                     f'{n["ssid"]}  {n["signal"] + "%" if n["signal"].isdigit() else "Signal unknown"}  '
                     f'{"Open" if n["security"] in ("", "--") else n["security"]}', "network", n)
                    for n in self.networks]
            rows += [(f'Change password: {n["ssid"]}', "wifi_password", n) for n in self.networks
                     if n.get("uuid") and n["security"] not in ("", "--", "Saved")]
            rows.append((f'Wi-Fi: {"On" if self.wifi_enabled else "Off"}', "wifi_power", None))
            if any(n["active"] for n in self.networks):
                rows.append(("Disconnect Wi-Fi", "wifi_disconnect", self.wifi_device))
            return rows + [("Refresh networks", "refresh", None)]
        if self.category == 1:
            return [(f'Resolution: {self.display["resolution"]}', "resolution", None),
                    (f'Rotation: {self.display["rotation"]}', "rotation", None),
                    (f'UI scale: {self.display["scale"]}', "scale", None),
                    (f'Brightness: {s["brightness"]}%' if s else "Brightness: unavailable", "brightness", None),
                    (f'Sleep timeout: {s["sleep_timeout"] or "Never"} min' if s else "Sleep: unavailable",
                     "sleep_timeout", None),
                    (f'Night Mode: {"On" if s and s["night_mode"] else "Off"}', "night_mode", None),
                    (f'Night start: {s["night_start"]}' if s else "Night start: unavailable", "night_start", None),
                    (f'Night end: {s["night_end"]}' if s else "Night end: unavailable", "night_end", None)]
        if self.category == 2:
            return [(f'Volume: {self.volume}%' if self.volume is not None else "Volume: unavailable", "volume", None),
                    (f'Mute: {"On" if self.muted else "Off"}', "mute", None),
                    ("Test Sound", "test_sound", None),
                    ("Scan Bluetooth audio", "bluetooth_scan", None)] + self.bluetooth_rows(audio_only=True)
        if self.category == 3:
            m = s["moonlight"] if s else None
            return [(f'Host: {m["host"] or "Auto-discover"}' if m else "Host: unavailable", "host", None),
                    (f'Bitrate: {m["bitrate"]} Mbps' if m else "Bitrate: unavailable", "bitrate", None),
                    (f'FPS: {m["fps"]}' if m else "FPS: unavailable", "fps", None),
                    (f'Codec: {m["codec"]}' if m else "Codec: unavailable", "codec", None),
                    (f'App: {m["app"]}' if m else "App: unavailable", "app", None),
                    (f'Hardware Decode (Direct DRM): {"On" if m["direct_drm"] else "Off"}' if m
                     else "Hardware Decode: unavailable", "direct_drm", None)]
        if self.category == 4:
            count = len(self.joysticks)
            controller = f"{min(self.controller_index + 1, count)}/{count}" if count else "None"
            return [(f"Test controller: {controller}", "test_pad", None),
                    (f'Swap A/B: {"On" if s and s["swap_ab"] else "Off"}', "swap_ab", None),
                    (f'Deadzone: {s["deadzone"]:.2f}' if s else "Deadzone: unavailable", "deadzone", None)]
        if self.category == 6:
            return [(f'Bluetooth: {"On" if self.bluetooth_powered else "Off"}', "bluetooth_power", None),
                    ("Scan for new devices", "bluetooth_scan", None),
                    ("Refresh paired devices", "bluetooth_read", None)] + self.bluetooth_rows()
        if self.category == 7:
            return [(f'Auto-start launcher: {"On" if s and s["auto_start_launcher"] else "Off"}',
                     "auto_start_launcher", None),
                    (f'Return to launcher when closed: {"On" if s and s["relaunch_on_close"] else "Off"}',
                     "relaunch_on_close", None),
                    ("Restart launcher", "restart_launcher", None),
                    ("Close launcher", "close_launcher", None)]
        if self.category == 8:
            port = self.file_drop_state["port"] if self.file_drop_state else 8080
            return [(f'File Drop: {"On" if self.file_drop_state else "Off"}', "file_drop", None),
                    (f'Code: {self.file_drop_state["code"]}' if self.file_drop_state else "File Drop disabled",
                     "file_drop_info", None),
                    (f'Portal: http://{self.portal_host}.local:{port}', "file_drop_info", None),
                    (f'IP: http://{self.ip}:{port}' if self.ip != "Unavailable" else "IP: unavailable",
                     "file_drop_info", None),
                    (f'Portal Name: {s["portal_hostname"]}' if s else "Portal Name: unavailable",
                     "portal_hostname", None),
                    ("Run Setup Wizard", "setup_wizard", None),
                    ("Check for Updates", "update", None), ("Backup Config", "backup", None)]
        return [(f'Critical battery: {s["critical_battery"]}%' if s else "Critical battery: unavailable",
                 "critical_battery", None),
                (f'Performance: {s["cpu_profile"]}' if s else "Performance: unavailable", "cpu_profile", None),
                (f'Idle FPS: {s["idle_fps"]} (max 15)' if s else "Idle FPS: unavailable", "idle_fps", None),
                (f'Launcher FPS: {s["launcher_fps"]} (max 60)' if s else "Launcher FPS: unavailable",
                 "launcher_fps", None),
                ("Restart device", "reboot", None), ("Power off device", "shutdown", None)]

    def bluetooth_rows(self, audio_only=False):
        rows = []
        for device in self.bluetooth_devices:
            if audio_only and not device.get("audio", True):
                continue
            action = ("Disconnect" if device["connected"] else "Connect" if device["paired"]
                      else "Pair & connect")
            rows.append((f'{action}: {device["name"]}', "bluetooth_device", device))
            if not audio_only:
                if device["connected"] and device.get("audio"):
                    rows.append((f'Use for audio: {device["name"]}', "bluetooth_audio", device))
                if device["paired"]:
                    rows.append((f'Forget: {device["name"]}', "bluetooth_forget", device))
        return rows

    def change(self, key, direction):
        if key == "test_pad":
            if self.joysticks:
                self.controller_index = (self.controller_index + direction) % len(self.joysticks)
            else:
                self.notify("No controller detected")
            return
        if key in ("resolution", "rotation", "scale"):
            if not self.display_ready:
                self.notify("Display information is unavailable; reopen the panel to retry")
                return
            choices = {"resolution": service.RESOLUTIONS, "rotation": service.ROTATIONS, "scale": service.SCALES}[key]
            current = self.display[key]
            index = choices.index(current) if current in choices else (-1 if direction > 0 else 0)
            values = dict(self.display, **{key: choices[(index + direction) % len(choices)]})
            if self.display_mock:
                self.display = values
                self.notify("WSL mock display: changes are not applied or saved")
            else:
                def apply():
                    service.apply_display(values)
                    return values
                self.submit("display_apply", apply)
            return
        if key == "volume":
            if self.volume is None:
                self.notify("Audio volume unavailable")
                return
            value = max(0, min(100, self.volume + direction * 5))
            def volume():
                service.set_audio(volume=value)
                return value
            self.submit("volume", volume)
            return
        if not self.settings:
            self.notify(f"Settings unavailable: {self.settings_error}")
            return
        if key == "cpu_profile":
            choices = tuple(PROFILES)
            selected = choices[(choices.index(self.settings[key]) + direction) % len(choices)]
            self.submit("cpu_profile", lambda: (selected, apply_profile(selected)))
            return
        values = copy.deepcopy(self.settings)
        m = values["moonlight"]
        if key == "bitrate":
            m[key] = max(5, min(30, m[key] + direction))
        elif key in ("fps", "codec", "app"):
            choices = {"fps": (30, 60), "codec": ("hevc", "h264"),
                       "app": ("Desktop", "Steam Big Picture", "Steam")}[key]
            # A hand-edited app name is replaced by the first choice.
            index = choices.index(m[key]) if m[key] in choices else (-1 if direction > 0 else 0)
            m[key] = choices[(index + direction) % len(choices)]
        elif key == "direct_drm":
            m[key] = not m[key]
        elif key in ("swap_ab", "night_mode", "auto_start_launcher", "relaunch_on_close"):
            values[key] = not values[key]
        elif key in ("night_start", "night_end"):
            hour, minute = map(int, values[key].split(":"))
            total = (hour * 60 + minute + direction * 30) % (24 * 60)
            values[key] = f"{total // 60:02d}:{total % 60:02d}"
        elif key == "deadzone":
            values[key] = round(max(0.05, min(0.95, values[key] + direction * 0.05)), 2)
        elif key == "brightness":
            values[key] = max(10, min(100, values[key] + direction * 5))
        elif key in FPS_LIMITS:
            values[key] = max(1, min(FPS_LIMITS[key], values[key] + direction))
        elif key == "critical_battery":
            values[key] = max(1, min(20, values[key] + direction))
        elif key == "sleep_timeout":
            choices = (0, 1, 2, 5, 10)
            values[key] = choices[(choices.index(values[key]) + direction) % len(choices)]
        else:
            return
        if key == "auto_start_launcher":
            try:
                service.set_launcher_autostart(values[key])
            except RuntimeError as error:
                self.notify(str(error))
                return
        if self.save(values):
            if key == "brightness":
                paths = list(Path("/sys/class/backlight").glob("*"))
                if paths:
                    try:
                        maximum = int((paths[0] / "max_brightness").read_text())
                        (paths[0] / "brightness").write_text(str(min(maximum, max(5, maximum * values[key] // 100))))
                    except (OSError, ValueError) as error:
                        self.notify(f"Brightness saved but could not be applied: {error}")
                else:
                    self.notify("Brightness saved; no backlight device available")
            else:
                reason = (moonlight_support.direct_unavailable_reason()
                          if key == "direct_drm" and values["moonlight"][key] else None)
                self.notify(f"Saved; streams use SDL: {reason}" if reason else "Settings saved")

    def activate(self, key, data):
        if (key in ("network", "wifi_password", "wifi_power", "wifi_disconnect", "refresh", "portal_hostname")
                or key.startswith("bluetooth_")) and self.future is not None:
            self.notify("Please wait for the current operation")
            return
        if key in ("network", "wifi_password"):
            if self.wifi_mock:
                self.notify("WSL mock network cannot be connected")
            elif key == "network" and data["active"]:
                self.notify(f'Already connected to {data["ssid"]}; use Disconnect Wi-Fi to leave')
            elif key == "network" and data.get("uuid"):
                self.submit("connect", service.connect_wifi, data, None)
            elif "802.1X" in data["security"].upper() or "EAP" in data["security"].upper():
                self.notify("Enterprise Wi-Fi needs a configured NetworkManager profile")
            elif data["security"] not in ("", "--"):
                self.osk = OnScreenKeyboard("Wi-Fi password", secret=True)
                self.osk_target = ("wifi", data)
                pygame.key.start_text_input()
            else:
                self.submit("connect", service.connect_wifi, data, "")
        elif key == "refresh":
            self.submit("wifi", service.scan_wifi)
        elif key == "wifi_power":
            if self.wifi_mock or not self.wifi_ready:
                self.notify("Wi-Fi controls unavailable")
            else:
                self.submit("wifi_power", service.set_wifi_power, not self.wifi_enabled)
        elif key == "wifi_disconnect":
            self.confirm, self.confirm_data = "disconnect Wi-Fi", data
        elif key == "host":
            if self.settings:
                self.osk = OnScreenKeyboard("Moonlight host IP or hostname", self.settings["moonlight"]["host"])
                self.osk_target = ("host", None)
                pygame.key.start_text_input()
            else:
                self.notify(f"Settings unavailable: {self.settings_error}")
        elif key == "portal_hostname":
            if self.settings:
                self.osk = OnScreenKeyboard("Portal name (a-z, 0-9, hyphen)", self.settings[key])
                self.osk_target = (key, None)
                pygame.key.start_text_input()
            else:
                self.notify(f"Settings unavailable: {self.settings_error}")
        elif key == "mute":
            if self.volume is None:
                self.notify("Audio volume unavailable")
                return
            value = not self.muted
            def mute():
                service.set_audio(mute=value)
                return value
            self.submit("mute", mute)
        elif key == "test_sound":
            if self.sounds.select:
                self.sounds.play("select")
            else:
                self.notify("Test sound unavailable")
        elif key == "bluetooth_scan":
            self.submit("bluetooth_scan", bluetooth_audio.scan)
        elif key == "bluetooth_read":
            self.submit("bluetooth_read", bluetooth_audio.read_state)
        elif key == "bluetooth_power":
            if self.bluetooth_mock or not self.bluetooth_ready:
                self.notify("Bluetooth controls unavailable")
            else:
                self.submit("bluetooth_power", bluetooth_audio.set_power, not self.bluetooth_powered)
        elif key == "bluetooth_device":
            self.submit("bluetooth_toggle", service.toggle_bluetooth, data)
        elif key == "bluetooth_audio":
            self.submit("bluetooth_audio", service.select_bluetooth_audio, data)
        elif key == "bluetooth_forget":
            self.confirm, self.confirm_data = "forget Bluetooth device", data
        elif key == "file_drop":
            if self.file_drop_state:
                self.submit("file_drop_stop", file_drop.stop)
            else:
                self.submit("file_drop_start", file_drop.start)
        elif key == "setup_wizard":
            if self.future is not None:
                self.notify("Please wait for the current operation")
            else:
                self.exit_code = SETUP_EXIT
                self.running = False
        elif key == "test_pad":
            self.testing_controller = True
        elif key in ("swap_ab", "fps", "codec", "app", "direct_drm", "night_mode",
                     "auto_start_launcher", "relaunch_on_close"):
            self.change(key, 1)
        elif key == "backup":
            self.submit("backup", backup_config, ROOT)
        elif key in ("restart_launcher", "close_launcher"):
            if self.future is not None:
                self.notify("Please wait for the current operation")
            else:
                self.confirm = key
        elif key in ("update", "reboot", "shutdown"):
            self.confirm = key

    def confirm_action(self):
        action, self.confirm = self.confirm, None
        self.sounds.play("select")
        if action == "update":
            self.submit("update_check", service.check_for_updates)
        elif action == "install update":
            self.submit("update", service.update_repository, True)
        elif action in ("restart_launcher", "close_launcher"):
            if self.future is not None:
                self.notify("Please wait for the current operation")
            else:
                self.exit_code = (RESTART_LAUNCHER_EXIT if action == "restart_launcher"
                                  else CLOSE_LAUNCHER_EXIT)
                self.running = False
        elif action == "disconnect Wi-Fi":
            self.submit("wifi_disconnect", service.disconnect_wifi, self.confirm_data)
        elif action == "forget Bluetooth device":
            self.submit("bluetooth_forget", bluetooth_audio.forget, self.confirm_data)
        elif action == "reboot":
            self.sounds.play_wait("shutdown")
            service.hide_terminal_console()
            self.submit("power", service.request_power, "reboot")
        elif action == "shutdown":
            self.sounds.play_wait("shutdown")
            service.hide_terminal_console()
            self.submit("power", service.request_power, "shutdown")

    def action(self, action):
        if self.testing_controller:
            if action == "stop_test":
                self.testing_controller = False
            return
        if self.osk:
            self.sounds.play(keyboard_sound(self.osk, action))
            result = self.osk.action(action)
            if result == "done":
                value = self.osk.value
                target, data = self.osk_target
                self.osk = None
                pygame.key.stop_text_input()
                if target == "wifi":
                    self.submit("connect", service.connect_wifi, data, value)
                elif target == "portal_hostname":
                    settings = copy.deepcopy(self.settings)
                    settings[target] = portal_hostname.sanitize(value)
                    if self.save(settings):
                        self.submit("hostname", portal_hostname.apply, settings[target])
                else:
                    settings = copy.deepcopy(self.settings)
                    settings["moonlight"]["host"] = value.strip()
                    if self.save(settings):
                        self.notify("Moonlight host saved")
            elif result == "cancel":
                self.osk = None
                pygame.key.stop_text_input()
            return
        if self.confirm:
            if action == "select":
                self.confirm_action()
            elif action == "back":
                self.confirm = None
                self.sounds.play("back")
            return
        if action == "back":
            if self.panel:
                self.panel = False
            else:
                if self.future:
                    self.notify("Please wait for the current operation")
                    return
                self.running = False
            if self.running:
                self.sounds.play("back")
        elif not self.panel:
            if action in ("up", "down"):
                index = (CATEGORY_ORDER.index(self.category) + (-1 if action == "up" else 1)) % len(CATEGORY_ORDER)
                self.category = CATEGORY_ORDER[index]
                self.sounds.play("move")
            elif action in ("select", "right"):
                self.enter_category()
                self.sounds.play("minor_select")
        else:
            rows = self.rows()
            self.selected = min(self.selected, len(rows) - 1)
            if action in ("up", "down"):
                self.selected = (self.selected + (-1 if action == "up" else 1)) % len(rows)
                self.sounds.play("move")
            elif action in ("left", "right"):
                sound = "minor_select" if rows[self.selected][1] in (
                    "cpu_profile", "night_mode", "swap_ab", "auto_start_launcher",
                    "relaunch_on_close"
                ) else "move"
                self.sounds.play(sound)
                self.change(rows[self.selected][1], -1 if action == "left" else 1)
            elif action == "select":
                key = rows[self.selected][1]
                if key != "test_sound":
                    self.sounds.play("select" if key == "backup" else "minor_select")
                self.activate(*rows[self.selected][1:])

    def event_action(self, event):
        if self.testing_controller:
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                return "stop_test"
            if event.type == pygame.JOYBUTTONDOWN and button_for_event(event, self.joysticks) == 7:
                return "stop_test"
            return None
        if event.type == pygame.KEYDOWN:
            if self.osk and event.key == pygame.K_BACKSPACE:
                self.osk.value = self.osk.value[:-1]
                self.sounds.play("back")
                return None
            return {pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left",
                    pygame.K_RIGHT: "right", pygame.K_RETURN: "select", pygame.K_KP_ENTER: "select",
                    pygame.K_ESCAPE: "back"}.get(event.key)
        if event.type == pygame.JOYBUTTONDOWN:
            return {0: "select", 1: "back", 8: "up", 9: "down", 10: "left", 11: "right"}.get(
                button_for_event(event, self.joysticks))
        if event.type == pygame.JOYHATMOTION:
            x, y = event.value
            return ("right" if x > 0 else "left") if x else ("up" if y > 0 else "down") if y else None
        if event.type == pygame.JOYAXISMOTION and event.axis in (0, 1):
            axis = (getattr(event, "instance_id", 0), event.axis)
            if abs(event.value) < 0.4:
                self.held_axes.discard(axis)
            elif abs(event.value) > 0.6 and axis not in self.held_axes:
                self.held_axes.add(axis)
                return (("right" if event.value > 0 else "left") if event.axis == 0
                        else ("down" if event.value > 0 else "up"))
        return None

    def draw(self):
        self.aero.draw(self.screen, night=night_active(self.settings or {}))
        draw_header(self.screen, "Settings", self.title_font,
                    "D-pad: navigate   A: select   B: back", self.small)
        version = self.small.render(f"Launcher Version: {self.version or 'unknown'}",
                                    True, theme_color("text_muted"))
        self.screen.blit(version, (24 + self.title_font.size("Settings")[0] + 16, 22))
        for i, category_index in enumerate(CATEGORY_ORDER):
            rect = pygame.Rect(15, 75 + i * SIDEBAR_SPACING, 220, 34)
            if i in (2, 5):
                pygame.draw.line(self.screen, theme_color("border"),
                                 (24, rect.y - 2), (225, rect.y - 2))
            draw_glass_row(self.screen, rect)
            color = theme_color("text") if self.category == category_index else theme_color("text_muted")
            self.screen.blit(self.font.render(CATEGORIES[category_index], True, color), (28, rect.y + 9))
        draw_glass_row(self.screen, (247, 75, 538, 354))
        y = 88
        self.text(CATEGORIES[self.category], 263, y, 505, self.title_font)
        y += 30
        if self.category == 0:
            label = f"SSID: {self.ssid}   IP: {self.ip}" + (" [MOCK]" if self.wifi_mock else "")
            self.text(label, 263, y, 505, self.small)
            y += 30
        elif self.category == 6:
            label = ("Bluetooth unavailable on desktop" if self.bluetooth_mock else
                     "Put your device in pairing mode, then scan" if self.bluetooth_powered else
                     "Turn Bluetooth on to discover devices")
            self.text(label, 263, y, 505, self.small)
            y += 30
        elif self.category == 5:
            temp, ram, disk, arch = self.info
            self.text(f"CPU: {temp}  RAM: {ram}", 263, y, 505, self.small)
            self.text(f"Disk: {disk}  Architecture: {arch}", 263, y + 22, 505, self.small)
            y += 55
        rows = self.rows()
        self.selected = min(self.selected, len(rows) - 1)
        visible = max(1, (429 - y - 43) // 48 + 1)
        if self.category == 4:
            visible = min(visible, 3)
        previous_scroll = self.scroll
        self.scroll = max(0, min(self.scroll, self.selected, len(rows) - visible))
        if self.selected >= self.scroll + visible:
            self.scroll = self.selected - visible + 1
        overflow = len(rows) > visible
        row_width = 490 if overflow else 510
        target_y = (y + (self.selected - self.scroll) * 48 if self.panel
                    else 75 + CATEGORY_ORDER.index(self.category) * SIDEBAR_SPACING)
        if self.highlight_panel != self.panel or self.scroll != previous_scroll:
            self.highlight_y = float(target_y)
            self.highlight_panel = self.panel
        self.highlight_y += (target_y - self.highlight_y) * (1 - 0.7 ** (60 / self.frame_rate))
        self.highlight_animating = abs(target_y - self.highlight_y) > 0.5
        if not self.highlight_animating:
            self.highlight_y = float(target_y)
        highlight = pygame.Rect(260 if self.panel else 15, round(self.highlight_y),
                                row_width if self.panel else 220, 43 if self.panel else 34)
        draw_glass_row(self.screen, highlight, True)
        for i, (label, key, _) in enumerate(rows[self.scroll:self.scroll + visible]):
            rect = pygame.Rect(260, y + i * 48, row_width, 43)
            if not self.panel or self.scroll + i != self.selected:
                draw_glass_row(self.screen, rect)
            hint = ROW_HINTS.get(key)
            if key == "portal_hostname" and self.settings and self.settings[key] != self.portal_host:
                hint = f"Currently {self.portal_host}.local"
            # A shortened URL would be useless, so long ones use the small font.
            font = (self.small if key == "file_drop_info" and self.font.size(label)[0] > row_width - 30
                    else self.font)
            self.text(label, rect.x + 14, rect.y + (5 if hint else 11), row_width - 30, font)
            if hint:
                text = self.small.render(hint, True, theme_color("text_muted"))
                self.screen.blit(text, (rect.x + 14, rect.y + 26))
        if overflow:
            self.draw_scrollbar(y, visible, len(rows))
        if self.category == 4:
            self.draw_controller(y + 150)
        if self.testing_controller:
            self.text("Test mode: press any buttons or move sticks; Start/Esc exits", 20, 447, 760, self.small)
        elif self.future:
            progress = {"wifi": "Reading Wi-Fi...", "connect": "Connecting to Wi-Fi...",
                        "update_check": "Checking for updates...",
                        "bluetooth_scan": "Discovering Bluetooth devices (8 seconds)...",
                        "bluetooth_toggle": "Pairing / connecting Bluetooth device...",
                        "bluetooth_read": "Reading Bluetooth devices..."}
            label = progress.get(self.future_kind, "Working...")
            if self.future_kind == "update":
                label = f"Updating to {self.update_target or 'latest version'}...  {self.update_progress}"
            self.text(label, 20, 447, 760, self.small)
        elif self.toast and time.monotonic() < self.toast_until:
            self.text(self.toast, 20, 447, 760, self.small)
        elif self.category == 0 and self.wifi_error:
            self.text(self.wifi_error, 20, 447, 760, self.small)
        elif self.category in (2, 6) and self.bluetooth_error:
            self.text(self.bluetooth_error, 20, 447, 760, self.small)
        if self.osk:
            self.osk.draw(self.screen, self.font, self.small)
        if self.confirm:
            shade = filled_surface((800, 480), theme_color("text_on_accent", 185))
            self.screen.blit(shade, (0, 0))
            draw_glass_row(self.screen, (145, 165, 510, 150), True)
            title = "Install update now?" if self.confirm == "install update" else f"Confirm {self.confirm}?"
            if self.confirm == "forget Bluetooth device":
                title = f'Forget {self.confirm_data["name"]}?'
            elif self.confirm in ("restart_launcher", "close_launcher"):
                title = "Restart launcher?" if self.confirm == "restart_launcher" else "Close launcher?"
                self.text("Only the launcher closes; the device stays on.", 180, 223, 440, self.small)
            self.text(title, 180, 193, 440, self.title_font)
            if self.confirm == "install update":
                self.text(self.update_message, 180, 223, 440, self.font)
            self.text("A: confirm     B: cancel", 180, 250, 440, self.font)
        self.warp_presenter.present(self.screen)

    def draw_scrollbar(self, y, visible, count):
        x = 765
        top = y + 3
        bottom = y + (visible - 1) * 48 + 40
        up = theme_color("accent") if self.scroll else theme_color("accent_dim")
        down = theme_color("accent") if self.scroll + visible < count else theme_color("accent_dim")
        pygame.draw.polygon(self.screen, up, ((x, top), (x - 5, top + 7), (x + 5, top + 7)))
        pygame.draw.polygon(self.screen, down, ((x, bottom), (x - 5, bottom - 7), (x + 5, bottom - 7)))
        track = pygame.Rect(x - 2, top + 11, 4, bottom - top - 22)
        pygame.draw.rect(self.screen, theme_color("accent_dim"), track, border_radius=2)
        height = max(12, round(track.height * visible / count))
        position = round((track.height - height) * self.scroll / (count - visible))
        thumb = pygame.Rect(track.x, track.y + position, track.width, height)
        pygame.draw.rect(self.screen, theme_color("accent"), thumb, border_radius=2)

    def text(self, value, x, y, width, font):
        value = str(value)
        if font.size(value)[0] > width:
            low, high = 0, len(value)
            while low < high:
                middle = (low + high + 1) // 2
                if font.size(value[:middle])[0] <= width:
                    low = middle
                else:
                    high = middle - 1
            value = value[:low]
        self.screen.blit(font.render(value, True, theme_color("text")), (x, y))

    def draw_controller(self, y):
        if not self.joysticks:
            self.text("No controller detected", 275, y, 470, self.font)
            return
        self.controller_index %= len(self.joysticks)
        joy = self.joysticks[self.controller_index]
        self.text(joy.get_name(), 275, y, 470, self.small)
        for stick, x in enumerate((305, 390)):
            axes = (stick * 2, stick * 2 + 1)
            ax = joy.get_axis(axes[0]) if joy.get_numaxes() > axes[0] else 0
            ay = joy.get_axis(axes[1]) if joy.get_numaxes() > axes[1] else 0
            pygame.draw.circle(self.screen, theme_color("border"), (x, y + 80), 30, 2)
            pygame.draw.circle(self.screen, theme_color("accent"), (x + int(ax * 27), y + 80 + int(ay * 27)), 6)
            self.text(f'{("L", "R")[stick]} {ax:+.1f} {ay:+.1f}', x - 36, y + 116, 80, self.small)
        for index in range(min(12, joy.get_numbuttons())):
            x = 475 + index % 6 * 46
            by = y + 50 + index // 6 * 48
            color = theme_color("accent_alt") if joy.get_button(index) else theme_color("accent_dim")
            pygame.draw.circle(self.screen, color, (x, by), 18)
            text = self.small.render(str(index), True, theme_color("text"))
            self.screen.blit(text, text.get_rect(center=(x, by)))

    def rate(self, events):
        if self.settings is not None:
            self.pacer.settings = self.settings
            self.warp_presenter.fps = self.settings["launcher_fps"]
        self.frame_rate = self.pacer.rate(
            events, active=self.highlight_animating or self.testing_controller
            or self.repeat.direction is not None)
        return self.frame_rate

    def step(self, events):
        self.poll()
        if self.category == 5 and time.monotonic() >= self.next_info:
            self.info = service.system_info()
            self.next_info = time.monotonic() + 3
        self.joysticks = refresh_joysticks(self.joysticks, events)
        for event in events:
            if event.type == pygame.QUIT:
                if self.future:
                    self.notify("Please wait for the current operation")
                else:
                    self.running = False
            elif self.osk and event.type == pygame.TEXTINPUT:
                self.osk.text(event.text)
                self.sounds.play("minor_select")
            else:
                action = self.event_action(event)
                if action:
                    self.action(action)
        for event in self.repeat.events(self.joysticks):
            action = self.event_action(event)
            if action and self.can_repeat(action):
                self.action(action)

    def can_repeat(self, action):
        """Lists and sliders keep moving while held; on/off and choice rows do not."""
        if self.testing_controller or self.confirm:
            return False
        if self.osk or action in ("up", "down"):
            return True
        if not self.panel or self.future is not None:
            return False
        rows = self.rows()
        return rows[min(self.selected, len(rows) - 1)][1] in (
            "brightness", "volume", "bitrate", "deadzone", "idle_fps", "launcher_fps",
            "critical_battery", "night_start", "night_end")

    def close(self):
        if self.osk:
            pygame.key.stop_text_input()
        self.worker.shutdown(wait=False, cancel_futures=True)

    def run(self):
        try:
            while self.running:
                events = pygame.event.get()
                self.clock.tick(self.rate(events))
                self.step(events)
                self.draw()
        finally:
            self.close()
            self.sounds.exit()
            pygame.quit()
        return self.exit_code


def create_view(screen, sounds):
    return SettingsApp(screen, sounds)


if __name__ == "__main__":
    sys.exit(SettingsApp().run())
