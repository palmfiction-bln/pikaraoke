"""The session of the evening is named after the event planned on the website."""

import json
from datetime import datetime

import pytest

from pikaraoke.lib.evening_event import event_tonight
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.play_history_manager import STALE_SESSION_HOURS, PlayHistoryManager


@pytest.fixture
def write_events(tmp_path):
    path = tmp_path / "favorites.json"

    def _write(events):
        path.write_text(json.dumps({"lists": [], "events": events}), "utf-8")
        return path

    return _write


@pytest.fixture
def db(tmp_path):
    database = KaraokeDatabase(str(tmp_path / "test.db"))
    yield database
    database.close()


@pytest.fixture
def tonight():
    """The event of the evening; a test changes it like the sync would."""
    return {"name": "Geburtstag bei Anna"}


@pytest.fixture
def history(db, tonight):
    return PlayHistoryManager(db, EventSystem(), get_event_name=lambda: tonight["name"])


def sing(history):
    history.record_play(None, "abc", "Anna", "Song")


def age(db, uuid, hours=STALE_SESSION_HOURS + 1):
    db.execute(
        "UPDATE sessions SET started_at = datetime('now', ?) WHERE uuid = ?",
        (f"-{hours} hours", uuid),
    )
    db.execute(
        "UPDATE plays SET played_at = datetime('now', ?) "
        "WHERE session_id = (SELECT id FROM sessions WHERE uuid = ?)",
        (f"-{hours} hours", uuid),
    )


class TestEventTonight:
    def test_picks_the_event_of_the_day(self, write_events):
        path = write_events(
            [{"name": "Freitag", "date": "2027-01-01"}, {"name": "Samstag", "date": "2027-01-02"}]
        )
        assert event_tonight(path, datetime(2027, 1, 2, 20)) == "Samstag"
        assert event_tonight(path, datetime(2027, 1, 3, 20)) is None

    def test_the_evening_goes_on_after_midnight(self, write_events):
        path = write_events([{"name": "Freitag", "date": "2027-01-01"}])
        assert event_tonight(path, datetime(2027, 1, 2, 3)) == "Freitag"
        assert event_tonight(path, datetime(2027, 1, 2, 7)) is None

    def test_a_long_name_fits_the_session(self, write_events):
        path = write_events([{"name": "x" * 80, "date": "2027-01-01"}])
        assert event_tonight(path, datetime(2027, 1, 1, 20)) == "x" * 60

    @pytest.mark.parametrize(
        "events",
        [None, "x", [None], [{"name": 1, "date": "2027-01-01"}], [{"name": "A", "date": "soon"}]],
    )
    def test_odd_data_is_no_event(self, write_events, events):
        assert event_tonight(write_events(events), datetime(2027, 1, 1, 20)) is None

    def test_no_file_or_a_broken_one(self, tmp_path):
        path = tmp_path / "favorites.json"
        assert event_tonight(path) is None
        path.write_text("{", "utf-8")
        assert event_tonight(path) is None


class TestSessionName:
    def test_the_first_song_starts_the_session_of_the_event(self, history):
        sing(history)
        assert history.get_current_session_name() == "Geburtstag bei Anna"

    def test_without_an_event_it_stays_unnamed(self, history, tonight):
        tonight["name"] = None
        sing(history)
        assert history.has_active_session()
        assert history.get_current_session_name() is None

    def test_an_unnamed_session_gets_the_name_later(self, history, tonight):
        tonight["name"] = None
        sing(history)
        tonight["name"] = "Geburtstag bei Anna"
        sing(history)
        assert history.count_sessions() == 1
        assert history.get_current_session_name() == "Geburtstag bei Anna"

    def test_a_name_given_by_the_host_stays(self, history):
        history.start_session("Mein Abend")
        sing(history)
        assert history.get_current_session_name() == "Mein Abend"
        assert history.count_sessions() == 1

    @pytest.mark.parametrize("by_hand", [False, True])
    def test_the_next_evening_does_not_land_in_the_event(self, history, db, tonight, by_hand):
        if by_hand:
            history.start_session("Geburtstag bei Anna")
        sing(history)
        first = history.get_current_session()["uuid"]
        age(db, first)
        tonight["name"] = None
        sing(history)
        assert history.get_current_session()["uuid"] != first
        assert history.get_current_session_name() is None

    def test_a_session_named_by_the_host_still_never_ends_by_itself(self, history, db):
        history.start_session("Mein Abend")
        sing(history)
        mine = history.get_current_session()["uuid"]
        age(db, mine)
        sing(history)
        assert history.get_current_session()["uuid"] == mine

    def test_a_renamed_event_session_still_ends(self, history, db):
        sing(history)
        first = history.get_current_session()["uuid"]
        history.rename_session(first, "Annas 40.")
        age(db, first)
        sing(history)
        assert history.get_current_session()["uuid"] != first

    def test_reopened_the_same_night_it_still_ends_by_itself(self, history, db):
        sing(history)
        first = history.get_current_session()["uuid"]
        history.end_session()
        history.activate_session(first)
        age(db, first)
        sing(history)
        assert history.get_current_session()["uuid"] != first

    def test_reopened_days_later_it_stays_open(self, history, db):
        sing(history)
        first = history.get_current_session()["uuid"]
        history.end_session()
        age(db, first)
        history.activate_session(first)
        sing(history)
        assert history.get_current_session()["uuid"] == first
