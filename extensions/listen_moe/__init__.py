"""LISTEN.moe in Playrax: two stations, Japanese and Korean, that play day and night without adverts and without an account. https://listen.moe

The sound is an ordinary stream. What is on is said beside it, over a
websocket of theirs: https://github.com/LISTEN-moe/documentation
Whoever has an account can give hearts, and ask for a song: :mod:`.account`.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests
from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWebSockets import QWebSocket

from playrax.api import Extension, require, tr

from .account import Account, SignedOut

music = require("music")

ASSETS = Path(__file__).parent / "assets"
#: Each station, by the name it has here: what goes before the names of its stream and of its gateway.
STATIONS = {"jpop": "", "kpop": "kpop/"}
PICTURES = "https://cdn.listen.moe"
#: Where a cover is looked for that LISTEN.moe does not have. Only the names of the song and its artist are sent.
CATALOGUE = "https://itunes.apple.com/search"
#: How long what is on is still followed after somebody has looked at the stations, in milliseconds.
LOOKS = 120_000
#: How long to wait before asking again after the line was cut, in milliseconds: longer each time, up to the last.
AGAIN = (3_000, 8_000, 20_000, 60_000)
#: How many heartbeats may go unanswered before the line is taken for dead. Nothing says so when it is.
SILENT = 2.5
#: How long after a song should have ended the next one may be announced, in seconds, before it is asked for.
OVERDUE = 20.0
#: How many seconds of music the stream sends at once. What is heard is behind by as much, and so is what is shown.
AHEAD = 5.0
#: How many of the songs before are kept, for whoever hears the station a little later.
KEPT_SONGS = 6
#: How long the hearts are believed before they are looked up again, in seconds.
BELIEVED = 1800.0


def named(one: dict) -> str:
    """The name in letters most people here can read, where there is one."""
    return str(one.get("nameRomaji") or one.get("name") or "")


def picture_of(song: dict) -> str:
    return next((f"{PICTURES}/covers/{quote(a['image'])}" for a in song.get("albums") or [] if a.get("image")), "") or next((f"{PICTURES}/artists/{quote(a['image'])}" for a in song.get("artists") or [] if a.get("image")), "")


def began_at(said: str, lasts: float, now: float) -> float:
    """When a song has begun. What they call ``startTime`` is when it *ends*. Should they ever put that right, it is
    taken for what it says: a song that is on cannot have been over for longer than it lasts."""
    try:
        ends = datetime.fromisoformat(said.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return now
    began = ends - lasts
    if lasts and now - began > lasts + 45 and 0 <= now - ends <= lasts:
        began = ends
    return min(now, began)


def song_of(said: dict) -> dict:
    """What a station says is on, as far as it is shown here."""
    song = said.get("song") or {}
    artists, albums, cover = song.get("artists") or [], song.get("albums") or [], picture_of(song)
    began = began_at(str(said.get("startTime")), float(song.get("duration") or 0), time.time())
    names = list(filter(None, (str(a.get(k) or "") for a in artists for k in ("name", "nameRomaji"))))
    return {"album_cover": any(a.get("image") for a in albums), "names": names, "song": str(song.get("id") or ""), "title": str(song.get("title") or ""), "roman": str(song.get("titleRomaji") or ""), "by": ", ".join(filter(None, map(named, artists))), "album": named(albums[0]) if albums else "",
            "cover": cover, "began": began, "lasts": float(song.get("duration") or 0), "listeners": int(said.get("listeners") or 0), "event": str((said.get("event") or {}).get("name") or "")}


def plain(words: str) -> str:
    """A name without what one catalogue writes another way than the next."""
    return re.sub(r"[^\w]", "", re.sub(r"[(\[~].*?[)\]~]", "", unicodedata.normalize("NFKC", words or "").casefold()))


def look_up(title: str, roman: str, names: list[str]) -> tuple[str, float]:
    """The address of a song's cover in Apple's catalogue, and how long the song is, or nothing. On a worker.
    It has to be that song by that artist: a wrong cover is worse than none."""
    if not title or not names:
        return "", 0.0
    answer = requests.get(CATALOGUE, params={"term": f"{names[0]} {title}", "country": "JP", "media": "music", "entity": "song", "limit": 8}, headers={"User-Agent": "Playrax"}, timeout=12)
    answer.raise_for_status()
    titles, by = {plain(title), plain(roman)} - {""}, [n for n in map(plain, names) if n]
    for one in answer.json().get("results") or []:
        who = plain(str(one.get("artistName")))
        if plain(str(one.get("trackName"))) in titles and who and any(n in who or who in n for n in by) and one.get("artworkUrl100"):
            return str(one["artworkUrl100"]).replace("100x100", "600x600"), round(float(one.get("trackTimeMillis") or 0) / 1000)
    return "", 0.0


class Gateway(QObject):
    """The line to one station that says what is on. It is only open while somebody wants to know."""

    changed = Signal()

    def __init__(self, station: str, log):
        super().__init__()
        self.address, self.log = f"wss://listen.moe/{STATIONS[station]}gateway_v2", log
        self.on: dict = {}                               # what the station sends now
        self.songs: list[dict] = []                      # that and the ones before it, the newest last
        self.wanted = False
        self._tries = 0
        self._heard_at, self._answers = 0.0, False       # when it last said anything, and whether it answers heartbeats
        self._socket = QWebSocket("https://listen.moe")
        self._socket.setParent(self)
        self._socket.textMessageReceived.connect(self._heard)
        self._socket.disconnected.connect(self._cut)
        self._beat = QTimer(self)
        self._beat.timeout.connect(self._pulse)
        self._due = QTimer(self)                         # for a song that should have been announced by now
        self._due.setSingleShot(True)
        self._due.timeout.connect(self._anew)
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.timeout.connect(self._open)

    def want(self, on: bool) -> None:
        if on == self.wanted:
            return
        self.wanted, self._tries = on, 0
        if on:
            self._open()
        else:
            self._again.stop()
            self._beat.stop()
            self._due.stop()
            self._socket.close()

    def _open(self) -> None:
        if self.wanted:
            self._heard_at = time.monotonic()
            self._socket.open(QUrl(self.address))

    def _pulse(self) -> None:
        if self._answers and time.monotonic() - self._heard_at > self._beat.interval() / 1000 * SILENT:
            self.log.info("LISTEN.moe does not answer any more")
            self._anew()
        else:
            self._socket.sendTextMessage('{"op":9}')

    def _anew(self) -> None:
        """Hang up and call again: whoever does is told what is on."""
        self._beat.stop()
        self._tries = 0
        self._socket.abort()                             # and what follows from that is in _cut

    def at(self, moment: float) -> dict:
        """The song that was sent at a moment."""
        return next((one for one in reversed(self.songs) if one["began"] <= moment), self.songs[0] if self.songs else {})

    def _cut(self) -> None:
        self._beat.stop()
        self._due.stop()
        if self.wanted:
            self._again.start(AGAIN[min(self._tries, len(AGAIN) - 1)])
            self._tries += 1

    def _heard(self, words: str) -> None:
        self._heard_at = time.monotonic()
        try:
            said = json.loads(words)
            if said.get("op") == 10:
                self._answers = True
            elif said.get("op") == 0:
                self._beat.start(max(5_000, int(said["d"]["heartbeat"])))
            elif said.get("op") == 1 and str(said.get("t")).startswith("TRACK_UPDATE"):
                self._tries, self.on = 0, song_of(said["d"])
                self.songs = [*(one for one in self.songs if one["began"] < self.on["began"] - 1 and (one["song"], one["title"]) != (self.on["song"], self.on["title"])), self.on][-KEPT_SONGS:]
                left = self.on["began"] + self.on["lasts"] - time.time() if self.on["lasts"] else 600.0
                self._due.start(round(max(OVERDUE, left + OVERDUE) * 1000))
                self.changed.emit()
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self.log.info("LISTEN.moe said something odd: %r", exc)


class ListenMoe(music.Streamed):
    id, name, icon, order, letter, colour = "listen_moe", "LISTEN.moe", "radio", 58, "LM", "#e0245e"
    searched = False
    ahead = AHEAD

    def __init__(self, hub, api):
        super().__init__(hub)
        self.own = api
        self.about = tr("listen_moe_about")
        self.lines = {station: Gateway(station, api.log) for station in STATIONS}
        for station, line in self.lines.items():
            line.changed.connect(lambda station=station: self._other_song(station))
        self._looked = QTimer(self)
        self._looked.setSingleShot(True)
        self._looked.setInterval(LOOKS)
        self._looked.timeout.connect(self._follow)
        self._later = QTimer(self)                       # the next song is announced before it is heard
        self._later.setSingleShot(True)
        self._later.timeout.connect(lambda: self._other_song(""))
        self._found: dict[str, tuple[str, float]] = {}   # covers and lengths from elsewhere, by song; nothing where there is none
        self.changed.connect(self._follow)
        self.account = Account(api)
        self._hearts: dict[str, dict[str, dict]] = {}           # by station, the songs with a heart
        self._hearts_at = -1e9

    def settings(self, parent=None):
        from .page import Settings
        return Settings(self, parent)

    def write_so(self, on: bool) -> None:
        self.own.config.set("roman", bool(on))
        self.engine.renew(self)
        self.stocked.emit()

    def _title(self, on: dict) -> str:
        return on["roman"] if on.get("roman") and self.own.config.get("roman") else on.get("title", "")

    # ── an account ──
    accounts = True

    @property
    def door(self) -> str:
        return tr("listen_moe_door")

    @property
    def who_is(self) -> str:
        return self.account.name if self.account else ""

    def ways(self) -> list:
        return [] if self.account else [(tr("music_sign_in"), "user", getattr(self, "come_in", None) or (lambda: self.own.ui.open_settings(f"ext:{self.own.id}:{self.id}")))]

    def enter(self, user: str, password: str, done, *, waits: str = "", code: str = "") -> None:
        """Sign in. ``done`` is told ``("in")``, ``("code", what it is to be sent with)`` or ``("wrong", why)``."""
        def work():
            return ("in", self.account.code(waits, code, user)) if waits else self.account.sign_in(user, password)

        def good(said) -> None:
            how, what = said
            if how == "in":
                self.account.keep(what)
                self.found()
                self._look_up(True)
                self.stocked.emit()
            done(how, what["token"] if how == "code" else "")
        self.own.jobs.run_async(work, on_done=good, on_error=lambda exc: done("wrong", str(exc) if isinstance(exc, music.Trouble) else tr("music_unreachable", name=self.name)))

    def leave(self) -> None:
        self.account.keep({})
        self._hearts, self._hearts_at = {}, -1e9
        self.found()
        self.engine.renew(self)
        self.stocked.emit()

    def check(self) -> None:
        if self.account:
            self.own.jobs.run_async(self.account.check, on_error=self._wrong)

    def _wrong(self, exc: Exception) -> None:
        if isinstance(exc, SignedOut):
            self.lost()

    def _look_up(self, now: bool = False) -> None:
        """Which songs have a heart."""
        if not self.account or not now and time.monotonic() - self._hearts_at < BELIEVED:
            return
        self._hearts_at = time.monotonic()

        def came(some: dict) -> None:
            self._hearts = some
            self.engine.renew(self)
            self.stocked.emit()
        self.own.jobs.run_async(lambda: {station: {str(s["id"]): s for s in self.account.favourites(station == "kpop")} for station in STATIONS}, on_done=came, on_error=self._wrong)

    @staticmethod
    def _which(thing) -> tuple[str, str]:
        """The station and the song a thing is about."""
        return (thing.id, str(thing.data.get("song") or "")) if thing.kind == "station" else (str(thing.data.get("station") or ""), str(thing.data.get("song") or ""))

    def can_like(self, thing) -> bool:
        return bool(self.account and self._which(thing)[1])

    def liked(self, thing):
        station, song = self._which(thing)
        return song in self._hearts.get(station, {}) if self.can_like(thing) else None

    def like(self, thing, on: bool) -> None:
        station, song = self._which(thing)
        if not song or not self.account or on == (song in self._hearts.get(station, {})):
            return
        some = self._hearts.setdefault(station, {})
        was = some.get(song)
        if on:
            some[song] = {"id": int(song), "title": thing.title, "duration": thing.data.get("lasts") or thing.seconds, "artists": [{"name": thing.by}] if thing.by else [], "albums": [], "cover": thing.cover}
        else:
            some.pop(song, None)

        def failed(exc: Exception) -> None:
            some.pop(song, None) if on else some.__setitem__(song, was)
            self._wrong(exc)
            self.hub.said.emit(str(exc) if isinstance(exc, music.Trouble) else tr("music_unreachable", name=self.name))
            self.engine.renew(self)
            self.stocked.emit()
        self.own.jobs.run_async(self.account.turn, int(song), on_done=lambda _n: self._look_up(True), on_error=failed)
        self.stocked.emit()

    def _song(self, station: str, song: dict):
        title = song.get("titleRomaji") if self.own.config.get("roman") and song.get("titleRomaji") else song.get("title")
        albums = song.get("albums") or []
        return music.Thing(f"{station}:{song['id']}", "track", str(title or "?"), ", ".join(filter(None, map(named, song.get("artists") or []))), named(albums[0]) if albums else "", song.get("cover") or picture_of(song) or f"own:{self.id}:{station}",
                           float(song.get("duration") or 0), source=self.id, data={"song": str(song["id"]), "station": station})

    def _request(self, thing) -> None:
        """A single song cannot be started on a station, only asked for: it comes when it is its turn."""
        station, song = self._which(thing)

        def failed(exc: Exception) -> None:
            self._wrong(exc)
            self.hub.said.emit(str(exc) if isinstance(exc, music.Trouble) else tr("music_unreachable", name=self.name))
        self.own.jobs.run_async(self.account.request, int(song), station == "kpop", on_done=lambda _n: self.hub.said.emit(tr("listen_moe_requested", title=thing.title)), on_error=failed)

    # ── what is on ──
    def _station(self, station: str):
        on = self.lines[station].on
        said = "  ·  ".join(filter(None, (self._title(on), on.get("by")))) if self._fresh(on) else ""
        return music.Thing(station, "station", tr(f"listen_moe_{station}"), note=said or tr("listen_moe_note"), cover=f"own:{self.id}:{station}", source=self.id)

    @staticmethod
    def _fresh(on: dict, late: float = 0.0) -> bool:
        """Whether that is still what is on. It is old when nobody has listened to the line for a while."""
        return bool(on.get("title")) and time.time() - late - on["began"] < (on["lasts"] or 600) + 90

    def _cover_of(self, on: dict) -> str:
        """LISTEN.moe has no cover for many of its older songs. Apple's catalogue, which anybody can ask, often does."""
        return on["cover"] if on.get("album_cover") else self._elsewhere(on)[0] or on["cover"]

    def _lasts(self, on: dict) -> float:
        """Nor does it know how long all of its songs are. One in thirteen of the Japanese ones had no length, and no bar with it."""
        return on["lasts"] or self._elsewhere(on)[1]

    def _elsewhere(self, on: dict) -> tuple[str, float]:
        if not self.own.config.get("covers", True):
            return "", 0.0
        key = on["song"] or on["title"]
        if key not in self._found:
            self._found[key] = ("", 0.0)

            def came(said: tuple[str, float]) -> None:
                self._found[key] = said
                if any(said):
                    self.engine.renew(self)
                    self.stocked.emit()
            self.own.jobs.run_async(look_up, on["title"], on.get("roman", ""), on.get("names") or [], on_done=came, on_error=lambda exc: self.own.log.info("nothing from elsewhere: %s", type(exc).__name__))
        return self._found[key]

    def stations(self) -> list:
        return [self._station(station) for station in STATIONS]

    def live(self, thing):
        line = self.lines.get(thing.id)
        late = self.late
        on = line.at(time.time() - late) if line is not None else {}
        if line is not None and line.on and line.on is not on:       # the song that is heard is still the one before
            self._later.start(round(max(0.2, line.on["began"] + late - time.time()) * 1000) + 100)
        if not self._fresh(on, late):
            return thing
        return music.Thing(thing.id, "station", self._title(on), on["by"], on["album"], note=tr(f"listen_moe_{thing.id}"), cover=self._cover_of(on) or f"own:{self.id}:{thing.id}", source=self.id,
                           data={"song": on["song"], "began": on["began"], "lasts": self._lasts(on)})

    def _other_song(self, station: str) -> None:
        self.engine.renew(self)
        self.stocked.emit()

    def _follow(self) -> None:
        if self.mine and self.now.playing:
            self._look_up()
        self._listen()

    def _listen(self) -> None:
        """Have the line open of what plays, and of both while somebody is looking at them."""
        plays = self.engine.track.id if self.mine and self.engine.track is not None and self.now.playing else ""
        for station, line in self.lines.items():
            line.want(station == plays or self._looked.isActive())

    def looked_at(self) -> None:
        self._looked.start()
        self._follow()

    # ── asking ──
    def home(self) -> list:
        return [music.Shelf(tr("listen_moe_stations"), self.stations())]

    def library(self) -> list:
        """The stations, and the songs with a heart. A worker asks for it."""
        if self.account and time.monotonic() - self._hearts_at > 60:
            try:
                self._hearts = {station: {str(s["id"]): s for s in self.account.favourites(station == "kpop")} for station in STATIONS}
                self._hearts_at = time.monotonic()
            except SignedOut:
                self.lost()
            except music.Trouble as exc:
                self.own.log.info("the hearts did not come: %s", exc)
        out = self.home()
        for station in STATIONS:
            some = [self._song(station, s) for s in list(self._hearts.get(station, {}).values())] if self.account else []
            if some:
                out.append(music.Shelf(tr("listen_moe_hearts", station=tr(f"listen_moe_{station}")), some))
        return out

    def cover(self, ref: str) -> bytes | None:
        file = ASSETS / f"{ref}.png"
        return file.read_bytes() if ref in STATIONS and file.is_file() else None

    # ── playing ──
    def play(self, things, at=0, of=None, *, shuffle=False) -> None:
        """Both of them are in the queue, so that "next" goes from one to the other."""
        first = things[at] if things and at < len(things) else None
        if first is not None and first.kind == "track":
            self._request(first)
            station = first.data.get("station")
            if self.mine and self.now.playing and self.engine.track is not None and self.engine.track.id == station:
                return
            first = self._station(station)
        some, wanted = self.stations(), first.id if first is not None else ""
        super().play(some, next((i for i, one in enumerate(some) if one.id == wanted), 0))

    def address(self, thing) -> str:
        # Theirs in Ogg begin anew with every song, which players stumble over. This one goes on.
        return f"https://listen.moe/{STATIONS[thing.id]}fallback" if thing.id in STATIONS else ""

    def next(self) -> None:
        self._other(1)

    def previous(self) -> None:
        self._other(-1)

    def _other(self, way: int) -> None:
        if self.mine and self.engine.track is not None:
            some = list(STATIONS)
            self.play([self._station(some[(some.index(self.engine.track.id) + way) % len(some)])])

    def close(self) -> None:
        self._looked.stop()
        self._later.stop()
        for line in self.lines.values():
            line.want(False)
        super().close()


class ListenMoeExtension(Extension):
    def activate(self) -> None:
        self._make = lambda hub: ListenMoe(hub, self.api)
        music.add(self._make)
        self.api.ui.settings_page(ListenMoe.name, lambda parent: music.source(ListenMoe.id).settings(parent), icon=self.api.ui.mark(ListenMoe.letter, ListenMoe.colour), id=ListenMoe.id)

    def deactivate(self) -> None:
        music.remove(ListenMoe.id, self._make)


__all__ = ["Gateway", "ListenMoe", "ListenMoeExtension", "began_at", "song_of"]
