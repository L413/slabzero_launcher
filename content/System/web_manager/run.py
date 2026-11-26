import os
import sys
import socket
import subprocess
import pygame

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
screen = pygame.display.set_mode((800, 480))
pygame.display.set_caption("Web File Manager")
font_large = pygame.font.Font(None, 36)
font_small = pygame.font.Font(None, 24)

# Start Flask server as a background subprocess
server_script = os.path.join(os.path.dirname(__file__), "server.py")
proc = subprocess.Popen([sys.executable, server_script])

local_ip = get_local_ip()
url_str = f"http://{local_ip}:8080"

clock = pygame.time.Clock()
running = True

while running:
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
        elif event.type in (pygame.KEYDOWN, pygame.JOYBUTTONDOWN):
            # Press any key or gamepad button to shut down the server and exit
            running = False

    screen.fill((14, 23, 38))
    
    t1 = font_large.render("Wireless Content Manager", True, (56, 189, 248))
    t2 = font_small.render("Open this URL on your PC or phone browser to upload games:", True, (200, 210, 225))
    t3 = font_large.render(url_str, True, (255, 255, 255))
    t4 = font_small.render("Press any button on the console to stop and return.", True, (148, 163, 184))

    screen.blit(t1, (400 - t1.get_width() // 2, 120))
    screen.blit(t2, (400 - t2.get_width() // 2, 190))
    screen.blit(t3, (400 - t3.get_width() // 2, 235))
    screen.blit(t4, (400 - t4.get_width() // 2, 340))

    pygame.display.flip()
    clock.tick(30)

# Kill background server cleanly before exiting
proc.terminate()
pygame.quit()
sys.exit(0)