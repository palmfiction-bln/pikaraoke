"""The event of the evening from the BigCity Nights karaoke website (fork addition).

Hosts plan an evening on the website. The karaoke project's NUC sync writes the events
planned on this machine into the favorites file ("events": name, date and settings), so
the session of the evening gets its name, and the machine its settings, without internet
and without anybody typing.
"""

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

from pikaraoke.lib.play_history_manager import (
    SESSION_NAME_MAX_LENGTH,
    STALE_SESSION_HOURS,
)

DEFAULT_FILE = Path.home() / ".local" / "share" / "karaoke-sync" / "event-settings.json"
CHECK_SECONDS = 20

# The website's switches, and the preference each one sets (True: the other way round).
_SWITCHES = {
    "fairQueue": ("enable_fair_queue", False),
    "moderation": ("moderation", False),
    "score": ("disable_score", True),
    "bgVideo": ("disable_bg_video", True),
    "bgMusic": ("disable_bg_music", True),
}


def settings_file() -> Path:
    """Where the settings already applied are kept; an environment variable can move it."""
    return Path(os.environ.get("PIKARAOKE_EVENT_SETTINGS_FILE") or DEFAULT_FILE)


def _day_of(now: datetime | None) -> date:
    # An evening goes on after midnight, so its day starts a few hours late.
    return ((now or datetime.now()) - timedelta(hours=STALE_SESSION_HOURS)).date()


def _planned_tonight(path: Path, now: datetime | None) -> dict | None:
    evening = _day_of(now)
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        logging.error("Could not read the events in %s: %s", path, error)
        return None
    events = data.get("events") if isinstance(data, dict) else None
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict):
            continue
        name, day = event.get("name"), event.get("date")
        if not isinstance(name, str) or not name.strip() or not isinstance(day, str):
            continue
        try:
            if date.fromisoformat(day) == evening:
                return event
        except ValueError:
            continue
    return None


def event_tonight(path: Path, now: datetime | None = None) -> str | None:
    """The name of the event planned here for this evening, or None."""
    event = _planned_tonight(path, now)
    return event["name"].strip()[:SESSION_NAME_MAX_LENGTH].strip() if event else None


def as_preference(key: str, value: object) -> tuple[str, bool | int | float] | None:
    """The preference one of the website's settings stands for, or None if it is odd."""
    if key in _SWITCHES and isinstance(value, bool):
        preference, inverted = _SWITCHES[key]
        return preference, value != inverted
    # type(), not isinstance: True is an int too.
    if key == "songsPerPerson" and type(value) is int and 0 <= value <= 99:
        return "limit_user_songs_by", value
    if key == "bgMusicVolume" and type(value) is int and 0 <= value <= 100:
        return "bg_music_volume", value / 100
    return None


class EventSettings:
    """Applies what a host planned on the website, once, when the evening has come.

    Whatever a host changes here afterwards stays. Only a setting changed on the website
    since then is applied again.
    """

    def __init__(
        self,
        path: Path,
        events: Callable[[], Path],
        set_preference: Callable[[str, bool | int | float], None],
        connect: Callable[[bool], None],
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        """`events` is the file of the NUC sync; `connect` switches guests to the
        internet (True) or the Wi-Fi (False)."""
        self._path = path
        self._events = events
        self._set_preference = set_preference
        self._connect = connect
        self._now = now

    def start(self) -> None:
        """Look regularly: the sync may bring the event while the machine runs."""
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                self.apply()
            except Exception:  # pylint: disable=broad-exception-caught
                logging.exception("The settings of the event could not be applied")
            time.sleep(CHECK_SECONDS)

    def apply(self) -> None:
        """Set what is new since the last look this evening."""
        now = self._now()
        event = _planned_tonight(self._events(), now)
        wanted = event.get("settings") if event else None
        if not isinstance(wanted, dict):
            return
        evening = _day_of(now).isoformat()
        done = self._load(evening)
        new = {key: value for key, value in wanted.items() if done.get(key) != value}
        if not new:
            return
        # Remembered first: rather once too few than against the host every 20 seconds.
        self._save(evening, {**done, **new})
        for key, value in new.items():
            preference = as_preference(key, value)
            if preference:
                self._set_preference(*preference)
            elif key == "connection" and value in ("INTERNET", "WIFI"):
                self._connect(value == "INTERNET")
        logging.info("Settings of the event applied: %s", ", ".join(sorted(new)))

    def _load(self, evening: str) -> dict:
        try:
            data = json.loads(self._path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("evening") != evening:
            return {}
        return data["settings"] if isinstance(data.get("settings"), dict) else {}

    def _save(self, evening: str, settings: dict) -> None:
        temporary = self._path.with_name(f".{self._path.name}.tmp")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps({"evening": evening, "settings": settings}), "utf-8")
        os.replace(temporary, self._path)
