"""Charts tab: browse the website's charts and queue a song (fork addition)."""

from urllib.parse import quote

import flask_babel
from flask import Blueprint, current_app, redirect, render_template, url_for

from pikaraoke.lib.charts import ChartsStore, charts_file, singable
from pikaraoke.lib.current_app import get_karaoke_instance, get_site_name

_ = flask_babel.gettext

charts_bp = Blueprint("charts", __name__)


def _store() -> ChartsStore:
    return current_app.config.setdefault("CHARTS_STORE", ChartsStore(charts_file()))


@charts_bp.route("/charts")
def charts():
    """All charts as buttons, by group. Open to everyone in the room."""
    return render_template(
        "charts.html",
        site_title=get_site_name(),
        # MSG: Title of the page with charts (top 100, decades, themes) to browse.
        title=_("Charts"),
        groups=_store().groups(),
        chart=None,
    )


@charts_bp.route("/charts/<slug>")
def chart(slug):
    """One chart, best song first; queueing uses the links of the Songs page."""
    found = _store().get(slug)
    if found is None:
        return redirect(url_for("charts.charts"))
    k = get_karaoke_instance()
    return render_template(
        "charts.html",
        site_title=get_site_name(),
        title=found["title"],
        chart=found,
        songs=singable(found["songs"], k.song_manager.songs),
        song_param=lambda path: quote(path.encode("utf-8", "surrogateescape")),
    )
