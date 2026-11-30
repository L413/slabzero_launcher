import os
import sys
import subprocess
import platform
import pygame
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from controller_support import refresh_joysticks

IS_LINUX = platform.system() == "Linux"

pygame.init()
pygame.joystick.init()
pygame.font.init()

SCREEN_WIDTH = 800
SCREEN_HEIGHT = 480
screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
pygame.display.set_caption("Wi-Fi Configuration")
clock = pygame.time.Clock()

font_large = pygame.font.Font(None, 34)
font_med = pygame.font.Font(None, 24)
font_small = pygame.font.Font(None, 18)

joysticks = refresh_joysticks([])

# --- BACKEND HARDWARE HOOKS ---
def get_wifi_networks():
    if IS_LINUX:
        try:
            # Force hardware rescan and dump structured data
            cmd = "nmcli -t -f IN-USE,SSID,SIGNAL,SECURITY dev wifi list --rescan yes"
            raw = subprocess.check_output(cmd, shell=True, text=True, timeout=10)
            networks = []
            seen = set()
            for line in raw.strip().split("\n"):
                if not line:
                    continue
                parts = line.split(":")
                if len(parts) >= 4:
                    in_use = (parts[0] == "*")
                    ssid = parts[1].strip()
                    signal = int(parts[2]) if parts[2].isdigit() else 50
                    sec = parts[3].strip() or "Open"
                    if ssid and ssid not in seen:
                        seen.add(ssid)
                        networks.append({"ssid": ssid, "signal": signal, "sec": sec, "active": in_use})
            return networks if networks else [{"ssid": "No Networks Found", "signal": 0, "sec": "", "active": False}]
        except Exception:
            pass
    # Windows Fallback Simulation
    return [
        {"ssid": "Home_Network_5G", "signal": 95, "sec": "WPA2", "active": True},
        {"ssid": "Workshop_IoT", "signal": 72, "sec": "WPA2", "active": False},
        {"ssid": "Portable_Hotspot", "signal": 54, "sec": "WPA3", "active": False},
        {"ssid": "Public_Open", "signal": 35, "sec": "Open", "active": False}
    ]

def connect_network(ssid, password):
    if IS_LINUX:
        try:
            if password:
                cmd = f"nmcli dev wifi connect '{ssid}' password '{password}'"
            else:
                cmd = f"nmcli dev wifi connect '{ssid}'"
            res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
            return res.returncode == 0
        except Exception:
            return False
    return True

KEYBOARD = [
    ["1","2","3","4","5","6","7","8","9","0","-","="],
    ["q","w","e","r","t","y","u","i","o","p","[","]"],
    ["a","s","d","f","g","h","j","k","l",";","'","BACK"],
    ["z","x","c","v","b","n","m",",",".","/","SPACE","ENTER"]
]

STICK_DEADZONE = 0.55
analog_debounced = False

state = "SCANNING"
networks = []
selected_idx = 0
list_scroll = 0
kb_row, kb_col = 0, 0
entered_password = ""
status_msg = ""
status_timer = 0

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
            if event.key == pygame.K_ESCAPE:
                if state == "PASSWORD": state = "LIST"
                else: running = False
            elif event.key == pygame.K_UP: action = "UP"
            elif event.key == pygame.K_DOWN: action = "DOWN"
            elif event.key == pygame.K_LEFT: action = "LEFT"
            elif event.key == pygame.K_RIGHT: action = "RIGHT"
            elif event.key in (pygame.K_RETURN, pygame.K_SPACE): action = "CONFIRM"
            elif event.key == pygame.K_BACKSPACE: action = "BACKSPACE"
        elif event.type == pygame.JOYHATMOTION:
            hx, hy = event.value
            if hx == 1: action = "RIGHT"
            elif hx == -1: action = "LEFT"
            elif hy == -1: action = "DOWN"
            elif hy == 1: action = "UP"
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button == 0: action = "CONFIRM"
            elif event.button == 1:
                if state == "PASSWORD": state = "LIST"
                else: running = False

    joysticks = refresh_joysticks(joysticks, events)
    # Joystick Axis Polling with Debounce
    if joysticks and joysticks[0].get_numaxes() >= 2:
        ax_x = joysticks[0].get_axis(0)
        ax_y = joysticks[0].get_axis(1)
        if abs(ax_x) > STICK_DEADZONE or abs(ax_y) > STICK_DEADZONE:
            if not analog_debounced:
                if abs(ax_x) > abs(ax_y):
                    action = "RIGHT" if ax_x > 0 else "LEFT"
                else:
                    action = "DOWN" if ax_y > 0 else "UP"
                analog_debounced = True
        else:
            analog_debounced = False

    if state == "SCANNING":
        screen.fill((10, 15, 24))
        txt = font_large.render("Scanning Wi-Fi Networks...", True, (200, 220, 240))
        screen.blit(txt, (SCREEN_WIDTH // 2 - txt.get_width() // 2, 220))
        pygame.display.flip()
        networks = get_wifi_networks()
        state = "LIST"
        continue

    if state == "LIST":
        if action == "DOWN" and networks:
            selected_idx = (selected_idx + 1) % len(networks)
        elif action == "UP" and networks:
            selected_idx = (selected_idx - 1) % len(networks)
        elif action == "CONFIRM" and networks:
            chosen = networks[selected_idx]
            if chosen["sec"] == "Open" or chosen["ssid"] == "No Networks Found":
                state = "CONNECTING"
            else:
                entered_password = ""
                kb_row, kb_col = 0, 0
                state = "PASSWORD"

    elif state == "PASSWORD":
        if action == "UP": kb_row = (kb_row - 1) % len(KEYBOARD)
        elif action == "DOWN": kb_row = (kb_row + 1) % len(KEYBOARD)
        elif action == "LEFT": kb_col = (kb_col - 1) % len(KEYBOARD[kb_row])
        elif action == "RIGHT": kb_col = (kb_col + 1) % len(KEYBOARD[kb_row])
        elif action == "BACKSPACE":
            entered_password = entered_password[:-1]
        elif action == "CONFIRM":
            key_char = KEYBOARD[kb_row][kb_col]
            if key_char == "ENTER":
                state = "CONNECTING"
            elif key_char == "BACK":
                entered_password = entered_password[:-1]
            elif key_char == "SPACE":
                entered_password += " "
            else:
                entered_password += key_char

    if state == "CONNECTING":
        screen.fill((10, 15, 24))
        target_ssid = networks[selected_idx]["ssid"]
        txt = font_large.render(f"Connecting to {target_ssid}...", True, (200, 220, 240))
        screen.blit(txt, (SCREEN_WIDTH // 2 - txt.get_width() // 2, 220))
        pygame.display.flip()

        ok = connect_network(target_ssid, entered_password)
        status_msg = f"Connected to {target_ssid}" if ok else "Connection Failed"
        status_timer = current_time + 1500
        state = "STATUS"

    if state == "STATUS":
        if current_time > status_timer:
            state = "SCANNING"

    # --- RENDERING ---
    screen.fill((10, 16, 26))

    pygame.draw.rect(screen, (18, 28, 44), (0, 0, SCREEN_WIDTH, 60))
    title = font_large.render("Network Settings", True, (240, 245, 255))
    screen.blit(title, (24, 15))
    hint = font_small.render("[D-PAD/STICK] Move   [A] Select   [B] Back/Exit", True, (140, 160, 180))
    screen.blit(hint, (SCREEN_WIDTH - hint.get_width() - 24, 22))

    if state == "LIST":
        max_visible = 6
        if selected_idx < list_scroll:
            list_scroll = selected_idx
        elif selected_idx >= list_scroll + max_visible:
            list_scroll = selected_idx - max_visible + 1

        for i in range(list_scroll, min(len(networks), list_scroll + max_visible)):
            item = networks[i]
            y = 75 + (i - list_scroll) * 60
            is_sel = (i == selected_idx)

            if is_sel:
                pygame.draw.rect(screen, (32, 64, 100), (20, y, SCREEN_WIDTH - 40, 52), border_radius=8)
                pygame.draw.rect(screen, (75, 140, 220), (20, y, SCREEN_WIDTH - 40, 52), width=2, border_radius=8)
            else:
                pygame.draw.rect(screen, (16, 24, 36), (20, y, SCREEN_WIDTH - 40, 52), border_radius=8)

            txt_color = (255, 255, 255) if is_sel else (180, 190, 205)
            s_name = font_med.render(item["ssid"], True, txt_color)
            screen.blit(s_name, (40, y + 16))

            sec_txt = font_small.render(item["sec"], True, (130, 150, 170))
            screen.blit(sec_txt, (SCREEN_WIDTH - 220, y + 18))

            sig_pct = item["signal"]
            bars = max(1, min(4, sig_pct // 25))
            for b in range(4):
                bx = SCREEN_WIDTH - 90 + (b * 10)
                bh = 6 + (b * 4)
                by = y + 36 - bh
                b_color = (75, 200, 120) if b < bars else (40, 55, 70)
                pygame.draw.rect(screen, b_color, (bx, by, 6, bh), border_radius=2)

            if item["active"]:
                connected_tag = font_small.render("CONNECTED", True, (75, 220, 120))
                screen.blit(connected_tag, (SCREEN_WIDTH - 330, y + 18))

    elif state == "PASSWORD":
        target_ssid = networks[selected_idx]["ssid"]
        pwd_label = font_med.render(f"Password for: {target_ssid}", True, (210, 225, 245))
        screen.blit(pwd_label, (50, 80))

        pygame.draw.rect(screen, (16, 24, 38), (50, 110, SCREEN_WIDTH - 100, 42), border_radius=6)
        pygame.draw.rect(screen, (60, 110, 170), (50, 110, SCREEN_WIDTH - 100, 42), width=2, border_radius=6)
        masked = "*" * len(entered_password)
        pwd_surf = font_large.render(masked + ("_" if (current_time // 400) % 2 == 0 else ""), True, (255, 255, 255))
        screen.blit(pwd_surf, (64, 118))

        start_y = 175
        for r_i, row in enumerate(KEYBOARD):
            key_w = 54
            key_h = 42
            total_w = len(row) * (key_w + 6)
            start_x = (SCREEN_WIDTH - total_w) // 2

            for c_i, ch in enumerate(row):
                kx = start_x + c_i * (key_w + 6)
                ky = start_y + r_i * (key_h + 8)
                is_cur_key = (r_i == kb_row and c_i == kb_col)

                bg_c = (50, 110, 180) if is_cur_key else (22, 34, 52)
                border_c = (140, 200, 255) if is_cur_key else (40, 55, 78)

                kw = key_w * 2 if ch in ("SPACE", "ENTER", "BACK") else key_w
                pygame.draw.rect(screen, bg_c, (kx, ky, kw, key_h), border_radius=6)
                pygame.draw.rect(screen, border_c, (kx, ky, kw, key_h), width=1, border_radius=6)

                lbl = font_med.render(ch, True, (255, 255, 255))
                screen.blit(lbl, (kx + kw // 2 - lbl.get_width() // 2, ky + key_h // 2 - lbl.get_height() // 2))

    elif state == "STATUS":
        col = (75, 220, 120) if "Connected" in status_msg else (240, 80, 80)
        s_txt = font_large.render(status_msg, True, col)
        screen.blit(s_txt, (SCREEN_WIDTH // 2 - s_txt.get_width() // 2, 230))

    pygame.display.flip()

pygame.quit()
sys.exit()