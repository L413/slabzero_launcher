import os
import queue
import sys
import shutil
import threading
import pygame
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from helpers import views
from helpers.controller_support import button_for_event, button_is_pressed, refresh_joysticks
from helpers.aero_theme import AeroBackground, draw_glass_row, draw_header
from helpers.storage_stats import content_sources, format_size as format_storage_size, scan_storage
from helpers.render_cache import filled_surface

# ==============================================================================
# INITIALIZATION & CONSTANTS
# ==============================================================================
SCREEN_WIDTH = 800
SCREEN_HEIGHT = 480
# Set by FileManagerView; this module is executed afresh each time it is opened.
screen = sounds = aero = font_title = font_body = font_hints = None

COLOR_PANEL = (12, 61, 91)
COLOR_BORDER = (106, 183, 205)
COLOR_ACCENT = (207, 250, 255)
COLOR_TEXT = (230, 235, 245)
COLOR_DIR = (250, 204, 21)
COLOR_DANGER = (239, 68, 68)
COLOR_MUTED = (190, 226, 236)
COLOR_LOCKED = (160, 194, 205)

# Absolute sandbox boundary: Cannot navigate or delete outside content/
SANDBOX_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
current_path = SANDBOX_ROOT

# Strictly whitelisted extensions eligible for deletion
DELETABLE_EXTENSIONS = {
    ".gba", ".nes", ".gb", ".gbc", ".sfc", ".smc", ".p8", ".zip",  # ROMs & packages
    ".sav", ".srm", ".state", ".state1", ".state2",                 # Saves & states
    ".png", ".jpg", ".jpeg",                                        # Artwork & icons
    ".mp3", ".wav", ".ogg"                                         # Audio & previews
}

# Protected folder names that cannot be deleted or pruned
PROTECTED_NAMES = {"system", "file_manager", "settings", "web_manager", "config", "sfx"}

# Navigation state
selected_index = 0
scroll_offset = 0
ITEMS_PER_PAGE = 11
entries = []
view = "files"
storage_results = queue.Queue()
storage_games = []
storage_errors = []
storage_selected = 0
storage_offset = 0
storage_scanning = False
storage_free = "Scanning..."

# Hold-to-delete state
confirm_delete_target = None
delete_hold_start = 0
DELETE_HOLD_DURATION_MS = 2000  # 2 full seconds required
delete_requires_release = False

# Protection alert banner state
blocked_reason = None
blocked_until = 0

# Input repeat timings
REPEAT_INITIAL_DELAY = 300
REPEAT_RATE = 110
last_repeat_time = 0
dir_press_start_time = 0
active_held_dir = None
STICK_DEADZONE = 0.55
current_time = 0
input_held = False

# ==============================================================================
# SAFETY VALIDATION & FILE HELPERS
# ==============================================================================
def format_size(bytes_val):
    if bytes_val < 1024:
        return f"{bytes_val} B"
    elif bytes_val < 1024**2:
        return f"{bytes_val / 1024:.1f} KB"
    elif bytes_val < 1024**3:
        return f"{bytes_val / (1024**2):.1f} MB"
    return f"{bytes_val / (1024**3):.2f} GB"

def is_item_deletable(target_path):
    """
    Validates whether an item can be modified/deleted.
    Returns: (can_delete: bool, reason: str)
    """
    abs_target = os.path.abspath(target_path)

    # 1. Jail check: Must be inside SANDBOX_ROOT and cannot be SANDBOX_ROOT itself
    if not abs_target.startswith(SANDBOX_ROOT) or abs_target == SANDBOX_ROOT:
        return False, "Cannot delete root system files."

    # 2. Check if inside a protected system folder
    rel_parts = [p.lower() for p in os.path.relpath(abs_target, SANDBOX_ROOT).split(os.sep)]
    if any(p in PROTECTED_NAMES for p in rel_parts):
        return False, "System utility items are permanently protected."

    # 3. If it's a directory, allow deletion ONLY for game folders (not top-level categories)
    if os.path.isdir(abs_target):
        if os.path.dirname(abs_target) == SANDBOX_ROOT:
            return False, "Cannot delete top-level category folders."
        return True, ""

    # 4. If it's a file, enforce strict whitelist
    _, ext = os.path.splitext(abs_target)
    if ext.lower() in DELETABLE_EXTENSIONS:
        return True, ""

    return False, f"Files with extension '{ext}' are protected."

def refresh_directory():
    global entries, selected_index, scroll_offset
    entries = []

    # Only show '..' if we are strictly deeper than SANDBOX_ROOT
    if current_path != SANDBOX_ROOT:
        parent = os.path.dirname(current_path)
        entries.append({
            "name": "..", 
            "is_dir": True, 
            "size": "--", 
            "full_path": parent,
            "deletable": False
        })

    try:
        items = os.listdir(current_path)
        dirs = []
        files = []
        for item in sorted(items, key=lambda s: s.lower()):
            full = os.path.join(current_path, item)
            is_dir = os.path.isdir(full)
            sz_str = "--"
            if not is_dir:
                try:
                    sz_str = format_size(os.path.getsize(full))
                except Exception:
                    sz_str = "Error"

            can_del, _ = is_item_deletable(full)
            entry_dict = {
                "name": item, 
                "is_dir": is_dir, 
                "size": sz_str, 
                "full_path": full,
                "deletable": can_del
            }
            if is_dir:
                dirs.append(entry_dict)
            else:
                files.append(entry_dict)

        entries.extend(dirs + files)
    except Exception as e:
        entries.append({
            "name": f"Access Denied: {e}", 
            "is_dir": False, 
            "size": "--", 
            "full_path": "",
            "deletable": False
        })

    selected_index = min(selected_index, max(0, len(entries) - 1))
    scroll_offset = max(0, min(scroll_offset, max(0, len(entries) - ITEMS_PER_PAGE)))


def scan_storage_background():
    try:
        sources = content_sources(SANDBOX_ROOT, sys.platform.startswith("linux"))
        games, errors = scan_storage(sources)
        try:
            free = format_storage_size(shutil.disk_usage(SANDBOX_ROOT).free)
        except OSError as error:
            errors.append(f"Free space unavailable: {error}")
            free = "Unavailable"
        storage_results.put((games, errors, free))
    except Exception as error:
        print(f"Storage scan failed: {error}", file=sys.stderr)
        storage_results.put(([], [f"Storage scan failed: {error}"], "Unavailable"))


def start_storage_scan():
    global storage_scanning
    if not storage_scanning:
        storage_scanning = True
        threading.Thread(target=scan_storage_background, daemon=True).start()


# ==============================================================================
# INPUT & STATE
# ==============================================================================
def step_frame(manager, events):
    global current_time, input_held, current_path, selected_index, scroll_offset, view
    global storage_games, storage_errors, storage_free, storage_selected, storage_offset
    global storage_scanning, confirm_delete_target, delete_hold_start, delete_requires_release
    global blocked_reason, blocked_until, last_repeat_time, dir_press_start_time, active_held_dir
    current_time = pygame.time.get_ticks()
    action = None

    joysticks = manager.joysticks = refresh_joysticks(manager.joysticks, events)
    for event in events:
        if event.type == pygame.QUIT:
            manager.running = False

        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_RETURN: action = "A"
            elif event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE): action = "B"
            elif event.key == pygame.K_y: action = "STORAGE"
            elif event.key == pygame.K_r: action = "REFRESH"
            elif event.key == pygame.K_q: manager.running = False

        elif event.type == pygame.JOYBUTTONDOWN:
            button = button_for_event(event, joysticks)
            if button == 0: action = "A"            # Confirm / Enter
            elif button == 1: action = "B"          # Back / Return
            elif button == 3: action = "STORAGE"
            elif button in [6, 7]: manager.running = False  # Start / Select to Exit
        elif event.type == pygame.MOUSEWHEEL and view == "storage":
            if event.y > 0: action = "UP"
            elif event.y < 0: action = "DOWN"

    # Joystick and Keyboard Directional Input
    raw_dir = None
    keys = pygame.key.get_pressed()
    if keys[pygame.K_UP]: raw_dir = "UP"
    elif keys[pygame.K_DOWN]: raw_dir = "DOWN"

    if not raw_dir and joysticks:
        for joy in joysticks:
            if joy.get_numhats() > 0:
                _, hy = joy.get_hat(0)
                if hy == 1: raw_dir = "UP"; break
                elif hy == -1: raw_dir = "DOWN"; break
            if joy.get_numaxes() >= 2:
                ay = joy.get_axis(1)
                if abs(ay) > STICK_DEADZONE:
                    raw_dir = "DOWN" if ay > 0 else "UP"
                    break

    # Repeat logic for list scrolling
    if raw_dir:
        if raw_dir != active_held_dir:
            active_held_dir = raw_dir
            dir_press_start_time = current_time
            last_repeat_time = current_time
            action = raw_dir
        else:
            if current_time - dir_press_start_time >= REPEAT_INITIAL_DELAY:
                if current_time - last_repeat_time >= REPEAT_RATE:
                    action = raw_dir
                    last_repeat_time = current_time
    else:
        active_held_dir = None

    # Continuous Polling for Hold-to-Delete Button (Key X / Gamepad Button 2)
    is_delete_held = False
    if keys[pygame.K_x] or keys[pygame.K_DELETE]:
        is_delete_held = True
    if not is_delete_held and joysticks:
        for joy in joysticks:
            if button_is_pressed(joy, 2):
                is_delete_held = True
                break
    if not is_delete_held and view == "files":
        delete_requires_release = False
    input_held = bool(raw_dir or is_delete_held)

    # ==========================================================================
    # ACTION HANDLING & STATE
    # ==========================================================================
    if not storage_results.empty():
        storage_games, storage_errors, storage_free = storage_results.get_nowait()
        for error in storage_errors:
            print(f"Storage: {error}", file=sys.stderr)
        storage_selected = min(storage_selected, max(0, len(storage_games) - 1))
        storage_offset = 0
        storage_scanning = False

    if view == "storage":
        if action in ("B", "STORAGE"):
            view = "files"
            delete_requires_release = True
        elif action in ("A", "REFRESH"):
            start_storage_scan()
        elif action == "DOWN" and storage_games:
            storage_selected = (storage_selected + 1) % len(storage_games)
        elif action == "UP" and storage_games:
            storage_selected = (storage_selected - 1) % len(storage_games)
        if storage_selected < storage_offset:
            storage_offset = storage_selected
        elif storage_selected >= storage_offset + 6:
            storage_offset = storage_selected - 5

    elif confirm_delete_target:
        # Cancel deletion on B or Backspace
        if action == "B":
            confirm_delete_target = None
            delete_hold_start = 0

        elif is_delete_held:
            if delete_hold_start == 0:
                delete_hold_start = current_time
            elif current_time - delete_hold_start >= DELETE_HOLD_DURATION_MS:
                # 2-second hold completed: delete item
                try:
                    if os.path.isdir(confirm_delete_target):
                        shutil.rmtree(confirm_delete_target)
                    else:
                        os.remove(confirm_delete_target)
                except Exception:
                    pass
                confirm_delete_target = None
                delete_hold_start = 0
                refresh_directory()
        else:
            # Button released early -> reset hold timer
            delete_hold_start = 0

    else:
        # Trigger Delete Prompt if X is pressed
        if action == "STORAGE":
            view = "storage"
            start_storage_scan()
        elif is_delete_held and not delete_requires_release and entries:
            target = entries[selected_index]
            if target["name"] != "..":
                can_del, reason = is_item_deletable(target["full_path"])
                if can_del:
                    confirm_delete_target = target["full_path"]
                    delete_hold_start = current_time
                    sounds.play("minor_select")
                else:
                    blocked_reason = reason
                    blocked_until = current_time + 2500

        if action == "DOWN" and entries:
            selected_index = (selected_index + 1) % len(entries)
            if selected_index >= scroll_offset + ITEMS_PER_PAGE:
                scroll_offset = selected_index - ITEMS_PER_PAGE + 1
            elif selected_index == 0:
                scroll_offset = 0

        elif action == "UP" and entries:
            selected_index = (selected_index - 1) % len(entries)
            if selected_index < scroll_offset:
                scroll_offset = selected_index
            elif selected_index == len(entries) - 1:
                scroll_offset = max(0, len(entries) - ITEMS_PER_PAGE)

        elif action == "A" and entries:
            target = entries[selected_index]
            if target["is_dir"]:
                cand_path = os.path.abspath(target["full_path"])
                if cand_path.startswith(SANDBOX_ROOT):
                    current_path = cand_path
                    selected_index = 0
                    scroll_offset = 0
                    refresh_directory()

        elif action == "B":
            if current_path == SANDBOX_ROOT:
                manager.running = False
            else:
                parent = os.path.dirname(current_path)
                if parent.startswith(SANDBOX_ROOT):
                    current_path = parent
                else:
                    current_path = SANDBOX_ROOT
                selected_index = 0
                scroll_offset = 0
                refresh_directory()

    if action in ("UP", "DOWN"):
        sounds.play("move")
    elif action in ("A", "STORAGE", "REFRESH"):
        sounds.play("minor_select")
    elif action == "B" and manager.running:
        sounds.play("back")


# ==============================================================================
# RENDERING
# ==============================================================================
def draw_frame():
    aero.draw(screen)

    if view == "storage":
        draw_header(screen, "Storage Overview", font_title,
                    "[UP/DOWN] Browse   [A/R] Refresh   [B/Y] Files", font_hints)
        screen.blit(font_body.render(f"Free on device: {storage_free}", True, COLOR_TEXT), (30, 75))
        if storage_scanning:
            screen.blit(font_body.render("Scanning game folders...", True, COLOR_TEXT), (30, 115))
        elif not storage_games:
            screen.blit(font_body.render("No games found.", True, COLOR_TEXT), (30, 115))
        for index in range(storage_offset, min(storage_offset + 6, len(storage_games))):
            game = storage_games[index]
            y = 110 + (index - storage_offset) * 48
            draw_glass_row(screen, (24, y, 752, 42), index == storage_selected)
            label = f"{game['name']}  ·  {game['category']}"
            while font_body.size(label)[0] > 550:
                label = label[:-1]
            screen.blit(font_body.render(label, True, COLOR_TEXT), (44, y + 11))
            size = format_storage_size(game["bytes"]) + (" *" if game["incomplete"] else "")
            text = font_body.render(size, True, COLOR_TEXT)
            screen.blit(text, (755 - text.get_width(), y + 11))
        if storage_errors and not storage_scanning:
            message = f"Incomplete scan ({len(storage_errors)} error(s)); see console."
            screen.blit(font_hints.render(message, True, (255, 222, 200)), (30, 420))
        screen.blit(font_hints.render("Read-only: includes game files and saves. * = incomplete size.",
                                      True, COLOR_MUTED), (30, 450))
        return

    # Top Header Panel
    pygame.draw.rect(screen, COLOR_PANEL, (0, 0, SCREEN_WIDTH, 48))
    pygame.draw.line(screen, COLOR_BORDER, (0, 48), (SCREEN_WIDTH, 48), 1)

    title_surf = font_title.render("SLAB FILE MANAGER", True, COLOR_ACCENT)
    screen.blit(title_surf, (20, 14))

    # Path Breadcrumb relative to content/
    rel_path = os.path.relpath(current_path, SANDBOX_ROOT)
    disp_path = "/content" if rel_path == "." else f"/content/{rel_path}".replace("\\", "/")
    if len(disp_path) > 52:
        disp_path = "..." + disp_path[-49:]
    path_surf = font_body.render(disp_path, True, COLOR_MUTED)
    screen.blit(path_surf, (SCREEN_WIDTH - path_surf.get_width() - 20, 16))

    # File List View
    list_y = 60
    item_height = 32
    visible_items = entries[scroll_offset : scroll_offset + ITEMS_PER_PAGE]

    for idx, item in enumerate(visible_items):
        actual_idx = scroll_offset + idx
        is_selected = (actual_idx == selected_index)
        y_pos = list_y + (idx * item_height)

        if is_selected:
            draw_glass_row(screen, (16, y_pos, SCREEN_WIDTH - 32, item_height - 2), True)

        # File type / Directory icon
        if item["is_dir"]:
            icon_tag = "[DIR]"
            icon_col = COLOR_DIR
        elif not item["deletable"]:
            icon_tag = "[LCK]"
            icon_col = COLOR_LOCKED
        else:
            icon_tag = "     "
            icon_col = COLOR_MUTED

        icon_surf = font_body.render(icon_tag, True, icon_col)
        screen.blit(icon_surf, (26, y_pos + 6))

        # File name
        if is_selected:
            name_color = (255, 255, 255)
        elif not item["deletable"] and not item["is_dir"]:
            name_color = COLOR_LOCKED
        else:
            name_color = COLOR_TEXT

        disp_name = item["name"]
        if len(disp_name) > 48:
            disp_name = disp_name[:45] + "..."
        name_surf = font_body.render(disp_name, True, name_color)
        screen.blit(name_surf, (80, y_pos + 6))

        sz_surf = font_body.render(item["size"], True, COLOR_MUTED)
        screen.blit(sz_surf, (SCREEN_WIDTH - sz_surf.get_width() - 30, y_pos + 6))

    # Bottom Control Bar / Rejection Banner
    if blocked_reason and current_time < blocked_until:
        pygame.draw.rect(screen, (40, 15, 20), (0, SCREEN_HEIGHT - 36, SCREEN_WIDTH, 36))
        pygame.draw.line(screen, COLOR_DANGER, (0, SCREEN_HEIGHT - 36), (SCREEN_WIDTH, SCREEN_HEIGHT - 36), 1)
        warn_surf = font_hints.render(f"PROTECTED: {blocked_reason}", True, (255, 120, 120))
        screen.blit(warn_surf, (SCREEN_WIDTH // 2 - warn_surf.get_width() // 2, SCREEN_HEIGHT - 24))
    else:
        pygame.draw.rect(screen, COLOR_PANEL, (0, SCREEN_HEIGHT - 36, SCREEN_WIDTH, 36))
        pygame.draw.line(screen, COLOR_BORDER, (0, SCREEN_HEIGHT - 36), (SCREEN_WIDTH, SCREEN_HEIGHT - 36), 1)
        controls_text = "[A] Open   [B] Back   [Y] Storage   [Hold X] Delete   [START/SELECT] Exit"
        c_surf = font_hints.render(controls_text, True, COLOR_TEXT)
        screen.blit(c_surf, (SCREEN_WIDTH // 2 - c_surf.get_width() // 2, SCREEN_HEIGHT - 24))

    # Hold-to-Confirm Deletion Modal
    if confirm_delete_target:
        modal_w, modal_h = 520, 180
        modal_x = SCREEN_WIDTH // 2 - modal_w // 2
        modal_y = SCREEN_HEIGHT // 2 - modal_h // 2

        overlay = filled_surface((SCREEN_WIDTH, SCREEN_HEIGHT), (0, 0, 0, 200))
        screen.blit(overlay, (0, 0))

        pygame.draw.rect(screen, (30, 66, 83), (modal_x, modal_y, modal_w, modal_h), border_radius=18)
        pygame.draw.rect(screen, COLOR_DANGER, (modal_x, modal_y, modal_w, modal_h), width=2, border_radius=10)

        warn_t1 = font_title.render("Confirm Permanent Deletion", True, COLOR_DANGER)
        target_name = os.path.basename(confirm_delete_target)
        if len(target_name) > 34:
            target_name = target_name[:31] + "..."
        warn_t2 = font_body.render(f"Hold [X] for 2s to delete: {target_name}", True, COLOR_TEXT)
        warn_t3 = font_hints.render("Release [X] or press [B] to Cancel", True, COLOR_MUTED)

        screen.blit(warn_t1, (modal_x + modal_w // 2 - warn_t1.get_width() // 2, modal_y + 18))
        screen.blit(warn_t2, (modal_x + modal_w // 2 - warn_t2.get_width() // 2, modal_y + 54))

        # Progress bar track
        bar_w, bar_h = 420, 14
        bar_x = modal_x + (modal_w - bar_w) // 2
        bar_y = modal_y + 92
        pygame.draw.rect(screen, (40, 25, 35), (bar_x, bar_y, bar_w, bar_h), border_radius=7)
        pygame.draw.rect(screen, (80, 50, 70), (bar_x, bar_y, bar_w, bar_h), width=1, border_radius=7)

        # Progress bar fill
        if delete_hold_start > 0:
            elapsed = current_time - delete_hold_start
            pct = min(1.0, elapsed / float(DELETE_HOLD_DURATION_MS))
            fill_w = int(bar_w * pct)
            if fill_w > 0:
                pygame.draw.rect(screen, COLOR_DANGER, (bar_x, bar_y, fill_w, bar_h), border_radius=7)

        screen.blit(warn_t3, (modal_x + modal_w // 2 - warn_t3.get_width() // 2, modal_y + 128))


class FileManagerView(views.View):
    def __init__(self, target, menu_sounds):
        super().__init__(target, menu_sounds)
        global screen, sounds, aero, font_title, font_body, font_hints
        screen, sounds, aero = target, menu_sounds, AeroBackground()
        font_title, font_body, font_hints = views.font(28), views.font(22), views.font(18)
        refresh_directory()

    def rate(self, events):
        return self.pacer.rate(events, active=input_held)

    def step(self, events):
        step_frame(self, events)

    def draw(self):
        draw_frame()


def create_view(target, menu_sounds):
    return FileManagerView(target, menu_sounds)


if __name__ == "__main__":
    # run_path does not register this module, so the view shares these globals.
    sys.exit(views.run_standalone(create_view, "Slab Zero - Protected File Manager"))