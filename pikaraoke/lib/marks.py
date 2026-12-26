"""Videos a host marked in the player control (fork addition).

"BAD": a bad version, never offered on this machine again. "BETTER": good enough
to stay, but the karaoke website should look for a better one, for example with
backing vocals.

Each mark is one small file, so this works without internet. The karaoke
project's NUC sync (nuc-sync/karaoke_sync.py) sends the files to the website,
deletes them and stores in a second file which videos stay blocked. Nothing here
talks to the network or deletes a video.
"""

import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

from pikaraoke.lib.metadata_parser import youtube_id_suffix

DEFAULT_DIR = Path.home() / ".local" / "share" / "karaoke-sync"
BAD, BETTER = "BAD", "BETTER"

_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def marks_dir() -> Path:
    """Where the marks wait for the NUC sync; an environment variable can move it."""
    return Path(os.environ.get("PIKARAOKE_MARKS_DIR") or DEFAULT_DIR / "marks")


def blocked_file() -> Path:
    """Where the NUC sync writes the blocked videos; can be moved as well."""
    return Path(os.environ.get("PIKARAOKE_BLOCKED_FILE") or DEFAULT_DIR / "blocked.json")


def video_id(song_path: str) -> str | None:
    """The YouTube id in a file name, or None for other files."""
    suffix = youtube_id_suffix(song_path)
    return suffix.removesuffix("]")[-11:] if suffix else None


def _mtime(path: Path) -> int | None:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


class MarkStore:
    """Writes marks and knows which videos are blocked right now."""

    def __init__(self, folder: Path, blocked: Path) -> None:
        self._folder = folder
        self._blocked_file = blocked
        self._seen: tuple[int | None, int | None] | None = None
        self._blocked: frozenset[str] = frozenset()
        self._lock = threading.Lock()

    def mark(self, song_path: str, verdict: str) -> bool:
        """Store a mark. False when the video has no YouTube id or on a disk error."""
        youtube_id = video_id(song_path)
        if youtube_id is None or verdict not in (BAD, BETTER):
            return False
        now = datetime.now(timezone.utc)
        data = {
            "youtubeId": youtube_id,
            "verdict": verdict,
            "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        # A name of its own per mark: the sync deletes exactly what it has sent.
        name = f"{now.strftime('%Y%m%dT%H%M%S%f')}-{youtube_id}.json"
        temporary = self._folder / f".{name}.tmp"
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(data), "utf-8")
            os.replace(temporary, self._folder / name)
        except OSError as error:
            logging.error("Could not store the mark for %s: %s", youtube_id, error)
            return False
        with self._lock:
            self._seen = None
        return True

    def blocked(self) -> frozenset[str]:
        """YouTube ids that must not be offered; read again after a change."""
        with self._lock:
            seen = (_mtime(self._folder), _mtime(self._blocked_file))
            if seen != self._seen:
                # Marks first: the sync writes the blocked file before it deletes
                # a mark, so in this order no video slips through.
                pending = self._pending_bad()
                self._blocked = frozenset(pending | self._confirmed())
                self._seen = seen
            return self._blocked

    def is_blocked(self, song_path: str) -> bool:
        """True when this file must not be offered or queued."""
        blocked = self.blocked()
        return bool(blocked) and video_id(song_path) in blocked

    def _pending_bad(self) -> set[str]:
        ids = set()
        for path in self._folder.glob("*.json"):
            data = _read(path)
            if isinstance(data, dict) and data.get("verdict") == BAD:
                ids |= _valid_ids([data.get("youtubeId")])
        return ids

    def _confirmed(self) -> set[str]:
        data = _read(self._blocked_file)
        ids = data.get("blocked") if isinstance(data, dict) else None
        return _valid_ids(ids) if isinstance(ids, list) else set()


def _read(path: Path) -> object:
    try:
        return json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        logging.error("Could not read %s: %s", path, error)
        return None


def _valid_ids(ids: list) -> set[str]:
    return {i for i in ids if isinstance(i, str) and _YOUTUBE_ID.fullmatch(i)}
