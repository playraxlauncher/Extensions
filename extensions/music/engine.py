"""Plays files and addresses, through Qt. One for all the sources that have those.

Two players take turns: while one plays the end of a song the other already
has the next one open, so that an album made to go on does.

A station is another matter. It goes on whether anybody listens or not, so it
is never paused: it is left, and joined again where it is by then. It is
looked after while it plays, for one that has gone quiet says nothing about it,
and it is known how far what is heard is behind what the station sends.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import random
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

from .model import Now, Thing
from .source import Streamed

#: How long before its end the next song is opened, in milliseconds.
AHEAD = 12000
#: How many that cannot be played are passed over before it is given up.
PATIENCE = 4
#: A station that is not heard any further for this long is joined again, in seconds, and how long it may take to begin.
QUIET, JOINS = 9.0, 20.0
#: What is heard is never exactly what is sent. Further behind than this, in seconds, and the station is joined anew.
BEHIND = 25.0
#: A station that cannot be had is tried again after so many seconds, one after the other. Then it is given up.
TRIES = (1, 2, 4, 8, 15, 30, 60)
#: And after so many seconds of music all of that is forgotten.
GOOD = 30.0


def hush() -> None:
    """Have FFmpeg, which Qt plays with, keep to itself what it finds odd in a stream: it wrote a line to the terminal
    for every small hiccup of a station. What cannot be played at all still says so by way of the player."""
    with contextlib.suppress(OSError, AttributeError, IndexError):
        for path in {line.split(maxsplit=5)[5].strip() for line in open("/proc/self/maps", encoding="utf-8", errors="replace") if "/libavutil" in line}:
            ctypes.CDLL(path).av_log_set_level(8)        # AV_LOG_FATAL


def silent() -> bool:
    """Whether this Playrax is not to be heard: see its own ``PLAYRAX_SILENT``."""
    return os.environ.get("PLAYRAX_SILENT", "").strip() not in ("", "0") or os.environ.get("QT_QPA_PLATFORM") == "offscreen"


class Engine(QObject):
    changed = Signal()
    trouble = Signal(str)

    def __init__(self, api, find: Callable[[str], Streamed | None]):
        super().__init__()
        self.api, self._find = api, find
        self.source: Streamed | None = None
        self.queue: list[Thing] = []
        self.order: list[int] = []                       # the places in the queue, in the order they are played
        self.at = -1                                     # where in that order it is
        self.of = ""
        kept = api.storage.load("player.json", {}) or {}
        self.volume = float(kept.get("volume", 0.8))
        self.shuffle, self.repeat = bool(kept.get("shuffle")), str(kept.get("repeat") or "off")
        self._players: list = []                         # (player, sound), made when something is played for the first time
        self._turn = 0
        self._ready: int | None = None                   # the place in the order the other player has open
        self._failed = 0
        self._playing = False
        self._length = 0.0
        self._new = True                                 # whether what plays has only just been started
        self._start_at = 0.0                             # where to go on in a song from last time
        self._joined = 0.0                               # when the station that plays was last joined
        self._last, self._moved_at = -1, 0.0             # how far it was then, and when it last got any further
        self._tries = 0
        self._watch = QTimer(self)
        self._watch.setInterval(1000)
        self._watch.timeout.connect(self._look_after)
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.timeout.connect(self._join)
        self._keep = QTimer(self)
        self._keep.setSingleShot(True)
        self._keep.setInterval(1500)
        self._keep.timeout.connect(self.save)
        self._kept_queue = api.storage.load("queue.json", {}) or {}

    # ── from one time to the next ──
    def restore(self) -> bool:
        """Have what was played last time there again, without playing it. Once its source is there."""
        kept = self._kept_queue
        source = self._find(str(kept.get("source") or "")) if kept.get("queue") else None
        if source is None or self.source is not None:
            return False
        self._kept_queue = {}
        self.source, self.of = source, str(kept.get("of") or "")
        self.queue = [Thing.unpack(t) for t in kept["queue"]]
        order = [i for i in kept.get("order") or [] if 0 <= i < len(self.queue)]
        self.order = order if len(order) == len(self.queue) else list(range(len(self.queue)))
        self.at = max(0, min(int(kept.get("at") or 0), len(self.order) - 1))
        self._start_at = 0.0 if self._station else float(kept.get("seconds") or 0)       # there is no such place in what is sent now
        self._tell()
        return True

    def save(self) -> None:
        self.api.storage.save("player.json", {"volume": round(self.volume, 3), "shuffle": self.shuffle, "repeat": self.repeat})
        if self.source is None:
            return
        # Round what is playing: a library of ten thousand is not written down for the sake of the next one.
        first = max(0, self.at - 50)
        near = self.order[first:first + 400]
        self.api.storage.save("queue.json", {"source": self.source.id, "of": self.of, "at": self.at - first, "seconds": 0 if self._station else round(self.source.now.position), "order": list(range(len(near))),
                                             "queue": [self.queue[i].pack() for i in near]} if near else {})

    # ── what is playing ──
    @property
    def track(self) -> Thing | None:
        return self.queue[self.order[self.at]] if 0 <= self.at < len(self.order) else None

    @property
    def _station(self) -> bool:
        track = self.track
        return track is not None and track.kind == "station"

    @property
    def late(self) -> float:
        """How many seconds what is heard of a station is behind what it sends. It sends a few at once when it is joined, and whatever the network held up comes on top of that."""
        if not self._station or not self._playing or not self._joined or not self._players:
            return 0.0
        heard = self._players[self._turn][0].position() / 1000
        return max(0.0, time.monotonic() - self._joined + self.source.ahead - heard) if heard > 0 else self.source.ahead

    def _tell(self) -> None:
        if self.source is None:
            return
        track = self.track
        at = self._start_at if self._start_at else self._players[self._turn][0].position() / 1000 if self._players and track is not None else 0.0
        station = self._station
        length = self._length or (track.seconds if track is not None else 0.0)
        if station:                                      # it goes on for ever, but the song that is on there may not
            # Its own clock: the one of the player begins anew wherever the station does, which with some is every song.
            was = self.source.now
            at = was.position if was.track is not None and was.track.id == track.id and not self._new and was.length <= 0 else 0.0
            track, length = self.source.live(track), 0.0
            if track.data.get("began"):
                length = float(track.data.get("lasts") or 0)
                at = max(0.0, time.time() - self.late - float(track.data["began"]))
                at = min(at, length) if length else at
        self.source.now = Now(track, self._playing and track is not None, at, length=length, shuffle=None if station else self.shuffle,
                              repeat=None if station else self.repeat, volume=self.volume, liked=self.source.liked(track) if track is not None and self.source.can_like(track) else None, of=self.of,
                              seeks=not station, skips=self._after() is not None, returns=track is not None, loading=self._playing and self._loads())
        self.source.changed.emit()
        self.changed.emit()
        self._keep.start()

    def _loads(self) -> bool:
        """Whether it is still being fetched, or has run out of what came over the network. A file is there at once."""
        from PySide6.QtMultimedia import QMediaPlayer
        if not self._players:
            return False
        if self._station and (self._again.isActive() or self._last <= 0):
            return True
        player, kinds = self._players[self._turn][0], QMediaPlayer.MediaStatus
        if player.source().isLocalFile():
            return False
        return player.mediaStatus() in (kinds.LoadingMedia, kinds.StalledMedia) or player.mediaStatus() == kinds.BufferingMedia and player.position() == 0

    def renew(self, source: Streamed) -> None:
        """Something else is on at a station: see :meth:`~.source.Streamed.live`."""
        if self.source is source:
            self._tell()

    def upcoming(self) -> list[Thing]:
        if self.track is not None and self.track.kind == "station":
            return []                                    # nobody knows that
        return [self.queue[i] for i in self.order[self.at + 1:self.at + 101]]

    # ── the two players ──
    def _made(self) -> list:
        if not self._players:
            from PySide6.QtCore import QLoggingCategory
            from PySide6.QtMultimedia import QAudioBufferOutput, QAudioOutput, QMediaPlayer
            # It writes down every address it opens, and in one of a server's there is what somebody signs in with.
            QLoggingCategory.setFilterRules("qt.multimedia.*=false")
            for n in range(2):
                player = QMediaPlayer(self)
                sound = None
                if not silent():
                    sound = QAudioOutput(self)
                    sound.setVolume(self._loudness())
                    player.setAudioOutput(sound)
                else:                                    # without any output it would never say that a song is over
                    player.setAudioBufferOutput(QAudioBufferOutput(player))
                player.positionChanged.connect(lambda ms, n=n: self._moved(n, ms))
                player.durationChanged.connect(lambda ms, n=n: self._measured(n, ms))
                player.mediaStatusChanged.connect(lambda status, n=n: self._status(n, status))
                player.errorOccurred.connect(lambda _e, words, n=n: self._error(n, words))
                player.playbackStateChanged.connect(lambda state, n=n: self._state(n, state))
                self._players.append((player, sound))
            hush()
        return self._players

    def _loudness(self) -> float:
        """As loud as it is heard, and not as it is reckoned: half of the way is to sound like half."""
        return self.volume ** 3 if self.volume < 1 else 1.0

    def _url(self, thing: Thing) -> QUrl:
        address = self.source.address(thing) if self.source is not None else ""
        return QUrl(address) if "://" in address else QUrl.fromLocalFile(address)

    def _start(self, at: int) -> None:
        """Play what is at a place in the order."""
        players = self._made()
        self.at = at
        self._again.stop()
        self._tries = 0
        if self._station:
            self._ready, self._new, self._length, self._start_at, self._playing = None, True, 0.0, 0.0, True
            self._join()
            self.source.heard(self.track, 0.0, ended=False)
            self._new = False
            return
        self._watch.stop()
        if self._ready == at:                            # it is open already
            players[self._turn][0].stop()
            self._turn = 1 - self._turn
        else:
            players[self._turn][0].stop()
            players[1 - self._turn][0].stop()
            players[self._turn][0].setSource(self._url(self.track))
        self._ready = None
        self._new = True
        player = players[self._turn][0]
        self._length = player.duration() / 1000
        self._playing = True
        player.play()
        self._to_place()
        self.source.heard(self.track, 0.0, ended=False)
        self._tell()
        self._new = False

    # ── a station ──
    def _join(self) -> None:
        """Have the station from now on, whatever there was of it before."""
        if not self._station or not self._playing:
            return
        players = self._made()
        for player, _sound in players:
            player.stop()
            player.setSource(QUrl())                     # or what was still to be played of it would be
        self._last, self._joined = -1, time.monotonic()
        self._moved_at = self._joined
        player = players[self._turn][0]
        player.setSource(self._url(self.track))
        player.play()
        self._watch.start()
        self._tell()

    def _leave(self) -> None:
        self._watch.stop()
        self._again.stop()
        self._joined, self._last = 0.0, -1
        for player, _sound in self._players:
            player.stop()
            player.setSource(QUrl())

    def _look_after(self) -> None:
        """Whether the station is still to be heard. Nobody says so when it is not."""
        if not self._station or not self._playing:
            self._watch.stop()
            return
        if self._again.isActive():
            return
        now, at = time.monotonic(), self._players[self._turn][0].position()
        if at != self._last and at > 0:
            if 0 < at < self._last - 1500:               # some begin their clock anew with every song: it is as far behind as it was
                self._joined += (self._last - at) / 1000 + now - self._moved_at
            first, self._last, self._moved_at = self._last <= 0, at, now
            if now - self._joined > GOOD:
                self._tries = 0
            if first:
                self._tell()                             # it is heard now, and its clock is known
            if self.late > BEHIND + self.source.ahead:
                self.api.log.info("%s was %d s behind", self.track.title, self.late)
                self._join()
        elif now - self._moved_at > (QUIET if self._last > 0 else JOINS):
            self._lost("it has gone quiet")

    def _lost(self, why: str) -> None:
        """The station is not there any more, or not yet: a little later it may be."""
        if self._again.isActive():
            return
        self.api.log.info("%s: %s", self.track.title, why)
        for player, _sound in self._players:
            player.stop()
        if self._tries >= len(TRIES):
            title = self.track.title
            self._playing, self._tries = False, 0
            self._leave()
            self._tell()
            self.trouble.emit(title)
            return
        self._again.start(round(TRIES[self._tries] * 1000))
        self._tries += 1
        self._tell()

    def _to_place(self) -> None:
        """Go to where it is to go on from. A file that is still being opened has no places yet, and forgets that it was asked."""
        from PySide6.QtMultimedia import QMediaPlayer
        player = self._players[self._turn][0]
        if self._start_at and player.mediaStatus() not in (QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.MediaStatus.LoadingMedia):
            start, self._start_at = self._start_at, 0.0
            player.setPosition(round(start * 1000))

    def _moved(self, n: int, ms: int) -> None:
        if n != self._turn or not self._players or self._ready is not None or self._length <= 0:
            return
        if self._length * 1000 - ms < AHEAD and self._playing and self.repeat != "one":
            to = self._after()
            if to is not None and self.track.kind != "station":
                self._ready = to
                other = self._players[1 - self._turn][0]
                other.setSource(self._url(self.queue[self.order[to]]))
                other.pause()

    def _measured(self, n: int, ms: int) -> None:
        if n == self._turn and ms > 0 and not self._station and abs(self._length - ms / 1000) > 0.5:
            self._length = ms / 1000
            self._tell()

    def _state(self, n: int, _state) -> None:
        if n == self._turn and self._playing:
            self._failed = self._failed if self._players[n][0].position() == 0 else 0

    def _status(self, n: int, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        if n != self._turn:
            return
        if self._station:
            if self._playing and status in (QMediaPlayer.MediaStatus.EndOfMedia, QMediaPlayer.MediaStatus.InvalidMedia):
                QTimer.singleShot(0, self, lambda: self._lost("it has ended") if self._station and self._playing else None)
            return
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._playing:
            self._failed = 0
            self.source.heard(self.track, self._length, ended=True)
            to = self.at if self.repeat == "one" else self._after()
            QTimer.singleShot(0, lambda: self._go(to))   # not from inside of what the player is telling
        elif status in (QMediaPlayer.MediaStatus.BufferedMedia, QMediaPlayer.MediaStatus.LoadedMedia):
            self._to_place()
            self._tell()                                 # the clock begins when it is heard, and not when it was asked for
        elif status in (QMediaPlayer.MediaStatus.LoadingMedia, QMediaPlayer.MediaStatus.BufferingMedia, QMediaPlayer.MediaStatus.StalledMedia) and self._playing:
            self._tell()

    def _error(self, n: int, words: str) -> None:
        if n != self._turn:
            self._ready = None
            return
        track = self.track
        if track is None:
            return                                       # it was closed while it was still being opened
        if self._station:
            if self._playing:
                QTimer.singleShot(0, self, lambda: self._lost(words) if self._station and self._playing else None)
            return
        self.api.log.info("%s could not be played: %s", track.title, words)
        self._failed += 1
        to = self._after()
        if self._failed < PATIENCE and to is not None and self.repeat != "one":
            QTimer.singleShot(0, lambda: self._go(to))
            return
        self._playing = False
        self._failed = 0
        self._tell()
        self.trouble.emit(track.title)

    # ── being told ──
    def _after(self) -> int | None:
        if self.at + 1 < len(self.order):
            return self.at + 1
        return 0 if self.repeat == "all" and self.order else None

    def _go(self, to: int | None) -> None:
        if not self.order:
            return                                       # everything was closed in the meantime
        if to is None:                                   # the end of all of it: back to the beginning, and quiet
            self._playing = False
            self.at, self._length = 0 if self.order else -1, 0.0
            for player, _sound in self._players:
                player.stop()
            self._ready = None
            if self._players and self.track is not None:
                self._players[self._turn][0].setSource(self._url(self.track))
            self._tell()
            return
        self._start_at = 0.0
        self._start(to)

    def _mix(self, first: int) -> None:
        rest = [i for i in range(len(self.queue)) if i != first]
        random.shuffle(rest)
        self.order, self.at = [first, *rest], 0

    def play(self, source: Streamed, things: list[Thing], at: int, of: str, *, shuffle: bool = False) -> None:
        if not things:
            return
        old, self.source = self.source, source
        if old is not None and old is not source:
            old.now = Now()
            old.changed.emit()
        self._leave()
        self.queue, self.of, self._failed, self._ready, self._start_at = list(things), of, 0, None, 0.0
        at = max(0, min(at, len(things) - 1))
        if shuffle:
            self.shuffle = True
            at = random.randrange(len(things))
        if self.shuffle and len(things) > 1:
            self._mix(at)
        else:
            self.order, self.at = list(range(len(things))), at
        self._start(self.at)

    def pause(self) -> None:
        if self._playing and self._players:
            self._playing = False
            if self._station:
                self._leave()
            else:
                self._players[self._turn][0].pause()
            self._tell()

    def resume(self) -> None:
        if self._playing or self.track is None:
            return
        if self._station or not self._players or self._players[self._turn][0].source().isEmpty():
            self._start(self.at)
            return
        self._playing = True
        self._players[self._turn][0].play()
        self._tell()

    def next(self) -> None:
        to = self._after()
        if to is not None:
            self._heard_some()
            self._go(to)

    def previous(self) -> None:
        if self.track is None:
            return
        if not self._station and (self.source.now.position > 4 or self.at == 0):
            self.seek(0)
        else:
            self._heard_some()
            self._go(max(0, self.at - 1))

    def _heard_some(self) -> None:
        if self._players:
            self.source.heard(self.track, self._players[self._turn][0].position() / 1000, ended=False)

    def jump(self, i: int) -> None:
        if 0 <= self.at + 1 + i < len(self.order):
            self._heard_some()
            self._go(self.at + 1 + i)

    def drop(self, i: int) -> None:
        """One that was to come is not played."""
        at = self.at + 1 + i
        if i >= 0 and at < len(self.order):
            gone = self.order.pop(at)
            del self.queue[gone]
            self.order = [n - (n > gone) for n in self.order]
            self._ready = None
            self._tell()

    def seek(self, seconds: float) -> None:
        if self.track is None or self.track.kind == "station":
            return
        self._start_at = max(0.001, seconds)
        if self._players and not self._players[self._turn][0].source().isEmpty():
            self._to_place()
        self._tell()

    def set_volume(self, loud: float) -> None:
        self.volume = max(0.0, min(1.0, loud))
        for _player, sound in self._players:
            if sound is not None:
                sound.setVolume(self._loudness())
        self._tell()

    def set_shuffle(self, on: bool) -> None:
        self.shuffle = bool(on)
        if 0 <= self.at < len(self.order):
            now = self.order[self.at]
            if on:
                self._mix(now)
            else:
                self.order, self.at = list(range(len(self.queue))), now
            self._ready = None
        self._tell()

    def set_repeat(self, how: str) -> None:
        self.repeat = how
        self._ready = None
        self._tell()

    def enqueue(self, source: Streamed, thing: Thing) -> bool:
        if self.source is not source or self.track is None:
            return False
        self.queue.append(thing)
        self.order.insert(self.at + 1, len(self.queue) - 1)
        self._ready = None
        self._tell()
        return True

    def forget(self, source: Streamed) -> None:
        """A source is gone, and what it was playing with it."""
        if self.source is source:
            self.stop()
            self.source, self.queue, self.order, self.at = None, [], [], -1

    def clear(self) -> None:
        """Stop, and have nothing there that could go on, now or the next time."""
        source = self.source
        if source is None:
            return
        self._heard_some()
        self._playing, self._start_at, self._ready, self._length = False, 0.0, None, 0.0
        self._leave()
        for player, _sound in self._players:
            player.stop()
            player.setSource(QUrl())
        self.queue, self.order, self.at, self.of = [], [], -1, ""
        self._tell()
        self._keep.stop()
        self.save()
        self.source = None

    def stop(self) -> None:
        self._keep.stop()
        if self.source is not None:
            self.save()
        self._playing = False
        self._leave()


__all__ = ["Engine", "silent"]
