"""Signing in to a store on the store's own page, in a window of Playrax's.

The password is typed into the store's page and nothing here ever sees it.
What is caught is the address the store sends the browser back to, which
carries a code that is good once. Without Qt's browser – or for whoever would
rather use their own – the same page opens there, and the address or the code
is pasted here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QStackedWidget, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import PlayraxDialog, Spinner, button, field, label

from .web import claim, plain_agent

log = logging.getLogger("playrax.ext.storefronts")


@dataclass
class SignInPage:
    """Where to sign in, and how to tell that it is done.

    ``address`` may be a function, which is then asked off the interface
    thread. ``caught`` is given every address the browser goes to and answers
    with the code once it is in one. ``read`` is given the address and the
    text of every page that has loaded, for a store that shows the code
    instead. ``finish`` takes the code, off the interface thread, and returns
    the name of the account.
    """

    store: str
    address: str | Callable[[], str]
    finish: Callable[[str], str]
    caught: Callable[[str], str] = lambda address: ""
    read: Callable[[str, str], str] | None = None
    agent: str = ""                       # what the browser says it is, where a store wants something particular
    paste: str = ""                       # what that looks like, for the way through another browser
    paste_address: str = ""               # the page to open there, where it is another one than here
    scheme: str = ""                      # ``itch`` when the way back is an ``itch://…`` that no page is at
    can_paste: bool = True
    outside: bool = False                 # the store turns people away who sign in anywhere but in a browser of their own
    until_web: bool = False               # it is about the website alone, and done once that is signed in
    note: str = ""                        # said under the title, where it is not the usual thing
    cookie: Callable[[object], None] | None = None    # told about every cookie, for a store that is its website
    answers: tuple = ()                   # ``(question, answer)`` for what the store's own app on a phone asks meanwhile


class Answers(QWidget):
    """What a store's app on the phone asks while somebody signs in here, and what is right for this very sign-in."""

    def __init__(self, title: str, some, parent=None):
        super().__init__(parent)
        lay = QGridLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setHorizontalSpacing(14)
        lay.setVerticalSpacing(5)
        lay.setColumnStretch(1, 1)
        lay.addWidget(label(title, bold=True, size=9.5), 0, 0, 1, 2)
        for n, (asked, answer) in enumerate(some, 1):
            lay.addWidget(label(asked, "muted", size=9.2), n, 0, Qt.AlignmentFlag.AlignTop)
            lay.addWidget(label(answer, wrap=True, size=9.2), n, 1)


def web_available() -> bool:
    """Whether Qt's own browser is installed. PySide6 has it in a package of its own."""
    try:
        from PySide6 import QtWebEngineWidgets             # noqa: F401 – probing for it
    except Exception:                                      # noqa: BLE001 – any failure is absence
        return False
    return True


def make_profile(page: SignInPage, parent):
    """A browser session that is gone with the window. A store that has a shop here has one that lasts, see ``web.py``."""
    from PySide6.QtWebEngineCore import QWebEngineProfile
    profile = QWebEngineProfile(parent)
    profile.setHttpUserAgent(page.agent or plain_agent(profile.httpUserAgent()))
    return profile


class SignIn(PlayraxDialog):
    """The window. ``account`` is who signed in, once somebody has."""

    INSIDE = True                                          # over Playrax's window, not beside it
    LIVE = True                                            # there is a page in it: on a television it is shown as it is, with a pointer

    SIZE = (560, 740)

    def __init__(self, api, page: SignInPage, parent=None, session=None):
        super().__init__(tr("store_signin_title", store=page.store), parent, size=(560, 470) if page.outside else self.SIZE,
                         subtitle=page.note or tr("store_signin_sub"))
        self.api, self.page = api, page
        self.session = session                   # the store's lasting one, which its shop is open in as well
        self.account = ""
        self.view = self.profile = None
        self._closing = self._done = False
        self._windows: list = []                 # what the page opened, on top of it
        self.body.setContentsMargins(0, 0, 0, 0)
        if page.answers:
            holder = QWidget()
            inner = QVBoxLayout(holder)
            inner.setContentsMargins(22, 12, 22, 14)
            inner.addWidget(Answers(tr("store_phone_asks", store=page.store), page.answers))
            self.body.addWidget(holder)
            self.resize(self.width(), self.height() + 90)
        self.stack = QStackedWidget()
        self.body.addWidget(self.stack, 1)

        # what is there while something is being waited for, and when it went wrong
        waiting = QWidget()
        column = QVBoxLayout(waiting)
        column.setContentsMargins(22, 18, 22, 18)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.spinner = Spinner(16)
        row.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignTop)
        self.status = label("", "muted", wrap=True)
        row.addWidget(self.status, 1)
        column.addLayout(row)
        column.addStretch()
        self.waiting = waiting
        self.stack.addWidget(waiting)

        # through another browser
        other = QWidget()
        column = QVBoxLayout(other)
        column.setContentsMargins(22, 18, 22, 18)
        column.setSpacing(14)
        self.open_btn = button(tr("store_signin_open_browser"), "primary" if page.outside else None, icon_name="external", on_click=self._open_elsewhere)
        if page.outside:
            column.addWidget(label(tr("store_signin_outside", store=page.store), wrap=True))
            for number, words, below in ((1, tr("store_signin_step_open", store=page.store), self.open_btn), (2, page.paste, None)):
                line = QHBoxLayout()
                line.setSpacing(12)
                line.addWidget(label(str(number), "muted", size=12, bold=True), 0, Qt.AlignmentFlag.AlignTop)
                part = QVBoxLayout()
                part.setSpacing(8)
                part.addWidget(label(words, wrap=True))
                if below is not None:
                    part.addWidget(below, 0, Qt.AlignmentFlag.AlignLeft)
                line.addLayout(part, 1)
                column.addLayout(line)
        else:
            column.addWidget(label(tr("store_signin_elsewhere", store=page.store), "muted", wrap=True))
            if page.paste:
                column.addWidget(label(page.paste, "muted", wrap=True))
            column.addWidget(self.open_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.pasted = QLineEdit()
        self.pasted.returnPressed.connect(self._use_pasted)
        column.addWidget(field(tr("store_signin_or_paste" if page.outside else "store_signin_paste"), self.pasted))
        self.paste_problem = label("", "error", wrap=True)
        self.paste_problem.hide()
        column.addWidget(self.paste_problem)
        self.paste_btn = button(tr("store_signin"), None if page.outside else "primary", on_click=self._use_pasted)
        column.addWidget(self.paste_btn, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch()
        self.other = other
        self.stack.addWidget(other)

        self.retry_btn = self.add_footer_button(tr("store_try_again"), on_click=self.start, left=True)
        self.retry_btn.hide()
        self.other_btn = self.add_footer_button(tr("store_signin_use_browser"), on_click=self.elsewhere, left=True)
        self.other_btn.setVisible(page.can_paste)
        self.here_btn = self.add_footer_button(tr("store_signin_here"), "ghost", on_click=self._here, left=True)
        self.here_btn.setVisible(page.outside and web_available())
        self.add_footer_button(tr("store_signin_not_now") if page.until_web else tr("dlg_close"), on_click=self.reject)
        self._address = ""
        self._try_here = False
        self._opened, self._seen = False, ""     # the browser was opened from here, and what was on the clipboard already
        QGuiApplication.instance().applicationStateChanged.connect(self._came_back)
        QGuiApplication.clipboard().dataChanged.connect(self._look_at_clipboard)
        if page.until_web and session is not None:
            self._known = 0
            self._web = QTimer(self)
            self._web.timeout.connect(self._look_at_web)
            self._web.start(300)
        QTimer.singleShot(0, self.start)

    def _look_at_web(self) -> None:
        """Done once the website is signed in – and a moment later, when it has also told whatever else it belongs with."""
        self._known = self._known + 1 if self.session.signed_in else 0
        if self._known >= 4 and not self._closing:
            self.account = self.page.store
            self.accept()

    # ── the page ─────────────────────────────────────────────────────────
    def start(self) -> None:
        self.retry_btn.hide()
        self._done = False
        self._wait(tr("store_signin_opening", store=self.page.store))
        if callable(self.page.address):
            self.api.jobs.run_async(self.page.address, on_done=self._go, until=self,
                                    on_error=lambda exc: self.trouble(str(exc)))
        else:
            self._go(self.page.address)

    def _go(self, address: str) -> None:
        if self._closing:
            return
        self._address = address
        if not web_available() or self.page.outside and not self._try_here:
            self.elsewhere()
            return
        try:
            if self.view is None:
                self._make_view()
        except Exception as exc:                           # noqa: BLE001 – shown, and there is another way
            log.warning("the sign-in browser could not be made: %s", exc)
            self.elsewhere()
            return
        self.view.setUrl(QUrl(address))
        self.stack.setCurrentWidget(self.view)

    def _make_view(self) -> None:
        self.profile = self.session.profile() if self.session is not None else make_profile(self.page, self)
        self._claimed = claim(self.profile, self.page.scheme) if self.page.scheme else None
        if self.page.cookie is not None:
            cookies = self.profile.cookieStore()
            cookies.cookieAdded.connect(self._cookie)
            cookies.loadAllCookies()             # and those of a shop somebody is signed in to already
        self.view = self._new_view(first=True)
        self.stack.addWidget(self.view)

    def _cookie(self, cookie) -> None:
        if not self._closing:
            self.page.cookie(cookie)

    def _new_view(self, first: bool = False):
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView
        dialog = self

        class Page(QWebEnginePage):
            """One that gives whatever the store opens – "Sign in with…" – a place in the same window."""

            def acceptNavigationRequest(self, url, _kind, main):  # noqa: N802 – Qt
                """The way back may be an address only an application knows, which no page is ever loaded for."""
                if main and not dialog._closing and not dialog._done:
                    code = dialog.page.caught(url.toString())
                    if code:
                        # Done from this moment: turned away, the page is about
                        # to say that it could not be loaded.
                        dialog._done = True
                        QTimer.singleShot(0, lambda: None if dialog._closing else dialog._finish(code))
                        return False
                return True

            def createWindow(self, _kind):                 # noqa: N802 – Qt
                return dialog._popup().page()

            def javaScriptConsoleMessage(self, *_args):    # noqa: N802 – Qt
                pass                                       # a store's own chatter is not for Playrax's log

        view = QWebEngineView(self)
        view.setPage(Page(self.profile, view))
        view.urlChanged.connect(self._went_to)
        view.loadFinished.connect(lambda ok, v=view: self._loaded(v, ok, first))
        return view

    def _popup(self):
        view = self._new_view()
        self._windows.append(view)
        self.stack.addWidget(view)
        self.stack.setCurrentWidget(view)
        view.page().windowCloseRequested.connect(lambda v=view: self._close_popup(v))
        return view

    def _close_popup(self, view) -> None:
        if view in self._windows:
            self._windows.remove(view)
            self.stack.removeWidget(view)
            view.deleteLater()
        if not self._closing and not self._done:
            self.stack.setCurrentWidget(self._windows[-1] if self._windows else self.view)

    # ── watching where it goes ───────────────────────────────────────────
    def _caught(self, code: str) -> None:
        if not self._closing and not self._done:
            self._finish(code)

    def _went_to(self, url: QUrl) -> None:
        code = "" if self._closing or self._done else self.page.caught(url.toString())
        if code:
            self._caught(code)

    def _loaded(self, view, ok: bool, first: bool) -> None:
        if self._closing or self._done:
            return
        if not ok:
            # The way back is often an address nothing answers at, and that is
            # caught before this. A page that sent the browser on says so too.
            if first and view.url().toString() in ("", "about:blank", self._address):
                self.trouble(tr("store_signin_unreachable", store=self.page.store))
            return
        if self.page.read is not None:
            address = view.url().toString()

            def seen(text: str) -> None:
                if self._closing or self._done:
                    return
                code = self.page.read(address, text or "")
                if code:
                    self._finish(code)
            view.page().toPlainText(seen)

    # ── through another browser ──────────────────────────────────────────
    def elsewhere(self) -> None:
        if not self.page.can_paste:
            self.trouble(tr("store_signin_no_browser"))
            return
        if self.view is not None:
            self.view.stop()
        self.other_btn.hide()
        self.retry_btn.hide()
        self.open_btn.setEnabled(bool(self.page.paste_address or self._address))
        self.stack.setCurrentWidget(self.other)

    def _here(self) -> None:
        """In this window after all. It may work for somebody."""
        self._try_here = True
        self.here_btn.hide()
        self.resize(*self.SIZE)
        self.start()

    def _open_elsewhere(self) -> None:
        self._opened, self._seen = True, QGuiApplication.clipboard().text()
        QDesktopServices.openUrl(QUrl(self.page.paste_address or self._address))

    # ── a code that has been copied ──
    def _came_back(self, state) -> None:
        if state == Qt.ApplicationState.ApplicationActive and not self._closing:
            QTimer.singleShot(150, self, self._look_at_clipboard)      # on Wayland it can only be read by who is in front

    def _look_at_clipboard(self) -> None:
        """Take the code from there, if that is what has been copied since the browser was opened. Anything else is left alone."""
        if not self._opened or self._closing or self._done or self.stack.currentWidget() is not self.other or QGuiApplication.focusWindow() is None:
            return
        text = QGuiApplication.clipboard().text()
        if not text or text == self._seen or len(text) > 20_000:
            return
        self._seen = text
        code = (self.page.caught(text.strip()) if "://" in text else "") or (self.page.read("", text) if self.page.read is not None else "")
        if code:
            self._finish(code)

    def code_in(self, text: str) -> str:
        """The code in what was pasted: an address, the text of the page, or the code by itself."""
        text = text.strip()
        found = self.page.caught(text) if "://" in text else ""
        if not found and self.page.read is not None:
            found = self.page.read("", text)
        if not found and text and "://" not in text and not any(c.isspace() for c in text) and "{" not in text:
            found = text.strip('"')
        return found

    def _use_pasted(self) -> None:
        code = self.code_in(self.pasted.text())
        self.paste_problem.setVisible(not code)
        if not code:
            self.paste_problem.setText(tr("store_signin_no_code"))
            return
        self._finish(code)

    # ── finishing ────────────────────────────────────────────────────────
    def _finish(self, code: str) -> None:
        self._done = True
        self.other_btn.hide()
        self._wait(tr("store_signing_in"))

        def done(account) -> None:
            if self._closing:
                return
            self.account = str(account or self.page.store)
            self.accept()

        self.api.jobs.run_async(self.page.finish, code, on_done=done, until=self,
                                on_error=lambda exc: self.trouble(str(exc)))

    def _wait(self, text: str) -> None:
        self.stack.setCurrentWidget(self.waiting)
        self.spinner.show()
        self._say(text, "muted")

    def _say(self, text: str, role: str) -> None:
        self.status.setProperty("role", role)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(text)

    def trouble(self, text: str) -> None:
        if self._closing:
            return
        self._done = True
        self.stack.setCurrentWidget(self.waiting)
        self.spinner.hide()
        self._say(text or tr("store_signin_failed"), "error")
        self.retry_btn.show()
        self.other_btn.setVisible(self.page.can_paste)

    # ── getting out ──────────────────────────────────────────────────────
    def done(self, result: int) -> None:                   # noqa: A003 – Qt
        self._shut_down()
        super().done(result)

    def _shut_down(self) -> None:
        """The pages go before the session they use, or Qt complains and keeps both."""
        if self._closing:
            return
        self._closing = True
        QGuiApplication.instance().applicationStateChanged.disconnect(self._came_back)
        QGuiApplication.clipboard().dataChanged.disconnect(self._look_at_clipboard)
        views, self._windows = [*self._windows, self.view], []
        self.view = None
        for view in views:
            if view is None:
                continue
            try:
                view.stop()
                page = view.page()
                view.setPage(None)
                page.deleteLater()
                view.setParent(None)
                view.deleteLater()
            except RuntimeError:
                pass
        profile, self.profile = self.profile, None
        if profile is None:
            return
        if self._claimed is not None:
            profile.removeUrlSchemeHandler(self._claimed)
        if self.page.cookie is not None:
            profile.cookieStore().cookieAdded.disconnect(self._cookie)
        if self.session is None:
            profile.deleteLater()


class Quiet:
    """The same without a window, for somebody who is signed in to the website already: the store only has to be asked for the code.

    Nothing is typed and nothing is agreed to here. A store that wants either
    leaves the page standing, and after a while that is a no.
    """

    WAITS = 25_000

    def __init__(self, api, page: SignInPage, session, then):
        from PySide6.QtWebEngineCore import QWebEnginePage
        self.api, self.page, self._then, self._over = api, page, then, False
        quiet = self

        class Page(QWebEnginePage):
            def acceptNavigationRequest(self, url, _kind, main):  # noqa: N802 – Qt
                code = quiet.page.caught(url.toString()) if main and not quiet._over else ""
                if code:
                    QTimer.singleShot(0, lambda: quiet._finish(code))
                return not code

            def javaScriptConsoleMessage(self, *_args):    # noqa: N802 – Qt
                pass

        self.web = Page(session.profile(), QGuiApplication.instance())
        self._forget = session.used_by(self.stop)
        self.web.loadFinished.connect(self._loaded)
        self._late = QTimer(self.web)
        self._late.setSingleShot(True)
        self._late.timeout.connect(lambda: self._end(""))
        self._late.start(self.WAITS)
        if callable(page.address):
            api.jobs.run_async(page.address, on_done=self._go, on_error=lambda _exc: self._end(""))
        else:
            self._go(page.address)

    def _go(self, address: str) -> None:
        if not self._over:
            self.web.setUrl(QUrl(address))

    def _loaded(self, ok: bool) -> None:
        if self._over or not ok or self.page.read is None:
            return
        address = self.web.url().toString()
        self.web.toPlainText(lambda text: None if self._over else self._read(address, text or ""))

    def _read(self, address: str, text: str) -> None:
        code = self.page.read(address, text)
        if code:
            self._finish(code)

    def _finish(self, code: str) -> None:
        if self._over:
            return
        self._over = True
        self._close()

        def failed(exc) -> None:
            log.info("%s: the library could not be signed in along with the website: %s", self.page.store, exc)
            self._then("")
        self.api.jobs.run_async(self.page.finish, code, on_done=lambda name: self._then(str(name or self.page.store)), on_error=failed)

    def _end(self, account: str) -> None:
        if not self._over:
            self._over = True
            self._close()
            self._then(account)

    def stop(self) -> None:
        """The session is going. Nobody is told."""
        self._over = True
        self._close()

    def _close(self) -> None:
        self._forget()
        web, self.web = self.web, None
        if web is not None:
            self._late.stop()
            web.deleteLater()
