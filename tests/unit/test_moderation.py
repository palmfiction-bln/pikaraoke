"""Moderation: the next song waits until a host starts it (fork addition)."""

import pytest

from pikaraoke.karaoke import Karaoke


@pytest.fixture
def stage(mock_karaoke):
    """A machine whose main loop runs a few rounds; `played` is what it started."""
    k = mock_karaoke
    k.loop_interval = 0
    k.url = "http://x"
    k.preferences.set("splash_delay", 0)
    k.preferences.set("moderation", True)
    k.played = []
    player = k.playback_controller
    player.is_playing = False
    player.now_playing = player.now_playing_filename = None
    player.log_output = lambda: None
    player.claim = lambda path: setattr(player, "now_playing_filename", path)

    def play_file(path, user, semitones):
        k.played.append(path)
        player.is_playing = True
        return type("Result", (), {"success": False, "error": None})()

    player.play_file = play_file

    def rounds(count=3):
        left = [count]

        def tick():
            left[0] -= 1
            k.running = left[0] > 0

        k.handle_run_loop = tick
        Karaoke.run(k)

    def song_ends():
        player.is_playing = False
        player.now_playing = player.now_playing_filename = None

    k.rounds, k.song_ends = rounds, song_ends
    k.queue_manager.queue = [
        {"file": f"/songs/{name}.mp4", "title": name, "user": name, "semitones": 0}
        for name in ("a", "b", "c")
    ]
    return k


def test_every_song_waits_for_the_host(stage):
    stage.rounds()
    assert stage.played == [] and stage.get_now_playing()["waiting_for_host"] is True

    stage.start_next()
    assert stage.get_now_playing()["waiting_for_host"] is False
    stage.rounds()
    assert stage.played == ["/songs/a.mp4"] and not stage.waiting_for_host

    # A tap during the song does not count for the next one.
    stage.start_next()
    stage.song_ends()
    stage.rounds()
    assert stage.played == ["/songs/a.mp4"] and stage.waiting_for_host


def test_switched_off_the_songs_follow_each_other(stage):
    stage.rounds()
    stage.preferences.set("moderation", False)
    assert not stage.waiting_for_host
    stage.rounds()
    stage.song_ends()
    stage.rounds()
    assert stage.played == ["/songs/a.mp4", "/songs/b.mp4"]


def test_nothing_waits_in_an_empty_queue(stage):
    stage.queue_manager.queue = []
    assert not stage.waiting_for_host


def test_another_key_goes_on_without_the_host(stage, monkeypatch):
    stage.start_next()
    stage.rounds()
    player = stage.playback_controller
    player.now_playing, player.now_playing_user = "a", "a"
    monkeypatch.setattr(stage.queue_manager, "enqueue", lambda *_: (True, ""))
    monkeypatch.setattr(player, "skip", lambda **_: stage.song_ends())
    stage.transpose_current(2)
    stage.rounds()
    assert len(stage.played) == 2
    stage.song_ends()
    assert stage.waiting_for_host
