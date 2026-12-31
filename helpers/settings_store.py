import json
import os
from pathlib import Path
import re
import tempfile

from helpers import portal_hostname


ROOT = Path(__file__).resolve().parents[1]
SETTINGS_FILE = ROOT / "config" / "settings_config.json"
FPS_LIMITS = {"idle_fps": 15, "launcher_fps": 60}
DEFAULTS = {
    "brightness": 80, "sleep_timeout": 10, "deadzone": 0.55,
    "idle_fps": 5, "launcher_fps": 30,
    "swap_ab": False,
    "night_mode": False, "night_start": "22:00", "night_end": "07:00", "critical_battery": 3,
    "cpu_profile": "Balanced",
    "auto_start_launcher": True, "relaunch_on_close": False,
    "setup_completed": False, "default_app": "", "superstartup": False,
    "portal_hostname": portal_hostname.DEFAULT,
    "moonlight": {"host": "", "bitrate": 10, "fps": 60, "codec": "hevc",
                  "app": "Desktop", "direct_drm": False},
}


def load_settings(path=SETTINGS_FILE):
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except FileNotFoundError:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("Settings must be a JSON object")
    values = dict(DEFAULTS)
    values.update(data)
    moonlight = data.get("moonlight", {})
    if not isinstance(moonlight, dict):
        raise ValueError("Moonlight settings must be an object")
    values["moonlight"] = dict(DEFAULTS["moonlight"], **moonlight)
    values["portal_hostname"] = portal_hostname.sanitize(values["portal_hostname"])
    m = values["moonlight"]
    if (not isinstance(values["swap_ab"], bool)
            or not isinstance(values["night_mode"], bool)
            or not isinstance(values["auto_start_launcher"], bool)
            or not isinstance(values["relaunch_on_close"], bool)
            or any(not isinstance(values[key], str)
                   or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", values[key])
                   for key in ("night_start", "night_end"))
            or type(values["critical_battery"]) is not int or not 1 <= values["critical_battery"] <= 20
            or values["cpu_profile"] not in ("Battery Saver", "Balanced", "Turbo")
            or not isinstance(values["setup_completed"], bool)
            or not isinstance(values["superstartup"], bool)
            or not isinstance(values["default_app"], str)
            or len(values["default_app"]) > 4096
            or not isinstance(m["host"], str)
            or (m["host"] != "" and not re.fullmatch(r"[A-Za-z0-9:][A-Za-z0-9.:%_-]{0,99}", m["host"]))
            or type(m["bitrate"]) is not int or not 5 <= m["bitrate"] <= 30
            or type(m["fps"]) is not int or m["fps"] not in (30, 60)
            or m["codec"] not in ("hevc", "h264")
            or not isinstance(m["app"], str) or not 0 < len(m["app"]) <= 100 or "\0" in m["app"]
            or not isinstance(m["direct_drm"], bool)
            or type(values["brightness"]) is not int or not 10 <= values["brightness"] <= 100
            or type(values["sleep_timeout"]) is not int or values["sleep_timeout"] not in (0, 1, 2, 5, 10)
            or any(type(values[key]) is not int or not 1 <= values[key] <= maximum
                   for key, maximum in FPS_LIMITS.items())
            or isinstance(values["deadzone"], bool) or not isinstance(values["deadzone"], (int, float))
            or not 0.05 <= values["deadzone"] <= 0.95):
        raise ValueError("Invalid settings value")
    return values


def save_settings(values, path=SETTINGS_FILE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                         prefix=".settings-", delete=False) as file:
            temp = file.name
            json.dump(values, file, indent=2)
            file.write("\n")
        load_settings(temp)
        os.replace(temp, path)
    finally:
        if temp and os.path.exists(temp):
            os.unlink(temp)
