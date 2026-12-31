from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import sys

import pygame

from helpers.memory import is_low_ram


HOLD_SEC = 2.5
FADE_SEC = 0.6
START_DELAY_SEC = 5.0
MAX_CACHED_SURFACES = 24
# Previous, current and next: enough for a crossfade on a 1 GB board.
LOW_RAM_CACHED_SURFACES = 3
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_IMAGE_PIXELS = 16 * 1024 * 1024
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def preview_paths(directory):
    directory = Path(directory)
    primary = directory / "previews"
    if primary.is_dir():
        candidates = primary.iterdir()
    else:
        if not directory.is_dir():
            return []
        candidates = (path for path in directory.iterdir() if path.name.lower().startswith("preview_"))
    return sorted((path for path in candidates if path.is_file()
                   and path.suffix.lower() in IMAGE_EXTENSIONS), key=lambda path: path.name)


def load_preview_image(path, size):
    if path.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError(f"Preview image exceeds 16 MiB: {path}")
    try:
        from PIL import Image, ImageOps
    except ImportError as error:
        raise RuntimeError("Image previews require python3-pil") from error
    try:
        with Image.open(path) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise ValueError(f"Preview image exceeds 16 megapixels: {path}")
            image = ImageOps.exif_transpose(image)
            fitted = ImageOps.fit(image.convert("RGBA"), size, method=Image.Resampling.BILINEAR)
            background = Image.new("RGB", size, "black")
            background.paste(fitted, mask=fitted.getchannel("A"))
            return background.tobytes()
    except Image.DecompressionBombError as error:
        raise ValueError(f"Preview image is too large: {path}") from error


class VisualPreview:
    def __init__(self, size, hold_sec=HOLD_SEC, fade_sec=FADE_SEC):
        if not math.isfinite(hold_sec) or hold_sec <= 0 or not math.isfinite(fade_sec) or fade_sec <= 0:
            raise ValueError("Preview hold_sec and fade_sec must be positive finite numbers")
        self.size = (size, size) if isinstance(size, int) else size
        self.max_surfaces = LOW_RAM_CACHED_SURFACES if is_low_ram() else MAX_CACHED_SURFACES
        self.hold_ms = hold_sec * 1000
        self.fade_ms = fade_sec * 1000
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self.future_path = None
        self.focus = None
        self.focus_since = 0
        self.paths = []
        self.cache = OrderedDict()
        self.index = 0
        self.started_at = None
        self.initial_fade_start = None
        self.fade_start = None
        self.current = None
        self.next_image = None
        self.next_ready_at = None

    def reset(self):
        if self.future is not None:
            self.future.cancel()
        self.future = None
        self.future_path = None
        self.paths = []
        self.cache.clear()
        self.index = 0
        self.started_at = None
        self.initial_fade_start = None
        self.fade_start = None
        self.current = None
        self.next_image = None
        self.next_ready_at = None

    def queue_image(self, path):
        if self.future is None and path not in self.cache:
            self.future_path = path
            self.future = self.worker.submit(load_preview_image, path, self.size)

    def cached_image(self, path):
        image = self.cache.get(path)
        if image is not None:
            self.cache.move_to_end(path)
        return image

    def update(self, directory, now):
        if directory != self.focus:
            self.reset()
            self.focus, self.focus_since = directory, now
            if directory is not None:
                self.future = self.worker.submit(preview_paths, directory)
        if directory is None:
            return
        if self.future is not None and self.future.done():
            path = self.future_path
            try:
                result = self.future.result()
                if path is None:
                    self.paths = result
                else:
                    self.cache[path] = pygame.image.frombytes(result, self.size, "RGB").convert(32)
                    if len(self.cache) > self.max_surfaces:
                        self.cache.popitem(last=False)
            except (OSError, ValueError, RuntimeError, pygame.error) as error:
                print(f"Preview unavailable: {path or directory}: {error}", file=sys.stderr)
                if path in self.paths:
                    current_path = self.paths[self.index]
                    self.paths.remove(path)
                    self.index = self.paths.index(current_path) if current_path in self.paths else 0
            self.future = None
            self.future_path = None
        if not self.paths:
            return
        current_path = self.paths[self.index]
        image = self.cached_image(current_path)
        if image is None:
            self.queue_image(current_path)
            return
        if self.started_at is None:
            if now - self.focus_since < START_DELAY_SEC * 1000:
                if len(self.paths) > 1:
                    self.queue_image(self.paths[1])
                return
            self.initial_fade_start = now
            self.started_at = now + self.fade_ms
        elif self.initial_fade_start is not None and now >= self.started_at:
            self.initial_fade_start = None
        self.current = image
        if len(self.paths) == 1:
            self.next_image = None
            self.fade_start = None
            return
        next_index = (self.index + 1) % len(self.paths)
        next_path = self.paths[next_index]
        incoming = self.cached_image(next_path)
        if incoming is None:
            self.queue_image(next_path)
            return
        if self.next_ready_at is None:
            self.next_ready_at = now
        if now >= self.started_at + self.hold_ms:
            if self.fade_start is None:
                self.fade_start = max(self.started_at + self.hold_ms, self.next_ready_at)
            self.next_image = incoming
            if now >= self.fade_start + self.fade_ms:
                self.index = next_index
                self.current = incoming
                self.started_at = self.fade_start + self.fade_ms
                self.fade_start = None
                self.next_image = None
                self.next_ready_at = None
                self.queue_image(self.paths[(self.index + 1) % len(self.paths)])

    def draw(self, surface, center, now):
        if self.current is None:
            return
        rect = self.current.get_rect(center=center)
        alpha = (255 if self.initial_fade_start is None else
                 round(255 * min(1, max(0, (now - self.initial_fade_start) / self.fade_ms))))
        self.current.set_alpha(alpha)
        surface.blit(self.current, rect)
        if self.next_image is not None and self.fade_start is not None:
            alpha = round(255 * min(1, max(0, (now - self.fade_start) / self.fade_ms)))
            self.next_image.set_alpha(alpha)
            surface.blit(self.next_image, rect)

    def animating(self, now):
        return ((self.initial_fade_start is not None and now < self.started_at) or
                (self.fade_start is not None and now < self.fade_start + self.fade_ms))

    def clear(self):
        """Drop every surface; the next update() loads them again."""
        self.reset()
        self.focus = None

    def close(self):
        self.clear()
        self.worker.shutdown(wait=False, cancel_futures=True)
