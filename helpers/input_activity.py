"""Notice input straight from evdev, whichever window or process has focus."""
import fcntl
import os
import select
import struct


EVENT = struct.Struct("llHHi")
ABSINFO = struct.Struct("6i")
EV_SYN, EV_KEY, EV_REL, EV_ABS = 0, 1, 2, 3
SYN_DROPPED = 3
EVIOCGBIT_TYPES = 0x80044520
EVIOCGPROP = 0x80044509
EVIOCGABS = 0x80184540
ACCELEROMETER = 6
# Share of an axis's range, so a resting stick's jitter does not count.
AXIS_MOVEMENT = 0.25


def _bits(fd, request):
    try:
        return int.from_bytes(fcntl.ioctl(fd, request, bytes(4)), "little")
    except OSError:
        return 0


class InputActivity:
    def __init__(self, root="/dev/input"):
        self.root = root
        self.devices = {}  # path -> (fd, {axis: [resting value, threshold]})
        self.scanned = False

    def _scan(self):
        """Open new devices; True if a controller appeared since the first scan."""
        try:
            names = os.listdir(self.root)
        except OSError:
            names = []
        connected = False
        for name in names:
            path = os.path.join(self.root, name)
            if not name.startswith("event") or path in self.devices:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue  # Retried next time; udev may still be setting permissions.
            # Motion sensors report constantly.
            if _bits(fd, EVIOCGPROP) & (1 << ACCELEROMETER):
                os.close(fd)
                continue
            axes = {}
            for axis in range(64):
                try:
                    value, low, high = ABSINFO.unpack(
                        fcntl.ioctl(fd, EVIOCGABS + axis, bytes(ABSINFO.size)))[:3]
                except OSError:
                    continue
                if high > low:
                    axes[axis] = [value, max(1, (high - low) * AXIS_MOVEMENT)]
            self.devices[path] = (fd, axes)
            # Waking a Bluetooth pad reconnects it, and that press may send no event.
            connected |= self.scanned and bool(_bits(fd, EVIOCGBIT_TYPES) & (1 << EV_ABS))
        self.scanned = True
        return connected

    def poll(self):
        """True if anything was pressed or moved since the last call."""
        active = self._scan()
        for path, (fd, axes) in list(self.devices.items()):
            while True:
                try:
                    data = os.read(fd, EVENT.size * 64)
                except BlockingIOError:
                    break
                except OSError:
                    os.close(fd)
                    del self.devices[path]
                    break
                if not data:
                    break
                for offset in range(0, len(data) - EVENT.size + 1, EVENT.size):
                    _, _, kind, code, value = EVENT.unpack_from(data, offset)
                    if kind == EV_KEY and value or kind == EV_REL or (kind, code) == (EV_SYN, SYN_DROPPED):
                        active = True
                    elif kind == EV_ABS and code in axes:
                        rest, threshold = axes[code]
                        if abs(value - rest) >= threshold:
                            axes[code][0] = value
                            active = True
        return active

    def wait(self):
        while not self.poll():
            # The timeout picks up devices that connect while waiting.
            select.select([fd for fd, _ in self.devices.values()], [], [], 1.0)

    def close(self):
        for fd, _ in self.devices.values():
            os.close(fd)
        self.devices.clear()
        self.scanned = False


def can_wake(root="/dev/input"):
    """Without a readable input device a sleeping launcher could never return."""
    activity = InputActivity(root)
    try:
        activity.poll()
        return bool(activity.devices)
    finally:
        activity.close()
