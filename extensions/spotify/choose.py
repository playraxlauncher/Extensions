"""The one question Spotify has: in Playrax itself, or through the program. With what each is good for, and what of it is here already."""

from __future__ import annotations

import shiboken6
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from playrax.api import icons, theme, tr
from playrax.api.ui import Card, PlayraxDialog, ScrollArea, Spinner, button, discard, label

SIGNS = {"there": ("check", "success"), "comes": ("download", "accent"), "missing": ("warning", "warning")}


class Needs(QWidget):
    """A line for each thing the program's way takes, with whether it is there."""

    came = Signal()

    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.all = extension, None
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 2, 0, 2)
        self.lay.setSpacing(7)
        self.wheel = Spinner(16)
        self.lay.addWidget(self.wheel, 0, Qt.AlignmentFlag.AlignLeft)
        self._said = None
        self.look()

    def look(self) -> None:
        self.ext.api.jobs.run_async(self.ext.setup.needs, on_done=self._put, until=self, on_error=lambda exc: self.ext.log.info("what Spotify needs is not known: %s", exc))

    def _put(self, needs: list) -> None:
        if not shiboken6.isValid(self) or needs == self._said:
            return
        self._said, self.all = needs, needs
        while self.lay.count():
            one = self.lay.takeAt(0).widget()
            if one is not None:
                discard(one)
        for need in needs:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            name, colour = SIGNS[need.how]
            sign = QLabel()
            sign.setPixmap(icons.pixmap(name, 16, theme.current().c(colour)))
            row.addWidget(sign, 0, Qt.AlignmentFlag.AlignTop)
            words = label(need.words, wrap=True, size=9.3)
            words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)            # there may be a command in it
            row.addWidget(words, 1)
            self.lay.addWidget(line)
        self.came.emit()

    @property
    def ready(self) -> bool:
        return self.all is not None and all(need.how != "missing" for need in self.all)


class Choose(PlayraxDialog):
    """Closes by itself once one of the two is under way."""

    INSIDE = True

    def __init__(self, extension, parent=None):
        super().__init__(tr("spotify_choose_title"), parent, size=(680, 740), subtitle=tr("spotify_choose_text"))
        self.ext = extension
        area, holder = ScrollArea(), QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(14)
        self.here = self._card(tr("spotify_way_web"), "spotify_web_good", "spotify_web_less")
        self.sign = button(tr("spotify_choose_web"), "primary", icon_name="user", on_click=self._in_playrax)
        self.here.body.addWidget(self.sign, 0, Qt.AlignmentFlag.AlignLeft)
        self.program = self._card(tr("spotify_way_program"), "spotify_program_good", "spotify_program_less")
        self.program.add(label(tr("spotify_program_needs"), bold=True, size=9.3))
        self.needs = Needs(extension)
        self.program.add(self.needs)
        row = QHBoxLayout()
        self.connect_ = button(tr("spotify_connect"), None, icon_name="link", on_click=self._through_it)
        self.get = button(tr("spotify_get"), icon_name="external", on_click=lambda: extension.api.ui.open_url("https://www.spotify.com/download/linux/"))
        row.addWidget(self.connect_)
        row.addWidget(self.get)
        row.addStretch()
        self.program.body.addLayout(row)
        lay.addWidget(self.here)
        lay.addWidget(self.program)
        lay.addStretch()
        area.setWidgetResizable(True)
        area.setWidget(holder)
        self.body.addWidget(area, 1)
        self.add_footer_button(tr("spotify_choose_later"), "ghost", on_click=self.reject)
        self._again = QTimer(self)                         # somebody may install it, or start it once, while this is open
        self._again.setInterval(2500)
        self._again.timeout.connect(self._look)
        self._again.start()
        self.needs.came.connect(self._told)
        self._told()

    @staticmethod
    def _card(title: str, good: str, less: str) -> Card:
        card = Card()
        card.add(label(title, bold=True, size=12.5))
        card.add(label(tr(good), wrap=True, size=9.8))
        card.add(label(tr(less), "muted", wrap=True, size=9.3))
        return card

    def _look(self) -> None:
        self.needs.look()

    def _told(self) -> None:
        self.connect_.setEnabled(self.needs.ready)
        self.get.setVisible(self.needs.all is not None and self.needs.all[0].how == "missing")

    def _in_playrax(self) -> None:
        self.accept()
        self.ext.go_through("web")
        source = self.ext.source
        QTimer.singleShot(0, source, source.show)

    def _through_it(self) -> None:
        self.accept()
        self.ext.go_through("program")
        QTimer.singleShot(0, self.ext.source, self.ext.connect)


__all__ = ["Choose", "Needs"]
