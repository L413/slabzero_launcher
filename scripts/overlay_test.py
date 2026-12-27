#!/usr/bin/env python3
"""Test a keyboard-controlled overlay in an isolated Sway session."""

import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time


def run_game():
    import pygame

    pygame.display.init()
    pygame.font.init()
    pygame.display.set_caption("SlabZero Test Game")
    screen = pygame.display.set_mode((800, 480), pygame.FULLSCREEN)
    title = pygame.font.Font(None, 42)
    small = pygame.font.Font(None, 27)
    clock = pygame.time.Clock()
    started = time.monotonic()
    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
        screen.fill((16, 95, 78))
        screen.blit(title.render("Dummy game", True, (255, 255, 255)), (260, 145))
        screen.blit(small.render("Press F12 to open the overlay", True, (255, 255, 255)), (220, 220))
        elapsed = int(time.monotonic() - started)
        screen.blit(small.render(f"Game running: {elapsed}s", True, (255, 255, 255)), (285, 270))
        screen.blit(small.render("Press Q to end the test", True, (255, 255, 255)), (250, 325))
        pygame.display.flip()
        clock.tick(30)
    pygame.quit()


def run_overlay():
    import pygame

    pygame.display.init()
    pygame.font.init()
    pygame.display.set_caption("SlabZero Test Overlay")
    screen = pygame.display.set_mode((400, 220))
    title = pygame.font.Font(None, 38)
    small = pygame.font.Font(None, 26)
    clock = pygame.time.Clock()
    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                subprocess.run(
                    ["swaymsg", '[title="^SlabZero Test Overlay$"] move scratchpad'],
                    check=True,
                )
        screen.fill((18, 39, 70))
        screen.blit(title.render("Overlay test", True, (255, 255, 255)), (95, 45))
        screen.blit(small.render("The game continues underneath.", True, (220, 240, 255)), (48, 105))
        screen.blit(small.render("Escape: return to game", True, (220, 240, 255)), (80, 155))
        pygame.display.flip()
        clock.tick(30)
    pygame.quit()


def main():
    if sys.argv[1:] == ["--game"]:
        run_game()
        return
    if sys.argv[1:] == ["--overlay"]:
        run_overlay()
        return
    if sys.argv[1:]:
        print("Usage: python3 scripts/overlay_test.py", file=sys.stderr)
        sys.exit(2)
    if not os.environ.get("WAYLAND_DISPLAY"):
        print("This test needs a running Wayland desktop such as WSLg.", file=sys.stderr)
        sys.exit(1)

    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))}"
    config = f"""\
xwayland disable
output * resolution 800x480
default_border none
focus_follows_mouse no
for_window [title="^SlabZero Test Overlay$"] floating enable, resize set width 400 height 220, move position center, move scratchpad
bindsym F12 [title="^SlabZero Test Overlay$"] scratchpad show
bindsym q exit
exec {command} --game
exec {command} --overlay
"""
    env = os.environ.copy()
    env["SDL_VIDEODRIVER"] = "wayland"
    if os.environ.get("WSL_DISTRO_NAME"):
        env.setdefault("WLR_RENDERER", "pixman")
    with tempfile.TemporaryDirectory(prefix="slabzero-overlay-test-") as directory:
        config_path = Path(directory) / "sway.conf"
        config_path.write_text(config, encoding="utf-8")
        try:
            result = subprocess.run(["sway", "-c", str(config_path)], env=env, check=False)
        except FileNotFoundError as error:
            print(f"Cannot start overlay test: {error}", file=sys.stderr)
            sys.exit(1)
        if result.returncode:
            print(f"Overlay test failed (exit {result.returncode}).", file=sys.stderr)
            sys.exit(result.returncode)


if __name__ == "__main__":
    main()
