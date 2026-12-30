"""YouTube Music player. Audio runs in a detached mpv, so leaving this app keeps it playing."""
from pathlib import Path
import sys
import threading
import time

import pygame

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from helpers import music, youtube_music
from helpers.aero_theme import AeroBackground, draw_glass_row, draw_header
from helpers.controller_support import button_for_event, refresh_joysticks
from helpers.frame_pacing import MenuFramePacer
from helpers.menu_sounds import MenuSounds, keyboard_sound
from helpers.render_cache import CachedFont
from helpers.theme import color as theme_color
from helpers.warp_transition import WarpPresenter
from osk import OnScreenKeyboard


WIDTH, HEIGHT = 800, 480
DEADZONE = 0.55
TABS = ("songs", "artists", "playlists", "search")
CONTROLS = ("previous", "play", "next", "quieter", "louder", "shuffle", "loop", "stop")
VISIBLE_ROWS = 6
VOLUME_STEP = 5


def tab_rect(index):
    return pygame.Rect(24 + index * 122, 68, 116, 36) if index < 3 else pygame.Rect(390, 68, 386, 36)


def row_rect(row):
    return pygame.Rect(24, 112 + row * 41, 752, 38)


def control_rect(index):
    return pygame.Rect(24 + index * 95, 424, 87, 44)


def fit_text(text, font, width):
    if font.size(text)[0] <= width:
        return text
    while text and font.size(text + "...")[0] > width:
        text = text[:-1]
    return text + "..."


class MusicApp:
    def __init__(self):
        self.tab = 0
        self.zone = "tabs"
        self.tab_focus = 3
        self.control = 1
        self.selected = 0
        self.query = ""
        self.results = []
        self.opened = None  # (search results to return to, selected row)
        self.message = "Press X to search YouTube Music"
        self.notice = ""
        self.notice_until = 0
        self.keyboard = None
        self.job = None
        self.running = True
        self.state = None
        self.next_poll = 0
        missing = music.missing_dependencies()
        if missing:
            self.message = f"Music needs {' and '.join(missing)}. Run ./install.sh to install it."

    def notify(self, text):
        self.notice = text
        self.notice_until = time.monotonic() + 5

    def fetch(self, function, *args, opened=None):
        """Run a network request off the UI thread; a newer request replaces it."""
        job = {"done": False, "results": [], "error": "", "opened": opened}

        def work():
            try:
                job["results"] = function(*args)
            except music.MusicError as error:
                job["error"] = str(error)
            job["done"] = True

        self.job = job
        self.results, self.selected, self.opened = [], 0, None
        self.message = "Loading..."
        threading.Thread(target=work, daemon=True).start()

    def finish_job(self):
        if not self.job or not self.job["done"]:
            return
        job, self.job = self.job, None
        self.results = job["results"]
        self.opened = job["opened"]
        self.message = job["error"] or "No results"
        if self.results:
            self.zone = "list"

    def search(self):
        if self.query:
            self.fetch(youtube_music.search, TABS[self.tab], self.query)

    def poll(self, force=False):
        now = time.monotonic()
        if not force and now < self.next_poll:
            return
        self.next_poll = now + 0.5
        previous = self.state
        self.state = music.get_state()
        if (previous and self.state and previous["status"] == "loading"
                and self.state["status"] == "stopped"):
            self.notify("Cannot play this track. Check the network connection.")

    def select_result(self):
        if not self.results:
            return
        result = self.results[self.selected]
        if "url" in result:
            music.play_tracks(self.results, self.selected)
        else:
            self.fetch(youtube_music.open_result, result, opened=(self.results, self.selected))

    def back(self):
        if self.opened:
            self.results, self.selected = self.opened
            self.opened, self.job, self.zone = None, None, "list"
        else:
            self.running = False

    def control_action(self, name):
        if name == "previous":
            music.previous_track()
        elif name == "play":
            music.toggle_pause()
        elif name == "next":
            music.next_track()
        elif name in ("quieter", "louder"):
            volume = music.change_volume(VOLUME_STEP if name == "louder" else -VOLUME_STEP)
            self.notify(f"Music volume {volume}%")
        elif name == "shuffle":
            self.notify("Shuffle on" if music.toggle_shuffle() else "Shuffle off")
        elif name == "loop":
            self.notify(f"Loop: {music.cycle_loop()}")
        elif name == "stop":
            music.stop()
            self.notify("Music stopped")

    def open_keyboard(self):
        self.keyboard = OnScreenKeyboard("Search YouTube Music", self.query)

    def keyboard_result(self, result):
        if result == "done":
            self.query = self.keyboard.value.strip()
            self.keyboard = None
            self.search()
        elif result == "cancel":
            self.keyboard = None

    def switch_tab(self, index):
        if index == TABS.index("search"):
            self.open_keyboard()
        elif index != self.tab:
            self.tab = index
            self.job, self.results, self.selected, self.opened = None, [], 0, None
            self.message = "Press X to search YouTube Music"
            self.search()

    def action(self, action):
        try:
            self._action(action)
        except music.MusicError as error:
            self.notify(str(error))
        self.poll(force=True)

    def _action(self, action):
        if action == "back":
            self.back()
        elif action == "search":
            self.open_keyboard()
        elif action in CONTROLS:
            self.control_action(action)
        elif action in ("left", "right"):
            step = -1 if action == "left" else 1
            if self.zone == "tabs":
                self.tab_focus = (self.tab_focus + step) % len(TABS)
            elif self.zone == "controls":
                self.control = (self.control + step) % len(CONTROLS)
        elif action == "up":
            if self.zone == "controls":
                self.zone = "list" if self.results else "tabs"
            elif self.zone == "list" and self.selected:
                self.selected -= 1
            else:
                self.zone = "tabs"
        elif action == "down":
            if self.zone == "tabs":
                self.zone = "list" if self.results else "controls"
            elif self.zone == "list" and self.selected < len(self.results) - 1:
                self.selected += 1
            else:
                self.zone = "controls"
        elif action == "select":
            if self.zone == "tabs":
                self.switch_tab(self.tab_focus)
            elif self.zone == "list":
                self.select_result()
            else:
                self.control_action(CONTROLS[self.control])

    def first_row(self):
        return max(0, min(self.selected - VISIBLE_ROWS // 2, len(self.results) - VISIBLE_ROWS))

    def click(self, position):
        start = self.first_row()
        targets = [("tabs", index, tab_rect(index)) for index in range(len(TABS))]
        targets += [("list", start + row, row_rect(row))
                    for row in range(min(VISIBLE_ROWS, len(self.results) - start))]
        targets += [("controls", index, control_rect(index)) for index in range(len(CONTROLS))]
        for zone, index, rect in targets:
            if rect.collidepoint(position):
                self.zone = zone
                if zone == "tabs":
                    self.tab_focus = index
                elif zone == "list":
                    self.selected = index
                else:
                    self.control = index
                self.action("select")
                return

    def draw(self, screen, aero, title_font, font, small):
        aero.draw(screen)
        draw_header(screen, "Music", title_font,
                    "A select   B back   X search   Y play/pause   L1/R1 skip", small)

        def label(text, rect, image_font=small, color="text", center=False, inset=12):
            image = image_font.render(fit_text(text, image_font, rect.width - inset * 2), True,
                                      theme_color(color))
            position = (image.get_rect(center=rect.center) if center
                        else image.get_rect(midleft=(rect.x + inset, rect.centery)))
            screen.blit(image, position)

        for index, name in enumerate(TABS):
            rect = tab_rect(index)
            draw_glass_row(screen, rect, self.zone == "tabs" and self.tab_focus == index)
            if name == "search":
                label(f"Search: {self.query}" if self.query else "Search...", rect, font)
            else:
                label(name.title(), rect, font, "text" if index == self.tab else "text_muted", True)
                if index == self.tab:
                    pygame.draw.line(screen, theme_color("accent_alt"),
                                     (rect.x + 24, rect.bottom - 5), (rect.right - 24, rect.bottom - 5), 2)

        start = self.first_row()
        for row, result in enumerate(self.results[start:start + VISIBLE_ROWS]):
            rect = row_rect(row)
            draw_glass_row(screen, rect, self.zone == "list" and start + row == self.selected)
            playing = self.state and result.get("url") == self.state["url"]
            label(("> " if playing else "") + result["title"], pygame.Rect(rect.x, rect.y, 455, rect.height), font)
            detail = "   ".join(part for part in (result["artist"], result.get("duration")) if part)
            label(detail, pygame.Rect(rect.x + 460, rect.y, 292, rect.height), color="text_muted")
        if not self.results:
            label(self.message, pygame.Rect(24, 200, 752, 40), font, "text_muted", True)

        draw_glass_row(screen, pygame.Rect(24, 362, 752, 56))
        state = self.state
        active = state if state and state["status"] != "stopped" else None
        label(active["title"] if active else "Nothing playing", pygame.Rect(24, 366, 530, 26), font)
        detail = self.notice if time.monotonic() < self.notice_until else (active["artist"] if active else "")
        label(detail, pygame.Rect(24, 390, 530, 22), color="text_muted")
        if state:
            position = f"  {state['index'] + 1}/{state['count']}" if state["index"] >= 0 else ""
            label(state["status"].title() + position, pygame.Rect(564, 366, 212, 26), color="text_muted")
            label(f"Vol {state['volume']}%   Loop {state['loop']}"
                  f"{'   Shuffle' if state['shuffle'] else ''}",
                  pygame.Rect(564, 390, 212, 22), color="text_muted")
            if state["duration"]:
                width = int(720 * max(0, min(1, state["position"] / state["duration"])))
                pygame.draw.rect(screen, theme_color("accent_alt"), (40, 413, width, 3))

        playing = state and state["status"] in ("playing", "loading")
        names = {"previous": "Prev", "play": "Pause" if playing else "Play", "next": "Next",
                 "quieter": "Vol -", "louder": "Vol +", "shuffle": "Shuffle", "loop": "Loop", "stop": "Stop"}
        for index, name in enumerate(CONTROLS):
            rect = control_rect(index)
            draw_glass_row(screen, rect, self.zone == "controls" and self.control == index)
            label(names[name], rect, font, center=True, inset=4)

        if self.keyboard:
            self.keyboard.draw(screen, font, small)


def main():
    pygame.init()
    pygame.joystick.init()
    sounds = MenuSounds()
    screen = pygame.display.set_mode((WIDTH, HEIGHT))
    pygame.mouse.set_visible(False)
    warp_presenter = WarpPresenter(screen)
    pygame.display.set_caption("Slab Zero - Music")
    clock = pygame.time.Clock()
    pacer = MenuFramePacer()
    warp_presenter.fps = pacer.settings["launcher_fps"]
    title_font = CachedFont(pygame.font.Font(None, 30))
    font = CachedFont(pygame.font.Font(None, 22))
    small_font = CachedFont(pygame.font.Font(None, 18))
    aero = AeroBackground()
    app = MusicApp()
    joysticks = refresh_joysticks([])
    held_axes = set()
    keys = {pygame.K_LEFT: "left", pygame.K_RIGHT: "right", pygame.K_UP: "up", pygame.K_DOWN: "down",
            pygame.K_RETURN: "select", pygame.K_ESCAPE: "back"}
    shortcuts = {pygame.K_x: "search", pygame.K_SPACE: "play", pygame.K_LEFTBRACKET: "previous",
                 pygame.K_RIGHTBRACKET: "next", pygame.K_MINUS: "quieter", pygame.K_EQUALS: "louder"}
    buttons = {0: "select", 1: "back", 2: "search", 3: "play", 4: "previous", 5: "next",
               8: "up", 9: "down", 10: "left", 11: "right"}
    while app.running:
        events = pygame.event.get()
        clock.tick(pacer.rate(events, app.job is not None))
        joysticks = refresh_joysticks(joysticks, events)
        for event in events:
            action = None
            if event.type == pygame.QUIT:
                app.running = False
            elif event.type == pygame.KEYDOWN:
                if not app.keyboard:
                    action = keys.get(event.key) or shortcuts.get(event.key)
                elif event.key == pygame.K_BACKSPACE:
                    app.keyboard.value = app.keyboard.value[:-1]
                elif event.key == pygame.K_RETURN:
                    app.keyboard_result("done")
                else:
                    action = keys.get(event.key)
            elif event.type == pygame.TEXTINPUT and app.keyboard:
                app.keyboard.text(event.text)
            elif event.type == pygame.JOYBUTTONDOWN:
                action = buttons.get(button_for_event(event, joysticks))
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
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and not app.keyboard:
                app.click(event.pos)
            if not action:
                continue
            if app.keyboard:
                if action in ("up", "down", "left", "right", "select", "back"):
                    sounds.play(keyboard_sound(app.keyboard, action))
                    app.keyboard_result(app.keyboard.action(action))
                continue
            sounds.play("back" if action == "back" else "select" if action == "select" else "move")
            app.action(action)
        app.finish_job()
        app.poll()
        app.draw(screen, aero, title_font, font, small_font)
        warp_presenter.present(screen)
    sounds.exit()
    pygame.quit()


if __name__ == "__main__":
    main()
