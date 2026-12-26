"""Charts of the karaoke website to browse at a party (fork addition).

The karaoke project's NUC sync (nuc-sync/karaoke_sync.py) fetches the charts
while the NUC has internet and writes them to one JSON file. It holds only songs
whose video is on this machine. Nothing here talks to the network.
"""

import json
import logging
import os
import threading
from collections.abc import Iterable
from pathlib import Path

DEFAULT_FILE = Path.home() / ".local" / "share" / "karaoke-sync" / "charts.json"


def charts_file() -> Path:
    """Where the NUC sync writes the charts; an environment variable can move it."""
    return Path(os.environ.get("PIKARAOKE_CHARTS_FILE") or DEFAULT_FILE)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _valid_song(song: object) -> dict | None:
    if not isinstance(song, dict):
        return None
    title, artist, file = song.get("title"), song.get("artist"), song.get("file")
    if not _text(title) or not _text(artist) or not _text(file):
        return None
    # A bare file name only, so it cannot point outside the songs folder.
    if "/" in file or "\\" in file:
        return None
    return {"title": title, "artist": artist, "file": file}


def _valid_chart(chart: object, songs: list[dict | None]) -> dict | None:
    if not isinstance(chart, dict) or not isinstance(chart.get("songs"), list):
        return None
    if not _text(chart.get("slug")) or not _text(chart.get("title")):
        return None
    picked = [
        songs[i] for i in chart["songs"] if isinstance(i, int) and 0 <= i < len(songs) and songs[i]
    ]
    return {"slug": chart["slug"], "title": chart["title"], "songs": picked}


def parse_charts(data: object) -> list[dict]:
    """The groups with their charts. Malformed parts are skipped, not fatal."""
    if not isinstance(data, dict):
        return []
    songs, groups = data.get("songs"), data.get("groups")
    if not isinstance(songs, list) or not isinstance(groups, list):
        return []
    # Charts refer to songs by position, so a bad song leaves a gap here.
    valid_songs = [_valid_song(song) for song in songs]
    result = []
    for group in groups:
        if not isinstance(group, dict) or not _text(group.get("title")):
            continue
        entries = group.get("charts")
        if not isinstance(entries, list):
            continue
        charts = [c for c in (_valid_chart(chart, valid_songs) for chart in entries) if c]
        if charts:
            result.append({"title": group["title"], "charts": charts})
    return result


class ChartsStore:
    """Reads the charts file again whenever the sync has replaced it."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._mtime: int | None = None
        self._groups: list[dict] = []
        self._lock = threading.Lock()

    def groups(self) -> list[dict]:
        """All groups, or an empty list while there is no usable file."""
        try:
            mtime = self._path.stat().st_mtime_ns
        except OSError:
            return []
        with self._lock:
            if mtime != self._mtime:
                try:
                    self._groups = parse_charts(json.loads(self._path.read_text("utf-8")))
                except (OSError, ValueError) as error:
                    logging.error("Could not read the charts file %s: %s", self._path, error)
                    self._groups = []
                self._mtime = mtime
            return self._groups

    def get(self, slug: str) -> dict | None:
        """One chart by the name in its address."""
        for group in self.groups():
            for chart in group["charts"]:
                if chart["slug"] == slug:
                    return chart
        return None


def singable(songs: list[dict], library: Iterable[str]) -> list[dict]:
    """The songs PiKaraoke has right now, with their full path."""
    by_name = {os.path.basename(path): path for path in library}
    return [{**song, "path": by_name[song["file"]]} for song in songs if song["file"] in by_name]
