import pygame

from helpers import views
from helpers.aero_theme import draw_glass_row
from helpers.theme import color as theme_color


class OnScreenKeyboard:
    ROWS = (
        tuple("1234567890"),
        tuple("qwertyuiop"),
        tuple("asdfghjkl-"),
        tuple("zxcvbnm._@"),
        ("SHIFT", "SYMBOL", "SPACE", "DELETE", "DONE"),
    )
    SYMBOLS = (
        tuple("!#$%&*()+="),
        tuple("[]{}<>?/:;"),
        tuple("~^|\\'\",`_-"),
        tuple("zxcvbnm._@"),
        ("SHIFT", "SYMBOL", "SPACE", "DELETE", "DONE"),
    )

    def __init__(self, title, value="", secret=False):
        self.title = title
        self.value = value
        self.secret = secret
        self.row = 0
        self.column = 0
        self.shift = False
        self.symbols = False

    @property
    def rows(self):
        return self.SYMBOLS if self.symbols else self.ROWS

    def action(self, action):
        if action == "back":
            return "cancel"
        if action in ("up", "down"):
            self.row = (self.row + (-1 if action == "up" else 1)) % len(self.rows)
            self.column = min(self.column, len(self.rows[self.row]) - 1)
        elif action in ("left", "right"):
            self.column = (self.column + (-1 if action == "left" else 1)) % len(self.rows[self.row])
        elif action == "select":
            key = self.rows[self.row][self.column]
            if key == "DONE":
                return "done"
            if key == "DELETE":
                self.value = self.value[:-1]
            elif key == "SHIFT":
                self.shift = not self.shift
            elif key == "SYMBOL":
                self.symbols = not self.symbols
            elif key == "SPACE":
                self.value += " "
            else:
                self.value += key.upper() if self.shift else key
        return None

    def text(self, text):
        self.value += "".join(c for c in text if c.isprintable())

    def draw(self, screen, font, small):
        shade = pygame.Surface(screen.get_size(), pygame.SRCALPHA)
        shade.fill(theme_color("text_on_accent", 200))
        screen.blit(shade, (0, 0))
        draw_glass_row(screen, (24, 55, 752, 405))
        screen.blit(font.render(self.title, True, theme_color("text")), (48, 72))
        shown = "*" * len(self.value) if self.secret else self.value
        while small.size(shown)[0] > 685:
            shown = shown[1:]
        screen.blit(small.render(shown or "_", True, theme_color("text")), (48, 111))
        key_font = views.font(40)
        for row, keys in enumerate(self.rows):
            width = 690 // len(keys)
            for col, key in enumerate(keys):
                rect = pygame.Rect(50 + col * width, 148 + row * 53, width - 5, 47)
                draw_glass_row(screen, rect, row == self.row and col == self.column)
                label = key.upper() if self.shift and len(key) == 1 else key
                image = key_font.render(label, True, theme_color("text"))
                screen.blit(image, image.get_rect(center=rect.center))
        screen.blit(small.render("A: select   B: cancel   Type with keyboard too", True, theme_color("text_muted")),
                    (50, 424))
