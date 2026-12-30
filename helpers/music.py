"""Control the background mpv music player through its JSON IPC socket.

mpv owns the queue and runs detached, so music keeps playing after the Music app
exits or a game starts. Only stop() ends it.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time


SOCKET_PATH = os.environ.get("SLABZERO_MPV_SOCKET", "/tmp/slabzero_mpv.sock")
VENV = Path(os.environ.get("SLABZERO_MUSIC_VENV", "/opt/slabzero-music"))
YTDL_WRAPPER = Path(__file__).resolve().with_name("ytdl_fast.py")
IPC_TIMEOUT = 0.5
DEFAULT_VOLUME = 70
LOOP_MODES = ("off", "all", "one")
_PROPERTIES = ("pause", "idle-active", "core-idle", "volume", "path", "media-title",
               "playlist-pos", "playlist-count", "time-pos", "duration")


class MusicError(RuntimeError):
    pass


def state_file():
    return Path.home() / ".cache" / "slabzero" / "music.json"


def load_prefs():
    prefs = {"volume": DEFAULT_VOLUME, "loop": "off", "shuffle": False, "tracks": {}}
    try:
        saved = json.loads(state_file().read_text(encoding="utf-8"))
        if isinstance(saved, dict):
            prefs.update({key: value for key, value in saved.items()
                          if key in prefs and type(value) is type(prefs[key])})
    except (OSError, ValueError):
        pass
    return prefs


def save_prefs(**changes):
    prefs = dict(load_prefs(), **changes)
    path = state_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as file:
            json.dump(prefs, file)
        os.replace(file.name, path)
    except OSError as error:
        print(f"Cannot save music settings: {error}", file=sys.stderr)


def find_tool(name):
    bundled = VENV / "bin" / name
    return str(bundled) if os.access(bundled, os.X_OK) else shutil.which(name)


def missing_dependencies():
    return [name for name in ("mpv", "yt-dlp") if not find_tool(name)]


def _request(commands):
    """Send commands over one connection and return their replies in order."""
    info = os.lstat(SOCKET_PATH)
    # The socket lives in shared /tmp; never talk to another user's player.
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise MusicError(f"{SOCKET_PATH} is not this user's music socket")
    replies = {}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(IPC_TIMEOUT)
        connection.connect(SOCKET_PATH)
        connection.sendall("".join(
            json.dumps({"command": list(command), "request_id": index + 1}) + "\n"
            for index, command in enumerate(commands)
        ).encode("utf-8"))
        with connection.makefile("rb") as stream:
            while len(replies) < len(commands):
                line = stream.readline()
                if not line:
                    break
                reply = json.loads(line)
                # Unsolicited mpv events have no request_id.
                if reply.get("request_id"):
                    replies[reply["request_id"]] = reply
    return [replies.get(index + 1, {"error": "no reply"}) for index in range(len(commands))]


def _run(*commands):
    try:
        return _request(commands)
    except (OSError, ValueError) as error:
        raise MusicError("The music player is not responding") from error


def is_running():
    try:
        return _request([("get_property", "pid")])[0].get("error") == "success"
    except (OSError, ValueError, MusicError):
        return False


def get_state():
    """Return what is playing, or None when the player is not running."""
    try:
        replies = _request([("get_property", name) for name in _PROPERTIES])
    except (OSError, ValueError, MusicError):
        return None
    values = {name: reply.get("data") for name, reply in zip(_PROPERTIES, replies)}
    prefs = load_prefs()
    url = values["path"]
    track = prefs["tracks"].get(url, {})
    if values["idle-active"] or not values["playlist-count"]:
        status = "stopped"
    elif values["pause"]:
        status = "paused"
    elif values["core-idle"]:
        status = "loading"
    else:
        status = "playing"
    index = values["playlist-pos"]
    return {
        "status": status,
        "url": url,
        "title": track.get("title") or values["media-title"] or "Nothing playing",
        "artist": track.get("artist") or "",
        "volume": round(values["volume"] if values["volume"] is not None else prefs["volume"]),
        "index": index if isinstance(index, int) else -1,
        "count": values["playlist-count"] or 0,
        "position": values["time-pos"] or 0,
        "duration": values["duration"] or 0,
        "loop": prefs["loop"],
        "shuffle": prefs["shuffle"],
    }


def is_playing():
    state = get_state()
    return state is not None and state["status"] in ("playing", "loading")


def _environment():
    env = {key: value for key, value in os.environ.items()
           # A game's audio identity must not be inherited, or muting it would mute the music.
           if not key.startswith("PULSE_PROP")}
    # yt-dlp finds its JavaScript runtime (deno) on PATH.
    env["PATH"] = f"{VENV / 'bin'}{os.pathsep}{env.get('PATH', os.defpath)}"
    env["SLABZERO_YTDLP"] = find_tool("yt-dlp") or "yt-dlp"
    return env


def start(extra_args=()):
    """Start the detached player unless it is already running."""
    if is_running():
        return
    missing = missing_dependencies()
    if missing:
        raise MusicError(f"Music needs {' and '.join(missing)}. Run ./install.sh to install it.")
    prefs = load_prefs()
    log = state_file().with_name("mpv.log")
    command = [
        find_tool("mpv"), "--idle=yes", "--no-config", "--no-video", "--audio-display=no",
        "--no-input-terminal", "--msg-level=all=warn", f"--input-ipc-server={SOCKET_PATH}",
        "--ytdl=yes",
        # These are the fallback when ytdl_fast's quick lookup fails. YouTube rejects (403) the
        # default clients' audio-only URLs; these clients' format 18 streams download.
        "--ytdl-format=18/bestaudio/best",
        "--ytdl-raw-options-append=extractor-args=youtube:player_client=web_music,tv_simply,default",
        f"--script-opts=ytdl_hook-ytdl_path={YTDL_WRAPPER}",
        "--audio-client-name=slabzero-music", "--volume-max=100", f"--volume={prefs['volume']}",
        "--prefetch-playlist=yes", "--demuxer-max-bytes=24MiB", "--demuxer-max-back-bytes=8MiB",
        *extra_args,
    ]
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("wb") as output:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                env=_environment(), start_new_session=True, umask=0o077,
            )
    except OSError as error:
        raise MusicError(f"Cannot start the music player: {error}") from error
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if is_running():
            loop = prefs["loop"]
            _run(("set_property", "loop-playlist", "inf" if loop == "all" else "no"),
                 ("set_property", "loop-file", "inf" if loop == "one" else "no"))
            return
        if process.poll() is not None:
            break
        time.sleep(0.05)
    if process.poll() is None:
        process.kill()
        process.wait()
    raise MusicError(f"The music player did not start; see {log}")


def play_tracks(tracks, index=0, extra_args=()):
    """Replace the queue with tracks ({url, title, artist}) and play tracks[index]."""
    if not tracks:
        raise MusicError("There is nothing to play")
    start(extra_args)
    save_prefs(tracks={track["url"]: {"title": track.get("title", ""),
                                      "artist": track.get("artist", "")} for track in tracks})
    _run(("stop",), *[("loadfile", track["url"], "append") for track in tracks])
    index = max(0, min(index, len(tracks) - 1))
    if load_prefs()["shuffle"]:
        url = tracks[index]["url"]
        _, listing = _run(("playlist-shuffle",), ("get_property", "playlist"))
        entries = listing.get("data") or []
        index = next((i for i, entry in enumerate(entries) if entry.get("filename") == url), 0)
    _run(("set_property", "pause", False), ("set_property", "playlist-pos", index))


def toggle_pause():
    state = get_state()
    if state is None or not state["count"]:
        raise MusicError("No music is queued; open the Music app")
    if state["status"] == "stopped":
        _run(("set_property", "pause", False), ("set_property", "playlist-pos", 0))
    else:
        _run(("cycle", "pause"))


def next_track():
    # "weak" leaves the last track playing when there is nothing after it.
    _run(("playlist-next", "weak"))


def previous_track():
    state = get_state()
    if state is None:
        return
    if state["position"] > 3 or state["index"] == 0:
        _run(("seek", 0, "absolute"))
    else:
        _run(("playlist-prev", "weak"))


def change_volume(delta):
    """Change only the music volume; system and game volume are untouched."""
    state = get_state()
    current = state["volume"] if state else load_prefs()["volume"]
    volume = max(0, min(100, current + delta))
    if state:
        _run(("set_property", "volume", volume))
    save_prefs(volume=volume)
    return volume


def cycle_loop():
    mode = LOOP_MODES[(LOOP_MODES.index(load_prefs()["loop"]) + 1) % len(LOOP_MODES)
                      if load_prefs()["loop"] in LOOP_MODES else 0]
    if is_running():
        _run(("set_property", "loop-playlist", "inf" if mode == "all" else "no"),
             ("set_property", "loop-file", "inf" if mode == "one" else "no"))
    save_prefs(loop=mode)
    return mode


def toggle_shuffle():
    shuffle = not load_prefs()["shuffle"]
    if is_running():
        _run(("playlist-shuffle" if shuffle else "playlist-unshuffle",))
    save_prefs(shuffle=shuffle)
    return shuffle


def stop():
    """End the background player. Safe to call when it is not running."""
    try:
        _request([("quit",)])
    except (OSError, ValueError, MusicError):
        return
    # quit is asynchronous; a following play must not reach the exiting player.
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline and is_running():
        time.sleep(0.02)
