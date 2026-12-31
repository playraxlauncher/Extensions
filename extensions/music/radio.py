"""Radio stations from all over, through Radio Browser: a list that everybody can add to, without an account. https://www.radio-browser.info"""

from __future__ import annotations

import requests

from .model import Shelf, Thing
from .source import Streamed, Trouble

SERVERS = ("https://all.api.radio-browser.info", "https://de1.api.radio-browser.info", "https://de2.api.radio-browser.info", "https://fi1.api.radio-browser.info")
GENRES = ("pop", "rock", "electronic", "lofi", "jazz", "classical", "hip hop", "ambient", "metal", "indie", "chillout", "soul", "country", "80s", "90s", "soundtrack", "news", "talk")


class Radio(Streamed):
    id, icon, order, letter, colour = "radio", "radio", 60, "R", "#b97f24"

    def __init__(self, hub):
        super().__init__(hub)
        self.name = self.api.tr("music_radio")
        self.about = self.api.tr("music_radio_about")
        self._web = requests.Session()
        self._web.headers["User-Agent"] = "Playrax"
        self._server = 0
        self.read_likes()

    def read_likes(self) -> None:
        self._likes: list[Thing] = [Thing.unpack(t) for t in self.api.storage.load("stations.json", []) or []]
        self.stocked.emit()

    def _ask(self, path: str, **wanted):
        for turn in range(len(SERVERS)):
            n = (self._server + turn) % len(SERVERS)
            try:
                answer = self._web.get(f"{SERVERS[n]}/json/{path}", params=wanted, timeout=8)
                answer.raise_for_status()
                self._server = n
                return answer.json()
            except (requests.RequestException, ValueError) as exc:
                self.api.log.info("%s does not answer: %s", SERVERS[n], exc)
        raise Trouble(self.api.tr("music_unreachable", name="Radio Browser"))

    def _stations(self, **wanted) -> list[Thing]:
        out, seen = [], set()
        for s in self._ask("stations/search", **{"hidebroken": "true", "order": "clickcount", "reverse": "true", "limit": 60, **wanted}):
            name, address = " ".join(str(s.get("name") or "").split()), s.get("url_resolved") or s.get("url")
            if not name or not address or address in seen:
                continue
            seen.add(address)
            about = [str(s.get("countrycode") or ""), str(s.get("tags") or "").split(",")[0].strip(), f"{s['bitrate']} kbit/s" if s.get("bitrate") else ""]
            out.append(Thing(str(s["stationuuid"]), "station", name, "  ·  ".join(filter(None, about)), cover=str(s.get("favicon") or ""), source=self.id, data={"url": address}))
        return out

    def home(self) -> list[Shelf]:
        genres = [Thing(f"tag:{g}", "folder", g.capitalize(), source=self.id) for g in GENRES]
        out = [Shelf(self.api.tr("music_stations_liked"), list(self._likes)), Shelf(self.api.tr("music_stations_popular"), self._stations(limit=28)), Shelf(self.api.tr("music_genres"), genres),
               Shelf(self.api.tr("music_countries"), [Thing("countries", "folder", self.api.tr("music_countries"), source=self.id)])]
        return [s for s in out if s.things]

    def library(self) -> list[Shelf]:
        return [Shelf(self.api.tr("music_stations_liked"), list(self._likes))] if self._likes else []

    def open(self, thing: Thing) -> list[Shelf]:
        kind, _colon, what = thing.id.partition(":")
        if kind == "countries":
            found = [c for c in self._ask("countries", order="stationcount", reverse="true", hidebroken="true") if c.get("iso_3166_1") and c.get("stationcount", 0) >= 10]
            return [Shelf("", [Thing(f"land:{c['iso_3166_1']}", "folder", c["name"], note=self.api.tr("music_stations", count=c["stationcount"]), source=self.id) for c in found])]
        return [Shelf("", self._stations(tag=what, limit=100) if kind == "tag" else self._stations(countrycode=what, limit=100))]

    def search(self, words: str) -> list[Shelf]:
        found = self._stations(name=words)
        return [Shelf(self.api.tr("music_radio"), found)] if found else []

    def address(self, thing: Thing) -> str:
        return str(thing.data.get("url") or "")

    def heard(self, thing: Thing, seconds: float, *, ended: bool) -> None:
        if not seconds:                                  # what is listened to there is how it knows what is popular
            self.api.jobs.run_async(self._web.get, f"{SERVERS[self._server]}/json/url/{thing.id}", timeout=8, on_error=lambda _exc: None)

    def can_like(self, thing: Thing) -> bool:
        return thing.kind == "station"

    def liked(self, thing: Thing) -> bool:
        return any(t.id == thing.id for t in self._likes)

    def like(self, thing: Thing, on: bool) -> None:
        self._likes = [t for t in self._likes if t.id != thing.id]
        if on:
            self._likes.insert(0, thing)
        self.api.storage.save("stations.json", [t.pack() for t in self._likes])
        self.stocked.emit()


__all__ = ["Radio"]
