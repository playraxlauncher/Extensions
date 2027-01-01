"""The page in Settings where music trackers are connected."""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from playrax.api import icons, tr
from playrax.api.ui import Card, Chip, FlowLayout, FormRow, ToggleRow, button, label

from .trackers import Refused

#: How often it is asked whether somebody has said yes on the page of the tracker, in milliseconds, and how many times.
ASKS, TIMES = 3000, 100


class One(Card):
    """One tracker: what it is, whether it is connected, and what is needed for that."""

    def __init__(self, trackers, tracker, parent=None):
        super().__init__(parent)
        self.trackers, self.tracker, self.api = trackers, tracker, trackers.api
        self._token, self._left = "", 0
        name = tracker.name or tr("music_track_own")
        row = QHBoxLayout()
        row.setSpacing(12)
        sign = QLabel()
        sign.setPixmap(icons.icon(self.api.ui.mark(tracker.letter, tracker.colour) if tracker.letter else tracker.icon, 28).pixmap(28, 28))
        row.addWidget(sign)
        words = QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(label(name, bold=True, size=11))
        self.state = label("", "muted", size=9.2)
        words.addWidget(self.state)
        row.addLayout(words, 1)
        self.open = button(tr("music_track_connect"), "primary", compact=True, on_click=self._unfold)
        self.out = button(tr("music_track_out"), compact=True, on_click=lambda: trackers.disconnect_from(tracker.id))
        row.addWidget(self.open)
        row.addWidget(self.out)
        self.body.addLayout(row)

        self.form = QWidget()
        lay = QVBoxLayout(self.form)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(8)
        self.about = label(tr(f"music_track_{tracker.id}_ready" if getattr(tracker, "keyed", False) and tracker.id == "lastfm" else f"music_track_{tracker.id}_text"), "muted", wrap=True, size=9.2)
        lay.addWidget(self.about)
        self.fields: dict[str, QLineEdit] = {}
        wanted = {"lastfm": () if getattr(tracker, "keyed", False) else ("key", "secret"), "listenbrainz": ("token",), "own": ("address", "token")}.get(tracker.id, ())
        for what in wanted:
            field = self.fields[what] = QLineEdit(str(tracker.account.get(what) or "") if what != "token" else "")
            if what in ("secret", "token"):
                field.setEchoMode(QLineEdit.EchoMode.Password)
            if what == "address":
                field.setPlaceholderText("https://music.example.org/apis/listenbrainz")
            field.returnPressed.connect(self._go)
            lay.addWidget(FormRow(tr(f"music_track_{what}"), field, control_stretch=2))
        row = QHBoxLayout()
        self.go = button(tr("music_track_browser" if tracker.way == "browser" else "music_track_connect"), "primary", compact=True, icon_name="external" if tracker.way == "browser" else None, on_click=self._go)
        row.addWidget(self.go)
        where = {"lastfm": ("music_track_make_key", "https://www.last.fm/api/account/create"), "listenbrainz": ("music_track_find_token", "https://listenbrainz.org/settings/")}.get(tracker.id)
        if where is not None and wanted:
            row.addWidget(button(tr(where[0]), compact=True, icon_name="external", on_click=lambda: self.api.ui.open_url(where[1])))
        row.addStretch()
        lay.addLayout(row)
        self.trouble = label("", "error", wrap=True, size=9.2)
        lay.addWidget(self.trouble)
        self.body.addWidget(self.form)
        self.form.hide()
        self._ask = QTimer(self)
        self._ask.setInterval(ASKS)
        self._ask.timeout.connect(self._settled)
        trackers.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        on, waits = self.tracker.on, self.trackers.waiting(self.tracker.id)
        said = tr("music_signed_in", user=self.tracker.user) if on else tr("music_track_off")
        if on and self.tracker.trouble and waits:
            said += "  ·  " + tr("music_track_waiting", n=waits)
        self.state.setText(said)
        self.open.setVisible(not on and self.form.isHidden())
        self.out.setVisible(on)
        if on:
            self.form.hide()
        self.trouble.setVisible(bool(self.trouble.text()))

    def _unfold(self) -> None:
        self.form.show()
        self.refresh()
        next(iter(self.fields.values()), self.go).setFocus()

    def _say(self, words: str) -> None:
        self.trouble.setText(words)
        self.go.setEnabled(True)
        self.refresh()

    def _wrong(self, exc: Exception) -> None:
        if shiboken6.isValid(self):
            self._ask.stop()
            self._say(str(exc) if isinstance(exc, Refused) else tr("music_unreachable", name=self.tracker.name or tr("music_track_own")))

    def _go(self) -> None:
        if not self.go.isEnabled():
            return
        said = {k: f.text().strip() for k, f in self.fields.items()}
        if not all(said.values()):
            self._say(tr("music_track_missing"))
            return
        if "address" in said and "://" not in said["address"]:
            said["address"] = f"https://{said['address']}"
        self.go.setEnabled(False)
        self.trouble.setText("")
        tracker = type(self.tracker)({**self.tracker.account, **said})
        if tracker.way != "browser":
            self.api.jobs.run_async(tracker.check, on_done=self._good, on_error=self._wrong)
            return

        def asked(answer: tuple[str, str]) -> None:
            if not shiboken6.isValid(self):
                return
            self._token, address = answer
            self._trying, self._left = tracker, TIMES
            self.api.ui.open_url(address)
            self._say("")
            self.about.setText(tr("music_track_say_yes", name=tracker.name))
            self._ask.start()
        self.api.jobs.run_async(tracker.ask, on_done=asked, on_error=self._wrong)

    def _settled(self) -> None:
        self._left -= 1
        if self._left < 0:
            self._ask.stop()
            return
        self.api.jobs.run_async(self._trying.settled, self._token, on_done=lambda account: self._good(account) if account else None,
                                on_error=lambda exc: self._wrong(exc) if isinstance(exc, Refused) else None)

    def _good(self, account: dict) -> None:
        if self.tracker.on:
            return
        self.trackers.connect_to(self.tracker.id, account)
        if shiboken6.isValid(self):
            self._ask.stop()
            for what, field in self.fields.items():
                if what in ("token", "secret"):
                    field.clear()
            self.form.hide()
            self._say("")


class TrackerSettings(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, trackers = extension, extension.trackers
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)
        lay.addWidget(label(tr("music_track_text"), "muted", wrap=True, size=9.5))
        for tracker in trackers.all.values():
            lay.addWidget(One(trackers, tracker))
        from .settings import Programs
        self.programs = Programs(extension)
        card = Card()
        card.add(label(tr("music_track_from"), bold=True))
        card.add(label(tr("music_track_from_hint"), "muted", wrap=True, size=9))
        holder = QWidget()
        flow = FlowLayout(holder, h_spacing=6, v_spacing=6)
        flow.setContentsMargins(0, 0, 0, 0)
        for source in [*extension.hub.sources(), extension.hub.others]:
            chip = Chip(source.name)
            chip.setCheckable(True)
            chip.setChecked(trackers.counts(source.id))
            chip.toggled.connect(lambda on, s=source.id: trackers.set_counts(s, bool(on)))
            flow.addWidget(chip)
        card.add(holder)
        love = ToggleRow(tr("music_track_love"), tr("music_track_love_hint"), extension.config.get("track_love", True) is not False)
        love.toggled.connect(lambda on: extension.config.set("track_love", bool(on)))
        card.add(love)
        now = ToggleRow(tr("music_track_now"), tr("music_track_now_hint"), extension.config.get("track_now", True) is not False)
        now.toggled.connect(lambda on: extension.config.set("track_now", bool(on)))
        card.add(now)
        lay.addWidget(card)
        lay.addWidget(self.programs)
        lay.addStretch()


__all__ = ["One", "TrackerSettings"]
