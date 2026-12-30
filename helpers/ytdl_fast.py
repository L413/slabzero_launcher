#!/usr/bin/env python3
"""yt-dlp wrapper for mpv: try a quick YouTube lookup before the slow one.

The visionos client needs no JavaScript solving, which takes most of the start-up
time on the Radxa. Its HLS audio (234/233) plays; its plain audio URLs often fail.
"""
import os
import subprocess
import sys


FAST_OPTIONS = ("--format", "234/233/18/bestaudio/best",
                "--extractor-args", "youtube:player_client=visionos")


def main(args):
    ytdl = os.environ.get("SLABZERO_YTDLP", "yt-dlp")
    # Later options win, but everything after "--" is a URL.
    end = args.index("--") if "--" in args else len(args)
    fast = subprocess.run([ytdl, *args[:end], *FAST_OPTIONS, *args[end:]],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if fast.returncode == 0:
        sys.stderr.buffer.write(fast.stderr)
        sys.stdout.buffer.write(fast.stdout)
        return
    os.execvp(ytdl, [ytdl, *args])


if __name__ == "__main__":
    main(sys.argv[1:])
