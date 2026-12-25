"""Where somebody writes: with names and signs offered while they type, files, a message to speak, and what is answered or changed over it."""

from __future__ import annotations

import mimetypes
import re
import tempfile
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QImage, QPainter, QTextCursor
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit, QVBoxLayout, QWidget

from playrax.api import icons, theme, tr
from playrax.api.ui import ElidedLabel, IconButton, ScrollArea, SearchField, label

from .model import Message
from .pictures import face
from .signs import PARTS, QUICK, each, find
from .voice import Spoken
from .words import formatted, line, long

TALLEST = 180
#: What can be done by writing it, and what has to follow: nothing, somebody, or words.
COMMANDS = {"me": "words", "shrug": "", "plain": "words", "spoiler": "words", "join": "words", "leave": "", "invite": "who", "remove": "who", "ban": "who", "unban": "who", "topic": "words", "name": "words", "nick": "words", "chat": "who", "poll": ""}


def plain(button: IconButton) -> IconButton:
    """Without a box round it: there are many beside each other here."""
    theme.styled(button, lambda t: f"QToolButton{{border:none;background:transparent;border-radius:{t.round(8):g}px;}}QToolButton:hover{{background:{t.rgba('text', 0.10)};}}")
    return button


class Signs(QFrame):
    """All the little pictures, to pick one from."""

    picked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("chatsSigns")
        theme.styled(self, lambda t: f"#chatsSigns {{ background: {t.c('elevated').name()}; border: 1px solid {t.c('border').name()}; border-radius: {t.round(10)}px; }}")
        self.setFixedSize(364, 380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 8)
        lay.setSpacing(6)
        self.search = SearchField(tr("chats_find_sign"))
        self.search.textChanged.connect(self._show)
        lay.addWidget(self.search)
        self.sheet = _Grid()
        self.sheet.picked.connect(self._pick)
        area = ScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(self.sheet)
        lay.addWidget(area, 1)
        row = QHBoxLayout()
        for name, _some in PARTS:
            one = plain(IconButton(name, "", 30, 16))
            one.clicked.connect(lambda _=False, name=name: (self.search.clear(), area.verticalScrollBar().setValue(round(self.sheet.where.get(name, 0)))))
            row.addWidget(one)
        lay.addLayout(row)
        self._show("")

    def _show(self, words: str) -> None:
        self.sheet.show_signs([("", find(words))] if words.strip() else [("", list(QUICK)), *((name, each(name)) for name, _s in PARTS)])

    def _pick(self, sign: str) -> None:
        self.picked.emit(sign)
        self.close()

    def at(self, anchor: QWidget) -> None:
        corner = anchor.mapToGlobal(QPoint(anchor.width(), 0))
        screen = anchor.screen().availableGeometry()
        y = corner.y() - self.height() - 6
        self.move(max(screen.left() + 6, corner.x() - self.width()), y if y > screen.top() else corner.y() + anchor.height() + 6)
        self.show()
        self.search.setFocus()


class _Grid(QWidget):
    picked = Signal(str)
    SIDE, MANY = 41, 8

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.where: dict[str, float] = {}
        self._cells: list[tuple[QRectF, str]] = []
        self._over = -1

    def show_signs(self, parts: list[tuple[str, list[str]]]) -> None:
        y, self._cells, self.where = 0.0, [], {}
        for name, some in parts:
            self.where[name] = y
            for i, sign in enumerate(some):
                self._cells.append((QRectF(i % self.MANY * self.SIDE, y + i // self.MANY * self.SIDE, self.SIDE, self.SIDE), sign))
            y += (len(some) + self.MANY - 1) // self.MANY * self.SIDE + 10
        self.setFixedHeight(max(40, round(y)))
        self._over = -1
        self.update()

    def paintEvent(self, e):                                     # noqa: N802 – Qt
        p, t = QPainter(self), theme.current()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(theme.font(17))
        p.setPen(t.c("text"))
        for i, (box, sign) in enumerate(self._cells):
            if not box.intersects(QRectF(e.rect())):
                continue
            if i == self._over:
                p.save()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("text", 0.1))
                p.drawRoundedRect(box.adjusted(2, 2, -2, -2), 8, 8)
                p.restore()
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, sign)

    def mouseMoveEvent(self, e):                                 # noqa: N802
        now = next((i for i, (box, _s) in enumerate(self._cells) if box.contains(e.position())), -1)
        if now != self._over:
            self._over = now
            self.update()

    def mousePressEvent(self, e):                                # noqa: N802
        found = next((sign for box, sign in self._cells if box.contains(e.position())), "")
        if found:
            self.picked.emit(found)


class Paper(QPlainTextEdit):
    """As tall as what is in it, up to a point."""

    sent = Signal()
    pasted = Signal(object)                       # files or a picture, in place of words
    up = Signal()
    away = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(3)
        self.document().documentLayout().documentSizeChanged.connect(lambda _s: self._fit())
        self.offers: QListWidget | None = None
        self._fit()

    def _fit(self) -> None:
        lines = max(1, round(self.document().size().height()))
        each = QFontMetrics(self.font()).lineSpacing()
        tall = lines * each + 12
        self.setViewportMargins(0, max(0, round((34 - each) / 2) - 3), 0, 0)       # one line is in the middle of the buttons beside it
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if tall > TALLEST else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(min(TALLEST, max(34, tall)))

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self._fit()

    def keyPressEvent(self, e):                                  # noqa: N802
        key, offers = e.key(), self.offers
        if offers is not None and offers.isVisible():
            if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                offers.setCurrentRow((offers.currentRow() + (1 if key == Qt.Key.Key_Down else -1)) % max(1, offers.count()))
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                offers.itemActivated.emit(offers.currentItem())
                return
            if key == Qt.Key.Key_Escape:
                offers.hide()
                return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not e.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            self.sent.emit()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.insertPlainText("\n")
        elif key == Qt.Key.Key_Up and not self.toPlainText():
            self.up.emit()
        elif key == Qt.Key.Key_Escape:
            self.away.emit()
        else:
            super().keyPressEvent(e)

    def canInsertFromMimeData(self, data):                       # noqa: N802
        return data.hasImage() or data.hasUrls() or super().canInsertFromMimeData(data)

    def insertFromMimeData(self, data):                          # noqa: N802
        files = [Path(u.toLocalFile()) for u in data.urls() if u.isLocalFile()]
        files = [f for f in files if f.is_file()]
        if files:
            self.pasted.emit(files)
        elif data.hasImage() and not data.hasText():
            self.pasted.emit(QImage(data.imageData()))
        else:
            self.insertPlainText(data.text())


class Composer(QWidget):
    write = Signal(dict)                          # text, formatted, kind, answers, edits, people, everybody
    attach = Signal(dict)                         # path, name, type, and of something spoken: voice, wave, long
    typing = Signal(bool)
    command = Signal(str, str)
    edit_last = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.can: frozenset[str] = frozenset()
        self.answers: Message | None = None
        self.edits: Message | None = None
        self.people: list = []                    # who is in the room, to be named
        self.pictures = self.face_of = None
        self.link = None
        self._named: dict[str, str] = {}
        self._typing = False
        self.setAcceptDrops(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 0, 16, 16)
        lay.setSpacing(4)
        self.over = QWidget()
        top = QHBoxLayout(self.over)
        top.setContentsMargins(12, 0, 4, 0)
        self.over_icon = label("")
        top.addWidget(self.over_icon)
        self.over_words = ElidedLabel("", role="muted", size=9.4)
        top.addWidget(self.over_words, 1)
        away = plain(IconButton("close", tr("chats_cancel"), 24, 12))
        away.clicked.connect(self.clear_over)
        top.addWidget(away)
        self.over.hide()
        lay.addWidget(self.over)
        self.box = QFrame()
        self.box.setObjectName("chatsBox")
        theme.styled(self.box, lambda t: f"#chatsBox {{ background: {t.c('input').name()}; border: 1px solid {t.rgba('text', 0.08)}; border-radius: {t.round(20)}px; }} #chatsBox QPlainTextEdit {{ background: transparent; border: none; padding: 0; }}")
        row = QHBoxLayout(self.box)
        row.setContentsMargins(6, 5, 6, 5)
        row.setSpacing(2)
        self.clip, self.smile, self.mic, self.send = (plain(IconButton(icon, tr(words), 34, 18)) for icon, words in (("clip", "chats_attach"), ("smile", "chats_signs"), ("mic", "chats_speak"), ("send", "chats_send")))
        theme.styled(self.send, lambda t: f"QToolButton{{border:none;background:{t.accent};border-radius:{min(15, t.round(15)):g}px;margin:1px;}}QToolButton:hover{{background:{t.accent_hover};}}QToolButton:disabled{{background:transparent;}}")
        self.paper = Paper()
        self.paper.setFont(theme.font(10.6))
        self.paper.setAccessibleName(tr("chats_write"))
        self.said = label("", "muted", size=10)
        self.said.hide()
        row.addWidget(self.clip, 0, Qt.AlignmentFlag.AlignBottom)
        row.addWidget(self.paper, 1, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.said, 1)
        for one in (self.smile, self.mic, self.send):
            row.addWidget(one, 0, Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(self.box)
        self.offers = QListWidget(self)
        self.offers.setWindowFlags(Qt.WindowType.ToolTip)
        self.offers.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.offers.itemActivated.connect(self._take_offer)
        self.offers.itemClicked.connect(self._take_offer)
        self.offers.hide()
        self.paper.offers = self.offers
        self.spoken = Spoken(self)
        self.spoken.changed.connect(self._speaking)
        self.spoken.done.connect(self._was_spoken)
        self.spoken.failed.connect(lambda: self.command.emit("", tr("chats_no_mic")))
        self.clip.clicked.connect(self._choose)
        self.smile.clicked.connect(self._signs)
        self.mic.clicked.connect(self._speak)
        self.send.clicked.connect(self._send)
        self.paper.sent.connect(self._send)
        self.paper.pasted.connect(self._pasted)
        self.paper.up.connect(self.edit_last)
        self.paper.away.connect(self.clear_over)
        self.paper.textChanged.connect(self._changed)
        self._still = QTimer(self)
        self._still.setSingleShot(True)
        self._still.setInterval(6000)
        self._still.timeout.connect(lambda: self._types(False))
        self.set_can(frozenset())

    # ── how it is ──
    def set_can(self, can: frozenset[str]) -> None:
        self.can = can
        self.clip.setVisible("attach" in can)
        self._changed()

    #: How wide it gets where what is written has a column of its own in the middle, or 0.
    widest = 0

    def resizeEvent(self, e):                                    # noqa: N802 – Qt
        super().resizeEvent(e)
        self.fit()

    def fit(self) -> None:
        beside = max(16, round((self.width() - self.widest) / 2) + 16) if self.widest else 16
        self.layout().setContentsMargins(beside, 0, beside, 16)

    def ask(self, words: str) -> None:
        self.paper.setPlaceholderText(words)

    def words(self) -> str:
        return self.paper.toPlainText()

    def set_words(self, words: str) -> None:
        self.paper.setPlainText(words)
        self.paper.moveCursor(QTextCursor.MoveOperation.End)

    def reply(self, message: Message | None) -> None:
        self.edits, self.answers = None, message
        self._show_over("reply", f"{message.name}: {line(message)}" if message is not None else "")

    def edit(self, message: Message) -> None:
        self.answers, self.edits = None, message
        self.set_words(message.text)
        self._show_over("pencil", tr("chats_editing"))

    def _show_over(self, icon: str, words: str) -> None:
        self.over_icon.setPixmap(icons.pixmap(icon, 14, theme.color("accent")))
        self.over_words.setText(" ".join(words.split()))
        self.over.setVisible(bool(words))
        self.paper.setFocus()

    def clear_over(self) -> None:
        if self.spoken.on:
            return self.spoken.stop(keep=False)
        if self.edits is not None:
            self.paper.clear()
        self.answers = self.edits = None
        self.over.hide()

    # ── sending ──
    def _send(self) -> None:
        if self.spoken.on:
            return self.spoken.stop()
        text = self.words().strip()
        if not text:
            return
        kind, plain = "text", False
        found = re.match(r"/(\w+)(?:\s+(.*))?$", text, re.S)
        if found and found[1] in COMMANDS and self.edits is None:
            what, rest = found[1], (found[2] or "").strip()
            if what == "me":
                kind, text = "emote", rest
            elif what == "plain":
                text, plain = rest, True
            elif what == "shrug":
                text, plain = f"{rest} ¯\\_(ツ)_/¯".strip(), True
            elif what == "spoiler":
                text = f"||{rest}||"
            else:
                self.paper.clear()
                self.command.emit(what, rest)
                return
            if not text:
                return
        elif text.startswith("//"):
            text = text[1:]
        named = {name: who for name, who in self._named.items() if f"@{name}" in text}
        rich = formatted(text, named, self.link) if "html" in self.can and not plain else ""
        self.write.emit({"text": text, "formatted": rich, "kind": kind, "answers": self.answers.id if self.answers is not None else "", "edits": self.edits.id if self.edits is not None else "", "people": [w for w in named.values() if w != "@room"], "everybody": "@room" in named.values() or bool(re.search(r"(?<!\S)@room\b", text))})
        self.edits = self.answers = None
        self.over.hide()
        self._named = {}
        self.paper.clear()
        self._types(False)

    def _types(self, on: bool) -> None:
        if on:
            self._still.start()
        if on != self._typing:
            self._typing = on
            self.typing.emit(on)

    def _changed(self) -> None:
        words = self.words()
        speaks = "voice" in self.can and not words.strip()
        self.mic.setVisible(speaks or self.spoken.on)
        self.send.setVisible(not speaks or self.spoken.on)
        self.send.setEnabled(bool(words.strip()) or self.spoken.on)
        ready = self.send.isEnabled()
        if ready != getattr(self, "_lit", None):
            self._lit = ready
            self.send._icon_name = icons.icon("send", 18, theme.current().on_accent) if ready else "send"
            self.send.refresh_icon()
        self._types(bool(words) and not words.startswith("/"))
        self._offer()

    # ── names, signs and commands while typing ──
    def _offer(self) -> None:
        cursor = self.paper.textCursor()
        before = self.words()[:cursor.position()]
        found = re.search(r"(?:^|\s)([@:/])([^\s:@/]*)$", before)
        rows: list[tuple[str, str, object]] = []
        if found and found[1] == "@" and self.people:
            wanted = found[2].casefold()
            some = [p for p in self.people if wanted in p.name.casefold() or wanted in p.id.casefold()][:7]
            rows = [(p.name, p.id, p) for p in some]
            if "everybody" in self.can and "room".startswith(wanted):
                rows.append(("room", tr("chats_everybody"), "@room"))
        elif found and found[1] == ":" and len(found[2]) >= 2:
            rows = [(f"{sign}", "", sign) for sign in find(found[2], 7)]
        elif found and found[1] == "/" and before.startswith("/") and " " not in before:
            rows = [(f"/{c}", tr(f"chats_command_{c}"), f"/{c} ") for c in COMMANDS if c.startswith(found[2]) and self._has(c)][:9]
        self.offers.clear()
        if not rows:
            self.offers.hide()
            return
        for name, note, about in rows:
            item = QListWidgetItem(f"{name}    {note}" if note else name)
            item.setData(Qt.ItemDataRole.UserRole, (len(found[2]) + 1, about))
            self.offers.addItem(item)
        self.offers.setCurrentRow(0)
        tall = min(9, len(rows)) * max(24, self.offers.sizeHintForRow(0)) + 8
        self.offers.setFixedSize(QSize(min(420, max(240, self.box.width() - 40)), tall))
        self.offers.move(self.box.mapToGlobal(QPoint(40, -tall - 6)))
        self.offers.show()

    def _has(self, command: str) -> bool:
        needs = {"join": "join", "leave": "leave", "invite": "invite", "remove": "remove_person", "ban": "ban", "unban": "ban", "topic": "change", "name": "change", "nick": "myself", "chat": "chat", "poll": "poll", "spoiler": "html"}.get(command)
        return needs is None or needs in self.can

    def _take_offer(self, item) -> None:
        many, about = item.data(Qt.ItemDataRole.UserRole)
        cursor = self.paper.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, many)
        if isinstance(about, str):
            if about == "@room":
                self._named["room"] = "@room"
                about = "@room "
        else:
            self._named[about.name] = about.id
            about = f"@{about.name}{': ' if cursor.selectionStart() == 0 else ' '}"
        cursor.insertText(about)
        self.offers.hide()
        self.paper.setFocus()

    def hideEvent(self, e):                                      # noqa: N802 – Qt
        self.offers.hide()
        super().hideEvent(e)

    def changeEvent(self, e):                                    # noqa: N802
        if e.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            self.offers.hide()
        super().changeEvent(e)

    def _signs(self) -> None:
        some = Signs(self)
        some.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        some.picked.connect(lambda sign: (self.paper.insertPlainText(sign), self.paper.setFocus()))
        some.at(self.smile)

    # ── files ──
    def _choose(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self.window(), tr("chats_attach"), str(Path.home()))
        self.files([Path(f) for f in files])

    def files(self, some: list[Path]) -> None:
        for one in some:
            self.attach.emit({"path": str(one), "name": one.name, "type": mimetypes.guess_type(one.name)[0] or "application/octet-stream"})

    def _pasted(self, what) -> None:
        if "attach" not in self.can:
            return
        if isinstance(what, QImage):
            file = tempfile.mkstemp(suffix=".png")[1]
            what.save(file)
            self.attach.emit({"path": file, "name": tr("chats_pasted"), "type": "image/png", "gone": True})
        else:
            self.files(what)

    def dragEnterEvent(self, e):                                 # noqa: N802
        if "attach" in self.can and e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):                                      # noqa: N802
        self.files([Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile() and Path(u.toLocalFile()).is_file()])

    # ── speaking ──
    def _speak(self) -> None:
        if self.spoken.on:
            self.spoken.stop(keep=False)
        else:
            self.spoken.start()

    def _speaking(self) -> None:
        on = self.spoken.on
        self.paper.setVisible(not on)
        self.said.setVisible(on)
        self.said.setText(tr("chats_speaking", time=long(self.spoken.long)))
        self.mic.setIcon(icons.icon("close" if on else "mic", 18))
        self.mic.setToolTip(tr("chats_cancel" if on else "chats_speak"))
        self._changed()

    def _was_spoken(self, file: str, took: int, wave: list) -> None:
        self.attach.emit({"path": file, "name": tr("chats_voice"), "type": "audio/ogg", "voice": True, "long": took, "wave": wave, "gone": True})


class Named(QWidget):
    """Somebody in a list: their face and their name."""

    def __init__(self, hub, account, person, parent=None):
        super().__init__(parent)
        self.hub, self.account, self.person = hub, account, person
        self.setFixedHeight(40)
        hub.came.connect(self.update)

    def paintEvent(self, _):                                     # noqa: N802
        p, t, one = QPainter(self), theme.current(), self.person
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        face(p, QRectF(4, 5, 30, 30), self.hub.pictures, self.account.picture(one.picture) if one.picture else "", one.name, state=one.state)
        p.setFont(theme.font(10, QFont.Weight.Medium))
        p.setPen(t.c("text"))
        p.drawText(QRectF(44, 3, self.width() - 50, 18), Qt.AlignmentFlag.AlignVCenter, QFontMetrics(p.font()).elidedText(one.name, Qt.TextElideMode.ElideRight, self.width() - 50))
        p.setFont(theme.font(8.6))
        p.setPen(t.c("text_faint"))
        p.drawText(QRectF(44, 20, self.width() - 50, 16), Qt.AlignmentFlag.AlignVCenter, QFontMetrics(p.font()).elidedText(one.note or one.id, Qt.TextElideMode.ElideRight, self.width() - 50))


__all__ = ["COMMANDS", "Composer", "Named", "Signs", "plain"]
