"""The event of the evening from the BigCity Nights karaoke website (fork addition).

Hosts plan an evening on the website. The karaoke project's NUC sync writes the events
planned on this machine into the favorites file ("events": name and date), so the
session of the evening gets its name without internet and without anybody typing it.
"""

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from pikaraoke.lib.play_history_manager import (
    SESSION_NAME_MAX_LENGTH,
    STALE_SESSION_HOURS,
)


def event_tonight(path: Path, now: datetime | None = None) -> str | None:
    """The name of the event planned here for this evening, or None.

    An evening goes on after midnight, so its day starts a few hours late.
    """
    evening = ((now or datetime.now()) - timedelta(hours=STALE_SESSION_HOURS)).date()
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
                return name.strip()[:SESSION_NAME_MAX_LENGTH].strip()
        except ValueError:
            continue
    return None
