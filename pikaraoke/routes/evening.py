"""What a host needs to run an evening without the admin (fork addition)."""

import flask_babel
from flask import Blueprint, jsonify, redirect, render_template, request, url_for

from pikaraoke.lib.current_app import (
    get_admin_auth,
    get_karaoke_instance,
    get_site_name,
    is_host,
)
from pikaraoke.lib.evening_event import event_tonight
from pikaraoke.lib.favorites import favorites_file
from pikaraoke.lib.get_platform import is_linux, is_running_in_docker

_ = flask_babel.gettext

evening_bp = Blueprint("evening", __name__)


@evening_bp.route("/evening")
def evening():
    """The rules of the evening, the music between songs, and the machine."""
    if not is_host():
        return redirect(url_for("info.info"))
    k = get_karaoke_instance()
    return render_template(
        "evening.html",
        site_title=get_site_name(),
        # MSG: Title of the page with what a host sets for an evening.
        title=_("Evening and machine"),
        url=k.url,
        party=k.internet_party,
        limit_user_songs_by=k.limit_user_songs_by,
        enable_fair_queue=k.enable_fair_queue,
        show_score=not k.disable_score,
        bg_music=not k.disable_bg_music,
        bg_video=not k.disable_bg_video,
        bg_music_volume=int(k.bg_music_volume * 100),
        can_switch_off=(k.is_raspberry_pi or is_linux()) and not is_running_in_docker(),
        can_log_out=get_admin_auth().is_password_set(),
    )


@evening_bp.route("/evening/guests", methods=["POST"])
def guests():
    """Switch guests between Wi-Fi and internet, or replace the code."""
    if not is_host():
        return jsonify({"error": "Unauthorized"}), 403
    k = get_karaoke_instance()
    way = request.form.get("way")
    if way == "internet" and k.internet_party.is_available():
        name = (
            event_tonight(favorites_file())
            or k.play_history.get_current_session_name()
            # MSG: Name of a party over the internet that has no other name.
            or _("Karaoke evening")
        )
        k.internet_party.open(name, str(flask_babel.get_locale() or "en"))
    elif way == "wifi":
        k.internet_party.close()
    elif way == "new-code":
        k.internet_party.new_code()
    return redirect(url_for("evening.evening"))
