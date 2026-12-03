import os
import sys
import json
import pygame
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from helpers.controller_support import button_for_event, refresh_joysticks
from helpers.aero_theme import AeroBackground, draw_header
from helpers.menu_sounds import MenuSounds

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
sounds = MenuSounds()

SCREEN_WIDTH = 800
SCREEN_HEIGHT = 480
screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
clock = pygame.time.Clock()

font_lg = pygame.font.Font(None, 34)
font_md = pygame.font.Font(None, 24)
font_small = pygame.font.Font(None, 18)
aero = AeroBackground()

joysticks = refresh_joysticks([])
known_instance_ids = {joy.get_instance_id() for joy in joysticks}
selected_instance_id = joysticks[0].get_instance_id() if joysticks else None

# Load/Save Config Logic
config = {"deadzone": 0.55}
if os.path.exists(CONFIG_FILE):
    try:
        with open(CONFIG_FILE, "r") as f:
            config.update(json.load(f))
    except Exception: pass

def save_config():
    try:
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f, indent=2)
    except Exception: pass

running = True
while running:
    clock.tick(60)
    controller_change = 0

    events = pygame.event.get()
    joysticks = refresh_joysticks(joysticks, events)
    for event in events:
        if event.type == pygame.QUIT:
            running = False
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                running = False
            elif event.key == pygame.K_UP:
                config["deadzone"] = min(0.95, config["deadzone"] + 0.05)
                save_config()
                sounds.play("move")
            elif event.key == pygame.K_DOWN:
                config["deadzone"] = max(0.05, config["deadzone"] - 0.05)
                save_config()
                sounds.play("move")
            elif event.key == pygame.K_LEFT:
                controller_change = -1
            elif event.key == pygame.K_RIGHT:
                controller_change = 1
        elif event.type == pygame.JOYBUTTONDOWN:
            button = button_for_event(event, joysticks)
            if button == 1: # B Button to Exit
                running = False
            elif button == 4:
                controller_change = -1
            elif button == 5:
                controller_change = 1
        elif event.type == pygame.JOYHATMOTION:
            hx, hy = event.value
            if hy == 1: 
                config["deadzone"] = min(0.95, config["deadzone"] + 0.05)
                save_config()
                sounds.play("move")
            elif hy == -1: 
                config["deadzone"] = max(0.05, config["deadzone"] - 0.05)
                save_config()
                sounds.play("move")

    instance_ids = [joy.get_instance_id() for joy in joysticks]
    new_ids = set(instance_ids) - known_instance_ids
    if new_ids:
        selected_instance_id = next(instance_id for instance_id in reversed(instance_ids)
                                    if instance_id in new_ids)
    elif selected_instance_id not in instance_ids:
        selected_instance_id = instance_ids[0] if instance_ids else None
    if controller_change and instance_ids:
        index = instance_ids.index(selected_instance_id)
        selected_instance_id = instance_ids[(index + controller_change) % len(instance_ids)]
        sounds.play("move")
    known_instance_ids = set(instance_ids)

    aero.draw(screen)
    draw_header(screen, "Controller Calibration", font_lg,
                "[UP/DOWN] Deadzone   [B] Save & Exit", font_small)

    # Diagnostics Text
    dz_text = font_lg.render(f"System Deadzone: {config['deadzone']:.2f}", True, (222, 251, 255))
    screen.blit(dz_text, (50, 100))

    if joysticks:
        selected_index = instance_ids.index(selected_instance_id)
        joy = joysticks[selected_index]
        device_label = f"Controller {selected_index + 1}/{len(joysticks)}: {joy.get_name()}"
        while font_md.size(device_label)[0] > 700:
            device_label = device_label[:-1]
        screen.blit(font_md.render(device_label, True, (203, 241, 247)), (50, 150))
        # Draw Left Analog Stick visualizer
        center_x, center_y = 200, 300
        radius = 80
        
        # Deadzone circle
        dz_radius = int(radius * config["deadzone"])
        pygame.draw.circle(screen, (21, 91, 124), (center_x, center_y), radius)
        pygame.draw.circle(screen, (159, 228, 240), (center_x, center_y), radius, 2)
        pygame.draw.circle(screen, (125, 195, 214), (center_x, center_y), dz_radius, 2)

        # Plot current stick position
        ax = joy.get_axis(0) if joy.get_numaxes() > 0 else 0
        ay = joy.get_axis(1) if joy.get_numaxes() > 1 else 0
        plot_x = center_x + int(ax * radius)
        plot_y = center_y + int(ay * radius)
        
        # Color red if registering inside deadzone, green if outside
        is_active = abs(ax) > config["deadzone"] or abs(ay) > config["deadzone"]
        dot_color = (75, 220, 120) if is_active else (240, 80, 80)
        pygame.draw.circle(screen, dot_color, (plot_x, plot_y), 10)

        # Raw readouts
        raw_txt = font_md.render(f"X: {ax:.3f}   Y: {ay:.3f}", True, (200, 200, 200))
        screen.blit(raw_txt, (center_x - raw_txt.get_width()//2, center_y + 100))

        # Button matrix visualization
        for i in range(min(12, joy.get_numbuttons())):
            btn_x = 450 + (i % 4) * 70
            btn_y = 220 + (i // 4) * 70
            pressed = joy.get_button(i)
            c = (75, 220, 160) if pressed else (28, 103, 133)
            pygame.draw.circle(screen, c, (btn_x, btn_y), 25)
            pygame.draw.circle(screen, (168, 231, 242), (btn_x, btn_y), 25, 1)
            lbl = font_md.render(str(i), True, (255, 255, 255))
            screen.blit(lbl, (btn_x - lbl.get_width()//2, btn_y - lbl.get_height()//2))

    else:
        err = font_lg.render("No Gamepad Detected", True, (255, 225, 210))
        screen.blit(err, (50, 160))
        screen.blit(font_md.render("Connect a controller to begin.", True, (203, 241, 247)), (50, 195))

    screen.blit(font_small.render("[LEFT/RIGHT] or [LB/RB] Switch controller", True,
                                  (195, 234, 243)), (50, 445))

    pygame.display.flip()

sounds.exit()
pygame.quit()
sys.exit()