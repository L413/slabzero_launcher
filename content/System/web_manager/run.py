import os
import sys
import socket
import subprocess
import secrets
import pygame
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))
from helpers.aero_theme import AeroBackground, draw_glass_row, draw_header
from helpers.menu_sounds import MenuSounds
from helpers.frame_pacing import MenuFramePacer
from helpers.render_cache import CachedFont
from helpers.warp_transition import WarpPresenter

def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Connecting to a public address routes through the active local network interface
        s.connect(('8.8.8.8', 1))
        ip = s.getsockname()[0]
    except Exception:
        ip = '127.0.0.1'
    finally:
        s.close()
    return ip

pygame.init()
sounds = MenuSounds()
screen = pygame.display.set_mode((800, 480))
pygame.mouse.set_visible(False)
warp_presenter = WarpPresenter(screen)
pygame.display.set_caption("Web File Manager")
font_large = CachedFont(pygame.font.Font(None, 36))
font_small = CachedFont(pygame.font.Font(None, 24))
font_hint = CachedFont(pygame.font.Font(None, 18))
aero = AeroBackground()

# Start Flask server as a background subprocess
server_script = os.path.join(os.path.dirname(__file__), "server.py")
access_code = secrets.token_hex(8)
server_env = os.environ.copy()
server_env["SLABZERO_INSTALL_CODE"] = access_code
proc = subprocess.Popen([sys.executable, server_script], env=server_env)

local_ip = get_local_ip()
url_str = f"http://{local_ip}:8080"

clock = pygame.time.Clock()
pacer = MenuFramePacer()
warp_presenter.fps = pacer.settings["launcher_fps"]
next_server_check = 0
server_stopped = False
running = True

while running:
    events = pygame.event.get()
    for event in events:
        if event.type == pygame.QUIT:
            running = False
        elif event.type in (pygame.KEYDOWN, pygame.JOYBUTTONDOWN):
            # Press any key or gamepad button to shut down the server and exit
            running = False

    aero.draw(screen)
    draw_header(screen, "Wireless Content Manager", font_large,
                "Press any button to exit", font_hint)
    draw_glass_row(screen, (80, 105, 640, 275))
    
    t1 = font_large.render("Connect to your handheld", True, (222, 251, 255))
    instructions = "Open this URL on your PC or phone browser to upload games:"
    if local_ip == "127.0.0.1":
        instructions = "No network detected. Connect to Wi-Fi to upload from another device."
    t2 = font_small.render(instructions, True, (200, 210, 225))
    t3 = font_large.render(url_str, True, (255, 255, 255))
    t4 = font_small.render(f"Access code: {access_code}", True, (255, 255, 255))
    t5 = font_small.render("Press any button on the console to stop and return.", True, (195, 234, 243))
    now = pygame.time.get_ticks()
    if now >= next_server_check:
        server_stopped = proc.poll() is not None
        next_server_check = now + 1000
    if server_stopped:
        t5 = font_small.render("Web installer stopped unexpectedly. Check the console log.", True, (255, 120, 120))

    screen.blit(t1, (400 - t1.get_width() // 2, 120))
    screen.blit(t2, (400 - t2.get_width() // 2, 190))
    screen.blit(t3, (400 - t3.get_width() // 2, 235))
    screen.blit(t4, (400 - t4.get_width() // 2, 290))
    screen.blit(t5, (400 - t5.get_width() // 2, 340))

    warp_presenter.present(screen)
    clock.tick(pacer.rate(events))

# Kill background server cleanly before exiting
proc.terminate()
try:
    proc.wait(timeout=5)
except subprocess.TimeoutExpired:
    proc.kill()
    proc.wait()
sounds.exit()
pygame.quit()
sys.exit(0)