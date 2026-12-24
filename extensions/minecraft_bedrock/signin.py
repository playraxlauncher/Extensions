"""Signing in to Microsoft for Minecraft Bedrock.

BedrockOnLinux opens Microsoft's own sign-in page in a window of its own: what
the game and the download need is bound to this computer as a device of the
Microsoft Store, and only its Store client can ask for that. Playrax cannot see
inside that window and does not want to. It says what is going on, puts the
window away when it is closed here, and closes itself when it is done.

One sign-in is enough for both. The download can be given another account
afterwards, or its own when the first one did not reach it, which is what
:class:`StoreSignIn` is for.

There used to be two more ways, a page in a window of Playrax's and a code to
type on another device. BedrockOnLinux 3 has done away with the kind of sign-in
those were for: the page came back without anything to sign in with, and the
code never came.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QWidget

from playrax.api import on_gui, tr
from playrax.api.run import Cancelled
from playrax.api.ui import Card, PlayraxDialog, Spinner, label

from . import runtime

log = logging.getLogger(__name__)


def T(key: str, fallback: str, **kwargs) -> str:
    """This extension's own strings, falling back to English it carries itself."""
    text = tr(key, **kwargs)
    return fallback.format(**kwargs) if text == key else text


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


class SignIn(PlayraxDialog):
    """Waits beside Microsoft's window, and ends with it."""

    #: The probe's name for it.
    asks = "login"

    def __init__(self, controller, parent=None):
        super().__init__(T("bedrock_signin_title", "Sign in to Microsoft"), parent, resizable=False,
                         subtitle=T("bedrock_signin_sub", "On Microsoft's own page. Playrax never sees your password."))
        self.setFixedWidth(520)
        self.ctl = controller
        self.asking = None
        self._over = False              # signed in, or the window was closed
        row, self.spinner, self.status = _status_row()
        self.body.addLayout(row)
        self.card = Card()
        self.card.add(label(self.explanation(), "muted", wrap=True))
        self.body.addWidget(self.card)
        self.retry = self.add_footer_button(T("bedrock_signin_retry", "Try again"), "primary", on_click=self.start, left=True)
        self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        self.adjustSize()
        QTimer.singleShot(0, self.start)

    def explanation(self) -> str:
        return T("bedrock_signin_explain",
                 "Microsoft's sign-in page opens in a window of its own. Sign in there with the account that owns Minecraft. "
                 "It is used for downloading the game and for playing online. This closes itself when you are done, and "
                 "closing this closes that window too.")

    # ── the asking ──
    def start(self) -> None:
        self.retry.hide()
        self.spinner.show()
        _say(self.status, T("bedrock_signin_opening", "Opening Microsoft's sign-in window…"))

        def work():
            return runtime.probe(self.asks, timeout=runtime.LOGIN_TIMEOUT, log=self.ctl.log_line,
                                 on_event=lambda *news: on_gui(self._heard, *news), started=self._begun)
        self.ctl.api.jobs.run_async(work, on_done=self._finished, on_error=self._failed, until=self)

    def _begun(self, asking) -> None:
        """On the asking thread. Closing the window can be quicker than starting the probe."""
        self.asking = asking
        if self._over:
            asking.stop()

    def _heard(self, kind: str, payload: dict) -> None:
        if self._over:
            return
        if kind == "progress":
            text = str(payload.get("text") or "").strip()
            if text:
                _say(self.status, text)
        elif kind == "window":
            _say(self.status, T("bedrock_signin_window", "Microsoft's window is on its way…"))
        elif kind == "page":
            _say(self.status, T("bedrock_signin_page", "Sign in in Microsoft's window. It may be behind this one."))

    def _finished(self, _result) -> None:
        self._over = True
        runtime.forget_confirmation()
        self.spinner.hide()
        _say(self.status, T("bedrock_signin_ok", "Signed in."))
        QTimer.singleShot(600, self.accept)

    def _failed(self, exc) -> None:
        if self._over or isinstance(exc, Cancelled):
            return
        self.asking = None
        self.spinner.hide()
        self.retry.show()
        _say(self.status, str(exc), "error")
        self.adjustSize()

    # ── getting out ──
    def reject(self) -> None:
        self._stop()
        super().reject()

    def closeEvent(self, event):                                 # noqa: N802 – Qt
        self._stop()
        super().closeEvent(event)

    def _stop(self) -> None:
        if not self._over:
            self._over = True
            if self.asking is not None:
                self.asking.stop()


class StoreSignIn(SignIn):
    """The download's own, where it is not the account the game is played with."""

    asks = "store-login"

    def explanation(self) -> str:
        return T("bedrock_store_explain",
                 "Microsoft's sign-in page opens in a window of its own. Sign in there with the account that owns Minecraft: "
                 "the game is downloaded from the Microsoft Store with it. This closes itself when you are done, and closing "
                 "this closes that window too.")


# ── what the page calls ──────────────────────────────────────────────────────
def sign_in(controller, parent) -> bool:
    """Link the account the game is played with, and downloaded with as well. ``True`` if it is linked now."""
    return bool(SignIn(controller, parent).exec())


def store_sign_in(controller, parent) -> bool:
    """Link the account the download uses. ``True`` if it is linked now."""
    return bool(StoreSignIn(controller, parent).exec())


__all__ = ["SignIn", "StoreSignIn", "sign_in", "store_sign_in"]
