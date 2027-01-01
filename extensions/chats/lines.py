"""What was written, painted: one line under the other, with pictures, answers, signs and polls. Only what is to be seen is painted."""

from __future__ import annotations

import html as _html
import math
import re
import time
from urllib.parse import unquote

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAbstractTextDocumentLayout, QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPalette, QPen, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QAbstractScrollArea, QHBoxLayout, QToolTip, QWidget

from playrax.api import icons, theme, tr
from playrax.api.ui import IconButton

from .composer import plain
from .model import Message, View
from .pictures import colour_of, face
from .round import Pulse
from .words import clock, day, folded, happened, line as in_one, linked, locked, long, many, moment, shield, signs_only, size
from playrax.api import clock as clocks

LEFT, FACE, EDGE, WIDEST = 64, 38, 22, 760
#: With one line for each message: how wide the time before it is, and what lies between time, name and words.
TIME, BETWEEN = 44.0, 12.0
#: Of what is said in bubbles: how wide one gets, what is round the words in it, how large a face is, and how wide all of it gets on a large screen.
MOST, PAD, SMALL, COLUMN = 560.0, 13.0, 32.0, 1040.0
#: How much room somebody who is typing has at the foot, and the sign beside one's own that says how far it has got.
TYPES, SENT = 46.0, 15.0
PICTURE, STICKER, BAR = QSize(420, 300), 150, 320
#: Written by the same person within this many milliseconds is one thing.
TOGETHER = 5 * 60_000
VLEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
QUIET = ("event", "call")
#: What is not right with a message in a way that is said in words under it. The rest is a small sign beside it, which says so when it is pointed at.
SERIOUS = ("open", "5", "7", "8")


def wheel(p: QPainter, middle: QPointF, size: float, colour: QColor, thick: float) -> None:
    """Something is on its way. Whoever paints it has to go on doing so."""
    at = time.monotonic()
    p.setPen(QPen(colour, thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(QRectF(middle.x() - size / 2, middle.y() - size / 2, size, size), round(-at * 360 % 360 * 16), 250 * 16)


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
        self.left = float(LEFT)                          # where what was written begins
        self.followed = False                            # the next one is by the same person as well
        self.own = False                                 # it is in a bubble on the right
        self.bare = False                                # there is no bubble round it: a picture is its own
        self.bubble, self.name, self.tail, self.face = QRectF(), QRectF(), QRectF(), QRectF()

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
        speaks, compact = self.sheet.speaks, self.sheet.compact
        key = (width, self.joined, self.followed, self.new, self.day, self.sheet.dress, len(self.shown), id(m), bool(self.seen), speaks, compact)
        if key == self._for:
            return
        self._for = key
        self.spots, self.likes, self.options = [], [], []
        self.own, self.bubble, self.name, self.tail, self.face = speaks and m.mine, QRectF(), QRectF(), QRectF(), QRectF()
        self.left = float(LEFT if not speaks or not self.sheet.alone and self.sheet.faces else EDGE)
        nick = min(140.0, max(80.0, width * 0.17))
        if compact:
            self.left = EDGE + TIME + nick + 2 * BETWEEN
        room, y = max(120.0, min(980.0 if compact else WIDEST, width - self.left - EDGE)), 0.0
        y += 26 if self.new else 0
        y += 36 if self.day else 0
        self.head = y
        self.doc, self.media, self.answer, self.foot, self.thread = None, QRectF(), QRectF(), QRectF(), QRectF()
        if m.kind in QUIET:
            self.tall = y + (21 if compact else 26)
            if (m.about or {}).get("what") == "several":
                self.spots.append((QRectF(0 if speaks else self.left, y, width if speaks else room, 26), "unfold", m.about["of"]))
            return
        if speaks:
            self._lay_bubble(width, y)
            return
        y += (1 if self.joined else 5) if compact else 3 if self.joined else 32
        if m.answers:
            self.answer = QRectF(self.left, y, room, 22)
            self.spots.append((self.answer, "goto", m.answers.get("id")))
            y += 25
        if compact:
            self.name = QRectF(EDGE + TIME + BETWEEN, y, nick, 19)
            if not self.joined:
                self.spots.append((self.name, "who", None))
        if self._write():
            doc = self.doc
            doc.setTextWidth(room)
            self.body = QRectF(self.left, y, room, doc.size().height())
            y = self.body.bottom() + 1
        if m.file:
            self.media = QRectF(self.left, y + 3, *self._size_of(m, room))
            self.spots.append((self.media, "file", None))
            y = self.media.bottom() + 5
        if m.poll:
            y = self._lay_poll(m, y, min(room, 480.0))
        if self.foots():
            self.foot = QRectF(self.left, y, room, 18)
            if m.status == "failed":
                self.spots.append((self.foot, "failed", None))
            y += 18
        if m.likes:
            x, small = float(self.left), QFontMetrics(theme.font(9.8))
            y += 4
            for like in m.likes:
                wide = small.horizontalAdvance(f"{like['key']}  {like['count']}") + 18
                if x + wide > self.left + room:
                    x, y = float(self.left), y + 28
                box = QRectF(x, y, wide, 24)
                self.likes.append((box, like))
                self.spots.append((box, "like", like))
                x += wide + 6
            y += 28
        if m.thread:
            self.thread = QRectF(self.left, y + 2, room, 26)
            self.spots.append((self.thread, "thread", None))
            y += 30
        self.tall = y + 2

    def _write(self) -> bool:
        """Have what was written as something that can be laid out. ``False`` when nothing was."""
        m, t = self.message, theme.current()
        words = self.words() if m.text or m.kind in ("deleted", "locked", "place") else ""
        if not words or m.kind in ("poll", "sticker"):
            return False
        ground = self.ground()
        doc = self.doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(theme.font(26 if m.kind == "text" and signs_only(m.text) else 10.6))
        link = f"color: {t.c('text').name()}; text-decoration: underline;" if self.own else f"color: {t.c('accent').name()}; text-decoration: none;"
        doc.setDefaultStyleSheet(f"a {{ {link} }} pre, code {{ font-family: '{theme.font(10, mono=True).family()}'; background-color: {theme.mix(ground, t.c('text'), 0.10).name()}; }} "
                                 f"blockquote {{ margin-left: 12px; color: {t.c('text_muted').name()}; }} p {{ margin: 0 0 4px 0; }}")
        doc.setHtml(words)
        return True

    # ── in a bubble ──
    def ground(self) -> QColor:
        """What is behind the words."""
        t = theme.current()
        if not self.sheet.speaks:
            return t.c("base")
        return theme.mix(t.c("base"), t.c("accent"), 0.44 if t.dark else 0.24) if self.own else theme.mix(t.c("base"), t.c("text"), 0.085 if t.dark else 0.065)

    def tail_words(self) -> str:
        m = self.message
        return "  ·  ".join(filter(None, [tr("chats_pinned") if m.pinned else "", tr("chats_edited") if m.edited else "", clock(m.time)]))

    def _move(self, by: float, since: int = 0) -> None:
        """All of it so far to the side. ``since`` is which of the places to press are meant."""
        for part in ("bubble", "name", "tail", "answer", "body", "media"):
            box = getattr(self, part)
            if not box.isEmpty():
                setattr(self, part, box.translated(by, 0))
        self.options = [(box.translated(by, 0), answer) for box, answer in self.options]
        self.spots = [*self.spots[:since], *((box.translated(by, 0), what, about) for box, what, about in self.spots[since:])]

    def _lay_bubble(self, width: float, y: float) -> None:
        m, left, right = self.message, self.left, width - EDGE
        room = max(120.0, min(MOST, (right - left) * (0.92 if width < 620 else 0.80)) - 2 * PAD)
        small, tiny = QFontMetrics(theme.font(9.8, QFont.Weight.DemiBold)), QFontMetrics(theme.font(8.2))
        written = self._write()
        self.bare = not m.answers and not m.poll and (bool(m.file) and not written or written and m.kind == "text" and signs_only(m.text))
        named = not self.own and not self.sheet.alone and not self.joined
        y += 2 if self.joined else 9
        begun, x, wide = y, left if self.bare else left + PAD, 0.0
        y += 0 if self.bare else 7
        if named:
            wide = min(room, small.horizontalAdvance(m.name))
            self.name = QRectF(x, y, wide, 18)
            self.spots.append((self.name, "who", None))
            y += 20
        if m.answers:
            quoted = max(small.horizontalAdvance(m.answers.get("name") or ""), QFontMetrics(theme.font(9.4)).horizontalAdvance(in_one(m.answers) or "")) + 24
            self.answer = QRectF(x, y + 1, room, 40)
            self.spots.append((self.answer, "goto", m.answers.get("id")))
            wide, y = max(wide, min(room, quoted)), y + 46
        end = tiny.horizontalAdvance(self.tail_words()) + (17 if m.shield else 0) + (SENT if self.own else 0)
        beside = False                                   # whether when it was has room behind the last words
        if written:
            doc = self.doc
            doc.setTextWidth(room)
            wide = max(wide, min(room, math.ceil(doc.idealWidth()) + 1))
            last = doc.lastBlock().layout()
            reach = last.lineAt(last.lineCount() - 1).naturalTextWidth() if last.lineCount() else room
            beside = not self.bare and not m.file and doc.blockCount() == 1 and reach + 14 + end <= room
            wide = max(wide, reach + 14 + end if beside else 0)
            doc.setTextWidth(wide)
            self.body = QRectF(x, y, wide, doc.size().height())
            y = self.body.bottom()
        if m.file:
            size = self._size_of(m, room)
            self.media = QRectF(x, y + (5 if written else 0), *size)
            self.spots.append((self.media, "file", None))
            wide, y = max(wide, size[0]), self.media.bottom() + (4 if written else 0)
        if m.poll:
            y = self._lay_poll(m, y, min(room, 380.0), x) - 18
            wide = max(wide, min(room, 380.0))
        if not beside:
            y += 16 if not self.bare else 18
            wide = max(wide, end)
        if not self.answer.isEmpty():
            self.answer.setWidth(wide)
            self.spots = [(self.answer, what, about) if what == "goto" else (box, what, about) for box, what, about in self.spots]
        tail_y = y - (15 if beside else 16)
        self.tail = QRectF(x + wide - end, tail_y, end, 16) if not self.bare or self.own else QRectF(x, tail_y, end, 16)
        y += 0 if self.bare else 7
        self.bubble = QRectF(left, begun, wide + (0 if self.bare else 2 * PAD), y - begun)
        if self.own:
            self._move(right - self.bubble.right())
        elif not self.sheet.alone and not self.followed and self.sheet.faces:
            foot = self.bubble.bottom() - (18 if self.bare else 0)
            self.face = QRectF(left - SMALL - 11, max(begun, foot - SMALL), SMALL, SMALL)
            self.spots.append((self.face, "who", None))
        begins = self.bubble.left()
        wrong = [words for words, colour in self.foots() if colour == "danger"]
        if wrong:
            across = QFontMetrics(theme.font(8.6)).horizontalAdvance("  ".join(wrong)) + 14 * len(wrong)
            self.foot = QRectF(right - across if self.own else begins, y + 2, across, 18)
            if m.status == "failed":
                self.spots.append((self.foot, "failed", None))
            y += 20
        if m.likes:
            y, first, letters, x = y + 4, len(self.likes), QFontMetrics(theme.font(9.8)), begins if not self.own else 0.0
            begun_x, most = x, max(160.0, room)
            for like in m.likes:
                across = letters.horizontalAdvance(f"{like['key']}  {like['count']}") + 18
                if x > begun_x and x + across > begun_x + most:
                    x, y = begun_x, y + 27
                self.likes.append((QRectF(x, y, across, 24), like))
                x += across + 5
            by = right - max(box.right() for box, _l in self.likes[first:]) if self.own else 0.0
            self.likes = [(box.translated(by, 0), like) for box, like in self.likes]
            self.spots += [(box, "like", like) for box, like in self.likes]
            y += 26
        if m.thread:
            across = min(room, 340.0)
            self.thread = QRectF(right - across if self.own else begins, y + 3, across, 26)
            self.spots.append((self.thread, "thread", None))
            y += 31
        self.tall = y + (20 if self.seen else 1)

    def _corners(self, box: QRectF) -> QPainterPath:
        """Round, and less so where the same person goes on speaking."""
        r = theme.current().round(16)
        r = min(r, box.height() / 2)
        near = min(r, 5.0)
        up, down = near if self.joined else r, near if self.followed else r
        a, b, c, d = (r, up, down, r) if self.own else (up, r, r, down)          # from the top left, with the clock
        path = QPainterPath(QPointF(box.left() + a, box.top()))
        path.lineTo(box.right() - b, box.top())
        path.arcTo(QRectF(box.right() - 2 * b, box.top(), 2 * b, 2 * b), 90, -90)
        path.lineTo(box.right(), box.bottom() - c)
        path.arcTo(QRectF(box.right() - 2 * c, box.bottom() - 2 * c, 2 * c, 2 * c), 0, -90)
        path.lineTo(box.left() + d, box.bottom())
        path.arcTo(QRectF(box.left(), box.bottom() - 2 * d, 2 * d, 2 * d), 270, -90)
        path.lineTo(box.left(), box.top() + a)
        path.arcTo(QRectF(box.left(), box.top(), 2 * a, 2 * a), 180, -90)
        path.closeSubpath()
        return path

    def _middle(self, p: QPainter, y: float, width: float, words: str, ink: QColor, ground: QColor | None = None) -> QRectF:
        """A few words in the middle, on a pill where there is a colour for one."""
        across = p.fontMetrics().horizontalAdvance(words) + 24
        box = QRectF((width - across) / 2, y, across, 24)
        if ground is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(ground)
            p.drawRoundedRect(box, min(12.0, theme.current().round(12)), min(12.0, theme.current().round(12)))
        p.setPen(ink)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, words)
        return box

    def _paint_bubble(self, p: QPainter, width: float, over: bool) -> None:
        m, t, y = self.message, theme.current(), 0.0
        if self.new:
            p.setFont(theme.font(8.8, QFont.Weight.DemiBold))
            p.setPen(QPen(t.c("accent", 0.55), 1))
            p.drawLine(QPointF(EDGE, 13), QPointF(width - EDGE, 13))
            self._middle(p, 1, width, tr("chats_new"), QColor(t.on_accent), t.c("accent"))
            y += 26
        if self.day:
            p.setFont(theme.font(8.8, QFont.Weight.DemiBold))
            self._middle(p, y + 8, width, self.day, t.c("text_muted"), theme.mix(t.c("base"), t.c("text"), 0.06))
            y += 36
        if m.kind in QUIET:
            several = (m.about or {}).get("what") == "several"
            p.setFont(theme.font(8.8))
            words = p.fontMetrics().elidedText(happened(m) if several else f"{happened(m)}  ·  {clock(m.time)}", Qt.TextElideMode.ElideRight, round(width - 120))
            box = self._middle(p, y + 1, width, words, t.c("text_muted" if m.kind == "call" else "text_faint"))
            if m.kind == "call" or several:
                p.drawPixmap(QPointF(box.left() - 6, y + 7), icons.pixmap("phone" if m.kind == "call" else "chevron_right", 12, t.c("text_faint")))
            return
        if m.status == "sending":
            p.setOpacity(0.72)
        if not self.face.isEmpty():
            face(p, self.face, self.sheet.pictures, self.sheet.account.picture(m.picture) if m.picture else "", m.name)
        if not self.bare:
            ground = self.ground()
            p.fillPath(self._corners(self.bubble), theme.mix(ground, t.c("text"), 0.05) if over else ground)
        if not self.name.isEmpty():
            p.setFont(theme.font(9.8, QFont.Weight.DemiBold))
            p.setPen(theme.mix(colour_of(m.name), t.c("text"), 0.42))
            p.drawText(self.name.adjusted(0, 0, 4, 0), VLEFT, p.fontMetrics().elidedText(m.name, Qt.TextElideMode.ElideRight, round(self.name.width()) + 2))
        if m.answers:
            self._paint_quote(p)
        if self.doc is not None:
            self._paint_words(p)
        if m.file:
            self._paint_file(p, m)
        if m.poll:
            self._paint_poll(p, m)
        p.setFont(theme.font(8.2))
        p.setPen(t.c("text", 0.52))
        p.drawText(self.tail.adjusted(0, 0, -SENT if self.own else 0, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self.tail_words())
        if self.own:
            self._paint_sent(p)
        if m.shield:
            self._sign(p, self.tail.left(), self.tail.top() + 1.5)
        if not self.foot.isEmpty():
            p.setFont(theme.font(8.6))
            p.setPen(t.c("danger"))
            p.drawText(self.foot, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter if self.own else VLEFT, "  ".join(words for words, colour in self.foots() if colour == "danger"))
        self._paint_likes(p)
        if m.thread:
            self._paint_thread(p, m)
        p.setOpacity(1.0)
        self._paint_seen(p, width)

    def _paint_sent(self, p: QPainter) -> None:
        """How far it has got: a wheel while it is on its way, a tick once the server has it, and a cross when it never will."""
        middle, t = QPointF(self.tail.right() - 5.5, self.tail.center().y() + 0.5), theme.current()
        if self.message.status == "sending":
            wheel(p, middle, 9.5, t.c("text", 0.75), 1.5)
        else:
            wrong = self.message.status == "failed"
            p.drawPixmap(QPointF(middle.x() - 5.5, middle.y() - 5.5), icons.pixmap("close" if wrong else "check", 11, t.c("danger") if wrong else t.c("text", 0.6)))

    def _paint_quote(self, p: QPainter) -> None:
        """What it answers, in a box of its own: whose it was, and what."""
        said, t, box = self.message.answers, theme.current(), self.answer
        name = said.get("name") or ""
        path = QPainterPath()
        path.addRoundedRect(box, t.round(7), t.round(7))
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        p.fillRect(box, t.c("text", 0.085))
        ink = theme.mix(colour_of(name), t.c("text"), 0.42) if name else t.c("text_muted")
        p.fillRect(QRectF(box.left(), box.top(), 3, box.height()), ink)
        p.restore()
        p.setFont(theme.font(8.8, QFont.Weight.DemiBold))
        p.setPen(ink)
        p.drawText(QRectF(box.left() + 12, box.top() + 3, box.width() - 20, 17), VLEFT, p.fontMetrics().elidedText(name or "…", Qt.TextElideMode.ElideRight, round(box.width() - 20)))
        p.setFont(theme.font(9.2))
        p.setPen(t.c("text_muted"))
        p.drawText(QRectF(box.left() + 12, box.top() + 19, box.width() - 20, 18), VLEFT, p.fontMetrics().elidedText(in_one(said) if name else "", Qt.TextElideMode.ElideRight, round(box.width() - 20)))

    def _paint_likes(self, p: QPainter) -> None:
        t = theme.current()
        for box, like in self.likes:
            mine = bool(like.get("mine"))
            p.setPen(QPen(t.c("accent"), 1.2) if mine else Qt.PenStyle.NoPen)
            p.setBrush(t.c("accent", 0.16) if mine else t.c("text", 0.075))
            p.drawRoundedRect(box, min(12, t.round(12)), min(12, t.round(12)))
            p.setPen(t.c("text"))
            p.setFont(theme.font(9.8))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, f"{like['key']}  {like['count']}")

    def _paint_seen(self, p: QPainter, width: float) -> None:
        for i, one in enumerate(self.seen[:6]):
            face(p, QRectF(width - EDGE - 16 - i * 13, self.tall - 19, 16, 16), self.sheet.pictures, self.sheet.account.picture(one.get("picture") or "") if one.get("picture") else "", one.get("name") or "?")

    @staticmethod
    def _size_of(m: Message, room: float) -> tuple[float, float]:
        f = m.file
        if m.kind in ("image", "video", "sticker"):
            most = QSize(STICKER, STICKER) if m.kind == "sticker" else QSize(round(min(PICTURE.width(), room)), PICTURE.height())
            own = QSize(f.get("wide") or 320, f.get("tall") or 200)
            own = own.scaled(most, Qt.AspectRatioMode.KeepAspectRatio) if own.width() > most.width() or own.height() > most.height() else own
            return max(60, own.width()), max(40, own.height())
        return min(room, BAR), 48

    def _lay_poll(self, m: Message, y: float, room: float, left: float | None = None) -> float:
        left = self.left if left is None else left
        tall = QFontMetrics(theme.font(11.5, QFont.Weight.DemiBold)).boundingRect(0, 0, round(room), 400, Qt.TextFlag.TextWordWrap, m.poll["asks"]).height()
        self.body = QRectF(left, y, room, tall)
        y += tall + 8
        for answer in m.poll["answers"]:
            box = QRectF(left, y, room, 34)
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
    def _paint_compact(self, p: QPainter, over: bool) -> None:
        """The time, whose it was, and the words, beside each other: the name only where another begins to speak."""
        m, t = self.message, theme.current()
        top = self.name.top()
        if m.meant:                                           # it names whoever is reading
            lit = QRectF(EDGE - 8, self.answer.top() if not self.answer.isEmpty() else top, self.left + self.body.width() - EDGE + 16, self.tall - (self.answer.top() if not self.answer.isEmpty() else top) - 2)
            p.fillRect(lit, t.c("accent", 0.11))
            p.fillRect(QRectF(lit.left(), lit.top(), 3, lit.height()), t.c("accent"))
        p.setFont(theme.font(8.6))
        if not self.joined or over:
            p.setPen(t.c("text_faint"))
            p.drawText(QRectF(EDGE, top, TIME, 19), VLEFT, clock(m.time))
        if not self.joined:
            font = theme.font(10.2, QFont.Weight.DemiBold)
            p.setFont(font)
            p.setPen(theme.mix(colour_of(m.name), t.c("text"), 0.42))
            said = "*" if m.kind == "emote" else m.name
            p.drawText(self.name, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, QFontMetrics(font).elidedText(said, Qt.TextElideMode.ElideRight, round(self.name.width())))
        if m.shield:
            self._sign(p, self.left - BETWEEN - 2, top + 3)

    def paint(self, p: QPainter, width: float, over: bool) -> None:
        if self.sheet.speaks:
            self._paint_bubble(p, width, over)
            return
        compact = self.sheet.compact
        m, t, y = self.message, theme.current(), 0.0
        if self.new:
            p.setPen(QPen(t.c("accent", 0.7), 1))
            p.drawLine(QPointF(self.left, 13), QPointF(width - EDGE - 60, 13))
            p.setPen(t.c("accent"))
            p.setFont(theme.font(8.8, QFont.Weight.DemiBold))
            p.drawText(QRectF(0, 0, width - EDGE, 26), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, tr("chats_new"))
            y += 26
        if self.day:
            p.setPen(t.c("text_muted"))
            p.setFont(theme.font(9.2, QFont.Weight.DemiBold))
            p.drawText(QRectF(self.left, y + 6, width - self.left - EDGE, 28), VLEFT, self.day)
            y += 36
        if over and m.kind not in QUIET:
            gap = 0 if self.joined or compact else 6
            p.fillRect(QRectF(0, self.head + gap, width, self.tall - self.head - gap), t.c("text", 0.035))
        if m.kind in QUIET:
            self._paint_quiet(p, y, width)
            return
        if m.status == "sending":
            p.setOpacity(0.55)
        if compact:
            self._paint_compact(p, over)
        elif not self.joined:
            face(p, QRectF(self.left - FACE - 12, y + 10, FACE, FACE), self.sheet.pictures, self.sheet.account.picture(m.picture) if m.picture else "", m.name)
            font = theme.font(10.4, QFont.Weight.DemiBold)
            p.setFont(font)
            p.setPen(theme.mix(colour_of(m.name), t.c("text"), 0.45))
            name = QFontMetrics(font).elidedText(m.name, Qt.TextElideMode.ElideRight, round(width - self.left - EDGE - 120))
            p.drawText(QRectF(self.left, y + 9, width, 20), VLEFT, name)
            wide = QFontMetrics(font).horizontalAdvance(name)
            p.setFont(theme.font(8.8))
            p.setPen(t.c("text_faint"))
            said = clock(m.time)
            p.drawText(QRectF(self.left + wide + 9, y + 10, 200, 20), VLEFT, said)
            if m.shield:
                self._sign(p, self.left + wide + 17 + QFontMetrics(p.font()).horizontalAdvance(said), y + 13)
        elif m.shield and not over:
            self._sign(p, self.left - 28, y + 5)
        elif over:
            p.setFont(theme.font(8.2))
            p.setPen(t.c("text_faint"))
            p.drawText(QRectF(0, y + 2, self.left - 12, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, clock(m.time))
        if m.status == "sending":
            p.setOpacity(1.0)
            wheel(p, QPointF(self.left - (BETWEEN / 2 if compact else 20), self.tall - 12), 9 if compact else 11, t.c("text_muted"), 1.6)
            p.setOpacity(0.55)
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
        self._paint_likes(p)
        if m.thread:
            self._paint_thread(p, m)
        p.setOpacity(1.0)
        self._paint_seen(p, width)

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
            p.drawPixmap(QPointF(self.left - 26, y + 6), icons_)
        several = (m.about or {}).get("what") == "several"
        if several:
            p.drawPixmap(QPointF(self.left - 22, y + 8 - (2 if self.sheet.compact else 0)), icons.pixmap("chevron_right", 10, t.c("text_faint")))
        p.drawText(QRectF(self.left, y - (2 if self.sheet.compact else 0), width - self.left - EDGE - 60, 26), VLEFT, QFontMetrics(p.font()).elidedText(happened(m) if several else f"{happened(m)}   {clock(m.time)}", Qt.TextElideMode.ElideRight, round(width - self.left - EDGE - 60)))

    def _paint_answer(self, p: QPainter) -> None:
        m, t, box = self.message, theme.current(), self.answer
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.c("text", 0.28))
        if self.sheet.compact:
            p.drawPixmap(QPointF(box.left() - 17, box.top() + 5), icons.pixmap("reply", 12, t.c("text_faint")))
        else:
            p.drawRoundedRect(QRectF(box.left(), box.top() + 2, 3, box.height() - 4), 1.5, 1.5)
        p.setFont(theme.font(9.4))
        p.setPen(t.c("text_muted"))
        said = in_one(m.answers, named=True) if m.answers.get("name") else "…"
        inset = 0 if self.sheet.compact else 11
        p.drawText(box.adjusted(inset, 0, 0, 0), VLEFT, QFontMetrics(p.font()).elidedText(said, Qt.TextElideMode.ElideRight, round(box.width() - inset - 1)))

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
        p.setBrush(self.ground() if self.bare and sheet.speaks else t.c("text", 0.06))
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
        p.drawText(QRectF(self.body.left(), end + 4, 400, 18), VLEFT, "  ·  ".join(filter(None, [many("chats_votes", poll["voted"]), tr("chats_poll_over") if poll.get("over") else tr("chats_poll_hidden") if not poll.get("open") else ""])))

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
        self.look = ""                                       # "bubbles" or "lines", or what the service has
        self._off = 0.0                                      # how far all of it is from the left, on a wide screen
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
        self._pulse = Pulse(self, self.viewport().update)    # for what is being sent, and for somebody who types
        self._held: Line | None = None                       # its menu is open: it stays as it was when that was asked for
        hub.came.connect(self.viewport().update)
        if voice is not None:
            voice.moved.connect(self.viewport().update)
        theme.on_change(self._dressed)
        self.destroyed.connect(lambda *_, f=self._dressed: theme.stop_watching(f))

    @property
    def typing(self) -> list[str]:
        return self.view.typing if self.view is not None and self.view.live else []

    def hold(self, message: Message | None) -> None:
        """Leave a message lit, with its buttons, for as long as something that belongs to it is open."""
        self._held = self._by.get(message.id) if message is not None else None
        if self._held is not None:
            self._over = self._held
        elif not self.underMouse():
            self._over = None
        self._place_bar()
        self.viewport().update()

    @property
    def _look(self) -> str:
        return self.look or getattr(self.account, "look", "bubbles")

    @property
    def speaks(self) -> bool:
        """Whether everybody has bubbles, with one's own on the right."""
        return self._look not in ("lines", "compact")

    @property
    def faces(self) -> bool:
        return getattr(self.account, "faces", True)

    @property
    def compact(self) -> bool:
        """One line for each. Where nobody has a picture there is nothing else for lines to be."""
        return self._look == "compact" or self._look == "lines" and not self.faces

    @property
    def alone(self) -> bool:
        """Two people have nobody else to be told apart from."""
        return self.view is not None and self.view.chat.kind == "person"

    def set_look(self, look: str) -> None:
        if look != self.look:
            self.look = look
            self._lay()

    def file(self, message: Message, *, thumb: bool = False) -> str:
        much = (message.file or {}).get("size") or 0
        # What is on a server neither of them has anything to do with is only fetched when it is pressed: its owner would see who looks.
        return self.account.file(self.view.chat, message, thumb=thumb, wanted=not (message.file or {}).get("away") and (thumb or much < 12 << 20))

    # ── what is on it ──
    def show_view(self, view: View | None) -> None:
        if view is not self.view:
            self.view, self.account = view, view.chat.account if view is not None else None
            self.lines, self._by, self.chosen, self._end, self._turn, self._over, self._held = [], {}, None, True, -1, None, None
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
            line.followed = False
            if line.joined:
                some[-1].followed = True
            some.append(line)
            before = m
        self.lines, self._by = some, {line.message.id: line for line in some}
        self._pulse.want(bool(self.typing) or any(line.message.status == "sending" for line in some))
        self._lay()

    def _first_new(self, view: View) -> str:
        """The first one nobody here had read when it was opened."""
        order = [m for m in view.messages if m.kind not in QUIET]
        at = next((i for i, m in enumerate(order) if m.id == view.own), -1)
        after = order[at + 1:] if at >= 0 else []
        return next((m.id for m in after if not m.mine), "") if after and not after[0].mine else ""

    def _lay(self) -> None:
        width, scroll = float(self.viewport().width()), self.verticalScrollBar()
        self._off = max(0.0, (width - COLUMN) / 2) if self.speaks else 0.0
        width -= 2 * self._off
        stays = next((line for line in self.lines if line.top + line.tall > scroll.value() and line.tall), None) if not self._end else None
        away = stays.top - scroll.value() if stays is not None else 0.0
        for line in self.lines:
            line.lay(width)
        whole = sum(line.tall for line in self.lines)
        y = max(8.0, self.viewport().height() - whole - 12 - (TYPES if self.typing else 0))      # little is written at the foot, where the next will be
        for line in self.lines:
            line.top = y
            y += line.tall
        tall = y + 12 + (TYPES if self.typing else 0)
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
            if at < max(1200, 2 * self.viewport().height()) and self.view.more and not self.view.busy:
                self.older.emit()
            if end and not self.view.live and not self.view.busy:
                self.newer.emit()
        self._place_bar()
        self.viewport().update()

    # ── painting ──
    def paintEvent(self, _):                                     # noqa: N802 – Qt
        p = QPainter(self.viewport())
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        at, tall, width = self.verticalScrollBar().value(), self.viewport().height(), self.viewport().width() - 2 * self._off
        for line in self.lines:
            if line.top + line.tall < at or line.top > at + tall:
                continue
            p.save()
            p.translate(self._off, line.top - at)
            if line.message.id == self._flash[0]:
                p.fillRect(QRectF(-self._off, line.head, width + 2 * self._off, line.tall - line.head), theme.color("accent", 0.14))
            line.paint(p, width, line is self._over)
            p.restore()
        if self.typing:
            foot = self.lines[-1].top + self.lines[-1].tall if self.lines else 8.0
            p.translate(self._off, foot - at)
            self._paint_typing(p, width)

    def _paint_typing(self, p: QPainter, width: float) -> None:
        """Somebody is writing something at this moment: three dots that come and go, and who that is."""
        t, some, now = theme.current(), self.typing, time.monotonic()
        left = float(EDGE if self.speaks and (self.alone or not self.faces) else LEFT)
        if left == LEFT and self.faces:
            for i, name in enumerate(some[:3]):
                known = next((line.message for line in reversed(self.lines) if line.message.name == name), None)
                face(p, QRectF(left - SMALL - 11 - i * 9, 8, SMALL, SMALL), self.pictures, self.account.picture(known.picture) if known is not None and known.picture else "", name)
        box = QRectF(left, 8, 56, 32)
        r = min(16.0, t.round(16))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.mix(t.c("base"), t.c("text"), 0.085 if t.dark else 0.065))
        p.drawRoundedRect(box, r, r)
        for i in range(3):
            up = max(0.0, math.sin(now * 6.5 - i * 0.75))
            p.setBrush(t.c("text", 0.38 + 0.5 * up))
            p.drawEllipse(QPointF(box.left() + 18 + i * 10, box.center().y() - 3 * up), 3.1, 3.1)
        p.setFont(theme.font(8.8))
        p.setPen(t.c("text_muted"))
        words = tr("chats_types", name=some[0]) if len(some) == 1 else many("chats_type", len(some))
        p.drawText(QRectF(box.right() + 10, box.top(), width - box.right() - 20, box.height()), VLEFT, p.fontMetrics().elidedText(words, Qt.TextElideMode.ElideRight, round(width - box.right() - 20)))

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self._lay()

    # ── the pointer ──
    def _at(self, pos: QPoint) -> tuple[Line | None, QPointF]:
        y = pos.y() + self.verticalScrollBar().value()
        line = next((one for one in self.lines if one.top <= y < one.top + one.tall), None)
        return line, QPointF(pos.x() - self._off, y - line.top) if line is not None else QPointF()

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
        if self.speaks:                                      # beside the bubble, where there is room for it, and otherwise over its corner
            box, wide = line.bubble, self.bar.width()
            x = box.left() - wide - 8 if line.own else box.right() + 8
            x = max(6.0, min(x + self._off, self.viewport().width() - wide - 8.0))
            top = line.top - self.verticalScrollBar().value() + box.center().y() - self.bar.height() / 2 if box.height() < 60 else line.top - self.verticalScrollBar().value() + box.top() - 2
            self.bar.move(round(x), max(2, round(top)))
        else:
            top = round(line.top + line.head - self.verticalScrollBar().value()) - (18 if self.compact else 12 if line.joined else 4)
            self.bar.move(self.viewport().width() - self.bar.width() - EDGE, max(2, top))
        self.bar.show()
        self.bar.raise_()

    def viewportEvent(self, e):                                  # noqa: N802
        if e.type() == QEvent.Type.Leave and not self.bar.underMouse() and self._held is None:
            self._over = None
            self._place_bar()
            self.viewport().update()
        elif e.type() == QEvent.Type.ToolTip:
            line, at = self._at(e.pos())
            found = self._spot(line, at)
            words = shield(line.message)[1] if line is not None and line.message.shield and line.signed.contains(at) else "\n".join(found[1]["who"]) if found and found[0] == "like" else found[1] if found and found[0] == "link" and not found[1].startswith("spoiler:") else clocks.text(moment(line.message.time), "%a %d %b %Y, %H:%M:%S") if line is not None and (line.tail.contains(at) if self.speaks else at.x() < EDGE + TIME if self.compact else at.x() < LEFT + 260 and at.y() < line.head + 30 and not line.joined) else ""
            QToolTip.showText(e.globalPos(), words, self) if words else QToolTip.hideText()
            return True
        return super().viewportEvent(e)

    def mouseMoveEvent(self, e):                                 # noqa: N802
        line, at = self._at(e.position().toPoint())
        if self._from is not None:
            begun, start = self._from
            spot = QPointF(e.position().x() - self._off, e.position().y() + self.verticalScrollBar().value() - begun.top) - begun.body.topLeft()
            end = begun.doc.documentLayout().hitTest(spot, Qt.HitTestAccuracy.FuzzyHit)
            if end >= 0:
                self.chosen = (begun.message.id, *sorted((start, end)))
                self.viewport().update()
            return
        if line is not self._over and self._held is None:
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
            elif line is not None and not self.speaks and not self.compact and not line.joined and QRectF(LEFT - FACE - 12, line.head + 8, FACE + 200, 24).contains(at):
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


__all__ = ["COLUMN", "Lines", "QUIET"]
