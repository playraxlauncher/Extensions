"""What other programs play, and telling them about what Playrax plays: MPRIS, which every player and desktop on Linux speaks.

One connection to the bus, on a thread of its own. It hears of every player
that comes, goes or changes. While Playrax plays something itself it is there
as a player too, for the keys of a keyboard and the desktop's own controls.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse

from PySide6.QtCore import QObject, Signal

from .model import Now, Thing
from .source import Source

try:
    import jeepney
    from jeepney.io.threading import open_dbus_connection
except ImportError:
    jeepney = None

log = logging.getLogger("playrax.ext.music.mpris")

PREFIX = "org.mpris.MediaPlayer2."
PATH = "/org/mpris/MediaPlayer2"
ROOT, PLAYER, PROPS = "org.mpris.MediaPlayer2", "org.mpris.MediaPlayer2.Player", "org.freedesktop.DBus.Properties"
OWN = PREFIX + "playrax"
#: Not players: one stands in for all the others.
NOT_ONE = ("playerctld",)
LOOPS = {"None": "off", "Playlist": "all", "Track": "one"}

DESCRIBED = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd"><node>
<interface name="org.freedesktop.DBus.Properties"><method name="Get"><arg direction="in" type="s"/><arg direction="in" type="s"/><arg direction="out" type="v"/></method>
<method name="GetAll"><arg direction="in" type="s"/><arg direction="out" type="a{sv}"/></method><method name="Set"><arg direction="in" type="s"/><arg direction="in" type="s"/><arg direction="in" type="v"/></method>
<signal name="PropertiesChanged"><arg type="s"/><arg type="a{sv}"/><arg type="as"/></signal></interface>
<interface name="org.mpris.MediaPlayer2"><method name="Raise"/><method name="Quit"/><property name="CanQuit" type="b" access="read"/><property name="CanRaise" type="b" access="read"/>
<property name="HasTrackList" type="b" access="read"/><property name="Identity" type="s" access="read"/><property name="SupportedUriSchemes" type="as" access="read"/><property name="SupportedMimeTypes" type="as" access="read"/></interface>
<interface name="org.mpris.MediaPlayer2.Player"><method name="Next"/><method name="Previous"/><method name="Pause"/><method name="PlayPause"/><method name="Stop"/><method name="Play"/>
<method name="Seek"><arg direction="in" type="x"/></method><method name="SetPosition"><arg direction="in" type="o"/><arg direction="in" type="x"/></method><method name="OpenUri"><arg direction="in" type="s"/></method>
<signal name="Seeked"><arg type="x"/></signal><property name="PlaybackStatus" type="s" access="read"/><property name="LoopStatus" type="s" access="readwrite"/><property name="Rate" type="d" access="readwrite"/>
<property name="Shuffle" type="b" access="readwrite"/><property name="Metadata" type="a{sv}" access="read"/><property name="Volume" type="d" access="readwrite"/><property name="Position" type="x" access="read"/>
<property name="MinimumRate" type="d" access="read"/><property name="MaximumRate" type="d" access="read"/><property name="CanGoNext" type="b" access="read"/><property name="CanGoPrevious" type="b" access="read"/>
<property name="CanPlay" type="b" access="read"/><property name="CanPause" type="b" access="read"/><property name="CanSeek" type="b" access="read"/><property name="CanControl" type="b" access="read"/></interface></node>"""


@dataclass
class Player:
    """Another program that plays something."""

    bus: str                                      # its name there
    owner: str = ""                               # and the number behind it, which signals come from
    said: dict = field(default_factory=dict)      # its properties
    name: str = ""
    at: float = 0.0
    since: float = field(default_factory=time.monotonic)
    began: float = 0.0                            # when it last began to play

    @property
    def key(self) -> str:
        return self.bus.removeprefix(PREFIX).split(".instance")[0]

    @property
    def playing(self) -> bool:
        return self.said.get("PlaybackStatus") == "Playing"

    @property
    def position(self) -> float:
        return self.at + (time.monotonic() - self.since if self.playing else 0.0)

    def track(self) -> Thing | None:
        meta = {k: v[1] for k, v in (self.said.get("Metadata") or {}).items()}
        title = str(meta.get("xesam:title") or "").strip()
        if not title:
            return None
        by = meta.get("xesam:artist") or []
        art = str(meta.get("mpris:artUrl") or "")
        if art.startswith("file://"):
            art = unquote(urlparse(art).path)
        elif not art.startswith("http"):
            art = ""
        return Thing(str(meta.get("mpris:trackid") or title), "track", title, ", ".join(map(str, by)) if isinstance(by, list) else str(by), str(meta.get("xesam:album") or ""), art,
                     int(meta.get("mpris:length") or 0) / 1e6, source="others", data={"url": str(meta.get("xesam:url") or "")})

    def now(self) -> Now:
        said, track = self.said, self.track()
        volume = said.get("Volume")
        return Now(track, self.playing and track is not None, self.position, length=track.seconds if track is not None else 0.0, shuffle=said.get("Shuffle"), repeat=LOOPS.get(said.get("LoopStatus")),
                   volume=float(volume) if volume is not None else None, of=self.name, seeks=bool(said.get("CanSeek")) and track is not None and track.seconds > 0,
                   skips=bool(said.get("CanGoNext", True)), returns=bool(said.get("CanGoPrevious", True)))


class Bus(QObject):
    """The connection. Everything it says it says on the interface thread."""

    changed = Signal(str)                         # a player's bus name: it is there, or it is another now
    gone = Signal(str)
    _asked = Signal(str, object)                  # somebody presses something on Playrax as a player
    _told = Signal(str, str, object)

    def __init__(self):
        super().__init__()
        self.players: dict[str, Player] = {}
        self.voice: Callable[[], Now | None] | None = None       # what Playrax plays, for the others
        self.command: Callable[[str, object], None] | None = None
        self._conn = None
        self._waiting: dict[int, Callable] = {}
        self._own = False
        self._last_said: dict = {}
        self._closing = False
        self._asked.connect(lambda what, value: self.command(what, value) if self.command is not None else None)
        self._told.connect(self._take)

    def start(self) -> bool:
        if jeepney is None:
            return False
        threading.Thread(target=self._run, name="mpris", daemon=True).start()
        return True

    def close(self) -> None:
        self._closing = True
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    # ── the thread ──
    def _run(self) -> None:
        try:
            conn = self._conn = open_dbus_connection(bus="SESSION")
        except Exception as exc:                          # noqa: BLE001 – there is no bus, or not one that wants to be spoken to
            log.info("no bus to hear other players on: %s", exc)
            return
        bus = jeepney.message_bus
        try:
            for rule in (f"type='signal',interface='{PROPS}',path='{PATH}'", f"type='signal',interface='{PLAYER}',member='Seeked'",
                         "type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0namespace='org.mpris.MediaPlayer2'"):
                self._call(bus.AddMatch(rule))
            self._call(bus.ListNames(), lambda body: [self._meet(name) for name in body[0] if name.startswith(PREFIX)])
            while True:
                self._hear(conn.receive())
        except Exception as exc:                          # noqa: BLE001 – the bus is gone, or this is being closed
            if not self._closing:
                log.info("the bus is gone: %s", exc)

    def _call(self, message, then: Callable | None = None) -> None:
        conn = self._conn
        if conn is None:
            return
        if then is None:
            message.header.flags |= jeepney.MessageFlag.no_reply_expected
            conn.send(message)
            return
        serial = next(conn.outgoing_serial)
        self._waiting[serial] = then
        conn.send(message, serial=serial)

    def _meet(self, name: str) -> None:
        """Somebody new. What they are is asked, and then what they play."""
        if name == OWN or name.removeprefix(PREFIX).split(".")[0] in NOT_ONE:
            return
        there = jeepney.DBusAddress(PATH, bus_name=name, interface=PROPS)
        state: dict = {}

        def owner(body) -> None:
            state["owner"] = body[0]
            self._call(jeepney.new_method_call(there, "GetAll", "s", (ROOT,)), root)

        def root(body) -> None:
            state["root"] = {k: v[1] for k, v in body[0].items()}
            self._call(jeepney.new_method_call(there, "GetAll", "s", (PLAYER,)), lambda body: self._told.emit("met", name, {**state, "said": {k: v[1] for k, v in body[0].items()}}))
        self._call(jeepney.message_bus.GetNameOwner(name), owner)

    def _hear(self, message) -> None:
        kind, fields = message.header.message_type, message.header.fields
        if kind in (jeepney.MessageType.method_return, jeepney.MessageType.error):
            then = self._waiting.pop(fields.get(jeepney.HeaderFields.reply_serial, -1), None)
            if then is not None and kind == jeepney.MessageType.method_return:
                then(message.body)
            return
        member, sender = fields.get(jeepney.HeaderFields.member, ""), fields.get(jeepney.HeaderFields.sender, "")
        if kind == jeepney.MessageType.method_call:
            self._answer(message, member)
        elif member == "NameOwnerChanged":
            name, _old, new = message.body
            if new:
                self._meet(name)
            else:
                self._told.emit("gone", name, None)
        elif member == "PropertiesChanged" and message.body[0] == PLAYER:
            self._told.emit("props", sender, {k: v[1] for k, v in message.body[1].items()})
        elif member == "Seeked":
            self._told.emit("at", sender, message.body[0])

    # ── what is known of them, on the interface thread ──
    def _take(self, what: str, who: str, said) -> None:
        if what == "met":
            if "PlaybackStatus" not in said["said"]:
                return                                   # Chromium has a second name that plays nothing
            player = self.players[who] = Player(who, said["owner"], said["said"], str(said["root"].get("Identity") or who.removeprefix(PREFIX)))
            player.at = int(said["said"].get("Position") or 0) / 1e6
            player.began = time.monotonic() if player.playing else 0.0
            self.changed.emit(who)
            return
        if what == "gone":
            if self.players.pop(who, None) is not None:
                self.gone.emit(who)
            return
        for player in [p for p in self.players.values() if p.owner == who]:
            if what == "at":
                player.at, player.since = said / 1e6, time.monotonic()
            else:
                was, old = player.position, player.track()
                playing = player.playing
                player.said.update(said)
                player.at, player.since = was, time.monotonic()
                new = player.track()
                if (old.id, old.title) != (new.id, new.title) if old is not None and new is not None else old is not new:
                    player.at = 0.0
                if player.playing and not playing:
                    player.began = time.monotonic()
                self.ask_position(player)
            self.changed.emit(player.bus)

    def ask_position(self, player: Player) -> None:
        def then(body) -> None:
            self._told.emit("at", player.owner, int(body[0][1]))
        if jeepney is not None:
            self._send(lambda: self._call(jeepney.new_method_call(jeepney.DBusAddress(PATH, bus_name=player.bus, interface=PROPS), "Get", "ss", (PLAYER, "Position")), then))

    def _send(self, run: Callable) -> None:
        try:
            run()
        except Exception as exc:                          # noqa: BLE001
            log.info("a player could not be told: %s", exc)

    def tell(self, player: Player, member: str, sig: str | None = None, body: tuple = ()) -> None:
        self._send(lambda: self._call(jeepney.new_method_call(jeepney.DBusAddress(PATH, bus_name=player.bus, interface=PLAYER), member, sig, body)))

    def quit(self, player: Player) -> None:
        self._send(lambda: self._call(jeepney.new_method_call(jeepney.DBusAddress(PATH, bus_name=player.bus, interface=ROOT), "Quit")))

    def bring_up(self, player: Player) -> None:
        """Ask it to show its window."""
        self._send(lambda: self._call(jeepney.new_method_call(jeepney.DBusAddress(PATH, bus_name=player.bus, interface=ROOT), "Raise")))

    def put(self, player: Player, name: str, sig: str, value) -> None:
        self._send(lambda: self._call(jeepney.new_method_call(jeepney.DBusAddress(PATH, bus_name=player.bus, interface=PROPS), "Set", "ssv", (PLAYER, name, (sig, value)))))

    # ── Playrax as a player ──
    def _described(self) -> dict:
        now = self.voice() if self.voice is not None else None
        track = now.track if now is not None else None
        meta = {}
        if track is not None:
            meta = {"mpris:trackid": ("o", "/org/playrax/track"), "xesam:title": ("s", track.title), "xesam:artist": ("as", [track.by] if track.by else []), "xesam:album": ("s", track.album)}
            if now.length:
                meta["mpris:length"] = ("x", int(now.length * 1e6))
            art = str(track.data.get("art") or "")
            if art:
                meta["mpris:artUrl"] = ("s", f"file://{art}" if art.startswith("/") else art)
        there = track is not None
        return {"PlaybackStatus": ("s", "Playing" if now and now.playing else "Paused" if there else "Stopped"),
                "LoopStatus": ("s", next((k for k, v in LOOPS.items() if now and v == now.repeat), "None")), "Rate": ("d", 1.0), "MinimumRate": ("d", 1.0), "MaximumRate": ("d", 1.0),
                "Shuffle": ("b", bool(now and now.shuffle)), "Metadata": ("a{sv}", meta), "Volume": ("d", float(now.volume or 0) if now else 0.0), "CanGoNext": ("b", bool(now and now.skips)),
                "CanGoPrevious": ("b", bool(now and now.returns)), "CanPlay": ("b", there), "CanPause": ("b", there), "CanSeek": ("b", bool(now and now.seeks and now.length)), "CanControl": ("b", True)}

    _SELF = {"CanQuit": ("b", False), "CanRaise": ("b", False), "HasTrackList": ("b", False), "Identity": ("s", "Playrax"), "SupportedUriSchemes": ("as", []), "SupportedMimeTypes": ("as", [])}

    def announce(self, *, jumped: bool = False) -> None:
        """What Playrax plays is something else now. It is only there as a player while there is something."""
        conn = self._conn
        if conn is None or self.voice is None:
            return
        now, said = self.voice(), self._described()

        def run() -> None:
            there = now is not None and now.track is not None
            if there != self._own:
                self._own = there
                self._call(jeepney.message_bus.RequestName(OWN) if there else jeepney.message_bus.ReleaseName(OWN))
            news = {k: v for k, v in said.items() if self._last_said.get(k) != v}
            self._last_said = said
            here = jeepney.DBusAddress(PATH, interface=PROPS)
            if news and there:
                conn.send(jeepney.new_signal(here, "PropertiesChanged", "sa{sv}as", (PLAYER, news, [])))
            if there and jumped:
                conn.send(jeepney.new_signal(jeepney.DBusAddress(PATH, interface=PLAYER), "Seeked", "x", (int(now.position * 1e6),)))
        self._send(run)

    def _answer(self, message, member: str) -> None:
        """Somebody asks, or presses something. On the thread: what is only read is answered from here."""
        fields, body = message.header.fields, message.body
        asked = fields.get(jeepney.HeaderFields.interface, "")
        reply = None
        if member == "Introspect":
            reply = jeepney.new_method_return(message, "s", (DESCRIBED,))
        elif asked == PROPS and member in ("Get", "GetAll"):
            now = self.voice() if self.voice is not None else None
            every = dict(self._SELF) if body[0] == ROOT else {**self._described(), "Position": ("x", int(now.position * 1e6) if now is not None else 0)}
            if member == "GetAll":
                reply = jeepney.new_method_return(message, "a{sv}", (every,))
            elif body[1] in every:
                reply = jeepney.new_method_return(message, "v", (every[body[1]],))
            else:
                reply = jeepney.new_error(message, "org.freedesktop.DBus.Error.UnknownProperty", "s", (body[1],))
        elif asked == PROPS and member == "Set":
            self._asked.emit(str(body[1]), body[2][1])
            reply = jeepney.new_method_return(message)
        elif asked == PLAYER:
            self._asked.emit(member, body[-1] if body else None)
            reply = jeepney.new_method_return(message)
        elif asked in (ROOT, "org.freedesktop.DBus.Peer"):
            reply = jeepney.new_method_return(message)
        else:
            reply = jeepney.new_error(message, "org.freedesktop.DBus.Error.UnknownMethod", "s", (member,))
        if not message.header.flags & jeepney.MessageFlag.no_reply_expected:
            self._conn.send(reply)


class Remote(Source):
    """A source that is another program, told what to do over the bus. ``player`` is which one."""

    @property
    def bus(self) -> Bus:
        return self.hub.bus

    @property
    def player(self) -> Player | None:
        return None

    def _take(self) -> None:
        player = self.player
        self.now = player.now() if player is not None else Now()
        if self.now.track is not None:
            self.now.track.source = self.id
        self.changed.emit()

    def _tell(self, member: str, sig: str | None = None, body: tuple = ()) -> None:
        if self.player is not None:
            self.bus.tell(self.player, member, sig, body)

    def pause(self) -> None:
        self._tell("Pause")

    def resume(self) -> None:
        self._tell("Play")

    def next(self) -> None:
        self._tell("Next")

    def previous(self) -> None:
        self._tell("Previous")

    def seek(self, seconds) -> None:
        player = self.player
        if player is not None:
            self._tell("Seek", "x", (int((seconds - player.position) * 1e6),))
            player.at, player.since = seconds, time.monotonic()
            self._take()

    def set_volume(self, loud) -> None:
        if self.player is not None:
            self.bus.put(self.player, "Volume", "d", float(loud))
            self.player.said["Volume"] = float(loud)
            self._take()

    def set_shuffle(self, on) -> None:
        if self.player is not None:
            self.bus.put(self.player, "Shuffle", "b", bool(on))

    def set_repeat(self, how) -> None:
        if self.player is not None:
            self.bus.put(self.player, "LoopStatus", "s", next(k for k, v in LOOPS.items() if v == how))


class Others(Remote):
    """Whatever else plays: a browser, YouTube Music, Tidal, a video. Only what is on can be seen and controlled."""

    id, icon, order = "others", "globe", 90
    browsed = searched = False

    def __init__(self, hub):
        super().__init__(hub)
        self.name = self.api.tr("music_others")
        #: Players that have a source of their own, by the beginning of their name.
        self.claimed: set[str] = set()
        self.bus.changed.connect(self._heard)
        self.bus.gone.connect(self._heard)

    # ── which programs are looked at ──
    MODES = ("all", "except", "only")

    @property
    def mode(self) -> str:
        found = str(self.api.config.get("apps_mode") or "all")
        return found if found in self.MODES else "all"

    def ticked(self) -> set[str]:
        """The programs somebody has named, as compared."""
        return {str(n).casefold() for n in (self.api.config.get("apps") or [])}

    def allowed(self, name: str) -> bool:
        return self.mode == "all" or (name.casefold() in self.ticked()) == (self.mode == "only")

    def seen(self) -> list[str]:
        """Every program that has played something, or has been named, to choose from."""
        known = [str(n) for n in (self.api.config.get("apps_seen") or [])]
        for name in [p.name for p in self.bus.players.values()] + [str(n) for n in (self.api.config.get("apps") or [])]:
            if name and name.casefold() not in {k.casefold() for k in known}:
                known.append(name)
        return sorted(known, key=str.casefold)

    def _note(self, player: Player) -> None:
        known = [str(n) for n in (self.api.config.get("apps_seen") or [])]
        if player.name and player.name.casefold() not in {k.casefold() for k in known} and not any(player.key.startswith(c) for c in self.claimed):
            self.api.config.set("apps_seen", [*known, player.name][-60:])

    def tick(self, name: str, on: bool) -> None:
        now = [str(n) for n in (self.api.config.get("apps") or []) if str(n).casefold() != name.casefold()]
        self.api.config.set("apps", [*now, name] if on else now)
        self._take()

    def choose(self, mode: str) -> None:
        self.api.config.set("apps_mode", mode)
        self._take()

    @property
    def player(self) -> Player | None:
        """The one that plays, or that did last. One that was only ever paused is a tab somebody left open."""
        some = [p for p in self.bus.players.values() if p.began and not any(p.key.startswith(c) for c in self.claimed) and self.allowed(p.name)]
        return max(some, key=lambda p: (p.playing, p.began), default=None)

    def _heard(self, bus: str) -> None:
        player = self.bus.players.get(bus)
        if player is not None:
            self._note(player)
        if player is None or not any(player.key.startswith(c) for c in self.claimed):
            self._take()

    @property
    def ready(self) -> bool:
        return self.player is not None


__all__ = ["Bus", "Others", "Player", "Remote"]
