"""Playrax's end of the connection to what runs inside Spotify, :file:`playrax.js`.

A websocket that only this computer can reach, that only answers a page of
Spotify's own, and only when it knows the key. The other side wants a key too,
so whatever else happens to listen on that port learns nothing.
"""

from __future__ import annotations

import hmac
import json
import threading

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtNetwork import QHostAddress
from PySide6.QtWebSockets import QWebSocket, QWebSocketServer

from playrax.api import on_gui

PORTS = (38917, 38918, 38919)
#: Where the pages of Spotify's program come from.
ORIGIN = "https://xpui.app.spotify.com"


class Refused(Exception):
    """Spotify could not do or say something, in its own words."""


class Bridge(QObject):
    joined = Signal()
    left = Signal()
    now = Signal(dict)
    stocked = Signal()
    failed = Signal(str, str)                     # what it was asked to do, and what it said

    def __init__(self, mine: str, theirs: str, log):
        super().__init__()
        self._mine, self._theirs, self.log = mine, theirs, log
        self._server: QWebSocketServer | None = None
        self._socket: QWebSocket | None = None
        self._known = False
        self.version = ""
        self._next = 0
        self._waiting: dict[int, tuple[threading.Event, list]] = {}

    @property
    def connected(self) -> bool:
        return self._known

    def listen(self, ports=PORTS) -> bool:
        server = self._server = QWebSocketServer("Playrax", QWebSocketServer.SslMode.NonSecureMode, self)
        server.newConnection.connect(self._met)
        for port in ports:
            if server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), port):
                return True
        self.log.warning("none of the ports for Spotify is free: %s", server.errorString())
        return False

    @property
    def port(self) -> int:
        return self._server.serverPort() if self._server is not None else 0

    def close(self) -> None:
        self._lost()
        if self._server is not None:
            self._server.close()

    def _met(self) -> None:
        while (socket := self._server.nextPendingConnection()) is not None:
            if socket.origin() != ORIGIN or not hmac.compare_digest(socket.requestUrl().path().strip("/").encode(), self._mine.encode()):
                self.log.warning("somebody who is not Spotify was at the door: %s", socket.origin()[:80])
                socket.abort()
                socket.deleteLater()
                continue
            old, self._socket, self._known = self._socket, socket, False
            if old is not None:
                old.disconnected.disconnect()
                old.close()
                old.deleteLater()
            socket.setParent(self)
            socket.textMessageReceived.connect(lambda words, s=socket: self._heard(s, words))
            socket.disconnected.connect(lambda s=socket: self._gone(s))
            socket.sendTextMessage(json.dumps({"key": self._theirs}))

    def _gone(self, socket: QWebSocket) -> None:
        if socket is self._socket:
            self._lost()

    def _lost(self) -> None:
        socket, self._socket, was, self._known = self._socket, None, self._known, False
        for event, _answer in list(self._waiting.values()):
            event.set()
        self._waiting.clear()
        if socket is not None:
            socket.disconnected.disconnect()
            socket.close()
            socket.deleteLater()
        if was:
            self.left.emit()

    def _heard(self, socket: QWebSocket, words: str) -> None:
        if socket is not self._socket:
            return
        try:
            said = json.loads(words)
        except ValueError:
            return
        if "hello" in said:
            self.version, self._known = str(said["hello"]), True
            self.log.info("Spotify %s is connected", said.get("spotify") or "")
            self.joined.emit()
        elif "now" in said:
            self.now.emit(said["now"])
        elif said.get("stocked"):
            self.stocked.emit()
        elif said.get("id") in self._waiting:
            event, answer = self._waiting.pop(said["id"])
            answer.append(said)
            event.set()
        elif "failed" in said:
            self.failed.emit(str(said.get("of")), str(said["failed"]))

    # ── to Spotify ──
    def tell(self, what: str, **args) -> None:
        """Have something done, and do not wait for it."""
        if self._known:
            self._socket.sendTextMessage(json.dumps({"tell": what, "with": args}))

    def ask(self, what: str, *, patience: float = 25.0, **args):
        """What Spotify answers. On a worker: it waits."""
        assert QThread.currentThread() != self.thread(), "this would wait for itself"
        event, answer = threading.Event(), []

        def send() -> None:
            if not self._known:
                event.set()
                return
            self._next += 1
            self._waiting[self._next] = (event, answer)
            self._socket.sendTextMessage(json.dumps({"id": self._next, "ask": what, "with": args}))
        on_gui(send)
        event.wait(patience)
        if not answer:
            raise Refused("no answer")
        if "failed" in answer[0]:
            raise Refused(str(answer[0]["failed"]))
        return answer[0].get("found")


__all__ = ["Bridge", "PORTS", "Refused"]
