"""Signing in to Microsoft, the way every other launcher does it.

There are two Microsoft sign-ins behind Minecraft Bedrock and they are not the
same account link:

**To play online** the game needs an OAuth *refresh token*, which WineGDK's
XUser reads out of the Wine prefix and trades for Xbox Live tokens itself.
Microsoft hands one out two ways. The device code – eight characters typed into
``microsoft.com/link`` on another device – is the one that needs no browser,
and it is what BedrockOnLinux's own command line uses because a command line
has nowhere to put a page. The other is the ordinary one: Microsoft's sign-in
page opens in a window, the person signs in there, and Microsoft sends the
browser to ``oauth20_desktop.srf`` with the token in the address. That is what
the official launcher does, what the Xbox app does, and what this does.

Nothing about that flow is invented here. The client, the scope and the host
are :mod:`bol.config`'s own – ``probe.py`` reads them out of BedrockOnLinux and
builds the address, so there is no second copy to drift. ``oauth20_authorize.srf``
is the sign-in counterpart of the ``oauth20_connect.srf`` the device code posts
to, the token that comes back is the same token, and it is written to the same
file by the same function, so the rest of BedrockOnLinux cannot tell which way
it was obtained.

**To download the game** is a separate link: the Microsoft Store needs a
device-bound token that an OAuth token cannot stand in for, so the Store
client opens a window of its own that Playrax cannot see inside. That one is
run by the probe and shown by :class:`StoreSignIn`.

What Playrax never has:

* the password – it is typed on Microsoft's page, in Microsoft's own form
* the page's cookies after the window closes – the profile is off-the-record,
  so signing out really is signed out and the next sign-in starts clean
* the token in any log, any command line or any window title – it is read out
  of the address, handed to the probe on its standard input, and dropped
"""

from __future__ import annotations

import logging
from urllib.parse import parse_qsl, urlsplit

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import on_gui, tr
from playrax.api.run import Cancelled
from playrax.api.ui import Card, PlayraxDialog, Spinner, button, label

from . import runtime

log = logging.getLogger(__name__)


def T(key: str, fallback: str, **kwargs) -> str:
    """This extension's own strings, falling back to English it carries itself."""
    text = tr(key, **kwargs)
    return fallback.format(**kwargs) if text == key else text


# ── is there a browser to show it in? ────────────────────────────────────────
def web_available() -> bool:
    """Whether Qt's own browser is installed, which is what draws the page.

    PySide6 ships it separately, so it is present on most installations and
    absent on a few. Where it is absent the device code still works, and that
    is what the window offers instead – a sign-in that cannot be shown must not
    become a sign-in that cannot be done.
    """
    try:
        from PySide6 import QtWebEngineWidgets           # noqa: F401 – probing for it
    except Exception:                                    # noqa: BLE001 – any failure is absence
        return False
    return True


#: The product token Qt adds to its user agent. Microsoft's sign-in refuses a
#: browser it does not recognise, and an otherwise ordinary Chromium is what
#: this is – the same engine, the same version. Saying so keeps the page from
#: turning a working sign-in into "this browser may not be secure".
_QT_TOKEN = "QtWebEngine"


def _plain_user_agent(agent: str) -> str:
    return " ".join(part for part in agent.split(" ") if not part.startswith(_QT_TOKEN))


def _status_row() -> tuple[QHBoxLayout, Spinner, QWidget]:
    """A spinner, and what it is spinning about."""
    row = QHBoxLayout()
    row.setSpacing(8)
    spinner = Spinner(16)
    row.addWidget(spinner)
    status = label("", "muted", wrap=True)
    row.addWidget(status, 1)
    return row, spinner, status


def _say(status, text: str, role: str = "muted") -> None:
    status.setProperty("role", role)
    status.style().unpolish(status)
    status.style().polish(status)
    status.setText(text)


# ── the flow ─────────────────────────────────────────────────────────────────
class WebSignIn(PlayraxDialog):
    """Microsoft's sign-in page, in a Playrax window, for the in-game account.

    The window is closable at every moment, including while the page is
    loading and while the token is being stored, and closing it leaves nothing
    running behind it. That is the whole reason this class holds a ``_closing``
    flag rather than letting callbacks land wherever they like: a sign-in that
    cannot be called off is worse than one that is merely slow.
    """

    #: Big enough for Microsoft's page, which has a minimum of its own and
    #: scrolls its own content rather than reflowing below about this.
    SIZE = (520, 680)

    def __init__(self, controller, parent=None):
        super().__init__(T("bedrock_signin_title", "Sign in to Microsoft"), parent,
                         size=self.SIZE, resizable=True,
                         subtitle=T("bedrock_signin_sub",
                                    "On Microsoft's own page. Playrax never sees your password."))
        self.ctl = controller
        self.view = None
        self.profile = None
        self._closing = False
        self._token_seen = False
        self.redirect = ""

        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)

        # While the address is being fetched, and again if anything goes wrong,
        # this is what the window holds. It is never empty.
        self.notice = QWidget()
        column = QVBoxLayout(self.notice)
        column.setContentsMargins(22, 18, 22, 18)
        column.setSpacing(12)
        row, self.spinner, self.status = _status_row()
        column.addLayout(row)
        self.card = Card()
        self.card.add(label(
            T("bedrock_signin_explain",
              "Sign in with the Microsoft account that owns Minecraft. This window closes itself "
              "when Microsoft says you are done."), "muted", wrap=True))
        column.addWidget(self.card)
        column.addStretch()
        self.body.addWidget(self.notice)

        self.retry_btn = self.add_footer_button(T("bedrock_signin_retry", "Try again"),
                                               on_click=self._start, left=True)
        self.retry_btn.hide()
        self.code_btn = self.add_footer_button(T("bedrock_signin_use_code", "Use a code instead"),
                                               on_click=self._use_code, left=True)
        self.close_btn = self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        QTimer.singleShot(0, self._start)

    # ── getting the address ──
    def _start(self) -> None:
        """Ask BedrockOnLinux for the address, with the window already up and closable."""
        self.retry_btn.hide()
        self.spinner.show()
        _say(self.status, T("bedrock_signin_opening", "Opening Microsoft's sign-in page…"))
        self.ctl.api.jobs.run_async(runtime.sign_in_page, on_done=self._open_page, until=self,
                                    on_error=lambda exc: self._trouble(str(exc)))

    # ── the page ──
    def _open_page(self, answer: dict) -> None:
        if self._closing:
            return
        self.redirect = str(answer.get("redirect") or "")
        address = str(answer.get("url") or "")
        if not address or not self.redirect:
            self._trouble(T("bedrock_signin_no_page",
                            "BedrockOnLinux did not say where Microsoft's sign-in page is."))
            return
        try:
            self._build_view()
        except Exception as exc:                         # noqa: BLE001 – shown to the user
            log.warning("the sign-in browser could not be created: %s", exc)
            self._trouble(T("bedrock_signin_no_browser",
                            "Qt's browser could not be started, so the sign-in page cannot be "
                            "shown here. Use a code instead."))
            return
        self.notice.hide()
        self.view.show()
        self.view.setUrl(QUrl(address))

    def _build_view(self) -> None:
        from PySide6.QtWebEngineCore import QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView

        # Off the record: the page's cookies live as long as this window and no
        # longer. Signing out of Minecraft has to mean the next sign-in asks
        # again, rather than silently reusing a session nothing can see.
        self.profile = QWebEngineProfile(self)
        self.profile.setHttpUserAgent(_plain_user_agent(self.profile.httpUserAgent()))
        from PySide6.QtWebEngineCore import QWebEnginePage
        self.view = QWebEngineView(self)
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.view.setMinimumSize(360, 380)
        self.view.hide()
        self.view.urlChanged.connect(self._went_to)
        self.view.loadFinished.connect(self._loaded)
        self.body.addWidget(self.view, 1)

    # ── watching where Microsoft sends it ──
    def _went_to(self, url: QUrl) -> None:
        """Every navigation. The one that matters is the way back.

        ``urlChanged`` fires as the navigation starts, which is what makes this
        the right place: the token is taken out of the address before the page
        behind it is fetched or drawn.
        """
        if self._closing or self._token_seen:
            return
        address = url.toString()
        if not self._is_the_way_back(address):
            return
        self._token_seen = True
        fields = _fields(address)
        token = fields.get("refresh_token") or ""
        if token:
            self._store(token)
            return
        problem = fields.get("error_description") or fields.get("error") or ""
        if fields.get("error") in ("access_denied", "authorization_declined"):
            # "Cancel" on Microsoft's page. Not a failure; simply not done.
            self.reject()
            return
        self._show_view(False)
        self._trouble(problem or T("bedrock_signin_no_token",
                                   "Microsoft did not return a sign-in token. Try again."))

    def _is_the_way_back(self, address: str) -> bool:
        """Whether this is the address Microsoft was told to come back to.

        Compared without the query or the fragment, and case-insensitively on
        the host, so the token riding in the fragment cannot change the answer.
        """
        here, back = urlsplit(address), urlsplit(self.redirect)
        return (here.scheme == back.scheme
                and here.netloc.lower() == back.netloc.lower()
                and here.path.rstrip("/").lower() == back.path.rstrip("/").lower())

    def _loaded(self, ok: bool) -> None:
        if self._closing or self._token_seen or ok:
            return
        self._show_view(False)
        self._trouble(T("bedrock_signin_unreachable",
                        "Microsoft's sign-in page could not be loaded. Check the network and "
                        "try again."))

    # ── keeping it ──
    def _store(self, token: str) -> None:
        self._show_view(False)
        self.spinner.show()
        _say(self.status, T("bedrock_signin_saving", "Signing in…"))
        self.code_btn.hide()

        def done(answer):
            if self._closing:
                return
            self.spinner.hide()
            who = str((answer or {}).get("gamertag") or "")
            self.status.setText(T("bedrock_signin_ok_as", "Signed in as {who}", who=who) if who
                                else T("bedrock_signin_ok", "Signed in."))
            QTimer.singleShot(700, self.accept)

        self.ctl.api.jobs.run_async(runtime.save_token, token, on_done=done, until=self,
                                    on_error=lambda exc: self._trouble(str(exc)))

    # ── when it does not work ──
    def _trouble(self, message: str) -> None:
        if self._closing:
            return
        self._show_view(False)
        self.spinner.hide()
        _say(self.status, message, "error")
        self.retry_btn.setVisible(not self._token_seen)
        self.code_btn.show()

    def _show_view(self, shown: bool) -> None:
        if self.view is not None:
            self.view.setVisible(shown)
        self.notice.setVisible(not shown)

    def _use_code(self) -> None:
        """Fall back to the device code, in this window's place."""
        self._shut_down()
        self.done(USE_CODE)

    # ── getting out ──
    def reject(self) -> None:
        self._shut_down()
        super().reject()

    def closeEvent(self, event):
        self._shut_down()
        super().closeEvent(event)

    def _shut_down(self) -> None:
        """Stop the page, and make sure no callback lands on a dead window.

        A half-loaded sign-in page holds a network connection and a render
        process; both go when the view does, and the view has to go before Qt
        takes the dialog apart or the profile outlives the pages using it.
        """
        if self._closing:
            return
        self._closing = True
        view, self.view = self.view, None
        if view is not None:
            try:
                view.stop()
                view.setPage(None)
                view.setParent(None)
                view.deleteLater()
            except RuntimeError:
                pass
        self.profile = None


#: What :class:`WebSignIn` returns when the person asks for the code instead.
USE_CODE = 2


def _fields(address: str) -> dict:
    """Everything Microsoft put in the address it came back on.

    The token is in the fragment and an error can be in either, so both are
    read – the fragment last, because it is the authoritative half of this
    flow.
    """
    parts = urlsplit(address)
    out = dict(parse_qsl(parts.query, keep_blank_values=True))
    out.update(dict(parse_qsl(parts.fragment, keep_blank_values=True)))
    return out


def safe(address: str) -> str:
    """An address with the fragment taken off, for a log line.

    The fragment is where the token is. Nothing that has one is ever written
    down whole.
    """
    parts = urlsplit(address)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


# ── the two the probe runs ───────────────────────────────────────────────────
class _ProbeSignIn(PlayraxDialog):
    """A sign-in the probe carries out while this window waits, and that ends with it."""

    #: The probe's name for it.
    asks = ""

    def __init__(self, controller, title: str, waiting: str, size: tuple[int, int], parent=None):
        super().__init__(title, parent, size=size,
                         subtitle=T("bedrock_signin_sub",
                                    "On Microsoft's own page. Playrax never sees your password."))
        self.ctl = controller
        self.asking = None
        self._over = False              # signed in, or the window was closed
        row, self.spinner, self.status = _status_row()
        self.status.setText(waiting)
        self.body.addLayout(row)
        self.card = Card()
        self.body.addWidget(self.card)
        self.body.addStretch()
        self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        QTimer.singleShot(0, self._start)

    def heard(self, kind: str, payload: dict) -> None:
        """What the probe says while it is still going on."""

    def _start(self) -> None:
        def work():
            return runtime.probe(self.asks, timeout=runtime.LOGIN_TIMEOUT, log=self.ctl.log_line,
                                 on_event=lambda *news: on_gui(self._heard, *news),
                                 started=self._begun)
        self.ctl.api.jobs.run_async(work, on_done=self._finished, on_error=self._failed, until=self)

    def _begun(self, asking) -> None:
        """On the asking thread. Closing the window can be quicker than starting the probe."""
        self.asking = asking
        if self._over:
            asking.stop()

    def _heard(self, kind: str, payload: dict) -> None:
        if not self._over:
            self.heard(kind, payload)

    def _finished(self, _result) -> None:
        self._over = True
        runtime.forget_confirmation()
        self.spinner.hide()
        _say(self.status, T("bedrock_signin_ok", "Signed in."))
        QTimer.singleShot(600, self.accept)

    def _failed(self, exc) -> None:
        if not isinstance(exc, Cancelled):
            self.spinner.hide()
            _say(self.status, str(exc), "error")

    def reject(self) -> None:
        self._stop()
        super().reject()

    def closeEvent(self, event):
        self._stop()
        super().closeEvent(event)

    def _stop(self) -> None:
        if not self._over:
            self._over = True
            if self.asking is not None:
                self.asking.stop()


class CodeSignIn(_ProbeSignIn):
    """The eight-character code, typed on another device.

    BedrockOnLinux's own way in, kept for two cases: an installation without
    Qt's browser, and a person who would rather sign in on their phone. It is
    the same account link and the same token either way.
    """

    asks = "login"

    def __init__(self, controller, parent=None):
        super().__init__(controller, T("bedrock_code_title", "Sign in with a code"),
                         T("bedrock_code_asking", "Asking Microsoft for a code…"), (520, 330), parent)
        self.card.add(label(T("bedrock_code_step1", "1. Open this page"), "muted", size=9))
        self.address = label("—", size=10)
        self.card.add(self.address)
        self.card.add(label(T("bedrock_code_step2", "2. Type this code"), "muted", size=9))
        self.code = label("—", size=22, bold=True)
        self.code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.card.add(self.code)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.open_btn = button(T("bedrock_code_open", "Open the page"), "primary",
                               icon_name="external", on_click=self._open)
        self.copy_btn = button(T("bedrock_code_copy", "Copy the code"), on_click=self._copy)
        for widget in (self.open_btn, self.copy_btn):
            widget.setEnabled(False)
            buttons.addWidget(widget)
        buttons.addStretch()
        self.card.body.addLayout(buttons)

    def heard(self, kind: str, payload: dict) -> None:
        if kind != "code":
            return
        self.status.setText(T("bedrock_code_waiting",
                              "Waiting for Microsoft. This closes itself when you are done."))
        self.address.setText(str(payload.get("url") or "https://www.microsoft.com/link"))
        self.code.setText(str(payload.get("code") or ""))
        for widget in (self.open_btn, self.copy_btn):
            widget.setEnabled(True)

    def _open(self) -> None:
        self.ctl.api.ui.open_url(self.address.text())

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.code.text())
        self.copy_btn.setText(T("bedrock_code_copied", "Copied"))


class StoreSignIn(_ProbeSignIn):
    """The second sign-in: the one the Store download needs.

    Microsoft's own window, opened by the Store client, which Playrax cannot
    see inside and does not want to. What Playrax *can* do is close it: the
    window is a process group of its own, and telling the probe to stop now
    reaches the Store client's own ``cancel_login`` rather than orphaning a
    window that nothing can shut. Leaving one behind is what used to make the
    next attempt refuse to start.
    """

    asks = "store-login"

    def __init__(self, controller, parent=None):
        super().__init__(controller, T("bedrock_store_signin_title", "Sign in to download Minecraft"),
                         T("bedrock_store_opening", "Opening Microsoft's sign-in window…"),
                         (560, 300), parent)
        self.card.add(label(
            T("bedrock_store_explain",
              "Minecraft is downloaded from the Microsoft Store, and the Store client signs in "
              "through a window of its own. Sign in there and this closes itself. Closing this "
              "closes that window too."), "muted", wrap=True))
        self.detail = label("", "faint", wrap=True, size=8.5)
        self.card.add(self.detail)

    def heard(self, kind: str, payload: dict) -> None:
        text = str(payload.get("text") or "").strip()
        if kind == "line" and text:
            self.detail.setText(text[-200:])


# ── what the page calls ──────────────────────────────────────────────────────
def sign_in(controller, parent) -> bool:
    """Link the account the game plays with. ``True`` if it is linked now.

    The page first, the code second – and the code is also one button away from
    the page, for anyone who would rather use their phone.
    """
    if web_available():
        dialog = WebSignIn(controller, parent)
        outcome = dialog.exec()
        if outcome == USE_CODE:
            return bool(CodeSignIn(controller, parent).exec())
        return bool(outcome)
    return bool(CodeSignIn(controller, parent).exec())


def store_sign_in(controller, parent) -> bool:
    """Link the account the download uses. ``True`` if it is linked now."""
    return bool(StoreSignIn(controller, parent).exec())
