import os
import queue
import shutil
import sys
import threading

import pygame

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from aero_theme import AeroBackground, draw_glass_row, draw_header
from controller_support import refresh_joysticks
from storage_stats import content_sources, format_size, scan_storage


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
CONTENT = os.path.join(ROOT, "content")
pygame.init()
pygame.joystick.init()
screen = pygame.display.set_mode((800, 480))
pygame.display.set_caption("Storage Manager")
clock = pygame.time.Clock()
title_font = pygame.font.Font(None, 34)
body_font = pygame.font.Font(None, 24)
small_font = pygame.font.Font(None, 18)
aero = AeroBackground()
joysticks = refresh_joysticks([])
results = queue.Queue()
games = []
errors = []
selected = 0
offset = 0
scanning = False
axis_held = False


def scan():
    try:
        sources = content_sources(CONTENT, sys.platform.startswith("linux"))
        found, problems = scan_storage(sources)
        try:
            free = format_size(shutil.disk_usage(CONTENT).free)
        except OSError as error:
            problems.append(f"Free space unavailable: {error}")
            free = "Unavailable"
        results.put((found, problems, free))
    except Exception as error:
        print(f"Storage scan failed: {error}", file=sys.stderr)
        results.put(([], [f"Storage scan failed: {error}"], "Unavailable"))


def start_scan():
    threading.Thread(target=scan, daemon=True).start()


start_scan()
scanning = True
free_space = "Scanning..."
running = True
while running:
    clock.tick(60)
    action = None
    events = pygame.event.get()
    for event in events:
        if event.type == pygame.QUIT:
            running = False
        elif event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                running = False
            elif event.key == pygame.K_UP:
                action = "UP"
            elif event.key == pygame.K_DOWN:
                action = "DOWN"
            elif event.key == pygame.K_r:
                action = "REFRESH"
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button == 1:
                running = False
            elif event.button == 3:
                action = "REFRESH"
        elif event.type == pygame.JOYHATMOTION:
            if event.value[1] > 0:
                action = "UP"
            elif event.value[1] < 0:
                action = "DOWN"
        elif event.type == pygame.MOUSEWHEEL:
            action = "UP" if event.y > 0 else "DOWN" if event.y < 0 else action
    joysticks = refresh_joysticks(joysticks, events)
    axis = next((joy.get_axis(1) for joy in joysticks
                 if joy.get_numaxes() >= 2 and abs(joy.get_axis(1)) > 0.55), 0)
    if axis and not axis_held:
        action = "DOWN" if axis > 0 else "UP"
    axis_held = bool(axis)

    if action == "REFRESH" and not scanning:
        scanning = True
        start_scan()
    elif action == "UP" and games:
        selected = (selected - 1) % len(games)
    elif action == "DOWN" and games:
        selected = (selected + 1) % len(games)
    if not results.empty():
        games, errors, free_space = results.get_nowait()
        for error in errors:
            print(f"Storage: {error}", file=sys.stderr)
        selected = min(selected, max(0, len(games) - 1))
        offset = 0
        scanning = False

    if selected < offset:
        offset = selected
    elif selected >= offset + 6:
        offset = selected - 5

    aero.draw(screen)
    draw_header(screen, "Storage Manager", title_font,
                "[UP/DOWN] Browse   [Y/R] Refresh   [B] Exit", small_font)
    screen.blit(body_font.render(f"Free on device: {free_space}", True, (225, 251, 255)), (30, 75))
    if scanning:
        screen.blit(body_font.render("Scanning game folders...", True, (225, 251, 255)), (30, 115))
    elif not games:
        screen.blit(body_font.render("No games found.", True, (225, 251, 255)), (30, 115))
    for index in range(offset, min(offset + 6, len(games))):
        game = games[index]
        y = 110 + (index - offset) * 48
        draw_glass_row(screen, (24, y, 752, 42), index == selected)
        label = f"{game['name']}  ·  {game['category']}"
        while body_font.size(label)[0] > 550:
            label = label[:-1]
        screen.blit(body_font.render(label, True, (245, 255, 255)), (44, y + 11))
        size = format_size(game["bytes"]) + (" *" if game["incomplete"] else "")
        text = body_font.render(size, True, (215, 250, 255))
        screen.blit(text, (755 - text.get_width(), y + 11))
    if errors and not scanning:
        message = f"Incomplete scan ({len(errors)} error(s)); see console."
        screen.blit(small_font.render(message, True, (255, 222, 200)), (30, 420))
    screen.blit(small_font.render("Read-only: includes game files and saves. * = incomplete size.",
                                  True, (195, 234, 243)), (30, 450))
    pygame.display.flip()

pygame.quit()
sys.exit(0)
