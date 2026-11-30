import os
import sys
import glob
import math
import time
import json
import random
import shutil
import datetime
import subprocess
import pygame
from controller_support import refresh_joysticks

# ==============================================================================
# CONFIGURATION & STATE
# ==============================================================================
IS_LINUX = sys.platform.startswith("linux")
IS_EMBEDDED = IS_LINUX and os.environ.get("SLABZERO_PREVIEW") != "1"

SCREEN_WIDTH = 800
SCREEN_HEIGHT = 480

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONTENT_DIR = os.path.join(BASE_DIR, "content")
SFX_DIR = os.path.join(BASE_DIR, "sfx")
CONFIG_DIR = os.path.join(BASE_DIR, "config")
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings_config.json")

for d in [CONTENT_DIR, SFX_DIR, CONFIG_DIR]:
    os.makedirs(d, exist_ok=True)

system_config = {"brightness": 80, "sleep_timeout": 5, "deadzone": 0.55}
if os.path.exists(CONFIG_FILE):
    try:
        with open(CONFIG_FILE, "r") as f:
            system_config.update(json.load(f))
    except Exception:
        pass

STICK_DEADZONE = system_config["deadzone"]
SYSTEM_BRIGHTNESS = system_config["brightness"]
IDLE_DIM_MS = 60000
SCREENSAVER_IDLE_MS = 120000  # 2 Minutes to Screensaver
IDLE_BLANK_MS = system_config["sleep_timeout"] * 60000 if system_config["sleep_timeout"] > 0 else float('inf')

ICON_SIZE = 72
ACTIVE_ICON_SIZE = 120
SPACING_X = 150
SPACING_Y = 180  

BG_TOP = (8, 15, 25)
BG_BOTTOM = (25, 55, 80)
WAVE_COLOR = (180, 210, 255)
TEXT_WHITE = (245, 245, 245)
TEXT_SHADOW = (5, 5, 8)

REPEAT_INITIAL_DELAY = 350
REPEAT_RATE = 110
BUBBLE_SPEED = 0.3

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

hud_last_update = 0
batt_pct = 100
wifi_up = False
cpu_temp_c = 42
storage_free_str = "-- GB"

def update_hud_stats():
    global batt_pct, wifi_up, cpu_temp_c, storage_free_str
    
    # Storage Space (Feature 13)
    try:
        total, used, free = shutil.disk_usage(BASE_DIR)
        free_gb = free / (1024 ** 3)
        storage_free_str = f"{free_gb:.1f}G"
    except Exception:
        storage_free_str = "--"

    if IS_LINUX:
        # Wi-Fi State
        try:
            with open("/sys/class/net/wlan0/operstate", "r") as f:
                wifi_up = (f.read().strip() == "up")
        except Exception:
            wifi_up = False
        
        # Battery Fuel Gauge
        batt_paths = glob.glob("/sys/class/power_supply/BAT*/capacity")
        if batt_paths:
            try:
                with open(batt_paths[0], "r") as f:
                    batt_pct = int(f.read().strip())
            except Exception:
                pass

        # SoC Thermal Reading (Feature 11)
        try:
            with open("/sys/class/thermal/thermal_zone0/temp", "r") as f:
                cpu_temp_c = int(int(f.read().strip()) / 1000)
        except Exception:
            cpu_temp_c = 45
    else:
        # Desktop Simulation Values
        wifi_up = True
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

pygame.mixer.pre_init(44100, -16, 2, 512)
pygame.init()
pygame.joystick.init()
pygame.font.init()

pygame.mixer.set_num_channels(8)
preview_channel = pygame.mixer.Channel(1)

if IS_EMBEDDED:
    screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.FULLSCREEN)
    pygame.mouse.set_visible(False)
else:
    screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
    pygame.display.set_caption("Slab Zero - OS Environment")

clock = pygame.time.Clock()

title_font = pygame.font.Font(None, 32)
meta_font = pygame.font.Font(None, 20)
stats_font = pygame.font.Font(None, 18)
cat_font = pygame.font.Font(None, 28)

BGM_PATH = os.path.join(SFX_DIR, "bgm.mp3")

def start_bgm():
    if os.path.exists(BGM_PATH):
        try:
            pygame.mixer.music.load(BGM_PATH)
            pygame.mixer.music.set_volume(0.35)
            pygame.mixer.music.play(-1, fade_ms=1000)
        except Exception:
            pass

start_bgm()

def load_sfx(filename, volume=0.5):
    for ext in [".wav", ".mp3", ".ogg"]:
        path = os.path.join(SFX_DIR, filename + ext)
        if os.path.exists(path):
            try:
                snd = pygame.mixer.Sound(path)
                snd.set_volume(volume)
                return snd
            except Exception:
                pass
    return None

move_sfx = load_sfx("move", 0.4)
select_sfx = load_sfx("select", 0.6)
resume_sfx = load_sfx("resume", 0.6)

joysticks = refresh_joysticks([])

bg_surface = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT))
for y in range(SCREEN_HEIGHT):
    blend = y / SCREEN_HEIGHT
    r = int(BG_TOP[0] * (1 - blend) + BG_BOTTOM[0] * blend)
    g = int(BG_TOP[1] * (1 - blend) + BG_BOTTOM[1] * blend)
    b = int(BG_TOP[2] * (1 - blend) + BG_BOTTOM[2] * blend)
    pygame.draw.line(bg_surface, (r, g, b), (0, y), (SCREEN_WIDTH, y))

# ==============================================================================
# GRAPHICS HELPERS
# ==============================================================================
def draw_shadow_text(surface, text, font, x, y, align="center", alpha=255, color=TEXT_WHITE):
    text_surf = font.render(text, True, color)
    shadow_surf = font.render(text, True, TEXT_SHADOW)
    if alpha < 255:
        text_surf.set_alpha(alpha)
        shadow_surf.set_alpha(alpha)
    if align == "center":
        x -= text_surf.get_width() // 2
    elif align == "right":
        x -= text_surf.get_width()
    surface.blit(shadow_surf, (x + 2, y + 2))
    surface.blit(text_surf, (x, y))

def show_transition_screen(title, detail, duration_ms=1400):
    global joysticks
    heading_font = pygame.font.Font(None, 56)
    start = pygame.time.get_ticks()
    while True:
        elapsed = pygame.time.get_ticks() - start
        progress = min(1.0, elapsed / duration_ms)
        events = pygame.event.get()
        joysticks = refresh_joysticks(joysticks, events)
        if any(event.type == pygame.QUIT for event in events):
            return False

        screen.blit(bg_surface, (0, 0))
        center_x = SCREEN_WIDTH // 2
        pygame.draw.circle(screen, (35, 83, 125), (center_x, 155), 46, width=2)
        pygame.draw.circle(screen, (85, 180, 225), (center_x, 155), 32, width=3)
        draw_shadow_text(screen, "S", heading_font, center_x, 134, color=(220, 240, 255))
        draw_shadow_text(screen, "S L A B   Z E R O", title_font, center_x, 225)
        draw_shadow_text(screen, title, cat_font, center_x, 280, color=(200, 225, 245))
        draw_shadow_text(screen, detail, meta_font, center_x, 315, color=(145, 170, 195))
        pygame.draw.rect(screen, (35, 60, 85), (center_x - 90, 365, 180, 4), border_radius=2)
        pygame.draw.rect(screen, (85, 180, 225), (center_x - 90, 365, int(180 * progress), 4), border_radius=2)
        pygame.display.flip()
        if progress >= 1.0:
            return True
        clock.tick(60)

if not show_transition_screen("Starting up", "Preparing the launcher"):
    pygame.quit()
    sys.exit(0)

def create_sleek_icon(size, text_char, alpha=255):
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    pygame.draw.rect(surf, (255, 255, 255, int(alpha * 0.1)), (0, 0, size, size), border_radius=16)
    pygame.draw.rect(surf, (255, 255, 255, int(alpha * 0.4)), (0, 0, size, size), width=2, border_radius=16)
    char_surf = title_font.render(text_char, True, (255, 255, 255, alpha))
    surf.blit(char_surf, (size // 2 - char_surf.get_width() // 2, size // 2 - char_surf.get_height() // 2))
    return surf

def create_glow(size):
    glow = pygame.Surface((size * 2, size * 2), pygame.SRCALPHA)
    center = size
    for r in range(size, 0, -2):
        alpha = int(40 * (1 - (r / size)))
        pygame.draw.circle(glow, (255, 255, 255, alpha), (center, center), r)
    return glow

active_glow = create_glow(ACTIVE_ICON_SIZE)

bubbles = []
for _ in range(30):
    bubbles.append({
        'x': random.uniform(0, SCREEN_WIDTH), 'y': random.uniform(0, SCREEN_HEIGHT),
        'r': random.randint(5, 20), 
        'base_speed': random.uniform(-0.6, -1.8),
        'vx': 0.0, 'vy': 0.0, 'alpha': random.randint(60, 160)
    })

# ==============================================================================
# DYNAMIC SCANNER
# ==============================================================================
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
                manifest_path = os.path.join(app_dir, "app.json")
                icon_path = os.path.join(app_dir, "icon.png")

                if os.path.isdir(app_dir) and os.path.exists(manifest_path):
                    try:
                        with open(manifest_path, "r", encoding="utf-8") as f:
                            manifest = json.load(f)

                        app_title = manifest.get("name", app_folder)
                        exec_cmd = manifest.get("exec", "")

                        if exec_cmd.startswith("python "):
                            exec_cmd = f'"{sys.executable}" ' + exec_cmd[7:]

                        if os.path.exists(icon_path):
                            raw_img = pygame.image.load(icon_path).convert_alpha()
                            n_icon = pygame.transform.smoothscale(raw_img, (ICON_SIZE, ICON_SIZE))
                            a_icon = pygame.transform.smoothscale(raw_img, (ACTIVE_ICON_SIZE, ACTIVE_ICON_SIZE))
                        else:
                            first_letter = app_title[0].upper() if app_title else "?"
                            n_icon = create_sleek_icon(ICON_SIZE, first_letter, 255)
                            a_icon = create_sleek_icon(ACTIVE_ICON_SIZE, first_letter, 255)

                        categories_dict[cat_key]["items"].append({
                            "name": app_title,
                            "exec": exec_cmd,
                            "author": manifest.get("author", "Homebrew"),
                            "dir": app_dir,
                            "order": manifest.get("order", 999),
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

    return final_cats

categories = scan_content_directory()
if not categories:
    categories = [{"id": "content", "title": "Content", "items": [{
        "name": "System Empty", "exec": "", "author": "Add folders to /content",
        "dir": BASE_DIR, "order": 0,
        "icon": create_sleek_icon(ICON_SIZE, "!", 120),
        "active_icon": create_sleek_icon(ACTIVE_ICON_SIZE, "!", 255),
        "stats": {"total_time_seconds": 0, "launches": 0}
    }]}]

cat_idx = 0
item_indices = [0 for _ in categories]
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

hover_start_time = pygame.time.get_ticks()
preview_tried = False
input_lockout_until = 0

# Screensaver State
ss_pos_x = float(SCREEN_WIDTH // 2)
ss_pos_y = float(SCREEN_HEIGHT // 2)
ss_vel_x = 1.2
ss_vel_y = 0.8
ss_item_idx = 0

# ==============================================================================
# ANIMATED LAUNCH TRANSITION (Feature 4)
# ==============================================================================
def play_launch_transition(app_item, center_x, center_y):
    transition_ms = 350
    start_t = pygame.time.get_ticks()
    pygame.mixer.music.fadeout(transition_ms)

    orig_icon = app_item["active_icon"]
    fade_overlay = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT))
    fade_overlay.fill((0, 0, 0))

    while True:
        elapsed = pygame.time.get_ticks() - start_t
        progress = min(1.0, elapsed / float(transition_ms))

        # Ease-in exponential zoom
        scale_mult = 1.0 + (progress ** 2) * 1.8
        target_size = int(ACTIVE_ICON_SIZE * scale_mult)
        scaled_icon = pygame.transform.smoothscale(orig_icon, (target_size, target_size))

        # Render current frame
        screen.blit(bg_surface, (0, 0))
        screen.blit(scaled_icon, (center_x - target_size // 2, center_y - target_size // 2))
        
        # Render Fade to Black
        alpha = int(255 * progress)
        fade_overlay.set_alpha(alpha)
        screen.blit(fade_overlay, (0, 0))

        pygame.display.flip()
        clock.tick(60)

        if progress >= 1.0:
            break

# ==============================================================================
# MAIN EVENT LOOP
# ==============================================================================
running = True
while running:
    clock.tick(60)
    current_time = pygame.time.get_ticks()
    
    if current_time - hud_last_update > 4000:
        update_hud_stats()
        hud_last_update = current_time

    action = None
    input_detected = False

    # Check Input Lockout Guard
    if current_time < input_lockout_until:
        joysticks = refresh_joysticks(joysticks, pygame.event.get())
        last_input_time = current_time
        continue

    # --- 1. EVENT POLLING & WAKE LOGIC ---
    events = pygame.event.get()
    for event in events:
        if event.type == pygame.QUIT:
            running = False
        
        if event.type in (pygame.KEYDOWN, pygame.JOYBUTTONDOWN, pygame.JOYHATMOTION):
            input_detected = True
        elif event.type == pygame.JOYAXISMOTION:
            if abs(event.value) > STICK_DEADZONE:
                input_detected = True

        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_RETURN, pygame.K_SPACE): action = "SELECT"
            elif event.key == pygame.K_ESCAPE: running = False
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button == 0: action = "SELECT"

    joysticks = refresh_joysticks(joysticks, events)

    # Directional Hold State
    raw_direction = None
    keys = pygame.key.get_pressed()
    if keys[pygame.K_RIGHT]: raw_direction = "RIGHT"; input_detected = True
    elif keys[pygame.K_LEFT]: raw_direction = "LEFT"; input_detected = True
    elif keys[pygame.K_DOWN]: raw_direction = "DOWN"; input_detected = True
    elif keys[pygame.K_UP]: raw_direction = "UP"; input_detected = True

    if not raw_direction and joysticks:
        for joy in joysticks:
            if joy.get_numhats() > 0:
                hx, hy = joy.get_hat(0)
                if hx == 1: raw_direction = "RIGHT"
                elif hx == -1: raw_direction = "LEFT"
                elif hy == -1: raw_direction = "DOWN"
                elif hy == 1: raw_direction = "UP"
                if raw_direction: break

    if not raw_direction and joysticks:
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
            apply_hardware_brightness(SYSTEM_BRIGHTNESS)
            is_screensaver = False
            is_dimmed = False
            is_blanked = False
            action = None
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

    current_cat_items = categories[cat_idx]["items"]

    # --- 2. IDLE & SCREENSAVER TIMERS (Feature 9) ---
    idle_ms = current_time - last_input_time
    if idle_ms > IDLE_BLANK_MS and not is_blanked:
        apply_hardware_brightness(0)
        is_blanked = True
        is_dimmed = True
    elif idle_ms > SCREENSAVER_IDLE_MS and not is_screensaver and not is_blanked:
        is_screensaver = True
    elif idle_ms > IDLE_DIM_MS and not is_dimmed and not is_blanked and not is_screensaver:
        apply_hardware_brightness(15)
        is_dimmed = True

    # --- 3. ACTION EXECUTION ---
    if action and not is_screensaver:
        if preview_channel.get_busy():
            preview_channel.stop()
        pygame.mixer.music.set_volume(0.35)
        hover_start_time = current_time
        preview_tried = False

        if action in ["UP", "DOWN", "LEFT", "RIGHT"] and move_sfx:
            move_sfx.play()

        if action == "RIGHT" and current_cat_items:
            item_indices[cat_idx] = (item_indices[cat_idx] + 1) % len(current_cat_items)
        elif action == "LEFT" and current_cat_items:
            item_indices[cat_idx] = (item_indices[cat_idx] - 1) % len(current_cat_items)
        elif action == "DOWN":
            cat_idx = (cat_idx + 1) % len(categories)
        elif action == "UP":
            cat_idx = (cat_idx - 1) % len(categories)
        elif action == "SELECT" and current_cat_items:
            app_to_run = current_cat_items[item_indices[cat_idx]]
            if select_sfx: select_sfx.play()

            # Intercept internal launcher actions before spawning subprocesses.
            target_name = app_to_run.get("name", "").strip().lower()
            if target_name in {"shut down", "shutdown", "exit", "restart", "reboot"}:
                print(f"[SYSTEM] Exiting launcher via {app_to_run['name']}...")
                pygame.mixer.music.stop()
                if target_name in {"restart", "reboot"}:
                    show_transition_screen("Restart requested", "Closing the launcher")
                elif target_name in {"shut down", "shutdown"}:
                    show_transition_screen("Shutting down", "Closing the launcher")
                else:
                    show_transition_screen("Goodbye", "Closing the launcher")
                pygame.quit()
                sys.exit(0)

            if app_to_run["exec"]:
                center_x = SCREEN_WIDTH // 3
                center_y = SCREEN_HEIGHT // 2
                
                # Run Animated Launch Transition (Feature 4)
                play_launch_transition(app_to_run, center_x, center_y)

                pygame.display.quit()
                target_cwd = app_to_run["dir"] if app_to_run.get("dir") else BASE_DIR

                launch_epoch = time.time()
                try:
                    subprocess.run(app_to_run["exec"], shell=True, cwd=target_cwd)
                finally:
                    # Record Session Playtime & Launches (Feature 15)
                    session_duration = time.time() - launch_epoch
                    record_app_launch(app_to_run["dir"], session_duration)

                    if os.path.exists(CONFIG_FILE):
                        try:
                            with open(CONFIG_FILE, "r") as f:
                                system_config.update(json.load(f))
                            STICK_DEADZONE = system_config["deadzone"]
                            SYSTEM_BRIGHTNESS = system_config["brightness"]
                            IDLE_BLANK_MS = system_config["sleep_timeout"] * 60000 if system_config["sleep_timeout"] > 0 else float('inf')
                        except Exception:
                            pass

                    apply_hardware_brightness(SYSTEM_BRIGHTNESS)
                    is_blanked = False
                    is_dimmed = False
                    is_screensaver = False
                    last_input_time = pygame.time.get_ticks()

                    pygame.display.init()
                    if IS_EMBEDDED:
                        screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.FULLSCREEN)
                        pygame.mouse.set_visible(False)
                    else:
                        screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))

                    pygame.joystick.quit()
                    pygame.joystick.init()
                    joysticks = refresh_joysticks([])

                    start_bgm()
                    if resume_sfx:
                        resume_sfx.play()

                    new_cats = scan_content_directory()
                    if new_cats:
                        categories = new_cats
                        cat_idx = min(cat_idx, len(categories) - 1)
                        item_indices = [min(item_indices[i] if i < len(item_indices) else 0, len(c["items"]) - 1) for i, c in enumerate(categories)]
                        while len(row_scroll_x) < len(categories):
                            row_scroll_x.append(0.0)

                    joysticks = refresh_joysticks(joysticks, pygame.event.get())
                    active_held_dir = None
                    raw_direction = None
                    action = None
                    input_lockout_until = pygame.time.get_ticks() + 500

    # Audio Preview Trigger
    if not is_blanked and not is_dimmed and not is_screensaver and not preview_tried:
        if current_time - hover_start_time > 1500 and not preview_channel.get_busy():
            preview_tried = True
            cur_item = categories[cat_idx]["items"][item_indices[cat_idx]]
            for ext in [".ogg", ".mp3", ".wav"]:
                p_file = os.path.join(cur_item["dir"], f"preview{ext}")
                if os.path.exists(p_file):
                    try:
                        pygame.mixer.music.set_volume(0.08)
                        snd = pygame.mixer.Sound(p_file)
                        preview_channel.play(snd)
                    except Exception:
                        pass
                    break

    # --------------------------------------------------------------------------
    # PHYSICS & RENDERING PIPELINE
    # --------------------------------------------------------------------------
    if is_blanked:
        screen.fill((0, 0, 0))
        pygame.display.flip()
        continue

    # --- SCREENSAVER RENDER BRANCH (Feature 9) ---
    if is_screensaver:
        screen.fill((4, 8, 14))

        # Floating Box / Bounce Logic
        ss_pos_x += ss_vel_x
        ss_pos_y += ss_vel_y

        if ss_pos_x < 60 or ss_pos_x > SCREEN_WIDTH - 60:
            ss_vel_x *= -1
            ss_item_idx = (ss_item_idx + 1) % len(categories[0]["items"])
        if ss_pos_y < 60 or ss_pos_y > SCREEN_HEIGHT - 60:
            ss_vel_y *= -1

        # Render Floating Preview Tile
        demo_item = categories[0]["items"][ss_item_idx]
        screen.blit(demo_item["icon"], (int(ss_pos_x) - ICON_SIZE // 2, int(ss_pos_y) - ICON_SIZE // 2))
        draw_shadow_text(screen, demo_item["name"], meta_font, int(ss_pos_x), int(ss_pos_y) + 45, align="center")
        draw_shadow_text(screen, "Press any button to resume", meta_font, SCREEN_WIDTH // 2, SCREEN_HEIGHT - 35, align="center", color=(120, 140, 160))

        pygame.display.flip()
        continue

    # Standard Launcher Rendering
    screen.blit(bg_surface, (0, 0))
    center_x = SCREEN_WIDTH // 3
    center_y = SCREEN_HEIGHT // 2

    prev_scroll_y = scroll_y
    prev_scroll_x = row_scroll_x[cat_idx]

    for i in range(len(categories)):
        target_scroll_x = item_indices[i] * SPACING_X
        row_scroll_x[i] += (target_scroll_x - row_scroll_x[i]) * LERP_SPEED
    
    target_scroll_y = cat_idx * SPACING_Y
    scroll_y += (target_scroll_y - scroll_y) * LERP_SPEED

    delta_x = row_scroll_x[cat_idx] - prev_scroll_x
    delta_y = scroll_y - prev_scroll_y

    for b in bubbles:
        force_multiplier = b['r'] * 0.012 * BUBBLE_SPEED
        b['vx'] -= delta_x * force_multiplier
        b['vy'] -= delta_y * force_multiplier
        b['x'] += b['vx']
        b['y'] += (b['base_speed'] * BUBBLE_SPEED) + b['vy']
        b['vx'] *= 0.85
        b['vy'] *= 0.85
        
        if b['y'] + b['r'] < 0: b['y'] = SCREEN_HEIGHT + b['r']; b['x'] = random.uniform(0, SCREEN_WIDTH)
        if b['y'] - b['r'] > SCREEN_HEIGHT: b['y'] = -b['r']
        if b['x'] + b['r'] < 0: b['x'] = SCREEN_WIDTH + b['r']
        if b['x'] - b['r'] > SCREEN_WIDTH: b['x'] - b['r']

        dia = b['r'] * 2
        bub_surf = pygame.Surface((dia, dia), pygame.SRCALPHA)
        pygame.draw.circle(bub_surf, (255, 255, 255, max(10, b['alpha'] // 4)), (b['r'], b['r']), b['r'])
        pygame.draw.circle(bub_surf, (255, 255, 255, b['alpha']), (b['r'], b['r']), b['r'], width=1)
        hl_r = max(1, int(b['r'] * 0.25))
        pygame.draw.circle(bub_surf, (255, 255, 255, min(255, b['alpha'] * 2)), (int(b['r'] * 0.5), int(b['r'] * 0.5)), hl_r)
        screen.blit(bub_surf, (int(b['x'] - b['r']), int(b['y'] - b['r'])))

    draw_shadow_text(screen, "S L A B   Z E R O", meta_font, 20, 20, align="left")
    draw_shadow_text(screen, f"{clock.get_fps():.0f} FPS", stats_font, 20, 42, align="left", color=(160, 185, 210))

    # Categories & Non-Active Icons
    for c_i, category in enumerate(categories):
        y_pos = int(center_y + (c_i * SPACING_Y) - scroll_y)
        is_current_cat = (c_i == cat_idx)
        alpha_val = 255 if is_current_cat else 110
        draw_shadow_text(screen, category["title"], cat_font, center_x - 140, y_pos, align="right", alpha=alpha_val)

        for i_i, item in enumerate(category["items"]):
            if is_current_cat and i_i == item_indices[cat_idx]:
                continue 

            x_pos = int(center_x + (i_i * SPACING_X) - row_scroll_x[c_i])
            if x_pos < -100 or x_pos > SCREEN_WIDTH + 100:
                continue
            
            icon_alpha = 255 if is_current_cat else 120
            item["icon"].set_alpha(icon_alpha)
            screen.blit(item["icon"], (x_pos - ICON_SIZE // 2, y_pos - ICON_SIZE // 2))

    # Active Highlight & Statistics Display (Feature 15)
    active_cat = categories[cat_idx]
    if active_cat["items"]:
        active_item = active_cat["items"][item_indices[cat_idx]]
        x_pos = int(center_x + (item_indices[cat_idx] * SPACING_X) - row_scroll_x[cat_idx])
        y_pos = center_y

        pulse = math.sin(current_time * 0.005) * 0.15 + 0.85
        glow_w = int(active_glow.get_width() * pulse)
        glow_h = int(active_glow.get_height() * pulse)
        scaled_glow = pygame.transform.smoothscale(active_glow, (glow_w, glow_h))
        screen.blit(scaled_glow, (x_pos - glow_w // 2, y_pos - glow_h // 2))

        screen.blit(active_item["active_icon"], (x_pos - ACTIVE_ICON_SIZE // 2, y_pos - ACTIVE_ICON_SIZE // 2))
        
        draw_shadow_text(screen, active_item["name"], title_font, x_pos, y_pos + 75, align="center")
        draw_shadow_text(screen, active_item["author"], meta_font, x_pos, y_pos + 97, align="center", color=(180, 200, 230))
        
        # Display Stats: Played Time & Launch Counter
        time_str = format_playtime(active_item["stats"]["total_time_seconds"])
        stats_str = f"Played: {time_str}  •  Runs: {active_item['stats']['launches']}"
        draw_shadow_text(screen, stats_str, stats_font, x_pos, y_pos + 118, align="center", color=(130, 160, 190))

    # --- HUD STATUS BAR (Features 11 & 13) ---
    hud_x = SCREEN_WIDTH - 20

    # 1. Clock
    now_str = datetime.datetime.now().strftime("%H:%M")
    draw_shadow_text(screen, now_str, meta_font, hud_x, 20, align="right")
    hud_x -= (meta_font.size(now_str)[0] + 18)

    # 2. Battery
    pygame.draw.rect(screen, (200, 200, 200), (hud_x - 26, 22, 26, 12), width=1, border_radius=2)
    pygame.draw.rect(screen, (200, 200, 200), (hud_x, 25, 2, 6))
    fill_w = int(22 * (batt_pct / 100.0))
    b_col = (75, 220, 120) if batt_pct > 20 else (240, 80, 80)
    pygame.draw.rect(screen, b_col, (hud_x - 24, 24, fill_w, 8), border_radius=1)
    hud_x -= 38

    # 3. Wi-Fi
    if wifi_up:
        pygame.draw.arc(screen, (75, 220, 120), (hud_x - 12, 19, 16, 16), math.pi/4, 3*math.pi/4, 2)
        pygame.draw.circle(screen, (75, 220, 120), (hud_x - 4, 30), 2)
    else:
        pygame.draw.circle(screen, (120, 130, 140), (hud_x - 4, 30), 2)
        pygame.draw.line(screen, (200, 60, 60), (hud_x - 10, 32), (hud_x + 2, 20), 2)
    hud_x -= 22

    # 4. Thermal Monitor HUD (Feature 11)
    temp_str = f"{cpu_temp_c}°C"
    temp_col = (75, 220, 120) if cpu_temp_c < 60 else ((240, 190, 60) if cpu_temp_c < 75 else (240, 80, 80))
    draw_shadow_text(screen, temp_str, meta_font, hud_x, 20, align="right", color=temp_col)
    hud_x -= (meta_font.size(temp_str)[0] + 16)

    # 5. Storage Free Indicator (Feature 13)
    draw_shadow_text(screen, storage_free_str, meta_font, hud_x, 20, align="right", color=(160, 185, 210))

    if is_dimmed:
        dim_overlay = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
        dim_overlay.fill((0, 0, 0, 180))
        screen.blit(dim_overlay, (0, 0))

    pygame.display.flip()

pygame.quit()
sys.exit()