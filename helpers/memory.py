"""RAM tier detection and memory release."""
import ctypes
import gc


LOW_RAM_MB = 1536


def total_memory_mb(path="/proc/meminfo"):
    try:
        with open(path, encoding="ascii") as file:
            for line in file:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def is_low_ram(total_mb=None):
    if total_mb is None:
        total_mb = total_memory_mb()
    # Unknown (no /proc/meminfo) means a desktop, not a 1 GB board.
    return total_mb is not None and total_mb <= LOW_RAM_MB


def release_memory():
    gc.collect()
    try:
        # Python and SDL free into the C heap; hand the unused pages back to the kernel.
        ctypes.CDLL(None).malloc_trim(0)
    except (OSError, AttributeError):
        pass
