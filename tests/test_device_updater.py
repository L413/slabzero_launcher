import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("device_updater", ROOT / "scripts/device-updater.py")
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


class DeviceUpdaterTests(unittest.TestCase):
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
                 patch.object(updater.subprocess, "run", side_effect=[
                     Mock(), Mock(stdout=revision + "\n"), Mock(),
                 ]) as run:
                updater.update()
            protected.assert_any_call(config)
            protected.assert_any_call(state, directory=True)
            clone, rev_parse, install = run.call_args_list
            self.assertEqual(clone.args[0][1:5],
                             ["-c", "core.hooksPath=/dev/null", "-c", "protocol.file.allow=never"])
            self.assertEqual(clone.args[0][-2], "https://github.com/L413/slabzero_launcher.git")
            self.assertEqual(clone.args[0][clone.args[0].index("--branch") + 1], "main")
            source = Path(clone.args[0][-1])
            self.assertEqual(source.parent.parent, state)
            self.assertEqual(install.args[0],
                             ["/bin/bash", "--noprofile", "--norc", str(source / "install.sh"),
                              "--system-update", "device"])
            for call in run.call_args_list:
                env = call.kwargs["env"]
                self.assertEqual(env["GIT_CONFIG_GLOBAL"], "/dev/null")
                self.assertEqual(env["DEBIAN_FRONTEND"], "noninteractive")
                self.assertNotIn("BASH_ENV", env)
                self.assertNotIn("PYTHONPATH", env)
                self.assertNotIn("GIT_CONFIG_COUNT", env)
                self.assertNotIn("/tmp/untrusted", env["PATH"])
            self.assertEqual((state / "revision").read_text(), revision + "\n")
            self.assertEqual(stat.S_IMODE((state / "revision").stat().st_mode), 0o644)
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
                 patch.object(updater.subprocess, "run", side_effect=[
                     Mock(), Mock(stdout="a" * 40), subprocess.CalledProcessError(1, ["installer"]),
                 ]):
                with self.assertRaises(subprocess.CalledProcessError):
                    updater.update()
            self.assertEqual((state / "revision").read_text(), "previous\n")
            self.assertEqual(sorted(path.name for path in state.iterdir()), ["config.json", "revision"])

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
