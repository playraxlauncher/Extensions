"""Music on a television: the page in console mode, and the one on the menu over a game. They have the same parts."""

from __future__ import annotations

from playrax.api import tr
from playrax.api.types import ConsolePage, ConsolePlayer, ConsoleRow, Control, HomeCard, HomeRow

from .hub import PARTS
from .model import Shelf, Thing, clock, songs as counted
from .widgets import SIGNS

#: How far the bar goes with every push, in seconds.
STEP = 10
#: How many shelves of one source are beside what is somebody's own.
SHELVES = 4


class Console:
    def __init__(self, extension):
        self.ext, self.hub = extension, extension.hub
        self.words = ""                                  # what was looked for last
        self.part = "playlists"                          # which part of the library is open

    # ── buttons ──
    def controls(self) -> list[Control]:
        now, hub = self.hub.now, self.hub
        out = [Control("previous", tr("music_previous"), hub.previous, live=now.returns),
               Control("pause" if now.playing else "play", tr("music_pause" if now.playing else "music_play"), hub.toggle, main=True),
               Control("next", tr("music_next"), hub.next, live=now.skips)]
        if now.shuffle is not None:
            out.insert(0, Control("shuffle", tr("music_shuffle_on" if now.shuffle else "music_shuffle"), hub.shuffle, on=bool(now.shuffle)))
        if now.repeat is not None:
            out.append(Control("repeat_one" if now.repeat == "one" else "repeat", tr(f"music_repeat_{now.repeat}"), hub.repeat, on=now.repeat != "off"))
        if now.liked is not None:
            out.append(Control("heart_filled" if now.liked else "heart", tr("music_liked_it" if now.liked else "music_like"), hub.like, on=bool(now.liked)))
        return out

    # ── things as lines and covers ──
    def row(self, thing: Thing, among: list[Thing], of: Thing | None = None, *, tagged: bool = False, look: str = "") -> ConsoleRow:
        now = self.hub.now.track
        on = now is not None and (now.source, now.id) == (thing.source, thing.id)
        line = (thing.played and thing.kind != "station") if not look else look == "line"
        row = ConsoleRow(thing.title, self.hub.tag(thing) if tagged else thing.line, tr("music_playing") if on and line else clock(thing.seconds) if thing.seconds and line else "", SIGNS.get(thing.kind, "music"),
                         self.hub.covers.of(thing), id=f"{thing.source} {thing.id}", on=True if on and not line else None, look="line" if line else "cover", round=thing.kind == "artist", more=lambda: self.more(thing))
        if thing.played:
            alone = thing.kind == "station" or not line
            row.run = self.hub.toggle if on else (lambda: self.hub.play([thing] if alone else among, 0 if alone else next(i for i, t in enumerate(among) if t is thing), of))
        else:
            row.page = lambda: self.opened(thing)
        return row

    def more(self, thing: Thing) -> list[ConsoleRow]:
        return [ConsoleRow(words, icon=icon, run=run) for words, icon, run in self.ext.can_do(thing)]

    def shelves(self, shelves: list[Shelf], of: Thing | None = None, *, covers: bool = False) -> list:
        """``covers`` has songs as covers as well, for a page where everything else is."""
        out = []
        for shelf in shelves:
            if not shelf.things:
                continue
            if shelf.title:
                out.append(HomeRow(shelf.title, head=True))
            songs = [t for t in shelf.things if t.kind in ("track", "episode")]
            out += [self.row(t, songs if t in songs else shelf.things, of, look="cover" if covers and shelf.title else "") for t in shelf.things]
            if shelf.more is not None:
                out.append(ConsoleRow(tr("music_show_all"), icon="more", id=f"all {shelf.more.id}", look="line" if songs and not covers else "cover", page=lambda s=shelf: self.opened(s.more)))
        return out

    def opened(self, thing: Thing) -> ConsolePage:
        """What is in an album, a playlist, a folder, or what there is of somebody."""
        source = self.hub.source(thing.source)
        if source is None:
            return ConsolePage(thing.title)
        found = self.hub.look(source, "open", thing)
        rows, songs = self.shelves(found.shelves, thing), [t for t in found.things if t.kind in ("track", "episode")]
        if not rows:
            rows = [HomeRow(tr("music_loading") if found.busy else found.trouble or tr("music_nothing_here"), dim=True)]
        folder = thing.kind == "folder"
        if not folder:
            def play(shuffle: bool) -> None:
                if songs:
                    self.hub.play(songs, 0, thing, shuffle=shuffle)
                else:
                    self.hub.play_all(thing, shuffle=shuffle)
            rows = [ConsoleRow(tr("music_play"), icon="play", run=lambda: play(False), id="play", look="pill", strong=True), ConsoleRow(tr("music_shuffle"), icon="shuffle", run=lambda: play(True), id="shuffle", look="pill"), *rows]
        note = "  ·  ".join(filter(None, [thing.by, thing.note, counted(len(songs)) if len(songs) > 1 and thing.kind != "artist" and str(len(songs)) not in thing.note else ""]))
        return ConsolePage(thing.title, note, rows=rows, picture="" if folder else self.hub.covers.of(thing), round=thing.kind == "artist")

    # ── the page, and its parts ──
    def page(self, _game=None) -> ConsolePage:
        now = self.hub.now.track
        return ConsolePage(tr("music_title"), tabs=[(tr("music_listen"), self.listen), (tr("music_library"), self.library), (tr("music_find"), self.searching), (tr("music_services"), self.services)],
                           menu=self.choices, tint=self.hub.covers.of(now) if now is not None else "")

    def player(self) -> list:
        now, hub = self.hub.now, self.hub
        track = now.track
        if track is None:
            return []
        long = now.length > 0
        out: list = [ConsolePlayer(tr("music_advert") if now.advert else track.title, track.line, picture=hub.covers.of(track), icon=SIGNS.get(track.kind, "music"), id="player", share=now.share if long else -1.0,
                                   ends=(clock(now.position), clock(now.length)), small=now.of if now.of and now.of != track.album else hub.current.name, under=track.album,
                                   turn=(lambda way: hub.seek(hub.now.position + way * STEP)) if long and now.seeks else None, controls=self.controls())]
        if now.volume is not None:
            out.append(ConsoleRow(tr("music_volume"), value=f"{round(now.volume * 100)} %", icon="volume", share=now.volume, turn=hub.louder, id="volume"))
        up = hub.current.upcoming()
        if up:
            out.append(ConsoleRow(tr("music_up_next"), up[0].title, icon="queue", id="next", page=self.coming))
        return out

    def coming(self) -> ConsolePage:
        hub = self.hub
        up = hub.current.upcoming()[:100] if hub.current is not None else []
        return ConsolePage(tr("music_up_next"), rows=[ConsoleRow(t.title, t.line, clock(t.seconds) if t.seconds else "", SIGNS.get(t.kind, "music"), picture=hub.covers.of(t), id=f"up {i} {t.id}", run=lambda i=i: hub.current.jump(i))
                                                      for i, t in enumerate(up)] or [HomeRow(tr("music_nothing_next"), dim=True)])

    def listen(self) -> list:
        """What plays, what was played, what is somebody's own, and then what each source has to offer."""
        hub, out = self.hub, self.player()
        ready = hub.ready()

        def shelf(title: str, things: list[Thing]) -> None:
            if things:
                out.append(HomeRow(title, head=True))
                out.extend(self.row(t, things, tagged=True, look="cover") for t in things[:30])
        shelf(tr("music_recent"), hub.recent())
        shelf(tr("music_playlists"), hub.library("playlists")[0])
        shelf(tr("music_stations_liked"), hub.library("stations")[0])
        busy, own = False, {tr("music_playlists"), tr("music_stations_liked"), tr("music_liked"), tr("music_artists"), tr("music_all_songs")}
        for source in ready:
            source.looked_at()
            found = hub.look(source)
            busy = busy or found.busy and not found.asked
            some = [s for s in found.shelves if s.title not in own and any(t.kind != "folder" for t in s.things)][:SHELVES]
            out += self.shelves([Shelf(f"{source.name}  ·  {s.title}" if len(ready) > 1 else s.title, s.things, s.more) for s in some], covers=True)
        if busy:
            out.append(HomeRow(tr("music_loading"), dim=True))
        elif len(ready) < 2 and not any(s.id != "radio" for s in ready):
            out = [*out, HomeRow(tr("music_add_yours"), head=True), *self.services()]
        return out

    def library(self) -> list:
        hub = self.hub
        there = {part: hub.library(part) for part in PARTS}
        parts = [part for part in PARTS if there[part][0]]
        if not parts:
            return [HomeRow(tr("music_loading") if any(busy for _t, busy in there.values()) else tr("music_nothing_here"), dim=True), *self.services()]
        if self.part not in parts:
            self.part = parts[0]

        def pick(part: str) -> None:
            self.part = part
        things = there[self.part][0]
        out: list = [ConsoleRow(tr(f"music_part_{part}"), look="pill", id=f"part {part}", strong=part == self.part, run=lambda part=part: pick(part)) for part in parts]
        return out + [self.row(t, things, tagged=True, look="line" if self.part == "songs" else "cover") for t in things[:600]]

    def searching(self) -> list:
        def write(words: str) -> None:
            self.words = words.strip()
        out: list = [ConsoleRow(tr("music_search"), icon="search", write=write, text=self.words, id="search")]
        if len(self.words) < 2:
            return out
        found, busy, troubles = self.hub.find(self.words)
        for part, things in found.items():
            out.append(HomeRow(tr(f"music_part_{part}"), head=True))
            some = things[:12] if part == "songs" else things[:30]
            out += [self.row(t, some, tagged=True) for t in some]
        if busy:
            out.append(HomeRow(tr("music_loading"), dim=True))
        elif len(out) == 1:
            out.append(HomeRow(troubles[0] if troubles else tr("music_not_found", words=self.words), dim=True))
        return out

    def services(self) -> list:
        """Where music can come from, and what is to be done for each."""
        out = []
        for source in self.hub.sources():
            ways = source.ways()
            words, icon, run = ways[0] if ways else ("", "", None)
            state, good = source.state
            out.append(ConsoleRow(source.name, source.about if source.ready else source.waiting or source.about, state or words, source.icon, id=f"service {source.id}",
                                  run=run if not good else None, on=True if good else None,
                                  more=(lambda ways=ways: [ConsoleRow(w, icon=i, run=r) for w, i, r in ways]) if ways else None))
        return out

    def choices(self) -> list[ConsoleRow]:
        """What the options button has: the few settings that are about playing on a console."""
        ext = self.ext
        how = ext.config.get("in_games") or "keep"
        return [HomeRow(tr("music_in_games"), head=True), *(ConsoleRow(tr(f"music_in_games_{k}"), on=how == k, run=lambda k=k: ext.config.set("in_games", k)) for k in ("keep", "quiet", "pause")),
                HomeRow(tr("music_title"), head=True), ConsoleRow(tr("music_say_songs"), on=bool(ext.config.get("say_songs")), run=lambda: ext.config.set("say_songs", not ext.config.get("say_songs")))]

    # ── over a game ──
    def card(self, _game=None) -> HomeCard | None:
        now, hub = self.hub.now, self.hub
        if now.track is None:
            return HomeCard(tr("music_title"), tr("music_choose"), icon="music", name=tr("music_title"), page=self.over) if hub.ready() else None
        return HomeCard(tr("music_advert") if now.advert else now.track.title, now.track.line or now.of, share=now.share if now.length > 0 else -1.0, icon="music", name=tr("music_title"), cover=hub.covers.of(now.track),
                        playing=now.playing, page=self.over)

    def over(self) -> ConsolePage:
        now = self.hub.now.track
        return ConsolePage(tr("music_title"), tabs=[(tr("music_listen"), self.listen), (tr("music_library"), self.library), (tr("music_find"), self.searching)], tint=self.hub.covers.of(now) if now is not None else "")


__all__ = ["Console"]
