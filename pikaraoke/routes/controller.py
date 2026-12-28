"""Playback control routes for skip, pause, volume, and transpose."""

import flask_babel
from flask import jsonify, redirect, request, url_for
from flask_smorest import Blueprint

from pikaraoke.lib.current_app import broadcast_event, get_karaoke_instance, is_host
from pikaraoke.lib.marks import BAD, BETTER

_ = flask_babel.gettext


controller_bp = Blueprint("controller", __name__)


@controller_bp.before_request
def require_host():
    """Refuse everyone but hosts and admins (fork addition).

    Upstream only hides the buttons, so any phone could still call these.
    """
    if is_host():
        return None
    return jsonify({"error": "Unauthorized"}), 403


@controller_bp.route("/skip", methods=["POST"])
def skip():
    """Skip the currently playing song."""
    k = get_karaoke_instance()
    broadcast_event("skip", "user command")
    k.playback_controller.skip()
    return redirect(url_for("home.home"))


def _mark_playing(verdict: str) -> tuple[str | None, str]:
    """Mark the song on screen. Returns its file, or None, and what to tell the host."""
    k = get_karaoke_instance()
    playing = k.playback_controller.now_playing_filename
    # The phone says which song it shows: the next one may have started meanwhile.
    if not playing or request.form.get("song") != k.playback_controller.now_playing:
        return None, _("The song has changed. Nothing was marked.")
    if not k.marks.mark(playing, verdict):
        return None, _("This video cannot be marked.")
    return playing, ""


@controller_bp.route("/mark/better", methods=["POST"])
def mark_better():
    """Ask the website for a better version; the song stays (fork addition)."""
    playing, error = _mark_playing(BETTER)
    if playing is None:
        return jsonify({"message": error}), 409
    return jsonify({"message": _("Noted: a better version will be searched. This one stays.")})


@controller_bp.route("/mark/bad", methods=["POST"])
def mark_bad():
    """Skip the song and never offer this video again (fork addition)."""
    playing, error = _mark_playing(BAD)
    if playing is None:
        return jsonify({"message": error}), 409
    k = get_karaoke_instance()
    if k.queue_manager.is_song_in_queue(playing):
        k.queue_manager.queue_edit(playing, "delete")
    broadcast_event("skip", "marked as bad")
    k.playback_controller.skip()
    return jsonify({"message": _("Skipped. This video is gone, another one will be searched.")})


@controller_bp.route("/pause", methods=["POST"])
def pause():
    """Toggle pause/resume playback."""
    k = get_karaoke_instance()
    if k.playback_controller.is_paused:
        broadcast_event("play")
    else:
        broadcast_event("pause")
    k.playback_controller.pause()
    return redirect(url_for("home.home"))


@controller_bp.route("/start_next", methods=["POST"])
def start_next():
    """Start the next song after the announcement (fork addition)."""
    get_karaoke_instance().start_next()
    return redirect(url_for("home.home"))


@controller_bp.route("/transpose/<semitones>", methods=["POST"])
def transpose(semitones):
    """Transpose (pitch shift) the current song."""
    k = get_karaoke_instance()
    broadcast_event("skip", "transpose current")
    k.transpose_current(int(semitones))
    return redirect(url_for("home.home"))


@controller_bp.route("/restart", methods=["POST"])
def restart():
    """Restart the current song from the beginning."""
    k = get_karaoke_instance()
    broadcast_event("restart")
    k.restart()
    return redirect(url_for("home.home"))


@controller_bp.route("/volume/<volume>", methods=["POST"])
def volume(volume):
    """Set the playback volume."""
    k = get_karaoke_instance()
    broadcast_event("volume", volume)
    k.volume_change(float(volume))
    return redirect(url_for("home.home"))


@controller_bp.route("/vol_up", methods=["POST"])
def vol_up():
    """Increase volume by 10%."""
    k = get_karaoke_instance()
    broadcast_event("volume", "up")
    k.vol_up()
    return redirect(url_for("home.home"))


@controller_bp.route("/vol_down", methods=["POST"])
def vol_down():
    """Decrease volume by 10%."""
    k = get_karaoke_instance()
    broadcast_event("volume", "down")
    k.vol_down()
    return redirect(url_for("home.home"))
