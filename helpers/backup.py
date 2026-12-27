from datetime import datetime
import os
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def backup_config(root):
    root = Path(root).resolve()
    destination = root / "backups"
    destination.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("slabzero-%Y%m%d-%H%M%S-%f.zip")
    archive = destination / name
    sources = [root / "config"]
    sources.extend(path for path in (root / "content").glob("*/*/saves") if path.is_dir())
    file = os.fdopen(os.open(archive, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb")
    try:
        with file, ZipFile(file, "w", ZIP_DEFLATED) as output:
            for source in sources:
                if source.is_symlink() or not source.is_dir():
                    continue
                for path in source.rglob("*"):
                    if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root):
                        output.write(path, path.relative_to(root))
    except (OSError, ValueError):
        archive.unlink(missing_ok=True)
        raise
    return archive
