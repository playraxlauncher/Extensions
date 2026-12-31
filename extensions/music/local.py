"""The music that is on this computer: folders of files, put in order by what the files say about themselves."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree

from PySide6.QtCore import QStandardPaths

from . import tags as tagged
from .model import Shelf, Thing, songs as counted
from .source import Streamed

LISTS = {".m3u", ".m3u8", ".pls", ".xspf"}
PICTURES = (".jpg", ".jpeg", ".png", ".webp")
#: What a cover beside the files is called, the likeliest first.
CALLED = ("cover", "folder", "front", "album", "albumart")
#: How many are on a shelf before one has to open it.
SOME = 14
#: How long what was found is believed, in seconds.
FRESH = 60.0


def natural(words: str) -> list:
    """For putting names in order the way a person would: 2 before 10, and nothing by its capitals or its "The"."""
    words = re.sub(r"^(the|a|an|el|la|los|las)\s+", "", words.casefold())
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", words) if part]


class Local(Streamed):
    id, icon, order, letter, colour = "local", "folder", 20, "PC", "#5b6b8c"

    def __init__(self, hub):
        super().__init__(hub)
        self.name = self.api.tr("music_local")
        self.about = self.api.tr("music_local_about")
        self._lock = threading.Lock()
        self._files: dict[str, dict] = {}
        self._albums: dict[str, dict] = {}
        self._lists: list[Path] = []
        self._looked = -FRESH
        self.read_likes()

    def read_likes(self) -> None:
        self._likes: list[str] = [str(p) for p in self.api.storage.load("likes.json", []) or []]
        self.stocked.emit()

    # ── the folders ──
    def folders(self) -> list[Path]:
        chosen = self.api.config.get("folders")
        if chosen is None:
            usual = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MusicLocation)
            # Without a music folder of its own that is all of somebody's home.
            return [Path(usual)] if usual and Path(usual) != Path.home() else []
        return [Path(p) for p in chosen]

    def set_folders(self, folders: list[Path]) -> None:
        self.api.config.set("folders", [str(p) for p in folders])
        self._looked = -FRESH
        self.stocked.emit()

    @property
    def ready(self) -> bool:
        return any(f.is_dir() for f in self.folders())

    @property
    def waiting(self) -> str:
        return self.api.tr("music_local_none")

    def ways(self):
        def add() -> None:
            folder = self.api.ui.ask_folder(self.api.tr("music_folder_add"))
            if folder is not None and folder not in self.folders():
                self.set_folders([*self.folders(), folder])
        return [(self.api.tr("music_folder_add"), "folder", add)] if not self.ready else []

    # ── looking through them ──
    def look_again(self) -> None:
        self._looked = -FRESH
        self.stocked.emit()

    def _look(self) -> None:
        """Find out what there is. Only what is new or was changed is read."""
        with self._lock:
            if time.monotonic() - self._looked < FRESH:
                return
            known = self._files or self.api.storage.load("files.json", {}) or {}
            found, lists, read = {}, [], 0
            for top in self.folders():
                for folder, inside, names in os.walk(top, followlinks=True):
                    inside[:] = [d for d in inside if not d.startswith(".")]
                    if folder.count(os.sep) - str(top).count(os.sep) > 12:       # a link that leads back to itself
                        inside.clear()
                    pictures = [n for n in names if n.lower().endswith(PICTURES)]
                    picture = next((n for word in CALLED for n in pictures if Path(n).stem.lower().startswith(word)), pictures[0] if len(pictures) == 1 else "")
                    for name in names:
                        kind = os.path.splitext(name)[1].lower()
                        path = os.path.join(folder, name)
                        if kind in LISTS:
                            lists.append(Path(path))
                        if kind not in tagged.KINDS or name.startswith("."):
                            continue
                        try:
                            stat = os.stat(path)
                        except OSError:
                            continue
                        sign = [round(stat.st_mtime), stat.st_size]
                        one = known.get(path)
                        if one is None or one.get("sign") != sign:
                            read += 1
                            said = tagged.read(path)
                            one = {"sign": sign, **{k: v for k, v in vars(said).items() if v}}
                            if read % 200 == 0:
                                self.api.ui.status(self.api.tr("music_reading", count=read))
                        found[path] = {**one, "beside": os.path.join(folder, picture) if picture else ""}
            if read >= 200:
                self.api.ui.status("")
            if read or len(found) != len(known):
                self.api.storage.save("files.json", {p: {k: v for k, v in f.items() if k != "beside"} for p, f in found.items()})
            self._files, self._lists = found, sorted(lists, key=lambda p: natural(p.stem))
            self._sort()
            self._looked = time.monotonic()

    def _sort(self) -> None:
        """Songs into albums: those of the same name by the same people, or in the same folder where nobody says by whom."""
        albums: dict[str, dict] = {}
        tops = {str(p) for p in self.folders()}
        for path, f in self._files.items():
            folder = os.path.dirname(path)
            if not f.get("album"):
                if folder in tops:                       # loose ones are only among the songs
                    continue
                f["album"] = os.path.basename(folder)    # nobody says what it is from, and so its folder does
                above = os.path.dirname(folder)          # and the one that is in tells it from others of that name
                name = os.path.basename(above)
                f["above"] = name if above not in tops and folder not in tops and name.casefold() not in ("albums", "music", "songs", "downloads", "mp3", "flac") else ""
            whose = f.get("albumartist") or folder
            key = f"{f['album'].casefold()}\n{whose.casefold()}"
            one = albums.setdefault(key, {"title": f["album"], "by": f.get("albumartist", ""), "paths": [], "added": 0, "year": f.get("year", "")})
            one["paths"].append(path)
            one["added"] = max(one["added"], f["sign"][0])
        for one in albums.values():
            one["paths"].sort(key=lambda p: (self._files[p].get("disc", 0), self._files[p].get("track", 0), natural(self._files[p]["title"])))
            if not one["by"]:
                by = {self._files[p].get("artist", "") for p in one["paths"]}
                one["by"] = by.pop() if len(by) == 1 else self.api.tr("music_various") if any(by) else ""
                one["by"] = one["by"] or next((above for p in one["paths"] if (above := self._files[p].get("above"))), "")
        self._albums = albums

    # ── what is in it, as things ──
    def _cover(self, path: str) -> str:
        f = self._files.get(path) or {}
        return f"own:local:{path}" if f.get("pictured") else f.get("beside", "")

    def _track(self, path: str) -> Thing:
        f = self._files.get(path) or {"title": Path(path).stem}
        return Thing(path, "track", f["title"], f.get("artist", ""), f.get("album", ""), self._cover(path), f.get("seconds", 0.0), source=self.id)

    def _album(self, key: str) -> Thing:
        one = self._albums[key]
        cover = next((c for c in map(self._cover, one["paths"]) if c), "")
        return Thing(f"album:{key}", "album", one["title"], one["by"], cover=cover, note=one["year"], source=self.id)

    def _artists(self) -> list[Thing]:
        some: dict[str, list[str]] = {}
        for path, f in self._files.items():
            by = f.get("albumartist") or f.get("artist", "").split(", ")[0]
            if by:
                some.setdefault(by.casefold(), []).append(path)
        out = []
        for paths in some.values():
            f = self._files[paths[0]]
            by = f.get("albumartist") or f["artist"].split(", ")[0]
            out.append(Thing(f"artist:{by}", "artist", by, cover=next((c for c in map(self._cover, paths) if c), ""), note=counted(len(paths)), source=self.id))
        return sorted(out, key=lambda t: natural(t.title))

    def _playlists(self) -> list[Thing]:
        out = []
        for path in self._lists:
            inside = self._in_list(path)
            if inside:                                   # one whose songs are not here is of no use
                out.append(Thing(f"list:{path}", "playlist", path.stem, cover=next((t.cover for t in inside if t.cover), ""), note=counted(len(inside)), source=self.id))
        return out

    def _songs(self) -> list[Thing]:
        return sorted(map(self._track, self._files), key=lambda t: natural(t.title))

    def _all_albums(self) -> list[Thing]:
        return sorted(map(self._album, self._albums), key=lambda t: natural(t.title))

    def _liked_ones(self) -> list[Thing]:
        return [self._track(p) for p in self._likes if p in self._files]

    def _shelf(self, title: str, things: list[Thing], id: str) -> Shelf:
        return Shelf(self.api.tr(title), things[:SOME], Thing(id, "folder", self.api.tr(title), source=self.id) if len(things) > SOME else None)

    def home(self) -> list[Shelf]:
        self._look()
        new = [self._album(k) for k in sorted(self._albums, key=lambda k: -self._albums[k]["added"])]
        out = [self._shelf("music_liked", self._liked_ones(), "all:liked"), self._shelf("music_playlists", self._playlists(), "all:lists")]
        if len(new) > 4:
            out.append(self._shelf("music_new", new[:SOME], "all:new"))
        out += [self._shelf("music_albums", self._all_albums(), "all:albums"), self._shelf("music_artists", self._artists(), "all:artists"), self._shelf("music_all_songs", self._songs(), "all:songs")]
        return [s for s in out if s.things]

    def library(self) -> list[Shelf]:
        self._look()
        liked = self._liked_ones()
        mine = [Thing("all:liked", "playlist", self.api.tr("music_liked"), cover=next((t.cover for t in liked if t.cover), ""), note=counted(len(liked)), source=self.id)] if liked else []
        return [s for s in (Shelf(self.api.tr("music_playlists"), [*mine, *self._playlists()]), Shelf(self.api.tr("music_albums"), self._all_albums()), Shelf(self.api.tr("music_artists"), self._artists()),
                            Shelf(self.api.tr("music_all_songs"), self._songs())) if s.things]

    def open(self, thing: Thing) -> list[Shelf]:
        self._look()
        kind, _colon, what = thing.id.partition(":")
        if kind == "all":
            return [Shelf("", {"liked": self._liked_ones, "lists": self._playlists, "albums": self._all_albums, "artists": self._artists}.get(what, self._songs)())]
        if kind == "album" and what in self._albums:
            return [Shelf("", [self._track(p) for p in self._albums[what]["paths"]])]
        if kind == "artist":
            songs = [p for p, f in self._files.items() if what in (f.get("albumartist"), *f.get("artist", "").split(", "))]
            albums = [k for k, a in self._albums.items() if any(p in songs for p in a["paths"])]
            out = [Shelf(self.api.tr("music_albums"), [self._album(k) for k in sorted(albums, key=lambda k: self._albums[k]["year"], reverse=True)]),
                   Shelf(self.api.tr("music_all_songs"), sorted(map(self._track, songs), key=lambda t: natural(t.title)))]
            return [s for s in out if s.things]
        if kind == "list":
            return [Shelf("", self._in_list(Path(what)))]
        return []

    def _in_list(self, path: Path) -> list[Thing]:
        """What a playlist file has in it, as far as it is there."""
        try:
            words = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        if path.suffix.lower() == ".xspf":
            try:
                found = [e.text or "" for e in ElementTree.fromstring(words).iter() if e.tag.rpartition("}")[2] == "location"]
            except ElementTree.ParseError:
                found = []
        elif path.suffix.lower() == ".pls":
            found = re.findall(r"^File\d+=(.+)$", words, re.M)
        else:
            found = [line for line in words.lstrip("\ufeff").splitlines() if line.strip() and not line.startswith("#")]
        out = []
        for one in map(str.strip, found):
            if one.startswith(("http://", "https://")):
                out.append(Thing(one, "station", urlparse(one).netloc, source=self.id))
                continue
            file = unquote(urlparse(one).path) if one.startswith("file://") else unquote(one) if path.suffix.lower() == ".xspf" else one.replace("\\", "/")
            full = os.path.normpath(path.parent / file)
            if full in self._files or os.path.isfile(full):
                out.append(self._track(full))
        return out

    def search(self, words: str) -> list[Shelf]:
        self._look()
        wanted = words.casefold().split()

        def fits(*said: str) -> bool:
            there = " ".join(said).casefold()
            return all(w in there for w in wanted)
        songs = [self._track(p) for p, f in self._files.items() if fits(f["title"], f.get("artist", ""), f.get("album", ""))]
        songs.sort(key=lambda t: (not t.title.casefold().startswith(words.casefold()), natural(t.title)))
        out = [Shelf(self.api.tr("music_all_songs"), songs[:60]), Shelf(self.api.tr("music_albums"), [t for t in self._all_albums() if fits(t.title, t.by)][:SOME]),
               Shelf(self.api.tr("music_artists"), [t for t in self._artists() if fits(t.title)][:SOME]), Shelf(self.api.tr("music_playlists"), [t for t in self._playlists() if fits(t.title)][:SOME])]
        return [s for s in out if s.things]

    def cover(self, ref: str) -> bytes | None:
        return tagged.picture(ref)

    # ── being told ──
    def address(self, thing: Thing) -> str:
        return thing.id

    def can_like(self, thing: Thing) -> bool:
        return thing.kind == "track"

    def liked(self, thing: Thing) -> bool:
        return thing.id in self._likes

    def like(self, thing: Thing, on: bool) -> None:
        if on != self.liked(thing):
            self._likes.insert(0, thing.id) if on else self._likes.remove(thing.id)
            self.api.storage.save("likes.json", self._likes)
            self.stocked.emit()


__all__ = ["Local", "natural"]
