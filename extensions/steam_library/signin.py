"""Signing in to Steam: a code to scan with Steam's own app, or a password typed into a terminal."""

from __future__ import annotations

import json
import subprocess
import threading

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QWidget

from playrax.api import tr
from playrax.api.run import terminal_command
from playrax.api.ui import PlayraxDialog, Spinner, label

from . import qr

DEVICE = "Playrax"


class Code(QWidget):
    """The code, always dark on white: a phone does not read it the other way round."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list = []
        self.setFixedSize(260, 260)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def show_code(self, text: str) -> None:
        self._rows = qr.encode(text) if text else []
        self.update()

    def paintEvent(self, _event):                          # noqa: N802 – Qt
        if not self._rows:
            return
        p = QPainter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("white"))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        cell = self.width() // (len(self._rows) + 6)
        edge = (self.width() - cell * len(self._rows)) // 2
        p.setBrush(QColor("black"))
        for r, row in enumerate(self._rows):
            for c, dark in enumerate(row):
                if dark:
                    p.drawRect(edge + c * cell, edge + r * cell, cell, cell)


class SteamSignIn(PlayraxDialog):
    """``account`` is who signed in, once somebody has."""

    _heard = Signal(dict)

    def __init__(self, store, parent=None):
        super().__init__(tr("store_signin_title", store="Steam"), parent, size=(480, 560),
                         subtitle=tr("store_signin_sub"))
        self.store = store
        self.account = ""
        self._process: subprocess.Popen | None = None
        self._closing = False
        self._watch = QTimer(self)
        self._watch.setInterval(2500)
        self._watch.timeout.connect(self._look)
        self._looking = False
        self.text = label("", "muted", wrap=True)
        self.text.setMinimumHeight(64)                     # what is said is up to three lines, and the code does not jump
        self.text.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.body.addWidget(self.text)
        row = QHBoxLayout()
        row.addStretch()
        self.code = Code()
        row.addWidget(self.code)
        row.addStretch()
        self.body.addLayout(row)
        self.spinner = Spinner(18)
        self.body.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        self.body.addStretch()
        self.again = self.add_footer_button(tr("store_try_again"), on_click=self.start, left=True)
        self.password = self.add_footer_button(tr("steamlib_password"), on_click=self._by_password, left=True)
        self.add_footer_button(tr("dlg_close"), on_click=self.reject)
        self._heard.connect(self._hear)
        QTimer.singleShot(0, self.start)

    # ── the code ─────────────────────────────────────────────────────────
    def start(self) -> None:
        self._stop_asking()
        self._watch.stop()
        self.again.hide()
        self.password.show()
        self.code.hide()
        self.spinner.show()
        self._say(tr("steamlib_asking"))
        self.store.api.jobs.run_async(self.store.ensure_tools, on_done=lambda _n: self._ask(), until=self,
                                      on_error=lambda exc: self._trouble(str(exc)))

    def _ask(self) -> None:
        if self._closing:
            return
        cmd = self.store.command("login", "--qr", "--json", "--device-name", DEVICE)
        try:
            self._process = process = subprocess.Popen(
                cmd, env=self.store.environment(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", start_new_session=True)
        except OSError as exc:
            self._trouble(str(exc))
            return

        def listen() -> None:
            for line in process.stdout:
                try:
                    found = json.loads(line)
                except ValueError:
                    continue
                if isinstance(found, dict) and process is self._process:
                    self._tell(found)
            process.wait()
            if process is self._process:
                self._tell({"event": "ended"})
        threading.Thread(target=listen, name="steam-sign-in", daemon=True).start()

    def _tell(self, found: dict) -> None:
        try:
            self._heard.emit(found)
        except RuntimeError:                               # the window has gone in the meantime
            pass

    def _hear(self, found: dict) -> None:
        if self._closing:
            return
        event = found.get("event")
        if event == "qr_challenge":                        # Steam changes it now and then; the newest is the one that counts
            self.code.show_code(str(found.get("url") or ""))
            self.code.show()
            self.spinner.hide()
            self._say(tr("steamlib_scan"))
        elif event == "qr_scanned":
            self.code.hide()
            self.spinner.show()
            self._say(tr("steamlib_scanned"))
        elif event == "result" or "logged_in" in found:
            self._process = None
            if found.get("ok") or found.get("logged_in"):
                self._signed_in()
            else:
                kind = {"login_expired": "steamlib_expired", "timeout": "steamlib_expired", "login_denied": "steamlib_denied",
                        "offline": "steamlib_offline", "network_timeout": "steamlib_offline"}.get(str(found.get("type")))
                self._trouble(tr(kind) if kind else str(found.get("error") or tr("store_signin_failed")))
        elif event == "ended" and self._process is not None:   # without having said how it went
            self._process = None
            self._trouble(tr("store_signin_failed"))

    def _signed_in(self) -> None:
        self.code.hide()
        self.spinner.show()
        self._say(tr("store_signing_in"))

        def done(name) -> None:
            if not self._closing:
                self.account = str(name or "Steam")
                self.accept()
        self.store.api.jobs.run_async(self.store.account_name, on_done=done, until=self,
                                      on_error=lambda exc: self._trouble(str(exc)))

    # ── a password ───────────────────────────────────────────────────────
    def _by_password(self) -> None:
        """Typed into a terminal, straight to Aurelia. Nothing of it comes by here."""
        cmd = terminal_command(["env", *(f"{k}={v}" for k, v in self.store.variables().items()),
                                *self.store.command("login", "--device-name", DEVICE)], "Steam", hold=False)
        if cmd is None:
            self._trouble(tr("steamlib_no_terminal"))
            return
        self._stop_asking()
        self.code.hide()
        self.password.hide()
        self.again.show()
        self.spinner.show()
        self._say(tr("steamlib_password_text"))
        self.store.api.process.run_detached(cmd)
        self._watch.start()

    def _look(self) -> None:
        if self._looking:
            return
        self._looking = True

        def done(found) -> None:
            self._looking = False
            if found and not self._closing and self._watch.isActive():
                self._watch.stop()
                self._signed_in()

        def failed(_exc) -> None:
            self._looking = False
        self.store.api.jobs.run_async(self.store.signed_in, on_done=done, on_error=failed, until=self)

    # ── what is said ─────────────────────────────────────────────────────
    def _say(self, text: str, role: str = "muted") -> None:
        self.text.setProperty("role", role)
        self.text.style().unpolish(self.text)
        self.text.style().polish(self.text)
        self.text.setText(text)

    def _trouble(self, text: str) -> None:
        if self._closing:
            return
        self.code.hide()
        self.spinner.hide()
        self._say(text, "error")
        self.again.show()

    # ── getting out ──────────────────────────────────────────────────────
    def _stop_asking(self) -> None:
        """Call the sign-in off properly, so that Steam forgets about it too."""
        process, self._process = self._process, None
        if process is None or process.poll() is not None:
            return
        try:
            process.stdin.write("cancel\n")
            process.stdin.flush()
        except (OSError, ValueError):
            pass

        def end() -> None:
            try:
                process.wait(3)
            except subprocess.TimeoutExpired:
                process.kill()
        threading.Thread(target=end, daemon=True).start()

    def done(self, result: int) -> None:                   # noqa: A003 – Qt
        self._closing = True
        self._watch.stop()
        self._stop_asking()
        super().done(result)
