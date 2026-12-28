"""Tests for guests over the internet (fork addition)."""

import hashlib
from datetime import datetime
from functools import partial
from unittest.mock import MagicMock, patch

import pytest
import requests

from pikaraoke.karaoke import Karaoke
from pikaraoke.lib.internet_party import (
    IDLE_SECONDS,
    LOGIN_SECONDS,
    OFFLINE_SECONDS,
    InternetParty,
    website,
)
from pikaraoke.lib.queue_manager import real_singer
from pikaraoke.lib.song_requests import SongRequests
from pikaraoke.lib.youtube_dl import SearchResult
from pikaraoke.routes.evening import evening_bp
from tests.conftest import make_route_app

PATH = "/party/party-" + "x" * 22
WISH = {"id": "w1", "singer": "Anna", "file": "Song---aaaaaaaaaaa.mp4"}


class Site:
    """The website: remembers the calls and gives the prepared answers."""

    def __init__(self):
        self.calls = []
        self.wishes = []
        self.more = {}
        self.status = 200
        self.down = False

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.down:
            raise requests.ConnectionError("no route")
        answer = {"path": PATH, "guests": 2, "wishes": self.wishes, **self.more}
        return MagicMock(status_code=self.status, json=lambda: answer)

    @property
    def last(self):
        return self.calls[-1][1]["json"]


class Evening:
    """A party with a clock of its own."""

    def __init__(self, path):
        self.path = path
        self.site = Site()
        self.enqueue = MagicMock(return_value=None)
        self.changed = MagicMock()
        self.now = datetime(2027, 1, 1, 21)
        self.seconds = 0.0
        self.search = MagicMock(return_value=[{"video": "a" * 11}])
        self.ask = MagicMock(return_value="ASKED")
        self.may_search = True
        self.later = []
        self.name = None
        self.queue = {"playing": None, "songs": []}
        self.party = self.restart()

    def restart(self):
        self.party = InternetParty(
            self.path,
            get_queue=lambda: self.queue,
            enqueue=self.enqueue,
            changed=self.changed,
            get_website=lambda: ("https://site.example", "key"),
            post=self.site.post,
            now=lambda: self.now,
            clock=lambda: self.seconds,
            search=self.search,
            ask=self.ask,
            may_search=lambda: self.may_search,
            spawn=self.later.append,
            get_name=lambda: self.name,
            get_control=lambda: "http://192.168.0.78:5555",
        )
        return self.party


@pytest.fixture
def evening(tmp_path):
    return Evening(tmp_path / "data" / "party.json")


def test_nothing_is_sent_until_a_host_switches(evening):
    evening.party.poll()
    assert evening.site.calls == []
    assert evening.party.url is None and evening.party.status == "off"


def test_open_shows_the_address_once_the_website_answers(evening):
    evening.name = " New Year "
    evening.party.open("de_DE")
    assert evening.party.url is None and evening.party.status == "connecting"
    evening.party.poll()
    url, call = evening.site.calls[0]
    assert url == "https://site.example/api/agent/v1/party"
    assert call["headers"]["Authorization"] == "Bearer key"
    assert call["allow_redirects"] is False
    assert call["json"]["party"]["name"] == "New Year"
    assert len(call["json"]["party"]["secret"]) == 22
    assert evening.party.url == "https://site.example" + PATH
    assert (evening.party.status, evening.party.guests) == ("online", 2)
    evening.changed.assert_called_once()
    assert evening.path.stat().st_mode & 0o077 == 0


def test_a_wish_is_queued_once_and_answered(evening):
    evening.party.open("en")
    evening.site.wishes = [WISH, {"id": 5}, "x"]
    evening.party.poll()
    evening.enqueue.assert_called_once_with("Anna", WISH["file"])
    # The answer gets lost, and the website asks again.
    evening.site.down = True
    evening.party.poll()
    evening.site.down = False
    evening.party.poll()
    result = [{"id": "w1", "queued": True, "reason": None}]
    assert evening.site.last["results"] == result
    evening.site.wishes = []
    evening.party.poll()
    assert evening.site.last["results"] == result
    evening.party.poll()
    assert evening.site.last["results"] == []
    evening.enqueue.assert_called_once()


def test_a_refusal_goes_back(evening):
    evening.enqueue.return_value = "LIMIT"
    evening.party.open("en")
    evening.site.wishes = [WISH]
    evening.party.poll()
    evening.party.poll()
    assert evening.site.last["results"] == [{"id": "w1", "queued": False, "reason": "LIMIT"}]


def test_a_search_runs_once_beside_the_queue(evening):
    evening.party.open("en")
    evening.site.more = {"searches": [{"id": "s1", "query": "abba"}, {"id": 5}]}
    evening.party.poll()
    evening.party.poll()
    assert evening.site.last["maySearch"] is True and evening.site.last["found"] == []
    assert len(evening.later) == 1
    evening.later.pop()()
    evening.search.assert_called_once_with("abba")
    evening.site.more = {}
    evening.party.poll()
    assert evening.site.last["found"] == [{"id": "s1", "videos": [{"video": "a" * 11}]}]
    evening.party.poll()
    assert evening.site.last["found"] == []


@pytest.mark.parametrize("allowed", [True, False])
def test_a_search_that_fails_or_is_switched_off(evening, allowed):
    evening.party.open("en")
    evening.site.more = {"searches": [{"id": "s1", "query": "abba"}]}
    evening.party.poll()
    evening.search.side_effect = OSError
    evening.may_search = allowed
    evening.later.pop()()
    assert evening.search.called == allowed
    evening.party.poll()
    assert evening.site.last["found"] == [{"id": "s1", "videos": None}]


def test_a_video_waits_for_the_host(evening):
    evening.party.open("en")
    request = {"id": "r1", "singer": "Anna", "video": "a" * 11, "title": "Song"}
    evening.site.more = {"requests": [request]}
    evening.party.poll()
    evening.party.poll()
    evening.ask.assert_called_once_with("Anna", "a" * 11, "Song")
    assert evening.site.last["results"] == [{"id": "r1", "queued": False, "reason": "ASKED"}]


def test_without_internet_the_wifi_address_comes_back(evening):
    evening.party.open("en")
    evening.party.poll()
    evening.site.down = True
    evening.seconds = OFFLINE_SECONDS - 1
    evening.party.poll()
    assert evening.party.url
    evening.seconds = OFFLINE_SECONDS
    evening.party.poll()
    assert evening.party.url is None and evening.party.status == "offline"
    evening.site.down = False
    evening.party.poll()
    assert evening.party.url and evening.party.status == "online"


@pytest.mark.parametrize("status, expected", [(403, "refused"), (302, "refused"), (502, "offline")])
def test_a_refusing_website(evening, status, expected):
    evening.site.status = status
    evening.party.open("en")
    evening.seconds = OFFLINE_SECONDS
    evening.party.poll()
    assert evening.party.url is None and evening.party.status == expected


def test_closing_is_told_until_it_arrives(evening):
    evening.party.open("en")
    evening.party.poll()
    evening.party.close()
    assert evening.party.url is None and evening.party.status == "off"
    evening.site.down = True
    evening.party.poll()
    evening.site.down = False
    evening.site.wishes = [WISH]
    evening.party.poll()
    assert evening.site.last["party"]["open"] is False
    evening.enqueue.assert_not_called()
    calls = len(evening.site.calls)
    evening.party.poll()
    assert len(evening.site.calls) == calls


def test_same_party_all_evening_and_a_new_one_the_next(evening):
    evening.party.open("en")
    evening.party.poll()
    first = evening.site.last["party"]
    evening.party.close()
    evening.now = datetime(2027, 1, 2, 3)
    evening.restart().open("en")
    evening.party.poll()
    assert evening.site.last["party"] == first
    evening.party.new_code()
    assert evening.party.url is None
    evening.party.poll()
    assert evening.site.last["party"]["id"] == first["id"]
    assert evening.site.last["party"]["secret"] != first["secret"]


def test_internet_stays_on_with_a_new_code_every_evening(evening):
    evening.party.open("en")
    evening.party.poll()
    first = evening.site.last["party"]
    evening.now = datetime(2027, 1, 5, 20)
    evening.restart().poll()
    second = evening.site.last["party"]
    assert second["open"] is True and evening.party.url
    assert second["id"] != first["id"] and second["secret"] != first["secret"]
    # Switched back, it stays in the Wi-Fi.
    evening.party.close()
    evening.party.poll()
    evening.now = datetime(2027, 1, 6, 20)
    evening.restart().poll()
    assert evening.party.url is None and not evening.party.is_open()


def test_nobody_loses_the_code_while_they_sing(evening):
    evening.party.open("en")
    evening.queue = {"playing": {"title": "x"}, "songs": []}
    evening.party.poll()
    first = evening.site.last["party"]["id"]
    evening.now = datetime(2027, 1, 2, 6, 5)
    evening.queue = {"playing": None, "songs": []}
    evening.seconds = IDLE_SECONDS - 1
    evening.party.poll()
    assert evening.site.last["party"]["id"] == first
    evening.seconds = IDLE_SECONDS
    evening.party.poll()
    assert evening.site.last["party"]["id"] != first


def test_the_name_follows_the_evening(evening):
    evening.party.open("en")
    evening.party.poll()
    before = evening.site.last["party"]
    assert before["name"] == "Karaoke evening"
    evening.name = "Silvester"
    evening.party.poll()
    assert evening.site.last["party"] == {**before, "name": "Silvester"}
    evening.name = None
    evening.party.poll()
    assert evening.site.last["party"]["name"] == "Silvester"


@pytest.mark.parametrize("text", ["{", "[]", '{"id": 5}'])
def test_a_broken_file_is_ignored(evening, text):
    evening.path.parent.mkdir()
    evening.path.write_text(text)
    assert not evening.restart().is_open()


def test_the_key_comes_from_the_sync_config(tmp_path):
    config = tmp_path / "config"
    assert website(config) is None
    (tmp_path / "token").write_text("secret\n")
    assert website(config) is None
    config.write_text('# x\nAPI_URL="https://a.example/"\nSONGS_DIR=~/songs\n')
    assert website(config) == ("https://a.example", "secret")


def test_a_guest_cannot_take_a_name_without_limits():
    assert real_singer("Anna") == "Anna"
    assert real_singer("PiKaraoke") == "PiKaraoke (Internet)"


def test_wishes_follow_the_rules_of_the_queue():
    k = MagicMock()
    k.song_manager.songs = ["/songs/" + WISH["file"]]
    k.queue_manager.refusal.return_value = None
    k.queue_manager.enqueue.return_value = [True, "ok"]
    k._enqueue_for_guest = partial(Karaoke._enqueue_for_guest, k)
    assert Karaoke.enqueue_wish(k, "Anna", "other.mp4") == "MISSING"
    assert Karaoke.enqueue_wish(k, "Anna", WISH["file"]) is None
    k.queue_manager.enqueue.assert_called_once_with("/songs/" + WISH["file"], "Anna")
    k.queue_manager.refusal.return_value = "DUPLICATE"
    assert Karaoke.enqueue_wish(k, "Anna", WISH["file"]) == "DUPLICATE"


def test_what_happens_to_a_video_from_youtube(tmp_path):
    new, bad, here = "a" * 11, "b" * 11, "c" * 11
    store = SongRequests(tmp_path / "requests.json")
    k = MagicMock(song_requests=store)
    k.marks.blocked.return_value = {bad}
    k.db.get_paths_by_youtube_ids.side_effect = lambda ids: {here: "/x"} if ids == [here] else {}
    k._enqueue_for_guest.return_value = None
    ask = partial(Karaoke.ask_for_video, k, "Randomizer")
    assert ask("--exec=rm", "x") == "OTHER"
    assert ask(bad, "x") == "BLOCKED"
    assert ask(here, "x") is None
    assert ask(new, "Song") == ask(new, "Song") == "ASKED"
    assert [(s["title"], s["user"]) for s in store.pending()] == [("Song", "Randomizer (Internet)")]
    store.reject(new)
    assert ask(new, "Song") == "REJECTED"
    results = [SearchResult("T", "u", i, "C", "3:20") for i in (new, bad, here, "odd")]
    with patch("pikaraoke.karaoke.get_search_results", return_value=results) as search:
        found = Karaoke.search_for_website(k, "abba")
    search.assert_called_once_with("abba karaoke")
    assert found == [{"video": here, "title": "T", "channel": "C", "duration": "3:20"}]
    store.set_open(False)
    assert ask(here, "x") == "CLOSED"


@pytest.fixture
def karaoke():
    k = MagicMock()
    with patch("pikaraoke.routes.evening.get_karaoke_instance", return_value=k):
        yield k


@pytest.fixture
def app(karaoke):
    return make_route_app(evening_bp, [])


def test_only_hosts_switch(client, karaoke):
    with patch("pikaraoke.routes.evening.is_host", return_value=False):
        assert client.post("/evening/guests", data={"way": "internet"}).status_code == 403
    karaoke.internet_party.open.assert_not_called()


def test_the_host_page_switches(client, karaoke):
    with patch("pikaraoke.routes.evening.is_host", return_value=True):
        for way in ("internet", "new-code", "wifi", "nonsense"):
            assert client.post("/evening/guests", data={"way": way}).status_code == 302
    karaoke.internet_party.open.assert_called_once_with("en")
    karaoke.internet_party.new_code.assert_called_once_with()
    karaoke.internet_party.close.assert_called_once_with()


def test_guests_in_the_wifi_search_only_with_internet():
    k = MagicMock()
    k.song_requests.is_open.return_value = True
    assert Karaoke.guests_may_search(k) is True
    k.internet_party.url = None
    assert Karaoke.guests_may_search(k) is False
    k.internet_party.url = "https://site.example/party/x"
    k.song_requests.is_open.return_value = False
    assert Karaoke.guests_may_search(k) is False


def test_a_host_from_the_website_gets_in_once(evening):
    evening.party.open("en")
    code = "c" * 43
    evening.site.more = {"logins": [hashlib.sha256(code.encode()).hexdigest(), 5]}
    assert not evening.party.use_login(code)
    evening.party.poll()
    assert evening.site.last["control"] == "http://192.168.0.78:5555"
    assert not evening.party.use_login("d" * 43)
    assert evening.party.use_login(code) and not evening.party.use_login(code)
    # The website sends it again until it is two minutes old.
    evening.party.poll()
    assert not evening.party.use_login(code)


def test_the_code_of_a_host_runs_out(evening):
    evening.party.open("en")
    code = "c" * 43
    evening.site.more = {"logins": [hashlib.sha256(code.encode()).hexdigest()]}
    evening.party.poll()
    evening.seconds = LOGIN_SECONDS
    assert not evening.party.use_login(code)
