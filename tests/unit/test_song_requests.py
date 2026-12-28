"""Tests for the YouTube songs guests ask for (fork addition)."""

from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib.song_requests import (
    MAX_PENDING,
    PENDING,
    REJECTED,
    SongRequests,
    youtube_url,
)
from pikaraoke.lib.youtube_dl import SearchResult
from pikaraoke.routes.search import search_bp
from pikaraoke.routes.song_requests import song_requests_bp
from tests.conftest import make_route_app

A, B = "aaaaaaaaaaa", "bbbbbbbbbbb"


@pytest.fixture
def store(tmp_path):
    return SongRequests(tmp_path / "data" / "requests.json")


def test_a_rejected_video_is_remembered_after_a_restart(store, tmp_path):
    assert store.add(A, "Song A", "Kim")
    assert store.status(A) == PENDING
    assert store.reject(A) and not store.reject(A)
    again = SongRequests(tmp_path / "data" / "requests.json")
    assert again.status(A) == REJECTED
    assert [s["title"] for s in again.rejected()] == ["Song A"]
    assert again.forget(A) and not again.forget(A)
    assert again.status(A) is None


def test_take_only_once(store):
    store.add(A, "Song A", "Kim")
    assert store.take(A)["user"] == "Kim"
    assert store.take(A) is None
    assert store.count() == 0


def test_the_list_has_an_end(store):
    for i in range(MAX_PENDING):
        assert store.add(f"{i:011d}", "x", "Kim")
    assert not store.add(A, "x", "Kim")


@pytest.mark.parametrize("text", ["{", "[]", '{"pending": [5, {"id": "../x"}], "rejected": 7}'])
def test_broken_files_are_ignored(tmp_path, text):
    path = tmp_path / "requests.json"
    path.write_text(text)
    assert SongRequests(path).count() == 0


@pytest.fixture
def karaoke(store):
    k = MagicMock(song_requests=store)
    k.marks.blocked.return_value = frozenset()
    k.db.get_paths_by_youtube_ids.return_value = {}
    k.guests_may_search.side_effect = store.is_open
    return k


@pytest.fixture
def role():
    return {"host": False}


@pytest.fixture
def client(karaoke, role):
    app = make_route_app(search_bp, [])
    app.secret_key = "test"
    app.view_functions.pop("song_requests.song_requests")
    app.register_blueprint(song_requests_bp)
    app.jinja_env.globals["is_host"] = lambda: role["host"]
    patches = [
        patch(f"pikaraoke.routes.{module}.{name}", value)
        for module in ("search", "song_requests")
        for name, value in (
            ("get_karaoke_instance", lambda: karaoke),
            ("get_site_name", lambda: "PiKaraoke"),
            ("broadcast_event", MagicMock()),
            ("is_host", lambda: role["host"]),
        )
    ]
    for p in patches:
        p.start()
    yield app.test_client()
    for p in patches:
        p.stop()


def _ask(client, url=youtube_url(A), title="Song A"):
    data = {"song_url": url, "song_title": title, "song_added_by": "Kim", "queue": True}
    return client.post("/download", json=data).get_json()["status"]


def test_a_guest_only_asks(client, karaoke, store):
    assert _ask(client) == "pending"
    assert _ask(client) == "pending"
    assert store.count() == 1
    assert _ask(client, "https://example.com/x") == "invalid"
    karaoke.download_manager.queue_download.assert_not_called()


def test_guests_decide_nothing(client, store):
    store.add(A, "Song A", "Kim")
    for action in ("approve", "reject", "allow"):
        assert client.post(f"/requests/{A}/{action}").status_code == 403
    assert client.get("/requests").status_code == 302
    assert store.status(A) == PENDING


def test_a_host_approves(client, karaoke, role):
    _ask(client, "https://youtu.be/" + A + "?si=tracking")
    role["host"] = True
    assert b"Song A" in client.get("/requests").data
    client.post(f"/requests/{A}/approve")
    client.post(f"/requests/{A}/approve")
    karaoke.download_manager.queue_download.assert_called_once_with(
        youtube_url(A), True, "Kim", "Song A"
    )


def test_a_rejected_video_cannot_be_asked_for_until_allowed(client, role, store):
    _ask(client)
    role["host"] = True
    client.post(f"/requests/{A}/reject")
    role["host"] = False
    assert _ask(client) == "rejected"
    assert store.count() == 0
    role["host"] = True
    client.post(f"/requests/{A}/allow")
    role["host"] = False
    assert _ask(client) == "pending"


def test_a_host_downloads_directly_even_a_rejected_video(client, karaoke, role, store):
    store.add(A, "Song A", "Kim")
    store.reject(A)
    role["host"] = True
    assert _ask(client) == "ok"
    karaoke.download_manager.queue_download.assert_called_once()
    assert store.status(A) is None


@pytest.mark.parametrize("host", [True, False])
def test_a_video_marked_as_bad_is_not_downloaded_again(client, karaoke, role, store, host):
    role["host"] = host
    karaoke.marks.blocked.return_value = frozenset({A})
    assert _ask(client) == "blocked"
    assert store.count() == 0
    karaoke.download_manager.queue_download.assert_not_called()


def _results(client):
    results = [
        SearchResult(f"Song {i}", youtube_url(i), i, "Chan", "3:00") for i in (A, B, "ccccccccccc")
    ]
    with patch("pikaraoke.routes.search.get_search_results", return_value=results):
        body = client.get("/search?search_string=x").data.decode()
    return body[body.index('<ul id="search-results"') :], body


def test_the_search_page_of_a_guest(client, karaoke, store):
    store.add(A, "Song A", "Kim")
    store.reject(A)
    karaoke.marks.blocked.return_value = frozenset({B})
    rows, body = _results(client)
    assert rows.count("search_result_items_download") == 1
    assert "Ask the host" in rows and "Save for later" not in rows
    assert "Already rejected" in rows and "Marked as a bad version" in rows
    assert 'id="direct-download-url"' not in body


def test_the_search_page_of_a_host(client, role):
    role["host"] = True
    rows, body = _results(client)
    assert "Save for later" in rows and "Ask the host" not in rows
    assert 'id="direct-download-url"' in body


def test_a_host_switches_the_search_off_for_guests(client, role, store, tmp_path):
    role["host"] = True
    assert client.post("/requests/guests", data={"open": "0"}).status_code == 302
    assert not SongRequests(tmp_path / "data" / "requests.json").is_open()
    assert client.get("/search").status_code == 200

    role["host"] = False
    assert client.get("/search").status_code == 302
    assert client.get("/preview?url=x").status_code == 403
    body = {"song_url": youtube_url(A), "song_added_by": "Kim", "song_title": "Song A"}
    assert client.post("/download", json=body).get_json()["status"] == "closed"
    assert store.count() == 0
    assert client.post("/requests/guests", data={"open": "1"}).status_code == 403

    role["host"] = True
    client.post("/requests/guests", data={"open": "1"})
    role["host"] = False
    assert client.get("/search").status_code == 200
