"""Signing in to Steam: a code to scan with Steam's own app, or the name and the password.

Both are Aurelia's doing. For the code to scan it is asked for events as it
goes. For a password it is asked the way somebody at a terminal would be: that
is the only way in which a Steam Guard code belongs to the very sign-in that
asked for it, and in which the phone can say yes to the same one meanwhile.
Asked for events it signs in a second time with the code, for which Steam
sends another mail with another code.

A password is handed to it in its environment, for as long as it takes to sign
in, and is not kept anywhere.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, PlayraxDialog, Segmented, Spinner, button, field, label

from . import qr

DEVICE = "Playrax"
#: After how long it is said that Steam is only slow, in milliseconds, and when somebody is told to look at their phone though nothing was asked.
SLOW, QUIET = 12_000, 15_000
#: How many wrong codes are tried in a row. Steam shuts out whoever tries too many.
TRIES = 3
#: What Aurelia writes when it wants a code.
ASKS = re.compile(r"\b(device code|email): ")
#: What went wrong, by the kind Aurelia says it is, and by what Steam calls it where it only passes that on.
TROUBLE = {"login_expired": "steamlib_expired", "timeout": "steamlib_expired", "login_denied": "steamlib_denied", "offline": "steamlib_offline",
           "network_timeout": "steamlib_offline", "rate_limited": "steamlib_too_often"}
IN_WORDS = (("invalidpassword", "steamlib_wrong_password"), ("invalid password", "steamlib_wrong_password"), ("invalid credentials", "steamlib_wrong_password"),
            ("ratelimit", "steamlib_too_often"), ("rate limit", "steamlib_too_often"), ("twofactorcodemismatch", "steamlib_wrong_code"),
            ("invalidloginauthcode", "steamlib_wrong_code"), ("invalid guard", "steamlib_wrong_code"), ("timed out", "steamlib_expired"))


class Code(QWidget):
    """The code, always dark on white: a phone does not read it the other way round."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list = []
        self.setFixedSize(236, 236)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(tr("steamlib_code"))

    @property
    def shown(self) -> bool:
        return bool(self._rows)

    def show_code(self, text: str) -> None:
        self._rows = qr.encode(text) if text else []
        self.update()

    def paintEvent(self, _event):                          # noqa: N802 – Qt
        p = QPainter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Its place stays marked while there is none, so that nothing jumps when it comes.
        p.setBrush(QColor("white") if self._rows else QColor(128, 128, 128, 28))
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self._draw(p, 0, 0, self.width())
        p.end()

    def _draw(self, p: QPainter, x: int, y: int, side: int) -> None:
        if not self._rows:
            return
        cell = side // (len(self._rows) + 6)
        edge = (side - cell * len(self._rows)) // 2
        p.setBrush(QColor("black"))
        for r, row in enumerate(self._rows):
            for c, dark in enumerate(row):
                if dark:
                    p.drawRect(x + edge + c * cell, y + edge + r * cell, cell, cell)

    def picture_on_console(self) -> QPixmap | None:
        """The same for the big screen, in the shape its pictures have there."""
        if not self._rows:
            return None
        pix = QPixmap(1152, 720)
        pix.fill(QColor("white"))
        p = QPainter(pix)
        p.setPen(Qt.PenStyle.NoPen)
        self._draw(p, (1152 - 700) // 2, 10, 700)
        p.end()
        return pix


class Talk:
    """One sign-in Aurelia is busy with: what it says comes to ``hear``, on a thread of its own."""

    def __init__(self, cmd: list[str], env: dict, hear):
        self.process = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="replace", start_new_session=True)
        threading.Thread(target=self._listen, args=(hear,), name="steam-sign-in", daemon=True).start()

    def _listen(self, hear) -> None:
        for line in self.process.stdout:                   # its log comes the same way, and is not for anybody
            try:
                found = json.loads(line)
            except ValueError:
                continue
            if isinstance(found, dict):
                hear(self, found)
        self.process.wait()
        hear(self, {"event": "ended"})

    def say(self, line: str) -> None:
        try:
            self.process.stdin.write(line + "\n")
            self.process.stdin.flush()
        except (OSError, ValueError):
            pass

    def call_off(self) -> None:
        """Properly, so that Steam forgets about it too."""
        if self.process.poll() is not None:
            return
        self.say("cancel")

        def end() -> None:
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                self.process.wait(3)
            except subprocess.TimeoutExpired:
                self.process.kill()
        threading.Thread(target=end, daemon=True).start()


class Spoken(Talk):
    """One that is talked to in words, as in a terminal: it writes "device code: " and waits, without ending the line."""

    def _listen(self, hear) -> None:
        said, fd = "", self.process.stdout.fileno()
        while part := os.read(fd, 4096):
            said += part.decode("utf-8", "replace")
            while (found := ASKS.search(said)) is not None:
                said = said[found.end():]
                hear(self, {"event": "asks", "type": "email" if found[1] == "email" else "device"})
        if self.process.wait() == 0:
            hear(self, {"event": "result", "ok": True})
        else:
            lines = [line for line in said.splitlines() if line.strip()]
            hear(self, {"event": "result", "error": next((line for line in reversed(lines) if line.startswith("Error")), lines[-1] if lines else "")})

    def call_off(self) -> None:
        """It has no word for that here: anything it is told is a code."""
        if self.process.poll() is not None:
            return
        self.process.terminate()

        def end() -> None:
            try:
                self.process.wait(3)
            except subprocess.TimeoutExpired:
                self.process.kill()
        threading.Thread(target=end, daemon=True).start()


class SteamSignIn(PlayraxDialog):
    """``account`` is who signed in, once somebody has."""

    INSIDE = STAYS = True                                  # over Playrax's window, and a press beside it does not end it
    _heard = Signal(object, dict)

    def __init__(self, store, parent=None):
        super().__init__(tr("store_signin_title", store="Steam"), parent, size=(640, 600), subtitle=tr("steamlib_signin_sub"))
        self.store = store
        self.account = ""
        self._talk: Talk | None = None
        self._closing = False
        self._wants_code = False                           # Aurelia is waiting to be told a Steam Guard code
        self._sent = False                                 # and has been told one
        self._wrong = 0                                    # so many were not accepted
        self._secret = ("", "")
        self._slow = QTimer(self)                          # nothing has come for a while
        self._slow.setSingleShot(True)
        self._slow.timeout.connect(self._is_slow)
        self.body.setSpacing(16)
        self.ways = Segmented([("phone", tr("steamlib_with_phone")), ("password", tr("steamlib_with_password"))])
        self.ways.set_value("phone")
        self.ways.changed.connect(self._way)
        self.body.addWidget(field(tr("steamlib_how"), self.ways))
        self.pages = QStackedWidget()
        self.body.addWidget(self.pages, 1)
        self.pages.addWidget(self._phone_page())
        self.pages.addWidget(self._password_page())
        self.pages.addWidget(self._guard_page())

        line = QHBoxLayout()
        line.setSpacing(8)
        self.spinner = Spinner(16)
        line.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignTop)
        self.text = label("", "muted", wrap=True)
        self.text.setMinimumHeight(38)                     # two lines, and nothing over it moves
        self.text.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        line.addWidget(self.text, 1)
        self.body.addLayout(line)
        self.again = self.add_footer_button(tr("steamlib_new_code"), "primary", on_click=self.start)
        self.again.hide()
        self.add_footer_button(tr("dlg_cancel"), on_click=self.reject, left=True)
        self._heard.connect(self._hear)
        QTimer.singleShot(0, self.start)

    # ── what it looks like ───────────────────────────────────────────────
    def _phone_page(self) -> QWidget:
        page = QWidget()
        line = QHBoxLayout(page)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(26)
        self.code = Code()
        line.addWidget(self.code, 0, Qt.AlignmentFlag.AlignTop)
        steps = QVBoxLayout()
        steps.setSpacing(14)
        for number, words in enumerate(("steamlib_step_app", "steamlib_step_guard", "steamlib_step_scan", "steamlib_step_confirm"), 1):
            one = QHBoxLayout()
            one.setSpacing(12)
            count = label(str(number), "muted", size=12, bold=True)
            count.on_console = list                        # a line of its own there, and nothing
            one.addWidget(count, 0, Qt.AlignmentFlag.AlignTop)
            one.addWidget(label(tr(words), wrap=True), 1)
            steps.addLayout(one)
        steps.addWidget(self._answers())
        steps.addStretch()
        line.addLayout(steps, 1)
        return page

    @staticmethod
    def _answers() -> QWidget:
        """What to answer where the phone wants to know more. Aurelia signs in as Steam's own program does, and not as a website."""
        box = Card(padding=12, spacing=3)
        box.add(label(tr("steamlib_asks"), bold=True, size=9.5))
        for words in ("steamlib_asks_what", "steamlib_asks_device", "steamlib_asks_where"):
            box.add(label(tr(words), "muted", wrap=True, size=9.2))
        return box

    def _password_page(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        self.name = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.name.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self.sign_in)
        column.addWidget(field(tr("steamlib_name"), self.name, tr("steamlib_name_hint")))
        column.addWidget(field(tr("steamlib_password"), self.password, tr("steamlib_password_hint")))
        self.go = button(tr("store_signin"), "primary", on_click=self.sign_in)
        column.addWidget(self.go, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch()
        return page

    def _guard_page(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        self.guard_text = label("", wrap=True)
        column.addWidget(self.guard_text)
        self.guard = QLineEdit()
        self.guard.setMaxLength(8)
        self.guard.setMaximumWidth(200)
        self.guard.returnPressed.connect(self._send_code)
        self.guard.textEdited.connect(lambda words: self.guard.setText(words.upper()))           # Steam tells large letters from small ones
        self.guard_field = field(tr("steamlib_guard"), self.guard)
        column.addWidget(self.guard_field)
        self.guard_go = button(tr("store_signin"), "primary", on_click=self._send_code)
        column.addWidget(self.guard_go, 0, Qt.AlignmentFlag.AlignLeft)
        self.guard_answers = self._answers()
        column.addWidget(self.guard_answers)
        column.addStretch()
        return page

    def _way(self, way: str) -> None:
        if way == "phone":
            self.start()
            return
        self._stop()
        self._slow.stop()
        self.again.hide()
        self.spinner.hide()
        self._say(tr("steamlib_password_safe"))
        self.pages.setCurrentIndex(1)
        (self.password if self.name.text() else self.name).setFocus()

    # ── with a phone ─────────────────────────────────────────────────────
    def start(self) -> None:
        self._stop()
        self.ways.set_value("phone")
        self.pages.setCurrentIndex(0)
        self.again.hide()
        self.code.show_code("")
        self._wait(tr("steamlib_asking"))
        self._begin(["--qr", "--json"])

    # ── with a password ──────────────────────────────────────────────────
    def sign_in(self) -> None:
        name, password = self.name.text().strip(), self.password.text()
        if not name or not password:
            self._say(tr("steamlib_both"), "error")
            (self.password if name else self.name).setFocus()
            return
        self._secret, self._wrong = (name, password), 0
        self._with_password()

    def _with_password(self) -> None:
        self._stop()
        self._wants_code = self._sent = False
        name, password = self._secret
        self._busy(True)
        self._wait(tr("store_signing_in"))
        self._begin(["--username", name, "--code"], password)

    def _busy(self, on: bool) -> None:
        for part in (self.go, self.name, self.password, self.guard, self.guard_go):
            part.setEnabled(not on)

    def _ask_on_phone(self) -> None:
        """Nothing was asked for, and Steam waits all the same: then it is the phone it waits for."""
        self.guard_text.setText(tr("steamlib_on_phone"))
        self.guard_field.hide()
        self.guard_go.hide()
        self.guard_answers.show()
        self.pages.setCurrentIndex(2)
        self._wait(tr("steamlib_waiting_phone"))

    def _ask_code(self, kind: str) -> None:
        self.guard_text.setText(tr("steamlib_code_mail" if kind == "email" else "steamlib_code_app"))
        self.guard_field.show()
        self.guard_go.show()
        self.guard_answers.setVisible(kind != "email")
        self.pages.setCurrentIndex(2)
        self._busy(False)
        self._slow.stop()
        self.spinner.hide()
        if self._wrong:
            self._say(tr("steamlib_wrong_mail" if kind == "email" else "steamlib_wrong_code"), "error")
        else:
            self._say("" if kind == "email" else tr("steamlib_either"))
        self.guard.clear()
        self.guard.setFocus()

    def _send_code(self) -> None:
        code = re.sub(r"[^A-Z0-9]", "", self.guard.text().upper())
        if not code or not self._wants_code or self._talk is None:
            return
        self._wants_code, self._sent = False, True
        self._busy(True)
        self._wait(tr("steamlib_checking"))
        self._talk.say(code)

    # ── Aurelia ──────────────────────────────────────────────────────────
    def _begin(self, args: list[str], password: str = "") -> None:
        """Start a sign-in. By itself, and not through Aurelia's background program, which does not see what is only told here."""
        env = {"AURELIA_NO_DAEMON": "1", **({"AURELIA_PASSWORD": password} if password else {})}

        def ready(_nothing) -> None:
            if self._closing or self._talk is not None:
                return
            cmd = self.store.command("login", *args, "--device-name", DEVICE)
            if self.ways.value() == "phone":
                self._wait(tr("steamlib_asking"))
            try:
                self._talk = (Spoken if "--code" in args else Talk)(cmd, {**os.environ, **self.store.variables(), **env}, self._tell)
            except OSError as exc:
                self._trouble(str(exc))
        if not all(self.store.box.ready(tool) for tool in self.store.tools):
            self._wait(tr("steamlib_tools"))
        self.store.api.jobs.run_async(self.store.ensure_tools, on_done=ready, until=self, on_error=lambda exc: self._trouble(str(exc)))

    def _tell(self, talk: Talk, found: dict) -> None:
        try:
            self._heard.emit(talk, found)
        except RuntimeError:                               # the window has gone in the meantime
            pass

    def _hear(self, talk: Talk, found: dict) -> None:
        if self._closing or talk is not self._talk:
            return
        event = found.get("event")
        if event == "qr_challenge":                        # Steam changes it now and then; the newest is the one that counts
            self.code.show_code(str(found.get("url") or ""))
            self._wait(tr("steamlib_scan"))
        elif event == "qr_scanned":
            self._wait(tr("steamlib_scanned"))
        elif event == "asks":
            self._wants_code = True
            self._ask_code(str(found.get("type") or ""))
        elif event == "result" or "logged_in" in found or found.get("error"):
            self._talk = None
            if found.get("ok") or found.get("logged_in"):
                self._signed_in()
            elif self._sent and re.search("abort|codemismatch|invalidloginauthcode", str(found.get("error")).lower()):
                self._wrong += 1                           # it ends with a code that is not the right one. The next one is for a new sign-in
                if self._wrong < TRIES:
                    self._with_password()
                else:
                    self._trouble(tr("steamlib_too_many"))
            else:
                self._trouble(self.in_words(found))
        elif event == "ended":                             # without having said how it went
            self._talk = None
            self._trouble(tr("store_signin_failed"))

    @staticmethod
    def in_words(found: dict) -> str:
        """What went wrong, for somebody who only wants to sign in."""
        said = str(found.get("error") or "")
        plain = said.lower()
        key = next((key for part, key in IN_WORDS if part in plain), "") or TROUBLE.get(str(found.get("type")), "")
        return tr(key) if key else said or tr("store_signin_failed")

    def _signed_in(self) -> None:
        self._secret = ("", "")
        self.password.clear()
        self.ways.setEnabled(False)
        self._wait(tr("steamlib_signed_in"))

        def done(name) -> None:
            if not self._closing:
                self.account = str(name or "Steam")
                self.accept()
        self.store.api.jobs.run_async(self.store.account_name, on_done=done, until=self,
                                      on_error=lambda exc: self._trouble(str(exc)))

    # ── what is said ─────────────────────────────────────────────────────
    def _wait(self, text: str) -> None:
        self.spinner.show()
        self._say(text)
        self._slow.start(SLOW if self.ways.value() == "phone" else QUIET)

    def _is_slow(self) -> None:
        """Nobody is to think that it has failed, and go another way, because Steam takes its time."""
        if self._closing or self._talk is None:
            return
        if self.ways.value() != "phone":
            if self.pages.currentIndex() == 1:
                self._ask_on_phone()
            elif self._sent:
                self._say(tr("steamlib_slow"))
        elif not self.code.shown:
            self._say(tr("steamlib_slow"))

    def _say(self, text: str, role: str = "muted") -> None:
        self.text.setProperty("role", role)
        self.text.style().unpolish(self.text)
        self.text.style().polish(self.text)
        self.text.setText(text)

    def _trouble(self, text: str) -> None:
        if self._closing:
            return
        self._stop()
        self._slow.stop()
        self.ways.setEnabled(True)
        self.spinner.hide()
        self._busy(False)
        self._say(text, "error")
        if self.ways.value() == "phone":
            self.code.show_code("")
            self.again.show()
        else:
            self.pages.setCurrentIndex(1)
            self.password.selectAll()
            self.password.setFocus()

    # ── getting out ──────────────────────────────────────────────────────
    def _stop(self) -> None:
        talk, self._talk = self._talk, None
        if talk is not None:
            talk.call_off()

    def done(self, result: int) -> None:                   # noqa: A003 – Qt
        self._closing = True
        self._slow.stop()
        self._stop()
        self._secret = ("", "")
        self.password.clear()
        super().done(result)
