"""Launcher version, read from the VERSION file at the repository root."""
from pathlib import Path
import re


VERSION_FILE = Path(__file__).resolve().parents[1] / "VERSION"
_VERSION = re.compile(r"v?([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)")


def parse_version(text):
    """Return a normalized "vX.Y.Z" string, or None if text is not a version."""
    match = _VERSION.fullmatch((text or "").strip())
    return f"v{match.group(1)}" if match and len(match.group(1)) <= 32 else None


def read_version(path=VERSION_FILE):
    try:
        return parse_version(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return None
