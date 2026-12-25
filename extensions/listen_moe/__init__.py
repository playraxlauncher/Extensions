"""LISTEN.moe in Playrax: two stations, Japanese and Korean, that play day and night without adverts and without an account. https://listen.moe

The sound is an ordinary stream. What is on is said beside it, over a
websocket of theirs: https://github.com/LISTEN-moe/documentation
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWebSockets import QWebSocket
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import Extension, require, tr
from playrax.api.ui import Card, ToggleRow, button

music = require("music")

ASSETS = Path(__file__).parent / "assets"
#: Each station, by the name it has here: what goes before the names of its stream and of its gateway.
STATIONS = {"jpop": "", "kpop": "kpop/"}
PICTURES = "https://cdn.listen.moe"
#: How long what is on is still followed after somebody has looked at the stations, in milliseconds.
LOOKS = 120_000
#: How long to wait before asking again after the line was cut, in milliseconds: longer each time, up to the last.
AGAIN = (3_000, 8_000, 20_000, 60_000)


def named(one: dict) -> str:
    """The name in letters most people here can read, where there is one."""
    return str(one.get("nameRomaji") or one.get("name") or "")


def song_of(said: dict) -> dict:
    """What a station says is on, as far as it is shown here."""
    song = said.get("song") or {}
    artists, albums = song.get("artists") or [], song.get("albums") or []
    cover = next((f"{PICTURES}/covers/{quote(a['image'])}" for a in albums if a.get("image")), "") or next((f"{PICTURES}/artists/{quote(a['image'])}" for a in artists if a.get("image")), "")
    try:
        began = datetime.fromisoformat(str(said.get("startTime")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        began = 0.0
    return {"song": str(song.get("id") or ""), "title": str(song.get("title") or ""), "roman": str(song.get("titleRomaji") or ""), "by": ", ".join(filter(None, map(named, artists))), "album": named(albums[0]) if albums else "",
            "cover": cover, "began": began, "lasts": float(song.get("duration") or 0), "listeners": int(said.get("listeners") or 0), "event": str((said.get("event") or {}).get("name") or "")}


class Gateway(QObject):
    """The line to one station that says what is on. It is only open while somebody wants to know."""

    changed = Signal()

    def __init__(self, station: str, log):
        super().__init__()
        self.address, self.log = f"wss://listen.moe/{STATIONS[station]}gateway_v2", log
        self.on: dict = {}
        self.wanted = False
        self._tries = 0
        self._socket = QWebSocket("https://listen.moe")
        self._socket.setParent(self)
        self._socket.textMessageReceived.connect(self._heard)
        self._socket.disconnected.connect(self._cut)
        self._beat = QTimer(self)
        self._beat.timeout.connect(lambda: self._socket.sendTextMessage('{"op":9}'))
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
            self._socket.close()

    def _open(self) -> None:
        if self.wanted:
            self._socket.open(QUrl(self.address))

    def _cut(self) -> None:
        self._beat.stop()
        if self.wanted:
            self._again.start(AGAIN[min(self._tries, len(AGAIN) - 1)])
            self._tries += 1

    def _heard(self, words: str) -> None:
        try:
            said = json.loads(words)
            if said.get("op") == 0:
                self._beat.start(max(5_000, int(said["d"]["heartbeat"])))
            elif said.get("op") == 1 and str(said.get("t")).startswith("TRACK_UPDATE"):
                self._tries, self.on = 0, song_of(said["d"])
                self.changed.emit()
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self.log.info("LISTEN.moe said something odd: %r", exc)


class ListenMoe(music.Streamed):
    id, name, icon, order, letter, colour = "listen_moe", "LISTEN.moe", "radio", 58, "LM", "#e0245e"
    searched = False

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
        self.changed.connect(self._follow)

    def settings(self, parent=None):
        """The one thing there is to choose, and the way to their website."""
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)
        card = Card()
        toggle = ToggleRow(tr("listen_moe_roman"), tr("listen_moe_roman_hint"), bool(self.own.config.get("roman")))
        toggle.toggled.connect(self._write_so)
        card.add(toggle)
        lay.addWidget(card)
        row = QHBoxLayout()
        row.addWidget(button("listen.moe", icon_name="external", on_click=lambda: self.own.ui.open_url("https://listen.moe")))
        row.addStretch()
        lay.addLayout(row)
        lay.addStretch()
        return page

    def _write_so(self, on: bool) -> None:
        self.own.config.set("roman", bool(on))
        self.engine.renew(self)
        self.stocked.emit()

    def _title(self, on: dict) -> str:
        return on["roman"] if on.get("roman") and self.own.config.get("roman") else on.get("title", "")

    # ── what is on ──
    def _station(self, station: str):
        on = self.lines[station].on
        said = "  ·  ".join(filter(None, (self._title(on), on.get("by")))) if self._fresh(on) else ""
        return music.Thing(station, "station", tr(f"listen_moe_{station}"), note=said or tr("listen_moe_note"), cover=f"own:{self.id}:{station}", source=self.id)

    @staticmethod
    def _fresh(on: dict) -> bool:
        """Whether that is still what is on. It is old when nobody has listened to the line for a while."""
        return bool(on.get("title")) and time.time() - on["began"] < (on["lasts"] or 600) + 90

    def stations(self) -> list:
        return [self._station(station) for station in STATIONS]

    def live(self, thing):
        on = self.lines[thing.id].on if thing.id in self.lines else {}
        if not self._fresh(on):
            return thing
        return music.Thing(thing.id, "station", self._title(on), on["by"], on["album"], note=tr(f"listen_moe_{thing.id}"), cover=on["cover"] or f"own:{self.id}:{thing.id}", source=self.id,
                           data={k: on[k] for k in ("song", "began", "lasts")})

    def _other_song(self, station: str) -> None:
        self.engine.renew(self)
        self.stocked.emit()

    def _follow(self) -> None:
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
        return self.home()

    def cover(self, ref: str) -> bytes | None:
        file = ASSETS / f"{ref}.png"
        return file.read_bytes() if ref in STATIONS and file.is_file() else None

    # ── playing ──
    def play(self, things, at=0, of=None, *, shuffle=False) -> None:
        """Both of them are in the queue, so that "next" goes from one to the other."""
        some, wanted = self.stations(), things[at].id if things and at < len(things) else ""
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


__all__ = ["Gateway", "ListenMoe", "ListenMoeExtension", "song_of"]
