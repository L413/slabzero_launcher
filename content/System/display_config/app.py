import os
import sys
import glob
import json
import platform
import pygame
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from controller_support import refresh_joysticks

IS_LINUX = platform.system() == "Linux"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Go up 3 levels: <app_folder> -> System -> content -> project_root
PROJECT_ROOT = os.path.abspath(os.path.join(BASE_DIR, "..", "..", ".."))

# Point to project_root/config/settings_config.json
CONFIG_DIR = os.path.join(PROJECT_ROOT, "config")
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings_config.json")

# Ensure the config folder exists
os.makedirs(CONFIG_DIR, exist_ok=True)

pygame.init()
pygame.joystick.init()
pygame.font.init()

SCREEN_WIDTH = 800
SCREEN_HEIGHT = 480
screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
pygame.display.set_caption("Display Configuration")
clock = pygame.time.Clock()

font_large = pygame.font.Font(None, 34)
font_med = pygame.font.Font(None, 24)
font_small = pygame.font.Font(None, 18)

joysticks = refresh_joysticks([])

# --- REAL LINUX SYSFS PWM BACKLIGHT INTERFACE ---
def get_backlight_path():
    paths = glob.glob("/sys/class/backlight/*")
    return paths[0] if paths else None

def apply_hardware_brightness(pct):
    if IS_LINUX:
        bl_path = get_backlight_path()
        if bl_path:
            try:
                with open(os.path.join(bl_path, "max_brightness"), "r") as f:
                    max_b = int(f.read().strip())
                target_val = max(5, int(max_b * (pct / 100.0)))
                with open(os.path.join(bl_path, "brightness"), "w") as f:
                    f.write(str(target_val))
            except Exception:
                pass

def apply_hardware_sleep(minutes):
    if IS_LINUX:
        try:
            # Set console blanking timeout in minutes
            os.system(f"TERM=linux setterm --blank {minutes} > /dev/tty1")
        except Exception:
            pass

def load_settings():
    defaults = {"brightness": 80, "sleep_timeout": 5}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                data = json.load(f)
                defaults.update(data)
        except Exception:
            pass
    return defaults

def save_settings(cfg):
    try:
        with open(CONFIG_FILE, "w") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass

config = load_settings()
apply_hardware_brightness(config["brightness"])
apply_hardware_sleep(config["sleep_timeout"])

menu_items = [
    {"id": "brightness", "title": "Screen Brightness", "type": "slider", "min": 10, "max": 100, "step": 5},
    {"id": "sleep_timeout", "title": "Display Sleep Timeout", "type": "options", "options": [1, 2, 5, 10, 0], "labels": ["1 Min", "2 Min", "5 Min", "10 Min", "Never"]}
]
selected_idx = 0

STICK_DEADZONE = 0.55
REPEAT_INITIAL_DELAY = 300
REPEAT_RATE = 90

active_held_dir = None
dir_press_start_time = 0
last_repeat_time = 0

running = True
while running:
    clock.tick(60)
    current_time = pygame.time.get_ticks()
    action = None

    events = pygame.event.get()
    for event in events:
        if event.type == pygame.QUIT:
            running = False
        elif event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_RETURN):
                running = False
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button in (0, 1): # A or B closes and commits
                running = False

    joysticks = refresh_joysticks(joysticks, events)
    raw_direction = None

    keys = pygame.key.get_pressed()
    if keys[pygame.K_RIGHT]: raw_direction = "RIGHT"
    elif keys[pygame.K_LEFT]: raw_direction = "LEFT"
    elif keys[pygame.K_DOWN]: raw_direction = "DOWN"
    elif keys[pygame.K_UP]: raw_direction = "UP"

    if not raw_direction and joysticks:
        if joysticks[0].get_numhats() > 0:
            hx, hy = joysticks[0].get_hat(0)
            if hx == 1: raw_direction = "RIGHT"
            elif hx == -1: raw_direction = "LEFT"
            elif hy == -1: raw_direction = "DOWN"
            elif hy == 1: raw_direction = "UP"

    if not raw_direction and joysticks:
        if joysticks[0].get_numaxes() >= 2:
            ax_x = joysticks[0].get_axis(0)
            ax_y = joysticks[0].get_axis(1)
            if abs(ax_x) > STICK_DEADZONE or abs(ax_y) > STICK_DEADZONE:
                if abs(ax_x) > abs(ax_y):
                    raw_direction = "RIGHT" if ax_x > 0 else "LEFT"
                else:
                    raw_direction = "DOWN" if ax_y > 0 else "UP"

    # Held Input Handler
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

    if action == "UP":
        selected_idx = (selected_idx - 1) % len(menu_items)
    elif action == "DOWN":
        selected_idx = (selected_idx + 1) % len(menu_items)
    elif action in ("LEFT", "RIGHT"):
        item = menu_items[selected_idx]
        delta = -1 if action == "LEFT" else 1

        if item["type"] == "slider":
            new_val = config[item["id"]] + (delta * item["step"])
            config[item["id"]] = max(item["min"], min(item["max"], new_val))
            if item["id"] == "brightness":
                apply_hardware_brightness(config["brightness"])
        elif item["type"] == "options":
            opts = item["options"]
            cur_idx = opts.index(config[item["id"]]) if config[item["id"]] in opts else 0
            config[item["id"]] = opts[(cur_idx + delta) % len(opts)]
            if item["id"] == "sleep_timeout":
                apply_hardware_sleep(config["sleep_timeout"])

        save_settings(config)

    # --- RENDERING ---
    screen.fill((10, 16, 26))

    pygame.draw.rect(screen, (18, 28, 44), (0, 0, SCREEN_WIDTH, 60))
    title = font_large.render("Display & Power", True, (240, 245, 255))
    screen.blit(title, (24, 15))
    hint = font_small.render("[D-PAD/STICK] Adjust   [A/B] Save & Exit", True, (140, 160, 180))
    screen.blit(hint, (SCREEN_WIDTH - hint.get_width() - 24, 22))

    for idx, item in enumerate(menu_items):
        y = 110 + (idx * 90)
        is_sel = (idx == selected_idx)

        if is_sel:
            pygame.draw.rect(screen, (32, 64, 100), (30, y, SCREEN_WIDTH - 60, 72), border_radius=10)
            pygame.draw.rect(screen, (75, 140, 220), (30, y, SCREEN_WIDTH - 60, 72), width=2, border_radius=10)
        else:
            pygame.draw.rect(screen, (16, 24, 36), (30, y, SCREEN_WIDTH - 60, 72), border_radius=10)

        t_color = (255, 255, 255) if is_sel else (180, 190, 205)
        txt = font_med.render(item["title"], True, t_color)
        screen.blit(txt, (50, y + 26))

        val = config[item["id"]]
        if item["type"] == "slider":
            bar_w = 260
            bar_h = 16
            bar_x = SCREEN_WIDTH - 380
            bar_y = y + 28
            pygame.draw.rect(screen, (25, 35, 50), (bar_x, bar_y, bar_w, bar_h), border_radius=8)
            fill_w = int(bar_w * (val / 100.0))
            pygame.draw.rect(screen, (60, 150, 255), (bar_x, bar_y, fill_w, bar_h), border_radius=8)

            lbl = font_med.render(f"{val}%", True, (255, 255, 255))
            screen.blit(lbl, (bar_x + bar_w + 15, y + 26))

        elif item["type"] == "options":
            opt_idx = item["options"].index(val)
            opt_lbl = item["labels"][opt_idx]
            val_txt = font_med.render(f"<  {opt_lbl}  >", True, (80, 190, 255) if is_sel else (190, 200, 215))
            screen.blit(val_txt, (SCREEN_WIDTH - 360, y + 26))

    preview_alpha = int(255 * (1.0 - (config["brightness"] / 100.0)))
    if preview_alpha > 0 and not IS_LINUX:
        overlay = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, min(180, preview_alpha)))
        screen.blit(overlay, (0, 0))

    pygame.display.flip()

pygame.quit()
sys.exit()