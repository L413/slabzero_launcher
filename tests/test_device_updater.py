import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("device_updater", ROOT / "scripts/device-updater.py")
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


class DeviceUpdaterTests(unittest.TestCase):
    def test_streams_latest_nonblank_stdout_and_stderr_without_terminal_formatting(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(updater, "STATE", Path(directory)), \
             patch.object(updater.sys, "stdout", new_callable=io.StringIO) as console:
            lines = []

            def report(line):
                updater.publish_progress("b" * 32, line)
                lines.append(json.loads((Path(directory) / "progress.json").read_text())["line"])

            updater.run_logged(
                [sys.executable, "-u", "-c",
                 "import sys; sys.stdout.write('Fetching\\r\\x1b[32m\\x1b]8;;url\\x1b\\\\"
                 "Installing package\\x1b]8;;\\x1b\\\\\\x1b[0m\\n\\n'); "
                 "sys.stderr.write('Configuring package\\n')"],
                env=dict(os.environ), cwd=directory, report=report)
            self.assertEqual(lines, ["Fetching", "Installing package",
                                    "Installing package", "Configuring package"])
            progress = Path(directory) / "progress.json"
            self.assertEqual(json.loads(progress.read_text()), {
                "invocation": "b" * 32, "line": "Configuring package"})
            self.assertIn("Installing package", console.getvalue())
            self.assertEqual(stat.S_IMODE(progress.stat().st_mode), 0o644)
            updater.publish_progress("b" * 32, "\n")
            self.assertEqual(json.loads(progress.read_text())["line"], "Configuring package")
            updater.publish_progress("b" * 32, "x" * 5000)
            self.assertEqual(len(json.loads(progress.read_text())["line"]), 4096)
            self.assertEqual([path.name for path in Path(directory).iterdir()], ["progress.json"])

    def test_streamed_installer_failure_is_not_reported_as_success(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(updater.sys, "stdout", new_callable=io.StringIO):
            report = Mock()
            with self.assertRaises(subprocess.CalledProcessError) as error:
                updater.run_logged([sys.executable, "-c", "print('Build failed'); raise SystemExit(7)"],
                                   env=dict(os.environ), cwd=directory, report=report)
            self.assertEqual(error.exception.returncode, 7)
            report.assert_called_once_with("Build failed\n")

    def test_output_reporting_failure_stops_the_child_before_propagating(self):
        process = MagicMock()
        process.__enter__.return_value = process
        process.stdout = io.StringIO("Building package\n")
        with patch.object(updater.subprocess, "Popen", return_value=process), \
             patch.object(updater.sys, "stdout", new_callable=io.StringIO):
            with self.assertRaisesRegex(OSError, "disk full"):
                updater.run_logged(["installer"], env={}, cwd="/",
                                   report=Mock(side_effect=OSError("disk full")))
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=5)
        self.assertTrue(process.stdout.closed)

    def test_only_fixed_upstream_runs_with_a_clean_root_environment(self):
        revision = "a" * 40
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            config = state / "config.json"
            config.write_text(json.dumps({"user": "device"}))
            with patch.object(updater, "CONFIG", config), patch.object(updater, "STATE", state), \
                 patch.object(updater, "protected_path") as protected, \
                 patch.object(updater.os, "geteuid", return_value=0), \
                 patch.object(updater.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1000)), \
                 patch.dict(os.environ, {"BASH_ENV": "/tmp/untrusted", "PYTHONPATH": "/tmp/untrusted",
                                         "GIT_CONFIG_COUNT": "1", "PATH": "/tmp/untrusted"}), \
                 patch.object(updater, "run_logged") as logged, \
                 patch.object(updater.subprocess, "run", return_value=Mock(stdout=revision + "\n")) as run:
                updater.update()
            protected.assert_any_call(config)
            protected.assert_any_call(state, directory=True)
            clone, install = logged.call_args_list
            self.assertEqual(clone.args[0][1:5],
                             ["-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never"])
            self.assertEqual(clone.args[0][-2], "https://github.com/L413/slabzero_launcher.git")
            self.assertEqual(clone.args[0][clone.args[0].index("--branch") + 1], "main")
            source = Path(clone.args[0][-1])
            self.assertEqual(source.parent.parent, state)
            self.assertEqual(install.args[0],
                             ["/bin/bash", "--noprofile", "--norc", str(source / "install.sh"),
                              "--system-update", "device"])
            for call in logged.call_args_list + run.call_args_list:
                env = call.kwargs["env"]
                self.assertEqual(env["GIT_CONFIG_GLOBAL"], "/dev/null")
                self.assertEqual(env["DEBIAN_FRONTEND"], "noninteractive")
                self.assertNotIn("BASH_ENV", env)
                self.assertNotIn("PYTHONPATH", env)
                self.assertNotIn("GIT_CONFIG_COUNT", env)
                self.assertNotIn("/tmp/untrusted", env["PATH"])
            self.assertEqual((state / "revision").read_text(), revision + "\n")
            self.assertEqual(stat.S_IMODE((state / "revision").stat().st_mode), 0o644)
            self.assertEqual(json.loads((state / "progress.json").read_text())["line"],
                             f"Installed trusted SlabZero revision {revision}")
            self.assertFalse(source.parent.exists())

    def test_failed_install_keeps_previous_revision_and_cleans_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            config = state / "config.json"
            config.write_text('{"user":"device"}')
            (state / "revision").write_text("previous\n")
            with patch.object(updater, "CONFIG", config), patch.object(updater, "STATE", state), \
                 patch.object(updater, "protected_path"), \
                 patch.object(updater.os, "geteuid", return_value=0), \
                 patch.object(updater.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1000)), \
                 patch.object(updater, "run_logged", side_effect=[
                     None, subprocess.CalledProcessError(1, ["installer"])]), \
                 patch.object(updater.subprocess, "run", return_value=Mock(stdout="a" * 40)):
                with self.assertRaises(subprocess.CalledProcessError):
                    updater.update()
            self.assertEqual((state / "revision").read_text(), "previous\n")
            self.assertEqual(sorted(path.name for path in state.iterdir()),
                             ["config.json", "progress.json", "revision"])

    def test_unprotected_paths_and_nonroot_invocations_are_rejected(self):
        path = Mock()
        for mode, uid in ((stat.S_IFREG | 0o644, 1000), (stat.S_IFREG | 0o664, 0),
                          (stat.S_IFLNK | 0o777, 0)):
            with self.subTest(mode=mode, uid=uid):
                path.lstat.return_value = SimpleNamespace(st_mode=mode, st_uid=uid)
                with self.assertRaises(ValueError):
                    updater.protected_path(path)
        with patch.object(updater.os, "geteuid", return_value=1000), \
             patch.object(updater.subprocess, "run") as run:
            with self.assertRaises(PermissionError):
                updater.update()
            run.assert_not_called()
        with patch.object(updater.sys, "argv", ["updater", "/tmp/local-installer"]), \
             patch.object(updater, "update") as update:
            self.assertEqual(updater.main(), 1)
            update.assert_not_called()

    def test_invalid_or_root_launcher_user_is_rejected_before_fetching(self):
        for user in ("root", "device;command", None):
            with self.subTest(user=user), tempfile.TemporaryDirectory() as directory:
                config = Path(directory) / "config.json"
                config.write_text(json.dumps({"user": user}))
                with patch.object(updater, "CONFIG", config), \
                     patch.object(updater, "protected_path"), \
                     patch.object(updater.os, "geteuid", return_value=0), \
                     patch.object(updater.pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=0)), \
                     patch.object(updater.subprocess, "run") as run:
                    with self.assertRaises(ValueError):
                        updater.update()
                    run.assert_not_called()
