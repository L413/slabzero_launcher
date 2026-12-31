"""Loading curtain: cover the screen, load behind it, then reveal what is ready.

OUT_ANIM -> HOLD_LOAD -> CROSSFADE_IN -> IN_DEBLUR -> DONE
Only drawing happens on the animation loop; slow work runs in a Task.
"""
import io
import subprocess
import threading

import pygame

from helpers.launch_card import ZOOM_MS
from helpers.warp_transition import ENTER_MS, EXIT_MS, MORPH_MS, BlurRipple, ease, np


OUT_ANIM, HOLD_LOAD, CROSSFADE_IN, IN_DEBLUR, DONE = (
    "OUT_ANIM", "HOLD_LOAD", "CROSSFADE_IN", "IN_DEBLUR", "DONE")
CROSSFADE_MS = 180
DEBLUR_MS = 320
MAX_STEP_MS = 50  # a slow frame slows the animation down instead of skipping it
# Sway stops drawing frames for windows under an opaque one, so never quite opaque.
HOLD_OPACITY = 0.99
# Little enough of the game shows through to go unnoticed, enough to recover it.
PEEK_OPACITY = 0.9


def capture_screen():
    """The visible screen as PPM bytes, or None where it cannot be captured."""
    try:
        return subprocess.run(["grim", "-t", "ppm", "-"], capture_output=True,
                              check=True, timeout=1.5).stdout or None
    except (OSError, subprocess.SubprocessError):
        return None


def load_capture(data, size):
    if not data:
        return None
    try:
        image = pygame.image.load(io.BytesIO(data), "capture.ppm")
    except pygame.error:
        return None
    surface = pygame.Surface(size, 0, 32)
    surface.blit(image if image.get_size() == size else pygame.transform.smoothscale(image, size), (0, 0))
    return surface


def unmix(composite, curtain, opacity):
    """What lies under a window of known content and opacity, given a screenshot."""
    if composite is None or np is None:
        return None
    top = pygame.surfarray.array3d(curtain).astype(np.float32)
    mixed = pygame.surfarray.array3d(composite).astype(np.float32)
    under = np.clip((mixed - top * opacity) / (1 - opacity), 0, 255).astype(np.uint8)
    surface = pygame.Surface(curtain.get_size(), 0, 32)
    pygame.surfarray.blit_array(surface, under)
    return surface


class Task:
    """Work off the animation loop. It should return soon after cancel is set."""

    def __init__(self, work):
        self.cancel = threading.Event()
        self.result = self.error = None
        self.thread = threading.Thread(target=self._run, args=(work,), daemon=True)
        self.thread.start()

    def _run(self, work):
        try:
            self.result = work(self.cancel)
        except Exception as error:  # reported by whoever waits for the task
            self.error = error

    @property
    def done(self):
        return not self.thread.is_alive()


class Freeze:
    """Lets a task ask for a motionless curtain, to know what a screenshot contains."""

    def __init__(self):
        self.wanted = threading.Event()
        self.shown = threading.Event()
        self.frame = None

    def capture(self, set_opacity, cancel):
        """Call from the task: (screenshot bytes, the curtain frame it was taken under)."""
        self.shown.clear()
        self.wanted.set()
        try:
            if not self.shown.wait(1) or cancel.is_set():
                return None
            set_opacity(PEEK_OPACITY)
            cancel.wait(0.05)
            data = capture_screen()
            set_opacity(HOLD_OPACITY)
            return data, self.frame
        finally:
            self.wanted.clear()


class Transition:
    """Warp out of one screen, load while it stays blurred, then warp into the next.

    For work that must run on the launcher's own thread. The main loop calls step()
    once per pass and flips whenever it returns True, so the fully blurred frame is
    already on screen when load() blocks.
    """

    def __init__(self, outgoing, load):
        self.source = BlurRipple(outgoing)
        self.load = load
        self.incoming = self.target = None
        self.state = OUT_ANIM
        self.elapsed = 0  # in the current state

    @property
    def awaiting_reveal(self):
        """Loaded, but the incoming screen still has to be drawn by the caller."""
        return self.state == HOLD_LOAD and self.load is None

    def reveal(self, incoming):
        """incoming is a surface, or a function drawing a live view's next frame."""
        self.incoming = incoming
        self.state, self.elapsed = CROSSFADE_IN, 0

    def step(self, screen, ms):
        """Advance and draw one frame; False if there is nothing new to show."""
        if self.state == HOLD_LOAD:
            if self.load is not None:
                load, self.load = self.load, None
                load()
            return False
        if self.state == DONE:
            return False
        self.elapsed += min(ms, MAX_STEP_MS)
        if self.state == OUT_ANIM:
            progress = min(1.0, self.elapsed / EXIT_MS)
            self.source.draw(screen, ease(progress), progress)
            if progress >= 1:
                self.state, self.elapsed = HOLD_LOAD, 0
            return True
        if callable(self.incoming):
            self.target = BlurRipple(self.incoming())
        elif self.target is None:
            self.target = BlurRipple(self.incoming)
        if self.state == CROSSFADE_IN:
            progress = min(1.0, self.elapsed / MORPH_MS)
            screen.blit(self.source.blurred, (0, 0))
            self.target.blurred.set_alpha(round(255 * ease(progress)))
            screen.blit(self.target.blurred, (0, 0))
            self.target.blurred.set_alpha(None)
            if progress >= 1:
                self.state, self.elapsed = IN_DEBLUR, 0
        else:
            progress = min(1.0, self.elapsed / ENTER_MS)
            self.target.draw(screen, 1 - ease(progress), progress)
            if progress >= 1:
                self.state = DONE
        return True


class Curtain:
    def __init__(self, card, present, pump, fps=30):
        """card.draw(screen, ms) zooms for ZOOM_MS and then holds."""
        self.card = card
        self.present = present
        self.pump = pump
        self.fps = fps
        self.state = OUT_ANIM
        self.elapsed = 0  # in the current state
        self.card_ms = 0
        self.freeze = Freeze()
        self.task = None
        self.held = None
        self.timed_out = False

    def _enter(self, state):
        self.state = state
        self.elapsed = 0

    def _frames(self):
        """Yield once, then once per clock tick with the state time advanced."""
        clock = pygame.time.Clock()
        clock.tick()
        while True:
            yield
            self.pump()
            step = min(clock.tick(self.fps), MAX_STEP_MS)
            self.elapsed += step
            self.card_ms += step

    def _show(self):
        self.present()
        pygame.display.flip()

    def cover(self, screen, work=None, timeout=6.0):
        """OUT_ANIM, then hold while work(cancel) runs. Returns its Task, if any."""
        for _ in self._frames():
            if self.state == OUT_ANIM:
                self.card_ms = min(self.card_ms, ZOOM_MS)
                self.card.draw(screen, self.card_ms)
                self._show()
                if self.card_ms >= ZOOM_MS:
                    # The full curtain is on screen; only now may loading begin.
                    self._enter(HOLD_LOAD)
                    if work is None:
                        break
                    self.task = Task(work)
                continue
            freezing = self.freeze.wanted.is_set()
            self.card.draw(screen, ZOOM_MS if freezing else self.card_ms)
            self._show()
            if freezing and not self.freeze.shown.is_set():
                self.freeze.frame = screen.copy()
                self.freeze.shown.set()
            if self.task.done:
                break
            if self.elapsed >= timeout * 1000:
                self.timed_out = True
                self.task.cancel.set()
                break
        # The caller may draw on the screen again before revealing.
        self.held = screen.copy()
        return self.task

    def reveal(self, screen, incoming, on_deblur=None):
        """CROSSFADE_IN to the blurred view, then IN_DEBLUR.

        incoming is a surface, or a function drawing a live view's next frame.
        """
        live = incoming if callable(incoming) else None
        held = self.held
        target = BlurRipple(live() if live else incoming)
        self._enter(CROSSFADE_IN)
        for _ in self._frames():
            if self.state == CROSSFADE_IN:
                progress = min(1.0, self.elapsed / CROSSFADE_MS)
                screen.blit(held, (0, 0))
                target.blurred.set_alpha(round(255 * progress))
                screen.blit(target.blurred, (0, 0))
                target.blurred.set_alpha(None)
                self._show()
                if progress >= 1:
                    self._enter(IN_DEBLUR)
                    if on_deblur:
                        on_deblur(DEBLUR_MS / 1000)
                continue
            progress = min(1.0, self.elapsed / DEBLUR_MS)
            if live:
                target = BlurRipple(live())
            target.draw(screen, 1 - progress * progress * (3 - 2 * progress), progress)
            self._show()
            if progress >= 1:
                break
        self._enter(DONE)
