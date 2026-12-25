"""Music on a television: the page in console mode, and the card on the menu of the home button."""

from __future__ import annotations

from playrax.api import tr
from playrax.api.types import ConsolePage, ConsolePlayer, ConsoleRow, Control, HomeCard, HomeRow

from .model import Shelf, Thing, clock, songs as counted
from .widgets import SIGNS

#: How far the bar goes with every push, in seconds.
STEP = 10


class Console:
    def __init__(self, extension):
        self.ext, self.hub = extension, extension.hub
        self.words = ""                                  # what was looked for last

    # ── buttons ──
    def controls(self, *, all_: bool = True) -> list[Control]:
        now, hub = self.hub.now, self.hub
        out = [Control("previous", tr("music_previous"), hub.previous, live=now.returns),
               Control("pause" if now.playing else "play", tr("music_pause" if now.playing else "music_play"), hub.toggle, main=True),
               Control("next", tr("music_next"), hub.next, live=now.skips)]
        if all_ and now.shuffle is not None:
            out.insert(0, Control("shuffle", tr("music_shuffle_on" if now.shuffle else "music_shuffle"), hub.shuffle, on=bool(now.shuffle)))
        if all_ and now.repeat is not None:
            out.append(Control("repeat_one" if now.repeat == "one" else "repeat", tr(f"music_repeat_{now.repeat}"), hub.repeat, on=now.repeat != "off"))
        if now.liked is not None:
            out.append(Control("heart_filled" if now.liked else "heart", tr("music_liked_it" if now.liked else "music_like"), hub.like, on=bool(now.liked)))
        return out

    # ── things as lines and covers ──
    def row(self, thing: Thing, among: list[Thing], of: Thing | None) -> ConsoleRow:
        now = self.hub.now.track
        on = now is not None and (now.source, now.id) == (thing.source, thing.id)
        line = thing.played and thing.kind != "station"
        row = ConsoleRow(thing.title, thing.line, tr("music_playing") if on and line else clock(thing.seconds) if thing.seconds else "", SIGNS.get(thing.kind, "music"), self.hub.covers.file(thing.cover),
                         id=f"{thing.source} {thing.id}", on=True if on and not line else None, look="line" if line else "cover", more=lambda: self.more(thing))
        if thing.played:
            row.run = self.hub.toggle if on else (lambda: self.hub.play([thing] if thing.kind == "station" else among, among.index(thing) if thing.kind != "station" else 0, of))
        else:
            row.page = lambda: self.opened(thing)
        return row

    def more(self, thing: Thing) -> list[ConsoleRow]:
        return [ConsoleRow(words, icon=icon, run=run) for words, icon, run in self.ext.can_do(thing)]

    def shelves(self, shelves: list[Shelf], of: Thing | None = None) -> list:
        out = []
        for shelf in shelves:
            if not shelf.things:
                continue
            if shelf.title:
                out.append(HomeRow(shelf.title, head=True))
            songs = [t for t in shelf.things if t.kind in ("track", "episode")]
            out += [self.row(t, songs if t in songs else shelf.things, of) for t in shelf.things]
            if shelf.more is not None:
                out.append(ConsoleRow(tr("music_show_all"), icon="more", id=f"all {shelf.more.id}", look="line" if shelf.things[0].kind == "track" else "cover", page=lambda s=shelf: self.opened(s.more)))
        return out

    def found(self, source, what: str = "home", about=None) -> list:
        """What a source answers, or what there is to say instead."""
        if not source.ready:
            return [ConsoleRow(source.waiting or source.name, id="waiting", icon=source.icon), *(ConsoleRow(words, icon=icon, run=run, id=words) for words, icon, run in source.ways())]
        found = self.hub.look(source, what, about)
        rows = self.shelves(found.shelves, about if isinstance(about, Thing) else None)
        if rows:
            return rows
        return [HomeRow(tr("music_loading") if found.busy else found.trouble or tr("music_nothing_here"), dim=True)]

    def opened(self, thing: Thing) -> ConsolePage:
        source = self.hub.source(thing.source)
        if source is None:
            return ConsolePage(thing.title)
        rows, songs = self.found(source, "open", thing), [t for t in self.hub.look(source, "open", thing).things if t.kind in ("track", "episode")]
        if songs or thing.kind in ("playlist", "album", "artist"):
            def play(shuffle: bool) -> None:
                if songs:
                    self.hub.play(songs, 0, thing, shuffle=shuffle)
                else:
                    self.hub.play_all(thing, shuffle=shuffle)
            rows = [ConsoleRow(tr("music_play"), icon="play", run=lambda: play(False), id="play"), ConsoleRow(tr("music_shuffle"), icon="shuffle", run=lambda: play(True), id="shuffle"), *rows]
        note = "  ·  ".join(filter(None, [thing.by, thing.note, counted(len(songs)) if len(songs) > 1 and thing.kind != "artist" else ""]))
        return ConsolePage(thing.title, note, rows=rows)

    # ── the page ──
    def page(self, _game=None) -> ConsolePage:
        sources = self.hub.sources()
        tabs = [(tr("music_now"), self.playing), *((s.name, lambda s=s: self._of(s)) for s in sources)]
        if any(s.searched and s.ready for s in sources):
            tabs.append((tr("music_find"), self.searching))
        return ConsolePage(tr("music_title"), tabs=tabs, menu=self.choices)

    def _of(self, source) -> list:
        source.looked_at()
        return self.found(source)

    def playing(self) -> list:
        now, hub = self.hub.now, self.hub
        track = now.track
        if track is None:
            return [HomeRow(tr("music_nothing_on"), tr("music_nothing_on_text"), icon="music")]
        long = now.length > 0
        out: list = [ConsolePlayer(tr("music_advert") if now.advert else track.title, track.line, picture=hub.covers.file(track.cover), icon=SIGNS.get(track.kind, "music"), id="player",
                                   share=now.share if long else -1.0, ends=(clock(now.position), clock(now.length)), small=tr("music_from", name=now.of) if now.of and now.of != track.album else hub.current.name,
                                   under=track.album, turn=(lambda way: hub.seek(hub.now.position + way * STEP)) if long and now.seeks else None, controls=self.controls())]
        if now.volume is not None:
            out.append(ConsoleRow(tr("music_volume"), value=f"{round(now.volume * 100)} %", icon="volume", share=now.volume, turn=hub.louder, id="volume"))
        up = hub.current.upcoming()[:50]
        if up:
            out.append(HomeRow(tr("music_up_next"), head=True))
            out += [ConsoleRow(t.title, t.line, clock(t.seconds) if t.seconds else "", SIGNS.get(t.kind, "music"), picture=hub.covers.file(t.cover), id=f"up {i} {t.id}", run=lambda i=i: hub.current.jump(i)) for i, t in enumerate(up)]
        return out

    def searching(self) -> list:
        def write(words: str) -> None:
            self.words = words.strip()
        out: list = [ConsoleRow(tr("music_search"), icon="search", write=write, text=self.words, id="search")]
        if len(self.words) < 2:
            return out
        asked = [(s, self.hub.look(s, "search", self.words)) for s in self.hub.sources() if s.searched and s.ready]
        for source, found in asked:
            rows = self.shelves(found.shelves)
            if rows and len(asked) > 1:
                rows[0].words = f"{source.name}: {rows[0].words}"
            out += rows
        if any(f.busy for _s, f in asked):
            out.append(HomeRow(tr("music_loading"), dim=True))
        elif len(out) == 1:
            out.append(HomeRow(tr("music_not_found", words=self.words), dim=True))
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
            if not any(s.ready for s in hub.sources()):
                return None
            return HomeCard(tr("music_title"), tr("music_choose"), icon="music", rows=self.lists)
        return HomeCard(tr("music_advert") if now.advert else now.track.title, now.track.line or now.of, share=now.share if now.length > 0 else -1.0, icon="music", cover=hub.covers.file(now.track.cover),
                        controls=[*self.controls(all_=False), Control("list", tr("music_title"), rows=self.lists)])

    def lists(self) -> list[HomeRow]:
        """What opens from that card: how it is played, and everything there is to play."""
        now, hub, out = self.hub.now, self.hub, []
        if now.track is not None:
            if now.volume is not None:
                out.append(HomeRow(tr("music_volume"), value=f"{round(now.volume * 100)} %", icon="volume", share=now.volume, turn=hub.louder))
            if now.shuffle is not None:
                out.append(HomeRow(tr("music_shuffle"), icon="shuffle", run=hub.shuffle, on=bool(now.shuffle)))
            if now.repeat is not None:
                out.append(HomeRow(tr("music_repeat"), value=tr(f"music_repeat_{now.repeat}_short"), icon="repeat", run=hub.repeat))
            if hub.current.upcoming():
                out.append(HomeRow(tr("music_up_next"), icon="queue", rows=lambda: [HomeRow(t.title, t.line, icon="music", picture=hub.covers.file(t.cover), run=lambda i=i: hub.current.jump(i))
                                                                                    for i, t in enumerate(hub.current.upcoming()[:30])]))
            out.append(HomeRow(tr("music_library"), head=True))
        out += [HomeRow(s.name, icon=s.icon, rows=lambda s=s: self._short(s)) for s in hub.sources() if s.ready]
        return out

    def _short(self, source, what: str = "home", about: Thing | None = None) -> list[HomeRow]:
        """The same shelves in one list, for beside a game."""
        found, out = self.hub.look(source, what, about), []
        if about is not None and about.kind != "folder":
            out += [HomeRow(tr("music_play"), icon="play", run=lambda: self.hub.play_all(about)), HomeRow(tr("music_shuffle"), icon="shuffle", run=lambda: self.hub.play_all(about, shuffle=True))]
        for shelf in found.shelves:
            if shelf.title:
                out.append(HomeRow(shelf.title, head=True))
            songs = [t for t in shelf.things if t.kind in ("track", "episode")]
            for i, t in enumerate(shelf.things[:60 if what == "open" else 10]):
                row = HomeRow(t.title, t.line, icon=SIGNS.get(t.kind, "music"), picture=self.hub.covers.file(t.cover))
                if t.kind == "station":
                    row.run = lambda t=t: self.hub.play([t])
                elif t.played:
                    row.run = lambda t=t, songs=songs: self.hub.play(songs, songs.index(t), about)
                else:
                    row.rows = lambda t=t: self._short(source, "open", t)
                out.append(row)
            if shelf.more is not None:
                out.append(HomeRow(tr("music_show_all"), icon="more", rows=lambda s=shelf: self._short(source, "open", s.more)))
        if not found.shelves:
            out.append(HomeRow(tr("music_loading") if found.busy else found.trouble or tr("music_nothing_here"), dim=True))
        return out


__all__ = ["Console"]
