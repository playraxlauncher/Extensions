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
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QStackedWidget, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import PlayraxDialog, Spinner, button, field, label

log = logging.getLogger("playrax.ext.storefronts")

#: Qt adds its own name to what the browser says it is, and some sign-in pages turn away what they do not know.
_QT_TOKEN = "QtWebEngine"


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
    keep: Path | None = None              # where the session is kept, for a store that is its website
    paste: str = ""                       # what that looks like, for the way through another browser
    paste_address: str = ""               # the page to open there, where it is another one than here
    scheme: str = ""                      # ``itch`` when the way back is an ``itch://…`` that no page is at
    can_paste: bool = True
    cookie: Callable[[object], None] | None = None    # told about every cookie, for a store that is its website


def web_available() -> bool:
    """Whether Qt's own browser is installed. PySide6 has it in a package of its own."""
    try:
        from PySide6 import QtWebEngineWidgets             # noqa: F401 – probing for it
    except Exception:                                      # noqa: BLE001 – any failure is absence
        return False
    return True


def plain_agent(agent: str) -> str:
    return " ".join(part for part in agent.split(" ") if not part.startswith(_QT_TOKEN))


def make_profile(page: SignInPage, parent):
    """A browser session: gone with the window, or kept in ``page.keep``."""
    from PySide6.QtWebEngineCore import QWebEngineProfile
    if page.keep is None:
        profile = QWebEngineProfile(parent)
    else:
        profile = QWebEngineProfile(f"playrax-{page.store}", parent)
        profile.setPersistentStoragePath(str(page.keep / "web"))
        profile.setCachePath(str(page.keep / "web-cache"))
        profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    profile.setHttpUserAgent(page.agent or plain_agent(profile.httpUserAgent()))
    return profile


class SignIn(PlayraxDialog):
    """The window. ``account`` is who signed in, once somebody has."""

    SIZE = (560, 740)

    def __init__(self, api, page: SignInPage, parent=None):
        super().__init__(tr("store_signin_title", store=page.store), parent, size=self.SIZE,
                         subtitle=tr("store_signin_sub"))
        self.api, self.page = api, page
        self.account = ""
        self.view = self.profile = None
        self._closing = self._done = False
        self._windows: list = []                 # what the page opened, on top of it
        self.body.setContentsMargins(0, 0, 0, 0)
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
        column.addWidget(label(tr("store_signin_elsewhere", store=page.store), "muted", wrap=True))
        if page.paste:
            column.addWidget(label(page.paste, "muted", wrap=True))
        self.open_btn = button(tr("store_signin_open_browser"), icon_name="external", on_click=self._open_elsewhere)
        column.addWidget(self.open_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.pasted = QLineEdit()
        self.pasted.returnPressed.connect(self._use_pasted)
        column.addWidget(field(tr("store_signin_paste"), self.pasted))
        self.paste_problem = label("", "error", wrap=True)
        self.paste_problem.hide()
        column.addWidget(self.paste_problem)
        self.paste_btn = button(tr("store_signin"), "primary", on_click=self._use_pasted)
        column.addWidget(self.paste_btn, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch()
        self.other = other
        self.stack.addWidget(other)

        self.retry_btn = self.add_footer_button(tr("store_try_again"), on_click=self.start, left=True)
        self.retry_btn.hide()
        self.other_btn = self.add_footer_button(tr("store_signin_use_browser"), on_click=self.elsewhere, left=True)
        self.other_btn.setVisible(page.can_paste)
        self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        self._address = ""
        QTimer.singleShot(0, self.start)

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
        if not web_available():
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
        self.profile = make_profile(self.page, self)
        if self.page.scheme:
            # Qt drops an address nobody has claimed without a word. Claimed,
            # it is asked about like any other, and that is where it is caught.
            from PySide6.QtWebEngineCore import QWebEngineUrlRequestJob, QWebEngineUrlSchemeHandler

            class Nothing(QWebEngineUrlSchemeHandler):
                def requestStarted(self, job):             # noqa: N802 – Qt
                    job.fail(QWebEngineUrlRequestJob.Error.RequestAborted)
            self._claimed = Nothing(self.profile)
            self.profile.installUrlSchemeHandler(self.page.scheme.encode(), self._claimed)
        if self.page.cookie is not None:
            self.profile.cookieStore().cookieAdded.connect(lambda cookie: self.page.cookie(cookie))
        self.view = self._new_view(first=True)
        self.stack.addWidget(self.view)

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

    def _open_elsewhere(self) -> None:
        QDesktopServices.openUrl(QUrl(self.page.paste_address or self._address))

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
        if self.profile is not None:
            self.profile.deleteLater()
            self.profile = None
