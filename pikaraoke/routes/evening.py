"""What a host needs to run an evening without the admin (fork addition)."""

import flask_babel
from flask import Blueprint, redirect, render_template, url_for

from pikaraoke.lib.current_app import (
    get_admin_auth,
    get_karaoke_instance,
    get_site_name,
    is_host,
)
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
        limit_user_songs_by=k.limit_user_songs_by,
        enable_fair_queue=k.enable_fair_queue,
        show_score=not k.disable_score,
        bg_music=not k.disable_bg_music,
        bg_video=not k.disable_bg_video,
        bg_music_volume=int(k.bg_music_volume * 100),
        can_switch_off=(k.is_raspberry_pi or is_linux()) and not is_running_in_docker(),
        can_log_out=get_admin_auth().is_password_set(),
    )
