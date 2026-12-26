"""Tests for the charts tab (fork addition)."""

import copy
import json
import os
from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib.charts import ChartsStore, parse_charts, singable
from pikaraoke.routes.charts import charts_bp
from tests.conftest import make_route_app

DATA = {
    "generatedAt": "2026-12-26T12:00:00Z",
    "songs": [
        {"title": "First", "artist": "Band", "file": "First---aaaaaaaaaaa.mp4"},
        {"title": "Gone", "artist": "Band", "file": "Gone---bbbbbbbbbbb.mp4"},
        {"title": "It's & <b>", "artist": "Band", "file": "It's---ccccccccccc.mp4"},
    ],
    "groups": [
        {
            "title": "Nach Jahrzehnt",
            "charts": [{"slug": "80er", "title": "80er", "songs": [2, 0, 1]}],
        }
    ],
}


def test_a_chart_keeps_its_order():
    chart = parse_charts(DATA)[0]["charts"][0]
    assert [s["title"] for s in chart["songs"]] == ["It's & <b>", "First", "Gone"]


def test_a_bad_song_does_not_shift_the_others():
    data = copy.deepcopy(DATA)
    data["songs"][0]["file"] = "../../etc/passwd"
    chart = parse_charts(data)[0]["charts"][0]
    assert [s["title"] for s in chart["songs"]] == ["It's & <b>", "Gone"]


@pytest.mark.parametrize(
    "data", [None, [], {}, {"songs": [], "groups": "x"}, {"songs": [], "groups": [{"title": 1}]}]
)
def test_garbage_is_empty(data):
    assert parse_charts(data) == []


def test_positions_out_of_range_are_ignored():
    data = copy.deepcopy(DATA)
    data["groups"][0]["charts"][0]["songs"] = [0, 99, -1, "x"]
    assert len(parse_charts(data)[0]["charts"][0]["songs"]) == 1


def test_singable_keeps_only_songs_on_this_machine():
    songs = parse_charts(DATA)[0]["charts"][0]["songs"]
    found = singable(songs, ["/songs/First---aaaaaaaaaaa.mp4"])
    assert [(s["title"], s["path"]) for s in found] == [("First", "/songs/First---aaaaaaaaaaa.mp4")]


def test_store_reads_a_replaced_file_again(tmp_path):
    path = tmp_path / "charts.json"
    store = ChartsStore(path)
    assert store.groups() == []
    path.write_text(json.dumps(DATA))
    assert store.get("80er")["title"] == "80er"
    path.write_text("not json")
    os.utime(path, ns=(1, 1))
    assert store.groups() == []


@pytest.fixture
def app(tmp_path):
    path = tmp_path / "charts.json"
    path.write_text(json.dumps(DATA))
    app = make_route_app(charts_bp, [])
    app.config.update(SITE_NAME="PiKaraoke", CHARTS_STORE=ChartsStore(path))
    return app


def test_overview_links_every_chart(client):
    page = client.get("/charts").get_data(as_text=True)
    assert "Nach Jahrzehnt" in page
    assert 'href="/charts/80er"' in page


def test_chart_page_offers_only_songs_on_this_machine(client):
    k = MagicMock()
    k.song_manager.songs = ["/songs/First---aaaaaaaaaaa.mp4", "/songs/It's---ccccccccccc.mp4"]
    with patch("pikaraoke.routes.charts.get_karaoke_instance", return_value=k):
        page = client.get("/charts/80er").get_data(as_text=True)
    assert page.count("add-song-link") >= 2
    assert 'data-song="/songs/It%27s---ccccccccccc.mp4"' in page
    assert "It&#39;s &amp; &lt;b&gt;" in page
    assert "Gone" not in page


def test_unknown_chart_goes_back_to_the_overview(client):
    response = client.get("/charts/nope")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/charts")
