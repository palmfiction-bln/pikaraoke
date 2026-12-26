"""Song queue management routes."""

from __future__ import annotations

import json
from urllib.parse import unquote

import flask_babel
from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_smorest import Blueprint
from marshmallow import Schema, fields

from pikaraoke.lib.current_app import (
    broadcast_event,
    get_karaoke_instance,
    get_site_name,
    is_admin,
    is_host,
)
from pikaraoke.lib.favorites import songs_with_paths
from pikaraoke.lib.marks import video_id
from pikaraoke.routes.favorites import host_list, host_list_choices

_ = flask_babel.gettext

MAX_RANDOM_FROM_LIST = 99

queue_bp = Blueprint("queue", __name__)


class ReorderForm(Schema):
    old_index = fields.Integer(
        required=True, metadata={"description": "Current index of the item to move"}
    )
    new_index = fields.Integer(
        required=True, metadata={"description": "Target index to move the item to"}
    )


class EnqueueForm(Schema):
    song_to_add = fields.String(required=True, metadata={"description": "Path to the song file"})
    song_added_by = fields.String(
        load_default="", metadata={"description": "Name of the user adding the song"}
    )


class QueueEditQuery(Schema):
    action = fields.String(required=True, metadata={"description": "Queue edit action to perform"})
    song = fields.String(
        metadata={"description": "Path to the song file (required unless action is 'clear')"}
    )


@queue_bp.route("/queue")
def queue():
    """Queue management page."""
    k = get_karaoke_instance()
    site_name = get_site_name()
    return render_template(
        "queue.html",
        queue=k.queue_manager.queue,
        site_title=site_name,
        # MSG: Title of the queue page.
        title=_("Queue"),
        admin=is_host(),
        # Renaming touches the file, so it stays with the admin.
        can_rename=is_admin(),
        favorites_lists=host_list_choices(),
    )


@queue_bp.route("/get_queue")
def get_queue():
    """Get the current song queue."""
    k = get_karaoke_instance()
    return json.dumps(k.queue_manager.queue)


def _add_random_from_list(amount: int, list_id: str):
    """Random songs of someone's favorites, none that was sung tonight already."""
    entry = host_list(list_id)
    if entry is None:
        return jsonify({"message": _("This list is gone. Reload the page."), "added": 0})
    k = get_karaoke_instance()
    session = k.play_history.get_current_session()
    sung = {
        song["youtube_id"]
        for song in (
            k.play_history.get_top_songs(limit=10000, session_uuid=session["uuid"])
            if session
            else []
        )
    }
    playing = k.playback_controller.now_playing_filename
    paths = {song["path"] for song in songs_with_paths(entry["songs"], k.song_manager.songs)}
    songs = [p for p in paths if p and p != playing and video_id(p) not in sung]
    added = k.queue_manager.queue_add_random_from(
        songs, min(amount, MAX_RANDOM_FROM_LIST), entry["name"]
    )
    broadcast_event("queue_update")
    # MSG: Shown after a host added random songs from someone's favorites.
    message = _("%(added)s of %(amount)s songs added from the list of %(name)s.") % {
        "added": added,
        "amount": amount,
        "name": entry["name"],
    }
    if added < amount:
        message += " " + _("There are no more songs to add right now.")
    return jsonify({"message": message, "added": added})


@queue_bp.route("/queue/addrandom/<int:amount>", methods=["POST"])
def add_random(amount):
    """Add random songs to the queue."""
    if not is_host():
        flash(_("You don't have permission to add random songs"), "is-danger")
        return redirect(url_for("queue.queue"))
    if request.form.get("list"):
        return _add_random_from_list(amount, request.form["list"])
    k = get_karaoke_instance()
    rc = k.queue_manager.queue_add_random(amount)
    if rc:
        # MSG: Message shown after adding random tracks
        flash(_("Added %s random tracks") % amount, "is-success")
    else:
        # MSG: Message shown after running out songs to add during random track addition
        flash(_("Ran out of songs!"), "is-warning")
    broadcast_event("queue_update")
    return redirect(url_for("queue.queue"))


@queue_bp.route("/queue/reorder", methods=["POST"])
@queue_bp.arguments(ReorderForm, location="form")
def reorder(form):
    """Handle drag-and-drop reordering of the queue."""
    if not is_host():
        return json.dumps({"success": False, "error": "Unauthorized"}), 403

    k = get_karaoke_instance()
    try:
        success = k.queue_manager.reorder(form["old_index"], form["new_index"])
        return json.dumps({"success": success})
    except (ValueError, IndexError):
        pass

    return json.dumps({"success": False})


@queue_bp.route("/queue/edit", methods=["POST"])
@queue_bp.arguments(QueueEditQuery, location="query")
def queue_edit(query):
    """Edit queue items (host or admin)."""
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    if not is_host():
        if is_ajax:
            return json.dumps({"success": False, "error": "Unauthorized"}), 403
        # MSG: Message shown when non-admin tries to edit queue
        flash(_("Unauthorized"), "is-danger")
        return redirect(url_for("queue.queue"))

    k = get_karaoke_instance()
    action = query["action"]
    success = False
    message = ""

    if action == "clear":
        k.queue_manager.queue_clear()
        message = _("Cleared the queue!")
        if not is_ajax:
            # MSG: Message shown after clearing the queue
            flash(message, "is-warning")
        broadcast_event("skip", "clear queue")
        success = True
    else:
        song = unquote(query.get("song", ""))
        song_title = k.song_manager.display_name_from_path(song)

        # MSG labels for each action
        success_labels = {
            "top": _("Moved to top of queue"),
            "bottom": _("Moved to bottom of queue"),
            "up": _("Moved up in queue"),
            "down": _("Moved down in queue"),
            "delete": _("Deleted from queue"),
        }
        error_labels = {
            "top": _("Error moving to top of queue"),
            "bottom": _("Error moving to bottom of queue"),
            "up": _("Error moving up in queue"),
            "down": _("Error moving down in queue"),
            "delete": _("Error deleting from queue"),
        }

        if action == "top":
            success = k.queue_manager.move_to_top(song)
        elif action == "bottom":
            success = k.queue_manager.move_to_bottom(song)
        else:
            success = k.queue_manager.queue_edit(song, action)

        if action in success_labels:
            message = (
                (success_labels[action] if success else error_labels[action]) + ": " + song_title
            )

        if message and not is_ajax:
            flash(message, "is-success" if success else "is-danger")

    # Note: No need to manually emit events here - all QueueManager methods
    # (queue_clear, queue_edit, reorder) already emit queue_update and now_playing_update events

    if is_ajax:
        return json.dumps({"success": success, "message": message})
    return redirect(url_for("queue.queue"))


def _do_enqueue(song: str, user: str) -> str:
    k = get_karaoke_instance()
    rc = k.queue_manager.enqueue(song, user)
    broadcast_event("queue_update")
    song_title = k.song_manager.display_name_from_path(song)
    return json.dumps({"song": song_title, "success": rc})


@queue_bp.route("/enqueue", methods=["POST"])
@queue_bp.arguments(EnqueueForm, location="form")
def enqueue_form(form):
    """Add a song to the queue."""
    return _do_enqueue(form["song_to_add"], form["song_added_by"])


@queue_bp.route("/queue/downloads")
def get_current_downloads():
    """Get the status of current and pending downloads."""
    k = get_karaoke_instance()
    return json.dumps(k.download_manager.get_downloads_status())


@queue_bp.route("/queue/downloads/errors/<error_id>", methods=["DELETE"])
def delete_download_error(error_id):
    """Remove a download error from the list."""
    k = get_karaoke_instance()
    if k.download_manager.remove_error(error_id):
        return json.dumps({"success": True})
    return json.dumps({"success": False, "error": "Error not found"}), 404


@queue_bp.route("/queue/downloads/errors/<error_id>/retry", methods=["POST"])
def retry_download_error(error_id):
    """Re-queue a failed download."""
    k = get_karaoke_instance()
    if k.download_manager.retry_error(error_id):
        return json.dumps({"success": True})
    return json.dumps({"success": False, "error": "Error not found"}), 404
