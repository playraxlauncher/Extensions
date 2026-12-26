"""What was listened to, for Playrax's statistics: which songs, on which service, and during which games.

Only what was really heard counts, in seconds, and it all stays on this
computer. What a station or another program does not say the name of is
counted as what it is called.
"""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal

from playrax.api import tr
from playrax.api.stats import Ask, Bar, Bars, Columns, Facts, Figure, Figures, Series, Shares, Week, long, number, percent

from .history import SOON
from .model import songs

#: How often it is looked what plays, and how often that is handed on, in seconds.
LOOKS, SAYS = 5.0, 60.0
#: A song that was heard for this long was listened to, and not only skipped through.
HEARD = 30.0


class Listening(QObject):
    #: What plays has been on for long enough to be remembered.
    began = Signal()

    def __init__(self, extension):
        super().__init__()
        self.ext, self.hub, self.stats = extension, extension.hub, extension.api.stats
        self._timer = QTimer(self)
        self._timer.setInterval(round(LOOKS * 1000))
        self._timer.timeout.connect(self.look)
        self._at = self._said = time.monotonic()
        self._heard: dict[tuple[str, str, str], float] = defaultdict(float)           # (song, who by, service) and how long
        self._song: tuple = ()
        self._long = 0.0                                 # how much was heard of what plays
        self.hub.changed.connect(self.look)

    def look(self) -> None:
        """Count what has passed since the last time, for what was playing in it."""
        now, playing = time.monotonic(), self.hub.now
        passed, self._at = now - self._at, now
        if self._song and 0 < passed < LOOKS * 4:        # longer than that, and the computer was asleep
            self._heard[self._song] += passed
            before, self._long = self._long, self._long + passed
            if before < SOON <= self._long:
                self.began.emit()
            if before < HEARD <= self._long:
                self.stats.count("songs", label=self._called(self._song), part=self._song[2])
        track, source = playing.track, self.hub.current
        song = (track.title, track.by, source.name) if playing.playing and not playing.loading and not playing.advert and track is not None and source is not None else ()
        if song != self._song:
            self._song, self._long = song, 0.0
            self.say()
        if now - self._said >= SAYS:
            self.say()
        if bool(song) != self._timer.isActive():
            self._timer.start() if song else self._timer.stop()

    @staticmethod
    def _called(song: tuple[str, str, str]) -> str:
        return " – ".join(filter(None, (song[0], song[1])))

    def say(self) -> None:
        self._said = time.monotonic()
        heard, self._heard = self._heard, defaultdict(float)
        for song, seconds in heard.items():
            if seconds >= 1:
                self.stats.count("listened", seconds, label=self._called(song), part=song[2])
                if song[1]:
                    self.stats.count("artists", seconds, label=song[1], part=song[2])

    def close(self) -> None:
        self.look()
        self.say()
        self._timer.stop()


# ── the page ─────────────────────────────────────────────────────────────────
def page(ask: Ask) -> list:
    total = ask.amount("listened")
    if total < 60:
        return []
    services, artists, heard = ask.by("listened", "part"), ask.by("artists"), ask.by("listened")
    played, times = ask.by("listened", "game"), ask.by("songs")
    before = ask.amount_before("listened")
    days = ask.by("listened", "day")
    figures = [Figure(tr("music_stats_listened"), long(total), change=(total - before) / before if before else None, icon="music"),
               Figure(tr("music_stats_songs"), number(len(heard)), songs(int(ask.amount("songs"))) + " " + tr("music_stats_in_all") if times else "", icon="list"),
               Figure(tr("music_stats_service"), next(iter(services), "–"), percent(next(iter(services.values()), 0) / total) if len(services) > 1 else "", icon="radio")]
    if artists:
        figures.append(Figure(tr("music_stats_artist"), next(iter(artists)), long(next(iter(artists.values()))), icon="user"))
    beside = sum(played.values())
    if ask.game is not None:
        if ask.sums.total:
            figures.append(Figure(tr("music_stats_share"), percent(min(1.0, total / ask.sums.total)), tr("music_stats_share_note"), icon="gamepad"))
    elif played:
        figures.append(Figure(tr("music_stats_playing"), long(beside), percent(beside / total), icon="gamepad"))
        if ask.sums.total:
            figures.append(Figure(tr("music_stats_share"), percent(min(1.0, beside / ask.sums.total)), tr("music_stats_share_note"), icon="headphones"))
    out: list = [Figures(figures)]
    if ask.period.kind != "day":
        by_day: dict = defaultdict(lambda: defaultdict(float))
        for c in ask.counted("listened"):
            by_day[datetime.fromtimestamp(c.when).date()][c.part] += c.amount
        out.append(Columns(tr("music_stats_when"), ask.over_time(by_day), [Series(name, name) for name in list(services)[:7]] if len(services) > 1 else [], unit="time"))
    if ask.game is None:
        out.append(Bars(tr("music_stats_games"), [Bar(ask.name(g), s, percent(min(1.0, s / ask.sums.by_game[g])) + " " + tr("music_stats_of_it") if ask.sums.by_game.get(g) else "", game=g) for g, s in played.items()], unit="time", note=tr("music_stats_games_note")))
    out += [Bars(tr("music_stats_artists"), [Bar(k, v) for k, v in artists.items()], unit="time"), Bars(tr("music_stats_top_songs"), [Bar(k, v, tr("music_stats_times", n=int(times[k])) if times.get(k, 0) > 1 else "") for k, v in heard.items()], unit="time")]
    if len(services) > 1:
        out.append(Shares(tr("music_stats_services"), [Bar(k, v) for k, v in services.items()], unit="time"))
    facts = _facts(ask, artists, played, times, days, total)
    if facts:
        out.append(Facts(tr("music_stats_facts"), facts))
    if ask.period.kind != "day":
        cells = [[0.0] * 24 for _ in range(7)]
        for c in ask.counted("listened"):
            at = datetime.fromtimestamp(c.when)
            cells[at.weekday()][at.hour] += c.amount
        out.append(Week(tr("music_stats_week"), cells, unit="time"))
    return [b for b in out if not isinstance(b, (Bars, Shares)) or b.items]


def _facts(ask: Ask, artists: dict, played: dict, times: dict, days: dict, total: float) -> list[tuple[str, str]]:
    out = []
    if ask.game is None and artists:
        with_: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for c in ask.counted("artists"):
            if c.game:
                with_[c.game][c.label] += c.amount
        for game in list(played)[:3]:
            some = with_.get(game)
            if some and played[game] > 1800:
                best = max(some, key=some.get)
                if some[best] / played[game] > 0.3:
                    out.append(("headphones", tr("music_stats_fact_with", game=ask.name(game), artist=best)))
    quiet = [g for g, s in ask.sums.top(8) if s > 3 * 3600 and played.get(g, 0) < s * 0.02] if ask.game is None and played else []
    if quiet:
        out.append(("volume", tr("music_stats_fact_quiet", game=ask.name(quiet[0]))))
    if times:
        most = next(iter(times))
        if times[most] >= 5:
            out.append(("repeat", tr("music_stats_fact_repeat", song=most, n=int(times[most]))))
    if len(days) > 2:
        best = max(days, key=days.get)
        out.append(("star", tr("music_stats_fact_day", day=f"{best.day}.{best.month}.", time=long(days[best]))))
    return out[:5]


__all__ = ["Listening", "page"]
