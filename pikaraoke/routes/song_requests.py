"""Hosts decide about the YouTube songs guests ask for (fork addition)."""

import flask_babel
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for

from pikaraoke.lib.current_app import (
    broadcast_event,
    get_karaoke_instance,
    get_site_name,
    is_host,
)
from pikaraoke.lib.song_requests import youtube_url

_ = flask_babel.gettext

song_requests_bp = Blueprint("song_requests", __name__)


@song_requests_bp.before_request
def require_host():
    """Refuse everyone but hosts and admins."""
    if is_host():
        return None
    if request.method == "GET":
        return redirect(url_for("info.info"))
    return jsonify({"error": "Unauthorized"}), 403


def _changed():
    """Update the hosts' banner everywhere and go back to the list."""
    broadcast_event("song_requests", get_karaoke_instance().song_requests.count())
    return redirect(url_for("song_requests.song_requests"))


@song_requests_bp.route("/requests")
def song_requests():
    """The waiting songs, and below them the rejected ones."""
    store = get_karaoke_instance().song_requests
    return render_template(
        "song_requests.html",
        site_title=get_site_name(),
        # MSG: Title of the page where a host approves songs guests found on YouTube.
        title=_("Song requests"),
        pending=store.pending(),
        rejected=store.rejected(),
        youtube_url=youtube_url,
        open_for_guests=store.is_open(),
    )


@song_requests_bp.route("/requests/guests", methods=["POST"])
def switch_guests():
    """Switch the YouTube search for guests on or off."""
    get_karaoke_instance().song_requests.set_open(request.form.get("open") == "1")
    return redirect(url_for("song_requests.song_requests"))


@song_requests_bp.route("/requests/<youtube_id>/approve", methods=["POST"])
def approve(youtube_id):
    """Download the song and queue it under the guest's name."""
    k = get_karaoke_instance()
    entry = k.song_requests.take(youtube_id)
    if entry is None:
        flash(_("Someone has already decided about this song."), "is-warning")
    elif youtube_id in k.marks.blocked():
        flash(_("This video was marked as a bad version: %s") % entry["title"], "is-danger")
    else:
        k.download_manager.queue_download(
            youtube_url(youtube_id), True, entry["user"], entry["title"]
        )
        flash(_("Approved: %s") % entry["title"], "is-success")
    return _changed()


@song_requests_bp.route("/requests/<youtube_id>/reject", methods=["POST"])
def reject(youtube_id):
    """Turn the song down; the video cannot be asked for again."""
    if not get_karaoke_instance().song_requests.reject(youtube_id):
        flash(_("Someone has already decided about this song."), "is-warning")
    return _changed()


@song_requests_bp.route("/requests/<youtube_id>/allow", methods=["POST"])
def allow(youtube_id):
    """Forget a rejection."""
    get_karaoke_instance().song_requests.forget(youtube_id)
    return _changed()
