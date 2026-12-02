from pathlib import Path


def _read_text(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def _read_number(path):
    text = _read_text(path)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def read_battery(power_supply_dir="/sys/class/power_supply"):
    root = Path(power_supply_dir)
    try:
        supplies = sorted(root.iterdir())
    except OSError:
        return None
    external_power = any(
        (supply_type == "Mains" or supply_type.startswith("USB"))
        and _read_number(supply / "online") == 1
        for supply in supplies
        for supply_type in [_read_text(supply / "type") or ""]
    )
    for supply in supplies:
        if _read_text(supply / "type") != "Battery":
            continue
        if _read_number(supply / "present") == 0:
            continue
        percent = _read_number(supply / "capacity")
        if percent is None or not 0 <= percent <= 100:
            continue
        status = _read_text(supply / "status") or "Unknown"
        seconds = None
        if status.lower() == "discharging" and not external_power:
            seconds = _read_number(supply / "time_to_empty_now")
            if seconds is None or seconds <= 0:
                seconds = None
                for remaining_name, rate_name in (("energy_now", "power_now"),
                                                  ("charge_now", "current_now")):
                    remaining = _read_number(supply / remaining_name)
                    rate = _read_number(supply / rate_name)
                    if remaining is not None and remaining >= 0 and rate:
                        seconds = int(remaining * 3600 / abs(rate))
                        break
        return {"percent": percent, "status": status, "runtime_seconds": seconds,
                "external_power": external_power}
    return None


def is_low_battery(battery, threshold=15):
    return (battery is not None and battery["percent"] <= threshold
            and not battery["external_power"]
            and battery["status"].lower() not in ("charging", "full", "not charging"))


def format_runtime(seconds):
    if seconds < 60:
        return "<1m"
    minutes = seconds // 60
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"
