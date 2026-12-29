from pathlib import Path
from collections import deque
import time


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


def read_external_power(power_supply_dir="/sys/class/power_supply"):
    root = Path(power_supply_dir)
    try:
        supplies = sorted(root.iterdir())
    except OSError:
        return None
    disconnected = False
    for supply in supplies:
        if _read_text(supply / "scope") == "Device":
            continue
        supply_type = _read_text(supply / "type") or ""
        if supply_type == "Battery":
            status = (_read_text(supply / "status") or "").lower()
            if status in ("charging", "full", "not charging"):
                return True
            disconnected |= status == "discharging"
        elif supply_type in ("Mains", "Wireless") or supply_type.startswith("USB"):
            online = _read_number(supply / "online")
            if online is not None and online > 0:
                return True
            # TCPM can report offline while an unmonitored USB power input is in use.
            if not supply.name.startswith("tcpm-source-psy-"):
                disconnected |= online == 0
    for role in (root.parent / "typec").glob("port*/power_role"):
        partner = role.parent.with_name(role.parent.name + "-partner")
        value = _read_text(role) or ""
        if partner.exists() and (value == "sink" or "[sink]" in value.split()):
            return True
    return False if disconnected else None


def read_battery(power_supply_dir="/sys/class/power_supply"):
    root = Path(power_supply_dir)
    try:
        supplies = sorted(root.iterdir())
    except OSError:
        return None
    external_power = read_external_power(root)
    for supply in supplies:
        if _read_text(supply / "type") != "Battery":
            continue
        if _read_text(supply / "scope") == "Device":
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
        voltage = _read_number(supply / "voltage_now")
        return {"percent": percent, "status": status, "runtime_seconds": seconds,
                "voltage_uv": voltage if voltage and voltage > 0 else None,
                "external_power": external_power}
    return None


class DischargeEstimator:
    """Estimate runtime from observed SOC loss; never extrapolate charging samples."""

    def __init__(self, window_seconds=3600, minimum_seconds=60):
        self.samples = deque()
        self.window_seconds = window_seconds
        self.minimum_seconds = minimum_seconds

    def update(self, battery, now=None):
        now = time.monotonic() if now is None else now
        if (battery is None or battery["external_power"]
                or battery["status"].lower() != "discharging"):
            self.samples.clear()
            return None
        percent = battery["percent"]
        if self.samples and (now <= self.samples[-1][0] or percent > self.samples[-1][1]):
            self.samples.clear()
        self.samples.append((now, percent))
        while len(self.samples) > 1 and now - self.samples[1][0] >= self.window_seconds:
            self.samples.popleft()
        elapsed = now - self.samples[0][0]
        lost = self.samples[0][1] - percent
        if elapsed < self.minimum_seconds or lost <= 0:
            return None
        return int(percent * elapsed / lost)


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
