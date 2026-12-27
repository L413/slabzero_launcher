from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
from pathlib import Path
import sys
import threading
import time

import pygame

MAX_VIDEO_SECONDS = 80
FADE_IN_MS = 400
FADE_OUT_MS = 200
BGM_VOLUME = 0.35
VIDEO_AUDIO_VOLUME = 0.5


def preview_size(size):
    return (size, size) if isinstance(size, int) else size


@dataclass(frozen=True)
class VideoAsset:
    path: Path


def decode_preview(directory, size):
    path = next((Path(directory) / name for name in ("preview.mp4", "preview.gif", "preview.png")
                 if (Path(directory) / name).is_file()), None)
    if path is None:
        return []
    if path.suffix.lower() == ".mp4":
        return VideoAsset(path)
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError(f"Preview is too large: {path}")
    try:
        from PIL import Image, ImageSequence
    except ImportError as error:
        raise RuntimeError("Animated previews require python3-pil") from error
    frames = []
    try:
        with Image.open(path) as image:
            if image.width > 2048 or image.height > 2048:
                raise ValueError(f"Preview dimensions are too large: {path}")
            for frame in ImageSequence.Iterator(image):
                if len(frames) >= 90:
                    break
                rgba = frame.convert("RGBA")
                width, height = preview_size(size)
                scale = min(width / 2 / rgba.width, height / 2 / rgba.height)
                rgba = rgba.resize((max(1, round(rgba.width * scale)),
                                    max(1, round(rgba.height * scale))), Image.Resampling.LANCZOS)
                frames.append((rgba.tobytes(), rgba.size, max(40, int(frame.info.get("duration", 100)))))
    except (Image.DecompressionBombError, TypeError) as error:
        raise ValueError(f"Invalid preview {path}: {error}") from error
    return frames


class VideoPreview:
    def __init__(self, path, size, mixer_format=None):
        self.path = path
        self.size = preview_size(size)
        self.mixer_format = mixer_format
        self.stopped = threading.Event()
        self.started = threading.Event()
        self.failed = threading.Event()
        self.lock = threading.Lock()
        self.latest = None
        self.audio = None
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self):
        self.stopped.set()
        self.started.set()

    def start(self):
        self.started.set()

    def take_frame(self):
        with self.lock:
            frame, self.latest = self.latest, None
        return frame

    def fail(self, error):
        self.failed.set()
        print(f"Preview unavailable: {self.path}: {error}", file=sys.stderr)

    def _run(self):
        try:
            import av
        except ImportError:
            self.fail("MP4 previews require python3-av")
            return
        av_errors = (OSError, ValueError, RuntimeError,
                     getattr(getattr(av, "error", None), "FFmpegError", OSError),
                     getattr(av, "AVError", OSError))
        try:
            with av.open(str(self.path)) as container:
                if not container.streams.video:
                    raise ValueError("MP4 has no video stream")
                stream = container.streams.video[0]
                if stream.codec_context is None:
                    raise ValueError("MP4 video codec is unsupported")
                stream.codec_context.thread_count = 1
                durations = []
                if container.duration is not None:
                    durations.append(container.duration / av.time_base)
                if stream.duration is not None and stream.time_base is not None:
                    durations.append(float(stream.duration * stream.time_base))
                if not durations or any(not math.isfinite(value) or value <= 0 for value in durations):
                    raise ValueError("MP4 duration is unavailable")
                duration = max(durations)
                if duration > MAX_VIDEO_SECONDS:
                    raise ValueError(f"MP4 preview exceeds {MAX_VIDEO_SECONDS} seconds")

                if container.streams.audio and self.mixer_format:
                    try:
                        from helpers.preview_audio import decode_audio
                        self.audio = decode_audio(container, container.streams.audio[0], duration,
                                                  self.mixer_format, self.stopped)
                    except av_errors as error:
                        print(f"Preview audio unavailable: {self.path}: {error}", file=sys.stderr)
                    if self.stopped.is_set():
                        return
                    container.seek(0)

                while not self.stopped.is_set():
                    start = None
                    first_timestamp = None
                    next_sample = 0.0
                    decoded = False
                    rate = float(stream.average_rate) if stream.average_rate else None
                    for index, frame in enumerate(container.decode(stream)):
                        if self.stopped.is_set():
                            return
                        if frame.pts is not None and frame.time_base is not None:
                            timestamp = float(frame.pts * frame.time_base)
                        elif rate:
                            timestamp = index / rate
                        else:
                            raise ValueError("MP4 frame timing is unavailable")
                        if first_timestamp is None:
                            first_timestamp = timestamp
                        position = max(0.0, timestamp - first_timestamp)
                        if position > MAX_VIDEO_SECONDS:
                            raise ValueError(f"MP4 preview exceeds {MAX_VIDEO_SECONDS} seconds")
                        if position + 1e-6 < next_sample:
                            continue
                        if start is None:
                            start = time.monotonic()
                        if self.stopped.wait(max(0.0, start + position - time.monotonic())):
                            return
                        scale = min(self.size[0] / frame.width, self.size[1] / frame.height)
                        width = max(1, round(frame.width * scale))
                        height = max(1, round(frame.height * scale))
                        image = frame.reformat(width=width, height=height, format="rgba")
                        plane = image.planes[0]
                        data = bytes(plane)
                        row_bytes = width * 4
                        if plane.line_size != row_bytes:
                            data = b"".join(data[y * plane.line_size:y * plane.line_size + row_bytes]
                                            for y in range(height))
                        with self.lock:
                            self.latest = (data, (width, height))
                        if not decoded:
                            while not self.started.wait(0.1):
                                if self.stopped.is_set():
                                    return
                            if self.stopped.is_set():
                                return
                            start = time.monotonic() - position
                        decoded = True
                        next_sample = position + 0.1
                    if not decoded:
                        raise ValueError("MP4 contains no decodable video frames")
                    if self.stopped.wait(max(0.0, start + duration - time.monotonic())):
                        return
                    container.seek(0)
        except av_errors as error:
            self.fail(error)


class VisualPreview:
    def __init__(self, size, audio_channel=None, bgm_volume=BGM_VOLUME):
        self.size = preview_size(size)
        self.audio_channel = audio_channel
        self.audio_sound = None
        self.music_controlled = False
        self.bgm_volume = bgm_volume
        self.music_from = bgm_volume
        self.music_target = bgm_volume
        self.music_transition = 0
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.focus = None
        self.focus_since = 0
        self.focus_is_video = False
        self.future = None
        self.future_focus = None
        self.tried = False
        self.frames = []
        self.raw_frames = []
        self.fade_start = None
        self.video = None
        self.video_frame = None
        self.shown_frame = None
        self.shown_alpha = 0
        self.fading_frame = None
        self.fading_alpha = 0
        self.fade_out_start = 0
        self.scaled_source = None
        self.scaled_frame = None

    def set_music_target(self, target, now):
        if not pygame.mixer.get_init():
            return
        self.music_from = pygame.mixer.music.get_volume()
        self.music_target = target
        self.music_transition = now
        self.music_controlled = True

    def update_music(self, now):
        if not self.music_controlled or not pygame.mixer.get_init():
            return
        duration = FADE_IN_MS if self.music_target == 0 else FADE_OUT_MS
        progress = min(1.0, max(0.0, (now - self.music_transition) / duration))
        pygame.mixer.music.set_volume(self.music_from + (self.music_target - self.music_from) * progress)
        if progress == 1 and self.music_target == self.bgm_volume:
            self.music_controlled = False

    def clear_preview(self, now):
        if self.shown_frame is not None and self.shown_alpha:
            self.fading_frame = self.shown_frame
            self.fading_alpha = self.shown_alpha
            self.fade_out_start = now
        self.shown_frame = None
        self.shown_alpha = 0
        self.scaled_source = None
        self.scaled_frame = None
        if self.video is not None:
            self.video.stop()
            self.video = None
        if self.audio_sound is not None:
            if self.audio_channel.get_volume() == 0:
                self.audio_channel.stop()
            else:
                self.audio_channel.fadeout(FADE_OUT_MS)
            self.audio_sound = None
            self.set_music_target(self.bgm_volume, now)
        self.video_frame = None
        self.fade_start = None
        self.frames, self.raw_frames = [], []

    def update(self, directory, now):
        if directory != self.focus:
            self.clear_preview(now)
            self.focus, self.focus_since = directory, now
            self.focus_is_video = bool(directory and (Path(directory) / "preview.mp4").is_file())
            self.tried = False
        if self.future is not None and self.future.done():
            try:
                result = self.future.result()
                if self.future_focus == self.focus:
                    if isinstance(result, VideoAsset):
                        mixer_format = pygame.mixer.get_init() if self.audio_channel is not None else None
                        self.video = VideoPreview(result.path, self.size, mixer_format)
                    else:
                        self.raw_frames = result
            except (OSError, ValueError, RuntimeError) as error:
                print(f"Preview unavailable: {error}", file=sys.stderr)
            self.future = None
        elapsed = now - self.focus_since
        if (directory and not self.tried and self.future is None and elapsed > 1500
                and (not self.focus_is_video or elapsed >= 5000)):
            self.tried = True
            self.future_focus = directory
            self.future = self.worker.submit(decode_preview, directory, self.size)
        if self.video is not None:
            frame = self.video.take_frame()
            if self.video.failed.is_set():
                self.clear_preview(now)
            elif frame is not None:
                raw, dimensions = frame
                self.video_frame = self.prepare_video_frame(raw, dimensions)
                if self.fade_start is None:
                    self.fade_start = now
                    if self.video.audio is not None and self.audio_channel is not None:
                        try:
                            self.audio_sound = pygame.mixer.Sound(buffer=self.video.audio)
                            self.video.audio = None
                            self.audio_channel.set_volume(VIDEO_AUDIO_VOLUME)
                            self.audio_channel.play(self.audio_sound, loops=-1, fade_ms=FADE_OUT_MS)
                            self.set_music_target(0, now)
                        except pygame.error as error:
                            self.audio_sound = None
                            print(f"Preview audio unavailable: {error}", file=sys.stderr)
                    self.video.start()
        if self.raw_frames:
            raw, dimensions, duration = self.raw_frames.pop(0)
            image = self.prepare_frame(raw, dimensions)
            self.frames.append((image, duration))
            if len(self.frames) == 1:
                self.fade_start = now
        self.update_music(now)

    def prepare_frame(self, raw, dimensions):
        return pygame.image.frombytes(raw, dimensions, "RGBA")

    def prepare_video_frame(self, raw, dimensions):
        image = self.prepare_frame(raw, dimensions)
        if dimensions == self.size:
            return image
        background = pygame.Surface(self.size)
        background.fill((0, 0, 0))
        background.blit(image, image.get_rect(center=background.get_rect().center))
        return background

    def draw(self, surface, center, now):
        if self.fading_frame is not None:
            alpha = max(0, self.fading_alpha * (FADE_OUT_MS - (now - self.fade_out_start)) // FADE_OUT_MS)
            if alpha:
                self.fading_frame.set_alpha(alpha)
                surface.blit(self.fading_frame, self.fading_frame.get_rect(center=center))
            else:
                self.fading_frame = None
        image = None
        if self.video_frame is not None:
            image = self.video_frame
        elif self.frames:
            total = sum(duration for _, duration in self.frames)
            position = (now - self.fade_start) % total
            for candidate, duration in self.frames:
                if position < duration:
                    image = candidate
                    break
                position -= duration
        if image is not None:
            if image is not self.scaled_source:
                width, height = image.get_size()
                scale = min(self.size[0] / width, self.size[1] / height)
                dimensions = (max(1, round(width * scale)), max(1, round(height * scale)))
                self.scaled_source = image
                self.scaled_frame = (pygame.transform.scale(image, dimensions)
                                     if dimensions != image.get_size() else image)
            image = self.scaled_frame
            alpha = min(255, max(0, (now - self.fade_start) * 255 // FADE_IN_MS))
            image.set_alpha(alpha)
            surface.blit(image, image.get_rect(center=center))
            self.shown_frame, self.shown_alpha = image, alpha

    def close(self):
        if self.video is not None:
            self.video.stop()
        if self.audio_sound is not None:
            self.audio_channel.stop()
        self.worker.shutdown(wait=False, cancel_futures=True)
