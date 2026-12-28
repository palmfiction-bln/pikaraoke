"""Guests over the internet, through the BigCity Nights karaoke website (fork addition).

At a place without a Wi-Fi everybody can join, a host switches to "Internet": the QR
code on the TV then leads to the party's page on the website. This machine stays
unreachable from outside. Every few seconds it asks the website itself (outgoing HTTPS
with the key of the karaoke project's NUC sync) for new wishes, queues them by the
host's rules, and reports what became of them and the queue. Guests can also search YouTube
through it; a found video waits for a host like any guest's request. Without internet the TV
goes back to the address in the Wi-Fi until the website answers again.
"""

import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

import requests
from flask_babel import _

from pikaraoke.lib.play_history_manager import STALE_SESSION_HOURS

DEFAULT_FILE = Path.home() / ".local" / "share" / "karaoke-sync" / "internet-party.json"
SYNC_CONFIG = Path.home() / ".config" / "karaoke-sync" / "config"
DEFAULT_API_URL = "https://karaoke.bigcitynights.de"

POLL_SECONDS = 4
TIMEOUT_SECONDS = 10
# How long the TV keeps the internet address while the website does not answer.
OFFLINE_SECONDS = 45
# In the morning an evening is over once nobody has sung for this long.
IDLE_SECONDS = 60 * 60
# A host who taps "Party steuern" on the website has this long to arrive here.
LOGIN_SECONDS = 120

# For the host's page.
OFF, CONNECTING, ONLINE, OFFLINE, REFUSED = "off", "connecting", "online", "offline", "refused"

_PATH = re.compile(r"/party/[A-Za-z0-9_-]{22,200}")


def party_file() -> Path:
    """Where the party is kept over a restart; an environment variable can move it."""
    return Path(os.environ.get("PIKARAOKE_PARTY_FILE") or DEFAULT_FILE)


def website(config: Path | None = None) -> tuple[str, str] | None:
    """The website's address and this machine's key, both from the NUC sync's config."""
    config = config or Path(os.environ.get("PIKARAOKE_SYNC_CONFIG") or SYNC_CONFIG)
    values = {"API_URL": DEFAULT_API_URL, "TOKEN_FILE": str(config.with_name("token"))}
    try:
        for line in config.read_text("utf-8").splitlines():
            key, found, value = line.partition("=")
            if found and key.strip() in values:
                values[key.strip()] = value.strip().strip('"')
        token = Path(values["TOKEN_FILE"]).expanduser().read_text("utf-8").strip()
    except (OSError, ValueError):
        return None
    return (values["API_URL"].rstrip("/"), token) if token else None


def _load(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        logging.error("Could not read the party in %s: %s", path, error)
        return None
    texts = ("id", "secret", "name", "evening", "language")
    if not isinstance(data, dict) or not all(isinstance(data.get(key), str) for key in texts):
        return None
    return {**{key: data[key] for key in texts}, "open": data.get("open") is True}


def _in_background(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


class InternetParty:
    """The party of this evening, and the thread that talks to the website."""

    def __init__(
        self,
        path: Path,
        get_queue: Callable[[], dict],
        enqueue: Callable[[str, str], str | None],
        changed: Callable[[], None],
        get_website: Callable[[], tuple[str, str] | None] = website,
        post: Callable = requests.post,
        now: Callable[[], datetime] = datetime.now,
        clock: Callable[[], float] = time.monotonic,
        search: Callable[[str], list[dict] | None] = lambda _: None,
        ask: Callable[[str, str, str], str | None] = lambda *_: "CLOSED",
        may_search: Callable[[], bool] = lambda: False,
        spawn: Callable[[Callable[[], None]], None] = _in_background,
        get_name: Callable[[], str | None] = lambda: None,
        get_control: Callable[[], str | None] = lambda: None,
    ) -> None:
        """`enqueue` takes singer and file name and returns why not, or None.
        `changed` is called when guests need another address. `search` looks for
        videos on YouTube (None: it failed), `ask` takes singer, YouTube id and
        title and returns ASKED, why not, or None when the song is queued.
        `get_name` is the name of this evening, if it has one, `get_control` this
        machine's address in the Wi-Fi, for hosts."""
        self._path = path
        self._get_queue = get_queue
        self._enqueue = enqueue
        self._changed = changed
        self._get_website = get_website
        self._post = post
        self._now = now
        self._clock = clock
        self._search = search
        self._ask = ask
        self._may_search = may_search
        self._spawn = spawn
        self._get_name = get_name
        self._get_control = get_control
        # One search at a time, whatever guests ask for.
        self._searching = threading.Lock()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._party = _load(path)
        self._url: str | None = None
        self._status = CONNECTING if self.is_open() else OFF
        self._guests = 0
        self._last_answer = clock()
        # When somebody last sang or had a song in the queue.
        self._last_song: float | None = None
        # The website has not heard yet that the party is closed.
        self._closing = False
        # Every wish is queued once, also when the website asks again because
        # an answer got lost.
        self._answers: dict[str, dict] = {}
        self._unsent: list[str] = []
        # Searches: seen, and found but not sent yet.
        self._searches: set[str] = set()
        self._found: dict[str, list[dict] | None] = {}
        # Hosts on their way from the website: SHA-256 of the code, valid until.
        self._logins: dict[str, float] = {}

    @property
    def party_id(self) -> str | None:
        """The same for the whole evening, also after a new code for guests."""
        return self._party["id"] if self._party else None

    @property
    def url(self) -> str | None:
        """The address for guests, or None while they need the Wi-Fi."""
        return self._url

    @property
    def status(self) -> str:
        """OFF, CONNECTING, ONLINE, OFFLINE or REFUSED."""
        return self._status

    @property
    def guests(self) -> int:
        """How many guests have given their name."""
        return self._guests

    def is_available(self) -> bool:
        """Whether this machine has a key for the website."""
        return self._get_website() is not None

    def is_open(self) -> bool:
        """Whether the host has switched to "Internet"."""
        return bool(self._party and self._party["open"])

    def _evening(self) -> str:
        # An evening goes on after midnight.
        return (self._now() - timedelta(hours=STALE_SESSION_HOURS)).date().isoformat()

    def open(self, language: str) -> None:
        """Switch to "Internet", until a host switches back. The code stays the same
        for the whole evening; the next evening gets a new one."""
        with self._lock:
            party = self._party
            if party is None or party["evening"] != self._evening():
                party = self._new_party()
            self._party = {**party, "language": language, "open": True}
            self._status = CONNECTING
            self._last_answer = self._clock()
            self._closing = False
            self._save()
        self._wake.set()

    def _new_party(self) -> dict:
        self._answers, self._unsent, self._guests = {}, [], 0
        self._searches, self._found, self._logins = set(), {}, {}
        return {
            "id": str(uuid.uuid4()),
            "secret": secrets.token_urlsafe(16),
            # MSG: Name of a party over the internet that has no other name.
            "name": self._name() or _("Karaoke evening"),
            "evening": self._evening(),
        }

    def _name(self) -> str:
        return (self._get_name() or "").strip()[:60].strip()

    def _keep_up(self) -> None:
        """A new evening gets a new party, and a new name shows in the address."""
        queue = self._get_queue()
        if queue["playing"] or queue["songs"]:
            self._last_song = self._clock()
        party = self._party
        if not self.is_open():
            return
        if party["evening"] == self._evening():
            name = self._name() or party["name"]
            if name != party["name"]:
                with self._lock:
                    if party is self._party:
                        self._party = {**party, "name": name}
                        self._save()
            return
        # Not under the feet of people who still sing at six in the morning.
        if self._last_song is not None and self._clock() - self._last_song < IDLE_SECONDS:
            return
        self._set_url(None)
        self.open(party["language"])

    def close(self) -> None:
        """Back to "WLAN"."""
        with self._lock:
            if not self.is_open():
                return
            self._party = {**self._party, "open": False}
            self._status = OFF
            self._closing = True
            self._save()
        self._set_url(None)
        self._wake.set()

    def new_code(self) -> None:
        """Lock out everybody who does not scan the new code on the TV."""
        with self._lock:
            if not self.is_open():
                return
            self._party = {**self._party, "secret": secrets.token_urlsafe(16)}
            self._status = CONNECTING
            self._save()
        self._set_url(None)
        self._wake.set()

    def start(self, context: Callable[[str], AbstractContextManager] | None = None) -> None:
        """Start talking to the website; `context` sets the language of the messages."""
        threading.Thread(target=self._run, args=(context,), daemon=True).start()

    def _run(self, context: Callable[[str], AbstractContextManager] | None) -> None:
        while True:
            party = self._party
            try:
                with context(party["language"]) if context and party else nullcontext():
                    self.poll()
            except Exception:  # pylint: disable=broad-exception-caught
                # One bad answer must not end the evening's connection.
                logging.exception("The party over the internet failed")
            self._wake.wait(POLL_SECONDS if self.is_open() or self._closing else None)
            self._wake.clear()

    def poll(self) -> None:
        """One call: report, and queue the new wishes."""
        self._keep_up()
        party = self._party
        if party is None or not (party["open"] or self._closing):
            return
        site = self._get_website()
        sent, found = list(self._unsent), dict(self._found)
        answer = self._call(site, party, sent, found) if site else None
        if answer is None:
            self._no_answer(party)
            return
        with self._lock:
            self._unsent = [wish for wish in self._unsent if wish not in sent]
            for search in found:
                self._found.pop(search, None)
            if party is not self._party:
                # Switched or a new code in the meantime: the next call is about that.
                return
            self._closing = False
            if not party["open"]:
                return
            self._last_answer = self._clock()
            self._status = ONLINE
            self._guests = answer["guests"]
            self._take_logins(answer.get("logins"))
        self._set_url(site[0] + answer["path"])
        self._queue(answer["wishes"], ("singer", "file"), self._enqueue)
        self._queue(answer.get("requests"), ("singer", "video", "title"), self._ask)
        self._look_for(answer.get("searches"))

    def _call(
        self, site: tuple[str, str], party: dict, sent: list[str], found: dict
    ) -> dict | None:
        body = {
            "party": {key: party[key] for key in ("id", "secret", "name", "open")},
            "queue": self._get_queue(),
            "results": [{"id": wish, **self._answers[wish]} for wish in sent],
            "maySearch": self._may_search(),
            "control": self._get_control(),
            "found": [{"id": search, "videos": videos} for search, videos in found.items()],
        }
        try:
            response = self._post(
                f"{site[0]}/api/agent/v1/party",
                json=body,
                headers={"Authorization": f"Bearer {site[1]}", "User-Agent": "karaoke-nuc-party"},
                timeout=TIMEOUT_SECONDS,
                # The key goes to the website and nowhere else.
                allow_redirects=False,
            )
            if response.status_code != 200:
                logging.error("The website refused the party: HTTP %s", response.status_code)
                if response.status_code < 500 and party is self._party and party["open"]:
                    self._status = REFUSED
                return None
            answer = response.json()
        except (requests.RequestException, ValueError) as error:
            # Not the error's text: it can go on for lines, every few seconds.
            logging.warning("The website does not answer: %s", type(error).__name__)
            return None
        if (
            not isinstance(answer, dict)
            or not _PATH.fullmatch(str(answer.get("path")))
            or not isinstance(answer.get("guests"), int)
            or not isinstance(answer.get("wishes"), list)
        ):
            logging.error("The website's answer about the party makes no sense")
            return None
        return answer

    def _take_logins(self, logins: object) -> None:
        for digest in logins if isinstance(logins, list) else []:
            # Kept after use: the website sends each one several times.
            if isinstance(digest, str) and digest not in self._logins:
                self._logins[digest] = self._clock() + LOGIN_SECONDS

    def use_login(self, code: str) -> bool:
        """Whether the website has sent a host here with this code. Works once."""
        digest = hashlib.sha256(code.encode()).hexdigest()
        with self._lock:
            if self._clock() >= self._logins.get(digest, float("-inf")):
                return False
            self._logins[digest] = float("-inf")
            return True

    def _no_answer(self, party: dict) -> None:
        if party is not self._party or not party["open"]:
            return
        if self._clock() - self._last_answer >= OFFLINE_SECONDS:
            if self._status != REFUSED:
                self._status = OFFLINE
            self._set_url(None)

    def _queue(self, wishes: object, fields: tuple, decide: Callable) -> None:
        news = False
        for wish in wishes if isinstance(wishes, list) else []:
            if not isinstance(wish, dict) or not all(
                isinstance(wish.get(key), str) for key in ("id", *fields)
            ):
                continue
            if wish["id"] not in self._answers:
                reason = decide(*(wish[key] for key in fields))
                self._answers[wish["id"]] = {"queued": reason is None, "reason": reason}
                news = True
            self._unsent.append(wish["id"])
        if news:
            # Tell the guests right away.
            self._wake.set()

    def _look_for(self, searches: object) -> None:
        for search in searches if isinstance(searches, list) else []:
            if not isinstance(search, dict) or not all(
                isinstance(search.get(key), str) for key in ("id", "query")
            ):
                continue
            if search["id"] not in self._searches:
                self._searches.add(search["id"])
                # It takes seconds; the queue goes on in the meantime.
                self._spawn(partial(self._run_search, search["id"], search["query"]))

    def _run_search(self, search: str, query: str) -> None:
        with self._searching:
            videos = None
            # The host can switch it off while searches wait.
            if self.is_open() and self._may_search():
                try:
                    videos = self._search(query)
                except Exception:  # pylint: disable=broad-exception-caught
                    logging.exception("A guest's search on YouTube failed")
        with self._lock:
            # Not for a party of another evening.
            if search in self._searches:
                self._found[search] = videos
        self._wake.set()

    def _set_url(self, url: str | None) -> None:
        if url != self._url:
            self._url = url
            self._changed()

    def _save(self) -> None:
        temporary = self._path.with_name(f".{self._path.name}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # Whoever knows the secret can join the party.
            with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump(self._party, f)
            os.replace(temporary, self._path)
        except OSError as error:
            logging.error("Could not store the party: %s", error)
