"""The page in Playrax's store: every port, what it needs, and how it stands."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, FlowLayout, ScrollArea, SearchField, button, label, picture, theme

from . import box_art
from .catalog import BY_KEY, INGAME


class Cover(QWidget):
    """A game's box, or a plain card while there is none."""

    def __init__(self, address: str, name: str, parent=None):
        super().__init__(parent)
        self.address, self.name = address, name
        self.setFixedSize(QSize(120, 88))

    def paintEvent(self, _event) -> None:
        image = picture(self.address, 240, self) if self.address else None
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        box = QRectF(self.rect())
        if image is not None and not image.isNull():
            share = min(box.width() / image.width(), box.height() / image.height())
            wide, tall = image.width() * share, image.height() * share
            there = QRectF((box.width() - wide) / 2, 0, wide, tall)
            rounded = QPainterPath()
            rounded.addRoundedRect(there, 6, 6)
            p.setClipPath(rounded)
            p.drawImage(there, image)
        else:
            colours = theme()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(colours.elevated))
            p.drawRoundedRect(box, 6, 6)
            p.setPen(QColor(colours.text_muted))
            p.drawText(box.adjusted(8, 8, -8, -8), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.name)
        p.end()


class CataloguePage(QWidget):
    def __init__(self, ext, parent=None):
        super().__init__(parent)
        self.ext = ext
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = ScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(20, 14, 20, 20)
        self.lay.setSpacing(12)

        self.lay.addWidget(label(tr("recomp_intro"), "muted", wrap=True))
        row = FlowLayout(h_spacing=8, v_spacing=8)
        self.find = button(tr("recomp_find"), "primary", icon_name="folder", on_click=ext.find_in_folder)
        row.addWidget(self.find)
        row.addWidget(button(tr("recomp_add"), icon_name="plus", on_click=ext.add_own))
        self.lay.addLayout(row)
        self.search = SearchField(tr("recomp_search"))
        self.search.textChanged.connect(lambda _text: self._filter())
        self.lay.addWidget(self.search)
        self.cards = QVBoxLayout()
        self.cards.setSpacing(10)
        self.lay.addLayout(self.cards)
        self.lay.addStretch()
        self.rows: list[tuple[str, QWidget]] = []
        self.refresh()

    def refresh(self) -> None:
        self.find.setEnabled(not self.ext.searching)
        self.find.setText(tr("recomp_finding") if self.ext.searching else tr("recomp_find"))
        for _words, card in self.rows:
            self.cards.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.rows = []
        # What somebody has comes first.
        order = sorted(self.ext.controllers.values(), key=lambda c: (not c.wanted(), c.port.name.lower()))
        for controller in order:
            card = self._card(controller)
            port = controller.port
            self.rows.append((f"{port.name} {port.project} {port.repo} {port.console}".lower(), card))
            self.cards.addWidget(card)
        self._filter()

    def _filter(self) -> None:
        wanted = self.search.text().strip().lower().split()
        for words, card in self.rows:
            card.setVisible(all(word in words for word in wanted))

    def _card(self, controller) -> Card:
        ext, port = self.ext, controller.port
        card = Card()
        line = QHBoxLayout()
        line.setSpacing(14)
        line.addWidget(Cover(box_art(port), port.name), 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        words.addWidget(label(port.name, size=12, bold=True, wrap=True))
        made = "  ·  ".join(part for part in (port.project, port.console, f"github.com/{port.repo}") if part)
        words.addWidget(label(made, "faint", size=8.5, wrap=True))
        if controller.spec.description:
            words.addWidget(label(controller.spec.description, "muted", wrap=True, size=9.5))
        if port.key not in BY_KEY:
            need = tr("recomp_own_note")
        elif port.give == INGAME:
            need = tr("recomp_needs_ingame", wanted=port.wanted)
        else:
            need = tr("recomp_needs", wanted=port.wanted)
        words.addWidget(label(need, "faint", wrap=True, size=8.5))
        row = FlowLayout(h_spacing=8, v_spacing=8)
        if controller.installed():
            words.addWidget(label(controller.status_text(), "muted", size=9))
            row.addWidget(button(tr("recomp_open"), "primary", icon_name="gamepad", on_click=lambda: ext.show(port.key)))
        elif controller.busy():
            row.addWidget(button(tr("recomp_working"), on_click=lambda: ext.show(port.key)))
        else:
            if controller.rom() is not None:
                words.addWidget(label(tr("recomp_have_rom", file=controller.rom().name), "muted", size=9, wrap=True))
            row.addWidget(button(tr("recomp_set_up"), "primary", icon_name="download", on_click=lambda: ext.set_up(port.key)))
        row.addWidget(button(tr("recomp_project_page"), icon_name="external", on_click=lambda: ext.api.ui.open_link(controller.homepage)))
        if port.key not in BY_KEY:
            row.addWidget(button(tr("recomp_forget"), icon_name="close", on_click=lambda: ext.forget_own(port.key)))
        words.addLayout(row)
        line.addLayout(words, 1)
        card.body.addLayout(line)
        return card
