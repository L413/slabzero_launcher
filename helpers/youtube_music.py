"""YouTube Music search through ytmusicapi; streams are resolved by mpv with yt-dlp."""
import sys

from helpers import music


KINDS = ("songs", "artists", "playlists")
TRACK_URL = "https://music.youtube.com/watch?v="


def _client():
    for site in sorted(music.VENV.glob("lib/python*/site-packages")):
        if str(site) not in sys.path:
            sys.path.append(str(site))
    try:
        from ytmusicapi import YTMusic
    except ImportError as error:
        raise music.MusicError("Search needs ytmusicapi. Run ./install.sh to install it.") from error
    return YTMusic()


def _artists(entry):
    return ", ".join(artist["name"] for artist in entry.get("artists") or () if artist.get("name"))


def _track(entry):
    return {"url": TRACK_URL + entry["videoId"], "title": entry.get("title") or "Unknown title",
            "artist": _artists(entry), "duration": entry.get("duration") or ""}


def _playable(entries):
    return [_track(entry) for entry in entries or ()
            if entry.get("videoId") and entry.get("isAvailable") is not False]


def _call(function):
    try:
        return function(_client())
    except music.MusicError:
        raise
    except OSError as error:  # requests' connection and timeout errors
        raise music.MusicError("Offline: cannot reach YouTube Music") from error
    except Exception as error:  # ytmusicapi raises many types when YouTube changes
        raise music.MusicError(f"YouTube Music request failed: {error}") from error


def search(kind, query):
    """Return tracks for "songs", or openable entries for artists and playlists."""
    if kind not in KINDS:
        raise ValueError(f"Unknown search type: {kind}")

    def run(client):
        entries = client.search(query, filter=kind, limit=20)
        if kind == "songs":
            return _playable(entries)
        results = []
        for entry in entries:
            if not entry.get("browseId"):
                continue
            title = entry.get("artist") if kind == "artists" else entry.get("title")
            count = entry.get("itemCount")
            detail = "Artist" if kind == "artists" else " - ".join(
                str(part) for part in (entry.get("author"), count and f"{count} songs") if part)
            results.append({"kind": kind, "id": entry["browseId"],
                            "title": title or "Unknown", "artist": detail})
        return results

    return _call(run)


def open_result(result):
    """Return the tracks of an artist or playlist search result."""
    def run(client):
        if result["kind"] == "playlists":
            return _playable(client.get_playlist(result["id"], limit=100).get("tracks"))
        songs = client.get_artist(result["id"]).get("songs") or {}
        if songs.get("browseId"):
            playlist = songs["browseId"].removeprefix("VL")
            return _playable(client.get_playlist(playlist, limit=100).get("tracks"))
        return _playable(songs.get("results"))

    return _call(run)
