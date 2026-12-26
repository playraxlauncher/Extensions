"""Plays files and addresses, through Qt. One for all the sources that have those.

Two players take turns: while one plays the end of a song the other already
has the next one open, so that an album made to go on does.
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
        self._start_at = float(kept.get("seconds") or 0)
        self._tell()
        return True

    def save(self) -> None:
        self.api.storage.save("player.json", {"volume": round(self.volume, 3), "shuffle": self.shuffle, "repeat": self.repeat})
        if self.source is None:
            return
        # Round what is playing: a library of ten thousand is not written down for the sake of the next one.
        first = max(0, self.at - 50)
        near = self.order[first:first + 400]
        self.api.storage.save("queue.json", {"source": self.source.id, "of": self.of, "at": self.at - first, "seconds": round(self.source.now.position), "order": list(range(len(near))),
                                             "queue": [self.queue[i].pack() for i in near]} if near else {})

    # ── what is playing ──
    @property
    def track(self) -> Thing | None:
        return self.queue[self.order[self.at]] if 0 <= self.at < len(self.order) else None

    def _tell(self) -> None:
        if self.source is None:
            return
        track = self.track
        at = self._start_at if self._start_at else self._players[self._turn][0].position() / 1000 if self._players and track is not None else 0.0
        station = track is not None and track.kind == "station"
        length = self._length or (track.seconds if track is not None else 0.0)
        if station:                                      # it goes on for ever, but the song that is on there may not
            # Its own clock: the one of the player begins anew wherever the station does, which with some is every song.
            was = self.source.now
            at = was.position if was.track is not None and was.track.id == track.id and not self._new and was.length <= 0 else 0.0
            track, length = self.source.live(track), 0.0
            if track.data.get("began") and track.data.get("lasts"):
                length = float(track.data["lasts"])
                at = max(0.0, min(length, time.time() - float(track.data["began"])))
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
        if n == self._turn and ms > 0 and abs(self._length - ms / 1000) > 0.5:
            self._length = ms / 1000
            self._tell()

    def _state(self, n: int, _state) -> None:
        if n == self._turn and self._playing:
            self._failed = self._failed if self._players[n][0].position() == 0 else 0

    def _status(self, n: int, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer
        if n != self._turn:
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
        self.api.log.info("%s could not be played: %s", track.title if track is not None else "?", words)
        self._failed += 1
        to = self._after()
        if self._failed < PATIENCE and to is not None and self.repeat != "one":
            QTimer.singleShot(0, lambda: self._go(to))
            return
        self._playing = False
        self._failed = 0
        self._tell()
        self.trouble.emit(track.title if track is not None else "")

    # ── being told ──
    def _after(self) -> int | None:
        if self.at + 1 < len(self.order):
            return self.at + 1
        return 0 if self.repeat == "all" and self.order else None

    def _go(self, to: int | None) -> None:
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
            self._players[self._turn][0].pause()
            self._tell()

    def resume(self) -> None:
        if self._playing or self.track is None:
            return
        if not self._players or self._players[self._turn][0].source().isEmpty():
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
        if self.source.now.position > 4 or self.at == 0:
            self.seek(0)
        else:
            self._heard_some()
            self._go(self.at - 1)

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
        for player, _sound in self._players:
            player.stop()


__all__ = ["Engine", "silent"]
