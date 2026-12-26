"""Achievements in Playrax's statistics. Nothing is counted for this: when each of them was unlocked is written down already, by Steam or whatever runs the game."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime

from playrax.api.stats import Bar, Bars, Columns, Facts, Figure, Figures, Series, Week, number, percent

log = logging.getLogger(__name__)

#: As many games have a colour of their own over time.
COLOURED = 5


def unlocked(extension, ask) -> tuple[list[tuple], dict[str, tuple[int, int]]]:
    """``(when, game, definition)`` for every one, and how many of how many there are for each game."""
    some, done = [], {}
    for game in [ask.game] if ask.game is not None else [g for g in ask.games.values() if ask.total(g.id) > 60]:
        try:
            found = extension.state_for(game)
        except Exception:                                # noqa: BLE001 – one game with something odd in its files is not all of them
            log.debug("the achievements of %s could not be read", game.id, exc_info=True)
            continue
        if found is None:
            continue
        schema, states, _where = found
        earned = [s for s in states.values() if s.earned]
        done[game.id] = (len(earned), max(len(schema.entries), len(earned)))
        some += [(s.earned_at, game.id, schema.get(s.key)) for s in earned if s.earned_at]
    return sorted(some, key=lambda one: one[0]), done


def page(extension, ask) -> list:
    every, done = unlocked(extension, ask)
    done = {g: d for g, d in done.items() if d[1]}
    if not done:
        return []
    now = [one for one in every if ask.period.began <= one[0] < ask.period.ended]
    earlier = ask.period.step(-1) if ask.period.kind != "all" else None
    before = sum(earlier.began <= one[0] < earlier.began + (earlier.ended - earlier.began) * (ask.period.past if ask.period.now else 1) for one in every) if earlier else 0
    rare = sorted((one for one in now if one[2].percent is not None), key=lambda one: one[2].percent)
    by_game: dict[str, int] = defaultdict(int)
    for _at, game, _d in now:
        by_game[game] += 1
    figures = [Figure("Unlocked", number(len(now)), change=(len(now) - before) / before if before else None, icon="trophy")]
    if ask.sums.total > 3600 and now:
        figures.append(Figure("An hour of playing", f"{len(now) / (ask.sums.total / 3600):.1f}", "unlocked in it", icon="clock"))
    if rare:
        figures.append(Figure("Rarest", percent(rare[0][2].percent / 100), rare[0][2].label, icon="star"))
    if ask.period.kind == "all":
        have, whole = sum(d[0] for d in done.values()), sum(d[1] for d in done.values())
        figures.append(Figure("Of all there are", percent(have / whole), f"{number(have)} of {number(whole)}", icon="check"))
        if ask.game is None:
            perfect = [g for g, d in done.items() if d[0] == d[1]]
            figures.append(Figure("Complete", number(len(perfect)), "games with all of them", icon="trophy"))
    out: list = [Figures(figures)]
    if not now:
        return out
    if ask.period.kind != "day":
        order, days = sorted(by_game, key=lambda g: -by_game[g]), defaultdict(lambda: defaultdict(float))
        own = order[:COLOURED]
        for at, game, _d in now:
            days[datetime.fromtimestamp(at).date()][game if ask.game is None and game in own else "" if ask.game is not None else "…"] += 1
        series = [Series(g, ask.name(g), g) for g in own] + ([Series("…", "Others")] if len(order) > COLOURED else []) if ask.game is None else []
        out.append(Columns("Unlocked over time", ask.over_time(days), series, unit="count"))
    if ask.game is None:
        out += [Bars("By game", [Bar(ask.name(g), n, f"{done[g][0]} of {done[g][1]}" if g in done else "", game=g) for g, n in by_game.items()], unit="count"),
                Bars("Nearly complete", [Bar(ask.name(g), d[0] / d[1], f"{d[1] - d[0]} to go", game=g) for g, d in done.items() if 0.6 <= d[0] / d[1] < 1], unit="share")]
    out.append(Bars("Rarest", [Bar(d.label, d.percent / 100, ask.name(g) if ask.game is None else datetime.fromtimestamp(at).strftime("%Y-%m-%d")) for at, g, d in rare[:20]], unit="share", ordered=True, note="How many players have them."))
    lines = []
    days_ = defaultdict(int)
    for at, _g, _d in now:
        days_[datetime.fromtimestamp(at).date()] += 1
    best = max(days_, key=days_.get)
    if days_[best] >= 3:
        lines.append(("star", f"{days_[best]} on one day, {best:%Y-%m-%d}."))
    if len(now) > 1:
        gap, at = max((b[0] - a[0], b[0]) for a, b in zip(now, now[1:], strict=False))
        if gap > 14 * 86400:
            lines.append(("clock", f"The longest wait for one was {gap // 86400} days, until {datetime.fromtimestamp(at):%Y-%m-%d}."))
    late = sum(datetime.fromtimestamp(at).hour in (23, 0, 1, 2, 3, 4) for at, _g, _d in now)
    if late / len(now) > 0.25 and len(now) > 7:
        lines.append(("moon", f"{percent(late / len(now))} of them came after eleven at night."))
    if lines:
        out.append(Facts("Worth knowing", lines))
    if ask.period.kind != "day" and len(now) > 9:
        cells = [[0.0] * 24 for _ in range(7)]
        for at, _g, _d in now:
            when = datetime.fromtimestamp(at)
            cells[when.weekday()][when.hour] += 1
        out.append(Week("When in the week", cells, unit="count"))
    return [b for b in out if not isinstance(b, Bars) or b.items]


__all__ = ["page", "unlocked"]
