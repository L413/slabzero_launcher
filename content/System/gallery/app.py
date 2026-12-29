import os
from pathlib import Path
import sys

import pygame

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from helpers.aero_theme import AeroBackground, draw_glass_row, draw_header
from helpers.controller_support import button_for_event, refresh_joysticks
from helpers.menu_sounds import MenuSounds
from helpers.frame_pacing import MenuFramePacer
from helpers.render_cache import CachedFont, filled_surface
from helpers.warp_transition import WarpPresenter


SCREENSHOTS = ROOT / "screenshots"
WIDTH, HEIGHT = 800, 480
COLUMNS, ROWS = 3, 3
PER_PAGE = COLUMNS * ROWS
DEADZONE = 0.55


def fit_text(text, font, width):
    while text and font.size(text)[0] > width:
        text = text[:-1]
    return text


def scaled_image(image, size):
    width, height = image.get_size()
    scale = min(size[0] / width, size[1] / height)
    return pygame.transform.smoothscale(image, (max(1, round(width * scale)),
                                                max(1, round(height * scale))))


class Gallery:
    def __init__(self, directory):
        self.directory = directory
        self.files = []
        self.selected = 0
        self.fullscreen = False
        self.confirm_delete = False
        self.error = ""
        self.image = None
        self.preview = None
        self.fullscreen_image = None
        self.thumbnails = {}
        self.refresh()

    def refresh(self):
        selected = self.files[self.selected] if self.files else None
        try:
            self.files = sorted(
                (path for path in self.directory.iterdir()
                 if path.is_file() and path.suffix.lower() == ".png"),
                key=lambda path: path.name.lower(), reverse=True,
            )
            self.error = ""
        except FileNotFoundError:
            self.files = []
            self.error = ""
        except OSError as error:
            self.files = []
            self.error = f"Cannot read screenshots: {error}"
            print(self.error, file=sys.stderr)
        self.selected = self.files.index(selected) if selected in self.files else 0
        self.fullscreen = False
        self.thumbnails.clear()
        self.load_selected()

    def load_selected(self):
        self.image = None
        self.preview = None
        self.fullscreen_image = None
        if not self.files:
            return
        path = self.files[self.selected]
        try:
            self.image = pygame.image.load(str(path)).convert()
            self.preview = scaled_image(self.image, (380, 248))
            self.fullscreen_image = scaled_image(self.image, (780, 430))
            self.error = ""
        except (OSError, pygame.error) as error:
            self.error = f"Cannot open {path.name}: {error}"
            self.fullscreen = False
            print(self.error, file=sys.stderr)
        for visible_path in self.visible_files()[1]:
            self.thumbnail(visible_path)

    def move(self, offset):
        if self.files:
            selected = max(0, min(len(self.files) - 1, self.selected + offset))
            if selected != self.selected:
                self.selected = selected
                self.load_selected()

    def delete_selected(self):
        if not self.files:
            return
        path = self.files[self.selected]
        try:
            path.unlink()
        except OSError as error:
            self.error = f"Cannot delete {path.name}: {error}"
            print(self.error, file=sys.stderr)
            return
        self.files.pop(self.selected)
        self.selected = min(self.selected, len(self.files) - 1) if self.files else 0
        self.error = ""
        self.thumbnails.clear()
        self.load_selected()

    def thumbnail(self, path):
        if path not in self.thumbnails:
            if self.files and path == self.files[self.selected] and self.image is None:
                self.thumbnails[path] = None
                return None
            try:
                image = self.image if self.files and path == self.files[self.selected] else pygame.image.load(str(path)).convert()
                self.thumbnails[path] = scaled_image(image, (96, 65))
            except (OSError, pygame.error) as error:
                self.thumbnails[path] = None
                print(f"Cannot open {path.name}: {error}", file=sys.stderr)
        return self.thumbnails[path]

    def visible_files(self):
        start = (self.selected // PER_PAGE) * PER_PAGE
        visible = self.files[start:start + PER_PAGE]
        self.thumbnails = {path: image for path, image in self.thumbnails.items() if path in visible}
        return start, visible


def thumbnail_rect(index):
    return pygame.Rect(28 + index % COLUMNS * 110, 97 + index // COLUMNS * 93, 102, 80)


DELETE_CONFIRM_RECT = pygame.Rect(245, 250, 140, 42)
DELETE_CANCEL_RECT = pygame.Rect(415, 250, 140, 42)


def draw_gallery(screen, gallery, aero, title_font, font, small_font):
    aero.draw(screen)
    if gallery.fullscreen and gallery.image is not None:
        screen.fill((5, 23, 37))
        image = gallery.fullscreen_image
        screen.blit(image, image.get_rect(center=(400, 225)))
        text = small_font.render("Left / right: previous / next    Circle / Esc: back", True, (220, 244, 250))
        screen.blit(text, text.get_rect(center=(400, 460)))
        return

    draw_header(screen, "Screenshot Gallery", title_font, "R / Triangle: refresh    Esc / Circle: back", small_font)
    draw_glass_row(screen, (18, 74, 344, 320))
    draw_glass_row(screen, (376, 74, 406, 320))
    if not gallery.files:
        message = gallery.error or "No screenshots yet"
        screen.blit(font.render(fit_text(message, font, 310), True, (235, 250, 255)), (35, 115))
        screen.blit(small_font.render("Capture one from the game overlay.", True, (191, 226, 238)), (35, 145))
    else:
        start, visible = gallery.visible_files()
        for index, path in enumerate(visible):
            rect = thumbnail_rect(index)
            draw_glass_row(screen, rect, selected=start + index == gallery.selected)
            image = gallery.thumbnails.get(path)
            if image is not None:
                screen.blit(image, image.get_rect(center=rect.center))
            else:
                text = small_font.render("Unavailable", True, (240, 218, 198))
                screen.blit(text, text.get_rect(center=rect.center))
        if gallery.image is not None:
            image = gallery.preview
            screen.blit(image, image.get_rect(center=(579, 222)))
        else:
            text = font.render("Screenshot unavailable", True, (255, 220, 195))
            screen.blit(text, text.get_rect(center=(579, 220)))
        name = fit_text(gallery.files[gallery.selected].name, small_font, 370)
        screen.blit(small_font.render(name, True, (220, 244, 250)), (394, 361))
        counter = f"{gallery.selected + 1} / {len(gallery.files)}"
        screen.blit(font.render(counter, True, (235, 250, 255)), (28, 410))
        hint = "Arrows / D-pad: browse    Enter / X: view    Del / Square: delete"
        screen.blit(small_font.render(hint, True, (220, 244, 250)), (174, 413))
    if gallery.error and gallery.files:
        screen.blit(small_font.render(fit_text(gallery.error, small_font, 740), True, (255, 220, 195)),
                    (28, 449))
    if gallery.confirm_delete:
        overlay = filled_surface((WIDTH, HEIGHT), (0, 0, 0, 150))
        screen.blit(overlay, (0, 0))
        dialog = pygame.Rect(180, 155, 440, 165)
        pygame.draw.rect(screen, (9, 41, 75), dialog, border_radius=14)
        pygame.draw.rect(screen, (127, 207, 225), dialog, width=1, border_radius=14)
        filename = fit_text(gallery.files[gallery.selected].name, small_font, 390)
        prompt = font.render(f"Delete {filename}?", True, (240, 250, 255))
        screen.blit(prompt, prompt.get_rect(center=(400, 200)))
        draw_glass_row(screen, DELETE_CONFIRM_RECT, selected=True)
        draw_glass_row(screen, DELETE_CANCEL_RECT)
        yes = small_font.render("Delete (Enter / X)", True, (13, 57, 78))
        no = small_font.render("Cancel (Esc / Circle)", True, (220, 244, 250))
        screen.blit(yes, yes.get_rect(center=DELETE_CONFIRM_RECT.center))
        screen.blit(no, no.get_rect(center=DELETE_CANCEL_RECT.center))


def main():
    pygame.init()
    pygame.joystick.init()
    pygame.font.init()
    sounds = MenuSounds()
    screen = pygame.display.set_mode((WIDTH, HEIGHT))
    pygame.mouse.set_visible(False)
    warp_presenter = WarpPresenter(screen)
    pygame.display.set_caption("Slab Zero - Gallery")
    clock = pygame.time.Clock()
    pacer = MenuFramePacer()
    warp_presenter.fps = pacer.settings["launcher_fps"]
    title_font = CachedFont(pygame.font.Font(None, 30))
    font = CachedFont(pygame.font.Font(None, 22))
    small_font = CachedFont(pygame.font.Font(None, 18))
    aero = AeroBackground()
    gallery = Gallery(SCREENSHOTS)
    joysticks = refresh_joysticks([])
    held_axes = set()
    running = True
    while running:
        events = pygame.event.get()
        clock.tick(pacer.rate(events))
        joysticks = refresh_joysticks(joysticks, events)
        for event in events:
            previous_selection = gallery.selected
            was_confirming_delete = gallery.confirm_delete
            action = None
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                action = {
                    pygame.K_LEFT: "left", pygame.K_RIGHT: "right",
                    pygame.K_UP: "up", pygame.K_DOWN: "down",
                    pygame.K_RETURN: "select", pygame.K_SPACE: "select",
                    pygame.K_ESCAPE: "back", pygame.K_r: "refresh",
                    pygame.K_DELETE: "delete",
                }.get(event.key)
            elif event.type == pygame.JOYBUTTONDOWN:
                action = {
                    0: "select", 1: "back", 2: "delete", 3: "refresh",
                }.get(button_for_event(event, joysticks))
            elif event.type == pygame.JOYHATMOTION:
                if event.value[0]:
                    action = "right" if event.value[0] > 0 else "left"
                elif event.value[1]:
                    action = "up" if event.value[1] > 0 else "down"
            elif event.type == pygame.JOYAXISMOTION and event.axis in (0, 1):
                if abs(event.value) <= DEADZONE:
                    held_axes.discard(event.axis)
                elif event.axis not in held_axes:
                    action = ("right" if event.value > 0 else "left") if event.axis == 0 else (
                        "down" if event.value > 0 else "up")
                    held_axes.add(event.axis)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if gallery.confirm_delete:
                    if DELETE_CONFIRM_RECT.collidepoint(event.pos):
                        action = "confirm_delete"
                    elif DELETE_CANCEL_RECT.collidepoint(event.pos):
                        action = "cancel_delete"
                elif gallery.fullscreen:
                    action = "back"
                else:
                    start, visible = gallery.visible_files()
                    for index, _ in enumerate(visible):
                        if thumbnail_rect(index).collidepoint(event.pos):
                            gallery.move(start + index - gallery.selected)
                            break
                    else:
                        if pygame.Rect(376, 74, 406, 320).collidepoint(event.pos):
                            action = "select"
            if gallery.confirm_delete:
                if action in ("select", "confirm_delete"):
                    gallery.delete_selected()
                    gallery.confirm_delete = False
                    sounds.play("select")
                elif action in ("back", "cancel_delete"):
                    gallery.confirm_delete = False
                    sounds.play("back")
            elif action in ("left", "right"):
                gallery.move(-1 if action == "left" else 1)
            elif action in ("up", "down") and not gallery.fullscreen:
                gallery.move(-COLUMNS if action == "up" else COLUMNS)
            elif action == "select" and gallery.image is not None:
                gallery.fullscreen = not gallery.fullscreen
                sounds.play("minor_select" if gallery.fullscreen else "back")
            elif action == "delete" and not gallery.fullscreen and gallery.files:
                gallery.confirm_delete = True
                sounds.play("minor_select")
            elif action == "back":
                if gallery.fullscreen:
                    gallery.fullscreen = False
                    sounds.play("back")
                else:
                    running = False
            elif action == "refresh":
                gallery.refresh()
                sounds.play("minor_select")
            if (not was_confirming_delete and action != "refresh"
                    and gallery.selected != previous_selection):
                sounds.play("move")
        draw_gallery(screen, gallery, aero, title_font, font, small_font)
        warp_presenter.present(screen)
    sounds.exit()
    pygame.quit()


if __name__ == "__main__":
    main()
