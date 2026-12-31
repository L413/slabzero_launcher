import os
from pathlib import Path
import shlex
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from helpers import moonlight_support
from helpers.settings_store import load_settings


def redirect_output(log_file):
    """Send this process's and Moonlight's stdout/stderr to the log."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    log = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    sys.stdout.flush()
    sys.stderr.flush()
    os.dup2(log, 1)
    os.dup2(log, 2)
    os.close(log)


def main(argv=()):
    direct = "--direct" in argv
    try:
        redirect_output(moonlight_support.LOG_FILE)
    except OSError as error:
        print(f"Cannot write the Moonlight log: {error}", file=sys.stderr)
    try:
        config = load_settings()["moonlight"]
        # rk decodes on the Rockchip VPU but needs the display to itself (no compositor).
        args = ["moonlight", "stream", "-platform", "rk" if direct else "sdl",
                "-bitrate", str(config["bitrate"] * 1000), "-fps", str(config["fps"]),
                "-codec", config["codec"], "-app", config["app"]]
        if config["host"]:
            args.append(config["host"])
        # Inherited from the launcher's pygame; SDL would name the window after it.
        os.environ.pop("SDL_VIDEO_X11_WMCLASS", None)
        if not direct:
            if os.environ.get("WAYLAND_DISPLAY"):
                os.environ.setdefault("SDL_VIDEODRIVER", "wayland")
            # SDL drops controller input unless its window has keyboard focus,
            # which a Sway seat without a keyboard never gives.
            os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
        print(f"$ {shlex.join(args)}\n$ cwd={os.getcwd()} "
              f"SDL_VIDEODRIVER={os.environ.get('SDL_VIDEODRIVER', '')}", file=sys.stderr, flush=True)
        if shutil.which(args[0]) is None:
            print("moonlight is not installed or not in PATH; run ./install.sh", file=sys.stderr)
            return 127
        os.execvp(args[0], args)
    except (OSError, ValueError) as error:
        print(f"Cannot start Moonlight: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
