"""What was written, painted: one line under the other, with pictures, answers, signs and polls. Only what is to be seen is painted."""

from __future__ import annotations

import html as _html
import re
from urllib.parse import unquote

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAbstractTextDocumentLayout, QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPalette, QPen, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QAbstractScrollArea, QHBoxLayout, QToolTip, QWidget

from playrax.api import icons, theme, tr
from playrax.api.ui import IconButton

from .composer import plain
from .model import Message, View
from .pictures import colour_of, face
from .words import clock, day, folded, happened, line as in_one, linked, locked, long, many, moment, shield, signs_only, size

LEFT, FACE, EDGE, WIDEST = 64, 38, 22, 760
PICTURE, STICKER, BAR = QSize(420, 300), 150, 320
#: Written by the same person within this many milliseconds is one thing.
TOGETHER = 5 * 60_000
VLEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
QUIET = ("event", "call")
#: What is not right with a message in a way that is said in words under it. The rest is a small sign beside it, which says so when it is pointed at.
SERIOUS = ("open", "5", "7", "8")


class Line:
    """One message, laid out for a width. ``spots`` are the places on it that can be pressed: ``(where, what, about)``."""

    def __init__(self, sheet: "Lines", message: Message):
        self.sheet, self.message = sheet, message
        self.top = self.tall = 0.0
        self.joined = self.new = False
        self.day = ""
        self.doc: QTextDocument | None = None
        self.body = QRectF()
        self.media = QRectF()
        self.spots: list[tuple[QRectF, str, object]] = []
        self.likes: list[tuple[QRectF, dict]] = []
        self.options: list[tuple[QRectF, dict]] = []
        self.answer = QRectF()
        self.foot = QRectF()
        self.thread = QRectF()
        self.head = 0.0
        self.seen: list[dict] = []
        self._for: tuple = ()
        self.shown: set[str] = set()                     # what was hidden and has been pressed
        self.signed = QRectF()                           # where the sign is that something is not right with it

    # ── laying it out ──
    def words(self) -> str:
        m = self.message
        if m.kind == "deleted":
            return f"<i>{_html.escape(tr('chats_deleted'))}</i>"
        if m.kind == "locked":
            return f"<i>{_html.escape(locked(m))}</i>"
        if m.kind == "place":
            return linked(m.text or m.place)
        said = m.html or linked(m.text)
        for one in self.shown:
            said = said.replace(f'<a href="{_html.escape(one)}">', "<span>", 1) if one in said else said
            said = re.sub(r"<span>▒+</a>", lambda _m, one=one: _html.escape(unquote(one[8:])), said, count=1)
        return f"<b>{_html.escape(m.name)}</b> {said}" if m.kind == "emote" else said

    def lay(self, width: float) -> None:
        m, t = self.message, theme.current()
        key = (width, self.joined, self.new, self.day, self.sheet.dress, len(self.shown), id(m))
        if key == self._for:
            return
        self._for = key
        self.spots, self.likes, self.options = [], [], []
        room, y = max(120.0, min(WIDEST, width - LEFT - EDGE)), 0.0
        y += 26 if self.new else 0
        y += 36 if self.day else 0
        self.head = y
        self.doc, self.media, self.answer, self.foot, self.thread = None, QRectF(), QRectF(), QRectF(), QRectF()
        if m.kind in QUIET:
            self.tall = y + 26
            if (m.about or {}).get("what") == "several":
                self.spots.append((QRectF(LEFT, y, room, 26), "unfold", m.about["of"]))
            return
        y += 3 if self.joined else 32
        if m.answers:
            self.answer = QRectF(LEFT, y, room, 22)
            self.spots.append((self.answer, "goto", m.answers.get("id")))
            y += 25
        words = self.words() if m.text or m.kind in ("deleted", "locked", "place") else ""
        if words and m.kind not in ("poll", "sticker"):
            doc = self.doc = QTextDocument()
            doc.setDocumentMargin(0)
            doc.setDefaultFont(theme.font(26 if m.kind == "text" and signs_only(m.text) else 10.6))
            doc.setDefaultStyleSheet(f"a {{ color: {t.c('accent').name()}; text-decoration: none; }} pre, code {{ font-family: '{theme.font(10, mono=True).family()}'; background-color: {theme.mix(t.c('base'), t.c('text'), 0.09).name()}; }} "
                                     f"blockquote {{ margin-left: 12px; color: {t.c('text_muted').name()}; }} p {{ margin: 0 0 4px 0; }}")
            doc.setHtml(words)
            doc.setTextWidth(room)
            self.body = QRectF(LEFT, y, room, doc.size().height())
            y = self.body.bottom() + 1
        if m.file:
            self.media = QRectF(LEFT, y + 3, *self._size_of(m, room))
            self.spots.append((self.media, "file", None))
            y = self.media.bottom() + 5
        if m.poll:
            y = self._lay_poll(m, y, min(room, 480.0))
        if self.foots():
            self.foot = QRectF(LEFT, y, room, 18)
            if m.status == "failed":
                self.spots.append((self.foot, "failed", None))
            y += 18
        if m.likes:
            x, small = float(LEFT), QFontMetrics(theme.font(9.8))
            y += 4
            for like in m.likes:
                wide = small.horizontalAdvance(f"{like['key']}  {like['count']}") + 18
                if x + wide > LEFT + room:
                    x, y = float(LEFT), y + 28
                box = QRectF(x, y, wide, 24)
                self.likes.append((box, like))
                self.spots.append((box, "like", like))
                x += wide + 6
            y += 28
        if m.thread:
            self.thread = QRectF(LEFT, y + 2, room, 26)
            self.spots.append((self.thread, "thread", None))
            y += 30
        self.tall = y + 2

    @staticmethod
    def _size_of(m: Message, room: float) -> tuple[float, float]:
        f = m.file
        if m.kind in ("image", "video", "sticker"):
            most = QSize(STICKER, STICKER) if m.kind == "sticker" else QSize(round(min(PICTURE.width(), room)), PICTURE.height())
            own = QSize(f.get("wide") or 320, f.get("tall") or 200)
            own = own.scaled(most, Qt.AspectRatioMode.KeepAspectRatio) if own.width() > most.width() or own.height() > most.height() else own
            return max(60, own.width()), max(40, own.height())
        return min(room, BAR), 48

    def _lay_poll(self, m: Message, y: float, room: float) -> float:
        tall = QFontMetrics(theme.font(11.5, QFont.Weight.DemiBold)).boundingRect(0, 0, round(room), 400, Qt.TextFlag.TextWordWrap, m.poll["asks"]).height()
        self.body = QRectF(LEFT, y, room, tall)
        y += tall + 8
        for answer in m.poll["answers"]:
            box = QRectF(LEFT, y, room, 34)
            self.options.append((box, answer))
            if not m.poll.get("over"):
                self.spots.append((box, "vote", answer))
            y += 40
        return y + 20

    def foots(self) -> list[tuple[str, str]]:
        """What is said small under it: ``(words, colour)``."""
        m = self.message
        return [*([(tr("chats_failed"), "danger")] if m.status == "failed" else []), *([(shield(m)[1], "danger")] if m.shield.split(":")[-1] in SERIOUS else []), *([(tr("chats_edited"), "text_faint")] if m.edited else []), *([(tr("chats_pinned"), "text_faint")] if m.pinned else [])]

    # ── painting it, from (0, 0) on ──
    def paint(self, p: QPainter, width: float, over: bool) -> None:
        m, t, y = self.message, theme.current(), 0.0
        if self.new:
            p.setPen(QPen(t.c("accent", 0.7), 1))
            p.drawLine(QPointF(LEFT, 13), QPointF(width - EDGE - 60, 13))
            p.setPen(t.c("accent"))
            p.setFont(theme.font(8.8, QFont.Weight.DemiBold))
            p.drawText(QRectF(0, 0, width - EDGE, 26), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, tr("chats_new"))
            y += 26
        if self.day:
            p.setPen(t.c("text_muted"))
            p.setFont(theme.font(9.2, QFont.Weight.DemiBold))
            p.drawText(QRectF(LEFT, y + 6, width - LEFT - EDGE, 28), VLEFT, self.day)
            y += 36
        if over and m.kind not in QUIET:
            p.fillRect(QRectF(0, self.head + (0 if self.joined else 6), width, self.tall - self.head - (0 if self.joined else 6)), t.c("text", 0.035))
        if m.kind in QUIET:
            self._paint_quiet(p, y, width)
            return
        if m.status == "sending":
            p.setOpacity(0.55)
        if not self.joined:
            face(p, QRectF(LEFT - FACE - 12, y + 10, FACE, FACE), self.sheet.pictures, self.sheet.account.picture(m.picture) if m.picture else "", m.name)
            font = theme.font(10.4, QFont.Weight.DemiBold)
            p.setFont(font)
            p.setPen(theme.mix(colour_of(m.name), t.c("text"), 0.45))
            name = QFontMetrics(font).elidedText(m.name, Qt.TextElideMode.ElideRight, round(width - LEFT - EDGE - 120))
            p.drawText(QRectF(LEFT, y + 9, width, 20), VLEFT, name)
            wide = QFontMetrics(font).horizontalAdvance(name)
            p.setFont(theme.font(8.8))
            p.setPen(t.c("text_faint"))
            said = clock(m.time)
            p.drawText(QRectF(LEFT + wide + 9, y + 10, 200, 20), VLEFT, said)
            if m.shield:
                self._sign(p, LEFT + wide + 17 + QFontMetrics(p.font()).horizontalAdvance(said), y + 13)
        elif m.shield and not over:
            self._sign(p, LEFT - 28, y + 5)
        elif over:
            p.setFont(theme.font(8.2))
            p.setPen(t.c("text_faint"))
            p.drawText(QRectF(0, y + 2, LEFT - 12, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, clock(m.time))
        if m.answers:
            self._paint_answer(p)
        if self.doc is not None:
            self._paint_words(p)
        if m.file:
            self._paint_file(p, m)
        if m.poll:
            self._paint_poll(p, m)
        if not self.foot.isEmpty():
            x = self.foot.left()
            for words, colour in self.foots():
                p.setFont(theme.font(8.6))
                p.setPen(t.c(colour))
                p.drawText(QRectF(x, self.foot.top(), self.foot.width(), 18), VLEFT, words)
                x += QFontMetrics(p.font()).horizontalAdvance(words) + 14
        for box, like in self.likes:
            mine = bool(like.get("mine"))
            p.setPen(QPen(t.c("accent"), 1.2) if mine else Qt.PenStyle.NoPen)
            p.setBrush(t.c("accent", 0.16) if mine else t.c("text", 0.075))
            p.drawRoundedRect(box, min(12, t.round(12)), min(12, t.round(12)))
            p.setPen(t.c("text"))
            p.setFont(theme.font(9.8))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, f"{like['key']}  {like['count']}")
        if m.thread:
            self._paint_thread(p, m)
        p.setOpacity(1.0)
        for i, one in enumerate(self.seen[:6]):
            face(p, QRectF(width - EDGE - 16 - i * 13, self.tall - 19, 16, 16), self.sheet.pictures, self.sheet.account.picture(one.get("picture") or "") if one.get("picture") else "", one.get("name") or "?")

    def _sign(self, p: QPainter, x: float, y: float) -> None:
        self.signed = QRectF(x - 4, y - 4, 22, 22)
        p.drawPixmap(QPointF(x, y), icons.pixmap("shield", 13, theme.color("danger" if self.message.shield.split(":")[-1] in SERIOUS else "text_faint")))

    def _paint_quiet(self, p: QPainter, y: float, width: float) -> None:
        m, t = self.message, theme.current()
        call = m.kind == "call"
        p.setFont(theme.font(9.2))
        p.setPen(t.c("text_muted" if call else "text_faint"))
        if call:
            icons_ = icons.pixmap("phone", 14, t.c("text_muted"))
            p.drawPixmap(QPointF(LEFT - 26, y + 6), icons_)
        several = (m.about or {}).get("what") == "several"
        if several:
            p.drawPixmap(QPointF(LEFT - 22, y + 8), icons.pixmap("chevron_right", 10, t.c("text_faint")))
        p.drawText(QRectF(LEFT, y, width - LEFT - EDGE - 60, 26), VLEFT, QFontMetrics(p.font()).elidedText(happened(m) if several else f"{happened(m)}   {clock(m.time)}", Qt.TextElideMode.ElideRight, round(width - LEFT - EDGE - 60)))

    def _paint_answer(self, p: QPainter) -> None:
        m, t, box = self.message, theme.current(), self.answer
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.c("text", 0.28))
        p.drawRoundedRect(QRectF(box.left(), box.top() + 2, 3, box.height() - 4), 1.5, 1.5)
        p.setFont(theme.font(9.4))
        p.setPen(t.c("text_muted"))
        said = in_one(m.answers, named=True) if m.answers.get("name") else "…"
        p.drawText(box.adjusted(11, 0, 0, 0), VLEFT, QFontMetrics(p.font()).elidedText(said, Qt.TextElideMode.ElideRight, round(box.width() - 12)))

    def _paint_words(self, p: QPainter) -> None:
        m, t = self.message, theme.current()
        about = QAbstractTextDocumentLayout.PaintContext()
        about.palette.setColor(QPalette.ColorRole.Text, t.c("text_muted" if m.kind in ("notice", "deleted", "locked") else "text"))
        chosen = self.sheet.chosen
        if chosen is not None and chosen[0] == m.id and chosen[1] != chosen[2]:
            cursor = QTextCursor(self.doc)
            cursor.setPosition(chosen[1])
            cursor.setPosition(chosen[2], QTextCursor.MoveMode.KeepAnchor)
            look = QTextCharFormat()
            look.setBackground(t.c("accent", 0.38))
            one = QAbstractTextDocumentLayout.Selection()
            one.cursor, one.format = cursor, look
            about.selections = [one]
        p.save()
        p.translate(self.body.topLeft())
        self.doc.documentLayout().draw(p, about)
        p.restore()

    def _paint_file(self, p: QPainter, m: Message) -> None:
        t, box, f, sheet = theme.current(), self.media, m.file, self.sheet
        if m.kind in ("image", "video", "sticker"):
            path = QPainterPath()
            path.addRoundedRect(box, t.round(8), t.round(8))
            file = sheet.file(m, thumb=bool(f.get("thumb"))) if m.kind != "video" or f.get("thumb") else ""
            pix = sheet.pictures.get(file, box.size().toSize(), p.device().devicePixelRatioF(), whole=m.kind == "sticker")
            if pix is None:
                if m.kind != "sticker":
                    p.fillPath(path, t.c("text", 0.06))
                sign = icons.pixmap("image" if m.kind != "video" else "video", 26, t.c("text", 0.3))
                p.drawPixmap(QPointF(box.center().x() - 13, box.center().y() - 13), sign)
            else:
                p.save()
                p.setClipPath(path, Qt.ClipOperation.IntersectClip)
                side = pix.deviceIndependentSize()
                p.drawPixmap(QRectF(box.center().x() - side.width() / 2, box.center().y() - side.height() / 2, side.width(), side.height()), pix, QRectF(pix.rect()))
                p.restore()
            if m.kind == "video":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(0, 0, 0, 150))
                p.drawEllipse(box.center(), 24, 24)
                p.drawPixmap(QPointF(box.center().x() - 11, box.center().y() - 11), icons.pixmap("play", 22, QColor("#ffffff")))
                if f.get("long"):
                    self._tag(p, box, long(f["long"]))
            elif f.get("type") == "image/gif":
                self._tag(p, box, "GIF")
            return
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.c("text", 0.06))
        p.drawRoundedRect(box, t.round(10), t.round(10))
        if m.kind == "audio":
            at = sheet.voice.share(m.id) if sheet.voice is not None else 0.0
            playing = sheet.voice is not None and sheet.voice.playing == m.id
            p.setBrush(t.c("accent"))
            middle = QPointF(box.left() + 25, box.center().y())
            p.drawEllipse(middle, 16, 16)
            p.drawPixmap(QPointF(middle.x() - 8, middle.y() - 8), icons.pixmap("pause" if playing else "play", 16, QColor(t.on_accent)))
            self._wave(p, QRectF(box.left() + 52, box.top() + 10, box.width() - 108, box.height() - 20), f.get("wave") or [], at)
            p.setFont(theme.font(9))
            p.setPen(t.c("text_muted"))
            p.drawText(QRectF(box.right() - 54, box.top(), 44, box.height()), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, long((f.get("long") or 0) * (at if at else 1.0)))
            return
        p.drawPixmap(QPointF(box.left() + 14, box.center().y() - 10), icons.pixmap("clip", 20, t.c("text_muted")))
        p.setFont(theme.font(10))
        p.setPen(t.c("text"))
        p.drawText(QRectF(box.left() + 44, box.top() + 5, box.width() - 56, 20), VLEFT, QFontMetrics(p.font()).elidedText(f.get("name") or "", Qt.TextElideMode.ElideMiddle, round(box.width() - 56)))
        p.setFont(theme.font(8.8))
        p.setPen(t.c("text_muted"))
        p.drawText(QRectF(box.left() + 44, box.top() + 24, box.width() - 56, 18), VLEFT, size(f.get("size") or 0))

    @staticmethod
    def _tag(p: QPainter, box: QRectF, words: str) -> None:
        p.setFont(theme.font(8.4, QFont.Weight.DemiBold))
        wide = QFontMetrics(p.font()).horizontalAdvance(words) + 12
        tag = QRectF(box.right() - wide - 8, box.bottom() - 26, wide, 18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 160))
        p.drawRoundedRect(tag, 5, 5)
        p.setPen(QColor("#ffffff"))
        p.drawText(tag, Qt.AlignmentFlag.AlignCenter, words)

    @staticmethod
    def _wave(p: QPainter, box: QRectF, wave: list[int], share: float) -> None:
        t, bars = theme.current(), max(1, int(box.width() // 4))
        some = [wave[int(i * len(wave) / bars)] / 1024 for i in range(bars)] if wave else [0.12] * bars
        p.setPen(Qt.PenStyle.NoPen)
        for i, n in enumerate(some):
            tall = max(3.0, n * box.height())
            p.setBrush(t.c("accent") if i / bars < share else t.c("text", 0.32))
            p.drawRoundedRect(QRectF(box.left() + i * 4, box.center().y() - tall / 2, 2.4, tall), 1.2, 1.2)

    def _paint_poll(self, p: QPainter, m: Message) -> None:
        t, poll = theme.current(), m.poll
        shows = poll.get("over") or poll.get("open") and bool(poll.get("mine"))
        most = max((a["count"] for a in poll["answers"]), default=0)
        p.setFont(theme.font(11.5, QFont.Weight.DemiBold))
        p.setPen(t.c("text"))
        p.drawText(self.body, Qt.TextFlag.TextWordWrap, poll["asks"])
        r = t.round(8)
        for box, answer in self.options:
            mine = answer["id"] in (poll.get("mine") or [])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("text", 0.06))
            p.drawRoundedRect(box, r, r)
            if shows and poll["voted"]:
                path = QPainterPath()
                path.addRoundedRect(box, r, r)
                p.save()
                p.setClipPath(path, Qt.ClipOperation.IntersectClip)
                p.fillRect(QRectF(box.left(), box.top(), box.width() * answer["count"] / poll["voted"], box.height()), t.c("accent", 0.30 if answer["count"] == most else 0.16))
                p.restore()
            if mine:
                p.setPen(QPen(t.c("accent"), 1.4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(box.adjusted(0.7, 0.7, -0.7, -0.7), r, r)
            p.setPen(t.c("text"))
            p.setFont(theme.font(10))
            p.drawText(box.adjusted(12, 0, -60, 0), VLEFT, QFontMetrics(p.font()).elidedText(answer["words"], Qt.TextElideMode.ElideRight, round(box.width() - 74)))
            if shows:
                p.setPen(t.c("text_muted"))
                p.drawText(box.adjusted(0, 0, -12, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(answer["count"]))
        end = self.options[-1][0].bottom() if self.options else self.body.bottom()
        p.setFont(theme.font(8.8))
        p.setPen(t.c("text_faint"))
        p.drawText(QRectF(LEFT, end + 4, 400, 18), VLEFT, "  ·  ".join(filter(None, [many("chats_votes", poll["voted"]), tr("chats_poll_over") if poll.get("over") else tr("chats_poll_hidden") if not poll.get("open") else ""])))

    def _paint_thread(self, p: QPainter, m: Message) -> None:
        t, box = theme.current(), self.thread
        p.drawPixmap(QPointF(box.left(), box.center().y() - 8), icons.pixmap("thread", 16, t.c("accent")))
        p.setFont(theme.font(9.4, QFont.Weight.DemiBold))
        p.setPen(t.c("accent"))
        words = many("chats_answers", m.thread["count"])
        p.drawText(box.adjusted(22, 0, 0, 0), VLEFT, words)
        x = 22 + QFontMetrics(p.font()).horizontalAdvance(words) + 10
        p.setFont(theme.font(9.4))
        p.setPen(t.c("text" if m.thread.get("unread") else "text_muted"))
        p.drawText(box.adjusted(x, 0, 0, 0), VLEFT, QFontMetrics(p.font()).elidedText(in_one({**m.thread, "kind": "text"}, named=True), Qt.TextElideMode.ElideRight, round(box.width() - x)))


class Bar(QWidget):
    """What can be done with the message under the pointer."""

    def __init__(self, sheet: "Lines"):
        super().__init__(sheet.viewport())
        self.sheet, self.message = sheet, None
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 2, 3, 2)
        row.setSpacing(0)
        self.buttons = {}
        for what, icon, words in (("react", "smile", "chats_react"), ("reply", "reply", "chats_reply"), ("thread", "thread", "chats_thread"), ("edit", "pencil", "chats_edit"), ("more", "more", "chats_more")):
            one = self.buttons[what] = plain(IconButton(icon, tr(words), 28, 15))
            one.clicked.connect(lambda _=False, what=what, one=one: self.sheet.does.emit(what, self.message, one))
            row.addWidget(one)
        self.hide()

    def about(self, message: Message) -> None:
        self.message, can, good = message, self.sheet.account.can, message.kind not in ("deleted", "locked") and not message.status
        for what, on in (("react", "like" in can and good), ("reply", "reply" in can and good), ("thread", "thread" in can and good and not self.sheet.view.thread), ("edit", "edit" in can and message.mine and good and message.kind in ("text", "emote", "notice")), ("more", True)):
            self.buttons[what].setVisible(on)
        self.adjustSize()

    def paintEvent(self, _):                                     # noqa: N802 – Qt
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(t.c("text", 0.14), 1))
        p.setBrush(t.c("elevated"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), t.round(8), t.round(8))


class Lines(QAbstractScrollArea):
    does = Signal(str, object, object)            # what, the message, and what it is about or where
    linked = Signal(str)
    older = Signal()                              # somebody has come near to the top
    newer = Signal()
    ended = Signal(bool)                          # whether the end is to be seen

    def __init__(self, hub, voice=None, parent=None):
        super().__init__(parent)
        self.hub, self.pictures, self.voice = hub, hub.pictures, voice
        self.view: View | None = None
        self.account = None
        self.lines: list[Line] = []
        self.chosen: tuple[str, int, int] | None = None      # what of a message is marked: whose, from, to
        self.dress = 0                                       # counts whenever the theme changes
        self.unfolded: set[str] = set()                      # what was one line for many, and has been pressed
        self._by: dict[str, Line] = {}
        self._over: Line | None = None
        self._from: tuple[Line, int] | None = None
        self._end, self._turn, self._flash = True, -1, ("", 0.0)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setMouseTracking(True)
        self.viewport().setAutoFillBackground(False)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAccessibleName(tr("chats_messages"))
        self.bar = Bar(self)
        self.verticalScrollBar().valueChanged.connect(self._moved)
        self.verticalScrollBar().setSingleStep(40)
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self._unflash)
        hub.came.connect(self.viewport().update)
        if voice is not None:
            voice.moved.connect(self.viewport().update)
        theme.on_change(self._dressed)
        self.destroyed.connect(lambda *_, f=self._dressed: theme.stop_watching(f))

    def file(self, message: Message, *, thumb: bool = False) -> str:
        much = (message.file or {}).get("size") or 0
        # What is on a server neither of them has anything to do with is only fetched when it is pressed: its owner would see who looks.
        return self.account.file(self.view.chat, message, thumb=thumb, wanted=not (message.file or {}).get("away") and (thumb or much < 12 << 20))

    # ── what is on it ──
    def show_view(self, view: View | None) -> None:
        if view is not self.view:
            self.view, self.account = view, view.chat.account if view is not None else None
            self.lines, self._by, self.chosen, self._end, self._turn, self._over = [], {}, None, True, -1, None
            self.bar.hide()
        self.refresh()

    def refresh(self) -> None:
        view = self.view
        if view is None or view.turn == self._turn:
            self.viewport().update()
            return
        self._turn = view.turn
        some, before = [], None
        first_new = self._first_new(view)
        for m in folded(view.messages, self.unfolded):
            if m.kind in QUIET and not happened(m):
                continue
            line = self._by.get(m.id) or Line(self, m)
            if m.kind != "event" or line.message.about != m.about:
                line.message = m
            line.day = day(m.time) if before is None or moment(before.time).date() != moment(m.time).date() else ""
            line.new = m.id == first_new
            line.joined = before is not None and before.who == m.who and before.kind not in QUIET and m.kind not in QUIET and m.time - before.time < TOGETHER and not line.day and not line.new and not m.answers
            line.seen = view.seen.get(m.id) or []
            some.append(line)
            before = m
        self.lines, self._by = some, {line.message.id: line for line in some}
        self._lay()

    def _first_new(self, view: View) -> str:
        """The first one nobody here had read when it was opened."""
        order = [m for m in view.messages if m.kind not in QUIET]
        at = next((i for i, m in enumerate(order) if m.id == view.own), -1)
        after = order[at + 1:] if at >= 0 else []
        return next((m.id for m in after if not m.mine), "") if after and not after[0].mine else ""

    def _lay(self) -> None:
        width, scroll = float(self.viewport().width()), self.verticalScrollBar()
        stays = next((line for line in self.lines if line.top + line.tall > scroll.value() and line.tall), None) if not self._end else None
        away = stays.top - scroll.value() if stays is not None else 0.0
        for line in self.lines:
            line.lay(width)
        whole = sum(line.tall for line in self.lines)
        y = max(8.0, self.viewport().height() - whole - 12)      # little is written at the foot, where the next will be
        for line in self.lines:
            line.top = y
            y += line.tall
        tall = y + 12
        scroll.blockSignals(True)
        scroll.setPageStep(self.viewport().height())
        scroll.setRange(0, max(0, round(tall - self.viewport().height())))
        scroll.setValue(scroll.maximum() if self._end else round(stays.top - away) if stays is not None else scroll.value())
        scroll.blockSignals(False)
        self._place_bar()
        self.viewport().update()

    def _dressed(self, *_) -> None:
        self.dress += 1
        self._lay()

    def to_end(self) -> None:
        self._end = True
        self.verticalScrollBar().setValue(self.verticalScrollBar().maximum())
        self.ended.emit(True)

    @property
    def at_end(self) -> bool:
        return self._end

    def goto(self, id: str) -> bool:
        """Show one that is on the page, and have it light up."""
        line = self._by.get(id)
        if line is None:
            return False
        self._end = False
        self.verticalScrollBar().setValue(round(line.top - self.viewport().height() / 3))
        self._flash = (id, 1.0)
        self._later.start(1400)
        self.viewport().update()
        return True

    def _unflash(self) -> None:
        self._flash = ("", 0.0)
        self.viewport().update()

    def _moved(self, at: int) -> None:
        scroll = self.verticalScrollBar()
        end = at >= scroll.maximum() - 24
        if end != self._end:
            self._end = end
            self.ended.emit(end)
        if self.view is not None:
            if at < 500 and self.view.more and not self.view.busy:
                self.older.emit()
            if end and not self.view.live and not self.view.busy:
                self.newer.emit()
        self._place_bar()
        self.viewport().update()

    # ── painting ──
    def paintEvent(self, _):                                     # noqa: N802 – Qt
        p = QPainter(self.viewport())
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        at, tall, width = self.verticalScrollBar().value(), self.viewport().height(), float(self.viewport().width())
        for line in self.lines:
            if line.top + line.tall < at or line.top > at + tall:
                continue
            p.save()
            p.translate(0, line.top - at)
            if line.message.id == self._flash[0]:
                p.fillRect(QRectF(0, line.head, width, line.tall - line.head), theme.color("accent", 0.14))
            line.paint(p, width, line is self._over)
            p.restore()

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self._lay()

    # ── the pointer ──
    def _at(self, pos: QPoint) -> tuple[Line | None, QPointF]:
        y = pos.y() + self.verticalScrollBar().value()
        line = next((one for one in self.lines if one.top <= y < one.top + one.tall), None)
        return line, QPointF(pos.x(), y - line.top) if line is not None else QPointF()

    def _spot(self, line: Line | None, at: QPointF) -> tuple[str, object, QRectF] | None:
        if line is None:
            return None
        if line.doc is not None and line.body.contains(at):
            href = line.doc.documentLayout().anchorAt(at - line.body.topLeft())
            if href:
                return "link", href, line.body
        return next(((what, about, box) for box, what, about in line.spots if box.contains(at)), None)

    def _place_bar(self) -> None:
        line = self._over
        if line is None or line not in self.lines or line.message.kind in QUIET or self._from is not None:
            self.bar.hide()
            return
        self.bar.about(line.message)
        top = round(line.top + line.head - self.verticalScrollBar().value()) - (12 if line.joined else 4)
        self.bar.move(self.viewport().width() - self.bar.width() - EDGE, max(2, top))
        self.bar.show()
        self.bar.raise_()

    def viewportEvent(self, e):                                  # noqa: N802
        if e.type() == QEvent.Type.Leave and not self.bar.underMouse():
            self._over = None
            self._place_bar()
            self.viewport().update()
        elif e.type() == QEvent.Type.ToolTip:
            line, at = self._at(e.pos())
            found = self._spot(line, at)
            words = shield(line.message)[1] if line is not None and line.message.shield and line.signed.contains(at) else "\n".join(found[1]["who"]) if found and found[0] == "like" else found[1] if found and found[0] == "link" and not found[1].startswith("spoiler:") else moment(line.message.time).strftime("%c") if line is not None and at.x() < LEFT + 260 and at.y() < line.head + 30 and not line.joined else ""
            QToolTip.showText(e.globalPos(), words, self) if words else QToolTip.hideText()
            return True
        return super().viewportEvent(e)

    def mouseMoveEvent(self, e):                                 # noqa: N802
        line, at = self._at(e.position().toPoint())
        if self._from is not None:
            begun, start = self._from
            spot = QPointF(e.position().x(), e.position().y() + self.verticalScrollBar().value() - begun.top) - begun.body.topLeft()
            end = begun.doc.documentLayout().hitTest(spot, Qt.HitTestAccuracy.FuzzyHit)
            if end >= 0:
                self.chosen = (begun.message.id, *sorted((start, end)))
                self.viewport().update()
            return
        if line is not self._over:
            self._over = line
            self._place_bar()
            self.viewport().update()
        found = self._spot(line, at)
        words = line is not None and line.doc is not None and line.body.contains(at)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if found else Qt.CursorShape.IBeamCursor if words else Qt.CursorShape.ArrowCursor)

    def mousePressEvent(self, e):                                # noqa: N802
        line, at = self._at(e.position().toPoint())
        if e.button() == Qt.MouseButton.RightButton:
            if line is not None and line.message.kind not in QUIET:
                self.does.emit("more", line.message, e.globalPosition().toPoint())
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self.chosen = None
        found = self._spot(line, at)
        if found is None:
            if line is not None and line.doc is not None and line.body.adjusted(-6, -4, 6, 4).contains(at):
                self._from = (line, max(0, line.doc.documentLayout().hitTest(at - line.body.topLeft(), Qt.HitTestAccuracy.FuzzyHit)))
                self.bar.hide()
            elif line is not None and not line.joined and QRectF(LEFT - FACE - 12, line.head + 8, FACE + 200, 24).contains(at):
                self.does.emit("who", line.message, None)
            self.viewport().update()
            return
        what, about, _box = found
        if what == "link" and str(about).startswith("spoiler:"):
            line.shown.add(str(about))
            self._lay()
        elif what == "link":
            self.linked.emit(str(about))
        elif what == "unfold":
            self.unfolded.add(str(about))
            self._turn = -1
            self.refresh()
        elif what == "goto":
            self.does.emit("goto", line.message, about)
        else:
            self.does.emit(what, line.message, about)

    def mouseReleaseEvent(self, _):                              # noqa: N802
        self._from = None

    def mouseDoubleClickEvent(self, e):                          # noqa: N802
        line, at = self._at(e.position().toPoint())
        if line is not None and line.doc is not None and line.body.contains(at) and self._spot(line, at) is None:
            cursor = QTextCursor(line.doc)
            cursor.setPosition(max(0, line.doc.documentLayout().hitTest(at - line.body.topLeft(), Qt.HitTestAccuracy.FuzzyHit)))
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
            self.chosen = (line.message.id, cursor.selectionStart(), cursor.selectionEnd())
            self.viewport().update()

    def marked(self) -> str:
        """What is marked, as plain words."""
        if self.chosen is None or (line := self._by.get(self.chosen[0])) is None or line.doc is None:
            return ""
        cursor = QTextCursor(line.doc)
        cursor.setPosition(self.chosen[1])
        cursor.setPosition(self.chosen[2], QTextCursor.MoveMode.KeepAnchor)
        return cursor.selection().toPlainText()

    def keyPressEvent(self, e):                                  # noqa: N802
        if e.matches(e.StandardKey.Copy) if hasattr(e, "StandardKey") else e.key() == Qt.Key.Key_C and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if words := self.marked():
                QGuiApplication.clipboard().setText(words)
            return
        if e.key() == Qt.Key.Key_End:
            return self.to_end()
        super().keyPressEvent(e)


__all__ = ["Lines", "QUIET"]
