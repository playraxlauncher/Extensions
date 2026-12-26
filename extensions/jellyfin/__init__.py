"""The music on a Jellyfin server. https://api.jellyfin.org"""

from __future__ import annotations

import platform
import time
import uuid
from urllib.parse import quote, urlencode

import shiboken6

from playrax.api import Extension, require, tr
from playrax.api.ui import button

music = require("music")

TICKS = 10_000_000                                # of its clock, in a second
#: How long somebody has to enter a code on another device, in seconds.
PATIENCE = 300


class Jellyfin(music.Server):
    id, name, icon, order, letter, colour = "jellyfin", "Jellyfin", "globe", 35, "J", "#8d4fc0"
    example = "http://192.168.1.20:8096"

    def __init__(self, hub, api):
        super().__init__(hub, api)
        self.about = tr("jellyfin_about")
        self.device = str(self.account.get("device") or uuid.uuid4().hex)
        self._reported = ""

    # ── the account ──
    def _head(self, token: str = "") -> dict:
        said = f'MediaBrowser Client="Playrax", Device="{quote(platform.system())}", DeviceId="{self.device}", Version="{self.own.version}"'
        return {"Authorization": f'{said}, Token="{token}"' if token else said}

    def _ask(self, what: str, method: str = "GET", *, address: str = "", token: str | None = None, body: dict | None = None, **wanted):
        address = address or self.account.get("address", "")
        if not address:
            raise music.Trouble(tr("music_signed_out"))
        answer = self.fetch(method, f"{address}/{what}", params=wanted, json=body, headers=self._head(self.account.get("token", "") if token is None else token))
        if answer.status_code in (401, 403):
            if token is None:                            # it was the token that was kept
                self.lost(tr("jellyfin_again"))
            raise self.refused(tr("music_wrong_password") if token == "" else tr("jellyfin_again"))
        if not answer.ok:
            raise music.Trouble(tr("jellyfin_not_one") if token == "" else tr("music_unreachable", name=self.name))
        if not answer.content:
            return None
        try:
            return answer.json()
        except ValueError:
            raise music.Trouble(tr("jellyfin_not_one")) from None

    def ask_who(self) -> None:
        self._ask("Users/Me")

    def _account(self, address: str, said) -> dict:
        try:
            return {"address": address, "user": said["User"]["Name"], "id": said["User"]["Id"], "token": said["AccessToken"], "device": self.device}
        except (KeyError, TypeError):
            raise music.Trouble(tr("jellyfin_not_one")) from None

    def sign_in(self, address: str, user: str, password: str) -> dict:
        return self._account(address, self._ask("Users/AuthenticateByName", "POST", address=address, token="", body={"Username": user, "Pw": password}))

    def code(self, address: str) -> tuple[str, str, str]:
        """``(address, code, secret)`` for signing in without a password: the code is entered where somebody is signed in already."""
        trouble = music.Trouble(tr("music_no_address"))
        for one in music.addresses(address):
            try:
                said = self._ask("QuickConnect/Initiate", "POST", address=one, token="")
                return one, str(said["Code"]), str(said["Secret"])
            except music.Trouble as exc:
                trouble = music.Trouble(tr("jellyfin_no_code")) if getattr(exc, "refused", False) else exc
        raise trouble

    def wait_for_code(self, address: str, secret: str, wanted) -> dict:
        until = time.monotonic() + PATIENCE
        while wanted() and time.monotonic() < until:
            if self._ask("QuickConnect/Connect", address=address, token="", secret=secret).get("Authenticated"):
                return self._account(address, self._ask("Users/AuthenticateWithQuickConnect", "POST", address=address, token="", body={"Secret": secret}))
            time.sleep(2)
        raise music.Trouble(tr("jellyfin_late"))

    def leave(self) -> None:
        old = dict(self.account)
        super().leave()
        if old:                                          # it need not go on knowing this device
            self.own.jobs.run_async(self._ask, "Sessions/Logout", "POST", address=old["address"], token=old["token"], on_error=lambda _exc: None)

    # ── what is there ──
    def _items(self, kinds: str, what: str = "Items", **wanted) -> list:
        asked = {"userId": self.account.get("id", ""), "limit": 14, "enableTotalRecordCount": "false", **({"includeItemTypes": kinds, "recursive": "true"} if what == "Items" else {}), **wanted}
        return [t for t in map(self._thing, (self._ask(what, **asked) or {}).get("Items", [])) if t is not None]

    def _thing(self, i: dict):
        kind = {"Audio": "track", "MusicAlbum": "album", "MusicArtist": "artist", "Playlist": "playlist"}.get(i.get("Type", ""))
        if kind is None or kind == "playlist" and i.get("MediaType") not in (None, "", "Unknown", "Audio"):
            return None
        whose = i["Id"] if (i.get("ImageTags") or {}).get("Primary") else i.get("AlbumId") if i.get("AlbumPrimaryImageTag") else ""
        cover = f"own:{self.id}:{whose}" if whose else ""
        by = ", ".join(i.get("Artists") or []) or i.get("AlbumArtist") or ""
        if kind == "track":
            self._likes[i["Id"]] = bool((i.get("UserData") or {}).get("IsFavorite"))
        note = {"album": str(i.get("ProductionYear") or ""), "playlist": music.songs(i["ChildCount"]) if i.get("ChildCount") else ""}.get(kind, "")
        return music.Thing(i["Id"], kind, i.get("Name") or "?", by if kind in ("track", "album") else "", i.get("Album") or "", cover, (i.get("RunTimeTicks") or 0) / TICKS if kind == "track" else 0.0, note, self.id)

    def _more(self, words: str, id: str):
        return music.Thing(id, "folder", words, source=self.id)

    def home(self):
        new = {"sortBy": "DateCreated", "sortOrder": "Descending"}
        liked, lists, recent, fresh, albums, artists = self.at_once(
            lambda: self._items("Audio", filters="IsFavorite", sortBy="SortName", limit=500), lambda: self._items("Playlist", sortBy="SortName", limit=200),
            lambda: self._items("Audio", filters="IsPlayed", sortBy="DatePlayed", sortOrder="Descending"), lambda: self._items("MusicAlbum", **new),
            lambda: self._items("MusicAlbum", sortBy="Random"), lambda: self._items("", "Artists/AlbumArtists", sortBy="SortName"))
        likes = [music.Thing("all:liked", "playlist", tr("music_liked"), cover=liked[0].cover, note=music.songs(len(liked)), source=self.id)] if liked else []
        out = [music.Shelf(tr("music_playlists"), [*likes, *lists]), music.Shelf(tr("music_new"), fresh, self._more(tr("music_new"), "all:new")), music.Shelf(tr("jellyfin_recent"), recent),
               music.Shelf(tr("jellyfin_some"), albums, self._more(tr("music_albums"), "all:albums")), music.Shelf(tr("music_artists"), artists, self._more(tr("music_artists"), "all:artists") if len(artists) >= 14 else None)]
        return [s for s in out if s.things]

    def library(self):
        liked, lists, albums, artists = self.at_once(
            lambda: self._items("Audio", filters="IsFavorite", sortBy="SortName", limit=500), lambda: self._items("Playlist", sortBy="SortName", limit=200),
            lambda: self._items("MusicAlbum", sortBy="SortName", limit=2000), lambda: self._items("", "Artists/AlbumArtists", sortBy="SortName", limit=2000))
        likes = [music.Thing("all:liked", "playlist", tr("music_liked"), cover=liked[0].cover, note=music.songs(len(liked)), source=self.id)] if liked else []
        out = [music.Shelf(tr("music_playlists"), [*likes, *lists]), music.Shelf(tr("music_albums"), albums), music.Shelf(tr("music_artists"), artists), music.Shelf(tr("music_all_songs"), liked)]
        return [s for s in out if s.things]

    def open(self, thing):
        if thing.id == "all:liked":
            return [music.Shelf("", self._items("Audio", filters="IsFavorite", sortBy="SortName", limit=2000))]
        if thing.id == "all:artists":
            return [music.Shelf("", self._items("", "Artists/AlbumArtists", sortBy="SortName", limit=2000))]
        if thing.id in ("all:new", "all:albums"):
            order = {"sortBy": "DateCreated", "sortOrder": "Descending", "limit": 200} if thing.id == "all:new" else {"sortBy": "SortName", "limit": 2000}
            return [music.Shelf("", self._items("MusicAlbum", **order))]
        if thing.kind == "album":
            return [music.Shelf("", self._items("Audio", parentId=thing.id, sortBy="ParentIndexNumber,IndexNumber,SortName", limit=1000))]
        if thing.kind == "playlist":
            return [music.Shelf("", self._items("", f"Playlists/{thing.id}/Items", limit=2000))]
        if thing.kind == "artist":
            albums, top = self.at_once(lambda: self._items("MusicAlbum", albumArtistIds=thing.id, sortBy="ProductionYear,SortName", sortOrder="Descending", limit=200),
                                       lambda: self._items("Audio", artistIds=thing.id, sortBy="PlayCount,SortName", sortOrder="Descending", limit=30))
            return [s for s in (music.Shelf(tr("music_albums"), albums), music.Shelf(tr("music_all_songs"), top)) if s.things]
        return []

    def search(self, words: str):
        songs, albums, artists, lists = self.at_once(*(lambda k=k: self._items(k, searchTerm=words, limit=40 if k == "Audio" else 14) for k in ("Audio", "MusicAlbum", "MusicArtist", "Playlist")))
        out = [music.Shelf(tr("music_all_songs"), songs), music.Shelf(tr("music_albums"), albums), music.Shelf(tr("music_artists"), artists), music.Shelf(tr("music_playlists"), lists)]
        return [s for s in out if s.things]

    def cover(self, ref: str) -> bytes | None:
        if not self.account:
            return None
        answer = self.fetch("GET", f"{self.account['address']}/Items/{ref}/Images/Primary", params={"maxWidth": 640, "quality": 90}, headers=self._head(self.account["token"]))
        return answer.content if answer.ok else None

    # ── playing ──
    def address(self, thing) -> str:
        return f"{self.account['address']}/Audio/{thing.id}/stream?{urlencode({'static': 'true', 'ApiKey': self.account['token'], 'deviceId': self.device})}" if self.account else ""

    def heard(self, thing, seconds: float, *, ended: bool) -> None:
        if thing.kind != "track" or not self.account:
            return
        body = {"ItemId": thing.id, "PositionTicks": int(seconds * TICKS)}
        self.own.jobs.run_async(self._ask, "Sessions/Playing/Stopped" if seconds else "Sessions/Playing", "POST", body=body, on_error=lambda _exc: None)

    def put_like(self, thing, on: bool) -> None:
        self._ask(f"UserFavoriteItems/{thing.id}", "POST" if on else "DELETE", userId=self.account.get("id", ""))


class JellyfinExtension(Extension):
    def activate(self) -> None:
        def make(hub):
            self.source = Jellyfin(hub, self.api)
            self.source.settings = self._settings        # with the button for a code from another device
            return self.source
        self._make = make
        music.add(make)
        self.api.ui.settings_page("Jellyfin", lambda parent: self.source.settings(parent), icon=self.api.ui.mark(Jellyfin.letter, Jellyfin.colour), id="jellyfin")

    def deactivate(self) -> None:
        music.remove("jellyfin", self._make)

    def _settings(self, parent=None):
        source = self.source

        def extra(page, row) -> None:
            def ask() -> None:
                if not page.address.text().strip():
                    page.say(tr("music_no_address"))
                    return
                quick.setEnabled(False)

                def over(trouble: str = "") -> None:
                    if shiboken6.isValid(page):
                        quick.setEnabled(True)
                        page.say(trouble)

                def shown(found) -> None:
                    address, code, secret = found
                    page.say(tr("jellyfin_enter", code=code))
                    self.api.jobs.run_async(source.wait_for_code, address, secret, lambda: shiboken6.isValid(page), on_done=lambda account: (source._keep(account), over()), on_error=lambda exc: over(str(exc)))
                self.api.jobs.run_async(source.code, page.address.text(), on_done=shown, on_error=lambda exc: over(str(exc)))
            quick = button(tr("jellyfin_quick"), on_click=ask)
            row.addWidget(quick)
            source.stocked.connect(lambda: quick.setVisible(not source.account) if shiboken6.isValid(quick) else None)
            quick.setVisible(not source.account)
        return music.ServerSettings(source, parent, extra=extra)


__all__ = ["Jellyfin", "JellyfinExtension"]
