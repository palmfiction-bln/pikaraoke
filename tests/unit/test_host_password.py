"""Tests for the host password (fork addition): what it opens and what stays shut."""

from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from flask_babel import Babel

from pikaraoke.lib.admin_auth import AdminAuth
from pikaraoke.lib.current_app import area, areas
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.routes.admin import admin_bp
from pikaraoke.routes.controller import controller_bp
from pikaraoke.routes.evening import evening_bp
from pikaraoke.routes.files import files_bp
from pikaraoke.routes.preferences import HOST_PREFERENCES, preferences_bp
from pikaraoke.routes.queue import queue_bp
from pikaraoke.routes.sessions_api import sessions_api_bp

MODULES = ["admin", "controller", "evening", "files", "preferences", "queue", "sessions_api"]


@pytest.fixture
def auth(tmp_path):
    store = AdminAuth(PreferenceManager(str(tmp_path / "config.ini")))
    store.set_password("boss")
    store.set_host_password("host")
    return store


@pytest.fixture
def app(auth):
    test_app = Flask(__name__)
    test_app.secret_key = auth.secret_key
    test_app.config["ADMIN_AUTH"] = auth
    Babel(test_app)
    for blueprint in (
        admin_bp,
        controller_bp,
        evening_bp,
        files_bp,
        preferences_bp,
        queue_bp,
        sessions_api_bp,
    ):
        test_app.register_blueprint(blueprint)
    test_app.add_url_rule("/info", "info.info", lambda: "")
    test_app.add_url_rule("/", "home.home", lambda: "")
    return test_app


@pytest.fixture
def karaoke():
    k = MagicMock()
    k.play_history.get_singers.return_value = []
    k.queue_manager.reorder.return_value = True
    k.internet_party.party_id = "p1"
    patches = [
        patch(f"pikaraoke.routes.{name}.{attribute}", value)
        for name in MODULES
        for attribute, value in (
            ("get_karaoke_instance", lambda: k),
            ("broadcast_event", MagicMock()),
        )
        if hasattr(__import__(f"pikaraoke.routes.{name}", fromlist=["x"]), attribute)
    ]
    patches += [
        patch("pikaraoke.lib.current_app.get_karaoke_instance", lambda: k),
        patch("pikaraoke.routes.evening.time.sleep"),
    ]
    for p in patches:
        p.start()
    yield k
    for p in patches:
        p.stop()


def _login(client, password):
    client.post("/auth", data={"admin_password": password, "next": "/info"})
    return client


CONTROLS = [
    "/skip",
    "/start_next",
    "/pause",
    "/restart",
    "/vol_up",
    "/vol_down",
    "/volume/0.5",
    "/transpose/1",
]
MARKS = ["/mark/bad", "/mark/better"]


@pytest.mark.parametrize("path", CONTROLS + MARKS)
def test_guests_cannot_reach_the_player_controls(client, karaoke, path):
    assert client.post(path).status_code == 403


@pytest.mark.parametrize("path", CONTROLS)
@pytest.mark.parametrize("password", ["host", "boss"])
def test_host_and_admin_can(client, karaoke, path, password):
    assert _login(client, password).post(path).status_code == 302


def test_everyone_can_while_no_admin_password_is_set(client, karaoke, auth):
    auth.set_password("")
    assert client.post("/skip").status_code == 302


def test_host_edits_the_queue(client, karaoke):
    data = {"old_index": 0, "new_index": 1}
    assert client.post("/queue/reorder", data=data).status_code == 403
    assert _login(client, "host").post("/queue/reorder", data=data).status_code == 200


def test_host_reads_singers_but_deletes_no_history(client, karaoke):
    _login(client, "host")
    assert client.get("/api/history/singers").status_code == 200
    assert client.delete("/api/history/plays/1").status_code == 403
    assert client.delete("/api/history/sessions/abc").status_code == 403
    assert client.delete("/api/history?scope=all").status_code == 403


def test_host_cannot_touch_the_settings(client, karaoke, auth):
    _login(client, "host")
    with patch("pikaraoke.routes.admin.threading.Thread") as thread:
        for path in ("/quit", "/update_ytdl"):
            client.post(path)
    thread.assert_not_called()
    client.post("/change_preferences", data={"pref": "volume", "val": "1"})
    karaoke.preferences.set.assert_not_called()
    client.post("/files/delete?song=/songs/x.mp4")
    karaoke.song_manager.delete.assert_not_called()
    client.post("/admin_password", data={"admin_password": "mine"})
    client.post("/host_password", data={"host_password": "mine"})
    assert auth.verify("boss") and auth.verify_host("host")


def test_a_new_host_password_logs_hosts_out(client, karaoke):
    _login(client, "host")
    admin = _login(client.application.test_client(), "boss")
    admin.post("/host_password", data={"host_password": "other"})
    assert client.post("/skip").status_code == 403


def test_clearing_it_shuts_hosts_out(client, karaoke, auth):
    _login(client, "host")
    auth.set_host_password("")
    assert not auth.is_host_password_set()
    assert client.post("/skip").status_code == 403
    assert not auth.verify_host("")


def test_it_must_differ_from_the_admin_password(client, karaoke, auth):
    _login(client, "boss").post("/host_password", data={"host_password": "boss"})
    assert auth.verify_host("host")


def test_host_login_drops_an_admin_session_and_logout_ends_it(client, karaoke, auth):
    _login(client, "boss")
    _login(client, "host")
    client.post("/admin_password", data={"admin_password": "mine"})
    assert auth.verify("boss")
    client.post("/logout")
    assert client.post("/skip").status_code == 403


def _set(client, pref):
    return client.post("/change_preferences", data={"pref": pref, "val": "1"})


def test_a_host_runs_the_evening_without_the_admin(client, karaoke):
    karaoke.preferences.set.return_value = (True, "ok")
    with patch("pikaraoke.routes.admin.threading.Thread") as thread:
        for path in ("/shutdown", "/reboot"):
            client.post(path)
        thread.assert_not_called()
        _set(client, "limit_user_songs_by")
        karaoke.preferences.set.assert_not_called()

        _login(client, "host")
        for path in ("/shutdown", "/reboot"):
            client.post(path)
        assert thread.call_count == 2
    assert client.post("/sync_library").status_code == 200
    for pref in HOST_PREFERENCES:
        _set(client, pref)
    assert karaoke.preferences.set.call_count == len(HOST_PREFERENCES)


def test_an_admin_is_treated_like_the_chosen_area(client, karaoke):
    _login(client, "boss")
    assert client.post("/area/guest").status_code == 302
    assert client.post("/skip").status_code == 403
    client.post("/area/host")
    assert client.post("/skip").status_code == 302
    _set(client, "volume")
    karaoke.preferences.set.assert_not_called()
    karaoke.preferences.set.return_value = (True, "ok")
    client.post("/area/admin")
    _set(client, "volume")
    karaoke.preferences.set.assert_called_once()


def test_nobody_chooses_an_area_above_the_own(client, karaoke):
    assert client.post("/area/host").status_code == 403
    _login(client, "host")
    assert client.post("/area/admin").status_code == 403
    assert client.post("/area/nonsense").status_code == 403


def test_logging_in_again_leaves_the_guest_area(client, karaoke):
    _login(client, "host")
    client.post("/area/guest")
    _login(client, "host")
    assert client.post("/skip").status_code == 302


def test_without_a_password_phones_start_as_guests(client, karaoke, auth):
    auth.set_password("")
    with client.application.test_request_context():
        assert (area(), areas()) == ("guest", ("guest", "host", "admin"))


CODE = "c" * 43


def test_a_host_comes_from_the_website(client, karaoke, auth):
    # The website's answer with the code arrives a moment later.
    karaoke.internet_party.use_login.side_effect = [False, False, True]
    assert client.get(f"/host-login/{CODE}").status_code == 302
    assert client.post("/skip").status_code == 302
    # Loading the page again needs no new code.
    client.get(f"/host-login/{CODE}")
    assert karaoke.internet_party.use_login.call_count == 3
    client.post("/change_preferences", data={"pref": "volume", "val": "1"})
    karaoke.preferences.set.assert_not_called()
    # Another evening, or another host password: over.
    karaoke.internet_party.party_id = "p2"
    assert client.post("/skip").status_code == 403
    karaoke.internet_party.party_id = "p1"
    assert client.post("/skip").status_code == 302
    auth.set_host_password("other")
    assert client.post("/skip").status_code == 403


@pytest.mark.parametrize("code", [CODE, "short"])
def test_a_wrong_code_opens_nothing(client, karaoke, code):
    karaoke.internet_party.use_login.return_value = False
    assert client.get(f"/host-login/{code}").status_code == 302
    assert client.post("/skip").status_code == 403


def test_logging_out_ends_it_too(client, karaoke):
    client.get(f"/host-login/{CODE}")
    client.post("/logout")
    assert client.post("/skip").status_code == 403
