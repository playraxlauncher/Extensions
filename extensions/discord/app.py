"""Discord's own app: which one is here, starting it so that Playrax can see its page, and what is on that.

Everything is done by the app. It is signed in, it has the calls and the
streams, and it is the one Discord makes. Playrax reads its page while
somebody looks at something of it here, and presses there what they press
here: one thing at a time, and never anything by itself.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import queue
import shutil
import signal
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .pipe import Gone, Pipe

log = logging.getLogger("playrax.ext.discord")

#: The programs there are, the ones Discord makes first: ``(command, its window, what it is called)``.
APPS = (("discord", "discord", "Discord"), ("Discord", "discord", "Discord"), ("discord-ptb", "discord-ptb", "Discord PTB"), ("discord-canary", "discord-canary", "Discord Canary"), ("vesktop", "vesktop", "Vesktop"),
        ("equibop", "equibop", "Equibop"))
#: Nobody presses two things faster than this, in seconds.
APART = 0.7
#: A page that is not looked at goes on being painted, or there would be nothing to see of a stream.
AWAKE = ("--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows")
SITE = ("https://discord.com/", "https://ptb.discord.com/", "https://canary.discord.com/")
NOTHING = {"there": False, "login": False, "path": "", "guilds": [], "dms": [], "channels": [], "messages": [], "voice": {"in": False}, "call": None, "title": "", "writes": False, "ask": "", "ringing": False, "typing": ""}


def installed() -> list[tuple[str, str, str]]:
    seen, out = set(), []
    for command, window, name in APPS:
        path = shutil.which(command)
        if path and (real := os.path.realpath(path)) not in seen:
            seen.add(real)
            out.append((command, window, name))
    return out


def running(command: str) -> list[int]:
    """Its main processes, whoever started them. The others of it say what kind they are."""
    names, out = {command.lower(), Path(os.path.realpath(shutil.which(command) or command)).name.lower()}, []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                if entry.stat().st_uid != os.getuid():
                    continue
                words = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")       # they write it anew, and then as one word
            except OSError:
                continue
            if words.strip() and Path(words.split(" ")[0]).name.lower() in names and " --type=" not in words:
                out.append(int(entry.name))
    return out


class App(QObject):
    """``state`` is what :file:`page.js` said last. ``how`` is how far things are: "none", "off", "elsewhere", "starting", "login" or "on"."""

    changed = Signal()
    failed = Signal(str)                                 # what could not be done, by the end of its text's name
    film = Signal(bytes, object)                         # a picture of the page, and where on it the stream is
    _said = Signal(dict)
    _over = Signal(object)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.config = config
        self.state, self.how = dict(NOTHING), "off"
        self._pipe: Pipe | None = None
        self._session, self._world = "", 0
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._worker: threading.Thread | None = None
        self._last = 0.0
        self._filming = False
        self._watching: set[str] = set()                 # who wants to see the film
        self._said.connect(self._new)
        self._over.connect(self._gone)
        self._look = QTimer(self)
        self._look.setInterval(4000)
        self._look.timeout.connect(self.look)
        self.look()

    # ── which one ──
    @property
    def one(self) -> tuple[str, str, str] | None:
        some = installed()
        return next((a for a in some if a[0] == self.config.get("app")), some[0] if some else None)

    @property
    def name(self) -> str:
        return self.one[2] if self.one is not None else "Discord"

    @property
    def on(self) -> bool:
        return self.how == "on"

    def look(self) -> None:
        """How things are without it having been started from here."""
        if self._pipe is None:
            self._is("none" if self.one is None else "elsewhere" if running(self.one[0]) else "off")

    def _is(self, how: str) -> None:
        if how != self.how:
            self.how = how
            self.changed.emit()

    def keep_looking(self, on: bool) -> None:
        (self._look.start if on else self._look.stop)()

    # ── starting it ──
    def start(self) -> None:
        """Have the app, seen from here. One that runs already was started without that, and :meth:`restart` is for it."""
        one = self.one
        self.look()
        if one is None or self._pipe is not None or self.how == "elsewhere":
            return
        self._is("starting")
        try:
            pipe = Pipe([one[0], *AWAKE], lambda what, about: self._heard(pipe, what, about), lambda: self._over.emit(pipe))
        except OSError as exc:
            log.info("%s could not be started: %s", one[2], exc)
            self._is("off")
            self.failed.emit("start")
            return
        self._pipe = pipe
        threading.Thread(target=self._find, args=(pipe,), name="discord-find", daemon=True).start()

    def restart(self) -> None:
        """Close the one that runs, because somebody has said so, and start it from here."""
        if self.one is None:
            return
        pids = running(self.one[0])

        def wait(times: int = 40) -> None:
            if running(self.one[0]) and times:
                QTimer.singleShot(200, lambda: wait(times - 1))
            else:
                self.start()
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                continue
        self._is("starting")
        wait()

    def _find(self, pipe: Pipe) -> None:
        """Its page, which comes a while after it, and after it has brought itself up to date."""
        end = time.monotonic() + 180
        try:
            while pipe.open and time.monotonic() < end:
                try:
                    some = pipe.ask("Target.getTargets").get("targetInfos") or []
                except Gone:
                    some = []
                page = next((t for t in some if t.get("type") == "page" and str(t.get("url")).startswith(SITE)), None)
                if page is not None:
                    self._session = str(pipe.ask("Target.attachToTarget", targetId=page["targetId"], flatten=True)["sessionId"])
                    pipe.ask("Page.enable", self._session)
                    pipe.ask("Runtime.enable", self._session)
                    pipe.ask("Runtime.addBinding", self._session, name="playraxHeard", executionContextName="playrax")
                    self._read(pipe)
                    return
                time.sleep(0.8)
            log.info("Discord's page did not come")
        except Gone as exc:
            log.info("Discord's page cannot be seen: %s", exc)

    def _read(self, pipe: Pipe) -> None:
        """Put the reader beside the page, in a world of its own there."""
        frame = pipe.ask("Page.getFrameTree", self._session)["frameTree"]["frame"]["id"]
        self._world = int(pipe.ask("Page.createIsolatedWorld", self._session, frameId=frame, worldName="playrax")["executionContextId"])
        pipe.ask("Runtime.evaluate", self._session, contextId=self._world, expression=(Path(__file__).parent / "page.js").read_text(encoding="utf-8"))

    def _heard(self, pipe: Pipe, what: str, about: dict) -> None:
        """On the thread that listens."""
        try:
            if what == "Runtime.bindingCalled" and about.get("name") == "playraxHeard":
                self._said.emit(json.loads(about["payload"]))
            elif what == "Page.loadEventFired" and about.get("session") == self._session:
                threading.Thread(target=self._again, args=(pipe,), daemon=True).start()
            elif what == "Page.screencastFrame":
                pipe.tell("Page.screencastFrameAck", self._session, sessionId=about["sessionId"])
                if self._filming:
                    self.film.emit(base64.b64decode(about["data"]), {**(about.get("metadata") or {}), "film": (self.state.get("call") or {}).get("film")})
        except (Gone, ValueError, KeyError, RuntimeError):
            pass

    def _again(self, pipe: Pipe) -> None:
        try:
            self._read(pipe)
        except Gone:
            pass

    def _new(self, state: dict) -> None:
        if "wrong" in state:
            log.info("Discord's page is not as it was: %s", state["wrong"])
            return
        self.state = {**NOTHING, **state}
        self.how = "on" if state.get("there") else "login" if state.get("login") else self.how if self.how == "on" else "starting"
        self.changed.emit()

    def _gone(self, pipe) -> None:
        if pipe is self._pipe:
            self._pipe, self.state, self._filming = None, dict(NOTHING), False
            self.how = ""
            self.look()

    # ── doing something there ──
    def do(self, what: str, *with_, then=None) -> None:
        """Press it on the page. ``then`` is told whether that was possible."""
        self._jobs.put((what, with_, then))
        if self._worker is None or not self._worker.is_alive():
            self._worker = threading.Thread(target=self._work, name="discord-press", daemon=True)
            self._worker.start()

    def _work(self) -> None:
        while True:
            try:
                what, with_, then = self._jobs.get(timeout=20)
            except queue.Empty:
                return
            time.sleep(max(0.0, self._last + APART - time.monotonic()))
            self._last = time.monotonic()
            try:
                good = self._write(*with_) if what == "say" else bool(self._ask(what, *with_))
            except (Gone, KeyError) as exc:
                log.info("that could not be done in Discord: %s", exc)
                good = False
            if not good:
                self.failed.emit("write" if what == "say" else "press")
            if then is not None:
                then(good)

    def _ask(self, what: str, *with_):
        if self._pipe is None or not self._world:
            raise Gone("it is not there")
        words = ", ".join(json.dumps(x) for x in (what, *with_))
        return (self._pipe.ask("Runtime.evaluate", self._session, contextId=self._world, expression=f"playrax.do({words})", returnByValue=True).get("result") or {}).get("value")

    def _key_down(self, key: str, code: int, text: str = "") -> None:
        for kind in ("keyDown", "keyUp"):
            self._pipe.ask("Input.dispatchKeyEvent", self._session, type=kind, key=key, code=key, windowsVirtualKeyCode=code, **({"text": text} if text and kind == "keyDown" else {}))

    def _write(self, words: str) -> bool:
        """As if it had been typed there. What somebody has begun to write in Discord itself is left alone, and then nothing is sent."""
        if self._ask("written") or not self._ask("write"):
            return False
        self._pipe.ask("Input.insertText", self._session, text=words)
        time.sleep(0.12)
        if not self._ask("written"):
            return False
        self._key_down("Enter", 13, "\r")
        for _ in range(20):
            time.sleep(0.05)
            if not self._ask("written"):
                return True
        return False

    def show(self, api) -> bool:
        """Bring the app's own window to the front. Asked to start again it does that itself, on every desktop."""
        one = self.one
        return one is not None and (api.process.show_window(one[1]) or api.process.run_detached([one[0]]))

    # ── seeing a stream ──
    def see(self, who: str, on: bool) -> None:
        """Somebody wants pictures of the page, for as long as they say so."""
        (self._watching.add if on else self._watching.discard)(who)
        if bool(self._watching) != self._filming and self._pipe is not None:
            self._filming = bool(self._watching)
            try:
                if self._filming:
                    self._pipe.tell("Page.startScreencast", self._session, format="jpeg", quality=82, maxWidth=1920, maxHeight=1080, everyNthFrame=1)
                else:
                    self._pipe.tell("Page.stopScreencast", self._session)
            except Gone:
                self._filming = False

    def close(self) -> None:
        """Let go of it, which closes the app as well: it was started from here."""
        self._look.stop()
        pipe, self._pipe = self._pipe, None
        if pipe is not None:
            pipe.close()


__all__ = ["APPS", "App", "NOTHING", "installed", "running"]
