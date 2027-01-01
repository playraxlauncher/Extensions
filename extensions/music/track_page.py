"""The page in Settings where music trackers are connected."""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from playrax.api import icons, tr
from playrax.api.ui import Card, Chip, FlowLayout, FormRow, PlayraxDialog, ScrollArea, ToggleRow, button, label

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
        self.state = label("", "muted", wrap=True, size=9.2)
        words.addWidget(self.state)
        row.addLayout(words, 1)
        self.open = button(tr("music_track_connect"), "primary", compact=True, on_click=self._unfold)
        self.mine = button(tr("music_track_key_use"), compact=True, on_click=lambda: self._unfold(own=True))
        self.out = button(tr("music_track_out"), compact=True, on_click=lambda: trackers.disconnect_from(tracker.id))
        row.addWidget(self.mine)
        row.addWidget(self.open)
        row.addWidget(self.out)
        self.body.addLayout(row)

        self.form = QWidget()
        lay = QVBoxLayout(self.form)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(8)
        #: Last.fm can be used with Playrax's key or with somebody's own, and the other trackers in one way.
        self.either = tracker.id == "lastfm" and tracker.keyed
        self._own = tracker.id == "lastfm" and (not tracker.keyed or bool(tracker.account.get("secret")))
        self.about = label("", "muted", wrap=True, size=9.2)
        lay.addWidget(self.about)
        self.fields: dict[str, QLineEdit] = {}
        self.keys = QWidget()
        inside = QVBoxLayout(self.keys)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.setSpacing(8)
        for what in {"lastfm": ("key", "secret"), "listenbrainz": ("token",), "own": ("address", "token")}.get(tracker.id, ()):
            field = self.fields[what] = QLineEdit(str(tracker.account.get(what) or "") if what != "token" else "")
            if what in ("secret", "token"):
                field.setEchoMode(QLineEdit.EchoMode.Password)
            if what == "address":
                field.setPlaceholderText("https://music.example.org/apis/listenbrainz")
            field.returnPressed.connect(self._go)
            inside.addWidget(FormRow(tr(f"music_track_{what}"), field, control_stretch=2))
        lay.addWidget(self.keys)
        buttons = QWidget()                               # beside each other, or below where there is no room for that
        row = FlowLayout(buttons, h_spacing=8, v_spacing=6)
        row.setContentsMargins(0, 0, 0, 0)
        self.go = button(tr("music_track_browser" if tracker.way == "browser" else "music_track_connect"), "primary", compact=True, icon_name="external" if tracker.way == "browser" else None, on_click=self._go)
        row.addWidget(self.go)
        where = {"lastfm": ("music_track_make_key", "https://www.last.fm/api/account/create"), "listenbrainz": ("music_track_find_token", "https://listenbrainz.org/settings/")}.get(tracker.id)
        self.where = None
        if where is not None:
            self.where = button(tr(where[0]), compact=True, icon_name="external", on_click=lambda: self.api.ui.open_url(where[1]))
            row.addWidget(self.where)
        self.other = button("", "ghost", compact=True, on_click=lambda: self._with(not self._own))
        row.addWidget(self.other)
        lay.addWidget(buttons)
        self.trouble = label("", "error", wrap=True, size=9.2)
        lay.addWidget(self.trouble)
        self.body.addWidget(self.form)
        self.form.hide()
        self._ask = QTimer(self)
        self._ask.setInterval(ASKS)
        self._ask.timeout.connect(self._settled)
        trackers.changed.connect(self.refresh)
        self._with(self._own)

    def _with(self, own: bool) -> None:
        """Connecting with a key of somebody's own, or with the one Playrax brings."""
        self._own, name = own, self.tracker.id
        if name == "lastfm":
            self.about.setText(tr("music_track_lastfm_own" if own and self.either else "music_track_lastfm_text" if own else "music_track_lastfm_ready"))
            self.keys.setVisible(own)
            self.where.setVisible(own)
        else:
            self.about.setText(tr(f"music_track_{name}_text"))
            self.keys.setVisible(bool(self.fields))
        self.other.setVisible(self.either)
        self.other.setText(tr("music_track_key_shared" if own else "music_track_key_use"))
        self._ask_no_more()
        self.trouble.setText("")
        self.refresh()

    def _ask_no_more(self) -> None:
        self._ask.stop()
        self.go.setEnabled(True)

    def refresh(self) -> None:
        on, waits = self.tracker.on, self.trackers.waiting(self.tracker.id)
        if self.trackers.wants_key == self.tracker.id:
            self.trackers.wants_key = ""
            self._unfold(own=True)
            return
        said = tr("music_signed_in", user=self.tracker.user) if on else tr("music_track_off")
        if on and self.either:
            said += "  ·  " + tr("music_track_with_shared" if self.tracker.shared else "music_track_with_own")
        if on and self.tracker.trouble:
            said += "\n" + self.tracker.trouble
            if waits:
                said += "  ·  " + tr("music_track_waiting", n=waits)
        self.state.setText(said)
        folded = self.form.isHidden()
        self.open.setVisible(not on and folded)
        self.mine.setVisible(on and folded and self.either)
        self.mine.setText(tr("music_track_key_use" if self.tracker.shared else "music_track_key_change"))
        self.out.setVisible(on)
        self.trouble.setVisible(bool(self.trouble.text()))

    def _unfold(self, _=False, *, own: bool | None = None) -> None:
        self.form.show()
        self._with(self._own if own is None else own)
        next((f for f in self.fields.values() if not self.keys.isHidden()), self.go).setFocus()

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
        said = {k: f.text().strip() for k, f in self.fields.items()} if not self.keys.isHidden() else {}
        if not all(said.values()):
            self._say(tr("music_track_missing"))
            return
        if "address" in said and "://" not in said["address"]:
            said["address"] = f"https://{said['address']}"
        self.go.setEnabled(False)
        self.trouble.setText("")
        # Without the key of before: a key and the account that was connected with it belong together.
        tracker = type(self.tracker)({**{k: v for k, v in self.tracker.account.items() if k not in ("key", "secret")}, **said}, self.tracker.ours)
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
        if shiboken6.isValid(self):
            if self.form.isHidden():
                return                                    # the answer before this one was a yes already
            self._ask.stop()
            self.form.hide()
        self.trackers.connect_to(self.tracker.id, account)
        if shiboken6.isValid(self):
            for what, field in self.fields.items():
                if what in ("token", "secret"):
                    field.clear()
            self._say("")


class Ask(PlayraxDialog):
    """The trackers alone, for the first start."""

    INSIDE = True

    def __init__(self, extension, parent=None):
        super().__init__(tr("music_track_page"), parent, size=(640, 560))
        area, holder = ScrollArea(), QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)
        lay.addWidget(label(tr("music_track_text"), "muted", wrap=True, size=9.5))
        for tracker in extension.trackers.all.values():
            lay.addWidget(One(extension.trackers, tracker))
        lay.addStretch()
        area.setWidgetResizable(True)
        area.setWidget(holder)
        self.body.addWidget(area, 1)
        self.add_footer_button(tr("music_track_done"), "primary", on_click=self.accept)


def ask_trackers(extension) -> None:
    Ask(extension, extension.api.window).exec()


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
        lay.addWidget(card)
        lay.addWidget(self.programs)
        lay.addStretch()


__all__ = ["Ask", "One", "TrackerSettings", "ask_trackers"]
