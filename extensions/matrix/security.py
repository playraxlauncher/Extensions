"""What somebody has to do for their messages to stay theirs: keys, a key to write down, comparing signs, and their other devices."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import QCheckBox, QFileDialog, QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout, QWidget

from playrax.api import require, theme, tr
from playrax.api.types import ConsolePage, ConsoleRow
from playrax.api.ui import Card, FormRow, PlayraxDialog, ScrollArea, Spinner, ToggleRow, ask_text, button, confirm, discard, label
from playrax.api import clock as clocks

chats = require("chats")
WAITING = ("waiting", "ready")


class Ask(chats.Ask):
    """``rows`` are the same for console mode."""

    rows = None


def _ask(id: str, title: str, text: str, ways, rows=None) -> Ask:
    out = Ask(title, text, ways, "shield", id)
    if rows is not None:
        out.rows = rows
    return out


def sheet_over(account, kind, *args) -> None:
    kind(account, *args, parent=account.api.window).open()


def asks(account) -> list:
    """The most pressing first, and never more than what is to be done now."""
    if not account.on:
        return [_ask("broken", tr("matrix_broken"), tr("matrix_broken_text"), [(tr("matrix_again"), account.again)])] if account.how == "broken" else []
    now, how = account.compare, account.trust.get("how")
    if now.get("how") == "asked":
        words = tr("matrix_asked_self", device=now.get("device") or "?") if now.get("self") else tr("matrix_asked", name=now.get("name") or "?")
        return [_ask("asked", words, tr("matrix_compare_text"), [(tr("matrix_compare"), lambda: (account.ask("trust.accept"), sheet_over(account, Compare))), (tr("matrix_not_now"), lambda: account.ask("trust.stop"))], lambda: compare_rows(account))]
    if now.get("how") in (*WAITING, "compare"):
        return [_ask("compare", tr("matrix_comparing"), "", [(tr("matrix_show"), lambda: sheet_over(account, Compare))], lambda: compare_rows(account))]
    if how == "prove":
        return [_ask("prove", tr("matrix_prove"), tr("matrix_prove_text"), [(tr("matrix_prove_do"), lambda: sheet_over(account, Prove))], lambda: prove_rows(account))]
    if how == "new" and not account.api.config.get("later"):
        return [_ask("new", tr("matrix_new"), tr("matrix_new_text"), [(tr("matrix_new_do"), lambda: sheet_over(account, Begin)), (tr("matrix_not_now"), lambda: (account.api.config.set("later", True), account.changed.emit()))], lambda: new_rows(account))]
    if how == "good" and not account.trust.get("recovery") and not account.api.config.get("later"):
        return [_ask("rekey", tr("matrix_no_key"), tr("matrix_no_key_text"), [(tr("matrix_new_do"), lambda: sheet_over(account, Begin, "rekey")), (tr("matrix_not_now"), lambda: (account.api.config.set("later", True), account.changed.emit()))], lambda: new_rows(account, "rekey"))]
    return []


# ── the same on a television ─────────────────────────────────────────────────
_kept: dict = {}                                  # a key that was just made, until its page is left


def compare_rows(account) -> list:
    now, do = account.compare, account.ask
    how = now.get("how")
    if how == "asked":
        return [ConsoleRow(tr("matrix_compare"), run=lambda: do("trust.accept"), look="pill", icon="shield", strong=True), ConsoleRow(tr("matrix_not_now"), run=lambda: do("trust.stop"), look="pill", icon="close")]
    if how == "compare":
        return [ConsoleRow(tr("matrix_compare_same"), dim=True, lines=3), *(ConsoleRow(f"{sign}   {name}", id=f"sign {i}") for i, (sign, name) in enumerate(now["signs"])), ConsoleRow(tr("matrix_same"), run=lambda: do("trust.same"), look="pill", icon="check", strong=True), ConsoleRow(tr("matrix_differ"), run=lambda: do("trust.differ"), look="pill", icon="close", danger=True)]
    if how in ("done", "off"):
        return [ConsoleRow(tr("matrix_compared" if how == "done" else "matrix_not_compared"), icon="check" if how == "done" else "warning", hint=reason(now), lines=3)]
    return [ConsoleRow(tr("matrix_compare_waits"), dim=True, icon="clock"), ConsoleRow(tr("matrix_cancel"), run=lambda: do("trust.stop"), look="pill", icon="close")] if how else [ConsoleRow(tr("matrix_compared"), icon="check")]


def prove_rows(account) -> list:
    if account.compare.get("how") in (*WAITING, "compare"):
        return compare_rows(account)
    if account.trust.get("how") == "good":
        return [ConsoleRow(tr("matrix_is_good"), icon="check")]
    out = [ConsoleRow(tr("matrix_with_device"), hint=tr("matrix_with_device_text"), icon="shield", run=lambda: account.ask("trust.prove"), lines=3)]
    return [*out, ConsoleRow(tr("matrix_with_key"), hint=tr("matrix_with_key_text"), icon="key", write=lambda words: account.ask("trust.recover", {"words": words}), lines=3)]


def new_rows(account, what: str = "begin") -> list:
    made = _kept.get(id(account))
    if made:
        return [ConsoleRow(made, head=True), ConsoleRow(tr("matrix_key_text"), dim=True, lines=5), ConsoleRow(tr("matrix_key_kept"), run=lambda: _kept.pop(id(account), None), look="pill", icon="check", strong=True)]

    def go(password: str = "") -> None:
        def done(value) -> None:
            _kept[id(account)] = value["key"]
            account.changed.emit()
        account.ask(f"trust.{what}", {"password": password}, done, lambda w: setattr(account, "needs_password", True) if w.kind == "password" else account.trouble.emit(chats.explain(w)))
    return [ConsoleRow(tr("matrix_password"), hint=tr("matrix_password_again"), icon="key", write=go)] if getattr(account, "needs_password", False) else [ConsoleRow(tr("matrix_new_do"), run=go, look="pill", icon="key", strong=True)]


def console_rows(account) -> list:
    """What there is to an account besides its chats."""
    how = account.trust.get("how")
    return [ConsoleRow(tr("matrix_security"), hint=tr(f"matrix_is_{how}") if how in ("good", "prove", "new") else "", icon="shield", id="matrix trust", page=lambda: ConsolePage(tr("matrix_security"), note=account.me.id, rows=prove_rows(account) if account.trust.get("how") == "prove" else new_rows(account, "rekey" if account.trust.get("how") == "good" else "begin"))),
            ConsoleRow(tr("matrix_sign_out"), hint=account.me.id, icon="power", id="matrix out", page=lambda: ConsolePage(tr("matrix_sign_out"), note=tr("matrix_sign_out_text"), rows=[ConsoleRow(tr("matrix_sign_out"), run=account.sign_out, look="pill", icon="power", danger=True)]))]


def reason(now: dict) -> str:
    """Why comparing came to nothing."""
    if now.get("how") != "off":
        return ""
    why = now.get("why") or ""
    return tr({"m.mismatched_sas": "matrix_off_differ", "m.timeout": "matrix_off_late", "m.user": "matrix_off_me" if now.get("byMe") else "matrix_off_other", "m.accepted": "matrix_off_elsewhere"}.get(why, "matrix_off_wrong"))


# ── in the window ────────────────────────────────────────────────────────────
class Sheet(PlayraxDialog):
    INSIDE = LIVE = True

    def __init__(self, account, title: str, parent=None, *, size=(500, 460)):
        super().__init__(title, parent, size=size)
        self.account = account
        self.wrong = label("", "error", wrap=True, size=9.6)
        self.wrong.hide()
        self.busy = Spinner(18)
        self.busy.hide()

    def say(self, what="") -> None:
        import shiboken6
        if shiboken6.isValid(self):
            self.busy.hide()
            self.wrong.setText(chats.explain(what) if isinstance(what, Exception) else str(what))
            self.wrong.setVisible(bool(what))

    def only(self, run):
        import shiboken6
        return lambda *a: run(*a) if shiboken6.isValid(self) else None

    def clear(self) -> None:
        for lay in (self.body,):
            while lay.count():
                one = lay.takeAt(0).widget()
                if one is not None and one not in (self.wrong, self.busy):
                    discard(one)


class Key(QWidget):
    """A key to write down, with what can be done with it."""

    def __init__(self, key: str, account, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        words = label(key, size=13, bold=True, wrap=True)
        words.setFont(theme.font(13, QFont.Weight.DemiBold, mono=True))
        words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(words)
        lay.addWidget(label(tr("matrix_key_text"), "muted", wrap=True, size=9.6))
        row = QHBoxLayout()
        row.addWidget(button(tr("matrix_copy"), icon_name="copy", compact=True, on_click=lambda: QGuiApplication.clipboard().setText(key)))
        row.addWidget(button(tr("matrix_save"), icon_name="download", compact=True, on_click=lambda: self._save(key, account)))
        row.addStretch()
        lay.addLayout(row)

    def _save(self, key: str, account) -> None:
        to, _ = QFileDialog.getSaveFileName(self, tr("matrix_save"), str(Path.home() / f"{account.me.id.lstrip('@').replace(':', '_')}-recovery-key.txt"))
        if to:
            path = Path(to)
            path.touch(mode=0o600)
            path.write_text(f"{account.me.id}\n{key}\n", encoding="utf-8")


class Begin(Sheet):
    """The first keys of an account, new ones for one that has lost them all, or another key to write down."""

    def __init__(self, account, what: str = "begin", parent=None):
        super().__init__(account, tr("matrix_new" if what != "anew" else "matrix_anew"), parent)
        self.what = what
        self.body.setSpacing(12)
        self.body.addWidget(label(tr({"begin": "matrix_new_long", "rekey": "matrix_rekey_long", "anew": "matrix_anew_long"}[what]), wrap=True))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.asks = FormRow(tr("matrix_password"), self.password, control_stretch=2)
        self.asks.hide()
        self.password.returnPressed.connect(self._go)
        self.body.addWidget(self.asks)
        self.body.addWidget(self.wrong)
        self.body.addStretch()
        self.footer.addWidget(self.busy)
        self.go = button(tr("matrix_new_do" if what != "anew" else "matrix_anew_do"), "primary" if what != "anew" else "danger", on_click=self._go)
        self.footer.addWidget(self.go)

    def _go(self) -> None:
        if not self.go.isEnabled():
            return
        self.say()
        self.go.setEnabled(False)
        self.busy.show()
        self.account.ask("trust.rekey" if self.what == "rekey" else "trust.begin", {"password": self.password.text(), "anew": self.what == "anew"}, self.only(self._made), self.only(self._no))

    def _no(self, wrong) -> None:
        self.go.setEnabled(True)
        self.busy.hide()
        if wrong.kind == "password":
            self.asks.show()
            self.password.setFocus()
            self.say(tr("matrix_password_again"))
        elif wrong.kind == "elsewhere":                  # the server wants to be told so on its own page
            self.say(tr("matrix_elsewhere"))
            if wrong.words.startswith("https://"):
                self.account.api.ui.open_url(wrong.words)
        else:
            self.say(wrong)

    def _made(self, value: dict) -> None:
        self.clear()
        self.busy.hide()
        self.go.hide()
        self.body.addWidget(label(tr("matrix_key"), size=13, bold=True))
        self.body.addWidget(Key(value["key"], self.account))
        self.body.addStretch()
        kept = QCheckBox(tr("matrix_key_kept"))
        done = button(tr("matrix_done"), "primary", on_click=self.accept)
        done.setEnabled(False)
        kept.toggled.connect(done.setEnabled)
        self.body.addWidget(kept)
        self.footer.addWidget(done)


class Prove(Sheet):
    """This device is new. Another device of theirs, or the key they wrote down, says that it is theirs."""

    def __init__(self, account, parent=None):
        super().__init__(account, tr("matrix_prove"), parent, size=(520, 480))
        self.body.setSpacing(10)
        self.body.addWidget(label(tr("matrix_prove_long"), "muted", wrap=True))
        self.body.addSpacing(6)
        self.body.addWidget(label(tr("matrix_with_device"), size=11, bold=True))
        self.body.addWidget(label(tr("matrix_with_device_text"), "muted", wrap=True, size=9.4))
        self.body.addWidget(button(tr("matrix_with_device_do"), "primary", icon_name="shield", on_click=self._device), 0, Qt.AlignmentFlag.AlignLeft)
        self.body.addSpacing(10)
        self.body.addWidget(label(tr("matrix_with_key"), size=11, bold=True))
        self.body.addWidget(label(tr("matrix_with_key_text"), "muted", wrap=True, size=9.4))
        self.key = QLineEdit()
        self.key.setPlaceholderText("EsTc …")
        self.key.returnPressed.connect(self._key)
        self.body.addWidget(self.key)
        self.body.addWidget(self.wrong)
        self.body.addStretch()
        self.footer.addWidget(self.busy)
        self.footer.addWidget(button(tr("matrix_lost"), "ghost", on_click=self._lost))
        self.footer.addWidget(button(tr("matrix_with_key_do"), on_click=self._key))

    def _device(self) -> None:
        self.account.ask("trust.prove", None, None, self.only(self.say))
        parent = self.parent()
        self.accept()
        Compare(self.account, parent).open()

    def _key(self) -> None:
        if self.key.text().strip():
            self.say()
            self.busy.show()
            self.account.ask("trust.recover", {"words": self.key.text()}, self.only(lambda _v: self.accept()), self.only(self.say))

    def _lost(self) -> None:
        parent = self.parent()
        self.accept()
        Begin(self.account, "anew", parent).open()


class Signs(QWidget):
    """Seven little pictures, which have to be the same on both devices."""

    def __init__(self, signs: list, parent=None):
        super().__init__(parent)
        self.signs = signs
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(", ".join(name for _s, name in signs))

    def paintEvent(self, _):                                     # noqa: N802 – Qt
        p, t = QPainter(self), theme.current()
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        for i, (sign, name) in enumerate(self.signs):
            many = 4 if i < 4 else len(self.signs) - 4
            wide = self.width() / 4
            x, y = (self.width() - wide * many) / 2 + (i % 4) * wide, (i // 4) * 94
            p.setPen(t.c("text"))
            p.setFont(theme.font(29))
            p.drawText(QRectF(x, y, wide, 60), Qt.AlignmentFlag.AlignCenter, sign)
            p.setFont(theme.font(9.6))
            p.setPen(t.c("text_muted"))
            p.drawText(QRectF(x, y + 60, wide, 20), Qt.AlignmentFlag.AlignCenter, name)


class Compare(Sheet):
    def __init__(self, account, parent=None):
        super().__init__(account, tr("matrix_compare"), parent, size=(520, 480))
        self._now: tuple = ()
        self.body.setSpacing(12)
        account.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        now = self.account.compare
        key = (now.get("how"), str(now.get("signs")))
        if key == self._now:
            return
        self._now, how, ask = key, now.get("how"), self.account.ask
        self.clear()
        while self.footer.count() > 1:
            one = self.footer.takeAt(self.footer.count() - 1).widget()
            if one is not None and one is not self.busy:
                discard(one)
        if how == "compare":
            self.body.addWidget(label(tr("matrix_compare_same"), wrap=True))
            self.body.addWidget(Signs(now["signs"]))
            self.footer.addWidget(button(tr("matrix_differ"), "danger", on_click=lambda: ask("trust.differ")))
            self.footer.addWidget(button(tr("matrix_same"), "primary", on_click=lambda: ask("trust.same")))
        elif how in ("done", "off"):
            self.body.addWidget(label(tr("matrix_compared" if how == "done" else "matrix_not_compared"), size=13, bold=True))
            self.body.addWidget(label(tr("matrix_compared_text", name=now.get("name") or "") if how == "done" and not now.get("self") else tr("matrix_compared_self") if how == "done" else reason(now), "muted", wrap=True))
            self.footer.addWidget(button(tr("matrix_done"), "primary", on_click=self.accept))
        else:
            self.body.addWidget(label(tr("matrix_compare_waits"), wrap=True))
            self.body.addWidget(Spinner(24), 0, Qt.AlignmentFlag.AlignLeft)
            self.footer.addWidget(button(tr("matrix_cancel"), on_click=self.reject))
        self.body.addStretch()

    def done(self, how: int) -> None:
        self.account.changed.disconnect(self.refresh)
        if self.account.compare.get("how") in (*WAITING, "compare", "done", "off"):
            self.account.ask("trust.stop")
        super().done(how)


class Settings(QWidget):
    """What can be set about the account: who somebody is there, their keys, and their devices."""

    def __init__(self, account, parent=None):
        super().__init__(parent)
        self.account = account
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        area, inside = ScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(ScrollArea.Shape.NoFrame)
        area.setWidget(inside)
        lay.addWidget(area)
        self.rows = QVBoxLayout(inside)
        self.rows.setContentsMargins(20, 14, 20, 14)
        self.rows.setSpacing(14)
        self._now: tuple = ()
        account.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        a = self.account
        now = (a.on, a.how == "none", a.me.name, a.me.id, str(a.trust), a.manage, a.backing > 0)
        if now == self._now:
            return
        self._now = now
        while self.rows.count():
            one = self.rows.takeAt(0).widget()
            if one is not None:
                discard(one)
        if not a.on:
            if a.how == "none":
                from .signin import SignIn
                self.rows.addWidget(SignIn(a, self), 1)
            else:
                self.rows.addWidget(label(tr("matrix_getting", percent=round(a.share * 100)) if a.how == "getting" else tr("matrix_waits" if a.how == "starting" else "matrix_broken"), "muted"))
                self.rows.addStretch()
            return
        self._profile(a)
        self._keys(a)
        self.devices = Card()
        self.devices.add(label(tr("matrix_devices"), size=12, bold=True))
        self.devices.add(Spinner(18))
        self.rows.addWidget(self.devices)
        self.rows.addStretch()
        a.ask("trust.devices", None, self._devices, lambda _w: None)

    def _profile(self, a) -> None:
        card = Card()
        card.add(label(tr("matrix_profile"), size=12, bold=True))
        name = QLineEdit(a.me.name)
        name.editingFinished.connect(lambda: a.do("myself", {"name": name.text().strip()}) if name.text().strip() and name.text().strip() != a.me.name else None)
        card.add(FormRow(tr("matrix_name"), name, control_stretch=2))
        words = label(a.me.id, "muted")
        words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.add(FormRow(tr("matrix_id"), words, control_stretch=2))
        row = QHBoxLayout()
        row.addWidget(button(tr("matrix_face"), icon_name="image", compact=True, on_click=self._face))
        for state in ("online", "unavailable", "offline"):
            row.addWidget(button(tr(f"matrix_state_{state}"), compact=True, on_click=lambda _=False, state=state: a.do("myself", {"state": state})))
        if a.manage:
            row.addWidget(button(tr("matrix_manage"), icon_name="external", compact=True, on_click=lambda: a.api.ui.open_url(a.manage)))
        row.addStretch()
        row.addWidget(button(tr("matrix_sign_out"), "danger", compact=True, on_click=self._out))
        card.body.addLayout(row)
        self.rows.addWidget(card)

    def _keys(self, a) -> None:
        card, how = Card(), a.trust.get("how") or "none"
        card.add(label(tr("matrix_security"), size=12, bold=True))
        good = how == "good" and a.trust.get("recovery") and a.trust.get("backup")
        card.add(label(tr(f"matrix_is_{how}") if how in ("good", "prove", "new") else "", "success" if good else "muted", wrap=True))
        if how == "good":
            card.add(label(tr("matrix_backup_on" if a.trust.get("backup") else "matrix_backup_off") + ("  " + tr("matrix_backing", count=a.backing) if a.backing else ""), "muted", wrap=True, size=9.4))
        row = QHBoxLayout()
        if how == "prove":
            row.addWidget(button(tr("matrix_prove_do"), "primary", compact=True, on_click=lambda: Prove(a, self.window()).open()))
        elif how == "new":
            row.addWidget(button(tr("matrix_new_do"), "primary", compact=True, on_click=lambda: Begin(a, "begin", self.window()).open()))
        elif how == "good":
            row.addWidget(button(tr("matrix_rekey"), compact=True, icon_name="key", on_click=lambda: Begin(a, "rekey", self.window()).open()))
        row.addWidget(button(tr("matrix_keys_out"), compact=True, icon_name="upload", on_click=self._keys_out))
        row.addWidget(button(tr("matrix_keys_in"), compact=True, icon_name="download", on_click=self._keys_in))
        row.addStretch()
        card.body.addLayout(row)
        card.add(label(tr("matrix_fingerprint", device=a.trust.get("device") or "", print=" ".join((a.trust.get("key") or "")[i:i + 4] for i in range(0, 44, 4))), "faint", wrap=True, size=8.8))
        for key in ("strict", "shun"):
            one = ToggleRow(tr(f"matrix_set_{key}"), tr(f"matrix_set_{key}_hint"), bool(a.api.config.get(key)))
            one.toggled.connect(lambda on, key=key: a.api.config.set(key, on))
            card.add(one)
        self.rows.addWidget(card)

    def _devices(self, some: list) -> None:
        import shiboken6
        if not shiboken6.isValid(self) or not shiboken6.isValid(self.devices):
            return
        card, a = Card(), self.account
        card.add(label(tr("matrix_devices"), size=12, bold=True))
        card.add(label(tr("matrix_devices_text"), "muted", wrap=True, size=9.4))
        for d in sorted(some, key=lambda d: (not d["here"], -d["seen"])):
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 4, 0, 4)
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(label((d["name"] or d["id"]) + (f"  ·  {tr('matrix_this_one')}" if d["here"] else ""), size=10.4, bold=True))
            seen = clocks.text(d["seen"] / 1000, "%d.%m.%Y %H:%M") if d["seen"] else ""
            words.addWidget(label("  ·  ".join(filter(None, [tr("matrix_known" if d["good"] else "matrix_unknown"), d["id"], seen, d["from"]])), "muted" if d["good"] else "error", size=9, wrap=True))
            row.addLayout(words, 1)
            if not d["here"]:
                if not d["good"]:
                    row.addWidget(button(tr("matrix_compare"), compact=True, on_click=lambda _=False, d=d: (a.ask("trust.compare", {"who": a.me.id, "device": d["id"]}), Compare(a, self.window()).open())))
                row.addWidget(button(tr("matrix_sign_out"), "ghost", compact=True, on_click=lambda _=False, d=d: self._drop(d)))
            else:
                row.addWidget(button(tr("matrix_rename"), "ghost", compact=True, on_click=lambda _=False, d=d: self._rename(d)))
            card.add(line)
        self.rows.replaceWidget(self.devices, card)
        discard(self.devices)
        self.devices = card

    def _again(self, *_) -> None:
        self._now = ()
        self.refresh()

    def _rename(self, d: dict) -> None:
        name = ask_text(self.window(), tr("matrix_rename"), tr("matrix_name"), d["name"])
        if name:
            self.account.ask("trust.rename_device", {"id": d["id"], "name": name}, self._again)

    def _drop(self, d: dict, password: str = "") -> None:
        if not password and not confirm(self.window(), tr("matrix_sign_out"), tr("matrix_drop_sure", name=d["name"] or d["id"]), ok_text=tr("matrix_sign_out"), danger=True):
            return

        def no(wrong) -> None:
            if wrong.kind == "password":
                Password(self.account, lambda words: self._drop(d, words), self.window()).open()
            elif self.account.manage and wrong.kind in ("elsewhere", "nowhere", ""):
                self.account.api.ui.open_url(self.account.manage)
            else:
                self.account.trouble.emit(chats.explain(wrong))
        self.account.ask("trust.drop_devices", {"ids": [d["id"]], "password": password}, self._again, no)

    def _face(self) -> None:
        import mimetypes
        file, _ = QFileDialog.getOpenFileName(self.window(), tr("matrix_face"), str(Path.home()), "*.png *.jpg *.jpeg *.webp *.gif")
        if file:
            self.account.do("myself", {"picture": {"path": file, "type": mimetypes.guess_type(file)[0] or "image/png"}})

    def _out(self) -> None:
        safe = self.account.trust.get("how") == "good" and self.account.trust.get("recovery") and self.account.trust.get("backup")
        if confirm(self.window(), tr("matrix_sign_out"), tr("matrix_sign_out_text" if safe else "matrix_sign_out_lose"), ok_text=tr("matrix_sign_out"), danger=True):
            self.account.sign_out()

    def _keys_out(self) -> None:
        def go(words: str) -> None:
            to, _ = QFileDialog.getSaveFileName(self.window(), tr("matrix_keys_out"), str(Path.home() / "matrix-keys.txt"))
            if to:
                self.account.ask("trust.export_keys", {"password": words}, lambda text: (Path(to).touch(mode=0o600), Path(to).write_text(text, encoding="utf-8"), self.account.trouble.emit(tr("matrix_keys_are_out"))))
        Password(self.account, go, self.window(), twice=True).open()

    def _keys_in(self) -> None:
        file, _ = QFileDialog.getOpenFileName(self.window(), tr("matrix_keys_in"), str(Path.home()))
        if file:
            Password(self.account, lambda words: self.account.ask("trust.import_keys", {"words": Path(file).read_text(encoding="utf-8", errors="replace"), "password": words}, lambda n: self.account.trouble.emit(tr("matrix_keys_are_in", count=n))), self.window(), file=True).open()


class Password(Sheet):
    """A password to be given once. For a file that is written, twice."""

    def __init__(self, account, then, parent=None, *, twice: bool = False, file: bool = False):
        super().__init__(account, tr("matrix_password"), parent, size=(440, 280))
        self.then, self.twice = then, twice
        self.body.addWidget(label(tr("matrix_file_password" if twice or file else "matrix_password_again"), "muted", wrap=True))
        self.first, self.second = QLineEdit(), QLineEdit()
        for one in (self.first, self.second):
            one.setEchoMode(QLineEdit.EchoMode.Password)
            one.returnPressed.connect(self._go)
        self.body.addWidget(self.first)
        self.second.setPlaceholderText(tr("matrix_password_twice"))
        self.second.setVisible(twice)
        self.body.addWidget(self.second)
        self.body.addWidget(self.wrong)
        self.body.addStretch()
        self.footer.addWidget(button(tr("matrix_next"), "primary", on_click=self._go))

    def _go(self) -> None:
        if self.twice and self.first.text() != self.second.text():
            return self.say(tr("matrix_password_other"))
        if self.first.text():
            words = self.first.text()
            self.accept()
            self.then(words)


__all__ = ["Begin", "Compare", "Prove", "Settings", "asks", "console_rows"]
