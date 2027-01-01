"""Music trackers: Last.fm, ListenBrainz and others that keep a list of what somebody has listened to.

A song counts once half of it was heard, or four minutes of it, which is the
rule all of them share. What cannot be sent is kept and sent later. Nothing is
sent anywhere before somebody has connected one of them, and only the names of
the song, the artist and the album, how long it is and when it was begun.

Last.fm:       https://www.last.fm/api/scrobbling
ListenBrainz:  https://listenbrainz.readthedocs.io/en/latest/users/api/core.html
Libre.fm speaks the language of the first. Maloja, Koito and others that one
runs oneself speak that of the second.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from dataclasses import asdict, dataclass

import requests
from PySide6.QtCore import QObject, QTimer, Signal

from playrax.api import tr

KEPT, WAITING = "trackers.json", "listens.json"
#: How often it is looked how much was heard, in seconds.
LOOKS = 5.0
#: A song counts after half of it or after this long, whichever comes first, and a shorter one than ``LEAST`` never does.
ENOUGH, LEAST = 240.0, 30.0
#: For something nobody says the length of, like a song at a station.
UNKNOWN = 60.0
#: Older ones are not taken by Last.fm, in seconds, and so many are sent at once.
OLDEST, MANY = 13 * 86400, 50
#: How many wait at most, and how long after a failure it is tried again, in seconds.
MOST, LATER = 5000, 300.0
#: How long a tracker that does not take the key is left alone, in seconds, and how often in a row Playrax's shared key may be out of reach
#: before somebody is told.
REST, PATIENCE = 3600.0, 3
#: Playrax's own key at Last.fm is in no file of any repository, so that its secret is not published. Where a
#: computer has it (``api.storage.app_key("lastfm")``) requests are signed there. For everybody else this address
#: signs them and keeps the secret to itself. It is not a secret. Its code is in Playrax, in tools/lastfm-signer.
SIGNER = "https://lastfm.playraxlauncher.com"


class Refused(Exception):
    """The tracker does not take it, whoever asks again: in words for a person. ``out`` when it is because of the account."""

    def __init__(self, words: str, out: bool = False, number: int = 0):
        super().__init__(words)
        self.out, self.number = out, number


class KeyRefused(Refused):
    """It is the key that is not accepted, and not the account: Playrax's, which everybody shares, or somebody's own."""


class Away(Exception):
    """It cannot be reached just now. ``key`` when that is because of the key: nobody signs with it, or too many use it."""

    def __init__(self, words: str = "", key: bool = False):
        super().__init__(words)
        self.key = key


@dataclass
class Listen:
    title: str
    by: str
    album: str = ""
    seconds: int = 0
    when: int = 0
    service: str = ""


class Tracker:
    """One of them, and the account somebody has there. Everything here that asks anything is for a worker."""

    id = name = icon = letter = colour = site = ""
    #: What is asked for to connect it: "browser", "token" or "address".
    way = "token"
    loves = True
    #: Whether it is asked with the key of Playrax that everybody shares, and not with one of somebody's own.
    shared = False

    def __init__(self, account: dict, ours: dict | None = None):
        self.account = account                    # what is kept of it: a token or a session, and who that is
        self.ours = ours or {}                    # Playrax's own key for it, where this computer has one
        self.trouble = ""
        self.rests, self.missed = 0.0, 0          # until when it is left alone, and how often in a row the key was out of reach

    @property
    def on(self) -> bool:
        return bool(self.account.get("token"))

    @property
    def user(self) -> str:
        return str(self.account.get("user") or "")

    def _ask(self, method: str, address: str, **more) -> requests.Response:
        try:
            return requests.request(method, address, headers={"User-Agent": "Playrax", **more.pop("headers", {})}, timeout=15, **more)
        except requests.RequestException as exc:
            raise Away(type(exc).__name__) from None          # without its address: there may be a key in that

    def now(self, listen: Listen) -> None: ...

    def send(self, listens: list[Listen]) -> None: ...

    def love(self, listen: Listen, on: bool) -> None: ...


class LastFm(Tracker):
    id, name, letter, colour, site, way = "lastfm", "Last.fm", "L", "#d51007", "https://www.last.fm", "browser"
    root, page = "https://ws.audioscrobbler.com/2.0/", "https://www.last.fm/api/auth/"

    @property
    def key(self) -> str:
        return str(self.account.get("key") or self.ours.get("key") or self._signers_key)

    @property
    def secret(self) -> str:
        return str(self.account.get("secret") or self.ours.get("secret") or "")

    #: The key a signer said it signs with. It is in the address of the page to say yes on, so it is no secret.
    _signers_key = ""

    @property
    def keyed(self) -> bool:
        """Whether nobody has to bring a key of their own."""
        return bool(self.ours.get("key") and self.ours.get("secret") or SIGNER)

    @property
    def shared(self) -> bool:
        return not self.account.get("secret")

    def _signed(self, about: dict) -> dict:
        if self.secret:
            about["api_key"] = self.key
            about["api_sig"] = hashlib.md5(("".join(f"{k}{about[k]}" for k in sorted(about)) + self.secret).encode(), usedforsecurity=False).hexdigest()
            return about
        if not SIGNER:
            raise Refused(tr("music_track_no_key"), out=True)
        try:
            answer = self._ask("POST", SIGNER, data=about)
        except Away as exc:
            self._ask("GET", self.site)                   # does this computer reach Last.fm? Then it is not the internet that is gone
            raise Away(str(exc), key=True) from None
        try:
            said = answer.json()
            self._signers_key = str(said["api_key"])
            return {**about, "api_key": self._signers_key, "api_sig": str(said["api_sig"])}
        except (ValueError, KeyError, TypeError):
            raise Away(f"HTTP {answer.status_code}", key=True) from None

    def _call(self, name: str, **about) -> dict:
        about = self._signed({k: str(v) for k, v in {**about, "method": name}.items() if v not in ("", None)})
        answer = self._ask("POST", self.root, data={**about, "format": "json"})
        try:
            said = answer.json()
        except ValueError:
            raise Away(f"HTTP {answer.status_code}") from None
        wrong = int(said.get("error") or 0) if isinstance(said, dict) else 0
        if wrong in (8, 11, 16, 29):                      # it fails over there, or it was asked too often
            raise Away(str(said.get("message")), key=wrong == 29)
        if wrong in (10, 13, 26):                         # no such key, not signed with its secret, or Last.fm has stopped it
            raise KeyRefused(tr("music_track_key_shared_no" if self.shared else "music_track_key_own_no"), number=wrong)
        if wrong:
            raise Refused(str(said.get("message") or wrong), out=wrong in (4, 9), number=wrong)
        return said

    # ── connecting: a page of theirs asks whoever is signed in there whether that is all right ──
    def ask(self) -> tuple[str, str]:
        """``(token, the address of the page to say yes on)``."""
        token = str(self._call("auth.getToken")["token"])
        return token, f"{self.page}?api_key={self.key}&token={token}"

    def settled(self, token: str) -> dict | None:
        """Who it is, once they have said yes. ``None`` as long as they have not."""
        try:
            said = self._call("auth.getSession", token=token)["session"]
        except Refused as exc:
            if exc.number == 14:
                return None
            raise
        return {**self.account, "token": str(said["key"]), "user": str(said["name"])}

    @staticmethod
    def _about(listen: Listen) -> dict:
        return {"artist": listen.by, "track": listen.title, "album": listen.album, "duration": listen.seconds or ""}

    def now(self, listen: Listen) -> None:
        self._call("track.updateNowPlaying", sk=self.account["token"], **self._about(listen))

    def send(self, listens: list[Listen]) -> None:
        about = {}
        for i, one in enumerate(listens):
            about |= {f"{k}[{i}]": v for k, v in {**self._about(one), "timestamp": one.when}.items()}
        self._call("track.scrobble", sk=self.account["token"], **about)

    def love(self, listen: Listen, on: bool) -> None:
        self._call("track.love" if on else "track.unlove", sk=self.account["token"], artist=listen.by, track=listen.title)


class LibreFm(LastFm):
    """The free one that speaks the same language. It takes any key at all."""

    id, name, letter, colour, site = "librefm", "Libre.fm", "Lb", "#7b3f98", "https://libre.fm"
    root, page = "https://libre.fm/2.0/", "https://libre.fm/api/auth/"
    key, secret = "playrax0playrax0playrax0playrax0", "playrax0playrax0playrax0playrax0"
    keyed, shared = True, False


class ListenBrainz(Tracker):
    id, name, letter, colour, site = "listenbrainz", "ListenBrainz", "B", "#eb743b", "https://listenbrainz.org"
    keys = "https://listenbrainz.org/settings/"

    @property
    def root(self) -> str:
        return "https://api.listenbrainz.org"

    def _call(self, method: str, path: str, **more) -> dict:
        answer = self._ask(method, f"{self.root}/1/{path}", headers={"Authorization": f"Token {self.account['token']}"}, **more)
        if answer.status_code in (401, 403):
            raise Refused(tr("music_track_wrong_token"), out=True)
        if answer.status_code == 429 or answer.status_code >= 500:
            raise Away(f"HTTP {answer.status_code}")
        try:
            said = answer.json()
        except ValueError:
            said = {}
        if answer.status_code >= 400:
            raise Refused(str(said.get("error") or answer.status_code) if isinstance(said, dict) else str(answer.status_code))
        return said if isinstance(said, dict) else {}

    def check(self) -> dict:
        """Who the token is of."""
        said = self._call("GET", "validate-token")
        if said.get("valid") is False:
            raise Refused(tr("music_track_wrong_token"), out=True)
        return {**self.account, "user": str(said.get("user_name") or self.name)}

    @staticmethod
    def _about(listen: Listen) -> dict:
        more = {"media_player": "Playrax", "submission_client": "Playrax", **({"duration_ms": listen.seconds * 1000} if listen.seconds else {}), **({"music_service_name": listen.service} if listen.service else {})}
        about = {"track_metadata": {"artist_name": listen.by, "track_name": listen.title, "additional_info": more}}
        if listen.album:
            about["track_metadata"]["release_name"] = listen.album
        return about

    def now(self, listen: Listen) -> None:
        self._call("POST", "submit-listens", json={"listen_type": "playing_now", "payload": [self._about(listen)]})

    def send(self, listens: list[Listen]) -> None:
        self._call("POST", "submit-listens", json={"listen_type": "import" if len(listens) > 1 else "single", "payload": [{**self._about(one), "listened_at": one.when} for one in listens]})

    def love(self, listen: Listen, on: bool) -> None:
        """It wants its own number of the song for that, and is asked for it first."""
        found = self._call("GET", "metadata/lookup/", params={"artist_name": listen.by, "recording_name": listen.title}).get("recording_mbid")
        if found:
            self._call("POST", "feedback/recording-feedback", json={"recording_mbid": found, "score": 1 if on else 0})


class Own(ListenBrainz):
    """One that somebody runs themself: Maloja, Koito, or a ListenBrainz of their own."""

    id, name, letter, colour, site, way, loves = "own", "", "", "#4b6a88", "", "address", False
    icon = "globe"

    @property
    def root(self) -> str:
        return str(self.account.get("address") or "").rstrip("/").removesuffix("/1")

    def check(self) -> dict:
        try:
            return super().check()
        except Refused as exc:
            if exc.out:
                raise
            return {**self.account, "user": self.root.split("://")[-1]}         # not all of them can say whose it is


KINDS = (LastFm, ListenBrainz, LibreFm, Own)


class Trackers(QObject):
    """Counts what is heard, and tells those that somebody has connected."""

    changed = Signal()

    def __init__(self, hub):
        super().__init__()
        self.hub, self.api = hub, hub.api
        kept = self.api.storage.load(KEPT, {}) or {}
        self.all: dict[str, Tracker] = {kind.id: kind(dict(kept.get(kind.id) or {}), self.api.storage.app_key(kind.id)) for kind in KINDS}
        self._waiting: dict[str, list[dict]] = {k: list(v) for k, v in (self.api.storage.load(WAITING, {}) or {}).items() if k in self.all and isinstance(v, list)}
        self._busy: set[str] = set()
        self._lock = threading.Lock()
        self._song: Listen | None = None
        self._key: tuple = ()
        self._long, self._told, self._at, self._was = 0.0, False, time.monotonic(), 0.0
        self._likes: bool | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(round(LOOKS * 1000))
        self._timer.timeout.connect(self.look)
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(round(LATER * 1000))
        self._later.timeout.connect(self.flush)
        hub.changed.connect(self.look)
        if any(self._waiting.values()):
            QTimer.singleShot(20_000, self, self.flush)

    @property
    def on(self) -> list[Tracker]:
        return [t for t in self.all.values() if t.on]

    def counts(self, source_id: str) -> bool:
        """Whether what a service plays is told. What other programs play is not, unless somebody wants that: most of it is videos."""
        off = self.api.config.get("track_not")
        return source_id not in (off if isinstance(off, list) else ["others"])

    def set_counts(self, source_id: str, on: bool) -> None:
        off = self.api.config.get("track_not")
        off = set(off if isinstance(off, list) else ["others"])
        self.api.config.set("track_not", sorted(off - {source_id} if on else off | {source_id}))

    # ── listening along ──
    def _heard_now(self) -> tuple[tuple, Listen | None]:
        now, source = self.hub.now, self.hub.current
        track = now.track
        if track is None or source is None or now.advert or not track.title or not track.by or track.kind == "episode" or not self.counts(source.id):
            return (), None
        if track.kind == "station" and not track.data.get("song"):
            return (), None                               # the name of a station is no song
        return (track.title, track.by, source.id), Listen(track.title, track.by, track.album, round(now.length or track.seconds), 0, source.name)

    def look(self) -> None:
        if not self.on:
            self._timer.stop()
            self._key, self._song = (), None
            return
        now, when = self.hub.now, time.monotonic()
        passed, self._at = when - self._at, when
        plays = now.playing and not now.loading
        key, song = self._heard_now()
        if self._key and 0 < passed < LOOKS * 4 and self._ran:
            self._long += passed
        self._ran = plays
        again = key == self._key and self._told and now.position < 10 and self._was > 30     # the same one, from the beginning
        if key != self._key or again:
            self._count()                                 # the one before, which may just have had enough
            self._key, self._song, self._long, self._told = key, song, 0.0, False
            self._likes = now.liked
            if song is not None:
                song.when = int(time.time() - now.position)
                self._each("now", song)
        elif song is not None and self._song is not None:
            self._song.seconds = song.seconds or self._song.seconds          # some only know it a moment later
            if now.liked is not None and self._likes is not None and now.liked != self._likes and self.api.config.get("track_love", True):
                self._each("love", self._song, now.liked)
            self._likes = now.liked
        self._was = now.position
        self._count()
        if plays and key and not self._timer.isActive():
            self._timer.start()
        elif not (plays and key):
            self._timer.stop()

    _ran = False

    def _count(self) -> None:
        song = self._song
        if song is None or self._told:
            return
        if song.seconds and song.seconds <= LEAST:
            return
        if self._long >= min(song.seconds / 2 if song.seconds else UNKNOWN, ENOUGH):
            self._told = True
            for tracker in self.on:
                self._waiting.setdefault(tracker.id, []).append(asdict(song))
                del self._waiting[tracker.id][:-MOST]
            self._keep_waiting()
            self.flush()

    # ── telling them ──
    def _each(self, what: str, song: Listen, *more) -> None:
        for tracker in self.on:
            if what == "love" and not tracker.loves or tracker.rests > time.monotonic():
                continue
            self.api.jobs.run_async(getattr(tracker, what), Listen(**asdict(song)), *more, on_error=lambda exc, t=tracker: self._failed(t, exc, small=True))

    def flush(self) -> None:
        """Send what waits. One batch at a time for each, and what fails for a while is tried again later."""
        for tracker in self.on:
            old = time.time() - OLDEST
            some = [w for w in self._waiting.get(tracker.id, []) if w.get("when", 0) > old]
            self._waiting[tracker.id] = some
            if not some or tracker.id in self._busy:
                continue
            if (left := tracker.rests - time.monotonic()) > 0:
                if not self._later.isActive():
                    self._later.start(round((left + 1) * 1000))
                continue
            batch = some[:MANY]
            self._busy.add(tracker.id)

            def sent(_n=None, t=tracker, batch=batch) -> None:
                self._busy.discard(t.id)
                self._waiting[t.id] = [w for w in self._waiting.get(t.id, []) if w not in batch]
                self._keep_waiting()
                self._well(t)
                self.changed.emit()
                if self._waiting[t.id]:
                    self.flush()

            def failed(exc, t=tracker, batch=batch) -> None:
                self._busy.discard(t.id)
                if isinstance(exc, Refused) and not exc.out and not isinstance(exc, KeyRefused):
                    self.api.log.info("%s does not take %d songs: %s", t.name or t.id, len(batch), exc)
                    if len(batch) == 1:                  # this one it will never take
                        self._waiting[t.id] = [w for w in self._waiting.get(t.id, []) if w not in batch]
                        self._keep_waiting()
                self._failed(t, exc)
            self.api.jobs.run_async(tracker.send, [Listen(**w) for w in batch], on_done=sent, on_error=failed)

    def _well(self, tracker: Tracker) -> None:
        """It has taken something: whatever was the matter with the key is over."""
        tracker.trouble, tracker.rests = "", 0.0
        if tracker.missed:
            tracker.missed = 0
            self.api.ui.withdraw(f"key.{tracker.id}")

    def _failed(self, tracker: Tracker, exc: Exception, *, small: bool = False) -> None:
        name = tracker.name or tracker.user
        if isinstance(exc, KeyRefused) or isinstance(exc, Away) and exc.key:
            if tracker.on:
                self._key_trouble(tracker, exc, name)
            return
        if isinstance(exc, Refused) and exc.out:
            if tracker.on:
                self.disconnect_from(tracker.id, keep=True)
                self.api.ui.notify(tr("music_lost", name=name), tr("music_track_lost"), key=f"track.{tracker.id}", action=(tr("music_track_connect"), lambda: self.api.ui.open_settings("ext:music:trackers")))
            return
        self.api.log.info("%s: %s", name, exc)
        if not small:
            tracker.trouble = tr("music_track_later")
            self._later.start(round(LATER * 1000))
            self.changed.emit()

    def _key_trouble(self, tracker: Tracker, exc: Exception, name: str) -> None:
        """The key does not work. The account is kept and so are the songs, and somebody is asked, once, whether they have a key of their own."""
        refused = isinstance(exc, KeyRefused)
        self.api.log.warning("%s: the %s key does not work: %s", name, "shared" if tracker.shared else "own", exc)
        before = tracker.missed
        tracker.missed = max(PATIENCE, before + 1) if refused else before + 1
        tracker.rests = time.monotonic() + (REST if refused else LATER - 1)
        tracker.trouble = str(exc) if refused else tr("music_track_key_busy")
        self.flush()                                      # which sees to it that this is tried again once the rest is over
        if before < PATIENCE <= tracker.missed:
            words = "music_track_key_ask" if tracker.shared else "music_track_key_check"
            self.api.ui.notify(tr("music_track_key_lost", name=name), tr(words, name=name), key=f"key.{tracker.id}",
                               action=(tr("music_track_key_use" if tracker.shared else "music_track_key_change"), lambda: self.want_key(tracker.id)))
        self.changed.emit()

    #: The tracker whose own key is to be asked for as soon as the page with them is open.
    wants_key = ""

    def want_key(self, tracker_id: str) -> None:
        self.wants_key = tracker_id
        self.api.ui.open_settings("ext:music:trackers")
        self.changed.emit()                               # it may be open already

    def waiting(self, tracker_id: str) -> int:
        return len(self._waiting.get(tracker_id, []))

    # ── the accounts ──
    def connect_to(self, tracker_id: str, account: dict) -> None:
        tracker = self.all[tracker_id]
        tracker.account = account
        tracker.missed = tracker.missed or 1              # so that what was said about the key is taken back
        self._well(tracker)
        self._keep()
        self.api.ui.withdraw(f"track.{tracker_id}")
        self.look()
        self.flush()

    def disconnect_from(self, tracker_id: str, *, keep: bool = False) -> None:
        """``keep`` has what waits be sent once somebody has connected it again."""
        tracker = self.all[tracker_id]
        tracker.account = {k: v for k, v in tracker.account.items() if k in ("key", "secret", "address")}
        self._well(tracker)
        if not keep:
            self._waiting.pop(tracker_id, None)
            self._keep_waiting()
        self._keep()

    def _keep(self) -> None:
        path = self.api.storage.path(KEPT)
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))              # made for nobody else to read before there is anything in it
        os.chmod(path, 0o600)
        self.api.storage.save(KEPT, {k: t.account for k, t in self.all.items() if t.account})
        self.changed.emit()

    def _keep_waiting(self) -> None:
        self.api.storage.save(WAITING, {k: v for k, v in self._waiting.items() if v})

    def close(self) -> None:
        if self.on:
            self.look()
        self._timer.stop()
        self._later.stop()


__all__ = ["Away", "KINDS", "KeyRefused", "LastFm", "LibreFm", "Listen", "ListenBrainz", "Own", "Refused", "Tracker", "Trackers"]
