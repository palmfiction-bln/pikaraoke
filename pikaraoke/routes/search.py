"""YouTube search and download routes."""

from __future__ import annotations

import flask_babel
from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_smorest import Blueprint
from marshmallow import Schema, fields

from pikaraoke.lib.current_app import (
    broadcast_event,
    get_karaoke_instance,
    get_site_name,
    is_host,
)
from pikaraoke.lib.song_requests import PENDING, REJECTED
from pikaraoke.lib.youtube_dl import (
    get_search_results,
    get_stream_url,
    get_youtube_id_from_url,
)

_ = flask_babel.gettext

search_bp = Blueprint("search", __name__)


class PreviewQuery(Schema):
    url = fields.String(required=True, metadata={"description": "YouTube video URL to preview"})


class DownloadBody(Schema):
    song_url = fields.String(required=True, metadata={"description": "YouTube URL to download"})
    song_added_by = fields.String(
        required=True, metadata={"description": "Name of the user requesting the download"}
    )
    song_title = fields.String(
        required=True, metadata={"description": "Display title for the song"}
    )
    queue = fields.Boolean(
        load_default=False, metadata={"description": "Whether to queue the song after download"}
    )


@search_bp.before_request
def require_open_search():
    """Fork addition: guests search YouTube only if a host allows it, and only while
    the machine is on the internet."""
    k = get_karaoke_instance()
    if k.guests_may_search() or is_host():
        return None
    # MSG: Shown to a guest when the host has switched off adding songs from YouTube.
    message = _(
        "The host has switched off adding new songs. Pick one from the charts or the songs."
    )
    if k.song_requests.is_open():
        # MSG: Shown to a guest in the Wi-Fi while the machine is not set to "Internet".
        message = _(
            "Without internet there are no new songs. Pick one from the charts or the songs."
        )
    if request.endpoint == "search.search":
        flash(message, "is-warning")
        return redirect(url_for("files.browse"))
    if request.endpoint == "search.download":
        return jsonify({"status": "closed", "message": message})
    return jsonify({"error": message}), 403


@search_bp.route("/search", methods=["GET"])
def search():
    """YouTube search page."""
    k = get_karaoke_instance()
    site_name = get_site_name()
    search_string = request.args.get("search_string")
    if search_string:
        non_karaoke = request.args.get("non_karaoke") == "true"
        if non_karaoke:
            search_results = get_search_results(search_string)
        else:
            search_results = get_search_results(search_string + " karaoke")
    else:
        search_string = None
        search_results = None
    # A result already on this machine gets a queue action instead of a pointless
    # second download. One indexed query for the page, not one per result.
    library_matches = (
        k.db.get_paths_by_youtube_ids([r.video_id for r in search_results])
        if search_results
        else {}
    )
    # Fork addition: what a host has decided about a video already.
    blocked = k.marks.blocked()
    decided = {
        r.video_id: "blocked" if r.video_id in blocked else k.song_requests.status(r.video_id)
        for r in search_results or []
    }
    return render_template(
        "search.html",
        site_title=site_name,
        # MSG: Title of the page used to get new songs into the library.
        title=_("Add New"),
        search_results=search_results,
        search_string=search_string,
        library_matches=library_matches,
        decided=decided,
    )


@search_bp.route("/preview")
@search_bp.arguments(PreviewQuery, location="query")
def preview(query):
    """Get a direct stream URL for previewing a YouTube video."""
    stream_url = get_stream_url(query["url"])
    if stream_url is None:
        return jsonify({"error": "Could not fetch stream URL"}), 500
    return jsonify({"stream_url": stream_url})


def _request_song(youtube_id: str | None, title: str, user: str) -> tuple[str, str]:
    """A guest asks for a video: it waits for a host. Returns status and message."""
    k = get_karaoke_instance()
    if youtube_id is None:
        return "invalid", _("This is not a YouTube video.")
    known = k.song_requests.status(youtube_id)
    if known == REJECTED:
        return known, _("A host has already rejected this video.")
    if known != PENDING:
        if not k.song_requests.add(youtube_id, title, user):
            return "full", _("Too many songs are waiting for the host. Try again later.")
        broadcast_event("song_requests", k.song_requests.count())
    return PENDING, _("Sent to the host. The song is queued once it is approved.")


@search_bp.route("/download", methods=["POST"])
@search_bp.arguments(DownloadBody, location="json")
def download(form):
    """Download a video from YouTube. A guest's request waits for a host first."""
    k = get_karaoke_instance()
    song = form["song_url"]
    user = form["song_added_by"]
    title = form["song_title"]
    queue = form.get("queue", False)
    youtube_id = get_youtube_id_from_url(song)

    if youtube_id in k.marks.blocked():
        message = _("This video was marked as a bad version: %s") % (title or song)
        return jsonify({"status": "blocked", "message": message})
    if not is_host():
        status, message = _request_song(youtube_id, title, user)
        return jsonify({"status": status, "message": message})
    # The host has decided by adding it, whatever was known about it before.
    if youtube_id and k.song_requests.forget(youtube_id):
        broadcast_event("song_requests", k.song_requests.count())

    # Queue the download (processed serially by the download worker)
    k.download_manager.queue_download(song, queue, user, title)

    return jsonify({"status": "ok"})
