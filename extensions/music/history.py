"""Every song that was heard, the newest first: when, on which service, during which game, and whether it was liked.

It is a file with a line for each on this computer, and nobody else sees it.
A line is added when a song has been heard for a few seconds, and another when
it is liked after that. The file is written off the interface thread.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from PySide6.QtCore import QObject, Signal

from playrax.api import tr

from .model import Thing
from playrax.api import clock as clocks

FILE = "history.jsonl"
#: How many are kept, and how many more there may be before the oldest are let go of.
MOST, SPARE = 10_000, 1_500
#: A song that was on for this long, in seconds, is one that was heard. Less is looking for something.
SOON = 8.0
#: The same song again within this time, in seconds, is not another one: it was paused, or Playrax was restarted.
SAME = 600.0


@dataclass
class Heard:
    when: float
    thing: Thing
    service: str = ""
    game: str = ""
    liked: bool = False
    id: str = field(default="", compare=False)

    @property
    def day(self) -> date:
        return datetime.fromtimestamp(self.when).date()

    @property
    def clock(self) -> str:
        return clocks.text(self.when)

    def about(self, words: str) -> bool:
        there = f"{self.thing.title} {self.thing.by} {self.thing.album} {self.service} {self.game}".casefold()
        return all(w in there for w in words.casefold().split())


class History(QObject):
    changed = Signal()

    def __init__(self, hub):
        super().__init__()
        self.hub, self.api = hub, hub.api
        self.path = self.api.storage.path(FILE)
        self._lock = threading.Lock()
        self._lines: list[str] = []
        self.some: list[Heard] = self._read()            # the oldest first
        hub.changed.connect(self._look)

    # ── the file ──
    def _read(self) -> list[Heard]:
        out: list[Heard] = []
        by: dict[str, Heard] = {}
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return out
        for line in lines:
            try:
                said = json.loads(line)
                if "like" in said:
                    if said["like"] in by:
                        by[said["like"]].liked = bool(said["on"])
                    continue
                one = Heard(float(said["when"]), Thing.unpack(said["song"]), str(said.get("service") or ""), str(said.get("game") or ""), bool(said.get("liked")), str(said["id"]))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue                                 # cut off in the middle by a computer that went out
            by[one.id] = one
            out.append(one)
        if len(out) > MOST + SPARE:
            out = out[-MOST:]
            self._put("".join(self._line(one) for one in out), anew=True)
        return out

    @staticmethod
    def _line(one: Heard) -> str:
        return json.dumps({"id": one.id, "when": round(one.when), "song": one.thing.pack(), **({"service": one.service} if one.service else {}), **({"game": one.game} if one.game else {}), **({"liked": True} if one.liked else {})}, ensure_ascii=False) + "\n"

    def _put(self, words: str, *, anew: bool = False) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if anew:
                part = self.path.with_suffix(".part")
                part.write_text(words, encoding="utf-8")
                part.replace(self.path)
            else:
                with self.path.open("a", encoding="utf-8") as file:
                    file.write(words)

    def _flush(self) -> None:
        with self._lock:                                 # in the order they were said, whoever of the workers is first
            lines, self._lines = self._lines, []
            if lines:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as file:
                    file.writelines(lines)

    def _say(self, line: str) -> None:
        self._lines.append(line)
        self.api.jobs.run_async(self._flush)

    def close(self) -> None:
        self._flush()

    # ── what is heard ──
    @property
    def on(self) -> bool:
        return self.api.config.get("history", True) is not False

    def heard(self) -> None:
        """What plays has been on for long enough."""
        now, source = self.hub.now, self.hub.current
        if not self.on or now.track is None or source is None or not now.track.title:
            return
        track, last = now.track, self.some[-1] if self.some else None
        if last is not None and self._same(last.thing, track) and time.time() - last.when < max(SAME, now.length):
            return
        one = Heard(time.time(), replace(track, source=track.source or source.id), source.name, self.hub.playing_game, bool(now.liked), f"{time.time_ns():x}")
        self.some.append(one)
        if len(self.some) > MOST + SPARE:
            del self.some[:SPARE]
        self._say(self._line(one))
        self.changed.emit()

    @staticmethod
    def _same(one: Thing, other: Thing) -> bool:
        return (one.title, one.by) == (other.title, other.by)

    def _look(self) -> None:
        """Whether what plays has been liked since, or is not any more."""
        now, last = self.hub.now, self.some[-1] if self.some else None
        if last is not None and now.track is not None and now.liked is not None and now.liked != last.liked and self._same(last.thing, now.track):
            self._mark(last, now.liked)

    def _mark(self, one: Heard, on: bool) -> None:
        one.liked = on
        self._say(json.dumps({"like": one.id, "on": on}) + "\n")
        self.changed.emit()

    def liked(self, thing: Thing, on: bool) -> None:
        """Somebody has pressed the heart of a song: every time it was heard is that of one they like."""
        for one in self.some:
            if one.liked != on and (one.thing.source, one.thing.id) == (thing.source, thing.id) and self._same(one.thing, thing):
                self._mark(one, on)

    # ── looking at it ──
    def find(self, *, liked: bool = False, games: bool = False, service: str = "", words: str = "") -> list[Heard]:
        """The newest first."""
        return [h for h in reversed(self.some) if (not liked or h.liked) and (not games or h.game) and (not service or h.service == service) and (not words or h.about(words))]

    def services(self) -> list[str]:
        return list(dict.fromkeys(h.service for h in reversed(self.some) if h.service))

    def forget(self) -> None:
        self.some.clear()
        self._lines.clear()
        self._put("", anew=True)
        self.changed.emit()


def day_name(day: date) -> str:
    ago = (date.today() - day).days
    if ago < 2:
        return tr("music_today" if ago < 1 else "music_yesterday")
    return f"{tr(f'music_day_{day.weekday()}')}, {day.day}.{day.month}." + (f"{day.year}" if day.year != date.today().year else "")


__all__ = ["Heard", "History", "SOON", "day_name"]
