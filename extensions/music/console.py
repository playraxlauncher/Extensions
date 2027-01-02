"""Music on a television: the page in console mode, and the one on the menu over a game. They have the same parts."""

from __future__ import annotations

from dataclasses import fields

from playrax.api import tr
from playrax.api.layer import PLACES
from playrax.api.types import ConsolePage, ConsolePlayer, ConsoleRow, Control, HomeCard, HomeRow

from .settings import GLASS
from .history import day_name
from .hub import PARTS
from .model import Shelf, Thing, clock, songs as counted
from .over import LEFT
from .overlay import LOOKS, PARTS as SHOWN
from .widgets import SIGNS

#: How far the bar goes with every push, in seconds.
STEP = 10
#: How many shelves of one source are beside what is somebody's own.
SHELVES = 4


def slides(put) -> dict:
    """For a slider that a mouse can put anywhere at once. Playrax knows of that from 2.57, and before it there is only turning."""
    return {"slide": put} if put is not None and "slide" in {f.name for f in fields(HomeRow)} else {}


class Console:
    def __init__(self, extension):
        self.ext, self.hub = extension, extension.hub
        self.words = ""                                  # what was looked for last
        self.part = ""                                   # all of it, or which part of the library is open
        self.which = "all"                               # and which of what was heard
        self.only = ""                                   # and the one source that is looked in, where somebody chose one

    # ── buttons ──
    def controls(self) -> list[Control]:
        now, hub = self.hub.now, self.hub
        out = [Control("previous", tr("music_previous"), hub.previous, live=now.returns),
               Control("pause" if now.playing else "play", tr("music_loading" if now.loading else "music_pause" if now.playing else "music_play"), hub.toggle, main=True, busy=now.loading and now.playing),
               Control("next", tr("music_next"), hub.next, live=now.skips)]
        if now.shuffle is not None:
            out.insert(0, Control("shuffle", tr("music_shuffle_on" if now.shuffle else "music_shuffle"), hub.shuffle, on=bool(now.shuffle)))
        if now.repeat is not None:
            out.append(Control("repeat_one" if now.repeat == "one" else "repeat", tr(f"music_repeat_{now.repeat}"), hub.repeat, on=now.repeat != "off"))
        if now.liked is not None:
            out.append(Control("heart_filled" if now.liked else "heart", tr("music_liked_it" if now.liked else "music_like"), hub.like, on=bool(now.liked)))
        out.append(Control("close", tr("music_close"), hub.put_away))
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
        return ConsolePage(tr("music_title"), tabs=[(tr("music_listen"), self.listen), (tr("music_library"), self.library), (tr("music_history"), self.heard), (tr("music_find"), self.searching), (tr("music_services"), self.services), (tr("music_over"), self.overlay)],
                           menu=self.choices, tint=self.hub.covers.of(now) if now is not None else "")

    def player(self) -> list:
        now, hub = self.hub.now, self.hub
        track = now.track
        if track is None:
            return []
        long = now.length > 0
        out: list = [ConsolePlayer(tr("music_advert") if now.advert else track.title, track.line, picture=hub.covers.of(track), icon=SIGNS.get(track.kind, "music"), id="player", share=now.share if long else 1.0 if now.endless else -1.0,
                                   ends=(clock(now.position), tr("music_live") if now.endless else clock(now.length)), small="  ·  ".join(filter(None, [hub.current.name, now.of if now.of and now.of != track.album else ""])), under=now.asks or track.album,
                                   turn=(lambda way: hub.seek(hub.now.position + way * STEP)) if long and now.seeks else None, controls=self.controls(),
                                   **slides((lambda share: hub.seek(share * hub.now.length)) if long and now.seeks else None))]
        if now.volume is not None:
            out.append(ConsoleRow(tr("music_volume"), value=f"{round(now.volume * 100)} %", icon="volume", share=now.volume, turn=hub.louder, id="volume", **slides(hub.set_volume)))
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
        out += self.sources(all_=True)
        ready = [s for s in hub.ready() if not self.only or s.id == self.only]

        def shelf(title: str, things: list[Thing]) -> None:
            if things:
                out.append(HomeRow(title, head=True))
                out.extend(self.row(t, things, tagged=True, look="cover") for t in things[:30])
        shelf(tr("music_recent"), [t for t in hub.recent() if not self.only or t.source == self.only])
        shelf(tr("music_playlists"), hub.library("playlists", self.only)[0])
        shelf(tr("music_albums_yours"), hub.library("albums", self.only)[0])
        shelf(tr("music_stations_liked"), hub.library("stations", self.only)[0])
        busy, own = False, {tr("music_playlists"), tr("music_stations_liked"), tr("music_liked"), tr("music_artists"), tr("music_all_songs")}
        for source in ready:
            source.looked_at()
            found = hub.look(source)
            busy = busy or found.busy and not found.asked
            some = [s for s in found.shelves if s.title not in own and any(t.kind != "folder" for t in s.things)][:SHELVES]
            out += self.shelves([Shelf(f"{source.name}  ·  {s.title}" if len(ready) > 1 else s.title, s.things, s.more) for s in some], covers=True)
        if busy:
            out.append(HomeRow(tr("music_loading"), dim=True))
        elif len(ready) < 2 and not self.only and not any(s.id != "radio" for s in ready):
            out = [*out, HomeRow(tr("music_add_yours"), head=True), *self.services()]
        return out

    def library(self) -> list:
        hub = self.hub
        choose = self.sources()
        there = {part: hub.library(part, self.only) for part in PARTS}
        parts = [part for part in PARTS if there[part][0]]
        if not parts:
            return [*choose, HomeRow(tr("music_loading") if any(busy for _t, busy in there.values()) else tr("music_nothing_here"), dim=True), *self.services()]
        if len(parts) == 1:
            self.part = parts[0]
        elif self.part not in parts:
            self.part = ""

        def pick(part: str) -> None:
            self.part = part
        out: list = [*choose, *([HomeRow("", head=True)] if choose else []), *(self.parts(["", *parts], pick) if len(parts) > 1 else [])]
        if not self.part:                                # a little of everything, so that nothing is only to be found behind a button
            for part in parts:
                some = there[part][0]
                out.append(HomeRow(tr(f"music_part_{part}"), head=True))
                out += [self.row(t, some, tagged=True, look="line" if part == "songs" else "cover") for t in some[:8 if part == "songs" else 30]]
            return out
        things = there[self.part][0]
        return out + [self.row(t, things, tagged=True, look="line" if self.part == "songs" else "cover") for t in things[:600]]

    def heard(self) -> list:
        """What was heard, by day, with those that were liked to be had by themselves."""
        history, hub = self.ext.history, self.hub
        if not history.some:
            return [HomeRow(tr("music_history_none"), dim=True)]

        def pick(key: str) -> None:
            self.which = key
        out: list = [ConsoleRow(tr(f"music_history_{key}"), look="pill", id=f"which {key}", strong=self.which == key, run=lambda key=key: pick(key)) for key in ("all", "liked", "games")]
        day = None
        for one in history.find(liked=self.which == "liked", games=self.which == "games")[:300]:
            if one.day != day:
                day = one.day
                out.append(HomeRow(day_name(day), head=True))
            source = hub.source(one.thing.source)
            plays = source is not None and source.ready and one.thing.source != "others"
            out.append(ConsoleRow(one.thing.title, "  ·  ".join(filter(None, (one.thing.by, one.service, one.game))), ("♥  " if one.liked else "") + one.clock, SIGNS.get(one.thing.kind, "music"), picture=hub.covers.of(one.thing), id=f"heard {one.id}",
                                  run=(lambda t=one.thing: hub.play([t])) if plays else None))
        return out if day is not None else [*out, HomeRow(tr("music_history_nothing"), dim=True)]

    def parts(self, parts: list[str], pick) -> list:
        return [ConsoleRow(tr(f"music_part_{part or 'all'}"), look="pill", id=f"part {part}", strong=part == self.part, run=lambda part=part: pick(part)) for part in parts]

    def sources(self, *, all_: bool = False) -> list:
        """Which source is looked in, where there is more than one."""
        some = [s for s in self.hub.ready() if s.searched or all_]
        if self.only not in [s.id for s in some]:
            self.only = ""
        if len(some) < 2:
            return []

        def pick(key: str) -> None:
            self.only = key
        return [ConsoleRow(words, look="pill", id=f"only {key}", strong=key == self.only, run=lambda key=key: pick(key)) for key, words in [("", tr("music_everywhere")), *((s.id, s.name) for s in some)]]

    def searching(self) -> list:
        def write(words: str) -> None:
            self.words = words.strip()
        out: list = [ConsoleRow(tr("music_search"), icon="search", write=write, text=self.words, id="search")]
        if len(self.words) < 2:
            return out
        out += self.sources()
        start = len(out)
        found, busy, troubles = self.hub.find(self.words, self.only)
        for part, things in found.items():
            out.append(HomeRow(tr(f"music_part_{part}"), head=True))
            some = things[:12] if part == "songs" else things[:30]
            out += [self.row(t, some, tagged=True) for t in some]
        if busy:
            out.append(HomeRow(tr("music_loading"), dim=True))
        elif len(out) == start:
            out.append(HomeRow(troubles[0] if troubles else tr("music_not_found", words=self.words), dim=True))
        return out

    def services(self) -> list:
        """Where music can come from, what is to be done for each, and which there are to be had."""
        out: list = [HomeRow(tr("music_services_here"), head=True)]
        for source in self.hub.sources():
            ways = source.ways()
            words, icon, run = ways[0] if ways else ("", "", None)
            state, good = source.state
            out.append(ConsoleRow(source.name, source.about if source.ready else source.waiting or source.about, state or words, source.sign, id=f"service {source.id}",
                                  run=run if not good else None, on=True if good else None,
                                  more=(lambda ways=ways: [ConsoleRow(w, icon=i, run=r) for w, i, r in ways]) if ways else None))
        offers = self.ext.offers()
        if offers:
            out.append(HomeRow(tr("music_services_more"), head=True))
            out += [ConsoleRow(s.name, s.about, tr("music_add"), self.ext.api.ui.mark(s.letter, s.colour), id=f"offer {s.id}", run=lambda s=s: self.ext.fetch(s)) for s in offers]
        return out

    def overlay(self) -> list:
        """What is shown over a game, and how it looks. All there is to choose is here as well."""
        over, config = self.ext.over, self.ext.config
        over.still_trying()

        def choice(key: str, words: str, some, said: str) -> ConsoleRow:
            now = over.get(key)

            def turn(way: int) -> None:
                config.set(key, some[(some.index(over.get(key)) + way) % len(some)] if over.get(key) in some else some[0])
            return ConsoleRow(tr(words), value=tr(f"{said}{now}"), id=key, turn=turn, run=lambda: turn(1))

        def number(key: str, words: str, least: int, most: int, step: int, unit: str) -> ConsoleRow:
            now = float(over.get(key))
            return ConsoleRow(tr(words), value=f"{round(now)}{unit}", id=key, share=(now - least) / (most - least), turn=lambda way: config.set(key, max(least, min(most, round(float(over.get(key))) + way * step))))

        def part(name: str) -> ConsoleRow:
            return ConsoleRow(tr(f"music_over_part_{name}"), on=name in over.get("over_parts"), id=f"part {name}",
                              run=lambda: config.set("over_parts", [p for p in SHOWN if (p in over.get("over_parts")) != (p == name)]))
        out: list = [ConsoleRow(tr("music_over_on"), over.status() if over.layer.available else tr("music_over_on_hint"), on=over.on, run=over.switch, id="on")]
        if not over.layer.available:
            return [*out, HomeRow(tr("music_over_not_here"), dim=True)]
        return [*out, ConsoleRow(tr("music_over_hide" if over.trying else "music_over_try"), tr("music_over_try_hint"), icon="eye_off" if over.trying else "eye", id="try", run=lambda: over.try_it(lasts=LEFT)),
                HomeRow("", head=True), choice("over_look", "music_over_look", LOOKS, "music_over_look_"), number("over_size", "music_over_size", 60, 220, 10, " %"),
                choice("over_colours", "music_over_colours", ("cover", "theme", "dark", "light"), "music_over_colours_"), number("over_solid", "music_over_solid", 0, 100, 5, " %"),
                number("over_round", "music_over_round", 0, 100, 10, " %"), *([ConsoleRow(tr("music_over_glass"), tr("music_over_glass_hint"), on=bool(over.get("over_glass")), id="glass", run=lambda: config.set("over_glass", not over.get("over_glass")))] if GLASS or over.get("over_glass") else []),
                HomeRow(tr("music_over_parts"), head=True), *(part(name) for name in SHOWN),
                HomeRow("", head=True), choice("over_at", "music_over_at", PLACES, "music_place_"), number("over_x", "music_over_x", 0, 400, 8, " px"), number("over_y", "music_over_y", 0, 400, 8, " px"),
                HomeRow("", head=True), choice("over_when", "music_over_when", ("always", "songs"), "music_over_when_"), number("over_seconds", "music_over_seconds", 3, 30, 1, " s"),
                choice("over_where", "music_over_where", ("games", "everywhere"), "music_over_where_"), choice("over_paused", "music_over_paused", ("show", "hide"), "music_over_paused_")]

    def choices(self) -> list[ConsoleRow]:
        """What the options button has: the few settings that are about playing on a console."""
        ext = self.ext
        how = ext.config.get("in_games") or "keep"
        over = ext.over
        looks = [ConsoleRow(tr("music_over_on"), over.status() if over.layer.available else "", on=over.on, run=over.switch)]
        if over.on:
            looks += [ConsoleRow(tr("music_over_look"), value=tr(f"music_over_look_{over.get('over_look')}"), run=lambda: ext.config.set("over_look", LOOKS[(LOOKS.index(over.get("over_look")) + 1) % len(LOOKS)])),
                      ConsoleRow(tr("music_over_at"), value=tr(f"music_place_{over.get('over_at')}"), run=lambda: ext.config.set("over_at", PLACES[(PLACES.index(over.get("over_at")) + 1) % len(PLACES)])),
                      ConsoleRow(tr("music_over_when_songs"), on=over.get("over_when") == "songs", run=lambda: ext.config.set("over_when", "always" if over.get("over_when") == "songs" else "songs"))]
        return [HomeRow(tr("music_over"), head=True), *looks, HomeRow(tr("music_in_games"), head=True), *(ConsoleRow(tr(f"music_in_games_{k}"), on=how == k, run=lambda k=k: ext.config.set("in_games", k)) for k in ("keep", "quiet", "pause"))]

    # ── over a game ──
    def card(self, _game=None) -> HomeCard | None:
        now, hub = self.hub.now, self.hub
        if now.track is None:
            return HomeCard(tr("music_title"), tr("music_choose"), icon="music", name=tr("music_title"), page=self.over) if hub.ready() else None
        return HomeCard(tr("music_advert") if now.advert else now.track.title, now.track.line or now.of, share=now.share if now.length > 0 else -1.0, icon="music", name=tr("music_title"), cover=hub.covers.of(now.track),
                        playing=now.playing, page=self.over)

    def over(self) -> ConsolePage:
        now = self.hub.now.track
        return ConsolePage(tr("music_title"), tabs=[(tr("music_listen"), self.listen_over), (tr("music_library"), self.library), (tr("music_find"), self.searching)], menu=self.choices, tint=self.hub.covers.of(now) if now is not None else "")

    def listen_over(self) -> list:
        """The same as :meth:`listen`, on the menu over a game: under what plays is whether the song is shown over the game."""
        out = self.listen()
        if hasattr(self.ext.api.ui, "quick_switch") and self.ext.over.layer.available:
            out.insert(len(self.player()), ConsoleRow(tr("music_quick_over"), self.ext.over.status(), on=self.ext.over.on, run=self.ext.over.switch, icon="layers", id="over the game"))
        return out


__all__ = ["Console"]
