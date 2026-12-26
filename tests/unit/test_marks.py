"""Tests for marking videos in the player control (fork addition)."""

import json
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from flask_babel import Babel

from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.marks import BAD, BETTER, MarkStore, video_id
from pikaraoke.lib.queue_manager import QueueManager
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.routes.controller import controller_bp

A = "Song A---aaaaaaaaaaa.mp4"
B = "Song B [bbbbbbbbbbb].mp4"
OWN = "My own recording.mp4"


@pytest.fixture
def store(tmp_path):
    return MarkStore(tmp_path / "marks", tmp_path / "blocked.json")


def test_video_id():
    assert video_id("/songs/" + A) == "aaaaaaaaaaa"
    assert video_id("/songs/" + B) == "bbbbbbbbbbb"
    assert video_id("/songs/" + OWN) is None


def test_a_mark_is_a_file_for_the_sync(store, tmp_path):
    assert store.mark("/songs/" + A, BETTER)
    (path,) = (tmp_path / "marks").iterdir()
    data = json.loads(path.read_text())
    assert (data["youtubeId"], data["verdict"]) == ("aaaaaaaaaaa", "BETTER")
    assert data["at"].endswith("Z")
    assert store.blocked() == frozenset()
    assert not store.mark("/songs/" + OWN, BAD)


def test_bad_is_blocked_at_once_and_stays_after_the_sync(store, tmp_path):
    assert store.mark("/songs/" + A, BAD)
    assert store.is_blocked("/elsewhere/" + A)
    assert not store.is_blocked("/songs/" + OWN)
    (tmp_path / "blocked.json").write_text('{"blocked": ["aaaaaaaaaaa", "../odd", 5]}')
    for path in (tmp_path / "marks").iterdir():
        path.unlink()
    assert store.blocked() == {"aaaaaaaaaaa"}
    (tmp_path / "blocked.json").write_text('{"blocked": []}')
    assert store.blocked() == frozenset()


def test_broken_files_block_nothing(store, tmp_path):
    (tmp_path / "marks").mkdir()
    (tmp_path / "marks" / "x.json").write_text("{")
    (tmp_path / "blocked.json").write_text("[]")
    assert store.blocked() == frozenset()


def test_blocked_songs_leave_the_library_and_come_back(store, tmp_path):
    songs = tmp_path / "songs"
    songs.mkdir()
    paths = [str(songs / name) for name in (A, B, OWN)]
    manager = SongManager(str(songs), db=MagicMock(), events=EventSystem(), marks=store)
    manager.songs.update(paths)
    assert len(manager.songs) == 3
    store.mark(paths[0], BAD)
    assert paths[0] not in manager.songs
    assert len(manager.songs) == 2
    assert manager.search("song") == [paths[1]]
    manager.songs.update(paths)  # a new scan does not bring it back
    assert list(manager.songs) == [paths[2], paths[1]]
    for path in (tmp_path / "marks").iterdir():
        path.unlink()
    (tmp_path / "blocked.json").write_text('{"blocked": []}')
    assert paths[0] in manager.songs


def test_a_blocked_song_cannot_be_queued(store):
    preferences = MagicMock()
    preferences.get_or_default.return_value = 0
    queue = QueueManager(preferences, EventSystem(), is_blocked=store.is_blocked)
    store.mark("/songs/" + A, BAD)
    with patch("pikaraoke.lib.queue_manager._", lambda text: text):
        assert queue.enqueue("/songs/" + A, "Kim")[0] is False
        assert queue.enqueue("/songs/" + B, "Kim")[0] is True


@pytest.fixture
def karaoke(store):
    k = MagicMock(marks=store)
    k.playback_controller.now_playing = "Song A"
    k.playback_controller.now_playing_filename = "/songs/" + A
    k.queue_manager.is_song_in_queue.return_value = True
    return k


@pytest.fixture
def post(karaoke):
    app = Flask(__name__)
    Babel(app)
    app.register_blueprint(controller_bp)
    module = "pikaraoke.routes.controller."
    with (
        patch(module + "get_karaoke_instance", lambda: karaoke),
        patch(module + "broadcast_event"),
        patch(module + "is_host", lambda: True),
    ):
        yield lambda path, song: app.test_client().post(path, data={"song": song})


def test_bad_skips_and_blocks(post, karaoke, store):
    assert post("/mark/bad", "Song A").status_code == 200
    assert store.blocked() == {"aaaaaaaaaaa"}
    karaoke.playback_controller.skip.assert_called_once()
    karaoke.queue_manager.queue_edit.assert_called_once_with("/songs/" + A, "delete")


def test_better_keeps_playing(post, karaoke, store):
    assert post("/mark/better", "Song A").status_code == 200
    assert store.blocked() == frozenset()
    karaoke.playback_controller.skip.assert_not_called()


def test_another_song_by_now_is_left_alone(post, karaoke, store):
    assert post("/mark/bad", "Song Z").status_code == 409
    karaoke.playback_controller.now_playing_filename = "/songs/" + OWN
    assert post("/mark/bad", "Song A").status_code == 409
    assert store.blocked() == frozenset()
    karaoke.playback_controller.skip.assert_not_called()
