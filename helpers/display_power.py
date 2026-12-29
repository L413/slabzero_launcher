import os
from pathlib import Path
import subprocess
import sys


class DisplayPower:
    def __init__(self, backlight_root="/sys/class/backlight"):
        self.backlight_root = Path(backlight_root)
        self.sleeping = False
        self.sway_restore_pending = False
        self.saved_backlights = {}

    def _sway_power(self, enabled):
        if not os.environ.get("SWAYSOCK"):
            return True
        try:
            subprocess.run(
                ["swaymsg", f"output * power {'on' if enabled else 'off'}"],
                check=True, capture_output=True, text=True, timeout=3,
            )
            return True
        except (OSError, subprocess.SubprocessError) as error:
            print(f"Cannot turn Sway display {'on' if enabled else 'off'}: {error}",
                  file=sys.stderr)
            return False

    def sleep(self):
        if self.sleeping:
            return
        self.sleeping = True
        self.sway_restore_pending = True
        self._sway_power(False)
        try:
            devices = sorted(self.backlight_root.glob("*"))
        except OSError as error:
            print(f"Cannot enumerate backlights: {error}", file=sys.stderr)
            return
        for device in devices:
            brightness = device / "brightness"
            power = device / "bl_power"
            if brightness.exists():
                try:
                    if brightness not in self.saved_backlights:
                        previous = brightness.read_text().strip()
                        int(previous)
                        self.saved_backlights[brightness] = previous
                    brightness.write_text("0")
                    continue
                except (OSError, UnicodeError, ValueError) as error:
                    print(f"Cannot turn off backlight {brightness}: {error}", file=sys.stderr)
            if power.exists():
                try:
                    self.saved_backlights[power] = "0"
                    power.write_text("4")
                except OSError as error:
                    print(f"Cannot turn off backlight {power}: {error}", file=sys.stderr)

    def wake(self):
        if not self.sleeping and not self.sway_restore_pending and not self.saved_backlights:
            return
        if self.sway_restore_pending and self._sway_power(True):
            self.sway_restore_pending = False
        for path, value in list(self.saved_backlights.items()):
            try:
                path.write_text(value)
            except OSError as error:
                print(f"Cannot restore backlight {path}: {error}", file=sys.stderr)
            else:
                del self.saved_backlights[path]
        self.sleeping = False
