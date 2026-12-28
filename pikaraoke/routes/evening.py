"""What a host needs to run an evening without the admin (fork addition)."""

import os
import re
import time

import flask_babel
from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from pikaraoke.lib.current_app import (
    get_admin_auth,
    get_karaoke_instance,
    get_site_name,
    host_link,
    is_host,
)
from pikaraoke.lib.get_platform import is_linux, is_running_in_docker

_ = flask_babel.gettext

evening_bp = Blueprint("evening", __name__)

# The code usually arrives a moment after the host: this machine asks every 4 seconds.
_LOGIN_TRIES, _LOGIN_PAUSE = 24, 0.5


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
        # Changes with the picture, so that browsers load it only then.
        qr_version=os.stat(k.qr_code_path).st_mtime_ns,
        moderation=k.preferences.get_or_default("moderation"),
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
        k.internet_party.open(str(flask_babel.get_locale() or "en"))
    elif way == "wifi":
        k.internet_party.close()
    elif way == "new-code":
        k.internet_party.new_code()
    return redirect(url_for("evening.evening"))


@evening_bp.route("/host-login/<code>")
def host_login(code):
    """A host comes from "Party steuern" on the website, with a code that works once."""
    party = get_karaoke_instance().internet_party
    # Already here: the page was loaded again.
    welcome = session.get("host_link") == host_link()
    if not welcome and re.fullmatch(r"[A-Za-z0-9_-]{43}", code) and party.is_open():
        for attempt in range(_LOGIN_TRIES):
            if attempt:
                time.sleep(_LOGIN_PAUSE)
            welcome = party.use_login(code)
            if welcome:
                break
    if welcome:
        session["host_link"] = host_link()
        session["area"] = "host"
        session.permanent = True
        flash(_("Host mode granted!"), "is-success")
    else:
        # MSG: Shown to a host whose link from the website is too old or already used.
        flash(_("This link no longer works. Tap the button on the website again."), "is-danger")
    return redirect(url_for("home.home"))
