import os
import sys
import socket
import subprocess
import secrets
import pygame
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from helpers import views
from helpers.aero_theme import AeroBackground, draw_glass_row, draw_header
from helpers.controller_support import refresh_joysticks

def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(1)
        # Connecting to a public address routes through the active local network interface
        s.connect(('8.8.8.8', 1))
        ip = s.getsockname()[0]
    except OSError as error:
        print(f"Cannot determine the Web File Manager address: {error}", file=sys.stderr)
        ip = '127.0.0.1'
    finally:
        s.close()
    return ip

class WebManagerView(views.View):
    def __init__(self, screen, sounds):
        super().__init__(screen, sounds)
        self.font_large, self.font_small, self.font_hint = views.font(36), views.font(24), views.font(18)
        self.aero = AeroBackground()
        self.next_server_check = 0
        self.server_stopped = False
        server_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py")
        self.access_code = secrets.token_hex(8)
        server_env = os.environ.copy()
        server_env["SLABZERO_INSTALL_CODE"] = self.access_code
        self.local_ip = get_local_ip()
        self.url = f"http://{self.local_ip}:8080"
        # Start Flask server as a background subprocess
        self.proc = subprocess.Popen([sys.executable, server_script], env=server_env)

    def step(self, events):
        self.joysticks = refresh_joysticks(self.joysticks, events)
        for event in events:
            if event.type in (pygame.QUIT, pygame.KEYDOWN, pygame.JOYBUTTONDOWN,
                              pygame.FINGERDOWN, pygame.MOUSEBUTTONDOWN):
                self.running = False
            elif event.type == pygame.JOYHATMOTION and event.value != (0, 0):
                self.running = False
        now = pygame.time.get_ticks()
        if now >= self.next_server_check:
            self.server_stopped = self.proc.poll() is not None
            self.next_server_check = now + 1000

    def draw(self):
        screen, font_large, font_small = self.screen, self.font_large, self.font_small
        self.aero.draw(screen)
        draw_header(screen, "Wireless Content Manager", font_large,
                    "Press any button or tap to exit", self.font_hint)
        draw_glass_row(screen, (80, 105, 640, 275))

        t1 = font_large.render("Connect to your handheld", True, (222, 251, 255))
        instructions = "Open this URL on your PC or phone browser to upload games:"
        if self.local_ip == "127.0.0.1":
            instructions = "No network detected. Connect to Wi-Fi to upload from another device."
        t2 = font_small.render(instructions, True, (200, 210, 225))
        t3 = font_large.render(self.url, True, (255, 255, 255))
        t4 = font_small.render(f"Access code: {self.access_code}", True, (255, 255, 255))
        t5 = font_small.render("Press any button or tap the screen to stop and return.", True, (195, 234, 243))
        if self.server_stopped:
            t5 = font_small.render("Web installer stopped unexpectedly. Check the console log.", True, (255, 120, 120))

        screen.blit(t1, (400 - t1.get_width() // 2, 120))
        screen.blit(t2, (400 - t2.get_width() // 2, 190))
        screen.blit(t3, (400 - t3.get_width() // 2, 235))
        screen.blit(t4, (400 - t4.get_width() // 2, 290))
        screen.blit(t5, (400 - t5.get_width() // 2, 340))

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=1)


def create_view(screen, sounds):
    return WebManagerView(screen, sounds)


if __name__ == "__main__":
    sys.exit(views.run_standalone(create_view, "Web File Manager"))