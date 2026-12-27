"""YouTube songs guests ask for, until a host decides (fork addition).

A guest's search result is not downloaded right away: it waits here. A host
approves it, or rejects it, and a rejected video is remembered, so it cannot be
asked for again until a host allows it. Kept in one JSON file on this machine.
"""

import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_FILE = Path.home() / ".local" / "share" / "karaoke-sync" / "song-requests.json"
PENDING, REJECTED = "pending", "rejected"
MAX_PENDING = 100
MAX_REJECTED = 2000
MAX_TEXT = 200

_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")


def requests_file() -> Path:
    """Where the requests are kept; an environment variable can move the file."""
    return Path(os.environ.get("PIKARAOKE_REQUESTS_FILE") or DEFAULT_FILE)


def is_video_id(text: str) -> bool:
    """Whether this can be a YouTube id."""
    return _YOUTUBE_ID.fullmatch(text) is not None


def youtube_url(youtube_id: str) -> str:
    """The plain address of a video, built here and never taken from a guest."""
    return f"https://www.youtube.com/watch?v={youtube_id}"


def _load(path: Path) -> tuple[dict[str, dict[str, dict]], bool]:
    """Both lists by YouTube id, oldest first, and whether guests may ask.
    Malformed entries are skipped."""
    lists: dict[str, dict[str, dict]] = {PENDING: {}, REJECTED: {}}
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return lists, True
    except (OSError, ValueError) as error:
        logging.error("Could not read the song requests %s: %s", path, error)
        return lists, True
    if not isinstance(data, dict):
        return lists, True
    for name, entries in lists.items():
        found = data.get(name)
        for entry in found if isinstance(found, list) else []:
            if isinstance(entry, dict) and _YOUTUBE_ID.fullmatch(str(entry.get("id"))):
                entries[entry["id"]] = {
                    "id": entry["id"],
                    **{key: str(entry.get(key) or "") for key in ("title", "user", "at")},
                }
    return lists, data.get("open") is not False


class SongRequests:
    """The waiting and the rejected videos."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._lists, self._open = _load(path)

    def is_open(self) -> bool:
        """Whether guests may search YouTube and ask for songs."""
        with self._lock:
            return self._open

    def set_open(self, is_open: bool) -> None:
        """A host switches the guests' search on or off."""
        with self._lock:
            self._open = is_open
            self._save()

    def status(self, youtube_id: str) -> str | None:
        """PENDING, REJECTED or None."""
        with self._lock:
            return next((name for name, found in self._lists.items() if youtube_id in found), None)

    def pending(self) -> list[dict]:
        """Waiting for a host, oldest first."""
        with self._lock:
            return list(self._lists[PENDING].values())

    def rejected(self) -> list[dict]:
        """Rejected videos, newest first."""
        with self._lock:
            return list(reversed(self._lists[REJECTED].values()))

    def count(self) -> int:
        """How many wait for a host."""
        with self._lock:
            return len(self._lists[PENDING])

    def add(self, youtube_id: str, title: str, user: str) -> bool:
        """Store a request. False when too many wait already."""
        with self._lock:
            if len(self._lists[PENDING]) >= MAX_PENDING:
                return False
            self._lists[PENDING][youtube_id] = {
                "id": youtube_id,
                "title": title.strip()[:MAX_TEXT] or youtube_url(youtube_id),
                "user": user.strip()[:MAX_TEXT] or "Pikaraoke",
                "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            self._save()
            return True

    def take(self, youtube_id: str) -> dict | None:
        """Remove a waiting request, because it is approved. None if it is gone."""
        with self._lock:
            entry = self._lists[PENDING].pop(youtube_id, None)
            if entry:
                self._save()
            return entry

    def reject(self, youtube_id: str) -> bool:
        """Turn a waiting request down and remember the video."""
        with self._lock:
            entry = self._lists[PENDING].pop(youtube_id, None)
            if entry is None:
                return False
            rejected = self._lists[REJECTED]
            rejected[youtube_id] = entry
            while len(rejected) > MAX_REJECTED:
                del rejected[next(iter(rejected))]
            self._save()
            return True

    def forget(self, youtube_id: str) -> bool:
        """Drop everything known about a video: it may be asked for again."""
        with self._lock:
            found = [entries.pop(youtube_id, None) for entries in self._lists.values()]
            if not any(found):
                return False
            self._save()
            return True

    def _save(self) -> None:
        data: dict = {name: list(entries.values()) for name, entries in self._lists.items()}
        data["open"] = self._open
        temporary = self._path.with_name(f".{self._path.name}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
            os.replace(temporary, self._path)
        except OSError as error:
            logging.error("Could not store the song requests: %s", error)
