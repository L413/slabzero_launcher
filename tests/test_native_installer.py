import io
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from werkzeug.datastructures import FileStorage

WEB_MANAGER = Path(__file__).resolve().parents[1] / "content" / "System" / "web_manager"
sys.path.insert(0, str(WEB_MANAGER))
import native_installer
import server


def elf(machine=183):
    header = bytearray(64)
    header[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HH", header, 16, 2, machine)
    struct.pack_into("<QQ", header, 24, 0x400000, 64)
    struct.pack_into("<HHH", header, 52, 64, 56, 1)
    return bytes(header) + struct.pack("<IIQQQQQQ", 1, 5, 120, 0x400000, 0, 1, 1, 1) + b"\x00"


def archive(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zip_file:
        for name, value in entries:
            zip_file.writestr(name, value)
    return data.getvalue()


class NativeInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.content = Path(self.temp.name)

    def install(self, data, filename="game.zip", name="My Game", mode="native", executable=""):
        uploaded = FileStorage(stream=io.BytesIO(data), filename=filename)
        return native_installer.install_native(self.content, uploaded, name, "Tester", mode, executable)

    def test_native_zip_produces_launcher_manifest(self):
        target = self.install(archive([("game dir\\main", elf()), ("game dir\\data.txt", "data")]))
        manifest = json.loads((target / "app.json").read_text())
        self.assertEqual(manifest["exec"], "'./game dir/main'")
        self.assertTrue(os.access(target / "game dir" / "main", os.X_OK))
        self.assertEqual((target / "game dir" / "data.txt").read_text(), "data")

    def test_rejects_non_arm_and_does_not_replace_existing_game(self):
        with self.assertRaisesRegex(native_installer.InstallError, "ARM64 Linux executable"):
            self.install(elf(62), "game")
        with self.assertRaisesRegex(native_installer.InstallError, "ARM64 Linux executable"):
            self.install(elf()[:20], "game")
        installed = self.install(elf(), "game")
        with self.assertRaisesRegex(native_installer.InstallError, "already exists"):
            self.install(elf(), "game")
        self.assertEqual((installed / "game").read_bytes(), elf())

    def test_rejects_traversal_and_ambiguous_executables(self):
        with self.assertRaisesRegex(native_installer.InstallError, "Unsafe ZIP"):
            self.install(archive([("../outside", "bad")]))
        with self.assertRaisesRegex(native_installer.InstallError, "found 2"):
            self.install(archive([("first", elf()), ("second", elf())]))
        self.assertFalse((self.content / "outside").exists())
        self.assertEqual(list((self.content / "Games").iterdir()), [])

    def test_rejects_archive_symlinks(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as zip_file:
            link = zipfile.ZipInfo("link")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            zip_file.writestr(link, "../outside")
        with self.assertRaisesRegex(native_installer.InstallError, "Unsafe ZIP"):
            self.install(data.getvalue())

    def test_explicit_executable_and_source_architecture_check(self):
        data = archive([("first", elf()), ("second", elf())])
        target = self.install(data, executable="second")
        self.assertEqual(json.loads((target / "app.json").read_text())["exec"], "./second")
        with patch.object(native_installer.platform, "machine", return_value="x86_64"):
            with self.assertRaisesRegex(native_installer.InstallError, "ARM64 Linux"):
                self.install(archive([("CMakeLists.txt", "project(test)")]), name="Source", mode="source")

    def test_source_without_cmake_file_has_clear_error(self):
        with patch.object(native_installer.platform, "machine", return_value="aarch64"), \
             patch.object(native_installer.shutil, "which", return_value="/usr/bin/cmake"):
            with self.assertRaisesRegex(native_installer.InstallError, "CMakeLists.txt"):
                self.install(archive([("main.c", "int main(void) { return 0; }")]), mode="source")

    @unittest.skipUnless(
        sys.platform.startswith("linux") and platform.machine().lower() in ("aarch64", "arm64")
        and shutil.which("cmake") and shutil.which("cc"),
        "requires an ARM64 Linux CMake toolchain",
    )
    def test_builds_real_arm64_cmake_project(self):
        data = archive([
            ("project/CMakeLists.txt", "cmake_minimum_required(VERSION 3.14)\nproject(example C)\nadd_subdirectory(lib)\nadd_executable(example main.c)\ntarget_link_libraries(example demo)\n"),
            ("project/lib/CMakeLists.txt", "add_library(demo SHARED demo.c)\n"),
            ("project/lib/demo.c", "int value(void) { return 7; }\n"),
            ("project/main.c", "int value(void); int main(void) { return value(); }\n"),
        ])
        target = self.install(data, name="Source", mode="source")
        executable = target / ".slabzero-build" / "example"
        self.assertTrue(native_installer.is_arm64_executable(executable))
        self.assertEqual(subprocess.run([str(executable)], check=False).returncode, 7)
        self.assertEqual(json.loads((target / "app.json").read_text())["exec"], "./.slabzero-build/example")


class InstallerWebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.content_patch = patch.object(server, "CONTENT_DIR", self.temp.name)
        self.code_patch = patch.object(server, "ACCESS_CODE", "1234567890abcdef")
        self.content_patch.start()
        self.code_patch.start()
        self.addCleanup(self.content_patch.stop)
        self.addCleanup(self.code_patch.stop)
        self.client = server.app.test_client()

    def test_access_code_and_csrf_required(self):
        self.assertEqual(self.client.post("/install-native").status_code, 302)
        self.assertEqual(self.client.post("/login", data={"code": "wrong"}).status_code, 200)
        self.assertEqual(self.client.post("/login", data={"code": "1234567890abcdef"}).status_code, 302)
        self.assertEqual(self.client.post("/install-native").status_code, 403)
        self.assertEqual(self.client.post("/upload").status_code, 403)

    def test_web_install_and_failure_are_visible(self):
        self.client.post("/login", data={"code": "1234567890abcdef"})
        with self.client.session_transaction() as state:
            csrf = state["csrf"]
        response = self.client.post("/install-native", data={
            "csrf": csrf, "app_name": "Web Game", "mode": "native", "trusted": "yes",
            "game_file": (io.BytesIO(elf()), "game"),
        }, follow_redirects=True)
        self.assertIn(b"Installed web_game", response.data)
        response = self.client.post("/install-native", data={
            "csrf": csrf, "app_name": "Wrong Game", "mode": "native", "trusted": "yes",
            "game_file": (io.BytesIO(elf(62)), "game"),
        }, follow_redirects=True)
        self.assertIn(b"ARM64 Linux executable", response.data)


if __name__ == "__main__":
    unittest.main()
