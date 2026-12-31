"""Stand-in for the launcher while asleep: display off and nothing else loaded.

The launcher replaces itself with this script, which replaces itself with a
fresh launcher on the next input. The process ID stays the same, so whatever
supervises the launcher keeps waiting on it.
"""
import os
from pathlib import Path
import signal
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from helpers.display_power import DisplayPower
from helpers.input_activity import InputActivity


def main():
    display = DisplayPower()

    def stop(signum, frame):
        display.wake()
        sys.exit(128 + signum)

    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, stop)
    for number in (signal.SIGUSR1, signal.SIGUSR2):
        signal.signal(number, signal.SIG_IGN)
    activity = InputActivity()
    display.sleep()
    try:
        activity.wait()
    finally:
        activity.close()
        display.wake()
    os.execv(sys.executable, [sys.executable, str(ROOT / "launcher.py")])


if __name__ == "__main__":
    main()
