# BigCity Nights fork

This fork of [PiKaraoke](https://github.com/vicwomg/pikaraoke) (GPL-3.0, like
the original) adds five things for a private karaoke circle: a **Favorites** tab,
a **Charts** tab, a **host password**, **marking videos** and **song requests**. Everything else is upstream PiKaraoke.

- Branch `bcn` holds the fork: an upstream release tag plus the additions.
  `master` mirrors upstream and is not used.

- How the lists get here: the companion project's NUC sync fetches each
  member's private favorites from the karaoke website while the machine has
  internet and writes them to `~/.local/share/karaoke-sync/favorites.json`
  (override with `PIKARAOKE_FAVORITES_FILE`). Each list is stored under the
  sha256 of the member's 8-digit party code.

- At the party (no internet needed) a phone opens Favorites, types the code
  once and can queue its songs; the queue shows the member's name. Wrong
  codes are limited (5 per phone and 30 overall per 10 minutes), because an
  8-digit code is only safe while guessing is slow.

- **Charts** (open to everyone): the website's charts to browse, only with songs
  whose video is on this machine. The NUC sync writes them to
  `~/.local/share/karaoke-sync/charts.json` (override with
  `PIKARAOKE_CHARTS_FILE`).

- **Host password** (Settings, only once an admin password is set): for whoever
  leads the evening. The same login field takes either password. A host gets the
  queue, the player controls, the sessions (start, name, end, export) and the page
  "Evening and machine", but not settings, song files or deleting history.

- **Areas**: whoever is logged in has buttons Guest, Host and Admin (a host: the first
  two) at the top of every page. The bar and the menu show only what belongs to the
  chosen area, and the rights go along: an admin as "Guest" is treated like a guest.
  The choice is in the session (`area`), never above the login. Guests see no buttons.

- **Evening and machine** (`/evening`, hosts): a host runs an evening without the admin.
  Songs per person, fair queue, score, background music and video, the QR code, looking
  for new songs, restart and shutdown. The preferences a host may change are
  `HOST_PREFERENCES` in `routes/preferences.py`; these controls are no longer on the
  settings page, which is grouped by topic and for admins only.

- **Hosts from the website**: a host signed in there taps "Party steuern" and arrives
  here logged in as host, without a password (`/host-login/<code>`). The phone must be in
  the same Wi-Fi, and the machine on "Internet": with its regular call it tells the
  website its address there, and gets the SHA-256 of the code. A code works once and for
  two minutes; the login ends with the evening or with a new host password.

- **Settings of an event**: with the event of the evening the NUC sync also brings what a
  host has planned on the website (Wi-Fi or internet, moderation, songs per person ...).
  Applied once when the evening has come (`lib/evening_event.py`, `EventSettings`); what a
  host changes here afterwards stays, unless the website's setting changes. Remembered in
  `~/.local/share/karaoke-sync/event-settings.json` (`PIKARAOKE_EVENT_SETTINGS_FILE`).

- **Event names**: hosts plan an evening on the website. The NUC sync writes the events
  planned on this machine into `favorites.json` (`events`: name and date). The first song
  of that evening starts a session with the event's name, or names the unnamed one that is
  running; on the sessions page the name is already filled in. The evening's day goes on
  until 6 in the morning. A name given by a host stays. Upstream never ends a named session
  by itself; one named after an event ends like an unnamed one, after 6 hours without a
  song.

- **Moderation** (switch on "Evening and machine", off at first): no song starts by
  itself. The TV shows who is next, with the background video but without music, and a
  host starts the song with a button on the first page. Another key for the running song
  needs no second tap.

- The player controls (`/skip`, `/pause`, `/volume` ...) now refuse everyone but
  hosts and admins. Upstream only hides the buttons. Without an admin password
  everyone is an admin, as upstream.

- **Marking videos** (player control, hosts and admins only): "Better version
  wanted" keeps the song and asks the website for a better one, for example with
  backing vocals. "Bad version" skips it and hides the video from every list, the
  search and the random queue; it cannot be queued either. The video file stays on
  disk. Works without internet: each mark is a file in
  `~/.local/share/karaoke-sync/marks/` (`PIKARAOKE_MARKS_DIR`) until the NUC sync
  has sent it; the sync writes the blocked videos to `blocked.json` next to it
  (`PIKARAOKE_BLOCKED_FILE`).

- **Song requests**: "Add New" sits in the menu, not in the bar, so guests look at the
  charts and songs first, and a host can switch it off for guests on the requests page.
  Guests search YouTube there, but a found song goes to
  a host first ("Ask the host"); pasting a link is for hosts. Hosts see a banner
  on every page and approve (download and queue under the guest's name) or reject. A
  rejected video is remembered on this machine and cannot be asked for again until a
  host allows it. Kept in `~/.local/share/karaoke-sync/song-requests.json`
  (`PIKARAOKE_REQUESTS_FILE`), with the switch. Hosts download directly. Without an admin password
  everyone is an admin and nothing waits.

- **Menu**: no link to the rankings; the play history stays.

- **Hosts and favorites**: hosts can open the list of every member and queue from it
  (Favorites, "Everyone's lists"), and draw random songs from a list on the queue page.
  The songs run under the list owner's name; what is queued, playing or was sung in
  this session is left out. A guest without an account (the wishes of an event link) has
  a code; a host types it once, then the list is there for all hosts
  (`guest-lists.json`, `PIKARAOKE_GUEST_LISTS_FILE`). Tests:
  `tests/unit/test_host_favorites.py`.

- A video marked as bad cannot be downloaded again here, by nobody.

- **Guests over the internet**: for places without a Wi-Fi everybody can join, a host
  switches from "Wi-Fi" to "Internet" on the page "Evening and machine". The QR code on
  the TV then leads to the party's page on the website. Every 4 seconds the machine asks
  the website for wishes (outgoing HTTPS; address and key from the NUC sync's
  `~/.config/karaoke-sync/config` and `token`, `PIKARAOKE_SYNC_CONFIG`), queues them by
  the host's rules and reports the queue. Nothing can reach this machine from outside.
  Without internet for 45 seconds the TV shows the Wi-Fi address until the website
  answers again. Guests can also search YouTube there, as long as the switch on the
  requests page allows it: this machine searches, and a chosen video waits for a host on
  the requests page. "New code" shuts out everybody who does not scan it. "Internet" stays on for
  the next evenings, each with a new code, until a host switches back; in the morning the
  code changes once nobody has sung for an hour. In the Wi-Fi guests see the YouTube
  search only while the machine reaches the website; otherwise they pick from the songs
  that are here. Kept in
  `~/.local/share/karaoke-sync/internet-party.json` (`PIKARAOKE_PARTY_FILE`).

## Files of the fork

- `pikaraoke/lib/favorites.py`: reading the file, codes, the wrong-code limit
- `pikaraoke/routes/favorites.py`: the routes under `/favorites`
- `pikaraoke/templates/favorites.html`: the page
- `tests/unit/test_favorites.py`
- `pikaraoke/lib/charts.py`, `pikaraoke/routes/charts.py`,
  `pikaraoke/templates/charts.html`, `tests/unit/test_charts.py`
- host password: `lib/admin_auth.py`, `is_host()` in `lib/current_app.py`, the
  gates in `routes/` (admin, controller, home, info, queue, sessions,
  sessions_api) and their templates, `tests/unit/test_host_password.py`
- areas: `area()`, `areas()` in `lib/current_app.py`, `/area/<name>` in
  `routes/admin.py`, the bar and menu in `templates/base.html`; `routes/evening.py`,
  `templates/evening.html`, the grouping in `templates/info.html`
- marking videos: `lib/marks.py`, `tests/unit/test_marks.py`, the routes
  `/mark/...` in `routes/controller.py`, the buttons in `templates/home.html`,
  `hide()` in `lib/song_list.py`, `songs` in `lib/song_manager.py`, the check in
  `QueueManager.enqueue`, the wiring in `karaoke.py`
- song requests: `lib/song_requests.py`, `routes/song_requests.py`,
  `templates/song_requests.html`, `tests/unit/test_song_requests.py`, the guest part
  of `/download` in `routes/search.py`, `templates/search.html`, the banner in
  `templates/base.html`
- event names: `lib/evening_event.py`, the hooks in `lib/play_history_manager.py`
  (`EVENT_SESSION_KEY`), `routes/sessions.py`, `templates/sessions.html`,
  `tests/unit/test_evening_event.py`
- guests over the internet: `lib/internet_party.py`, `tests/unit/test_internet_party.py`,
  `guest_url`, `queue_for_website`, `enqueue_wish` and the QR code in `karaoke.py`,
  `refusal` in `lib/queue_manager.py`, the start in `app.py`, `/evening/guests` in
  `routes/evening.py` with `templates/evening.html`, `/splash/guest_address` in
  `routes/splash.py` with `templates/splash.html` and `static/js/splash.js`
- small hooks: the nav link in `templates/base.html`, the blueprint in
  `app.py`, the endpoint in `tests/conftest.py`, German texts at the end of
  `translations/de_DE/LC_MESSAGES/messages.po`

## Taking a new upstream release

```bash
git fetch upstream --tags
git switch bcn && git switch -c update-<version>
git merge <version>     # conflicts, if any, are in the small hooks above
```

Then open a pull request into `bcn`; CI must be green. The fork does not test on macOS:
its machines run Linux, and the job often found no free runner.
