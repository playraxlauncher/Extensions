"""The page out of sight that Matrix runs in, and how Playrax asks it for something.

It is made of the Matrix foundation's own library, which does the encryption,
and stays open for as long as somebody is signed in. The keys are kept by the
browser, locked with one that is in a file of this extension's; whoever has
both has the account's messages, so nobody else may read either.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import tempfile
import threading
import time
import zlib
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtWidgets import QApplication

from playrax.api import read_json, write_json

from .parts import Parts
from .server import ORIGIN, Server

log = logging.getLogger("playrax.ext.matrix")

SESSION = "session.json"
#: How long an answer may take, in seconds. A large file has all the time it needs.
PATIENCE = 90.0
SLOW = {"room.attach": 3600.0, "file": 1800.0, "room.search": 120.0, "start": 300.0, "trust.export_keys": 300.0, "trust.import_keys": 600.0}
#: And how long the page may take to be there.
BEGINS = 40.0
#: How much of what was decrypted is kept in the computer's memory at most, in bytes.
ROOM = 300 << 20


class Wrong(Exception):
    """Something could not be done. ``kind`` is a word there is a text for, ``words`` what the server said."""

    def __init__(self, kind: str, words: str = ""):
        super().__init__(words or kind)
        self.kind, self.words = kind, words


def browser() -> bool:
    """Whether Qt's browser is here. PySide6 has it in a package of its own."""
    try:
        from PySide6 import QtWebEngineWidgets                 # noqa: F401 – probing for it
    except Exception:                                          # noqa: BLE001 – any failure is absence
        return False
    return True


def private_room(name: str) -> Path:
    """A folder in memory that is gone when the computer is switched off: what was decrypted is not to lie on a disk."""
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or "")
    base = base if base.is_absolute() and base.is_dir() and os.access(base, os.W_OK) else Path(tempfile.gettempdir())
    for old in base.glob(f"{name}-*"):                         # left behind by one that crashed
        if not Path(f"/proc/{old.name.split('-')[-2]}").exists() and old.stat().st_uid == os.getuid():
            shutil.rmtree(old, ignore_errors=True)
    room = base / f"{name}-{os.getpid()}-{secrets.token_hex(4)}"
    room.mkdir(mode=0o700)
    return room


class Engine(QObject):
    said = Signal(dict)                                        # what the page has to say, on the interface thread
    gone = Signal()                                            # the page has crashed, and with it whatever was asked
    asks_screen = Signal(object)                               # the call wants to show a screen: which one?
    full = Signal(bool)                                        # a picture in the call is to have the whole screen, or not any more

    def __init__(self, folder: Path, cache: Path, parts: Parts, parent=None):
        super().__init__(parent)
        self.folder, self.cache, self.parts = folder, cache, parts
        self.room = private_room("playrax-matrix")
        self.server = Server(parts, Path(__file__).parent / "web", self._heard, self.room)
        self.page = self.profile = None
        self.ready = False
        self._waiting: list[tuple] = []                        # asked before there was anybody to ask
        self._asked: dict[int, tuple] = {}
        self._number = 0
        self._writing = threading.Lock()
        self._came.connect(self._answer, Qt.ConnectionType.QueuedConnection)
        self._look = QTimer(self)
        self._look.setInterval(2000)
        self._look.timeout.connect(self._late)

    _came = Signal(dict)

    # ── the page ──
    def open(self) -> None:
        if self.page is not None:
            return
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings
        if not self.server.address:
            self.server.start()
        if self.profile is None:
            here = self.folder / "browser"
            here.mkdir(parents=True, exist_ok=True)
            here.chmod(0o700)
            made = QWebEngineProfile(f"playrax-matrix-{zlib.crc32(str(self.folder).encode()):x}", QApplication.instance())
            made.setPersistentStoragePath(str(here))
            made.setCachePath(str(self.cache / "browser"))
            made.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
            made.setPersistentPermissionsPolicy(QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime)
            on = QWebEngineSettings.WebAttribute
            for what, wanted in ((on.PlaybackRequiresUserGesture, False), (on.ScreenCaptureEnabled, True), (on.FullScreenSupportEnabled, True), (on.ErrorPageEnabled, False), (on.WebRTCPublicInterfacesOnly, False), (on.AllowRunningInsecureContent, True)):
                made.settings().setAttribute(what, wanted)
            for name in ("ears", "hands") if self.reaches else ("ears",):     # who is speaking in a call, from inside of it, and its buttons
                part = QWebEngineScript()
                part.setName(name)
                part.setSourceCode((Path(__file__).parent / "web" / f"{name}.js").read_text(encoding="utf-8"))
                part.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
                part.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)      # it has to be there before the call has its connections
                part.setRunsOnSubFrames(True)
                made.scripts().insert(part)
            self.profile = made

        class Page(QWebEnginePage):
            def javaScriptConsoleMessage(self, level, words, line, where):      # noqa: N802 – Qt
                if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
                    log.debug("the page: %s (%s:%s)", words[:400], where.split("/")[-1], line)

            def acceptNavigationRequest(self, url, _kind, main):                # noqa: N802
                """It never goes anywhere: a link in a call opens in somebody's own browser."""
                if main and url.toString().startswith(("data:", ORIGIN)):
                    return True
                return not main and url.host() == "127.0.0.1"

            def createWindow(self, _kind):                                       # noqa: N802
                return None
        page = Page(self.profile, self)
        page.permissionRequested.connect(self._permit)
        page.renderProcessTerminated.connect(self._crashed)
        page.newWindowRequested.connect(self._outside)
        page.fullScreenRequested.connect(self._full)
        if hasattr(page, "desktopMediaRequested"):
            page.desktopMediaRequested.connect(self._screens)
        page.setVisible(True)                                  # or it is told once a minute what is new
        words = (Path(__file__).parent / "web" / "engine.html").read_text(encoding="utf-8")
        self.page = page
        page.setHtml(words.replace("@SERVER@", self.server.address).replace("@NAMES@", json.dumps({"imports": self.server.names()})), QUrl(f"{ORIGIN}/"))
        self._look.start()
        self._until = time.monotonic() + BEGINS

    @property
    def reaches(self) -> bool:
        """Whether something can be pressed in the page of a call, which is a page inside of this one: since Qt 6.8."""
        from PySide6.QtWebEngineCore import QWebEnginePage
        return hasattr(QWebEnginePage, "mainFrame")

    def press(self, what: str) -> None:
        """One of the buttons the call has of its own: "screen", "settings" or "hand"."""
        if self.page is not None and self.reaches:
            for frame in self.page.mainFrame().children():
                frame.runJavaScript(f"window.playraxCall && window.playraxCall({json.dumps(what)})", 0, lambda _said: None)

    def look(self, css: str) -> None:
        """The colours of a call's own page."""
        if self.page is not None and self.reaches:
            for frame in self.page.mainFrame().children():
                frame.runJavaScript(f"window.playraxLook && window.playraxLook({json.dumps(css)})", 0, lambda _said: None)

    def _full(self, asks) -> None:
        asks.accept()
        self.full.emit(bool(asks.toggleOn()))

    def _permit(self, asks) -> None:
        """Microphone, camera and speakers for a call somebody has gone into. Nothing else, and for nobody else."""
        from PySide6.QtWebEngineCore import QWebEnginePermission
        kinds = QWebEnginePermission.PermissionType
        fine = {kinds.MediaAudioCapture, kinds.MediaVideoCapture, kinds.MediaAudioVideoCapture, kinds.DesktopVideoCapture, kinds.DesktopAudioVideoCapture}
        here = asks.origin().host() in ("127.0.0.1", QUrl(ORIGIN).host())
        (asks.grant if here and asks.permissionType() in fine else asks.deny)()

    def _outside(self, asks) -> None:
        from PySide6.QtGui import QDesktopServices
        if asks.requestedUrl().scheme() in ("https", "http"):
            QDesktopServices.openUrl(asks.requestedUrl())

    def _screens(self, asks) -> None:
        self.asks_screen.emit(asks)

    def _crashed(self, how, code) -> None:
        log.warning("Matrix's page has ended (%s, %s)", getattr(how, "name", how), code)
        self.shut()
        self.gone.emit()

    def shut(self, why: str = "out") -> None:
        self._look.stop()
        page, self.page, self.ready = self.page, None, False
        if page is not None:
            page.deleteLater()
        asked, self._asked, self._waiting = {**self._asked, **{-i: (None, w[3], 0.0) for i, w in enumerate(self._waiting, 1)}}, {}, []
        for _done, failed, _until in asked.values():
            if failed is not None:
                failed(Wrong(why))

    def close(self) -> None:
        """All of it, for good."""
        self.shut()
        self.server.stop()
        if self.profile is not None:
            self.profile.deleteLater()
            self.profile = None
        shutil.rmtree(self.room, ignore_errors=True)

    # ── the sign-in ──
    @property
    def session(self) -> dict | None:
        kept = read_json(self.folder / SESSION, None)
        return kept if isinstance(kept, dict) and kept.get("access") else None

    def _keep(self, session: dict | None) -> None:
        with self._writing:
            path = self.folder / SESSION
            if session is None:
                path.unlink(missing_ok=True)
                return
            os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))         # for nobody else to read, before there is anything in it
            path.chmod(0o600)
            write_json(path, session)

    # ── talking ──
    def _heard(self, message: dict) -> None:
        """On a thread of the server's. What has to be written down is, before the page goes on."""
        if message.get("what") == "session":
            self._keep(message.get("session"))
            if message.get("session"):
                return
        self._came.emit(message)

    def _answer(self, message: dict) -> None:
        what = message.get("what")
        if what == "ready":
            self.ready = True
            waiting, self._waiting = self._waiting, []
            for one in waiting:
                self.ask(*one[:2], done=one[2], failed=one[3])
        elif what == "broken":
            log.warning("Matrix's page could not be read: %s", message.get("words"))
            self.shut("broken")
        elif what == "answer":
            done, failed, _until = self._asked.pop(message.get("id"), (None, None, 0.0))
            wrong = message.get("wrong")
            if wrong:
                log.info("Matrix: %s", wrong.get("kind") or wrong.get("code") or "something went wrong")
                if failed is not None:
                    failed(Wrong(wrong.get("kind") or "", wrong.get("words") or ""))
            elif done is not None:
                done(message.get("value"))
        else:
            self.said.emit(message)

    def ask(self, what: str, about: dict | None = None, *, done: Callable | None = None, failed: Callable | None = None) -> None:
        """Have the page do something. Both are called on the interface thread, one of them, once."""
        if not self.ready:
            self._waiting.append((what, about, done, failed))
            self.open()
            return
        self._number += 1
        self._asked[self._number] = (done, failed, time.monotonic() + SLOW.get(what, PATIENCE))
        words = ", ".join(json.dumps(x) for x in (self._number, what, about or {}))
        self.page.runJavaScript(f"void playrax.ask({words})")

    def _late(self) -> None:
        now = time.monotonic()
        if not self.ready:
            if now > self._until:
                log.warning("Matrix's page did not begin")
                self.shut("broken")
            return
        for number, (_done, failed, until) in list(self._asked.items()):
            if now > until:
                self._asked.pop(number, None)
                if failed is not None:
                    failed(Wrong("unreachable"))

    # ── what was decrypted ──
    def tidy(self) -> None:
        """What has not been looked at for the longest goes first, when there is too much. On a worker."""
        some = []
        for file in self.room.iterdir():
            try:
                about = file.stat()
                some.append((about.st_atime, about.st_size, file))
            except OSError:
                continue
        much = sum(size for _at, size, _file in some)
        for _at, size, file in sorted(some):
            if much <= ROOM:
                break
            file.unlink(missing_ok=True)
            much -= size


__all__ = ["Engine", "ORIGIN", "Wrong", "browser"]
