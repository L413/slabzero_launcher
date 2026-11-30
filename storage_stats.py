import glob
import json
import os


def content_sources(content_dir, include_removable):
    sources = [content_dir]
    if include_removable:
        sources.extend(glob.glob("/media/*/*/content"))
        sources.extend(glob.glob("/mnt/usb*/content"))
    return list(dict.fromkeys(os.path.realpath(source) for source in sources
                              if os.path.isdir(source)))


def scan_storage(sources):
    games = []
    errors = []

    def report(error):
        errors.append(str(error))

    for source in sources:
        try:
            categories = sorted(os.scandir(source), key=lambda entry: entry.name.lower())
        except OSError as error:
            report(error)
            continue
        for category in categories:
            try:
                is_category = category.is_dir(follow_symlinks=False)
            except OSError as error:
                report(error)
                continue
            if category.name.lower() == "system" or not is_category:
                continue
            try:
                folders = sorted(os.scandir(category.path), key=lambda entry: entry.name.lower())
            except OSError as error:
                report(error)
                continue
            for folder in folders:
                try:
                    is_folder = folder.is_dir(follow_symlinks=False)
                except OSError as error:
                    report(error)
                    continue
                if not is_folder:
                    continue
                manifest = os.path.join(folder.path, "app.json")
                if os.path.islink(manifest) or not os.path.isfile(manifest):
                    continue
                try:
                    with open(manifest, "r", encoding="utf-8") as file:
                        name = json.load(file).get("name", folder.name)
                    if not isinstance(name, str):
                        raise ValueError("App name is not a string")
                except (OSError, UnicodeError, ValueError, AttributeError) as error:
                    report(f"{manifest}: {error}")
                    continue
                size = 0
                before = len(errors)
                for root, dirs, files in os.walk(folder.path, onerror=report, followlinks=False):
                    dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(root, name))]
                    for filename in files:
                        path = os.path.join(root, filename)
                        try:
                            if not os.path.islink(path):
                                size += os.stat(path).st_size
                        except OSError as error:
                            report(error)
                games.append({"name": name, "category": category.name, "path": folder.path,
                              "bytes": size, "incomplete": len(errors) != before})
    games.sort(key=lambda game: (-game["bytes"], game["name"].casefold(), game["path"]))
    return games, errors


def format_size(size):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
