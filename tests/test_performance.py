from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helpers import memory, moonlight_support, visual_preview


class MemoryTierTests(unittest.TestCase):
    def test_tier_sets_the_preview_cache_size(self):
        with tempfile.TemporaryDirectory() as directory:
            meminfo = Path(directory) / "meminfo"
            for total_kb, low, surfaces in ((985_000, True, 3), (3_900_000, False, 24)):
                meminfo.write_text(f"MemTotal:       {total_kb} kB\n")
                self.assertEqual(memory.is_low_ram(memory.total_memory_mb(meminfo)), low)
                with patch.object(visual_preview, "is_low_ram", return_value=low):
                    self.assertEqual(visual_preview.VisualPreview((8, 8)).max_surfaces, surfaces)
            self.assertIsNone(memory.total_memory_mb(Path(directory) / "missing"))


class MoonlightSupportTests(unittest.TestCase):
    def test_failure_message_explains_common_log_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "moonlight.log"
            for output, expected in (("Can't find app Steam", "no app 'Steam'"),
                                     ("You must pair with the PC first", "moonlight pair"),
                                     ("Autodiscovery failed. Specify an IP address next time.", "Set Host"),
                                     ("something unusual", "something unusual")):
                log.write_text(f"$ moonlight stream\n{output}\n")
                self.assertIn(expected, moonlight_support.failure_message(log))
            self.assertIn("no log", moonlight_support.failure_message(log.with_name("missing")))

    def test_direct_drm_needs_the_session_wrapper_and_rockchip_backend(self):
        ready = {"SLABZERO_DRM_SESSION": "1", "XDG_RUNTIME_DIR": "/run/user/1000"}
        self.assertIn("install.sh", moonlight_support.direct_unavailable_reason({}))
        with patch.object(moonlight_support.shutil, "which", return_value="/usr/local/bin/moonlight"):
            with patch.object(moonlight_support, "RK_LIBRARIES", ()):
                self.assertIn("Rockchip", moonlight_support.direct_unavailable_reason(ready))
            with patch.object(moonlight_support, "RK_LIBRARIES", (Path(__file__),)):
                self.assertIsNone(moonlight_support.direct_unavailable_reason(ready))


if __name__ == "__main__":
    unittest.main()
