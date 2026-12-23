"""Signing in to Microsoft for Minecraft: Java Edition, and choosing who an instance plays as.

Microsoft's own page in a Playrax window when Qt's browser is installed, with
the eight-character code (typed at microsoft.com/link on any device) one
button away, and the code alone where there is no browser. The password is
only ever typed into Microsoft's page; what comes back is a one-time code that
:mod:`accounts` trades for tokens off the interface thread.
"""

from __future__ import annotations

import logging
from urllib.parse import parse_qsl, urlsplit

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, PlayraxDialog, Spinner, button, label

from . import accounts as A, net, tasks
from .ui_common import T

log = logging.getLogger("playrax.ext.minecraft_java")

#: What :class:`WebSignIn` returns when the person asks for the code instead.
USE_CODE = 2
_QT_TOKEN = "QtWebEngine"


def web_available() -> bool:
    """Whether Qt's browser is installed; PySide6 ships it separately and some systems lack it."""
    try:
        from PySide6 import QtWebEngineWidgets           # noqa: F401 – probing for it
    except Exception:                                    # noqa: BLE001 – any failure is absence
        return False
    return True


class _Status(QWidget):
    """A spinner and a line of text that can turn into an error."""

    def __init__(self, text: str):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.spinner = Spinner(16)
        row.addWidget(self.spinner)
        self.text = label(text, "muted", wrap=True)
        row.addWidget(self.text, 1)

    def busy(self, text: str) -> None:
        self.spinner.show()
        self._role("muted")
        self.text.setText(text)

    def done(self, text: str) -> None:
        self.spinner.hide()
        self._role("muted")
        self.text.setText(text)

    def error(self, text: str) -> None:
        self.spinner.hide()
        self._role("error")
        self.text.setText(text)

    def _role(self, role: str) -> None:
        self.text.setProperty("role", role)
        self.text.style().unpolish(self.text)
        self.text.style().polish(self.text)


# ── Microsoft's page ─────────────────────────────────────────────────────────
class WebSignIn(PlayraxDialog):
    """Microsoft's sign-in page in a Playrax window. Closable at every moment."""

    def __init__(self, parent=None):
        super().__init__(T("mc_signin_title", "Sign in with Microsoft"), parent, size=(520, 680), resizable=True,
                         subtitle=T("mc_signin_sub", "On Microsoft's own page. Playrax never sees your password."))
        self.account: dict | None = None
        self.view = None
        self.profile = None
        self._closing = False
        self._came_back = False
        self._job = 0
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)

        self.notice = QWidget()
        column = QVBoxLayout(self.notice)
        column.setContentsMargins(22, 18, 22, 18)
        column.setSpacing(12)
        self.status = _Status(T("mc_signin_opening", "Opening Microsoft's sign-in page…"))
        column.addWidget(self.status)
        column.addWidget(label(T("mc_signin_explain", "Sign in with the Microsoft account that owns Minecraft: "
                                 "Java Edition. This window closes itself when you are done."), "muted", wrap=True))
        column.addStretch()
        self.body.addWidget(self.notice)

        self.retry_btn = self.add_footer_button(T("mc_signin_retry", "Try again"), on_click=self._open, left=True)
        self.retry_btn.hide()
        self.code_btn = self.add_footer_button(T("mc_signin_use_code", "Use a code instead"),
                                               on_click=self._use_code, left=True)
        self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        QTimer.singleShot(0, self._open)

    def _open(self) -> None:
        self.retry_btn.hide()
        self._came_back = False
        try:
            if self.view is None:
                self._build_view()
        except Exception as exc:                         # noqa: BLE001 – shown to the user
            log.warning("the sign-in browser could not be created: %s", exc)
            self._trouble(T("mc_signin_no_browser", "Qt's browser could not be started here. Use a code instead."),
                          retry=False)
            return
        self.notice.hide()
        self.view.show()
        self.view.setUrl(QUrl(A.sign_in_url()))

    def _build_view(self) -> None:
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView
        # Off the record: no cookies outlive this window, so "sign in" always asks.
        self.profile = QWebEngineProfile(self)
        agent = self.profile.httpUserAgent()
        self.profile.setHttpUserAgent(" ".join(p for p in agent.split(" ") if not p.startswith(_QT_TOKEN)))
        self.view = QWebEngineView(self)
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.view.setMinimumSize(360, 380)
        self.view.hide()
        self.view.urlChanged.connect(self._went_to)
        self.view.loadFinished.connect(self._loaded)
        self.body.addWidget(self.view, 1)

    def _went_to(self, url: QUrl) -> None:
        if self._closing or self._came_back:
            return
        here, back = urlsplit(url.toString()), urlsplit(A.REDIRECT_URL)
        if (here.netloc.lower(), here.path.rstrip("/").lower()) != (back.netloc.lower(), back.path.lower()):
            return
        self._came_back = True
        fields = dict(parse_qsl(here.query))
        fields.update(dict(parse_qsl(here.fragment)))
        if self.view is not None:
            self.view.stop()
            self.view.hide()
        self.notice.show()
        if fields.get("code"):
            self._redeem(fields["code"])
        elif fields.get("error") in ("access_denied", "authorization_declined"):
            self.reject()
        else:
            self._trouble(fields.get("error_description") or T("mc_signin_no_code",
                                                                "Microsoft did not finish the sign-in."))

    def _loaded(self, ok: bool) -> None:
        if not ok and not (self._closing or self._came_back):
            self.view.hide()
            self.notice.show()
            self._trouble(T("mc_signin_unreachable", "Microsoft's sign-in page could not be loaded. Check the "
                            "network and try again."))

    def _redeem(self, code: str) -> None:
        self.status.busy(T("mc_signin_finishing", "Signing in to Xbox Live and Minecraft…"))
        self.code_btn.hide()
        self._job = tasks.run(self, A.redeem_code, code, on_done=self._signed_in, on_error=self._failed)

    def _signed_in(self, account: dict) -> None:
        if self._closing:
            return
        self.account = A.public(account)
        self.status.done(T("mc_signin_ok_as", "Signed in as {name}", name=account.get("name", "")))
        QTimer.singleShot(700, self.accept)

    def _failed(self, exc) -> None:
        if not self._closing:
            self._trouble(str(exc))

    def _trouble(self, message: str, *, retry: bool = True) -> None:
        self.status.error(message)
        self.retry_btn.setVisible(retry)
        self.code_btn.show()

    def _use_code(self) -> None:
        self._shut_down()
        self.done(USE_CODE)

    def reject(self) -> None:
        self._shut_down()
        super().reject()

    def closeEvent(self, event):
        self._shut_down()
        super().closeEvent(event)

    def _shut_down(self) -> None:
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


# ── the code ─────────────────────────────────────────────────────────────────
class CodeSignIn(PlayraxDialog):
    """Eight characters typed at microsoft.com/link, on this computer or a phone."""

    def __init__(self, parent=None):
        super().__init__(T("mc_code_title", "Sign in with a code"), parent, size=(520, 330),
                         subtitle=T("mc_signin_sub", "On Microsoft's own page. Playrax never sees your password."))
        self.account: dict | None = None
        self._job = 0
        self.status = _Status(T("mc_code_asking", "Asking Microsoft for a code…"))
        self.body.addWidget(self.status)
        card = Card()
        card.add(label(T("mc_code_step1", "1. Open this page"), "muted", size=9))
        self.address = label("—", size=10)
        card.add(self.address)
        card.add(label(T("mc_code_step2", "2. Type this code"), "muted", size=9))
        self.code = label("—", size=22, bold=True)
        self.code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.add(self.code)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.open_btn = button(T("mc_code_open", "Open the page"), "primary", icon_name="external",
                               on_click=lambda: _open_url(self.address.text()))
        self.copy_btn = button(T("mc_code_copy", "Copy the code"), on_click=self._copy)
        for widget in (self.open_btn, self.copy_btn):
            widget.setEnabled(False)
            row.addWidget(widget)
        row.addStretch()
        card.body.addLayout(row)
        self.body.addWidget(card)
        self.body.addStretch()
        self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        QTimer.singleShot(0, self._start)

    def _start(self) -> None:
        tasks.run(self, A.device_code, on_done=self._got_code, on_error=lambda exc: self.status.error(str(exc)))

    def _got_code(self, device: dict) -> None:
        self.address.setText(str(device.get("verification_uri") or "https://www.microsoft.com/link"))
        self.code.setText(str(device.get("user_code") or ""))
        for widget in (self.open_btn, self.copy_btn):
            widget.setEnabled(True)
        self.status.busy(T("mc_code_waiting", "Waiting for Microsoft. This closes itself when you are done."))
        self._job = tasks.run(self, A.wait_for_device, device, progress=True, heavy=True,
                              on_done=self._signed_in, on_error=self._failed)

    def _signed_in(self, account: dict) -> None:
        self.account = A.public(account)
        self.status.done(T("mc_signin_ok_as", "Signed in as {name}", name=account.get("name", "")))
        QTimer.singleShot(700, self.accept)

    def _failed(self, exc) -> None:
        if not isinstance(exc, net.Cancelled):
            self.status.error(str(exc))

    def _copy(self) -> None:
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.code.text())
        self.copy_btn.setText(T("mc_code_copied", "Copied"))

    def reject(self) -> None:
        tasks.cancel(self._job)
        super().reject()

    def closeEvent(self, event):
        tasks.cancel(self._job)
        super().closeEvent(event)


def _open_url(url: str) -> None:
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl(url))


def sign_in(parent) -> dict | None:
    """Add a Microsoft account. Returns ``{id, name}`` when one was signed in."""
    if web_available():
        dialog = WebSignIn(parent)
        outcome = dialog.exec()
        account = dialog.account
        dialog.deleteLater()
        if outcome != USE_CODE:
            return account if outcome else None
    dialog = CodeSignIn(parent)
    account = dialog.account if dialog.exec() else None
    dialog.deleteLater()
    return account


# ── choosing ─────────────────────────────────────────────────────────────────
class AccountPicker(QWidget):
    """"Play as": offline or one of the signed-in accounts, with adding and signing out beside it.

    ``with_default`` makes the first entry "the default" – what an instance
    picks to follow Settings → Minecraft. ``on_change(value)`` gets ``None``
    for the default, :data:`accounts.OFFLINE` or an account id.
    """

    def __init__(self, ctl, value: str | None, on_change, *, with_default: bool = False, offline_name=None,
                 parent=None):
        """``offline_name()``: the name this picker plays offline as, for the Skins window."""
        super().__init__(parent)
        self.ctl = ctl
        self.on_change = on_change
        self.with_default = with_default
        self.offline_name = offline_name or (lambda: str(ctl.settings.get("username") or "Player"))
        # The buttons go under the choice: beside it they needed more room than
        # a page of settings has, and pushed its edge out of sight.
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.combo = QComboBox()
        self.combo.setMinimumWidth(240)
        column.addWidget(self.combo)
        row = QHBoxLayout()
        row.setSpacing(6)
        column.addLayout(row)
        self.add_btn = button(T("mc_account_add", "Add Microsoft account…"), icon_name="plus", on_click=self._add)
        row.addWidget(self.add_btn)
        self.out_btn = button(T("mc_account_sign_out", "Sign out"), on_click=self._sign_out)
        row.addWidget(self.out_btn)
        self.skins_btn = button(T("mc_skins", "Skins…"), on_click=self._skins)
        row.addWidget(self.skins_btn)
        row.addStretch()
        self._fill(value)
        self.combo.currentIndexChanged.connect(self._picked)
        ctl.accounts_changed.connect(self._refill)

    def _fill(self, value: str | None) -> None:
        self.combo.blockSignals(True)
        self.combo.clear()
        if self.with_default:
            default = A.choice({}, self.ctl.settings)
            who = (A.get(default) or {}).get("name") if default != A.OFFLINE else None
            self.combo.addItem(T("mc_account_default", "Default ({who})",
                                 who=who or T("mc_account_offline_short", "offline")), None)
        self.combo.addItem(T("mc_account_offline", "Offline (player name below)"), A.OFFLINE)
        for account in A.accounts():
            self.combo.addItem(T("mc_account_ms", "{name} · Microsoft", name=account.get("name", "?")), account["id"])
        index = self.combo.findData(value)
        if index < 0:
            index = 0
        self.combo.setCurrentIndex(index)
        self.combo.blockSignals(False)
        self._buttons()

    def _refill(self) -> None:
        try:
            self._fill(self.combo.currentData())
        except RuntimeError:                       # the page is gone
            pass

    def _buttons(self) -> None:
        value = self.combo.currentData()
        self.out_btn.setVisible(bool(value) and value != A.OFFLINE)

    def _picked(self, _index: int) -> None:
        self._buttons()
        self.on_change(self.combo.currentData())

    def _skins(self) -> None:
        from .ui_skins import open_skins
        value = self.combo.currentData()
        if not value:
            value = A.choice({}, self.ctl.settings)
        open_skins(self.ctl, self.window(), self.offline_name() if value == A.OFFLINE else value)

    def _add(self) -> None:
        account = sign_in(self.window())
        if account is None:
            return
        self.ctl.account_added(account["id"])
        self._fill(account["id"])
        self.on_change(account["id"])

    def _sign_out(self) -> None:
        from playrax.api.ui import confirm
        value = self.combo.currentData()
        account = A.get(value) if value else None
        if account is None:
            return
        if not confirm(self, T("mc_account_sign_out", "Sign out"),
                       T("mc_account_sign_out_text", "Sign {name} out of Playrax? Instances that play as this "
                         "account will play offline until you sign in again.", name=account.get("name", ""))):
            return
        self.ctl.account_removed(value)
        self._fill(A.OFFLINE if not self.with_default else None)
        self.on_change(self.combo.currentData())
