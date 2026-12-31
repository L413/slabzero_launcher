import json
import os
import re
import shlex
import signal
import socket
import subprocess
import time
import uuid


def should_start_compositor(is_wsl, env):
    return (
        is_wsl
        and bool(env.get("WAYLAND_DISPLAY"))
        and env.get("SLABZERO_COMPOSITOR") != "1"
        and env.get("SLABZERO_DESKTOP") != "1"
        and env.get("SDL_VIDEODRIVER", "") in ("", "wayland")
    )


def sway_command(command):
    result = subprocess.run(
        ["swaymsg", "-r", command], capture_output=True, text=True, timeout=5, check=True
    )
    replies = json.loads(result.stdout)
    for reply in replies:
        if not reply.get("success"):
            raise RuntimeError(reply.get("error", "Sway command failed"))


def sway_tree():
    result = subprocess.run(
        ["swaymsg", "-r", "-t", "get_tree"],
        capture_output=True, text=True, timeout=5, check=True,
    )
    return json.loads(result.stdout)


NOW_PLAYING_TITLE = "Slab Zero - Now Playing"


def card_has_focus(tree):
    if tree.get("name") == NOW_PLAYING_TITLE and tree.get("focused"):
        return True
    return any(card_has_focus(child)
               for child in tree.get("nodes", []) + tree.get("floating_nodes", []))


def window_for_pid(tree, pid):
    # The launcher's now-playing card shares its pid but is never the launcher window.
    if tree.get("pid") == pid and tree.get("name") != NOW_PLAYING_TITLE:
        return tree["id"]
    for child in tree.get("nodes", []) + tree.get("floating_nodes", []):
        found = window_for_pid(child, pid)
        if found is not None:
            return found
    return None


def window_for_process_group(tree, group_id):
    direct = window_for_pid(tree, group_id)
    if direct is not None:
        return direct

    def find(node):
        pid = node.get("pid")
        if pid is not None:
            try:
                if os.getpgid(pid) == group_id:
                    return node["id"]
            except ProcessLookupError:
                pass
        for child in node.get("nodes", []) + node.get("floating_nodes", []):
            found = find(child)
            if found is not None:
                return found
        return None

    return find(tree)


def workspace_for_window(tree, window_id):
    def find(node, workspace):
        if node.get("type") == "workspace":
            workspace = node.get("name")
        if node.get("id") == window_id:
            return workspace
        for child in node.get("nodes", []) + node.get("floating_nodes", []):
            found = find(child, workspace)
            if found is not None:
                return found
        return None

    return find(tree, None)


def window_is_visible(tree, window_id):
    if tree.get("id") == window_id:
        return bool(tree.get("visible"))
    return any(window_is_visible(child, window_id)
               for child in tree.get("nodes", []) + tree.get("floating_nodes", []))


def game_arguments(command):
    lexer = shlex.shlex(command, posix=True, punctuation_chars="|&;<>()")
    lexer.whitespace_split = True
    args = list(lexer)
    if not args or any(
        all(char in "|&;<>()" for char in arg) or "$" in arg or "`" in arg
        for arg in args
    ):
        raise ValueError("Compositor mode requires a direct command, not shell syntax")
    return args


def get_volume():
    result = subprocess.run(
        ["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
        capture_output=True, text=True, check=True, timeout=5,
    )
    values = [int(value) for value in re.findall(r"(\d+)%", result.stdout)]
    if not values:
        raise ValueError("Could not read the system volume")
    return max(0, min(100, max(values)))


def set_volume(volume):
    volume = max(0, min(100, round(volume)))
    subprocess.run(
        ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{volume}%"],
        capture_output=True, text=True, check=True, timeout=5,
    )
    return volume


def sync_game_audio(sessions, audible):
    if not sessions:
        return
    result = subprocess.run(
        ["pactl", "--format=json", "list", "sink-inputs"],
        capture_output=True, text=True, check=True, timeout=5,
    )
    streams = json.loads(result.stdout)
    if not isinstance(streams, list):
        raise ValueError("Could not read game audio streams")
    current = {}
    for stream in streams:
        properties = stream.get("properties", {})
        if properties.get("application.process.host") != socket.gethostname():
            continue
        try:
            pid = int(properties["application.process.id"])
            group = os.getpgid(pid)
        except (KeyError, ValueError, ProcessLookupError):
            continue
        current[stream["index"]] = (
            pid, group, stream["mute"], properties.get("module-stream-restore.id"),
        )

    for key, session in sessions.items():
        owned = {index: stream for index, stream in current.items()
                 if stream[1] == session.process.pid}
        session.seen_streams.intersection_update(owned)
        for index, pid in list(session.muted_streams.items()):
            stream = current.get(index)
            if stream is None or stream[:2] != (pid, session.process.pid):
                del session.muted_streams[index]
            elif key == audible:
                subprocess.run(
                    ["pactl", "set-sink-input-mute", str(index), "0"],
                    capture_output=True, text=True, check=True, timeout=5,
                )
                del session.muted_streams[index]
        if key == audible:
            for index, (pid, _, muted, restore_id) in owned.items():
                if (muted and index not in session.seen_streams
                        and restore_id in session.muted_restore_ids):
                    subprocess.run(
                        ["pactl", "set-sink-input-mute", str(index), "0"],
                        capture_output=True, text=True, check=True, timeout=5,
                    )
            session.seen_streams.update(owned)
            session.muted_restore_ids.clear()
            continue
        previously_muted_ids = session.muted_restore_ids.copy()
        for index, (pid, _, muted, restore_id) in owned.items():
            if muted and index not in session.seen_streams and restore_id in previously_muted_ids:
                session.muted_streams[index] = pid
            if not muted:
                if restore_id and restore_id != f"sink-input-by-application-id:{session.audio_id}":
                    raise RuntimeError("Cannot safely mute this game's audio stream")
                subprocess.run(
                    ["pactl", "set-sink-input-mute", str(index), "1"],
                    capture_output=True, text=True, check=True, timeout=5,
                )
                session.muted_streams[index] = pid
                if restore_id:
                    session.muted_restore_ids.add(restore_id)
        session.seen_streams.update(owned)


class WindowWatcher:
    """Follow Sway window events. Start it before the app so no event is missed."""

    def __init__(self):
        self.buffer = b""
        try:
            self.process = subprocess.Popen(
                ["swaymsg", "-r", "-m", "-t", "subscribe", '["window"]'],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            os.set_blocking(self.process.stdout.fileno(), False)
        except OSError:
            self.process = None

    @property
    def alive(self):
        return self.process is not None and self.process.poll() is None

    def new_window(self, group_id):
        """The container id of a newly mapped window of this process group, if reported."""
        if self.process is None:
            return None
        self.buffer += self.process.stdout.read() or b""
        *events, self.buffer = self.buffer.split(b"\n")
        for line in events:
            try:
                event = json.loads(line)
                if event.get("change") != "new":
                    continue
                container = event["container"]
                pid = container["pid"]
                if pid == group_id or os.getpgid(pid) == group_id:
                    return container["id"]
            except (ValueError, KeyError, TypeError, AttributeError, ProcessLookupError):
                continue
        return None

    def close(self):
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=1)
        self.process.stdout.close()
        self.process = None


class GameSession:
    def __init__(self, item):
        self.item = item
        self.started = time.monotonic()
        self.closing = False
        self.muted_streams = {}
        self.muted_restore_ids = set()
        self.seen_streams = set()
        self.audio_id = f"slabzero.{uuid.uuid4().hex}"
        env = os.environ.copy()
        env.pop("SDL_VIDEODRIVER", None)
        env.pop("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", None)
        # pygame sets this to "launcher.py", which would become every game's app_id.
        env.pop("SDL_VIDEO_X11_WMCLASS", None)
        if item.get("category", "").lower() == "system":
            env["SLABZERO_LAUNCHER_PARENT"] = "1"
        env["PULSE_PROP_OVERRIDE_application.id"] = self.audio_id
        self.process = subprocess.Popen(
            game_arguments(item["exec"]), cwd=item["dir"], start_new_session=True, env=env
        )

    def elapsed(self):
        return time.monotonic() - self.started

    def close(self, force=False):
        if self.process.poll() is not None:
            return
        os.killpg(self.process.pid, signal.SIGKILL if force else signal.SIGTERM)
        self.closing = True

