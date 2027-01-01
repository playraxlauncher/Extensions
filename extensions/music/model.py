"""What music is made of here: a thing with a name and a cover, a shelf of them, and what is playing now."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field, replace

from playrax.api import tr

#: What can be played by itself. Everything else is opened, and has these in it.
PLAYED = ("track", "episode", "station")


@dataclass
class Thing:
    """A song, an album, an artist, a playlist, a station. ``id`` is the source's own word for it."""

    id: str
    kind: str                                     # track, episode, station, album, artist, playlist, show, folder
    title: str
    by: str = ""
    album: str = ""
    cover: str = ""                               # an address, a file, or what the source reads itself: see Covers
    seconds: float = 0.0
    note: str = ""                                # something short: the year, how many songs
    source: str = ""
    data: dict = field(default_factory=dict)      # whatever the source needs to play it

    @property
    def played(self) -> bool:
        return self.kind in PLAYED

    @property
    def line(self) -> str:
        """What is written under its title."""
        return self.by or self.note

    def pack(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v}

    @classmethod
    def unpack(cls, said: dict) -> "Thing":
        known = {k: said[k] for k in cls.__dataclass_fields__ if k in said}
        return cls(**{"id": "", "kind": "track", "title": "", **known})


@dataclass
class Shelf:
    """Things that belong together, under a heading. ``more`` is a thing that opens to all of them."""

    title: str
    things: list[Thing] = field(default_factory=list)
    more: Thing | None = None


@dataclass
class Now:
    """What a source is playing, and what can be done about it. ``None`` for something that it has no such thing as."""

    track: Thing | None = None
    playing: bool = False
    at: float = 0.0                               # seconds, as they were at ``since``
    since: float = field(default_factory=lambda: time.monotonic())
    length: float = 0.0
    shuffle: bool | None = None
    repeat: str | None = None                     # "off", "all" or "one"
    volume: float | None = None                   # 0 to 1
    liked: bool | None = None
    of: str = ""                                  # the playlist or the album it is played from
    seeks: bool = True
    skips: bool = True
    returns: bool = True                          # whether there is a way back to the one before
    advert: bool = False
    loading: bool = False                         # it was told to play, and is not to be heard yet
    asks: str = ""                                # what has to be answered before it goes on, in a few words

    @property
    def position(self) -> float:
        at = self.at + (time.monotonic() - self.since if self.playing and not self.loading else 0.0)
        return max(0.0, min(at, self.length) if self.length > 0 else at)

    @property
    def share(self) -> float:
        return self.position / self.length if self.length > 0 else -1.0

    @property
    def endless(self) -> bool:
        """A station that does not say how long its song is, or that has none: the time can be shown, and no end."""
        return self.track is not None and self.track.kind == "station" and self.length <= 0

    def but(self, **changes) -> "Now":
        """The same with something else in it, and the clock set to now."""
        return replace(self, **{"at": self.position, "since": time.monotonic(), **changes})


def clock(seconds: float) -> str:
    seconds = int(max(0, seconds))
    hours, minutes = seconds // 3600, seconds // 60 % 60
    return f"{hours}:{minutes:02}:{seconds % 60:02}" if hours else f"{minutes}:{seconds % 60:02}"


def songs(count: int) -> str:
    return tr("music_song") if count == 1 else tr("music_songs", count=count)


__all__ = ["PLAYED", "Now", "Shelf", "Thing", "clock", "songs"]
