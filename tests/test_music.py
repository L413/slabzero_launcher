import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from helpers import compositor, music, now_playing


ROOT = Path(__file__).resolve().parents[1]


class FakeMpv:
    def __init__(self, path, **properties):
        self.commands = []
        self.properties = dict({"pid": 1, "pause": False, "idle-active": False, "core-idle": False,
                                "volume": 70.0, "path": "u1", "media-title": "raw", "playlist-pos": 0,
                                "playlist-count": 2, "time-pos": 1.0, "duration": 9.0}, **properties)
        self.path = path
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                connection = self.server.accept()[0]
            except OSError:
                return
            with connection, connection.makefile("rb") as stream:
                for line in stream:
                    request = json.loads(line)
                    command = request["command"]
                    self.commands.append(command)
                    reply = {"error": "success", "request_id": request["request_id"]}
                    if command[0] == "get_property":
                        reply["data"] = self.properties.get(command[1])
                    try:
                        connection.sendall(b'{"event": "noise"}\n' + json.dumps(reply).encode() + b"\n")
                    except OSError:
                        break
                    if command == ["quit"]:
                        self.close()

    def close(self):
        if self.server.fileno() >= 0:
            self.server.shutdown(socket.SHUT_RDWR)
            self.server.close()
            os.unlink(self.path)


class MusicControlTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.socket = os.path.join(directory.name, "mpv.sock")
        for patch in (mock.patch.object(music, "SOCKET_PATH", self.socket),
                      mock.patch.object(Path, "home", return_value=Path(directory.name))):
            patch.start()
            self.addCleanup(patch.stop)

    def player(self, **properties):
        player = FakeMpv(self.socket, **properties)
        self.addCleanup(player.close)
        return player

    def test_state_controls_and_stop(self):
        player = self.player()
        music.save_prefs(tracks={"u1": {"title": "Song", "artist": "Band"}})
        state = music.get_state()
        self.assertEqual((state["status"], state["title"], state["artist"]), ("playing", "Song", "Band"))
        music.toggle_pause()
        self.assertIn(["cycle", "pause"], player.commands)
        self.assertEqual(music.change_volume(50), 100)
        self.assertIn(["set_property", "volume", 100], player.commands)
        self.assertEqual(music.load_prefs()["volume"], 100)
        music.stop()
        self.assertIsNone(music.get_state())

    def test_missing_player_and_dependencies_fail_cleanly(self):
        self.assertIsNone(music.get_state())
        music.stop()
        with self.assertRaises(music.MusicError):
            music.toggle_pause()
        with mock.patch.object(music, "find_tool", return_value=None):
            with self.assertRaisesRegex(music.MusicError, "install.sh"):
                music.play_tracks([{"url": "u1"}])

    def test_ignores_another_users_socket(self):
        player = self.player()
        with mock.patch.object(music.os, "getuid", return_value=os.getuid() + 1):
            self.assertIsNone(music.get_state())
            music.stop()
        self.assertEqual(player.commands, [])


class NowPlayingTest(unittest.TestCase):
    def test_only_long_text_scrolls_after_resting_and_then_loops(self):
        self.assertEqual(now_playing.scroll_offset(100, 200, 99999), 0)
        self.assertEqual(now_playing.scroll_offset(300, 200, now_playing.SCROLL_PAUSE_MS), 0)
        self.assertEqual(now_playing.scroll_offset(300, 200, now_playing.SCROLL_PAUSE_MS + 1000),
                         now_playing.SCROLL_SPEED)
        period = now_playing.SCROLL_PAUSE_MS + (300 + now_playing.SCROLL_GAP) * 1000 // now_playing.SCROLL_SPEED
        self.assertEqual(now_playing.scroll_offset(300, 200, period), 0)

    def test_the_card_is_never_mistaken_for_the_launcher_window(self):
        tree = {"nodes": [{"id": 1, "pid": 7, "name": compositor.NOW_PLAYING_TITLE},
                          {"id": 2, "pid": 7, "name": "Slab Zero - OS Environment"}]}
        self.assertEqual(compositor.window_for_pid(tree, 7), 2)


class YtdlWrapperTest(unittest.TestCase):
    def run_wrapper(self, fast_exit):
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "yt-dlp"
            fake.write_text('#!/bin/sh\necho "$@"\n'
                            f'case "$*" in *visionos*) exit {fast_exit};; esac\n')
            fake.chmod(0o755)
            return subprocess.run(
                [str(music.YTDL_WRAPPER), "-J", "--format", "18", "--", "url"],
                env=dict(os.environ, SLABZERO_YTDLP=str(fake)),
                capture_output=True, text=True, check=True).stdout.splitlines()

    def test_quick_lookup_options_override_but_stay_before_the_url(self):
        self.assertEqual(self.run_wrapper(0), [
            "-J --format 18 --format 234/233/18/bestaudio/best "
            "--extractor-args youtube:player_client=visionos -- url"])

    def test_failed_quick_lookup_reruns_the_original_command_alone(self):
        self.assertEqual(self.run_wrapper(1), ["-J --format 18 -- url"])


class SnakeRulesTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("snake_game", ROOT / "content/Games/snake/game.py")
        self.snake = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.snake)
        self.game = self.snake.Snake()
        self.game.food = (0, 0)

    def test_eating_grows_and_scores(self):
        x, y = self.game.body[0]
        self.game.food = (x + 1, y)
        self.assertEqual(self.game.step(), "eat")
        self.assertEqual((len(self.game.body), self.game.score, self.game.high_score), (4, 1, 1))

    def test_reverse_is_ignored_and_quick_turns_are_queued(self):
        x, y = self.game.body[0]
        self.game.turn("left")
        self.game.turn("up")
        self.game.turn("left")
        self.game.step()
        self.game.step()
        self.assertEqual(self.game.body[0], (x - 1, y - 1))

    def test_wall_and_self_collision_but_tail_can_be_followed(self):
        self.game.body = [(5, 5), (5, 6), (6, 6), (6, 5)]
        self.assertIsNone(self.game.step())
        self.game.body = [(5, 5), (5, 6), (6, 6), (6, 5), (7, 5)]
        self.game.direction = (1, 0)
        self.assertEqual(self.game.step(), "over")
        self.game.reset()
        self.game.body = [(self.snake.COLUMNS - 1, 3)]
        self.assertEqual(self.game.step(), "over")


if __name__ == "__main__":
    unittest.main()
