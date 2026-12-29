import math
from pathlib import Path
import shutil
import subprocess
import sys

import pygame

from helpers.theme import color


def signal_percent(level):
    if 128 <= level <= 255:
        level -= 256
    if not math.isfinite(level) or not -120 <= level < 0:
        return None
    return max(0, min(100, round(2 * (level + 100))))


def read_wifi_status(net_dir="/sys/class/net", wireless_file="/proc/net/wireless"):
    root = Path(net_dir)
    signals = {}
    try:
        for line in Path(wireless_file).read_text().splitlines()[2:]:
            if ":" not in line:
                continue
            name, values = line.split(":", 1)
            fields = values.split()
            if len(fields) >= 3:
                signals[name.strip()] = signal_percent(float(fields[2]))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        print(f"Cannot read Wi-Fi signal: {error}", file=sys.stderr)
    try:
        interfaces = {path.name for path in root.iterdir()
                      if (path / "wireless").exists() or (path / "phy80211").exists()}
    except FileNotFoundError:
        return False, None
    except OSError as error:
        print(f"Cannot read Wi-Fi interfaces: {error}", file=sys.stderr)
        return False, None
    interfaces.update(signals)
    unknown_connected = False
    for name in sorted(interfaces):
        try:
            state = (root / name / "operstate").read_text().strip()
        except OSError as error:
            print(f"Cannot read Wi-Fi state for {name}: {error}", file=sys.stderr)
            continue
        if state not in ("up", "unknown"):
            continue
        try:
            if (root / name / "carrier").read_text().strip() == "0":
                continue
        except FileNotFoundError:
            pass
        except OSError as error:
            print(f"Cannot read Wi-Fi carrier for {name}: {error}", file=sys.stderr)
        if state == "up" and signals.get(name) is not None:
            return True, signals[name]
        if shutil.which("iw"):
            try:
                result = subprocess.run(["iw", "dev", name, "link"], capture_output=True,
                                        text=True, check=True, timeout=1)
                if "Not connected." in result.stdout:
                    continue
                if "Connected to " in result.stdout:
                    for line in result.stdout.splitlines():
                        if line.strip().startswith("signal:"):
                            return True, signal_percent(float(line.split()[1]))
                    unknown_connected = True
                    continue
            except (OSError, subprocess.SubprocessError, ValueError) as error:
                print(f"Cannot read live Wi-Fi signal for {name}: {error}", file=sys.stderr)
        unknown_connected |= state == "up"
    return unknown_connected, None


def draw_wifi_icon(surface, x, y, connected, strength, font):
    if not connected:
        pygame.draw.circle(surface, color("surface_light"), (x, y), 2)
        pygame.draw.line(surface, color("border"), (x - 6, y + 2), (x + 6, y - 10), 2)
        return
    for threshold, width in zip((25, 50, 75), (8, 16, 24)):
        shade = color("accent") if strength is not None and strength >= threshold else color("border")
        pygame.draw.arc(surface, shade, (x - width // 2, y - width // 2, width, width),
                        math.pi / 4, 3 * math.pi / 4, 2)
    pygame.draw.circle(surface, color("accent"), (x, y), 2)
    if strength is None:
        surface.blit(font.render("?", True, color("text_muted")), (x + 8, y - 14))
