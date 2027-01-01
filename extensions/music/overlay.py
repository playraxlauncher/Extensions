"""What is playing, over a game. Run by a process of Playrax's that only paints, so nothing of the extension's can be used in here.

It is painted again when the song is another one, when something is pressed,
and when the bar or the clock really has got on by a pixel or a second: every
picture of it is one the game has to share the screen with.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

from playrax.api.layer import Layer, every

LOOKS = ("card", "line", "cover", "disc", "words")
LEFT, RIGHT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
#: What can be left out of it, by the names it is told them by.
PARTS = ("cover", "by", "album", "bar", "times", "next", "source")
#: How long one song takes to become the next, in seconds.
TURNS = 0.42


def clock(seconds: float) -> str:
    seconds = int(max(0, seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02}"


def mix(a: QColor, b: QColor, much: float) -> QColor:
    return QColor.fromRgbF(*(x + (y - x) * much for x, y in zip((a.redF(), a.greenF(), a.blueF()), (b.redF(), b.greenF(), b.blueF()), strict=True)))


class NowPlaying(Layer):
    def __init__(self, layer: bool = False, scope: str = ""):
        super().__init__(layer, scope)
        self._covers: dict[str, QPixmap] = {}
        self._before: dict = {}                          # the song there was, while it goes
        self._sign: tuple = ()
        every(self, 0.25, self._tick)

    # ── what it is told ──
    def get(self, name: str, usual):
        found = self.said.get(name)
        return usual if found is None else found

    @property
    def k(self) -> float:
        return max(0.5, min(3.0, float(self.get("size", 100)) / 100))

    @property
    def look(self) -> str:
        return self.said.get("look") if self.said.get("look") in LOOKS else "card"

    def has(self, part: str) -> bool:
        return part in (self.said.get("parts") if self.said.get("parts") is not None else PARTS)

    @property
    def position(self) -> float:
        said = self.said
        at = float(said.get("at_", 0)) + (max(0.0, time.time() - float(said.get("when", 0))) if said.get("playing") and not said.get("loading") else 0.0)
        return min(at, float(said.get("length") or 0) or at)

    @property
    def share(self) -> float:
        long = float(self.said.get("length") or 0)
        return max(0.0, min(1.0, self.position / long)) if long > 0 else -1.0

    def told(self, before: dict) -> None:
        if before.get("song") and before.get("song") != self.said.get("song") and before.get("show") and self.said.get("show"):
            self._before = before
            self.move_to("song", 1.0, TURNS, start=0.0)
            self.move_to("tint", 1.0, TURNS * 1.4, start=0.0)
        self.move_to("loading", 1.0 if self.said.get("loading") else 0.0, 0.25)
        self.move_to("paused", 0.0 if self.said.get("playing") else 1.0, 0.25)
        if bool(self.said.get("loading")) and self.said.get("show"):
            self._tick()

    def _tick(self) -> None:
        """Whether there is anything to paint anew: the bar a pixel further, or another second."""
        if not self.isVisible() or not self.said.get("show"):
            return
        sign = (round(self.share * 260 * self.k * self.devicePixelRatioF()) if self.has("bar") else 0, int(self.position) if self.has("times") else 0, self.said.get("loading") and round(time.time() * 4))
        if sign != self._sign:
            self._sign = sign
            self.update()

    # ── its colours ──
    def _tint_of(self, said: dict) -> QColor:
        return QColor(said.get("tint") or "") if said.get("tint") else self.colour("accent")

    def paper(self) -> QColor:
        how = self.get("colours_of", "cover")
        if how == "theme":
            return self.colour("elevated")
        if how == "light":
            return QColor("#f5f5f7")
        if how == "dark":
            return QColor("#0f0f13")
        now = self._tint_of(self.said)
        if self._before and self.at("tint", 1.0) < 1.0:
            now = mix(self._tint_of(self._before), now, self.at("tint", 1.0))
        return mix(QColor("#0e0e12"), now, 0.36)

    @property
    def light(self) -> bool:
        return self.look != "cover" and self.paper().lightnessF() > 0.6

    def ink(self, share: float = 1.0) -> QColor:
        ink = QColor("#15151a") if self.light else self.colour("text") if self.get("colours_of", "cover") == "theme" else QColor("#ffffff")
        ink.setAlphaF(share)
        return ink

    def lit(self) -> QColor:
        """The colour of the bar."""
        if self.get("colours_of", "cover") != "cover":
            return self.colour("accent")
        tint = self._tint_of(self.said)
        return QColor.fromHslF(max(0.0, tint.hslHueF()), min(0.85, tint.hslSaturationF() * 1.2), 0.70)

    # ── how large it is ──
    def wanted(self) -> tuple[int, int]:
        k, look = self.k, self.look
        more = 24 if self.has("next") and look in ("card", "cover", "words") else 0
        if look == "line":
            return round(460 * k), round(42 * k)
        if look == "cover":
            return round(212 * k), round((212 + more) * k)
        if look == "disc":
            return round(340 * k), round(92 * k)
        if look == "words":
            return round(420 * k), round((30 + (22 if self._second() else 0) + (22 if self._has_line() else 0) + more + 6) * k)
        rows = 24 + (20 if self._second() else 0) + (20 if self._has_line() else 0)
        return round(344 * k), round((max(84 if self.has("cover") else 0, rows + 24) + more) * k)

    def _second(self) -> bool:
        return self.has("by") or self.has("album") or self.has("source")

    def _has_line(self) -> bool:
        return self.has("bar") or self.has("times")

    def _under(self, said: dict) -> str:
        some = [said.get("by") if self.has("by") else "", said.get("album") if self.has("album") else "", said.get("source") if self.has("source") else ""]
        return "  ·  ".join(dict.fromkeys(str(s) for s in some if s))

    # ── painting ──
    def _cover(self, path: str, side: float) -> QPixmap | None:
        size = max(1, round(side * self.devicePixelRatioF()))
        key = f"{path} {size}"
        if key not in self._covers:
            while len(self._covers) > 5:
                self._covers.pop(next(iter(self._covers)))
            img = QImage(path) if path else QImage()
            if not img.isNull():
                img = img.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                img = img.copy((img.width() - size) // 2, (img.height() - size) // 2, size, size)
            self._covers[key] = QPixmap.fromImage(img)
        pix = self._covers[key]
        return None if pix.isNull() else pix

    def _art(self, p: QPainter, box: QRectF, said: dict, r: float) -> None:
        if self._bare:                                   # a shadow, so that a cover does not melt into a bright game
            p.setPen(Qt.PenStyle.NoPen)
            for grow in (4.0, 2.5, 1.0):
                p.setBrush(QColor(0, 0, 0, 26))
                p.drawRoundedRect(box.adjusted(-grow, -grow + 1, grow, grow + 1), r + grow, r + grow)
        path = QPainterPath()
        path.addRoundedRect(box, r, r)
        pix = self._cover(str(said.get("cover_") or ""), box.width())
        if pix is None:
            p.fillPath(path, self.ink(0.12))
            return
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        p.drawPixmap(box, pix, QRectF(pix.rect()))
        p.restore()

    def _write(self, p: QPainter, box: QRectF, words: str, size: float, share: float = 1.0, *, bold: bool = False, align=LEFT) -> float:
        if not words:
            return 0.0
        font = self.lettering(max(10.5, size * self.k), bold=bold)      # a small one is not a smaller print than can be read
        p.setFont(font)
        metrics = QFontMetricsF(font)
        words = metrics.elidedText(words, Qt.TextElideMode.ElideRight, box.width())
        if self._bare:                                   # there is nothing behind it but the game: a soft dark edge, then a firm one
            shade = (0, 0, 0) if not self.light else (255, 255, 255)
            for far, strength in ((3.4, 22), (2.2, 48), (1.1, 140)):
                p.setPen(QColor(*shade, strength))
                for x, y in ((0, 1), (1, 0), (-1, 0), (0, -1), (0.7, 0.7), (-0.7, 0.7), (0.7, -0.7), (-0.7, -0.7)):
                    p.drawText(box.translated(x * far, y * far + 0.6), align, words)
        p.setPen(self.ink(share))
        p.drawText(box, align, words)
        return metrics.horizontalAdvance(words)

    @property
    def _bare(self) -> bool:
        return self.look == "words" or float(self.get("solid", 84)) < 35

    def _plate(self, p: QPainter, box: QRectF, r: float) -> None:
        solid = max(0.0, min(1.0, float(self.get("solid", 84)) / 100))
        if solid <= 0:
            return
        paper = self.paper()
        path = QPainterPath()
        path.addRoundedRect(box, r, r)
        if self.get("colours_of", "cover") == "cover":
            g = QLinearGradient(box.topLeft(), box.bottomRight())
            one, two = QColor(paper), mix(paper, QColor("#0e0e12"), 0.45)
            one.setAlphaF(solid)
            two.setAlphaF(solid)
            g.setColorAt(0, one)
            g.setColorAt(1, two)
            p.fillPath(path, g)
        else:
            paper.setAlphaF(solid)
            p.fillPath(path, paper)
        p.setPen(QPen(self.ink(0.10 * solid), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), r, r)

    def _bar(self, p: QPainter, box: QRectF) -> None:
        share = self.share
        if share < 0:                                    # a station goes on and on
            return
        r = box.height() / 2
        p.setPen(Qt.PenStyle.NoPen)
        if self._bare:
            p.setBrush(QColor(0, 0, 0, 60) if not self.light else QColor(255, 255, 255, 90))
            p.drawRoundedRect(box.adjusted(-1.5, -1.5, 1.5, 1.5), r + 1.5, r + 1.5)
        p.setBrush(QColor(0, 0, 0, 150) if self._bare and not self.light else self.ink(0.18))
        p.drawRoundedRect(box, r, r)
        lit = self.lit()
        lit.setAlphaF(1.0 - 0.45 * max(self.at("loading"), self.at("paused")))
        p.setBrush(lit)
        p.drawRoundedRect(QRectF(box.left(), box.top(), max(box.height(), box.width() * share), box.height()), r, r)

    def _line(self, p: QPainter, box: QRectF) -> None:
        """The bar with the times on either side, or whichever of them there is."""
        k, long = self.k, float(self.said.get("length") or 0)
        left, right = box.left(), box.right()
        if self.has("times"):
            room = 40 * k if long < 3600 else 54 * k
            self._write(p, QRectF(left, box.top(), room, box.height()), clock(self.position), 11, 0.72)
            if long > 0:
                self._write(p, QRectF(right - room, box.top(), room, box.height()), clock(long), 11, 0.72, align=RIGHT)
            left, right = left + room, right - (room if long > 0 else 0)
        if self.has("bar"):
            self._bar(p, QRectF(left, box.center().y() - 2 * k, right - left, 4 * k))

    def _state(self, p: QPainter, middle: QPointF, size: float) -> None:
        """Two bars where it was paused, and three dots while it is loading."""
        loading, paused = self.at("loading"), self.at("paused")
        if max(loading, paused) < 0.02:
            return
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, round(130 * max(loading, paused))))
        p.drawEllipse(middle, size, size)
        if loading > paused or self.said.get("loading"):
            on = int(time.time() * 4) % 3
            for n in range(3):
                p.setBrush(QColor(255, 255, 255, round((255 if n == on else 110) * loading)))
                p.drawEllipse(QPointF(middle.x() + (n - 1) * size * 0.52, middle.y()), size * 0.16, size * 0.16)
        else:
            p.setBrush(QColor(255, 255, 255, round(240 * paused)))
            for side in (-1, 1):
                p.drawRoundedRect(QRectF(middle.x() + side * size * 0.26 - size * 0.11, middle.y() - size * 0.38, size * 0.22, size * 0.76), size * 0.06, size * 0.06)
        p.restore()

    def _turning(self, p: QPainter, paint) -> None:
        """What is of the song itself: the old one goes up and away, and the new one comes from under it."""
        there = self.at("song", 1.0)
        if self._before and there < 1.0:
            for said, share, far in ((self._before, max(0.0, 1 - there * 1.8), -10 * there), (self.said, max(0.0, there * 1.6 - 0.6), 10 * (1 - there))):
                p.save()
                p.setOpacity(p.opacity() * share)
                p.translate(0, far * self.k)
                paint(said)
                p.restore()
        else:
            self._before = {}
            paint(self.said)

    def _round(self, most: float) -> float:
        return min(most, most * float(self.get("round", 60)) / 100)

    def paint(self, p: QPainter) -> None:
        if self.said.get("song") is None:
            return
        wide, tall = self.wanted()
        {"card": self._card, "line": self._slim, "cover": self._large, "disc": self._disc, "words": self._words}[self.look](p, QRectF(0, 0, wide, tall))

    def _next(self, p: QPainter, box: QRectF, align=LEFT) -> None:
        after = str(self.said.get("next") or "")
        if self.has("next") and after:
            self._write(p, box, f"{self.said.get('next_word') or 'Next'}  {after}", 11, 0.60, align=align)

    def _card(self, p: QPainter, box: QRectF) -> None:
        k = self.k
        self._plate(p, box, self._round(26 * k))
        after = 24 * k if self.has("next") else 0.0
        main = box.adjusted(0, 0, 0, -after)
        pad, side = 12 * k, 60 * k
        x = box.left() + pad + (side + 13 * k if self.has("cover") else 3 * k)
        room = box.right() - pad - 3 * k - x
        rows = 22 + (19 if self._second() else 0) + (20 if self._has_line() else 0)
        top = main.center().y() - rows * k / 2
        art = QRectF(box.left() + pad, main.center().y() - side / 2, side, side)

        def song(said: dict) -> None:
            if self.has("cover"):
                self._art(p, art, said, self._round(17 * k))
            self._write(p, QRectF(x, top, room, 22 * k), str(said.get("title") or ""), 15, bold=True)
            if self._second():
                self._write(p, QRectF(x, top + 21 * k, room, 19 * k), self._under(said), 12.5, 0.74)
        self._turning(p, song)
        if self.has("cover"):
            self._state(p, art.center(), 15 * k)
        if self._has_line():
            self._line(p, QRectF(x, top + (rows - 18) * k, room, 18 * k))
        self._next(p, QRectF(box.left() + pad + 3 * k, main.bottom() - 6 * k, box.width() - 2 * pad - 6 * k, 22 * k))

    def _slim(self, p: QPainter, whole: QRectF) -> None:
        """One line, only as long as it has to be."""
        k = self.k
        words, under = str(self.said.get("title") or ""), self._under(self.said)
        bold, plain = QFontMetricsF(self.lettering(13.5 * k, bold=True)), QFontMetricsF(self.lettering(12.5 * k))
        times = 84 * k if self.has("times") and float(self.said.get("length") or 0) > 0 else 0.0
        start = 44 * k if self.has("cover") else 16 * k
        needed = min(whole.width(), start + bold.horizontalAdvance(words) + (plain.horizontalAdvance(under) + 18 * k if under else 0) + times + 20 * k)
        if abs(self._way_to("wide") - needed) > 0.5:
            self.move_to("wide", needed, TURNS if self.at("there") > 0.5 and self._way_to("wide") else 0.0)
        wide = self.at("wide", needed)
        left = whole.right() - wide if "right" in str(self.said.get("at")) else whole.left() if "left" in str(self.said.get("at")) else whole.center().x() - wide / 2
        box = QRectF(left, whole.top(), wide, whole.height())
        r = self._round(box.height() / 2)
        self._plate(p, box, r)
        art = QRectF(box.left() + 7 * k, box.center().y() - 14 * k, 28 * k, 28 * k)

        def song(said: dict) -> None:
            if self.has("cover"):
                self._art(p, art, said, self._round(14 * k))
            x, room = box.left() + start, box.width() - start - times - 16 * k
            went = self._write(p, QRectF(x, box.top(), room, box.height()), str(said.get("title") or ""), 13.5, bold=True)
            if room - went > 16 * k:
                self._write(p, QRectF(x + went + 10 * k, box.top(), room - went - 10 * k, box.height()), self._under(said), 12.5, 0.70)
        self._turning(p, song)
        if self.has("cover"):
            self._state(p, art.center(), 10 * k)
        if times:
            self._write(p, QRectF(box.right() - times - 12 * k, box.top(), times, box.height()), f"{clock(self.position)} / {clock(float(self.said['length']))}", 11, 0.66, align=RIGHT)
        if self.has("bar") and self.share >= 0:
            p.save()
            path = QPainterPath()
            path.addRoundedRect(box, r, r)
            p.setClipPath(path)
            p.fillRect(QRectF(box.left(), box.bottom() - 2.5 * k, box.width(), 2.5 * k), self.ink(0.12))
            p.fillRect(QRectF(box.left(), box.bottom() - 2.5 * k, box.width() * self.share, 2.5 * k), self.lit())
            p.restore()

    def _way_to(self, name: str) -> float:
        return self._way[name][1] if name in self._way else 0.0

    def _large(self, p: QPainter, box: QRectF) -> None:
        """The cover, with the words at the foot of it."""
        k, after = self.k, 24 * self.k if self.has("next") else 0.0
        r = self._round(30 * k)
        if after:
            self._plate(p, box, r)
        art = QRectF(box.left(), box.top(), box.width(), box.width())

        def song(said: dict) -> None:
            self._art(p, art, said, r)
        self._turning(p, song)
        path = QPainterPath()
        path.addRoundedRect(art, r, r)
        g = QLinearGradient(art.topLeft(), art.bottomLeft())
        for at, share in ((0.35, 0.0), (0.70, 0.62), (1.0, 0.88)):
            g.setColorAt(at, QColor(0, 0, 0, round(255 * share)))
        p.fillPath(path, g)
        rows = 22 + (19 if self._second() else 0) + (20 if self._has_line() else 0)
        x, room, top = art.left() + 14 * k, art.width() - 28 * k, art.bottom() - (rows + 10) * k

        def words(said: dict) -> None:
            self._write(p, QRectF(x, top, room, 22 * k), str(said.get("title") or ""), 15, bold=True)
            if self._second():
                self._write(p, QRectF(x, top + 21 * k, room, 19 * k), self._under(said), 12.5, 0.78)
        self._turning(p, words)
        self._state(p, QPointF(art.right() - 26 * k, art.top() + 26 * k), 14 * k)
        if self._has_line():
            self._line(p, QRectF(x, top + (rows - 18) * k, room, 18 * k))
        self._next(p, QRectF(x, art.bottom(), room, after))

    def _disc(self, p: QPainter, box: QRectF) -> None:
        """A round cover with the song going round it, and the words beside that, on the side where there is room."""
        k = self.k
        side, flip = box.height() - 8 * k, "right" in str(self.said.get("at"))
        middle = QPointF(box.right() - 4 * k - side / 2 if flip else box.left() + 4 * k + side / 2, box.center().y())
        plate = QRectF(box.left(), box.center().y() - 31 * k, box.width() - side / 2 - 4 * k, 62 * k) if flip else QRectF(middle.x(), box.center().y() - 31 * k, box.width() - side / 2 - 4 * k, 62 * k)
        self._plate(p, plate, self._round(31 * k))
        ring = 5 * k
        art = QRectF(middle.x() - side / 2 + ring, middle.y() - side / 2 + ring, side - 2 * ring, side - 2 * ring)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.paper())
        p.drawEllipse(middle, side / 2 + 1.5 * k, side / 2 + 1.5 * k)
        around = art.adjusted(-ring * 0.55, -ring * 0.55, ring * 0.55, ring * 0.55)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self.ink(0.16), 3.2 * k))
        p.drawEllipse(around)
        if self.has("bar") and self.share > 0:
            pen = QPen(self.lit(), 3.2 * k)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(around, 90 * 16, -round(360 * 16 * self.share))
        x = plate.left() + 18 * k if flip else middle.x() + side / 2 + 12 * k
        room = (middle.x() - side / 2 - 12 * k if flip else plate.right() - 18 * k) - x
        align = RIGHT if flip else LEFT
        rows = 22 + (18 if self._second() else 0) + (16 if self.has("times") else 0)
        top = plate.center().y() - rows * k / 2

        def song(said: dict) -> None:
            self._art(p, art.adjusted(1.5 * k, 1.5 * k, -1.5 * k, -1.5 * k), said, side)
            self._write(p, QRectF(x, top, room, 22 * k), str(said.get("title") or ""), 14.5, bold=True, align=align)
            if self._second():
                self._write(p, QRectF(x, top + 20 * k, room, 18 * k), self._under(said), 12, 0.74, align=align)
        self._turning(p, song)
        self._state(p, middle, 16 * k)
        if self.has("times"):
            long = float(self.said.get("length") or 0)
            self._write(p, QRectF(x, top + (rows - 16) * k, room, 16 * k), f"{clock(self.position)} / {clock(long)}" if long > 0 else clock(self.position), 10.5, 0.62, align=align)

    def _words(self, p: QPainter, box: QRectF) -> None:
        """Only words, with nothing behind them."""
        k, place = self.k, str(self.said.get("at"))
        align = RIGHT if "right" in place else LEFT if "left" in place else Qt.AlignmentFlag.AlignCenter
        y = box.top() + 3 * k

        def song(said: dict) -> None:
            self._write(p, QRectF(box.left(), y, box.width(), 28 * k), str(said.get("title") or ""), 19, bold=True, align=align)
            if self._second():
                self._write(p, QRectF(box.left(), y + 27 * k, box.width(), 20 * k), self._under(said), 13.5, 0.88, align=align)
        self._turning(p, song)
        y += (28 + (21 if self._second() else 0)) * k
        if self._has_line():
            wide = min(box.width(), 230 * k)
            left = box.right() - wide if align == RIGHT else box.left() if align == LEFT else box.center().x() - wide / 2
            self._line(p, QRectF(left, y, wide, 20 * k))
            y += 22 * k
        self._next(p, QRectF(box.left(), y, box.width(), 20 * k), align)


__all__ = ["LOOKS", "PARTS", "NowPlaying"]
