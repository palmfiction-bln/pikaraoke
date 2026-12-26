"""Tests for the favorites lists hosts can open and draw from (fork addition)."""

import json
import re
from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.favorites import (
    FavoritesStore,
    GuestLists,
    WrongCodeLimit,
    code_hash,
)
from pikaraoke.lib.queue_manager import QueueManager
from pikaraoke.routes.favorites import favorites_bp
from pikaraoke.routes.queue import queue_bp
from tests.conftest import make_route_app

FILES = [f"Song {c}---{c * 11}.mp4" for c in "abcd"]
GUEST_CODE = "87654321"


def _entry(code, name, files, **more):
    songs = [{"title": f, "artist": "Band", "file": f} for f in files]
    return {"code": code, "name": name, "songs": songs, **more}


@pytest.fixture
def karaoke():
    preferences = MagicMock()
    preferences.get_or_default.side_effect = lambda key: 0
    k = MagicMock()
    k.song_manager.songs = ["/songs/" + f for f in FILES]
    k.queue_manager = QueueManager(preferences, EventSystem())
    k.playback_controller.now_playing_filename = None
    k.play_history.get_current_session.return_value = {"uuid": "s"}
    k.play_history.get_top_songs.return_value = []
    return k


@pytest.fixture
def role():
    return {"host": True}


@pytest.fixture
def client(tmp_path, karaoke, role):
    path = tmp_path / "favorites.json"
    lists = [
        _entry(code_hash("12345678"), "Zoe", FILES),
        _entry("f" * 64, "Anna", FILES[:1], guest=False),
        _entry(code_hash(GUEST_CODE), "Birthday", FILES[1:2], guest=True),
        _entry("e" * 64, "Empty", []),
    ]
    path.write_text(json.dumps({"lists": lists}))
    app = make_route_app(favorites_bp, [("/now_playing", "now_playing.now_playing")])
    app.view_functions.pop("queue.queue")
    app.view_functions.pop("queue.enqueue_form")
    app.register_blueprint(queue_bp)
    app.secret_key = "test"
    app.config["FAVORITES_STORE"] = FavoritesStore(path)
    app.config["FAVORITES_LIMIT"] = WrongCodeLimit(per_client=2, overall=10)
    app.config["GUEST_LISTS"] = GuestLists(tmp_path / "guests.json")
    app.jinja_env.globals["is_host"] = lambda: role["host"]
    patches = [
        patch(f"pikaraoke.routes.{module}.{name}", value)
        for module in ("favorites", "queue")
        for name, value in (
            ("get_karaoke_instance", lambda: karaoke),
            ("get_site_name", lambda: "PiKaraoke"),
            ("broadcast_event", MagicMock()),
            ("is_admin", lambda: False),
            ("is_host", lambda: role["host"]),
        )
    ]
    for p in patches:
        p.start()
    yield app.test_client()
    for p in patches:
        p.stop()


def _choices(client):
    body = client.get("/queue").get_data(as_text=True)
    return {
        name: list_id
        for list_id, name in re.findall(r'<option value="(\w+)">Favorites: ([^<]+)<', body)
    }


def _draw(client, list_id, amount):
    return client.post(f"/queue/addrandom/{amount}", data={"list": list_id}).get_json()


def test_members_appear_by_name_guests_after_their_code(client):
    assert list(_choices(client)) == ["Anna", "Zoe"]
    client.post("/favorites/guests", data={"code": GUEST_CODE})
    assert list(_choices(client)) == ["Anna", "Birthday", "Zoe"]


def test_the_page_never_shows_the_hash_of_a_code(client):
    body = client.get("/queue").data + client.get("/favorites").data
    assert code_hash("12345678").encode() not in body


def test_a_guest_list_stays_until_it_is_removed(client, tmp_path):
    client.post("/favorites/guests", data={"code": GUEST_CODE})
    assert code_hash(GUEST_CODE) in GuestLists(tmp_path / "guests.json")
    client.post(f"/favorites/list/{_choices(client)['Birthday']}/remove")
    assert "Birthday" not in _choices(client)


def test_draws_under_the_name_of_the_list(client, karaoke):
    answer = _draw(client, _choices(client)["Zoe"], 3)
    assert answer["added"] == 3
    queue = karaoke.queue_manager.queue
    assert len({item["file"] for item in queue}) == 3
    assert {item["user"] for item in queue} == {"Zoe"}


def test_leaves_out_what_was_sung_plays_or_waits(client, karaoke):
    karaoke.play_history.get_top_songs.return_value = [{"youtube_id": "a" * 11}]
    karaoke.playback_controller.now_playing_filename = "/songs/" + FILES[1]
    karaoke.queue_manager.enqueue("/songs/" + FILES[2], "Kim")
    answer = _draw(client, _choices(client)["Zoe"], 3)
    assert answer["added"] == 1
    assert karaoke.queue_manager.queue[-1]["file"] == "/songs/" + FILES[3]


def test_guests_see_and_draw_nothing(client, karaoke, role):
    zoe = _choices(client)["Zoe"]
    role["host"] = False
    assert "Zoe" not in client.get("/favorites").get_data(as_text=True)
    assert client.get(f"/favorites/list/{zoe}").status_code == 302
    assert client.post("/favorites/guests", data={"code": GUEST_CODE}).status_code == 403
    assert client.post(f"/favorites/list/{zoe}/remove").status_code == 403
    client.post("/queue/addrandom/2", data={"list": zoe})
    form = {"file": FILES[0], "list": zoe}
    assert client.post("/favorites/enqueue", data=form).status_code == 403
    assert karaoke.queue_manager.queue == []


def test_a_host_queues_one_song_of_a_list(client, karaoke):
    zoe = _choices(client)["Zoe"]
    assert FILES[0] in client.get(f"/favorites/list/{zoe}").get_data(as_text=True)
    client.post("/favorites/enqueue", data={"file": FILES[0], "list": zoe})
    assert karaoke.queue_manager.queue[0]["user"] == "Zoe"


def test_wrong_codes_are_limited_for_hosts_too(client):
    for _ in range(2):
        client.post("/favorites/guests", data={"code": "00000000"})
    client.post("/favorites/guests", data={"code": GUEST_CODE})
    assert "Birthday" not in _choices(client)
