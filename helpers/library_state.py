import json
import math
import os
import tempfile


def load_library_state(path):
    try:
        with open(path, "r", encoding="utf-8") as file:
            state = json.load(file)
    except FileNotFoundError:
        return {"favorites": [], "recent": {}}
    if (not isinstance(state, dict) or not isinstance(state.get("favorites"), list)
            or not all(isinstance(item, str) for item in state["favorites"])
            or len(set(state["favorites"])) != len(state["favorites"])
            or not isinstance(state.get("recent"), dict)
            or not all(isinstance(key, str) and isinstance(value, (int, float))
                       and not isinstance(value, bool)
                       and (isinstance(value, int) or math.isfinite(value)) and value >= 0
                       for key, value in state["recent"].items())):
        raise ValueError("Invalid favorites and recent activity data")
    return state


def save_library_state(path, state):
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory,
                                         prefix=".library-", suffix=".tmp",
                                         delete=False) as file:
            temp_path = file.name
            json.dump(state, file, indent=2)
        os.replace(temp_path, path)
    finally:
        if temp_path and os.path.exists(temp_path):
            os.unlink(temp_path)
