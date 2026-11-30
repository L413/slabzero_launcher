import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shlex
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import zipfile

MAX_ARCHIVE_FILES = 10000
MAX_EXTRACTED_BYTES = 1024 * 1024 * 1024
BUILD_TIMEOUT = 900
_build_lock = threading.Lock()
_active_processes = set()


class InstallError(Exception):
    pass


def is_arm64_executable(path):
    with path.open("rb") as file:
        header = file.read(64)
        if len(header) != 64 or header[:7] != b"\x7fELF\x02\x01\x01":
            return False
        elf_type, machine = struct.unpack_from("<HH", header, 16)
        entry, offset = struct.unpack_from("<QQ", header, 24)
        header_size, entry_size, count = struct.unpack_from("<HHH", header, 52)
        size = os.fstat(file.fileno()).st_size
        if (
            elf_type not in (2, 3) or machine != 183 or not entry
            or header_size != 64 or entry_size < 56 or not count
            or offset < header_size or offset + entry_size * count > size
        ):
            return False
        for index in range(count):
            file.seek(offset + index * entry_size)
            segment = file.read(56)
            kind, flags, file_offset, address, _, file_size, memory_size, _ = struct.unpack("<IIQQQQQQ", segment)
            if (
                kind == 1 and flags & 1 and file_offset + file_size <= size
                and address <= entry < address + memory_size
            ):
                return True
        return False


def extract_archive(archive, destination):
    try:
        with zipfile.ZipFile(archive) as source:
            entries = source.infolist()
            if len(entries) > MAX_ARCHIVE_FILES or sum(e.file_size for e in entries) > MAX_EXTRACTED_BYTES:
                raise InstallError("The ZIP contains too many files or exceeds the 1 GiB extracted size limit.")
            seen = set()
            for entry in entries:
                name = entry.filename.replace("\\", "/")
                parts = name.rstrip("/").split("/")
                mode = entry.external_attr >> 16 if entry.create_system == 3 else 0
                kind = stat.S_IFMT(mode)
                if (
                    not name
                    or name.startswith("/")
                    or any(part in ("", ".", "..") for part in parts)
                    or ":" in parts[0]
                    or kind not in (0, stat.S_IFREG, stat.S_IFDIR)
                ):
                    raise InstallError(f"Unsafe ZIP entry: {entry.filename!r}")
                relative = PurePosixPath(*parts)
                if relative in seen:
                    raise InstallError(f"Duplicate ZIP entry: {entry.filename!r}")
                seen.add(relative)
                target = destination.joinpath(*parts)
                if name.endswith("/"):
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with source.open(entry) as src, target.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                    if mode & 0o111:
                        target.chmod(target.stat().st_mode | (mode & 0o111))
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise InstallError(f"Could not extract ZIP: {exc}") from exc


def build_source(root):
    if not sys.platform.startswith("linux") or platform.machine().lower() not in ("aarch64", "arm64"):
        raise InstallError("CMake builds must run on an ARM64 Linux device, not this preview.")
    if not shutil.which("cmake"):
        raise InstallError("CMake is not installed. Install CMake and a C/C++ toolchain first.")

    cmake_file = root / "CMakeLists.txt"
    if not cmake_file.is_file():
        candidates = [p for p in root.glob("*/CMakeLists.txt") if p.is_file()]
        if len(candidates) != 1:
            raise InstallError("The ZIP must contain a CMakeLists.txt at its root or in one top-level folder.")
        cmake_file = candidates[0]
    build_dir = root / ".slabzero-build"
    if build_dir.exists():
        raise InstallError("The ZIP must not contain a .slabzero-build directory.")

    for command in (
        [
            "cmake", "-S", str(cmake_file.parent), "-B", str(build_dir),
            "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_BUILD_RPATH_USE_ORIGIN=ON",
        ],
        ["cmake", "--build", str(build_dir), "--parallel", "2"],
    ):
        with tempfile.TemporaryFile(mode="w+b") as output:
            try:
                process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
            except OSError as exc:
                raise InstallError(f"Could not start CMake: {exc}") from exc
            _active_processes.add(process)
            try:
                try:
                    code = process.wait(timeout=BUILD_TIMEOUT)
                except subprocess.TimeoutExpired as exc:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise InstallError("CMake timed out after 15 minutes.") from exc
            finally:
                _active_processes.discard(process)
            if code:
                output.seek(0, os.SEEK_END)
                output.seek(max(0, output.tell() - 8000))
                log = output.read().decode("utf-8", errors="replace")
                raise InstallError(f"CMake failed (exit {code}):\n{log}")
    return build_dir


def cancel_builds():
    for process in tuple(_active_processes):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def choose_executable(root, search_root, requested):
    if requested:
        name = requested.replace("\\", "/")
        parts = name.split("/")
        if name.startswith("/") or any(p in ("", ".", "..") for p in parts) or ":" in parts[0]:
            raise InstallError("Executable path must be a relative path inside the uploaded game.")
        candidate = root.joinpath(*parts)
        try:
            candidate.resolve().relative_to(root.resolve())
        except ValueError as exc:
            raise InstallError("Executable path must stay inside the uploaded game.") from exc
        if not candidate.is_file() or candidate.is_symlink():
            raise InstallError(f"Executable not found inside the game: {requested}")
        if not is_arm64_executable(candidate):
            raise InstallError("The selected file is not a native ARM64 Linux executable.")
        return candidate

    candidates = []
    for path in search_root.rglob("*"):
        if search_root != root and "CMakeFiles" in path.relative_to(search_root).parts:
            continue
        if (
            path.is_file() and not path.is_symlink()
            and not re.search(r"\.so(?:\.\d+)*$", path.name)
            and is_arm64_executable(path)
        ):
            candidates.append(path)
    if not candidates:
        raise InstallError("No native ARM64 Linux executable found. Windows executables, x86 builds and ROMs cannot run natively.")
    if len(candidates) > 1:
        names = ", ".join(str(p.relative_to(root)) for p in candidates[:10])
        raise InstallError(
            "Expected one ARM64 executable; found "
            f"{len(candidates)}. Set the executable path explicitly."
            + (f" Candidates: {names}" if names else "")
        )
    return candidates[0]


def install_native(content_dir, game_file, app_name, author, mode, requested, icon_file=None):
    name = app_name.strip()
    if not name or len(name) > 100:
        raise InstallError("Enter a game name of at most 100 characters.")
    slug = re.sub(r"[^a-zA-Z0-9_-]", "_", name.lower())
    if not slug.strip("_"):
        raise InstallError("The game name must contain a letter, number, hyphen, or underscore.")
    if mode not in ("native", "source"):
        raise InstallError("Choose either a native game or a CMake source ZIP.")
    if not game_file or not game_file.filename:
        raise InstallError("Select a game file to upload.")

    category = Path(content_dir) / "Games"
    category.mkdir(parents=True, exist_ok=True)
    target = category / slug
    with tempfile.TemporaryDirectory(prefix=".install-", dir=category) as temporary:
        temp = Path(temporary)
        root = temp / "game"
        root.mkdir()
        upload = temp / "upload"
        game_file.save(upload)
        zipped = game_file.filename.lower().endswith(".zip")
        if mode == "source" and not zipped:
            raise InstallError("A CMake source project must be uploaded as a ZIP.")
        if zipped:
            extract_archive(upload, root)
        else:
            filename = Path(game_file.filename.replace("\\", "/")).name
            if filename in ("", ".", ".."):
                raise InstallError("Invalid game filename.")
            shutil.move(str(upload), str(root / filename))

        if mode == "source":
            if not _build_lock.acquire(blocking=False):
                raise InstallError("Another source build is already running.")
            try:
                search_root = build_source(root)
            finally:
                _build_lock.release()
        else:
            search_root = root
        executable = choose_executable(root, search_root, requested.strip())
        executable.chmod(executable.stat().st_mode | 0o111)
        relative = executable.relative_to(root).as_posix()
        if icon_file and icon_file.filename:
            icon_file.save(root / "icon.png")
        manifest = {
            "name": name,
            "author": author.strip()[:100] or "Homebrew",
            "order": 10,
            "exec": shlex.quote("./" + relative),
        }
        with (root / "app.json").open("w", encoding="utf-8") as file:
            json.dump(manifest, file, indent=2)
        try:
            os.mkdir(target)
        except FileExistsError as exc:
            raise InstallError("A game with that name already exists; choose a different name.") from exc
        try:
            os.replace(root, target)
        except OSError:
            os.rmdir(target)
            raise
    return target
