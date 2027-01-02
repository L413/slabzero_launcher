import os
import sys
import glob
import math
import time
import json
import shutil
import datetime
import subprocess
import signal
import uuid
import threading
import atexit
import traceback
from functools import lru_cache

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(SCRIPT_DIR) if os.path.basename(SCRIPT_DIR) == "src" else SCRIPT_DIR
sys.path.insert(0, BASE_DIR)

from helpers.compositor import (
    GameSession, WindowWatcher, card_has_focus, get_volume, set_volume, should_start_compositor, sway_command,
    sway_tree, sync_game_audio, window_for_pid, window_for_process_group, window_is_visible, workspace_for_window,
)

IS_LINUX = sys.platform.startswith("linux")
IS_WSL = IS_LINUX and (
    bool(os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"))
    or "microsoft" in os.uname().release.lower()
)
if should_start_compositor(IS_WSL, os.environ):
    os.execv(sys.executable, [sys.executable, os.path.join(BASE_DIR, "compositor_launcher.py")])

import pygame
from helpers.app_icons import AppIconLoader, cached_icon_scale, draw_visible_icon
from helpers.controller_grab import capture_controllers
from helpers.controller_support import button_for_event, refresh_joysticks, reload_button_preferences
from helpers.display_power import DisplayPower
from helpers.aero_theme import AeroBackground, bubble_image, copy_frame_to_display, night_active
from helpers.cpu_profiles import apply_profile, is_radxa
from helpers.battery_monitor import (
    DischargeEstimator, format_runtime, is_low_battery, read_battery, read_external_power,
)
from helpers.library_state import load_library_state, save_library_state
from helpers import file_drop, moonlight_support, music, now_playing, overlay_ui, views
from helpers.input_activity import InputActivity, can_wake
from helpers.input_repeat import HeldRepeat
from helpers.curtain import (
    DONE as TRANSITION_DONE, HOLD_OPACITY, PEEK_OPACITY, Curtain, Task, Transition,
    capture_screen, load_capture, unmix,
)
from helpers.launch_card import CENTER as CURTAIN_CENTER, ZOOM_MS as LAUNCH_ZOOM_MS, LaunchCard
from helpers.launcher_control import CLOSE_LAUNCHER_EXIT, DIRECT_STREAM_EXIT, RESTART_LAUNCHER_EXIT
from helpers.memory import release_memory
from helpers.menu_sounds import MenuSounds, load_sfx, load_sfx_volumes, sound_paths
from helpers.frame_pacing import activity_frame_rate, meaningful_input
from helpers.render_cache import CachedFont, filled_surface, rounded_panel
from helpers.settings_store import load_settings
from helpers.theme import color as theme_color
from helpers.version import read_version
from helpers.visual_preview import VisualPreview
from helpers.warp_transition import play_settle
from helpers.warp_transition import play_warp as transition_warp
from helpers.wake_input import WakeInputFilter
from helpers.wifi_status import draw_wifi_icon, read_wifi_status

# ==============================================================================
# CONFIGURATION & STATE
# ==============================================================================
IS_COMPOSITOR = os.environ.get("SLABZERO_COMPOSITOR") == "1"
IS_EMBEDDED = IS_LINUX and not IS_WSL and not IS_COMPOSITOR and os.environ.get("SLABZERO_DESKTOP") != "1"

SCREEN_WIDTH = 800
SCREEN_HEIGHT = 480
TEMP_WARNING_C = 70
TEMP_CRITICAL_C = 80
GAME_WAIT_SECONDS = 0.1
# How long the curtain holds for a game; app.json may set "load_timeout" and "settle_seconds".
LOAD_TIMEOUT_SECONDS = 6
CLOSE_TIMEOUT_SECONDS = 5
# Shorter if Sway window events are unavailable.
WINDOW_FALLBACK_SECONDS = 3
# Sway reports a window as soon as it maps, which is before the game has drawn much.
WINDOW_SETTLE_SECONDS = 0.8
RESUME_SETTLE_SECONDS = 0.25
screen_rect = pygame.Rect(0, 0, SCREEN_WIDTH, SCREEN_HEIGHT)

CONTENT_DIR = os.path.join(BASE_DIR, "content")
SFX_DIR = os.path.join(BASE_DIR, "assets", "sfx")
LOGO_PATH = os.path.join(BASE_DIR, "assets", "branding", "slab-zero-logo.png")
CONFIG_DIR = os.path.join(BASE_DIR, "config")
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings_config.json")
LIBRARY_FILE = os.path.join(CONFIG_DIR, "library_state.json")

for d in [CONTENT_DIR, SFX_DIR, CONFIG_DIR]:
    os.makedirs(d, exist_ok=True)

library_notice = ""
library_notice_until = 0
try:
    library_state = load_library_state(LIBRARY_FILE)
except (OSError, UnicodeError, ValueError) as error:
    library_state = None
    library_notice = f"Library data unavailable: {error}"
    print(library_notice, file=sys.stderr)

try:
    system_config = load_settings(CONFIG_FILE)
except (OSError, ValueError) as error:
    raise RuntimeError(f"Cannot load launcher settings: {error}") from error

if "cpu_profile" in system_config:
    def restore_cpu_profile():
        try:
            print(apply_profile(system_config["cpu_profile"]), file=sys.stderr)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"Cannot restore CPU profile: {error}", file=sys.stderr)
    threading.Thread(target=restore_cpu_profile, daemon=True).start()

STICK_DEADZONE = system_config["deadzone"]
SYSTEM_BRIGHTNESS = system_config["brightness"]
IDLE_DIM_MS = 60000
SCREENSAVER_IDLE_MS = 180000
IDLE_BLANK_MS = system_config["sleep_timeout"] * 60000 if system_config["sleep_timeout"] > 0 else float('inf')

ICON_SIZE = 72
ACTIVE_ICON_SIZE = 120
SPACING_X = 150
SPACING_Y = 180  

TEXT_WHITE = theme_color("text")
TEXT_SHADOW = theme_color("text_on_accent")

REPEAT_INITIAL_DELAY = 350
REPEAT_RATE = 110

# ==============================================================================
# HARDWARE MONITORING (Backlight, Battery, Wi-Fi, Thermals, Storage)
# ==============================================================================
def apply_hardware_brightness(pct):
    if IS_LINUX:
        paths = glob.glob("/sys/class/backlight/*")
        if paths:
            try:
                with open(os.path.join(paths[0], "max_brightness"), "r") as f:
                    max_b = int(f.read().strip())
                target = max(5, int(max_b * (pct / 100.0))) if pct > 0 else 0
                with open(os.path.join(paths[0], "brightness"), "w") as f:
                    f.write(str(target))
            except Exception:
                pass

apply_hardware_brightness(SYSTEM_BRIGHTNESS)

hud_last_update = -4000
battery = None
external_power = None
battery_estimator = DischargeEstimator()
wifi_up = False
wifi_signal = None
cpu_temp_c = None
storage_free_str = "-- GB"

def update_hud_stats():
    global battery, external_power, wifi_up, wifi_signal, cpu_temp_c, storage_free_str
    
    # Storage Space (Feature 13)
    try:
        total, used, free = shutil.disk_usage(BASE_DIR)
        free_gb = free / (1024 ** 3)
        storage_free_str = f"{free_gb:.1f}G"
    except Exception:
        storage_free_str = "--"

    if IS_LINUX:
        wifi_up, wifi_signal = read_wifi_status()
        
        battery = read_battery()
        external_power = battery["external_power"] if battery is not None else read_external_power()
        estimate = battery_estimator.update(battery)
        if battery is not None and battery["runtime_seconds"] is None:
            battery["runtime_seconds"] = estimate

        # SoC Thermal Reading (Feature 11)
        try:
            with open("/sys/class/thermal/thermal_zone0/temp", "r") as f:
                cpu_temp_c = int(int(f.read().strip()) / 1000)
        except (OSError, ValueError) as error:
            cpu_temp_c = None
            print(f"Cannot read SoC temperature: {error}", file=sys.stderr)
    else:
        # Desktop Simulation Values
        wifi_up = True
        wifi_signal = 100
        cpu_temp_c = 44

# ==============================================================================
# PLAYTIME & STATISTICS TRACKER (Feature 15)
# ==============================================================================
def load_app_stats(app_dir):
    stats_file = os.path.join(app_dir, "stats.json")
    default_stats = {"total_time_seconds": 0, "launches": 0}
    if os.path.exists(stats_file):
        try:
            with open(stats_file, "r") as f:
                default_stats.update(json.load(f))
        except Exception:
            pass
    return default_stats

def record_app_launch(app_dir, duration_seconds):
    if not os.path.isdir(app_dir):
        return
    stats_file = os.path.join(app_dir, "stats.json")
    stats = load_app_stats(app_dir)
    stats["total_time_seconds"] += int(duration_seconds)
    stats["launches"] += 1
    try:
        with open(stats_file, "w") as f:
            json.dump(stats, f, indent=2)
    except Exception:
        pass

def format_playtime(seconds):
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"

# ==============================================================================
# INITIALIZATION & AUDIO
# ==============================================================================
if IS_EMBEDDED:
    os.environ["SDL_VIDEODRIVER"] = "kmsdrm"
    os.environ["SDL_AUDIODRIVER"] = "alsa"
elif not IS_COMPOSITOR:
    os.environ.setdefault("SDL_VIDEO_CENTERED", "1")

AUDIO_FREQUENCY = 48000 if IS_COMPOSITOR else 44100
AUDIO_BUFFER = 2048
pulse_latency = os.environ.get("PULSE_LATENCY_MSEC")
preview_channel = None
released_sounds = None


def request_audio_latency():
    if IS_COMPOSITOR:
        os.environ.setdefault("PULSE_LATENCY_MSEC", str(math.ceil(AUDIO_BUFFER * 1000 / AUDIO_FREQUENCY)))


def open_mixer():
    global preview_channel
    request_audio_latency()
    if not pygame.mixer.get_init():
        try:
            pygame.mixer.init(AUDIO_FREQUENCY, -16, 2, AUDIO_BUFFER)
        except pygame.error as error:
            print(f"Audio unavailable; continuing without sound: {error}", file=sys.stderr)
    # The latency request is for the launcher only; games must not inherit it.
    if IS_COMPOSITOR and pulse_latency is None:
        os.environ.pop("PULSE_LATENCY_MSEC", None)
    preview_channel = None
    if pygame.mixer.get_init():
        pygame.mixer.set_num_channels(10)
        pygame.mixer.set_reserved(1)
        preview_channel = pygame.mixer.Channel(0)


if IS_COMPOSITOR:
    # Controllers must be read through evdev for controller_grab to hide them.
    # Games inherit this, so none of them bypasses the grab through hidraw.
    os.environ.setdefault("SDL_JOYSTICK_HIDAPI", "0")

request_audio_latency()
pygame.mixer.pre_init(AUDIO_FREQUENCY, -16, 2, AUDIO_BUFFER)
pygame.init()
pygame.joystick.init()
pygame.font.init()
open_mixer()
if IS_EMBEDDED:
    display_surface = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.FULLSCREEN)
else:
    display_surface = pygame.display.set_mode(
        (SCREEN_WIDTH, SCREEN_HEIGHT), pygame.RESIZABLE if IS_COMPOSITOR else 0
    )
    pygame.display.set_caption("Slab Zero - OS Environment")
pygame.mouse.set_visible(False)
screen = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)


def prepare_frame():
    copy_frame_to_display(display_surface, screen)


def play_warp(screen, entering, center=None, duration_ms=260):
    transition_warp(
        screen, entering, center=center, duration_ms=duration_ms, presenter=prepare_frame,
        fps=system_config["launcher_fps"]
    )

clock = pygame.time.Clock()

title_font = CachedFont(pygame.font.Font(None, 32))
meta_font = CachedFont(pygame.font.Font(None, 20))
stats_font = CachedFont(pygame.font.Font(None, 18))
cat_font = CachedFont(pygame.font.Font(None, 28))

def create_version_badge():
    version = read_version()
    if version is None:
        return None
    font = pygame.font.SysFont("dejavusansmono,liberationmono,freemono,monospace", 12)
    text = font.render(version, True, theme_color("text_muted"))
    badge = pygame.Surface((text.get_width() + 10, text.get_height() + 4), pygame.SRCALPHA)
    pygame.draw.rect(badge, theme_color("border"), badge.get_rect(), width=1, border_radius=4)
    badge.blit(text, (5, 2))
    return badge

version_badge = create_version_badge()

sfx_volumes = load_sfx_volumes("launcher")
bgm_started = False
bgm_paused = False
home_warp_pending = False

bgm_yielded_to_music = False

def start_bgm():
    global bgm_started, bgm_paused, bgm_yielded_to_music
    if not pygame.mixer.get_init():
        return
    bgm_yielded_to_music = music.is_playing()
    if bgm_yielded_to_music:
        pause_bgm()
        return
    if bgm_started:
        if bgm_paused:
            pygame.mixer.music.unpause()
            bgm_paused = False
        pygame.mixer.music.set_volume(sfx_volumes["bgm"])
        return
    for path in sound_paths("bgm"):
        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.set_volume(sfx_volumes["bgm"])
            pygame.mixer.music.play(-1, fade_ms=1000)
            bgm_started = True
            return
        except (OSError, pygame.error) as error:
            print(f"Background music unavailable: {error}", file=sys.stderr)
    print(f"Background music unavailable: no playable bgm in {SFX_DIR}", file=sys.stderr)


def pause_bgm():
    global bgm_paused
    if pygame.mixer.get_init() and bgm_started and not bgm_paused:
        pygame.mixer.music.pause()
        bgm_paused = True


def load_sounds():
    sounds = {name + "_sfx": load_sfx(name, sfx_volumes[name])
              for name in ("startup", "superstartup", "shutdown", "move", "select", "resume")}
    minor_select = load_sfx("minor_select", sfx_volumes["minor_select"]) or sounds["select_sfx"]
    minor_back = load_sfx("minor_back", sfx_volumes["minor_back"])
    sounds.update(
        minor_select_sfx=minor_select,
        minor_back_sfx=minor_back,
        overlay_open_sfx=minor_select,
        submenu_open_sfx=minor_select,
        back_sfx=minor_back or load_sfx("back", sfx_volumes["back"]) or sounds["move_sfx"],
        capture_sfx=(load_sfx("screenshot", sfx_volumes["screenshot"])
                     or load_sfx("capture", sfx_volumes["capture"]) or sounds["select_sfx"]),
        volume_sfx=load_sfx("volume", sfx_volumes["volume"]) or sounds["move_sfx"],
        close_confirm_sfx=minor_select,
    )
    return sounds


def release_audio():
    """Close the mixer while a game or app is in front so it holds no PipeWire client."""
    global released_sounds, bgm_started, bgm_paused, preview_channel
    if not pygame.mixer.get_init():
        return
    # Sounds die with the mixer, so drop them now and reload them on restore.
    released_sounds = [name for name in SOUND_NAMES if isinstance(globals()[name], pygame.mixer.Sound)]
    globals().update(dict.fromkeys(released_sounds))
    preview_channel = None
    bgm_started = bgm_paused = False
    pygame.mixer.quit()


def restore_audio():
    global released_sounds
    if released_sounds is not None:
        open_mixer()
        sounds = load_sounds()
        globals().update({name: sounds[name] for name in released_sounds})
        released_sounds = None


def resume_home_audio():
    if resume_sfx:
        resume_sfx.play()
    start_bgm()

initial_sounds = load_sounds()
SOUND_NAMES = tuple(initial_sounds)
globals().update(initial_sounds)
del initial_sounds
joysticks = refresh_joysticks([])
if IS_WSL and not joysticks:
    print("No controller detected in WSL. Attach it with usbipd and check /dev/input.", file=sys.stderr)

aero = AeroBackground(SCREEN_WIDTH, SCREEN_HEIGHT)
bg_surface = aero.background
if os.path.isfile(LOGO_PATH):
    transition_logo = pygame.image.load(LOGO_PATH).convert_alpha()
else:
    print(f"Logo asset unavailable: {LOGO_PATH}", file=sys.stderr)
    transition_logo = pygame.Surface((96, 96), pygame.SRCALPHA)
    pygame.draw.rect(transition_logo, theme_color("accent_dim"), (0, 0, 96, 96))
    pygame.draw.rect(transition_logo, theme_color("glass"), (0, 0, 96, 96), width=4)
transition_logo = pygame.transform.smoothscale(transition_logo, (96, 96))

# ==============================================================================
# GRAPHICS HELPERS
# ==============================================================================
def draw_shadow_text(surface, text, font, x, y, align="center", alpha=255, color=TEXT_WHITE):
    text_surf = font.render(text, True, color)
    shadow_surf = font.render(text, True, TEXT_SHADOW)
    text_surf.set_alpha(alpha)
    shadow_surf.set_alpha(alpha)
    if align == "center":
        x -= text_surf.get_width() // 2
    elif align == "right":
        x -= text_surf.get_width()
    surface.blit(shadow_surf, (x + 1, y + 1))
    surface.blit(text_surf, (x, y))

def show_transition_screen(title, detail, duration_ms=1400, sound=None):
    global joysticks
    if sound:
        if sound.play() is None:
            print(f"Cannot play sound for {title}: no audio channel available", file=sys.stderr)
        else:
            duration_ms = max(duration_ms, math.ceil(sound.get_length() * 1000))
    start = pygame.time.get_ticks()
    while True:
        elapsed = pygame.time.get_ticks() - start
        progress = min(1.0, elapsed / duration_ms)
        events = pygame.event.get()
        joysticks = refresh_joysticks(joysticks, events)
        if title == "Starting up" and any(event.type == pygame.QUIT for event in events):
            return False

        screen.blit(bg_surface, (0, 0))
        center_x = SCREEN_WIDTH // 2
        if title == "Starting up":
            radius = int(58 + 8 * math.sin(min(elapsed / 2000, 1) * math.pi))
            orb = bubble_image(radius * 2)
            screen.blit(orb, orb.get_rect(center=(center_x, 155)))
        screen.blit(transition_logo, transition_logo.get_rect(center=(center_x, 155)))
        draw_shadow_text(screen, "S L A B   Z E R O", title_font, center_x, 225)
        draw_shadow_text(screen, title, cat_font, center_x, 280, color=theme_color("text"))
        draw_shadow_text(screen, detail, meta_font, center_x, 315, color=theme_color("text_muted"))
        pygame.draw.rect(screen, theme_color("surface_dark"), (center_x - 90, 365, 180, 4), border_radius=2)
        pygame.draw.rect(screen, theme_color("accent"), (center_x - 90, 365, int(180 * progress), 4), border_radius=2)
        prepare_frame()
        pygame.display.flip()
        if progress >= 1.0:
            return True
        clock.tick(system_config["launcher_fps"])

updated_boot = os.environ.pop("SLABZERO_UPDATED", "") == "1"
special_boot = (is_radxa() and not system_config.get("setup_completed", False)
                or system_config.get("superstartup") is True or updated_boot)
boot_sfx = (superstartup_sfx or startup_sfx) if special_boot else startup_sfx
if not show_transition_screen("Starting up", "Preparing the launcher", duration_ms=2000, sound=boot_sfx):
    pygame.quit()
    sys.exit(0)

def create_sleek_icon(size, text_char, alpha=255):
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    pygame.draw.circle(surf, theme_color("accent_dim", int(alpha * 0.2)), (size // 2, size // 2), size // 2)
    pygame.draw.circle(surf, theme_color("glass", int(alpha * 0.6)), (size // 2, size // 2), size // 2 - 1, 2)
    char_surf = title_font.render(text_char, True, theme_color("text", alpha))
    surf.blit(char_surf, (size // 2 - char_surf.get_width() // 2, size // 2 - char_surf.get_height() // 2))
    return surf

active_glow = pygame.Surface((200, 200), pygame.SRCALPHA)
visual_preview = VisualPreview((SCREEN_WIDTH, SCREEN_HEIGHT))
for radius in range(98, 56, -2):
    pygame.draw.circle(active_glow, theme_color("accent", int((99 - radius) * 0.8)),
                       (100, 100), radius)

# ==============================================================================
# DYNAMIC SCANNER
# ==============================================================================
app_icon_loader = AppIconLoader(os.path.join(BASE_DIR, "assets", "images", "no-icon.png"),
                                (ICON_SIZE, ACTIVE_ICON_SIZE))

def manifest_seconds(manifest, name, limit):
    value = manifest.get(name)
    if isinstance(value, (int, float)) and value > 0:
        return min(value, limit)
    return None


def scan_content_directory():
    categories_dict = {}
    search_dirs = [CONTENT_DIR]
    if IS_LINUX:
        search_dirs.extend(glob.glob("/media/*/*/content"))
        search_dirs.extend(glob.glob("/mnt/usb*/content"))

    for source_dir in search_dirs:
        if not os.path.exists(source_dir):
            continue

        cat_folders = [d for d in os.listdir(source_dir) if os.path.isdir(os.path.join(source_dir, d))]
        for cat_name in cat_folders:
            cat_key = cat_name.lower()
            if cat_key not in categories_dict:
                categories_dict[cat_key] = {"id": cat_key, "title": cat_name, "items": []}

            cat_path = os.path.join(source_dir, cat_name)
            for app_folder in sorted(os.listdir(cat_path)):
                app_dir = os.path.join(cat_path, app_folder)
                if cat_key == "system" and os.path.abspath(source_dir) == os.path.abspath(CONTENT_DIR) and app_folder in ("display_config", "wifi_setup", "gamepad_tester"):
                    continue
                # Older installations retain the former standalone manager on update.
                if os.path.normcase(os.path.abspath(app_dir)) == os.path.normcase(
                    os.path.join(CONTENT_DIR, "System", "storage_manager")
                ):
                    continue
                manifest_path = os.path.join(app_dir, "app.json")

                if os.path.isdir(app_dir) and os.path.exists(manifest_path):
                    try:
                        with open(manifest_path, "r", encoding="utf-8") as f:
                            manifest = json.load(f)

                        app_title = manifest.get("name", app_folder)
                        exec_cmd = manifest.get("exec", "")

                        if exec_cmd.startswith("python "):
                            exec_cmd = f'"{sys.executable}" ' + exec_cmd[7:]

                        icons = app_icon_loader.load(manifest, app_dir)
                        if icons is None:
                            first_letter = app_title[0].upper() if app_title else "?"
                            n_icon = create_sleek_icon(ICON_SIZE, first_letter, 255)
                            a_icon = create_sleek_icon(ACTIVE_ICON_SIZE, first_letter, 255)
                        else:
                            n_icon, a_icon = icons

                        # Only bundled system apps may run inside the launcher process.
                        view = manifest.get("view")
                        if view and os.path.dirname(app_dir) != os.path.join(CONTENT_DIR, "System"):
                            view = None

                        categories_dict[cat_key]["items"].append({
                            "name": app_title,
                            "view": os.path.join(app_dir, view) if view else None,
                            "exec": exec_cmd,
                            "author": manifest.get("author", "Homebrew"),
                            "category": cat_name,
                            "dir": app_dir,
                            "order": manifest.get("order", 999),
                            "load_timeout": manifest_seconds(manifest, "load_timeout", 60),
                            "settle_seconds": manifest_seconds(manifest, "settle_seconds", 10),
                            "icon": n_icon,
                            "active_icon": a_icon,
                            "stats": load_app_stats(app_dir)
                        })
                    except Exception:
                        pass

    final_cats = list(categories_dict.values())
    final_cats.sort(key=lambda x: x["title"])

    for cat in final_cats:
        cat["items"].sort(key=lambda x: (x["order"], x["name"]))
        if not cat["items"]:
            ph = create_sleek_icon(ICON_SIZE, "?", 120)
            pha = create_sleek_icon(ACTIVE_ICON_SIZE, "?", 255)
            cat["items"].append({
                "name": "Empty Directory", "exec": "", "author": "No Apps Found",
                "dir": BASE_DIR, "order": 0, "icon": ph, "active_icon": pha,
                "stats": {"total_time_seconds": 0, "launches": 0}
            })

    if library_state is not None:
        apps = [item for cat in final_cats for item in cat["items"] if item["exec"]]
        favorites = set(library_state["favorites"])
        favorite_items = [item for item in apps if app_key(item) in favorites]
        recent_items = [item for item in apps if app_key(item) in library_state["recent"]]
        recent_items.sort(key=lambda item: library_state["recent"][app_key(item)], reverse=True)
        if favorite_items:
            final_cats.append({"id": "__favorites__", "title": "Favorites", "items": favorite_items})
        if recent_items:
            final_cats.append({"id": "__recent__", "title": "Recent", "items": recent_items})
    for category in final_cats:
        for item in category["items"]:
            cached_icon_scale(item, (52, 52))
    return final_cats


def app_key(item):
    return os.path.normcase(os.path.abspath(item["dir"]))

categories = scan_content_directory()
if not categories:
    categories = [{"id": "content", "title": "Content", "items": [{
        "name": "System Empty", "exec": "", "author": "Add folders to /content",
        "dir": BASE_DIR, "order": 0,
        "icon": create_sleek_icon(ICON_SIZE, "!", 120),
        "active_icon": create_sleek_icon(ACTIVE_ICON_SIZE, "!", 255),
        "stats": {"total_time_seconds": 0, "launches": 0}
    }]}]

for category in categories:
    for item in category["items"]:
        cached_icon_scale(item, (52, 52))

cat_idx = 0
item_indices = [0 for _ in categories]
for index, category in enumerate(categories):
    match = next((i for i, item in enumerate(category["items"])
                  if app_key(item) == system_config.get("default_app")), None)
    if match is not None:
        cat_idx, item_indices[index] = index, match
        break
row_scroll_x = [0.0 for _ in categories]
scroll_y = 0.0
LERP_SPEED = 0.22

active_held_dir = None
dir_press_start_time = 0
last_repeat_time = 0

last_input_time = pygame.time.get_ticks()
is_dimmed = False
is_blanked = False
is_screensaver = False
screensaver_snapshot = None
screensaver_start = 0
critical_warning = False
critical_dismissed = False
critical_selection = 1
power_request = None

hover_start_time = pygame.time.get_ticks()
preview_tried = False
input_lockout_until = 0
modal_view = None
modal_selection = 0
modal_confirm_close = False
icon_hitboxes = []
info_back_button = pygame.Rect(246, 317, 308, 38)
system_actions = {
    "shut down": "Shut Down",
    "shutdown": "Shut Down",
    "restart": "Restart",
    "reboot": "Restart",
    "exit": "Exit",
}


def request_system_power(action):
    systemctl_action = {
        "restart": "reboot",
        "reboot": "reboot",
        "shut down": "poweroff",
        "shutdown": "poweroff",
    }.get(action)
    if systemctl_action is None:
        raise ValueError(f"Unsupported power action: {action}")
    if os.environ.get("SDL_VIDEODRIVER") == "dummy":
        return
    result = subprocess.run(
        ["sudo", "-n", "/usr/bin/systemctl", systemctl_action],
        capture_output=True, text=True, timeout=15, check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "power command failed")


def hide_terminal_console():
    try:
        descriptor = os.open("/dev/tty1", os.O_WRONLY | os.O_NOCTTY)
    except OSError:
        return
    try:
        os.write(descriptor, b"\033[2J\033[H\033[?25l")
    finally:
        os.close(descriptor)


compositor_games = {}
OVERLAY_BUTTON = 6
compositor_active = None
compositor_view = "home"
critical_previous_view = None
wizard_requested = is_radxa() and not system_config.get("setup_completed", False)
wizard = None
compositor_selection = 0
compositor_submenu = None
compositor_option = 0
compositor_confirm_close = False
compositor_notice = ""
compositor_axes_held = set()
compositor_menu_buttons_held = set()
compositor_toggle_requested = False
compositor_screenshot_requested = False
compositor_volume = None
compositor_slider_dragging = False
compositor_audio_last_check = 0
compositor_audio_error = ""
OVERLAY_OPACITY = 0.78
OVERLAY_IDLE_CLOSE_MS = 60000
overlay_fade_in = False
overlay_focus = (None, 0)
# The home screen draws the overlay itself; compositor_view stays "home".
home_overlay = None


def compositor_request_toggle(signum, frame):
    global compositor_toggle_requested
    compositor_toggle_requested = True


def compositor_request_screenshot(signum, frame):
    global compositor_screenshot_requested
    compositor_screenshot_requested = True


if IS_COMPOSITOR:
    signal.signal(signal.SIGUSR1, compositor_request_toggle)
    signal.signal(signal.SIGUSR2, compositor_request_screenshot)


def save_library_change(new_state, message):
    global library_state, library_notice, library_notice_until
    if library_state is None:
        return False
    try:
        save_library_state(LIBRARY_FILE, new_state)
    except (OSError, ValueError, TypeError) as error:
        library_notice = f"Could not save library: {error}"
        library_notice_until = 0
        print(library_notice, file=sys.stderr)
        return False
    library_state = new_state
    library_notice = message
    library_notice_until = pygame.time.get_ticks() + 4000 if message else 0
    return True


def rescan_categories():
    global categories, cat_idx, item_indices, row_scroll_x
    current_id = categories[cat_idx]["id"]
    current_key = app_key(categories[cat_idx]["items"][item_indices[cat_idx]])
    previous = {
        category["id"]: (app_key(category["items"][item_indices[index]]), row_scroll_x[index])
        for index, category in enumerate(categories)
    }
    new_categories = scan_content_directory()
    if not new_categories:
        return
    new_indices = []
    new_scroll = []
    for category in new_categories:
        old_key, old_scroll = previous.get(category["id"], (None, 0.0))
        index = next((i for i, item in enumerate(category["items"])
                      if app_key(item) == old_key), 0)
        new_indices.append(index)
        new_scroll.append(old_scroll)
    selected_category = next((i for i, category in enumerate(new_categories)
                              if category["id"] == current_id
                              and any(app_key(item) == current_key for item in category["items"])), None)
    if selected_category is None:
        selected_category = next((i for i, category in enumerate(new_categories)
                                  if any(app_key(item) == current_key for item in category["items"])), 0)
    for index, item in enumerate(new_categories[selected_category]["items"]):
        if app_key(item) == current_key:
            new_indices[selected_category] = index
            break
    categories = new_categories
    cat_idx = selected_category
    item_indices = new_indices
    row_scroll_x = new_scroll


def can_launch(item):
    return bool(item["exec"]) or item["name"].strip().lower() in system_actions


def menu_options(item):
    action_label = system_actions.get(item["name"].strip().lower())
    if action_label in ("Shut Down", "Restart"):
        return (action_label, "Cancel")
    running_game = IS_COMPOSITOR and app_key(item) in compositor_games
    if action_label is None:
        if running_game:
            action_label = "Resume"
        else:
            action_label = "Open" if item.get("category", "").lower() == "system" and item["exec"] else "Start"
    if not item["exec"]:
        options = (action_label, "App Info", "Cancel")
    else:
        is_favorite = library_state is not None and app_key(item) in library_state["favorites"]
        options = (action_label, "App Info", "Remove Favorite" if is_favorite else "Add to Favorites", "Cancel")
        if running_game:
            options = (options[0], "Close Game", *options[1:])
    return options


def menu_button_rects(item):
    count = len(menu_options(item))
    if count == 5:
        return [pygame.Rect(246, 184 + index * 31, 308, 28) for index in range(5)]
    if item["exec"]:
        return [pygame.Rect(246, 185 + index * 40, 308, 34) for index in range(count)]
    return [pygame.Rect(246, y, 308, 38) for y in (190, 236, 282)[:count]]


@lru_cache(maxsize=256)
def fit_text(text, font, width):
    if font.size(text)[0] <= width:
        return text
    while text and font.size(text + "...")[0] > width:
        text = text[:-1]
    return text + "..."


def compositor_window(pid):
    window = window_for_pid(sway_tree(), pid)
    if window is None:
        raise RuntimeError("The application has no compositor-managed window yet")
    return window


def compositor_launcher_command(command):
    window = compositor_window(os.getpid())
    sway_command(f"[con_id={window}] {command}")


def compositor_move_launcher_to_workspace(workspace):
    name = json.dumps(workspace)
    compositor_launcher_command(f"move container to workspace {name}; workspace {name}")


def compositor_failure(error):
    global compositor_notice, library_notice, library_notice_until
    detail = getattr(error, "stderr", None) or str(error)
    compositor_notice = f"Overlay: {detail.strip()}"
    library_notice = compositor_notice
    library_notice_until = pygame.time.get_ticks() + 6000
    print(compositor_notice, file=sys.stderr)


def compositor_update_audio(force=False):
    global compositor_audio_last_check, compositor_audio_error
    now = time.monotonic()
    interval = 10 if compositor_audio_error else 0.5
    if compositor_view == "game" and not compositor_audio_error:
        # Each check spawns pactl; only background games need watching closely.
        interval = 5 if len(compositor_games) == 1 else 1
    if not force and now - compositor_audio_last_check < interval:
        return
    compositor_audio_last_check = now
    audible = compositor_active if compositor_view in ("game", "overlay") else None
    if not compositor_games:
        return
    try:
        sync_game_audio(compositor_games, audible)
        compositor_audio_error = ""
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        detail = getattr(error, "stderr", None) or str(error)
        if detail != compositor_audio_error:
            compositor_failure(error)
        compositor_audio_error = detail


def pump_curtain():
    global joysticks
    # Presses made while loading must not queue up behind the curtain.
    joysticks = refresh_joysticks(joysticks, pygame.event.get())


def curtain_card(backdrop, item, text, origin, fade_icon=False):
    name = item.get("name", "Game")
    icon = item.get("active_icon") or create_sleek_icon(ACTIVE_ICON_SIZE, name[:1].upper())
    label = title_font.render(f"{text} {fit_text(name, title_font, 520)}...", True, TEXT_WHITE)
    return LaunchCard(backdrop, icon, label, origin, theme_color("surface_dark"),
                      theme_color("accent"), fade_icon=fade_icon)


def cover_game(session, text, work=None, timeout=LOAD_TIMEOUT_SECONDS):
    """Freeze the running game's picture and raise the curtain over it.

    The launcher window must be invisible when this is called.
    """
    size = (SCREEN_WIDTH, SCREEN_HEIGHT)
    frame = load_capture(capture_screen(), size) or getattr(session, "last_frame", None)
    if frame is None:
        frame = pygame.Surface(size)
        frame.fill(theme_color("surface_dark"))
    session.last_frame = frame
    compositor_launcher_command(
        "floating enable, resize set width 800 height 480, move position 0 0, focus"
    )
    screen.blit(frame, (0, 0))
    for _ in range(3):  # lets the window take its full size
        pygame.event.pump()
        time.sleep(1 / 60)
    prepare_frame()
    pygame.display.flip()
    compositor_launcher_command("opacity 1")
    item = getattr(session, "item", {})
    curtain = Curtain(curtain_card(frame, item, text, CURTAIN_CENTER, fade_icon=True),
                      prepare_frame, pump_curtain)
    curtain.cover(screen, work, timeout)
    return curtain


def compositor_show_home():
    global compositor_view, compositor_confirm_close, last_input_time, home_warp_pending
    global home_curtain
    restore_audio()
    session = compositor_games.get(compositor_active)
    if home_curtain is None and compositor_view == "overlay":
        compositor_fade_overlay(opening=False)
        if session is not None and session.process.poll() is None:
            try:
                home_curtain = cover_game(session, "Leaving")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                compositor_failure(error)
    if home_curtain is None:
        screen.fill(theme_color("surface_dark"))
        prepare_frame()
        pygame.display.flip()
    if compositor_view == "game":
        compositor_launcher_command("scratchpad show")
    compositor_launcher_command(
        "move container to workspace current, floating enable, "
        "opacity 1, resize set width 800 height 480, move position 0 0, focus"
    )
    compositor_view = "home"
    compositor_confirm_close = False
    compositor_update_audio(force=True)
    home_warp_pending = True
    last_input_time = pygame.time.get_ticks()


def compositor_show_overlay():
    global compositor_view, compositor_selection, compositor_submenu, compositor_confirm_close
    global overlay_fade_in, overlay_focus
    height = overlay_ui.BAR_HEIGHT
    # Stays invisible until its first frame is drawn; the main loop then fades it in.
    compositor_launcher_command(
        f"floating enable, opacity 0, resize set width 800 height {height}, "
        f"move position 0 {SCREEN_HEIGHT - height + overlay_ui.SLIDE_PIXELS}, focus"
    )
    compositor_view = "overlay"
    compositor_selection = 0
    compositor_submenu = None
    compositor_confirm_close = False
    compositor_axes_held.clear()
    overlay_fade_in = True
    overlay_focus = (None, 0)


def compositor_fade_overlay(opening):
    """Fade and slide the in-game strip using Sway, since the window has no alpha."""
    try:
        window = compositor_window(os.getpid())
        target = SCREEN_HEIGHT - compositor_overlay_height(compositor_submenu)
        start = time.monotonic()
        while True:
            progress = min(1.0, (time.monotonic() - start) / overlay_ui.DURATION)
            eased = overlay_ui.ease_out(progress)
            shown = eased if opening else 1 - eased
            sway_command(f"[con_id={window}] opacity {OVERLAY_OPACITY * shown:.2f}, "
                         f"move position 0 {target + round((1 - shown) * overlay_ui.SLIDE_PIXELS)}")
            if progress >= 1:
                break
            pygame.event.pump()  # Input stays queued for the next frame.
            time.sleep(1 / 60)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        compositor_failure(error)


def hold_game_behind_curtain(window, launcher, seconds, cancel):
    """Give the game time to draw while keeping it below the launcher.

    A fullscreen window would be drawn above the floating curtain.
    """
    deadline = time.monotonic() + seconds
    while True:
        try:
            sway_command(f"[con_id={window}] fullscreen disable, border none")
            sway_command(f"[con_id={launcher}] opacity {HOLD_OPACITY}, focus")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            print(f"Cannot keep the curtain over the game: {error}", file=sys.stderr)
        if time.monotonic() >= deadline or cancel.wait(0.2):
            break


def curtain_to_game(item, text, load, timeout, settle):
    """Cover the launcher while load(cancel) brings up a game and returns its window."""
    curtain = Curtain(curtain_card(views.snapshot(screen), item, text, (SCREEN_WIDTH // 3, SCREEN_HEIGHT // 2)),
                      prepare_frame, pump_curtain)

    def work(cancel):
        window = load(cancel)
        shot = None
        if window is not None and not cancel.is_set():
            launcher = compositor_window(os.getpid())
            hold_game_behind_curtain(window, launcher, settle, cancel)
            shot = curtain.freeze.capture(
                lambda value: sway_command(f"[con_id={launcher}] opacity {value}"), cancel)
        return window, shot

    curtain.cover(screen, work, timeout + settle + 3)
    return curtain


def reveal_game(curtain, shot):
    """Deblur into the game, fading the curtain window away from over it."""
    data, frozen = shot or (None, None)
    incoming = None
    if data and frozen is not None:
        incoming = unmix(load_capture(data, frozen.get_size()), frozen, PEEK_OPACITY)
    fades = []

    def fade_window(seconds):
        def work(cancel):
            launcher = compositor_window(os.getpid())
            start = time.monotonic()
            progress = 0
            while progress < 1:
                progress = min(1.0, (time.monotonic() - start) / seconds)
                sway_command(f"[con_id={launcher}] opacity {HOLD_OPACITY * (1 - progress * progress):.2f}")
                if progress < 1 and cancel.wait(1 / 30):
                    break
        fades.append(Task(work))

    curtain.reveal(screen, curtain.card.backdrop if incoming is None else incoming, on_deblur=fade_window)
    for fade in fades:
        fade.thread.join(2)
        if fade.error:
            print(f"Cannot fade the curtain: {fade.error}", file=sys.stderr)


def compositor_resume(key):
    global compositor_active, compositor_view, home_curtain
    session = compositor_games[key]
    if session.process.poll() is not None:
        raise RuntimeError("The game has already exited")
    found = {}
    from_home = compositor_view == "home"
    if from_home and resume_sfx:
        resume_sfx.play()

    def load(cancel=None):
        tree = sway_tree()
        window = window_for_process_group(tree, session.process.pid)
        if window is None:
            raise RuntimeError("The game has no compositor-managed window yet")
        workspace = workspace_for_window(tree, window)
        launcher_window = window_for_pid(tree, os.getpid())
        previous = workspace_for_window(tree, launcher_window)
        if workspace is None or previous is None:
            raise RuntimeError("Could not locate the game or launcher workspace")
        found.update(window=window, workspace=workspace, previous=previous)
        if cancel is not None:
            # Done while the game is still hidden, so it cannot flash over the curtain.
            sway_command(f"[con_id={window}] fullscreen disable, border none")
        if workspace != previous:
            compositor_move_launcher_to_workspace(workspace)
        return window

    shot = curtain = None
    if compositor_view == "home":
        item = getattr(session, "item", {})
        curtain = curtain_to_game(item, "Resuming", load, LOAD_TIMEOUT_SECONDS, RESUME_SETTLE_SECONDS)
        task = curtain.task
        if task.error or not task.done or task.result[0] is None:
            home_curtain = curtain
            raise task.error or RuntimeError("The game took too long to return")
        shot = task.result[1]
    else:
        if compositor_view == "overlay":
            compositor_fade_overlay(opening=False)
        load()
    window, workspace, previous_workspace = found["window"], found["workspace"], found["previous"]
    if curtain is not None:
        reveal_game(curtain, shot)
    # Transparent while hidden so the next "scratchpad show" cannot flash a stale frame.
    compositor_launcher_command("opacity 0")
    compositor_launcher_command("move scratchpad")
    try:
        sway_command(f"[con_id={window}] fullscreen enable, focus")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        compositor_launcher_command("scratchpad show")
        compositor_launcher_command(f"opacity {OVERLAY_OPACITY if compositor_view == 'overlay' else 1}")
        if workspace != previous_workspace:
            compositor_move_launcher_to_workspace(previous_workspace)
        raise
    compositor_active = key
    compositor_view = "game"
    compositor_update_audio(force=True)
    pygame.event.clear(pygame.WINDOWFOCUSGAINED)
    restore_audio()
    if resume_sfx and not from_home:
        resume_sfx.play()


def compositor_launch(item):
    global compositor_active, compositor_view, compositor_notice, home_curtain
    global library_notice, library_notice_until
    key = app_key(item)
    if key in compositor_games:
        compositor_resume(key)
        return
    timeout = item.get("load_timeout") or LOAD_TIMEOUT_SECONDS
    started = {}

    def load(cancel):
        release_memory()
        tree = sway_tree()
        previous = workspace_for_window(tree, window_for_pid(tree, os.getpid()))
        if previous is None:
            raise RuntimeError("Could not locate the launcher workspace")
        compositor_move_launcher_to_workspace(f"slabzero-game-{uuid.uuid4().hex}")
        watcher = WindowWatcher()
        try:
            try:
                session = GameSession(item)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                compositor_move_launcher_to_workspace(previous)
                raise
            started.update(session=session, previous=previous)
            return find_game_window(session, watcher, timeout, cancel)
        finally:
            watcher.close()

    pause_bgm()
    curtain = curtain_to_game(item, "Launching", load, timeout,
                              item.get("settle_seconds") or WINDOW_SETTLE_SECONDS)
    task = curtain.task
    session = started.get("session")
    if session is None:
        home_curtain = curtain
        raise task.error or RuntimeError("The game took too long to start")
    compositor_games[key] = session
    compositor_active = key
    compositor_notice = ""
    window, shot = task.result if task.done and task.result else (None, None)
    if task.error:
        compositor_failure(task.error)
    exited = session.process.poll() is not None
    if exited:
        # compositor_poll_games records it and reports any failure.
        compositor_move_launcher_to_workspace(started["previous"])
        home_curtain = curtain
        request_home_reveal()
        return
    if window is None:
        library_notice = f"{item['name']} is slow to show a window"
        library_notice_until = pygame.time.get_ticks() + 8000
        print(library_notice, file=sys.stderr)
    reveal_game(curtain, shot)
    compositor_launcher_command("opacity 0")
    compositor_launcher_command("move scratchpad")
    compositor_view = "game"
    if window is not None:
        try:
            sway_command(f"[con_id={window}] fullscreen enable, focus")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            compositor_failure(error)
    compositor_update_audio(force=True)
    pygame.event.clear(pygame.WINDOWFOCUSGAINED)


def request_home_reveal():
    """Have the main loop draw the home screen and lift the curtain from it."""
    global home_warp_pending
    home_warp_pending = True


def find_game_window(session, watcher, timeout, cancel):
    """The game's window id once it maps, or None if it exits or takes too long."""
    started = next_tree = time.monotonic()
    while session.process.poll() is None and not cancel.is_set():
        now = time.monotonic()
        window = watcher.new_window(session.process.pid)
        if window is None and now >= next_tree:
            # Also covers a window that mapped without a usable event.
            next_tree = now + 0.5
            try:
                window = window_for_process_group(sway_tree(), session.process.pid)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                print(f"Cannot look for the game window: {error}", file=sys.stderr)
        if window is not None:
            return window
        if now - started >= (timeout if watcher.alive else min(timeout, WINDOW_FALLBACK_SECONDS)):
            break
        cancel.wait(0.05)
    return None


def compositor_close_game(key):
    """Curtain up, stop the game behind it, then reveal the home screen."""
    global home_curtain, compositor_active, compositor_notice
    global library_notice, library_notice_until
    session = compositor_games[key]
    item = getattr(session, "item", {})

    def work(cancel):
        session.close(force=session.closing)
        while session.process.poll() is None and not cancel.wait(0.05):
            pass

    if compositor_view == "overlay":
        compositor_active = key
        compositor_fade_overlay(opening=False)
        curtain = cover_game(session, "Closing", work, CLOSE_TIMEOUT_SECONDS)
    else:
        curtain = Curtain(curtain_card(views.snapshot(screen), item, "Closing", CURTAIN_CENTER, fade_icon=True),
                          prepare_frame, pump_curtain)
        curtain.cover(screen, work, CLOSE_TIMEOUT_SECONDS)
    home_curtain = curtain
    if curtain.task.error:
        compositor_failure(curtain.task.error)
    compositor_poll_games(announce=False)  # The home reveal plays the resume sound.
    if compositor_view != "home":
        compositor_show_home()
    if key in compositor_games:
        library_notice = f"{item.get('name', 'The game')} is still closing; Close Game again to force it"
        library_notice_until = pygame.time.get_ticks() + 8000
        compositor_notice = "Closing game... Select again to force"
    request_home_reveal()


def compositor_screenshot():
    global compositor_notice
    directory = os.path.join(BASE_DIR, "screenshots")
    os.makedirs(directory, exist_ok=True)
    name = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f.png")
    path = os.path.join(directory, name)
    if home_overlay is not None:
        # The frame from before the overlay opened is the home screen without it.
        pygame.image.save(home_overlay["snapshot"], path)
        compositor_notice = f"Saved {name}"
        return
    hide_overlay = compositor_view == "overlay"
    now_playing_card.close()
    if hide_overlay:
        compositor_launcher_command("move scratchpad")
    try:
        pygame.time.wait(200)
        with open(path, "xb") as image:
            try:
                subprocess.run(["grim", "-"], stdout=image, stderr=subprocess.PIPE, check=True, timeout=10)
            except (OSError, subprocess.SubprocessError):
                image.close()
                os.unlink(path)
                raise
        compositor_notice = f"Saved {name}"
    finally:
        if hide_overlay:
            compositor_launcher_command("scratchpad show")


def compositor_adjust_volume(delta):
    global compositor_volume
    if compositor_volume is None:
        compositor_volume = get_volume()
    previous = compositor_volume
    compositor_volume = set_volume(previous + delta)
    if compositor_volume != previous and volume_sfx:
        volume_sfx.play()


def compositor_set_volume_from_mouse(x):
    global compositor_volume
    slider = compositor_slider_rect()
    previous = compositor_volume
    compositor_volume = set_volume(100 * (x - slider.left) / (slider.width - 1))
    if compositor_volume != previous and volume_sfx:
        volume_sfx.play()


COMPOSITOR_MENUS = (
    ("Game", ("Resume game", "Return to launcher", "Close game")),
    ("Capture", ("Take screenshot",)),
    ("Sound", ("Volume",)),
    ("Music", ("Play / Pause", "Previous", "Next", "Stop music")),
)
MUSIC_MENU = 3
MUSIC_OPTIONS = ("play", "previous", "next", "stop")
MUSIC_BUTTONS = {2: "music_play", 4: "music_previous", 5: "music_next"}  # X, L1, R1
compositor_music = None
compositor_music_checked = 0.0


def compositor_refresh_music(force=False):
    global compositor_music, compositor_music_checked
    now = time.monotonic()
    if force or now - compositor_music_checked >= 0.5:
        compositor_music_checked = now
        compositor_music = music.get_state()


def compositor_music_action(name):
    global compositor_notice
    try:
        if name == "play":
            music.toggle_pause()
        elif name == "previous":
            music.previous_track()
        elif name == "next":
            music.next_track()
        elif name == "stop":
            music.stop()
        else:
            music.change_volume(5 if name == "louder" else -5)
    except music.MusicError as error:
        compositor_notice = str(error)
        return
    compositor_refresh_music(force=True)
    if name in ("quieter", "louder"):
        return
    state = compositor_music
    if name == "stop" or state is None:
        compositor_notice = "Music stopped"
    else:
        compositor_notice = f"{'Paused' if state['status'] == 'paused' else 'Music'}: {state['title']}"


now_playing_card = now_playing.FloatingCard(sway_command)
now_playing_surface = pygame.Surface(now_playing.CARD_SIZE)
now_playing_error = ""


def draw_now_playing_card(surface, state):
    """Dark glass card; an opaque target (the floating window) gets a solid base."""
    area = surface.get_rect()
    opaque = not surface.get_flags() & pygame.SRCALPHA
    surface.fill(theme_color("surface_dark" if opaque else "transparent"))
    overlay_ui.glass(surface, area, 22, fill=90 if opaque else 180,
                     tint="surface_light" if opaque else "surface_dark")
    now_playing.draw(surface, area.inflate(-36, -14), state, meta_font, stats_font, pygame.time.get_ticks())


def compositor_show_now_playing():
    """Float the current track at the top of the screen while the overlay is open."""
    global now_playing_error
    compositor_refresh_music()
    state = now_playing.active(compositor_music)
    try:
        if state is None:
            now_playing_card.close()
            return
        draw_now_playing_card(now_playing_surface, state)
        now_playing_card.show(now_playing_surface)
        now_playing_error = ""
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, pygame.error) as error:
        now_playing_card.close()
        if str(error) != now_playing_error:
            now_playing_error = str(error)
            print(f"Cannot show the now-playing card: {error}", file=sys.stderr)


def compositor_popup_height(index):
    if index == 2:
        return 100
    if index == MUSIC_MENU:
        return 198
    return 59 + len(COMPOSITOR_MENUS[index][1]) * 27


def overlay_menus():
    """Menu ids on the dock; the Game menu needs a game in front."""
    return range(1 if home_overlay is not None else 0, len(COMPOSITOR_MENUS))


def compositor_overlay_height(index):
    if index is None:
        return overlay_ui.BAR_HEIGHT
    return overlay_ui.BAR_HEIGHT + compositor_popup_height(index) + 12


def overlay_bar_y():
    height = SCREEN_HEIGHT if home_overlay is not None else compositor_overlay_height(compositor_submenu)
    return height - overlay_ui.BAR_HEIGHT


def compositor_button_rects():
    """One rect per entry of overlay_menus(), in the same order."""
    bar_y = overlay_bar_y()
    count = len(overlay_menus())
    start_x = (SCREEN_WIDTH - (count - 1) * 68 - 48) // 2
    return [pygame.Rect(start_x + index * 68, bar_y + 9, 48, 43) for index in range(count)]


def compositor_popup_rect():
    if compositor_submenu is None:
        return None
    width = 300 if compositor_submenu == MUSIC_MENU else 230
    button = compositor_button_rects()[overlay_menus().index(compositor_submenu)]
    x = max(10, min(800 - width, button.centerx - width // 2))
    height = compositor_popup_height(compositor_submenu)
    return pygame.Rect(x, overlay_bar_y() - 7 - height, width, height)


def compositor_option_rects():
    popup = compositor_popup_rect()
    if popup is None:
        return []
    start_y = popup.y + (66 if compositor_submenu == MUSIC_MENU else 32)
    return [pygame.Rect(popup.x + 8, start_y + index * 27, popup.width - 16, 25)
            for index in range(len(COMPOSITOR_MENUS[compositor_submenu][1]))]


def compositor_slider_rect():
    popup = compositor_popup_rect()
    return pygame.Rect(popup.x + 17, popup.y + 52, popup.width - 34, 20)


def compositor_set_submenu(index):
    global compositor_submenu, compositor_option, compositor_confirm_close, compositor_volume, compositor_slider_dragging
    if home_overlay is None:
        height = compositor_overlay_height(index)
        compositor_launcher_command(f"resize set width 800 height {height}, move position 0 {480 - height}")
    compositor_submenu = index
    compositor_option = 0
    compositor_confirm_close = False
    compositor_slider_dragging = False
    if index == 2:
        try:
            compositor_volume = get_volume()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            compositor_volume = None
            compositor_failure(error)
    elif index == MUSIC_MENU:
        compositor_refresh_music(force=True)


def draw_compositor_music(popup):
    # The track itself is shown by the floating card at the top of the screen.
    state = compositor_music
    status = state["status"].title() if now_playing.active(state) else "Nothing playing"
    left = popup.x + 14
    draw_shadow_text(screen, status, stats_font, left, popup.y + 35, align="left")
    draw_shadow_text(screen, f"Music volume {state['volume']}%" if state else "Music volume --",
                     stats_font, popup.right - 14, popup.y + 35, align="right")
    track = pygame.Rect(left, popup.y + 55, popup.width - 28, 5)
    pygame.draw.rect(screen, theme_color("text_on_accent"), track, border_radius=2)
    if state:
        pygame.draw.rect(screen, theme_color("accent_alt"),
                         (track.x, track.y, track.width * state["volume"] // 100, track.height), border_radius=2)


def compositor_present_overlay():
    draw_compositor_overlay()
    # The window is only as tall as the overlay, so fit that strip, not the full canvas.
    height = compositor_overlay_height(compositor_submenu)
    copy_frame_to_display(display_surface, screen.subsurface((0, 0, SCREEN_WIDTH, height)))
    pygame.display.flip()


overlay_strip = overlay_ui.build_strip((SCREEN_WIDTH, compositor_overlay_height(MUSIC_MENU)))


def overlay_label_alpha():
    """Fade in the focused label; stepped so idle frames need no redraw."""
    global overlay_focus
    now = pygame.time.get_ticks()
    if overlay_focus[0] != compositor_selection:
        overlay_focus = (compositor_selection, now)
    return 51 * min(5, 1 + (now - overlay_focus[1]) * 5 // overlay_ui.LABEL_FADE_MS)


def draw_compositor_overlay():
    height = compositor_overlay_height(compositor_submenu)
    screen.fill(theme_color("surface_dark"))
    screen.blit(overlay_strip, (0, 0), (0, overlay_strip.get_height() - height, SCREEN_WIDTH, height))
    draw_overlay_menu(compositor_games[compositor_active])


def draw_overlay_menu(session):
    """Draw the popup, dock and corner pills; session is None on the home screen."""
    bar_y = overlay_bar_y()
    if compositor_submenu is not None:
        popup = compositor_popup_rect()
        overlay_ui.glass(screen, popup, 18, fill=225, border=60)
        draw_shadow_text(screen, COMPOSITOR_MENUS[compositor_submenu][0], meta_font,
                         popup.x + 14, popup.y + 9, align="left")
        pygame.draw.line(screen, theme_color("surface_light"),
                         (popup.x + 14, popup.y + 27), (popup.right - 15, popup.y + 27))
        if compositor_submenu == 2:
            value = "--" if compositor_volume is None else f"{compositor_volume}%"
            draw_shadow_text(screen, "System volume", stats_font, popup.x + 14, popup.y + 35, align="left")
            draw_shadow_text(screen, value, stats_font, popup.right - 14, popup.y + 35, align="right")
            slider = compositor_slider_rect()
            track = pygame.Rect(slider.x, slider.centery - 3, slider.width, 6)
            pygame.draw.rect(screen, theme_color("text_on_accent"), track, border_radius=3)
            if compositor_volume is not None:
                position = slider.x + round((slider.width - 1) * compositor_volume / 100)
                pygame.draw.rect(screen, theme_color("accent"),
                                 (track.x, track.y, position - track.x, track.height), border_radius=3)
                pygame.draw.circle(screen, theme_color("glass"), (position, slider.centery), 7)
            draw_shadow_text(screen, "Left / right to adjust", stats_font,
                             popup.centerx, popup.bottom - 20)
        else:
            if compositor_submenu == MUSIC_MENU:
                draw_compositor_music(popup)
            for index, (label, rect) in enumerate(zip(COMPOSITOR_MENUS[compositor_submenu][1],
                                                      compositor_option_rects())):
                if compositor_submenu == MUSIC_MENU and index == 0 and compositor_music:
                    label = "Pause" if compositor_music["status"] in ("playing", "loading") else "Play"
                confirming = compositor_submenu == 0 and index == 2 and compositor_confirm_close
                if confirming:
                    label = "Confirm force close" if session.closing else "Confirm close game"
                if index == compositor_option:
                    pygame.draw.rect(screen, theme_color("accent_confirm") if confirming else theme_color("accent"),
                                     rect, border_radius=rect.height // 2)
                    text = meta_font.render(label, True, theme_color("text_on_accent"))
                    screen.blit(text, (rect.x + 12, rect.centery - text.get_height() // 2))
                else:
                    draw_shadow_text(screen, label, meta_font, rect.x + 12, rect.y + 6, align="left")
            hint = "Unsaved progress may be lost" if compositor_confirm_close else "Select an action"
            if compositor_submenu == MUSIC_MENU:
                hint = "Left/right: volume   X: play   L1/R1: skip"
            draw_shadow_text(screen, hint, stats_font, popup.x + 14, popup.bottom - 18, align="left",
                             color=theme_color("accent_confirm") if compositor_confirm_close else theme_color("text_muted"))

    rects = compositor_button_rects()
    dock = pygame.Rect(rects[0].x - 18, bar_y + 4, rects[-1].right - rects[0].x + 36, 54)
    overlay_ui.glass(screen, dock, dock.height // 2, fill=120, tint="surface_light")
    for index, rect in zip(overlay_menus(), rects):
        focused = index == compositor_selection
        if focused:
            glow = overlay_ui.focus_glow()
            screen.blit(glow, glow.get_rect(center=rect.center))
            draw_shadow_text(screen, COMPOSITOR_MENUS[index][0], stats_font,
                             rect.centerx, bar_y + 61, alpha=overlay_label_alpha())
        icon = overlay_ui.dock_icon(index, focused)
        screen.blit(icon, icon.get_rect(center=rect.center))

    clock_text = f"{datetime.datetime.now():%H:%M}"
    battery_text = f"{battery['percent']}%" if battery is not None else "--"
    wifi_text = f"Wi-Fi {'on' if wifi_up else 'off'}"
    storage_text = f"Free storage {storage_free_str}"
    if session is None:
        left_lines = (wifi_text, storage_text)
        right_lines = (clock_text, f"Battery {battery_text}")
        hint = "F12 / Create: close"
        notice = compositor_notice
    else:
        elapsed = format_playtime(int(session.elapsed()))
        left_lines = (fit_text(session.item["name"], stats_font, 196), f"Playtime {elapsed}   {wifi_text}")
        right_lines = (f"{clock_text}   Battery {battery_text}", storage_text)
        hint = "F12 / Create: resume"
        notice = (("Select again to force" if session.closing else "Select again to close")
                  if compositor_confirm_close else compositor_notice)
    for x, lines in ((10, left_lines), (568, right_lines)):
        pill = pygame.Rect(x, bar_y + 8, 222, 46)
        overlay_ui.glass(screen, pill, pill.height // 2, fill=130, border=45)
        draw_shadow_text(screen, lines[0], stats_font, pill.centerx, pill.y + 9)
        draw_shadow_text(screen, lines[1], stats_font, pill.centerx, pill.y + 26,
                         color=theme_color("text_muted"))
    draw_shadow_text(screen, hint, stats_font, 121, bar_y + 63, color=theme_color("text_muted"))
    if notice:
        draw_shadow_text(screen, fit_text(notice, stats_font, 222), stats_font, 679, bar_y + 63)


def open_home_overlay():
    global home_overlay, compositor_selection, compositor_submenu, compositor_confirm_close
    global compositor_notice, overlay_focus
    snapshot = screen.copy()
    # Repaint the header and footer so they do not compete with the card and dock.
    backdrop = snapshot.copy()
    for area in ((0, 0, SCREEN_WIDTH, 78), (0, 436, SCREEN_WIDTH, SCREEN_HEIGHT - 436)):
        backdrop.set_clip(area)
        aero.draw(backdrop, night=night_active(system_config))
    backdrop.set_clip(None)
    fade = overlay_ui.Fade()
    fade.open(pygame.time.get_ticks())
    home_overlay = {"snapshot": snapshot, "backdrop": backdrop, "fade": fade, "key": None,
                    "layer": pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA),
                    "card": pygame.Surface(now_playing.CARD_SIZE, pygame.SRCALPHA)}
    compositor_selection = 1
    compositor_submenu = None
    compositor_confirm_close = False
    compositor_notice = ""
    compositor_axes_held.clear()
    overlay_focus = (None, 0)
    if overlay_open_sfx:
        overlay_open_sfx.play()


def close_home_overlay(immediate=False):
    global home_overlay, foreground_key, compositor_slider_dragging
    if home_overlay is None:
        return
    compositor_slider_dragging = False
    home_overlay["fade"].close(pygame.time.get_ticks())
    if immediate:
        home_overlay = None
        foreground_key = None


def present_home_overlay(now):
    """Draw one frame of the home overlay and return whether it needs full frame rate."""
    global screen, home_overlay, foreground_key
    overlay = home_overlay
    fade = overlay["fade"]
    shown = fade.step(now)
    if fade.closed:
        screen.blit(overlay["snapshot"], (0, 0))
        home_overlay = None
        foreground_key = None
        prepare_frame()
        pygame.display.flip()
        return True
    compositor_refresh_music()
    music_key = None
    if compositor_music:
        music_key = tuple(compositor_music[name] for name in ("status", "url", "title", "volume"))
    label_alpha = overlay_label_alpha()
    key = (music_key, compositor_selection, compositor_submenu, compositor_option, compositor_volume,
           compositor_notice, hud_last_update, label_alpha, datetime.datetime.now().strftime("%H:%M"))
    if key != overlay["key"]:
        overlay["key"] = key
        overlay["layer"].fill((0, 0, 0, 0))
        target = screen
        screen = overlay["layer"]
        draw_overlay_menu(None)
        screen = target
    offset = round((1 - shown) * overlay_ui.SLIDE_PIXELS)
    alpha = round(255 * shown)
    screen.blit(overlay["backdrop"] if shown >= 1 else overlay["snapshot"], (0, 0))
    if shown < 1:
        backdrop = overlay["backdrop"]
        backdrop.set_alpha(alpha)
        screen.blit(backdrop, (0, 0))
        backdrop.set_alpha(None)
    overlay_scrim.set_alpha(alpha)
    screen.blit(overlay_scrim, (0, 0))
    overlay["layer"].set_alpha(alpha)
    screen.blit(overlay["layer"], (0, offset))
    scrolling = False
    state = now_playing.active(compositor_music)
    if state is not None:
        card = overlay["card"]
        draw_now_playing_card(card, state)
        card.set_alpha(alpha)
        screen.blit(card, ((SCREEN_WIDTH - card.get_width()) // 2, now_playing.CARD_TOP + offset))
        scrolling = stats_font.size(state["title"])[0] > card.get_width() - 36
    prepare_frame()
    pygame.display.flip()
    return scrolling or fade.moving or label_alpha < 255


overlay_scrim = overlay_ui.build_scrim((SCREEN_WIDTH, SCREEN_HEIGHT))


def is_overlay_toggle(event):
    if event.type == pygame.KEYDOWN:
        return event.key == pygame.K_F12
    return event.type == pygame.JOYBUTTONDOWN and button_for_event(event, joysticks) == OVERLAY_BUTTON


def show_moonlight_failure():
    global library_notice, library_notice_until
    library_notice = moonlight_support.failure_message()
    library_notice_until = pygame.time.get_ticks() + 15000
    print(f"{library_notice} (log: {moonlight_support.LOG_FILE})", file=sys.stderr)


def compositor_poll_games(announce=True):
    global compositor_active
    ended = []
    for key, session in compositor_games.items():
        status = session.process.poll()
        if status is not None:
            record_app_launch(session.item["dir"], session.elapsed())
            if status:
                print(f"Game {session.item['name']} exited with status {status}.", file=sys.stderr)
                if moonlight_support.is_moonlight(session.item) and not session.closing:
                    show_moonlight_failure()
            ended.append(key)
    for key in ended:
        del compositor_games[key]
    returned_home = False
    if ended:
        restore_audio()
    if compositor_active in ended:
        compositor_active = None
        if compositor_view != "home":
            compositor_show_home()
            returned_home = True
    if ended:
        rescan_categories()
        if announce and not returned_home and resume_sfx:
            resume_sfx.play()


def compositor_overlay_allowed():
    session = compositor_games.get(compositor_active)
    return session is not None and session.item.get("category", "").lower() != "system"


def compositor_accept_menu_event(event):
    if event.type == pygame.JOYDEVICEREMOVED:
        instance_id = event.instance_id
        compositor_menu_buttons_held.difference_update(
            key for key in tuple(compositor_menu_buttons_held) if key[0] == instance_id
        )
    elif event.type in (pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP):
        key = (getattr(event, "instance_id", getattr(event, "joy", None)), event.button)
        if event.type == pygame.JOYBUTTONUP:
            compositor_menu_buttons_held.discard(key)
        elif button_for_event(event, joysticks) == OVERLAY_BUTTON:
            if key in compositor_menu_buttons_held:
                return False
            compositor_menu_buttons_held.add(key)
    return True


def compositor_handle_events(events):
    global compositor_view
    for event in events:
        if not compositor_accept_menu_event(event):
            continue
        if compositor_view == "game" and not compositor_overlay_allowed():
            continue
        if compositor_view == "game":
            if event.type == pygame.WINDOWFOCUSGAINED and compositor_active in compositor_games:
                tree = sway_tree()
                window = window_for_pid(tree, os.getpid())
                if window is None:
                    raise RuntimeError("The launcher window was not found")
                if window_is_visible(tree, window):
                    compositor_show_overlay()
            elif event.type == pygame.JOYBUTTONDOWN and button_for_event(event, joysticks) == OVERLAY_BUTTON:
                compositor_launcher_command("scratchpad show")
                restore_audio()
                if overlay_open_sfx:
                    overlay_open_sfx.play()
            continue
        if compositor_view != "overlay":
            break
        card = now_playing_card.window
        if card is not None and getattr(event, "window", None) == card:
            continue  # Card coordinates would otherwise hit the menu's buttons.
        if event.type == pygame.WINDOWFOCUSLOST:
            if card is not None and card_has_focus(sway_tree()):
                compositor_launcher_command("focus")  # Tapping the card must not leave the menu.
                continue
            compositor_view = "game"
            continue
        overlay_handle_event(event)


def overlay_dismiss():
    if home_overlay is None:
        compositor_resume(compositor_active)
        return
    if back_sfx:
        back_sfx.play()
    close_home_overlay()


def overlay_handle_event(event):
    """Controls shared by the in-game and home overlays."""
    global compositor_selection, compositor_option, compositor_confirm_close
    global compositor_notice, compositor_slider_dragging
    action = None
    if event.type == pygame.KEYDOWN:
        if event.key == pygame.K_LEFT:
            action = "left"
        elif event.key == pygame.K_RIGHT:
            action = "right"
        elif event.key == pygame.K_UP:
            action = "up"
        elif event.key == pygame.K_DOWN:
            action = "down"
        elif event.key in (pygame.K_RETURN, pygame.K_SPACE):
            action = "select"
        elif event.key == pygame.K_ESCAPE:
            action = "back"
        elif event.key == pygame.K_F12:
            action = "resume"
    elif event.type == pygame.JOYBUTTONDOWN:
        button = button_for_event(event, joysticks)
        if button == 0:
            action = "select"
        elif button == 1:
            action = "back"
        elif button == OVERLAY_BUTTON:
            action = "resume"
        else:
            action = MUSIC_BUTTONS.get(button)
    elif event.type == pygame.JOYHATMOTION:
        if event.value[0]:
            action = "right" if event.value[0] > 0 else "left"
        elif event.value[1]:
            action = "up" if event.value[1] > 0 else "down"
    elif event.type == pygame.JOYAXISMOTION and event.axis in (0, 1):
        if abs(event.value) <= STICK_DEADZONE:
            compositor_axes_held.discard(event.axis)
        elif event.axis not in compositor_axes_held:
            if event.axis == 0:
                action = "right" if event.value > 0 else "left"
            else:
                action = "down" if event.value > 0 else "up"
            compositor_axes_held.add(event.axis)
    elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
        if compositor_submenu == 2 and compositor_slider_rect().collidepoint(event.pos):
            compositor_slider_dragging = True
            compositor_set_volume_from_mouse(event.pos[0])
            return
        for index, rect in zip(overlay_menus(), compositor_button_rects()):
            if rect.collidepoint(event.pos):
                compositor_selection = index
                closing = compositor_submenu == index
                compositor_set_submenu(None if closing else index)
                sound = back_sfx if closing else submenu_open_sfx
                if sound:
                    sound.play()
                break
        else:
            for index, rect in enumerate(compositor_option_rects()):
                if rect.collidepoint(event.pos):
                    compositor_option = index
                    action = "select"
                    break
    elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
        compositor_slider_dragging = False
    elif (event.type == pygame.MOUSEMOTION and compositor_submenu == 2
          and compositor_slider_dragging and event.buttons[0]):
        compositor_set_volume_from_mouse(event.pos[0])
    menus = overlay_menus()
    if action and action.startswith("music_"):
        compositor_music_action(action.removeprefix("music_"))
    elif action in ("left", "right"):
        if compositor_submenu == 2:
            compositor_adjust_volume(-5 if action == "left" else 5)
        elif compositor_submenu == MUSIC_MENU:
            compositor_music_action("quieter" if action == "left" else "louder")
        elif compositor_submenu is None:
            step = -1 if action == "left" else 1
            compositor_selection = menus[(menus.index(compositor_selection) + step) % len(menus)]
            compositor_confirm_close = False
            if move_sfx:
                move_sfx.play()
    elif action in ("up", "down"):
        step = -1 if action == "up" else 1
        if compositor_submenu is None:
            compositor_selection = menus[(menus.index(compositor_selection) + step) % len(menus)]
            moved = True
        else:
            count = len(COMPOSITOR_MENUS[compositor_submenu][1])
            compositor_option = (compositor_option + step) % count
            moved = count > 1
        compositor_confirm_close = False
        if moved and move_sfx:
            move_sfx.play()
    elif action == "resume":
        overlay_dismiss()
    elif action == "back":
        if compositor_confirm_close:
            compositor_confirm_close = False
            if back_sfx:
                back_sfx.play()
        elif compositor_submenu is not None:
            compositor_set_submenu(None)
            if back_sfx:
                back_sfx.play()
        else:
            overlay_dismiss()
    elif action == "select":
        if compositor_submenu == 0 and compositor_option == 0:
            compositor_resume(compositor_active)
        elif compositor_submenu is None:
            compositor_set_submenu(compositor_selection)
            if submenu_open_sfx:
                submenu_open_sfx.play()
        elif compositor_submenu == 0 and compositor_option == 1:
            compositor_show_home()
        elif compositor_submenu == MUSIC_MENU:
            compositor_music_action(MUSIC_OPTIONS[compositor_option])
            if minor_select_sfx:
                minor_select_sfx.play()
        elif compositor_submenu == 1:
            compositor_screenshot()
            if capture_sfx:
                capture_sfx.play()
        elif compositor_submenu == 0 and compositor_option == 2 and compositor_confirm_close:
            compositor_confirm_close = False
            compositor_close_game(compositor_active)
        elif compositor_submenu == 0 and compositor_option == 2:
            compositor_confirm_close = True
            if close_confirm_sfx:
                close_confirm_sfx.play()


def draw_app_modal(item, category, view, selection):
    overlay = filled_surface((SCREEN_WIDTH, SCREEN_HEIGHT), theme_color("text_on_accent", 135))
    screen.blit(overlay, (0, 0))
    panel = modal_panel
    screen.blit(panel, (225, 95))
    screen.blit(cached_icon_scale(item, (52, 52)), (246, 112))
    draw_shadow_text(screen, fit_text(item["name"], title_font, 235),
                     title_font, 313, 116, align="left")
    draw_shadow_text(screen, fit_text(item["author"], meta_font, 235),
                     meta_font, 313, 146, align="left", color=theme_color("text_muted"))
    pygame.draw.line(screen, theme_color("border"), (246, 176), (554, 176))

    if view == "menu":
        for index, (rect, label) in enumerate(zip(menu_button_rects(item), menu_options(item))):
            confirming = label == "Close Game" and modal_confirm_close
            if confirming:
                session = compositor_games[app_key(item)]
                label = "Confirm force close" if session.closing else "Confirm close game"
            elif label == "Close Game" and compositor_games[app_key(item)].closing:
                label = "Force Close Game"
            selected = index == selection
            if selected:
                pygame.draw.rect(screen, theme_color("accent_confirm") if confirming else theme_color("accent"),
                                 rect, border_radius=19)
            else:
                pygame.draw.line(screen, theme_color("border"), (rect.x + 14, rect.bottom + 3),
                                 (rect.right - 14, rect.bottom + 3))
            if selected:
                text = meta_font.render(label, True, theme_color("text_on_accent"))
                screen.blit(text, (rect.x + 20, rect.centery - text.get_height() // 2))
            else:
                draw_shadow_text(screen, label, meta_font, rect.x + 20,
                                 rect.centery - meta_font.get_height() // 2, align="left")
        hint = ("Unsaved progress may be lost" if modal_confirm_close else
                "Select an action" if can_launch(item) else "No launch command configured.")
        draw_shadow_text(screen, hint, stats_font, 246, 350, align="left", color=theme_color("text_muted"))
    else:
        stats = item["stats"]
        launches = stats["launches"]
        average = stats["total_time_seconds"] // launches if launches else 0
        for x, label, value in (
            (246, "PLAYTIME", format_playtime(stats["total_time_seconds"])),
            (356, "RUNS", str(launches)),
            (446, "AVG. SESSION", format_playtime(average)),
        ):
            draw_shadow_text(screen, label, stats_font, x, 201, align="left",
                             color=theme_color("text_muted"))
            draw_shadow_text(screen, value, cat_font, x, 225, align="left")
        draw_shadow_text(screen, fit_text(f"Category: {category}", meta_font, 308),
                         meta_font, 246, 270, align="left", color=theme_color("text_muted"))
        pygame.draw.rect(screen, theme_color("accent"), info_back_button, border_radius=19)
        text = meta_font.render("Back", True, theme_color("text_on_accent"))
        screen.blit(text, text.get_rect(center=info_back_button.center))

# ==============================================================================
# ANIMATED LAUNCH TRANSITION (Feature 4)
# ==============================================================================
launch_card = None
launch_card_started = 0
view_transition = None  # warp into or out of a system app, stepped by the main loop
home_curtain = None  # covering curtain to lift on the next home transition


def present_launch_card():
    clock.tick(30)
    # Presses made while loading must not queue up behind the launch.
    pump_curtain()
    if launch_card is not None:
        launch_card.draw(screen, pygame.time.get_ticks() - launch_card_started)
        prepare_frame()
        pygame.display.flip()


def play_launch_transition(app_item, center_x, center_y):
    global launch_card, launch_card_started
    pause_bgm()
    label = title_font.render(f"Launching {fit_text(app_item['name'], title_font, 520)}...", True, TEXT_WHITE)
    launch_card = LaunchCard(views.snapshot(screen), app_item["active_icon"], label, (center_x, center_y),
                             theme_color("surface_dark"), theme_color("accent"))
    launch_card_started = pygame.time.get_ticks()
    while pygame.time.get_ticks() - launch_card_started < LAUNCH_ZOOM_MS:
        present_launch_card()
    launch_card.draw(screen, LAUNCH_ZOOM_MS)
    prepare_frame()
    pygame.display.flip()


def drop_transition_presses():
    """Presses made while a transition plays must not act on the screen it reveals."""
    pygame.event.clear((pygame.KEYDOWN, pygame.JOYBUTTONDOWN, pygame.JOYHATMOTION,
                        pygame.MOUSEBUTTONDOWN))


def live_home_frame():
    aero.draw(screen, night=night_active(system_config))
    screen.blit(foreground, (0, 0))
    draw_home_now_playing()
    return screen


def fade_home():
    """Reveal the drawn home frame from the last system app, or after a game."""
    global home_curtain, input_lockout_until
    curtain, home_curtain = home_curtain, None
    lockout = input_lockout_until - pygame.time.get_ticks()
    home = views.snapshot(screen)
    # Keeps the background moving while it comes into focus.
    incoming = live_home_frame if foreground_key is not None else home
    if view_transition is not None:
        view_transition.reveal(incoming)
        show_transition_frame(0)  # replaces the sharp home frame just drawn
        return
    if curtain is not None:
        curtain.reveal(screen, incoming)
    else:
        play_settle(screen, home, theme_color("surface_dark"), prepare_frame,
                    fps=system_config["launcher_fps"])
    drop_transition_presses()
    if lockout > 0:
        # The reveal blocked; the lockout still has to apply to the home screen.
        input_lockout_until = pygame.time.get_ticks() + lockout


def show_transition_frame(ms):
    if view_transition.step(screen, ms):
        prepare_frame()
        pygame.display.flip()


def run_view_transition():
    """One pass of the main loop while a system app transition is playing."""
    global view_transition, last_input_time
    ms = clock.tick(system_config["launcher_fps"])
    pump_curtain()
    show_transition_frame(ms)
    last_input_time = pygame.time.get_ticks()
    if view_transition.state == TRANSITION_DONE:
        view_transition = None
        drop_transition_presses()


# ==============================================================================
# IN-PROCESS SYSTEM APPS
# ==============================================================================
active_view = None
active_view_item = None
active_view_started = 0


def report_view_error(item):
    global library_notice, library_notice_until
    traceback.print_exc()
    library_notice = f"{item['name']} stopped unexpectedly"
    library_notice_until = pygame.time.get_ticks() + 8000


def remember_launch(item):
    if library_state is not None:
        recent = dict(library_state["recent"])
        recent[app_key(item)] = time.time()
        save_library_change(dict(library_state, recent=recent), "")


def live_view_frame():
    if active_view.running:
        active_view.step([])
    active_view.draw()
    return screen


def open_view(item):
    """Warp out of home, then run a bundled system app on the launcher's screen."""
    global view_transition

    def load():
        global active_view, active_view_item, active_view_started, foreground_key
        global home_warp_pending
        remember_launch(item)
        visual_preview.update(None, pygame.time.get_ticks())
        visual_preview.clear()
        release_memory()
        foreground_key = None
        view = None
        try:
            view = views.load_view(item["view"])(screen, MenuSounds())
            view.draw()
        except Exception:
            report_view_error(item)
            if view is not None:
                view.close()
            home_warp_pending = True
            return
        active_view, active_view_item, active_view_started = view, item, time.time()
        view_transition.reveal(live_view_frame)

    # Nothing slow may happen here: the warp has to start on the next frame.
    pause_bgm()
    view_transition = Transition(views.snapshot(screen), load)


def close_view():
    """Sound and warp first; the app is only shut down behind the blurred frame."""
    global view_transition
    if active_view.sounds.back:
        active_view.sounds.back.stop()  # the app may have just played it for this press
    if back_sfx:
        back_sfx.play()

    def load():
        global active_view
        view, active_view = active_view, None
        try:
            view.close()
        except Exception:
            report_view_error(active_view_item)
        record_app_launch(active_view_item["dir"], time.time() - active_view_started)
        # These replace or end the process, which would cut the sound off.
        if view.exit_code in (75, RESTART_LAUNCHER_EXIT, CLOSE_LAUNCHER_EXIT) and back_sfx:
            deadline = pygame.time.get_ticks() + round(back_sfx.get_length() * 1000)
            while back_sfx.get_num_channels() and pygame.time.get_ticks() < deadline:
                pygame.time.wait(10)
        if active_view_item["name"].strip().lower() == "settings":
            apply_settings_exit(view.exit_code)
        refresh_after_app(lockout_ms=200)
        if view.exit_code == CLOSE_LAUNCHER_EXIT:
            music.stop()
            pygame.quit()
            sys.exit(CLOSE_LAUNCHER_EXIT)

    view_transition = Transition(views.snapshot(screen), load)


def release_active_view():
    """Stop anything a view still owns, such as the web server, on the way out."""
    global active_view
    view, active_view = active_view, None
    if view is not None:
        view.close()


def apply_settings_exit(code):
    global wizard_requested, library_notice, library_notice_until
    if code in (75, RESTART_LAUNCHER_EXIT):
        if code == 75:
            os.environ["SLABZERO_UPDATED"] = "1"
        else:
            os.environ.pop("SLABZERO_UPDATED", None)
        os.execv(sys.executable, [sys.executable, os.path.join(BASE_DIR, "launcher.py")])
    if code == 76:
        wizard_requested = True
    if code == 77:
        library_notice = ("Enable protected updates once over SSH: "
                          "./install.sh --enable-device-updates")
        library_notice_until = pygame.time.get_ticks() + 15000
        print(library_notice, file=sys.stderr)


def refresh_after_app(lockout_ms=500):
    """Pick up settings, content and statistics an app may have changed."""
    global STICK_DEADZONE, SYSTEM_BRIGHTNESS, IDLE_BLANK_MS, is_blanked, is_dimmed, is_screensaver
    global last_input_time, joysticks, current_time, hud_last_update, hover_start_time, preview_tried
    global sleep_idle_since, home_warp_pending, active_held_dir, raw_direction, action, input_lockout_until
    if os.path.exists(CONFIG_FILE):
        try:
            system_config.update(load_settings(CONFIG_FILE))
            STICK_DEADZONE = system_config["deadzone"]
            SYSTEM_BRIGHTNESS = system_config["brightness"]
            IDLE_BLANK_MS = system_config["sleep_timeout"] * 60000 if system_config["sleep_timeout"] > 0 else float('inf')
        except (OSError, ValueError) as error:
            print(f"Cannot reload launcher settings: {error}", file=sys.stderr)

    apply_hardware_brightness(SYSTEM_BRIGHTNESS)
    is_blanked = is_dimmed = is_screensaver = False
    last_input_time = sleep_idle_since = pygame.time.get_ticks()

    reload_button_preferences()
    joysticks = refresh_joysticks([])
    compositor_menu_buttons_held.clear()

    rescan_categories()
    update_hud_stats()
    current_time = pygame.time.get_ticks()
    hud_last_update = current_time
    hover_start_time = current_time
    preview_tried = False
    home_warp_pending = True

    joysticks = refresh_joysticks(joysticks, pygame.event.get())
    active_held_dir = None
    raw_direction = None
    action = None
    input_lockout_until = pygame.time.get_ticks() + lockout_ms


def present_home_frame():
    global home_warp_pending
    if home_warp_pending:
        home_warp_pending = False
        if wizard is None and not wizard_requested:
            resume_home_audio()  # Resume sound and music start together.
        else:
            start_bgm()
        fade_home()
    else:
        prepare_frame()
        pygame.display.flip()


def close_games():
    """Stop every running game before sleeping."""
    sessions = list(compositor_games.values())
    for force in (False, True):
        for session in sessions:
            try:
                session.close(force=force)
            except OSError as error:
                print(f"Cannot stop {session.item['name']}: {error}", file=sys.stderr)
        deadline = time.monotonic() + 5
        while (any(session.process.poll() is None for session in sessions)
               and time.monotonic() < deadline):
            time.sleep(0.05)
    for session in sessions:
        record_app_launch(session.item["dir"], session.elapsed())
    compositor_games.clear()


def enter_deep_sleep():
    """Close everything and replace the launcher with the small wake-up waiter."""
    print("Sleep timeout reached; closing everything", file=sys.stderr, flush=True)
    if active_view is not None:
        record_app_launch(active_view_item["dir"], time.time() - active_view_started)
        try:
            release_active_view()
        except Exception:
            traceback.print_exc()
    close_games()
    capture_controllers(False, joysticks)
    game_input.close()
    now_playing_card.close()
    music.stop()
    try:
        file_drop.stop()
    except (OSError, ValueError, RuntimeError) as error:
        print(error, file=sys.stderr)
    if is_dimmed:
        apply_hardware_brightness(SYSTEM_BRIGHTNESS)
    pygame.quit()
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, os.path.join(BASE_DIR, "helpers", "deep_sleep.py")])

# ==============================================================================
# MAIN EVENT LOOP
# ==============================================================================
running = True
display_power = DisplayPower()
atexit.register(display_power.wake)
atexit.register(release_active_view)
wake_filter = WakeInputFilter(STICK_DEADZONE)
overlay_repeat = HeldRepeat()
# Sleep counts real input only; last_input_time is also held fresh inside apps.
sleep_idle_since = pygame.time.get_ticks()
game_input = InputActivity()


def terminate_launcher(signum, frame):
    music.stop()
    raise SystemExit(128 + signum)


signal.signal(signal.SIGTERM, terminate_launcher)
signal.signal(signal.SIGINT, terminate_launcher)
startup_music_pending = True
frame_rate = system_config["launcher_fps"]
foreground = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
foreground_key = None
modal_panel = rounded_panel((350, 290), theme_color("surface_dark", 235),
                            theme_color("border", 145), 24).copy()
pygame.draw.rect(modal_panel, theme_color("surface_light", 30), (2, 2, 346, 74), border_radius=22)
pygame.draw.rect(modal_panel, theme_color("border", 145), modal_panel.get_rect(), width=1, border_radius=24)
home_now_playing_rect = None


def draw_home_now_playing():
    """Draw the current track in the top bar; drawn per frame so long text can scroll."""
    global frame_rate
    compositor_refresh_music()
    state = now_playing.active(compositor_music)
    if state is None or home_now_playing_rect is None or modal_view or critical_warning or is_dimmed:
        return
    if now_playing.draw(screen, home_now_playing_rect, state, stats_font, stats_font,
                        pygame.time.get_ticks()):
        frame_rate = max(frame_rate, min(30, system_config["launcher_fps"]))


last_overlay_key = None
blank_presented = False
charging_glows = {}
for alpha in range(35, 76):
    glow = pygame.Surface((42, 26), pygame.SRCALPHA)
    pygame.draw.ellipse(glow, theme_color("charge_glow", alpha), glow.get_rect())
    charging_glows[alpha] = glow
if IS_COMPOSITOR and moonlight_support.take_direct_status():
    show_moonlight_failure()
home_toggle_requested = False
while running:
    home_toggle_requested = False  # A request never outlives the frame that made it.
    if view_transition is not None and not view_transition.awaiting_reveal:
        try:
            run_view_transition()
        except Exception:
            # Only a live view can fail here; leave it rather than the launcher.
            if active_view is None:
                raise
            report_view_error(active_view_item)
            close_view()
        continue
    # A game owns the screen: wake only to check for exit, the overlay button and signals.
    game_in_front = IS_COMPOSITOR and compositor_view == "game"
    if not game_in_front:
        game_input.close()  # Must precede the grab, which takes every evdev handle we hold.
    if IS_COMPOSITOR:
        capture_controllers(bool(compositor_games) and not game_in_front, joysticks)
    if game_in_front:
        if pygame.mixer.get_init() and not pygame.mixer.get_busy():
            release_audio()
        time.sleep(GAME_WAIT_SECONDS)
    else:
        restore_audio()
        clock.tick(frame_rate)
    current_time = pygame.time.get_ticks()

    if IS_COMPOSITOR:
        try:
            compositor_poll_games()
            compositor_update_audio()
            if compositor_screenshot_requested:
                compositor_screenshot_requested = False
                compositor_screenshot()
                restore_audio()
                if capture_sfx:
                    capture_sfx.play()
            if compositor_toggle_requested:
                compositor_toggle_requested = False
                if critical_warning:
                    pass
                elif compositor_view == "home":
                    home_toggle_requested = True
                elif compositor_view == "game" and compositor_overlay_allowed():
                    compositor_launcher_command("scratchpad show")
                    restore_audio()
                    if overlay_open_sfx:
                        overlay_open_sfx.play()
                elif compositor_view == "overlay":
                    compositor_resume(compositor_active)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            compositor_failure(error)
    if modal_view == "menu":
        modal_item = categories[cat_idx]["items"][item_indices[cat_idx]]
        options = menu_options(modal_item)
        modal_selection = min(modal_selection, len(options) - 1)
        if "Close Game" not in options:
            modal_confirm_close = False
    
    if home_warp_pending or current_time - hud_last_update > (10000 if game_in_front else 4000):
        update_hud_stats()
        hud_last_update = current_time
        if bgm_yielded_to_music and active_view is None and not (IS_COMPOSITOR and compositor_view != "home"):
            start_bgm()  # Menu music returns once the player pauses or finishes.
        if not is_low_battery(battery, system_config.get("critical_battery", 3)):
            critical_dismissed = False
            critical_warning = False
        elif not critical_dismissed:
            critical_warning = True
            if is_screensaver or is_blanked or is_dimmed:
                if is_blanked:
                    display_power.wake()
                else:
                    apply_hardware_brightness(SYSTEM_BRIGHTNESS)
                is_screensaver = is_blanked = is_dimmed = False
                last_input_time = current_time

    if IS_COMPOSITOR:
        try:
            if critical_warning and critical_previous_view is None and compositor_view in ("game", "overlay"):
                previous = compositor_view
                if previous == "game":
                    compositor_launcher_command("scratchpad show")
                compositor_launcher_command(
                    "floating enable, opacity 0.9, resize set width 800 height 480, move position 0 0, focus"
                )
                critical_previous_view = (previous, compositor_selection, compositor_submenu,
                                          compositor_option, compositor_confirm_close)
                compositor_view = "critical"
            elif not critical_warning and critical_previous_view is not None:
                previous, selection, submenu, option, confirm_close = critical_previous_view
                if compositor_active in compositor_games:
                    if previous == "game":
                        compositor_resume(compositor_active)
                    else:
                        compositor_show_overlay()
                        compositor_selection, compositor_submenu = selection, submenu
                        compositor_option, compositor_confirm_close = option, confirm_close
                        if submenu is not None:
                            height = compositor_overlay_height(submenu)
                            compositor_launcher_command(f"resize set width 800 height {height}")
                else:
                    compositor_show_home()
                critical_previous_view = None
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            compositor_failure(error)

    if power_request is not None and power_request.poll() is not None:
        _, error = power_request.communicate()
        if power_request.returncode:
            library_notice = f"Shutdown failed: {error.strip() or 'request rejected'}"
            library_notice_until = current_time + 7000
            start_bgm()
        power_request = None

    action = None
    input_detected = False
    clicked_icon = None

    # --- 1. EVENT POLLING & WAKE LOGIC ---
    input_locked = current_time < input_lockout_until
    events = pygame.event.get()
    wake_filter.deadzone = STICK_DEADZONE
    wake_event = None
    if is_blanked:
        wake_event = next((event for event in events if wake_filter.wakes(event, current_time)), None)
    if wake_event is not None:
        print(f"Display woken by {pygame.event.event_name(wake_event.type)} {wake_event.dict}",
              file=sys.stderr, flush=True)
        display_power.wake()
        if is_screensaver and resume_sfx:
            resume_sfx.play()
        is_screensaver = is_dimmed = is_blanked = False
        last_input_time = current_time
        active_held_dir = None
        events = wake_filter.consume_wake_events(events)
    elif is_blanked:
        events = wake_filter.without_input(events)
    else:
        events = wake_filter.filter(events)
    frame_rate = activity_frame_rate(system_config, last_input_time, current_time)
    active_events = any(meaningful_input(event, STICK_DEADZONE) for event in events)
    if active_events or home_warp_pending or startup_music_pending:
        frame_rate = system_config["launcher_fps"]
    if active_events:
        last_input_time = current_time
    joysticks = refresh_joysticks(joysticks, events)
    # A game's input only shows up in evdev; if that is unreadable, never cut a game off.
    if (active_events or wake_event is not None or critical_warning or wizard is not None
            or power_request is not None or getattr(active_view, "future", None) is not None
            or game_in_front and (game_input.poll() or not game_input.devices)):
        sleep_idle_since = current_time
    elif current_time - sleep_idle_since >= IDLE_BLANK_MS and can_wake():
        enter_deep_sleep()
    if input_locked:
        if IS_COMPOSITOR:
            for event in events:
                compositor_accept_menu_event(event)
        last_input_time = current_time
        events = []
    if wizard_requested and wizard is None and not critical_warning:
        wizard_requested = False
        try:
            from src.setup_wizard import SetupWizard
            wizard = SetupWizard(categories, CONFIG_FILE, LIBRARY_FILE)
        except (OSError, ValueError, ImportError) as error:
            library_notice = f"Setup unavailable: {error}"
            library_notice_until = current_time + 10000
            print(library_notice, file=sys.stderr)
    if wizard is not None and not critical_warning:
        frame_rate = system_config["launcher_fps"]
        visual_preview.update(None, current_time)
        last_input_time = current_time
        wizard.poll(joysticks)
        for event in events:
            if event.type == pygame.QUIT:
                running = False
            else:
                wizard.event(event, joysticks)
        if wizard.done:
            system_config.update(wizard.settings)
            STICK_DEADZONE = system_config["deadzone"]
            library_state = wizard.library
            wizard.close()
            wizard = None
            rescan_categories()
            for index, category in enumerate(categories):
                match = next((i for i, item in enumerate(category["items"])
                              if app_key(item) == system_config.get("default_app")), None)
                if match is not None:
                    cat_idx, item_indices[index] = index, match
                    break
        else:
            aero.draw(screen, night=night_active(system_config))
            wizard.draw(screen, meta_font, stats_font, title_font, joysticks)
            if home_warp_pending:
                present_home_frame()
            else:
                prepare_frame()
                pygame.display.flip()
        continue
    if IS_COMPOSITOR and compositor_view != "overlay":
        now_playing_card.close()
    if active_view is not None and not critical_warning:
        last_input_time = current_time
        foreground_key = None
        failed = False
        try:
            frame_rate = active_view.rate(events)
            active_view.step(events)
            if active_view.running:
                active_view.draw()
                prepare_frame()
                pygame.display.flip()
        except Exception:
            report_view_error(active_view_item)
            failed = True
        if failed or not active_view.running:
            close_view()
        continue
    if IS_COMPOSITOR and compositor_view != "home" and not critical_warning:
        visual_preview.update(None, current_time)
        last_input_time = current_time
        if compositor_view == "overlay":
            events = [*events, *overlay_repeat.events(joysticks, STICK_DEADZONE)]
        try:
            compositor_handle_events(events)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            compositor_failure(error)
        if compositor_view != "overlay":
            last_overlay_key = None
        if compositor_view == "overlay" and compositor_active in compositor_games:
            session = compositor_games[compositor_active]
            music_key = None
            if compositor_submenu == MUSIC_MENU:
                compositor_refresh_music()
                if compositor_music:
                    music_key = tuple(compositor_music[name] for name in ("status", "url", "title", "volume"))
            overlay_key = (music_key, compositor_active, compositor_selection, compositor_submenu, compositor_option,
                           compositor_confirm_close, compositor_volume, compositor_notice,
                           session.closing, int(session.elapsed()) // 60, hud_last_update,
                           overlay_label_alpha(), datetime.datetime.now().strftime("%H:%M"))
            if overlay_key != last_overlay_key or any(
                event.type in (pygame.WINDOWEXPOSED, pygame.WINDOWSIZECHANGED) for event in events
            ):
                compositor_present_overlay()
                last_overlay_key = overlay_key
            if overlay_fade_in:
                overlay_fade_in = False
                compositor_fade_overlay(opening=True)
            compositor_show_now_playing()
        continue
    if home_warp_pending or startup_music_pending or critical_warning:
        close_home_overlay(immediate=True)
    if home_overlay is None and not (critical_warning or is_screensaver or is_blanked):
        # The press that opens the overlay must not also reach the carousel.
        for index, event in enumerate(events):
            if compositor_accept_menu_event(event) and is_overlay_toggle(event):
                home_toggle_requested = True
                events = events[index + 1:]
                break
    if home_toggle_requested:
        home_toggle_requested = False
        if home_overlay is not None:
            if home_overlay["fade"].opening:
                overlay_dismiss()
            else:
                home_overlay["fade"].open(current_time)
        elif not (critical_warning or is_screensaver or is_blanked):
            if is_dimmed:
                apply_hardware_brightness(SYSTEM_BRIGHTNESS)
                is_dimmed = False
            last_input_time = current_time
            active_held_dir = None
            open_home_overlay()
    if home_overlay is not None:
        if home_overlay["fade"].opening and current_time - last_input_time >= OVERLAY_IDLE_CLOSE_MS:
            close_home_overlay()  # Normal dim and sleep timers resume once it is gone.
        for event in [*events, *overlay_repeat.events(joysticks, STICK_DEADZONE)]:
            accepted = compositor_accept_menu_event(event)
            if event.type == pygame.QUIT:
                if IS_COMPOSITOR and compositor_games:
                    compositor_failure(RuntimeError("Close running games before exiting the launcher"))
                else:
                    running = False
            elif accepted and home_overlay is not None and home_overlay["fade"].opening:
                try:
                    overlay_handle_event(event)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, pygame.error) as error:
                    compositor_failure(error)
        if home_overlay is not None and present_home_overlay(current_time):
            frame_rate = max(frame_rate, min(30, system_config["launcher_fps"]))
        continue
    for event in events:
        if IS_COMPOSITOR and not compositor_accept_menu_event(event):
            continue
        if event.type == pygame.QUIT:
            if IS_COMPOSITOR and compositor_games:
                compositor_failure(RuntimeError("Close running games before exiting the launcher"))
            else:
                running = False
        
        if event.type in (pygame.KEYDOWN, pygame.JOYBUTTONDOWN, pygame.JOYHATMOTION,
                          pygame.MOUSEBUTTONDOWN):
            input_detected = True
        elif event.type == pygame.JOYAXISMOTION:
            if abs(event.value) > STICK_DEADZONE:
                input_detected = True

        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_RETURN, pygame.K_SPACE): action = "SELECT"
            elif event.key == pygame.K_ESCAPE: action = "BACK"
            elif event.key == pygame.K_RIGHT: action = "RIGHT"
            elif event.key == pygame.K_LEFT: action = "LEFT"
            elif event.key == pygame.K_DOWN: action = "DOWN"
            elif event.key == pygame.K_UP: action = "UP"
        elif event.type == pygame.JOYBUTTONDOWN:
            button = button_for_event(event, joysticks)
            if button == 0: action = "SELECT"
            elif button == 1: action = "BACK"
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            if critical_warning:
                if pygame.Rect(185, 250, 200, 45).collidepoint(event.pos):
                    critical_selection, action = 0, "SELECT"
                elif pygame.Rect(400, 250, 230, 45).collidepoint(event.pos):
                    critical_selection, action = 1, "SELECT"
            elif modal_view == "menu":
                item = categories[cat_idx]["items"][item_indices[cat_idx]]
                for index, rect in enumerate(menu_button_rects(item)):
                    if rect.collidepoint(event.pos):
                        if index != modal_selection:
                            modal_confirm_close = False
                        modal_selection = index
                        action = "SELECT"
                        break
            elif modal_view == "info":
                if info_back_button.collidepoint(event.pos):
                    action = "BACK"
            else:
                for rect, category_index, item_index in reversed(icon_hitboxes):
                    if rect.collidepoint(event.pos):
                        clicked_icon = (category_index, item_index)
                        action = "SELECT"
                        break

    # Directional Hold State
    raw_direction = None
    keys = pygame.key.get_pressed()
    # While asleep only wake events count, not polled stick positions.
    direction_locked = input_locked or wake_filter.blocks_direction or is_blanked
    if not direction_locked and keys[pygame.K_RIGHT]: raw_direction = "RIGHT"; input_detected = True
    elif not direction_locked and keys[pygame.K_LEFT]: raw_direction = "LEFT"; input_detected = True
    elif not direction_locked and keys[pygame.K_DOWN]: raw_direction = "DOWN"; input_detected = True
    elif not direction_locked and keys[pygame.K_UP]: raw_direction = "UP"; input_detected = True

    if not direction_locked and not raw_direction and joysticks:
        for joy in joysticks:
            if joy.get_numhats() > 0:
                hx, hy = joy.get_hat(0)
                if hx == 1: raw_direction = "RIGHT"
                elif hx == -1: raw_direction = "LEFT"
                elif hy == -1: raw_direction = "DOWN"
                elif hy == 1: raw_direction = "UP"
                if raw_direction: break

    if not direction_locked and not raw_direction and joysticks:
        for joy in joysticks:
            if joy.get_numaxes() >= 2:
                ax_x = joy.get_axis(0)
                ax_y = joy.get_axis(1)
                if abs(ax_x) > STICK_DEADZONE or abs(ax_y) > STICK_DEADZONE:
                    if abs(ax_x) > abs(ax_y):
                        raw_direction = "RIGHT" if ax_x > 0 else "LEFT"
                    else:
                        raw_direction = "DOWN" if ax_y > 0 else "UP"
                    break

    # Screen Wake & Screensaver Reset
    if input_detected:
        last_input_time = current_time
        if is_screensaver or is_dimmed or is_blanked:
            if is_screensaver and resume_sfx:
                resume_sfx.play()
            apply_hardware_brightness(SYSTEM_BRIGHTNESS)
            is_screensaver = False
            is_dimmed = False
            is_blanked = False
            action = None
            clicked_icon = None
            raw_direction = None
            active_held_dir = None

    # Hold-to-Scroll Processing
    if raw_direction:
        if raw_direction != active_held_dir:
            active_held_dir = raw_direction
            dir_press_start_time = current_time
            last_repeat_time = current_time
            action = raw_direction
        else:
            time_held = current_time - dir_press_start_time
            if time_held >= REPEAT_INITIAL_DELAY:
                if current_time - last_repeat_time >= REPEAT_RATE:
                    action = raw_direction
                    last_repeat_time = current_time
    else:
        active_held_dir = None

    if clicked_icon is not None and action == "SELECT":
        cat_idx, item_indices[clicked_icon[0]] = clicked_icon
    current_cat_items = categories[cat_idx]["items"]

    # --- 2. IDLE & SCREENSAVER TIMERS (Feature 9) ---
    idle_ms = current_time - last_input_time
    if critical_warning:
        last_input_time = current_time
    elif idle_ms >= IDLE_BLANK_MS and not is_blanked:
        if is_dimmed:
            apply_hardware_brightness(SYSTEM_BRIGHTNESS)
        wake_filter.arm(current_time, joysticks)
        display_power.sleep()
        is_blanked = True
        is_dimmed = True
    elif idle_ms > SCREENSAVER_IDLE_MS and not is_screensaver and not is_blanked:
        screensaver_snapshot = screen.copy()
        screensaver_start = current_time
        apply_hardware_brightness(SYSTEM_BRIGHTNESS)
        is_dimmed = False
        is_screensaver = True
    elif idle_ms > IDLE_DIM_MS and not is_dimmed and not is_blanked and not is_screensaver:
        apply_hardware_brightness(15)
        is_dimmed = True

    # --- 3. ACTION EXECUTION ---
    if critical_warning and action:
        if action in ("LEFT", "RIGHT"):
            critical_selection = 1 - critical_selection
        elif action == "BACK" or (action == "SELECT" and critical_selection == 1):
            if back_sfx:
                back_sfx.play()
            critical_warning = False
            critical_dismissed = True
        elif action == "SELECT" and critical_selection == 0 and power_request is None:
            if select_sfx:
                select_sfx.play()
            pause_bgm()
            music.stop()
            show_transition_screen("Shutting down", "Closing the launcher", sound=shutdown_sfx)
            hide_terminal_console()
            try:
                power_request = subprocess.Popen(["sudo", "-n", "/usr/bin/systemctl", "poweroff"],
                                                 stdout=subprocess.DEVNULL,
                                                 stderr=subprocess.PIPE, text=True)
            except OSError as error:
                library_notice = f"Shutdown failed: {error}"
                library_notice_until = current_time + 7000
                start_bgm()
        action = None

    if action == "BACK" and not modal_view:
        action = None

    if action and not is_screensaver:
        if preview_channel and preview_channel.get_busy():
            preview_channel.stop()
        if pygame.mixer.get_init():
            pygame.mixer.music.set_volume(sfx_volumes["bgm"])
        hover_start_time = current_time
        preview_tried = False

        if action in ["UP", "DOWN", "LEFT", "RIGHT"] and move_sfx:
            move_sfx.play()

        if modal_view:
            if action == "BACK":
                if back_sfx:
                    back_sfx.play()
                modal_confirm_close = False
                modal_view = "menu" if modal_view == "info" else None
            elif modal_view == "info" and action == "SELECT":
                if back_sfx:
                    back_sfx.play()
                modal_view = "menu"
            elif modal_view == "menu":
                item = current_cat_items[item_indices[cat_idx]]
                options = menu_options(item)
                if action in ("LEFT", "UP"):
                    modal_confirm_close = False
                    modal_selection = (modal_selection - 1) % len(options)
                elif action in ("RIGHT", "DOWN"):
                    modal_confirm_close = False
                    modal_selection = (modal_selection + 1) % len(options)
                elif action == "SELECT":
                    selected_option = options[modal_selection]
                    if modal_selection == 0:
                        sound = None if app_key(item) in compositor_games else select_sfx
                    elif selected_option == "Cancel":
                        sound = back_sfx
                    elif selected_option == "Close Game":
                        sound = None
                    else:
                        sound = minor_select_sfx
                    if sound:
                        sound.play()
                    if modal_selection == 0:
                        if can_launch(current_cat_items[item_indices[cat_idx]]):
                            modal_view = None
                            action = "LAUNCH"
                    elif selected_option == "Close Game":
                        if modal_confirm_close:
                            modal_confirm_close = False
                            try:
                                compositor_close_game(app_key(item))
                            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                                compositor_failure(error)
                        else:
                            modal_confirm_close = True
                            if close_confirm_sfx:
                                close_confirm_sfx.play()
                    elif selected_option == "App Info":
                        modal_view = "info"
                    elif selected_option in ("Add to Favorites", "Remove Favorite"):
                        if library_state is not None:
                            favorites = list(library_state["favorites"])
                            key = app_key(item)
                            if key in favorites:
                                favorites.remove(key)
                                message = "Removed from Favorites"
                            else:
                                favorites.append(key)
                                message = "Added to Favorites"
                            new_state = dict(library_state, favorites=favorites)
                            if save_library_change(new_state, message):
                                rescan_categories()
                                modal_view = None
                    else:
                        modal_view = None
            if action != "LAUNCH":
                action = None

        if action == "RIGHT" and current_cat_items:
            item_indices[cat_idx] = (item_indices[cat_idx] + 1) % len(current_cat_items)
        elif action == "LEFT" and current_cat_items:
            item_indices[cat_idx] = (item_indices[cat_idx] - 1) % len(current_cat_items)
        elif action == "DOWN":
            cat_idx = (cat_idx + 1) % len(categories)
        elif action == "UP":
            cat_idx = (cat_idx - 1) % len(categories)
        elif action == "SELECT" and current_cat_items:
            selected = current_cat_items[item_indices[cat_idx]]
            if os.path.abspath(selected["dir"]) == os.path.join(CONTENT_DIR, "System", "settings"):
                if select_sfx:
                    select_sfx.play()
                action = "LAUNCH"
            else:
                modal_view = "menu"
                modal_selection = 0
                modal_confirm_close = False
                if minor_select_sfx: minor_select_sfx.play()
        if action == "LAUNCH" and current_cat_items:
            app_to_run = current_cat_items[item_indices[cat_idx]]

            # Intercept internal launcher actions before spawning subprocesses.
            target_name = app_to_run.get("name", "").strip().lower()
            if target_name in system_actions:
                if IS_COMPOSITOR and compositor_games:
                    compositor_failure(RuntimeError("Close running games before exiting the launcher"))
                    continue
                print(f"[SYSTEM] Exiting launcher via {app_to_run['name']}...")
                if pygame.mixer.get_init():
                    pygame.mixer.music.stop()
                if target_name in {"restart", "reboot"}:
                    show_transition_screen("Restart requested", "Closing the launcher", sound=shutdown_sfx)
                elif target_name in {"shut down", "shutdown"}:
                    show_transition_screen("Shutting down", "Closing the launcher", sound=shutdown_sfx)
                else:
                    show_transition_screen("Goodbye", "Closing the launcher", sound=shutdown_sfx)
                if target_name != "exit":
                    try:
                        hide_terminal_console()
                        request_system_power(target_name)
                    except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as error:
                        library_notice = f"Power action failed: {error}"
                        library_notice_until = pygame.time.get_ticks() + 7000
                        print(library_notice, file=sys.stderr)
                        start_bgm()
                        continue
                music.stop()
                pygame.quit()
                sys.exit(0)

            if app_to_run["exec"]:
                is_system = app_to_run.get("category", "").lower() == "system"
                is_gallery = os.path.normcase(os.path.abspath(app_to_run["dir"])) == os.path.normcase(
                    os.path.join(CONTENT_DIR, "System", "gallery")
                )
                if IS_COMPOSITOR and compositor_games and is_system and not is_gallery:
                    compositor_failure(RuntimeError("Close running games before opening system apps"))
                    continue
                if app_to_run.get("view"):
                    open_view(app_to_run)
                    continue
                center_x = SCREEN_WIDTH // 3
                center_y = SCREEN_HEIGHT // 2
                compositor_game = IS_COMPOSITOR and (not is_system or is_gallery)
                direct_drm = (IS_COMPOSITOR and moonlight_support.is_moonlight(app_to_run)
                              and system_config["moonlight"]["direct_drm"])
                # Run Animated Launch Transition (Feature 4)
                visual_preview.update(None, current_time)
                # Under the compositor games get the loading curtain instead.
                if not compositor_game or direct_drm:
                    play_launch_transition(app_to_run, center_x, center_y)
                    remember_launch(app_to_run)
                # Hand the RAM to the app; previews reload lazily on return.
                visual_preview.clear()
                views.font.cache_clear()
                if not compositor_game:
                    release_memory()

                if direct_drm:
                    reason = moonlight_support.direct_unavailable_reason()
                    if reason is None and compositor_games:
                        reason = "close running games first"
                    if reason is None:
                        try:
                            moonlight_support.request_direct_stream()
                        except OSError as error:
                            reason = str(error)
                    if reason is None:
                        show_transition_screen("Starting stream", "Switching to direct display")
                        music.stop()
                        pygame.quit()
                        sys.exit(DIRECT_STREAM_EXIT)
                    library_notice = f"Using SDL, Direct DRM unavailable: {reason}"
                    library_notice_until = pygame.time.get_ticks() + 10000
                    print(library_notice, file=sys.stderr)

                if compositor_game:
                    try:
                        compositor_launch(app_to_run)
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                        compositor_failure(error)
                        home_warp_pending = True
                    finally:
                        # Saved afterwards so the write cannot delay the curtain.
                        if not direct_drm:
                            remember_launch(app_to_run)
                    continue

                preserve_display = (
                    IS_COMPOSITOR and is_system and not is_gallery
                    and bool(os.environ.get("SWAYSOCK"))
                )
                if preserve_display:
                    try:
                        compositor_launcher_command("move scratchpad")
                    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                        compositor_failure(error)
                        preserve_display = False
                        pygame.display.quit()
                else:
                    pygame.display.quit()
                target_cwd = app_to_run["dir"] if app_to_run.get("dir") else BASE_DIR

                launch_epoch = time.time()
                try:
                    env = os.environ.copy()
                    if is_system:
                        env["SLABZERO_LAUNCHER_PARENT"] = "1"
                    result = subprocess.run(app_to_run["exec"], shell=True, cwd=target_cwd, env=env)
                    if moonlight_support.is_moonlight(app_to_run) and result.returncode:
                        show_moonlight_failure()
                    if is_system and target_name == "settings":
                        apply_settings_exit(result.returncode)
                finally:
                    if preserve_display:
                        try:
                            compositor_launcher_command(
                                "move container to workspace current, floating enable, "
                                "opacity 1, resize set width 800 height 480, "
                                "move position 0 0, focus"
                            )
                        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                            compositor_failure(error)
                    else:
                        pygame.display.init()
                        if IS_EMBEDDED:
                            display_surface = pygame.display.set_mode(
                                (SCREEN_WIDTH, SCREEN_HEIGHT), pygame.FULLSCREEN
                            )
                        else:
                            display_surface = pygame.display.set_mode(
                                (SCREEN_WIDTH, SCREEN_HEIGHT), pygame.RESIZABLE if IS_COMPOSITOR else 0
                            )
                        pygame.mouse.set_visible(False)
                        pygame.display.set_caption("Slab Zero - OS Environment")
                    screen.fill(theme_color("surface_dark"))
                    prepare_frame()
                    pygame.display.flip()

                    # Record Session Playtime & Launches (Feature 15)
                    session_duration = time.time() - launch_epoch
                    record_app_launch(app_to_run["dir"], session_duration)

                    pygame.joystick.quit()
                    pygame.joystick.init()
                    refresh_after_app()
                if is_system and target_name == "settings" and result.returncode == CLOSE_LAUNCHER_EXIT:
                    music.stop()
                    pygame.quit()
                    sys.exit(CLOSE_LAUNCHER_EXIT)

    # Audio Preview Trigger
    if preview_channel and not modal_view and not is_blanked and not is_dimmed and not is_screensaver and not preview_tried:
        if current_time - hover_start_time > 1500 and not preview_channel.get_busy():
            preview_tried = True
            cur_item = categories[cat_idx]["items"][item_indices[cat_idx]]
            for ext in [] if music.is_playing() else [".ogg", ".mp3", ".wav"]:
                p_file = os.path.join(cur_item["dir"], f"preview{ext}")
                if os.path.exists(p_file):
                    try:
                        pygame.mixer.music.set_volume(sfx_volumes["bgm"] * (0.08 / 0.35))
                        snd = pygame.mixer.Sound(p_file)
                        preview_channel.play(snd)
                    except (OSError, pygame.error) as error:
                        print(f"Preview audio unavailable: {p_file}: {error}", file=sys.stderr)
                    break

    # --------------------------------------------------------------------------
    # PHYSICS & RENDERING PIPELINE
    # --------------------------------------------------------------------------
    if is_blanked:
        visual_preview.update(None, current_time)
        if not blank_presented:
            screen.fill(theme_color("text_on_accent"))
            prepare_frame()
            pygame.display.flip()
            blank_presented = True
        continue
    if blank_presented:
        blank_presented = False
        foreground_key = None

    # --- SCREENSAVER RENDER BRANCH (Feature 9) ---
    if is_screensaver:
        visual_preview.update(None, current_time)
        aero.draw(screen, charging=bool(external_power or (battery and (battery["external_power"] or
                  battery["status"].lower() == "charging"))), night=night_active(system_config))
        clock_panel = rounded_panel((210, 70), theme_color("surface", 120), theme_color("glass", 140), 18)
        screen.blit(clock_panel, (295, 200))
        draw_shadow_text(screen, datetime.datetime.now().strftime("%H:%M"), title_font, 400, 221)
        draw_shadow_text(screen, "Press any button to resume", meta_font, SCREEN_WIDTH // 2, SCREEN_HEIGHT - 35, align="center", color=theme_color("text_muted"))
        if screensaver_snapshot is not None:
            frame_rate = system_config["launcher_fps"]
            alpha = max(0, 255 - int((current_time - screensaver_start) * 255 / 1000))
            if alpha:
                screensaver_snapshot.set_alpha(alpha)
                screen.blit(screensaver_snapshot, (0, 0))
            else:
                screensaver_snapshot = None

        prepare_frame()
        pygame.display.flip()
        continue

    # Standard Launcher Rendering
    center_x = SCREEN_WIDTH // 3
    center_y = SCREEN_HEIGHT // 2

    prev_scroll_x = row_scroll_x[cat_idx]
    prev_scroll_y = scroll_y
    # Preserve the original 60 FPS scrolling duration at the chosen frame rate.
    scroll_step = 1 - (1 - LERP_SPEED) ** (60 / system_config["launcher_fps"])
    for i in range(len(categories)):
        target_scroll_x = item_indices[i] * SPACING_X
        if abs(target_scroll_x - row_scroll_x[i]) <= 0.5:
            row_scroll_x[i] = target_scroll_x
        else:
            row_scroll_x[i] += (target_scroll_x - row_scroll_x[i]) * scroll_step
            frame_rate = system_config["launcher_fps"]
    
    target_scroll_y = cat_idx * SPACING_Y
    if abs(target_scroll_y - scroll_y) <= 0.5:
        scroll_y = target_scroll_y
    else:
        scroll_y += (target_scroll_y - scroll_y) * scroll_step
        frame_rate = system_config["launcher_fps"]
    if raw_direction:
        frame_rate = system_config["launcher_fps"]

    charging = bool(external_power or (battery and (battery["external_power"] or
                    battery["status"].lower() == "charging")))
    aero.draw(screen, row_scroll_x[cat_idx] - prev_scroll_x, scroll_y - prev_scroll_y,
              charging=charging, night=night_active(system_config))

    active_cat = categories[cat_idx]
    active_item = active_cat["items"][item_indices[cat_idx]] if active_cat["items"] else None
    preview_dir = (active_item["dir"] if active_item and
                   not modal_view and not is_dimmed else None)
    visual_preview.update(preview_dir, current_time)
    visual_preview.draw(screen, (SCREEN_WIDTH // 2, SCREEN_HEIGHT // 2), current_time)
    if visual_preview.animating(current_time):
        frame_rate = system_config["launcher_fps"]

    now_str = datetime.datetime.now().strftime("%H:%M")
    notice = library_notice if library_notice_until == 0 or current_time < library_notice_until else ""
    key = (tuple(id(category) for category in categories), cat_idx, tuple(item_indices),
           tuple(round(value) for value in row_scroll_x), round(scroll_y), modal_view, modal_selection,
           modal_confirm_close, tuple((key, session.closing) for key, session in compositor_games.items()),
           now_str, hud_last_update, wifi_up, wifi_signal, external_power,
           critical_warning, critical_selection, notice, is_dimmed,
           current_time // 1000,
           int(35 + 20 * (1 + math.sin(current_time / 500))) if charging else None)
    background_screen = screen
    if key == foreground_key and not home_warp_pending and not startup_music_pending:
        screen.blit(foreground, (0, 0))
        draw_home_now_playing()
        prepare_frame()
        pygame.display.flip()
        continue
    foreground_key = key
    foreground.fill((0, 0, 0, 0))
    screen = foreground

    header = filled_surface((SCREEN_WIDTH, 62), theme_color("surface", 85))
    screen.blit(header, (0, 0))
    pygame.draw.line(screen, theme_color("border"), (20, 62), (780, 62))
    draw_shadow_text(screen, "SLAB ZERO", meta_font, 24, 16, align="left", color=theme_color("text"))
    if version_badge is not None:
        screen.blit(version_badge, (24 + meta_font.size("SLAB ZERO")[0] + 8, 15))
    draw_shadow_text(screen, f"{clock.get_fps():.0f} FPS", stats_font, 24, 37, align="left", color=theme_color("text_muted"))
    draw_shadow_text(screen, "YOUR LIBRARY", stats_font, 24, 82, align="left", color=theme_color("text_muted"))
    icon_hitboxes = []

    # Non-Active Icons
    for c_i, category in enumerate(categories):
        y_pos = int(center_y + (c_i * SPACING_Y) - scroll_y)
        is_current_cat = (c_i == cat_idx)

        for i_i, item in enumerate(category["items"]):
            if is_current_cat and i_i == item_indices[cat_idx]:
                continue 

            x_pos = int(center_x + (i_i * SPACING_X) - row_scroll_x[c_i])
            icon_rect = item["icon"].get_rect(center=(x_pos, y_pos))
            tile = icon_rect.inflate(16, 16)
            if not screen_rect.colliderect(tile):
                continue

            icon_alpha = 255 if is_current_cat else 120
            draw_visible_icon(screen, item["icon"], icon_rect, icon_alpha, screen_rect)
            if IS_COMPOSITOR and app_key(item) in compositor_games:
                draw_shadow_text(screen, "RUNNING", stats_font, x_pos, y_pos + 50,
                                 align="center", color=theme_color("accent_alt"))
            icon_hitboxes.append((tile, c_i, i_i))

    # Active Highlight & Statistics Display (Feature 15)
    if active_cat["items"]:
        x_pos = int(center_x + (item_indices[cat_idx] * SPACING_X) - row_scroll_x[cat_idx])
        y_pos = center_y

        tile = pygame.Rect(x_pos - ACTIVE_ICON_SIZE // 2 - 8, y_pos - ACTIVE_ICON_SIZE // 2 - 8,
                           ACTIVE_ICON_SIZE + 16, ACTIVE_ICON_SIZE + 16)
        active_rect = active_glow.get_rect(center=(x_pos, y_pos)).union(tile)
        name_width = title_font.size(active_item["name"])[0]
        author_width = meta_font.size(active_item["author"])[0]
        active_rect.union_ip(pygame.Rect(
            x_pos - name_width // 2, y_pos + 75, name_width, title_font.get_height()
        ))
        active_rect.union_ip(pygame.Rect(
            x_pos - author_width // 2, y_pos + 97, author_width, meta_font.get_height()
        ))
        if screen_rect.colliderect(active_rect):
            screen.blit(active_glow, active_glow.get_rect(center=(x_pos, y_pos)))
            screen.blit(active_item["active_icon"],
                        active_item["active_icon"].get_rect(center=(x_pos, y_pos)))
            icon_hitboxes.append((tile, cat_idx, item_indices[cat_idx]))

            draw_shadow_text(screen, active_item["name"], title_font, x_pos, y_pos + 75, align="center")
            draw_shadow_text(screen, active_item["author"], meta_font, x_pos, y_pos + 97,
                             align="center", color=theme_color("text_muted"))
            if IS_COMPOSITOR and app_key(active_item) in compositor_games:
                draw_shadow_text(screen, "RUNNING", stats_font, x_pos, y_pos + 118,
                                 align="center", color=theme_color("accent_alt"))

    for c_i, category in enumerate(categories):
        y_pos = int(center_y + (c_i * SPACING_Y) - scroll_y)
        label_width = cat_font.size(category["title"])[0]
        label_rect = pygame.Rect(
            center_x - 140 - label_width, y_pos, label_width, cat_font.get_height()
        )
        if not screen_rect.colliderect(label_rect):
            continue
        alpha_val = 255 if c_i == cat_idx else 110
        draw_shadow_text(screen, category["title"], cat_font, center_x - 140, y_pos, align="right", alpha=alpha_val)

    # --- HUD STATUS BAR (Features 11 & 13) ---
    hud_x = SCREEN_WIDTH - 20

    # 1. Clock
    draw_shadow_text(screen, now_str, meta_font, hud_x, 20, align="right")
    hud_x -= (meta_font.size(now_str)[0] + 18)

    # 2. Battery
    if charging:
        screen.blit(charging_glows[key[-1]], (hud_x - 33, 15))
    pygame.draw.rect(screen, theme_color("glass"), (hud_x - 26, 22, 26, 12), width=1, border_radius=2)
    pygame.draw.rect(screen, theme_color("glass"), (hud_x, 25, 2, 6))
    if battery is not None:
        fill_w = int(22 * (battery["percent"] / 100.0))
        b_col = theme_color("accent_warning") if is_low_battery(battery) else theme_color("accent")
        if fill_w:
            pygame.draw.rect(screen, b_col, (hud_x - 24, 24, fill_w, 8), border_radius=1)
    if charging:
        bolt = [(hud_x - 11, 23), (hud_x - 18, 28), (hud_x - 14, 28),
                (hud_x - 17, 33), (hud_x - 9, 27), (hud_x - 13, 27)]
        pygame.draw.polygon(screen, theme_color("specular"), bolt)
        pygame.draw.polygon(screen, theme_color("text_on_accent"), bolt, width=1)
    elif battery is None and external_power is None:
        unknown_power = stats_font.render("?", True, theme_color("text_muted"))
        screen.blit(unknown_power, unknown_power.get_rect(center=(hud_x - 13, 28)))
    hud_x -= 38
    percent_text = f"{battery['percent']}%" if battery is not None else "--%"
    draw_shadow_text(screen, percent_text, meta_font, hud_x, 20, align="right")
    hud_x -= meta_font.size(percent_text)[0] + 12

    # 3. Wi-Fi
    draw_wifi_icon(screen, hud_x - 4, 30, wifi_up, wifi_signal, stats_font)
    hud_x -= 30

    # 4. Thermal Monitor HUD (Feature 11)
    temp_str = f"{cpu_temp_c}°C" if cpu_temp_c is not None else "--°C"
    temp_col = theme_color("text_muted") if cpu_temp_c is None else (
        theme_color("temperature_critical") if cpu_temp_c >= TEMP_CRITICAL_C else
        theme_color("temperature_warning") if cpu_temp_c >= TEMP_WARNING_C else theme_color("accent"))
    draw_shadow_text(screen, temp_str, meta_font, hud_x, 20, align="right", color=temp_col)
    hud_x -= (meta_font.size(temp_str)[0] + 16)

    # 5. Storage Free Indicator (Feature 13)
    draw_shadow_text(screen, storage_free_str, meta_font, hud_x, 20, align="right", color=theme_color("text_muted"))

    # 6. Now playing fills whatever is left between the name and the status items.
    left = 24 + meta_font.size("SLAB ZERO")[0] + 8 + (version_badge.get_width() if version_badge else 0) + 20
    width = min(300, hud_x - meta_font.size(storage_free_str)[0] - 20 - left)
    home_now_playing_rect = pygame.Rect(left, 8, width, 49) if width >= 80 else None

    pygame.draw.line(screen, theme_color("border"), (20, 440), (780, 440))
    draw_shadow_text(screen, "ARROWS  Navigate     ENTER / A  Open     ESC / B  Back",
                     stats_font, 24, 455, align="left", color=theme_color("text_muted"))

    if modal_view:
        modal_item = categories[cat_idx]["items"][item_indices[cat_idx]]
        draw_app_modal(modal_item, modal_item.get("category", categories[cat_idx]["title"]),
                       modal_view, modal_selection)

    if critical_warning:
        shade = filled_surface((SCREEN_WIDTH, SCREEN_HEIGHT), theme_color("warning_shade", 190))
        screen.blit(shade, (0, 0))
        panel = pygame.Rect(160, 155, 480, 170)
        pygame.draw.rect(screen, theme_color("surface"), panel, border_radius=18)
        pygame.draw.rect(screen, theme_color("glass"), panel, 2, border_radius=18)
        draw_shadow_text(screen, f"CRITICAL BATTERY: {battery['percent']}%", title_font, 400, 180)
        draw_shadow_text(screen, "Choose an action", meta_font, 400, 220)
        for index, label in enumerate(("Shut Down Now", "Dismiss / Keep Playing")):
            x = 285 if index == 0 else 510
            color = theme_color("text") if index == critical_selection else theme_color("text_muted")
            draw_shadow_text(screen, ("> " if index == critical_selection else "") + label,
                             meta_font, x, 270, color=color)

    if battery is not None:
        runtime = battery["runtime_seconds"]
        if is_low_battery(battery):
            status = f"LOW BATTERY {battery['percent']}%"
            if runtime is not None:
                status += f"  ·  ~{format_runtime(runtime)} left"
            else:
                status += "  ·  runtime unavailable"
            draw_shadow_text(screen, status, meta_font, SCREEN_WIDTH - 20, 43,
                             align="right", color=theme_color("accent_warning"))
        elif runtime is not None:
            draw_shadow_text(screen, f"~{format_runtime(runtime)} remaining", stats_font,
                             SCREEN_WIDTH - 20, 44, align="right", color=theme_color("text_muted"))
        else:
            status = battery["status"]
            detail = ("Plugged in" if battery["external_power"] else
                      status if status.lower() in ("charging", "full", "not charging")
                      else "Runtime unavailable")
            draw_shadow_text(screen, detail, stats_font, SCREEN_WIDTH - 20, 44,
                             align="right", color=theme_color("text_muted"))

    if library_notice and (library_notice_until == 0 or current_time < library_notice_until):
        draw_shadow_text(screen, fit_text(library_notice, stats_font, SCREEN_WIDTH - 48),
                         stats_font, 24, 420, align="left", color=theme_color("text_muted"))

    if is_dimmed:
        dim_overlay = filled_surface((SCREEN_WIDTH, SCREEN_HEIGHT), theme_color("text_on_accent", 180))
        screen.blit(dim_overlay, (0, 0))

    screen = background_screen
    screen.blit(foreground, (0, 0))
    draw_home_now_playing()
    if home_warp_pending:
        present_home_frame()
    elif startup_music_pending and running:
        play_warp(screen, entering=True)
    else:
        prepare_frame()
        pygame.display.flip()
    if startup_music_pending and running:
        startup_music_pending = False
        start_bgm()

display_power.wake()
release_active_view()
visual_preview.update(None, pygame.time.get_ticks())
# Under the compositor this exit may only be a relaunch; compositor_launcher.py decides.
if not IS_COMPOSITOR:
    music.stop()
if shutdown_sfx:
    if pygame.mixer.get_init():
        pygame.mixer.music.stop()
    show_transition_screen("Goodbye", "Closing the launcher", sound=shutdown_sfx)
if wizard is not None:
    wizard.close()
visual_preview.close()
pygame.quit()
sys.exit()