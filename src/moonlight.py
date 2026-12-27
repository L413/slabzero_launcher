import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from helpers.settings_store import load_settings


def main():
    try:
        config = load_settings()["moonlight"]
        args = ["moonlight", "stream", "-platform", "sdl", "-bitrate",
                str(config["bitrate"] * 1000), "-fps", str(config["fps"]),
                "-codec", config["codec"]]
        if config["host"]:
            args.append(config["host"])
        os.execvp(args[0], args)
    except (OSError, ValueError) as error:
        print(f"Cannot start Moonlight: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
