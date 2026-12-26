"""Music from a server of one's own that speaks Subsonic: Navidrome, and Gonic, Airsonic, Funkwhale, Nextcloud Music and others.

https://www.subsonic.org/pages/api.jsp and https://opensubsonic.netlify.app
"""

from __future__ import annotations

import hashlib
import secrets
from urllib.parse import urlencode

from playrax.api import Extension, require, tr

music = require("music")

#: What a server answers when it is the account that is wrong.
WRONG = (40, 41, 42, 43, 44, 50)


class Navidrome(music.Server):
    id, name, icon, order, letter, colour = "navidrome", "Navidrome", "globe", 30, "N", "#2f7fd6"
    example = "http://192.168.1.20:4533"

    def __init__(self, hub, api):
        super().__init__(hub, api)
        self.about = tr("navidrome_about")

    # ── the account ──
    def sign_in(self, address: str, user: str, password: str) -> dict:
        salt = secrets.token_hex(8)
        account = {"address": address, "user": user, "salt": salt, "token": hashlib.md5((password + salt).encode()).hexdigest()}
        said = self._ask("ping", account=account)
        return {**account, "kind": str(said.get("type") or "")}

    def ask_who(self) -> None:
        self._ask("ping")

    def _known(self, account: dict) -> dict:
        return {"u": account["user"], "t": account["token"], "s": account["salt"], "v": "1.16.1", "c": "Playrax", "f": "json"}

    def _ask(self, what: str, account: dict | None = None, **wanted) -> dict:
        account = account or self.account
        if not account:
            raise music.Trouble(tr("music_signed_out"))
        answer = self.fetch("GET", f"{account['address']}/rest/{what}.view", params={**self._known(account), **wanted})
        try:
            said = answer.json()["subsonic-response"]
        except (ValueError, KeyError, TypeError):
            raise music.Trouble(tr("navidrome_not_one")) from None
        if said.get("status") != "ok":
            error = said.get("error") or {}
            if error.get("code") in WRONG:
                if account is self.account:
                    self.lost()
                raise self.refused(tr("music_wrong_password") if error["code"] == 40 else str(error.get("message") or tr("music_wrong_password")))
            raise music.Trouble(str(error.get("message") or tr("music_unreachable", name=self.name)))
        return said

    # ── what is there ──
    def _art(self, one: dict) -> str:
        return f"own:{self.id}:{one['coverArt']}" if one.get("coverArt") else ""

    def _track(self, s: dict):
        self._likes[str(s["id"])] = bool(s.get("starred"))
        by = s.get("displayArtist") or ", ".join(a["name"] for a in s.get("artists") or [] if a.get("name")) or s.get("artist") or ""
        return music.Thing(str(s["id"]), "track", s.get("title") or "?", by, s.get("album") or "", self._art(s), float(s.get("duration") or 0), source=self.id)

    def _album(self, a: dict):
        return music.Thing(str(a["id"]), "album", a.get("name") or a.get("title") or "?", a.get("displayArtist") or a.get("artist") or "", cover=self._art(a), note=str(a.get("year") or ""), source=self.id)

    def _artist(self, a: dict):
        return music.Thing(str(a["id"]), "artist", a.get("name") or "?", cover=self._art(a), note=tr("navidrome_albums", count=a["albumCount"]) if a.get("albumCount") else "", source=self.id)

    def _albums(self, kind: str, size: int = 14) -> list:
        return [self._album(a) for a in self._ask("getAlbumList2", type=kind, size=size).get("albumList2", {}).get("album", [])]

    def _artists(self) -> list:
        return [self._artist(a) for letter in self._ask("getArtists").get("artists", {}).get("index", []) for a in letter.get("artist", [])]

    def _playlists(self) -> list:
        return [music.Thing(str(p["id"]), "playlist", p.get("name") or "?", cover=self._art(p), note=music.songs(int(p.get("songCount") or 0)), source=self.id)
                for p in self._ask("getPlaylists").get("playlists", {}).get("playlist", [])]

    def _starred(self) -> list:
        return [self._track(s) for s in self._ask("getStarred2").get("starred2", {}).get("song", [])]

    def _more(self, words: str, id: str):
        return music.Thing(id, "folder", words, source=self.id)

    def home(self):
        liked, lists, recent, new, often, some, artists = self.at_once(
            self._starred, self._playlists, *(lambda k=k: self._albums(k) for k in ("recent", "newest", "frequent", "random")), self._artists)
        likes = [music.Thing("all:liked", "playlist", tr("music_liked"), cover=liked[0].cover, note=music.songs(len(liked)), source=self.id)] if liked else []
        out = [music.Shelf(tr("music_playlists"), [*likes, *lists]), music.Shelf(tr("navidrome_recent"), recent), music.Shelf(tr("music_new"), new, self._more(tr("music_new"), "all:newest")),
               music.Shelf(tr("navidrome_often"), often), music.Shelf(tr("navidrome_some"), some, self._more(tr("music_albums"), "all:alphabeticalByName")),
               music.Shelf(tr("music_artists"), artists[:14], self._more(tr("music_artists"), "all:artists") if len(artists) > 14 else None)]
        return [s for s in out if s.things]

    def library(self):
        liked, lists, albums, artists = self.at_once(self._starred, self._playlists, lambda: self._albums("alphabeticalByName", 500), self._artists)
        likes = [music.Thing("all:liked", "playlist", tr("music_liked"), cover=liked[0].cover, note=music.songs(len(liked)), source=self.id)] if liked else []
        out = [music.Shelf(tr("music_playlists"), [*likes, *lists]), music.Shelf(tr("music_albums"), albums), music.Shelf(tr("music_artists"), artists), music.Shelf(tr("music_all_songs"), liked)]
        return [s for s in out if s.things]

    def open(self, thing):
        if thing.id == "all:liked":
            return [music.Shelf("", self._starred())]
        if thing.id == "all:artists":
            return [music.Shelf("", self._artists())]
        if thing.id.startswith("all:"):
            return [music.Shelf("", self._albums(thing.id[4:], 500))]
        if thing.kind == "album":
            return [music.Shelf("", [self._track(s) for s in self._ask("getAlbum", id=thing.id).get("album", {}).get("song", [])])]
        if thing.kind == "playlist":
            return [music.Shelf("", [self._track(s) for s in self._ask("getPlaylist", id=thing.id).get("playlist", {}).get("entry", [])])]
        if thing.kind == "artist":
            albums = [self._album(a) for a in self._ask("getArtist", id=thing.id).get("artist", {}).get("album", [])]
            try:                                         # the server may have to ask somewhere else for these, or not know
                top = [self._track(s) for s in self._ask("getTopSongs", artist=thing.title, count=10).get("topSongs", {}).get("song", [])]
            except music.Trouble:
                top = []
            return [s for s in (music.Shelf(tr("navidrome_top"), top), music.Shelf(tr("music_albums"), sorted(albums, key=lambda a: a.note, reverse=True))) if s.things]
        return []

    def search(self, words: str):
        said = self._ask("search3", query=words, songCount=40, albumCount=14, artistCount=14).get("searchResult3", {})
        out = [music.Shelf(tr("music_all_songs"), [self._track(s) for s in said.get("song", [])]), music.Shelf(tr("music_albums"), [self._album(a) for a in said.get("album", [])]),
               music.Shelf(tr("music_artists"), [self._artist(a) for a in said.get("artist", [])])]
        return [s for s in out if s.things]

    def cover(self, ref: str) -> bytes | None:
        if not self.account:
            return None
        answer = self.fetch("GET", f"{self.account['address']}/rest/getCoverArt.view", params={**self._known(self.account), "id": ref, "size": 600})
        return answer.content if answer.ok and answer.headers.get("Content-Type", "").startswith("image/") else None

    # ── playing ──
    def address(self, thing) -> str:
        return f"{self.account['address']}/rest/stream.view?{urlencode({**self._known(self.account), 'id': thing.id})}" if self.account else ""

    def heard(self, thing, seconds: float, *, ended: bool) -> None:
        """It counts as heard after half of it, or after four minutes, as everywhere."""
        if thing.kind == "track" and self.account and (not seconds or ended or seconds >= min(240.0, (thing.seconds or 480) / 2)):
            self.own.jobs.run_async(self._ask, "scrobble", id=thing.id, submission="true" if seconds else "false", on_error=lambda _exc: None)

    def put_like(self, thing, on: bool) -> None:
        self._ask("star" if on else "unstar", id=thing.id)


class NavidromeExtension(Extension):
    def activate(self) -> None:
        def make(hub):
            self.source = Navidrome(hub, self.api)
            return self.source
        self._make = make
        music.add(make)
        self.api.ui.settings_page("Navidrome", lambda parent: self.source.settings(parent), icon=self.api.ui.mark(Navidrome.letter, Navidrome.colour), id="navidrome")

    def deactivate(self) -> None:
        music.remove("navidrome", self._make)


__all__ = ["Navidrome", "NavidromeExtension"]
