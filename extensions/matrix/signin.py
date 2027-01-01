"""Signing in: the server first, and then a password, or the server's own page where it has one.

A password is given to the server and kept nowhere. Where the server signs
people in on a page of its own, that page is opened, here or in somebody's own
browser, and it sends the browser back to an address on this computer.
"""

from __future__ import annotations

import html
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import shiboken6
from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtWidgets import QLineEdit

from playrax.api import require, tr
from playrax.api.types import ConsoleRow
from playrax.api.ui import PlayraxDialog, button

from .engine import browser

chats = require("chats")
SITE = "https://playraxlauncher.com/"
SERVER = "matrix.org"


class Back(QObject):
    """Where the server's page sends the browser back to. It listens for one answer, on this computer alone."""

    came = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        back, words = self, tr("matrix_back_here")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):                            # noqa: N802
                said = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
                good = bool(said.get("code") or said.get("loginToken") or said.get("error"))
                page = f"<!doctype html><meta charset=utf-8><title>Playrax</title><body style='font:18px sans-serif;background:#16161d;color:#e8e6f2;display:grid;place-items:center;height:90vh'>{html.escape(words)}".encode()
                self.send_response(200 if good else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(page) if good else 0))
                self.end_headers()
                if good:
                    self.wfile.write(page)
                    back.came.emit(said)

            def log_message(self, *_):
                pass
        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self.address = f"http://127.0.0.1:{self._http.server_port}/{secrets.token_urlsafe(8)}"
        threading.Thread(target=self._http.serve_forever, name="matrix-back", daemon=True).start()

    def close(self) -> None:
        http, self._http = self._http, None
        if http is not None:
            threading.Thread(target=lambda: (http.shutdown(), http.server_close()), daemon=True).start()


def apart(address: str) -> tuple[str, str] | None:
    """``@you:server`` as the two of them, or ``None`` for anything else."""
    name, colon, server = address.strip().lstrip("@").partition(":")
    return (name, server) if name and colon and "." in server and not server.startswith("//") else None


class Way(QObject):
    """One sign-in, whoever shows it. ``changed`` whenever ``step`` or ``wrong`` is another."""

    changed = Signal()

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account = account
        self.step, self.wrong = "server", ""             # "server", "looks", "enter", "waits", "web"
        self.found: dict = {}
        self.user, self.server = "", SERVER
        self.back: Back | None = None

    def to(self, step: str, wrong="") -> None:
        if shiboken6.isValid(self):
            self.step, self.wrong = step, chats.explain(wrong) if isinstance(wrong, Exception) else wrong
            self.changed.emit()

    def look(self, server: str, user: str = "") -> None:
        """Ask ``server`` how it signs people in. Nobody is signed in by that, and nothing but the question is sent."""
        whole = apart(server) if server.strip().startswith("@") else apart(user)
        if whole is not None:                            # somebody has written all of their address into one of the two
            user, server = whole
        self.user, self.server = user.strip().lstrip("@"), server.strip() or SERVER
        server = self.server
        self.to("looks")

        def found(about: dict) -> None:
            self.found = about
            self.to("enter" if about["password"] or about["web"] else "server", "" if about["password"] or about["web"] else tr("matrix_no_way"))
        self.account.have(lambda: self.account.ask("look", {"server": server}, found, lambda w: self.to("server", w)), lambda w: self.to("server", w))

    def enter(self, user: str, password: str) -> None:
        if user.strip() and password:
            self.to("waits")
            self.account.ask("enter", {"at": self.found["at"], "user": user.strip(), "password": password, "device": self.account.device}, lambda _v: None, lambda w: self.to("enter", tr("matrix_wrong_password") if w.kind == "forbidden" else w))

    def web(self, opened, *, make: bool = False) -> None:
        """``opened`` is given the address of the page to sign in on."""
        self.stop()
        self.back = Back(self)
        self.back.came.connect(self._came, Qt.ConnectionType.QueuedConnection)
        self.account.ask("web", {"at": self.found["at"], "back": self.back.address, "site": SITE, "name": "Playrax", "make": make}, lambda url: (self.to("web"), opened(url)), lambda w: self.to("enter", w))

    def _came(self, said: dict) -> None:
        self.stop()
        if said.get("error"):
            return self.to("enter", said.get("error_description") or said["error"])
        self.to("waits")
        self.account.ask("returned", {"code": said.get("code"), "state": said.get("state"), "token": said.get("loginToken"), "device": self.account.device}, lambda _v: None, lambda w: self.to("enter", w))

    def stop(self) -> None:
        if self.back is not None:
            self.back.close()
            self.back = None


class Web(PlayraxDialog):
    """The server's page, in Playrax. What is typed there goes to the server and is not looked at."""

    INSIDE = LIVE = True

    def __init__(self, way: Way, url: str, parent=None):
        super().__init__(tr("matrix_sign_in"), parent, size=(560, 760), subtitle=way.found.get("name", ""))
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView
        self.way = way
        self.body.setContentsMargins(0, 0, 0, 0)
        self.profile = QWebEngineProfile(self)           # gone with the window
        self.view = QWebEngineView(self)
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.body.addWidget(self.view, 1)
        self.footer.addWidget(button(tr("matrix_own_browser"), icon_name="external", on_click=lambda: (way.account.api.ui.open_url(url), self.reject())))
        self.view.load(QUrl(url))
        way.changed.connect(lambda: self.accept() if way.step != "web" else None)

    def done(self, how: int) -> None:
        self.view.setPage(None)
        super().done(how)


class SignIn(chats.Door):
    """The way in, as what is in the middle of the page: who and where first, and then what that server wants."""

    def __init__(self, account, parent=None):
        super().__init__(account, parent)
        self.way = Way(account, self)
        self.way.changed.connect(self.refresh)
        account.changed.connect(self._goes)
        self.refresh()

    def _goes(self) -> None:
        if self.way.step == "looks" and hasattr(self, "words"):
            self.words.setText(self._looking())

    def _looking(self) -> str:
        return tr("matrix_getting", percent=round(self.account.share * 100)) if self.account.how == "getting" else tr("matrix_asks", server=self.way.server)

    def refresh(self) -> None:
        self.clear()
        way = self.way
        if not browser():
            self.head(tr("matrix_sign_in"), tr("matrix_no_browser"))
            return
        if way.step in ("looks", "waits", "web"):
            self.head(tr("matrix_sign_in"))
            self.words = self.wait(self._looking() if way.step == "looks" else tr({"waits": "matrix_waits", "web": "matrix_web_waits"}[way.step]))
            if way.step == "web":
                self.foot((tr("matrix_cancel"), lambda: (way.stop(), way.to("enter"))))
        elif way.step == "server":
            self._who()
        else:
            self._what()

    def _who(self) -> None:
        way = self.way
        self.head(tr("matrix_sign_in"), tr("matrix_was_out") if self.account.why == "out" else tr("matrix_about_long"))
        self.user, self.server = QLineEdit(way.user), QLineEdit(way.server)
        self.user.setPlaceholderText(tr("matrix_user_example"))
        self.server.setPlaceholderText(SERVER)
        self.user.editingFinished.connect(self._split)
        self.field(tr("matrix_user"), self.user)
        self.field(tr("matrix_server"), self.server, tr("matrix_server_usual"))
        self.wrong(way.wrong)
        self.go(tr("matrix_next"), lambda: way.look(self.server.text(), self.user.text()))
        self.foot((tr("matrix_make"), lambda: self._make_one()))
        self.focus()

    def _split(self) -> None:
        """Somebody has pasted all of ``@you:server``."""
        whole = apart(self.user.text())
        if whole is not None:
            self.user.setText(whole[0])
            self.server.setText(whole[1])

    def _make_one(self) -> None:
        self.way.look(self.server.text())                # what comes next has the button for it, where that server lets people in

    def _what(self) -> None:
        way, found = self.way, self.way.found
        where = found["name"]
        if found["password"]:
            self.head(tr("matrix_hello", name=way.user) if way.user else tr("matrix_sign_in"), tr("matrix_on", server=where))
            self.password = QLineEdit()
            if not way.user:
                self.user = QLineEdit()
                self.field(tr("matrix_user"), self.user)
            self.field(tr("matrix_password"), self.password, secret=True)
            self.wrong(way.wrong)
            self.go(tr("matrix_sign_in_do"), lambda: way.enter(way.user or self.user.text(), self.password.text()))
            if found["web"]:
                self.way_(tr("matrix_web"), lambda: way.web(self._open), "globe")
        else:
            self.head(tr("matrix_sign_in"), tr("matrix_web_on", server=where))
            self.wrong(way.wrong)
            self.go(tr("matrix_web_go", server=where), lambda: way.web(self._open), "external")
        self.foot((tr("matrix_other_server"), lambda: way.to("server")), *([(tr("matrix_make"), lambda: way.web(self._open, make=True))] if found.get("makes") else []))
        self.focus()

    def way_(self, words: str, run, icon: str) -> None:
        """``way`` is the sign-in here, so the card's own goes by another name."""
        chats.Door.way(self, words, run, icon)

    def _open(self, url: str) -> None:
        Web(self.way, url, self.window()).open()


_console: dict[int, Way] = {}


def rows(account) -> list[ConsoleRow]:
    """The same in console mode, one line after the other."""
    way = _console.get(id(account))
    if way is None or not shiboken6.isValid(way):
        way = _console[id(account)] = Way(account, account)
        way.changed.connect(account.api.ui.home_changed)
    if not browser():
        return [ConsoleRow(tr("matrix_no_browser"), dim=True, lines=5)]
    out = [ConsoleRow(way.wrong, icon="warning", dim=True, lines=3)] if way.wrong else []
    if way.step in ("looks", "waits", "web"):
        words = tr("matrix_getting", percent=round(account.share * 100)) if account.how == "getting" else tr({"looks": "matrix_asks", "waits": "matrix_waits", "web": "matrix_web_waits"}[way.step], server=way.server)
        return [ConsoleRow(words, dim=True, icon="clock"), *([ConsoleRow(tr("matrix_cancel"), run=lambda: (way.stop(), way.to("enter")), icon="close")] if way.step == "web" else [])]
    if way.step == "server":
        def typed(what: str):
            def write(words: str) -> None:
                whole = apart(words)
                if whole is not None:
                    way.user, way.server = whole
                elif words.strip():
                    setattr(way, what, words.strip().lstrip("@"))
                way.changed.emit()
            return write
        out += [ConsoleRow(tr("matrix_user"), value=way.user, text=way.user, icon="user", write=typed("user")), ConsoleRow(tr("matrix_server"), hint=tr("matrix_server_usual"), value=way.server, text=way.server, icon="globe", write=typed("server"))]
        return [*out, ConsoleRow(tr("matrix_next"), icon="chevron_right", run=lambda: way.look(way.server, way.user))] if way.user else out
    name = getattr(way, "name", way.user)

    def named(words: str) -> None:
        way.name = words.strip()
        way.changed.emit()

    def opened(url: str) -> None:
        Web(way, url, account.api.window).open()
    if way.found["password"]:
        out.append(ConsoleRow(tr("matrix_user"), value=name, icon="user", text=name, write=named))
        if name:
            out.append(ConsoleRow(tr("matrix_password"), hint=tr("matrix_password_console"), icon="key", write=lambda words: way.enter(name, words)))
    if way.found["web"]:
        out.append(ConsoleRow(tr("matrix_web"), hint=tr("matrix_web_hint"), icon="globe", run=lambda: way.web(opened)))
    return [*out, ConsoleRow(tr("matrix_other_server"), run=lambda: way.to("server"), icon="chevron_left")]


__all__ = ["Back", "SignIn", "Way", "Web", "apart", "rows"]
