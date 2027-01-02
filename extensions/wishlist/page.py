"""The page with what somebody wishes for, the bundles there are, and the one in Settings."""

from __future__ import annotations

import math
import time
from collections import deque

import shiboken6
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, Chip, EmptyState, FlowLayout, FormRow, IconButton, PlayraxDialog, ScrollArea, SearchField, ToggleRow, button, confirm, discard, icon, label, make_menu, picture, popup_below, theme

from . import deals
from .deals import PLACES, SHOPS
from playrax.api import clock as clocks

ORDERS = ("off", "price", "name", "added")
#: What of the list is shown.
SHOWS = ("all", "sale", "price", "watched", "later")


def _font(size: float, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(theme().families())
    font.setPointSizeF(size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


def paint_art(p: QPainter, art: QRectF, address: str, widget: QWidget, name: str = "", round_: float = 6) -> None:
    """A game's picture, filling its place, or its name where there is none."""
    t, shape = theme(), QPainterPath()
    shape.addRoundedRect(art, t.round(round_), t.round(round_))
    p.save()
    p.setClipPath(shape, Qt.ClipOperation.IntersectClip)
    p.fillRect(art, t.c("elevated"))
    found = picture(address, 460, widget) if address else None
    if found is not None and not found.isNull():
        k = min(found.width() / art.width(), found.height() / art.height())
        part = QRectF(0, 0, art.width() * k, art.height() * k)
        part.moveCenter(QRectF(found.rect()).center())
        p.drawImage(art, found, part)
    elif name:
        p.setFont(_font(8.4, True))
        p.setPen(t.c("text_faint"))
        p.drawText(art.adjusted(8, 4, -8, -4), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, name)
    p.restore()


class Kept(QWidget):
    """Painted once, and from then on that picture is shown. Scrolling shows all of them again for every step, and nothing on them has changed by that.

    ``draw(painter)`` paints it, ``looks()`` says what it depends on, and ``forget()`` has it painted again.
    """

    _last: deque = deque()                               # those that have a picture, the latest last: only so many keep theirs
    MOST = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixels: QPixmap | None = None
        self._looked: tuple = ()

    def looks(self) -> tuple:
        return ()

    def draw(self, p: QPainter) -> None:
        raise NotImplementedError

    def forget(self) -> None:
        self._pixels = None
        self.update()

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        now = (self.width(), self.height(), self.devicePixelRatioF(), id(theme()), *self.looks())
        if self._pixels is None or now != self._looked:
            if self._pixels is None:
                Kept._last.append(self)
                while len(Kept._last) > self.MOST:
                    old = Kept._last.popleft()
                    if old is not self:
                        old._pixels = None
            pixels = QPixmap(self.size() * self.devicePixelRatioF())
            pixels.setDevicePixelRatio(self.devicePixelRatioF())
            pixels.fill(Qt.GlobalColor.transparent)
            p = QPainter(pixels)
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
            self.draw(p)
            p.end()
            self._pixels, self._looked = pixels, (self.width(), self.height(), self.devicePixelRatioF(), id(theme()), *self.looks())
        QPainter(self).drawPixmap(0, 0, self._pixels)

    def arrived(self, address: str) -> int:
        """Another number once the picture is there. Asking for it also has this painted again when it comes."""
        found = picture(address, 460, self) if address else None
        return found.cacheKey() if found is not None else 0


class WishRow(Kept):
    """One game: its picture, the best price and whose that is, what the other shops want, and a button that says where it leads.
    It is one game's for as long as that is in sight, and another one's after that."""

    HIGH, ART = 106, QSize(184, 86)

    def __init__(self, page: "WishlistPage", parent=None):
        super().__init__(parent or page)
        self.page, self.ext, self.one = page, page.ext, None
        self.setFixedHeight(self.HIGH)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 14, 0)
        row.setSpacing(6)
        row.addStretch()
        self.get = button("", on_click=lambda: self.ext._open(self.one))
        row.addWidget(self.get)
        self.star = IconButton("star", "", 32, 15)
        self.star.clicked.connect(lambda: self.ext.watch(self.one.key, not self.ext.wanted(self.one)))
        row.addWidget(self.star)
        self.more = IconButton("more", tr("wish_more"), 32, 15)
        self.more.clicked.connect(lambda: page.menu(self.one, self.more))
        row.addWidget(self.more)

    def put(self, one) -> None:
        """Be the row of this game, as it stands now."""
        ext = self.ext
        self.one, self.offers, self.why = one, ext.offers(one), ext.why(one)
        self.owned, self.bundled, self.grey = ext.owned(one), bool(ext.in_bundles(one)), ext.grey_of(one)
        best, heard = next(iter(self.offers), None), ext.wanted(one)
        self.setAccessibleName(one.title)
        self.get.setText(tr("wish_buy_at", shop=SHOPS[best.shop]) if best is not None else tr("wish_on_steam") if one.app else tr("wish_get"))
        kind = "primary" if self.why else None
        if self.get.property("variant") != kind:
            self.get.setProperty("variant", kind)
            self.get.style().unpolish(self.get)
            self.get.style().polish(self.get)
        self.get.setEnabled(best is not None or bool(one.app))
        self.get.setVisible(not self.owned)
        self.star.set_icon_name("star_filled" if heard else "star")
        self.star.setToolTip(tr("wish_unwatch" if heard else "wish_watch"))
        self.star.setVisible(not self.owned)
        self.layout().activate()
        self.forget()

    def looks(self) -> tuple:
        return self.underMouse(), self.get.x(), self.star.x(), self.arrived(self.one.picture)

    def enterEvent(self, e):                                     # noqa: N802 – Qt
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e):                                     # noqa: N802 – Qt
        super().leaveEvent(e)
        self.update()

    def draw(self, p: QPainter) -> None:
        from . import grey_money, money
        t, one, ext = theme(), self.one, self.ext
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(t.c("border"), 1))
        p.setBrush(t.c("elevated" if self.underMouse() else "surface"))
        p.drawRoundedRect(box, t.round(10), t.round(10))
        narrow = self.width() < 620
        art = QRectF(10, 10, 120 if narrow else self.ART.width(), self.ART.height())
        paint_art(p, art, one.picture, self, "" if one.title.startswith("#") else one.title)
        x, end = art.right() + 16, float((self.get.x() if self.get.isVisibleTo(self) else self.star.x() if self.star.isVisibleTo(self) else self.more.x()) - 16)

        def write(at: float, y: float, words: str, size: float, colour: str, *, bold: bool = False) -> float:
            font = _font(size, bold)
            metrics = QFontMetricsF(font)
            words = metrics.elidedText(words, Qt.TextElideMode.ElideRight, max(0.0, end - at))
            p.setFont(font)
            p.setPen(t.c(colour))
            p.drawText(QRectF(at, y, metrics.horizontalAdvance(words) + 4, 22), Qt.AlignmentFlag.AlignVCenter, words)
            return metrics.horizontalAdvance(words)
        now, best = ext.prices.get(one.key), next(iter(self.offers), None)
        write(x, 9, tr("wish_looking") if one.title.startswith("#") else one.title, 11.4, "text", bold=True)
        if self.owned:
            write(x, 34, tr("wish_owned"), 9.6, "success")
        elif best is None:
            write(x, 34, tr("wish_not_out") if not one.out else tr("wish_looking") if now is None else tr("wish_none_counts") if now.deals else tr("wish_no_price"), 9.6, "text_muted")
        else:
            at = x + write(x, 34, money(best.price), 13, "success" if best.off else "text", bold=True) + 10
            if best.off:
                at += write(at, 34, f"−{best.off} %", 9.8, "success", bold=True) + 8
                wide = write(at, 34, money(best.usual), 9.2, "text_faint")
                if at < end:
                    p.setPen(t.c("text_faint"))
                    p.drawLine(QPointF(at, 45), QPointF(min(end, at + wide), 45))
                at += wide + 12
            some = tr(f"wish_why_{self.why}") if self.why else tr("wish_target_is", price=money(one.target)) if one.target else tr("wish_no_sale") if not best.off else ""
            if some and at < end - 40:
                at += write(at, 34, some, 9.2, "accent" if self.why else "text_muted", bold=bool(self.why)) + 12
            if now is not None and now.lowest and best.price > now.lowest + 0.005 and at < end - 60:
                write(at, 34, tr("wish_lowest_was", price=money(now.lowest), when=time.strftime("%m/%Y", time.localtime(now.lowest_when)) if now.lowest_when else "–"), 9.2, "text_faint")
        # What the shops want, each in a box of its own: the one that is meant above first.
        at, y, font = x, 67.0, _font(8.6)
        metrics = QFontMetricsF(font)
        boxes = [(self._offer(d), "text" if i == 0 else "text_muted", "accent" if i == 0 else "border") for i, d in enumerate(self.offers)]
        if self.bundled:
            boxes.insert(1, (tr("wish_in_bundle"), "text", "warning"))
        grey = self.grey
        if grey is not None:
            boxes.insert(3, (f"{tr('wish_grey_name')}  {grey_money(grey)}", "warning", "warning"))
        for i, (words, colour, edge) in enumerate(boxes if not self.owned else []):
            wide, rest = metrics.horizontalAdvance(words) + 18, len(boxes) - i
            if i == 0 and at + wide + (34 if rest > 1 else 0) > end:         # the one that is meant is always there, if need be shorter
                wide = max(40.0, end - at - (34 if rest > 1 else 0))
                words = metrics.elidedText(words, Qt.TextElideMode.ElideRight, wide - 14)
            elif at + wide + (34 if rest > 1 else 0) > end:
                p.setFont(font)
                p.setPen(t.c("text_faint"))
                p.drawText(QRectF(at + 2, y, 60, 23), Qt.AlignmentFlag.AlignVCenter, f"+{rest}")
                break
            line = QColor(t.c(edge))
            line.setAlphaF(0.55 if edge != "border" else line.alphaF())
            p.setPen(QPen(line, 1))
            p.setBrush(t.c("text", 0.04))
            p.drawRoundedRect(QRectF(at + 0.5, y + 0.5, wide - 1, 22), 6, 6)
            p.setFont(font)
            p.setPen(t.c(colour))
            p.drawText(QRectF(at, y, wide, 23), Qt.AlignmentFlag.AlignCenter, words)
            at += wide + 6

    @staticmethod
    def _offer(deal) -> str:
        from . import key_words, money
        return "  ·  ".join(filter(None, (f"{SHOPS[deal.shop]}  {money(deal.price)}", key_words(deal))))

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.page.show_one(self.one)

    def contextMenuEvent(self, _e):                              # noqa: N802
        self.page.menu(self.one, self)


class WishRows(QWidget):
    """All of the list, with rows only where somebody looks. They go round: the one that leaves at the top comes back at the bottom."""

    STEP = WishRow.HIGH + 10

    def __init__(self, page: "WishlistPage"):
        super().__init__(page)
        self.page, self.some = page, []
        self._at: dict[int, WishRow] = {}
        self._free: list[WishRow] = []
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def put(self, some: list) -> None:
        self.some = some
        self.setFixedHeight(max(0, len(some) * self.STEP - 10))
        for i in [i for i in self._at if i >= len(some)]:
            self._away(i)
        for i, row in self._at.items():
            row.put(some[i])
        self.place()

    def _away(self, i: int) -> None:
        row = self._at.pop(i)
        row.hide()
        self._free.append(row)

    def place(self) -> None:
        """Have a row for each that is in sight, and for the one before and after."""
        view = self.page.scroll.viewport()
        top = -self.mapTo(view, self.rect().topLeft()).y() if view.isAncestorOf(self) else 0
        first, last = max(0, top // self.STEP - 1), min(len(self.some), (top + view.height()) // self.STEP + 2)
        for i in [i for i in self._at if not first <= i < last]:
            self._away(i)
        for i in range(first, last):
            if i not in self._at:
                row = self._at[i] = self._free.pop() if self._free else WishRow(self.page, self)
                row.setGeometry(0, i * self.STEP, self.width(), WishRow.HIGH)
                row.show()                                       # first, or its button takes on a style before it has a font
                row.put(self.some[i])

    def resizeEvent(self, e):                                    # noqa: N802 – Qt
        super().resizeEvent(e)
        for i, row in self._at.items():
            row.setGeometry(0, i * self.STEP, self.width(), WishRow.HIGH)
        self.place()


class PriceLine(QWidget):
    """What the best price was since it is on the list."""

    def __init__(self, line: list, lowest: float, parent=None):
        super().__init__(parent)
        self.line, self.lowest = [(float(a), float(b)) for a, b in line], lowest
        self.setFixedHeight(110)

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        t, p = theme(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        some = [*self.line, (time.time(), self.line[-1][1])]
        box = QRectF(self.rect()).adjusted(46, 8, -8, -20)
        most, first = max(v for _w, v in some) * 1.1 or 1, some[0][0]
        long = max(3600.0, some[-1][0] - first)
        at = lambda when, v: QPointF(box.left() + box.width() * (when - first) / long, box.bottom() - box.height() * v / most)            # noqa: E731
        p.setFont(_font(8))
        for v in (0, most / 1.1):
            p.setPen(QPen(t.c("border"), 1))
            p.drawLine(at(first, v), at(some[-1][0], v))
            p.setPen(t.c("text_faint"))
            p.drawText(QRectF(0, at(first, v).y() - 8, 40, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"${v:.0f}")
        if self.lowest:
            p.setPen(QPen(t.c("success"), 1, Qt.PenStyle.DashLine))
            p.drawLine(at(first, self.lowest), at(some[-1][0], self.lowest))
        path = QPainterPath(at(*some[0]))
        for (_w, before), (when, v) in zip(some, some[1:], strict=False):          # a price holds until it is another one
            path.lineTo(at(when, before))
            path.lineTo(at(when, v))
        p.setPen(QPen(t.c("accent"), 2))
        p.drawPath(path)
        p.setPen(t.c("text_faint"))
        p.drawText(QRectF(box.left(), box.bottom() + 4, 120, 16), Qt.AlignmentFlag.AlignVCenter, time.strftime("%d.%m.%Y", time.localtime(first)))


class OneWish(PlayraxDialog):
    """Every shop's price for one game and what its key is for, the grey market where somebody wants that, and what they would pay."""

    INSIDE = True

    def __init__(self, ext, one, parent=None):
        from . import grey_money, key_words, money, place
        super().__init__(one.title, parent, size=(660, 680))
        self.ext, self.one = ext, one
        now = ext.prices.get(one.key) or deals.Prices()
        scroll, inside = ScrollArea(), QWidget()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay = QVBoxLayout(inside)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(4)
        lay.addWidget(label(tr("wish_shops_now"), bold=True, size=11))
        for deal in sorted(now.deals, key=lambda d: (not ext.counts(d), d.price)):
            counts, holder = ext.counts(deal), QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(0, 4, 0, 4)
            line.setSpacing(10)
            words = QVBoxLayout()
            words.setSpacing(0)
            words.addWidget(label(SHOPS[deal.shop], None if counts else "faint", bold=counts))
            about = key_words(deal) if deal.key else tr("wish_in_library", place=place(deal))
            if not counts:
                about += "  ·  " + tr("wish_shop_out" if deal.shop not in ext.shops() else "wish_place_out")
            words.addWidget(label(about, "muted" if counts else "faint", size=8.8))
            line.addLayout(words, 1)
            if deal.off:
                line.addWidget(label(f"−{deal.off} %", "success" if counts else "faint", size=9.4))
            line.addWidget(label(money(deal.price) + (f"   ({now.steam})" if deal.shop == "1" and now.steam and now.steam != money(deal.price) else ""), None if counts else "faint", bold=counts, size=11))
            line.addWidget(button(tr("wish_buy"), compact=True, on_click=lambda _=False, a=deal.address: ext.api.ui.open_url(a)))
            lay.addWidget(holder)
        if not now.deals:
            lay.addWidget(label(tr("wish_not_out") if not one.out else tr("wish_no_price"), "muted", wrap=True))
        for bundle in ext.in_bundles(one):
            lay.addWidget(button(f"{bundle.title} – {bundle.shop}", icon_name="gift", on_click=lambda _=False, a=bundle.address: ext.api.ui.open_url(a)))
        if now.lowest or ext.lines.get(one.key):
            lay.addSpacing(12)
            lay.addWidget(label(tr("wish_so_far"), bold=True, size=11))
            if now.lowest:
                lay.addWidget(label(tr("wish_lowest_was", price=money(now.lowest), when=time.strftime("%d.%m.%Y", time.localtime(now.lowest_when)) if now.lowest_when else "–"), "muted"))
            if len(ext.lines.get(one.key) or []) > 1:
                lay.addWidget(PriceLine(ext.lines[one.key], now.lowest))
        lay.addSpacing(12)
        lay.addWidget(label(tr("wish_tell_title"), bold=True, size=11))
        self.target = QLineEdit(f"{one.target:.2f}" if one.target else "")
        self.target.setPlaceholderText(tr("wish_target_none"))
        self.target.setFixedWidth(140)
        lay.addWidget(FormRow(tr("wish_target"), self.target, tr("wish_target_hint")))
        self._heard = ext.wanted(one)
        self.hear = ToggleRow(tr("wish_hear"), tr("wish_hear_hint"), self._heard)
        lay.addWidget(self.hear)
        if one.app:
            lay.addSpacing(12)
            lay.addWidget(label(tr("wish_grey_name"), bold=True, size=11))
            found, row = ext.grey_of(one), QHBoxLayout()
            if not ext.config.get("grey"):
                row.addWidget(label(tr("wish_grey_off"), "muted", wrap=True, size=9), 1)
                row.addWidget(button(tr("wish_grey_about"), compact=True, on_click=lambda: ask_grey(ext, self)))
                lay.addLayout(row)
            else:
                if ext.config.get("grey_any"):
                    row.addWidget(label(grey_money(found) if found else tr("wish_grey_nothing"), "warning" if found else "muted", bold=bool(found), size=11))
                    row.addWidget(label(tr("wish_grey_short"), "muted", wrap=True, size=9), 1)
                    row.addWidget(button("gg.deals", compact=True, icon_name="external", on_click=lambda: ext.api.ui.open_url(found[2] if found else deals.GREY_PAGE.format(app=one.app))))
                    lay.addLayout(row)
                if ext.key_shops():
                    lay.addWidget(label(tr("wish_grey_look"), "muted", wrap=True, size=9))
                    holder = QWidget()
                    flow = FlowLayout(holder, 6, 6)
                    for shop, name in ext.key_shops():
                        flow.addWidget(button(name, compact=True, icon_name="external", on_click=lambda _=False, s=shop: ext.api.ui.open_url(deals.key_search(s, one.title))))
                    lay.addWidget(holder)
        lay.addStretch()
        scroll.setWidget(inside)
        self.body.addWidget(scroll, 1)
        self.body.addWidget(label(tr("wish_dollars"), "faint", wrap=True, size=8.6))
        self.add_footer_button(tr("wish_drop"), on_click=self._drop, left=True)
        self.add_footer_button(tr("wish_done"), "primary", self._keep)

    def _keep(self) -> None:
        words = self.target.text().replace("$", "").replace(",", ".").strip()
        try:
            target = max(0.0, float(words or 0))
        except ValueError:
            target = self.one.target
        if self.one.key in self.ext.wishes:
            self.ext.change(self.one.key, target=target)
            if self.hear.isChecked() != self._heard:
                self.ext.watch(self.one.key, self.hear.isChecked())
        self.accept()

    def _drop(self) -> None:
        self.ext.drop(self.one.key)
        self.accept()


# ── the grey market ──────────────────────────────────────────────────────────
class GreyMarket(PlayraxDialog):
    """What key shops are, said fairly and with where it is from, and which of them somebody wants to see."""

    INSIDE = True

    def __init__(self, ext, parent=None):
        super().__init__(tr("wish_grey_title"), parent, size=(660, 700))
        self.ext = ext
        scroll, inside = ScrollArea(), QWidget()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay = QVBoxLayout(inside)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(8)
        lay.addWidget(label(tr("wish_grey_what"), wrap=True))
        chosen = set(ext.config.get("grey_shops") or [])
        self.shops: dict[str, Chip] = {}
        for own, heading, about in ((True, "wish_grey_own", "wish_grey_own_text"), (False, "wish_grey_market", "wish_grey_market_text")):
            lay.addSpacing(6)
            lay.addWidget(label(tr(heading), bold=True, size=11))
            lay.addWidget(label(tr(about), "muted", wrap=True, size=9.6))
            holder = QWidget()
            flow = FlowLayout(holder, 6, 6)
            for key, name, its_own, _where in deals.KEY_SHOPS:
                if its_own == own:
                    chip = self.shops[key] = Chip(name)
                    chip.setChecked(key in chosen)
                    chip.clicked.connect(lambda *_: self._can())
                    flow.addWidget(chip)
            lay.addWidget(holder)
        lay.addSpacing(6)
        lay.addWidget(label(tr("wish_grey_makers_title"), bold=True, size=11))
        for sign, words in (("check", "wish_grey_region"), ("warning", "wish_grey_stolen"), ("warning", "wish_grey_revoked"), ("warning", "wish_grey_help")):
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            mark = label("")
            mark.setPixmap(icon(sign, 16, theme().c("success" if sign == "check" else "warning")).pixmap(16, 16))
            row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
            row.addWidget(label(tr(words), "muted", wrap=True, size=9.6), 1)
            lay.addWidget(holder)
        lay.addWidget(label(tr("wish_grey_sources"), "muted", size=9))
        holder = QWidget()
        flow = FlowLayout(holder, 6, 6)
        for words, address in deals.KEY_SOURCES:
            flow.addWidget(button(tr(words), compact=True, icon_name="external", on_click=lambda _=False, a=address: ext.api.ui.open_url(a)))
        lay.addWidget(holder)
        lay.addWidget(label(tr("wish_grey_here"), "muted", wrap=True, size=9.6))
        card = Card()
        self.any = QCheckBox(tr("wish_grey_any"))
        self.any.setChecked(bool(ext.config.get("grey_any")))
        card.add(self.any)
        card.add(label(tr("wish_grey_any_text"), "muted", wrap=True, size=9))
        self.keybox = QWidget()
        inner = QVBoxLayout(self.keybox)
        inner.setContentsMargins(0, 0, 0, 0)
        self.key = QLineEdit(ext.grey_key)
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText(tr("wish_grey_key_hint"))
        inner.addWidget(label(tr("wish_grey_key"), bold=True))
        inner.addWidget(label(tr("wish_grey_key_text"), "muted", wrap=True, size=9))
        row = QHBoxLayout()
        row.addWidget(self.key, 1)
        row.addWidget(button(tr("wish_grey_key_get"), icon_name="external", on_click=lambda: ext.api.ui.open_url(deals.GREY_KEY)))
        inner.addLayout(row)
        card.add(self.keybox)
        lay.addWidget(card)
        lay.addStretch()
        scroll.setWidget(inside)
        self.body.addWidget(scroll, 1)
        self.sure = QCheckBox(tr("wish_grey_sure"))
        self.sure.setChecked(bool(ext.config.get("grey")))
        self.body.addWidget(self.sure)
        self.add_footer_button(tr("wish_grey_no"), on_click=self._no, left=True)
        self.yes = self.add_footer_button(tr("wish_grey_yes"), "primary", self._yes)
        for signal in (self.sure.toggled, self.any.toggled, self.key.textChanged):
            signal.connect(lambda *_: self._can())
        self._can()

    def chosen(self) -> list[str]:
        return [key for key, chip in self.shops.items() if chip.isChecked()]

    def _can(self) -> None:
        anywhere = self.any.isChecked()
        self.keybox.setVisible(anywhere)
        self.yes.setEnabled(self.sure.isChecked() and (bool(self.key.text().strip()) if anywhere else bool(self.chosen())))

    def _no(self) -> None:
        self.ext.config.set("grey", False)
        self.reject()

    def _yes(self) -> None:
        self.ext.config.set("grey_shops", self.chosen())
        self.ext.config.set("grey_any", self.any.isChecked())
        self.ext.config.set("grey", True)
        self.ext.set_grey_key(self.key.text().strip())
        self.accept()


def ask_grey(ext, parent) -> bool:
    dialog = GreyMarket(ext, parent)
    done = bool(dialog.exec())
    dialog.deleteLater()
    return done


class AddWish(PlayraxDialog):
    """Finding a game by its name."""

    INSIDE = True

    def __init__(self, ext, parent=None):
        super().__init__(tr("wish_add"), parent, size=(620, 560))
        self.ext, self._ticket = ext, 0
        self.words = SearchField(tr("wish_search"))
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(500)
        self._typed.timeout.connect(self._look)
        self.words.textChanged.connect(lambda _t: self._typed.start())
        self.words.returnPressed.connect(self._look)
        self.body.addWidget(self.words)
        self.said = label(tr("wish_add_text"), "muted", wrap=True)
        self.body.addWidget(self.said)
        self.scroll, inside = ScrollArea(), QWidget()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list = QVBoxLayout(inside)
        self.list.setContentsMargins(0, 0, 8, 0)
        self.list.setSpacing(6)
        self.list.addStretch()
        self.scroll.setWidget(inside)
        self.body.addWidget(self.scroll, 1)
        self.add_footer_button(tr("wish_done"), "primary", self.accept)
        self.words.setFocus()

    def _look(self) -> None:
        self._typed.stop()
        words = self.words.text().strip()
        if len(words) < 2:
            return
        self._ticket += 1
        ticket = self._ticket
        self.said.setText(tr("wish_looking"))

        def there(some: list) -> None:
            if ticket != self._ticket or not shiboken6.isValid(self):
                return
            self.said.setText("" if some else tr("wish_not_found"))
            while self.list.count() > 1:
                discard(self.list.takeAt(0).widget())
            for one in some:
                self.list.insertWidget(self.list.count() - 1, Finding(self.ext, one))
        self.ext.run_async(deals.search, words, on_done=there, on_error=lambda exc: shiboken6.isValid(self) and self.said.setText(tr("wish_no_answer")))


class Finding(QWidget):
    """A game that was found, with its picture, to put on the list."""

    def __init__(self, ext, one):
        super().__init__()
        from . import money
        self.one = one
        self.setFixedHeight(56)
        row = QHBoxLayout(self)
        row.setContentsMargins(124, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(label(one.title, wrap=True), 1)
        row.addWidget(label(tr("wish_from", price=money(one.cheapest)) if one.cheapest else "", "muted", size=9.2))
        there = ext.find(one.title, one.app) is not None
        add = button(tr("wish_there" if there else "wish_add_one"), None if there else "primary", compact=True)
        add.setEnabled(not there)
        add.clicked.connect(lambda: (ext.add(one.title, app=one.app, shark=one.shark, picture=one.picture), add.setText(tr("wish_there")), add.setEnabled(False)))
        row.addWidget(add)

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        paint_art(p, QRectF(0, 3, 110, 50), self.one.picture, self, self.one.title, 5)


# ── bundles ──────────────────────────────────────────────────────────────────
def left_words(one) -> str:
    left = (one.ends - time.time()) / 86400 if one.ends else 0
    return "" if left <= 0 else tr("wish_days", n=round(left)) if left >= 2 else tr("wish_hours", n=max(1, round(left * 24)))


class BundleCard(Kept):
    """A bundle: a few of its games as pictures, what it is called, and what it costs, as a sentence."""

    HIGH, PICTURES = 212, 4

    def __init__(self, page: "WishlistPage", one):
        super().__init__()
        from . import bundle_words
        self.page, self.ext, self.one = page, page.ext, one
        self.setFixedHeight(self.HIGH)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(300)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(one.title)
        wanted = {deals.plain(w.title): w.title for w in self.ext.wishes.values()}
        self.wanted = [wanted[deals.plain(g)] for g in one.games if deals.plain(g) in wanted]
        # Those somebody wants first, so that they see why it is of interest.
        self.names = sorted(one.games, key=lambda g: deals.plain(g) not in wanted)[:self.PICTURES]
        self.costs = bundle_words(one)
        self._pictures: list[str] = []

    def named(self) -> None:
        """Pictures were found for some names: painted again where one of its games is among them."""
        if [str((self.ext.about_name(n) or {}).get("picture") or "") for n in self.names] != self._pictures:
            self.forget()

    def looks(self) -> tuple:
        return self.underMouse() or self.hasFocus(), *(self.arrived(a) for a in self._pictures)

    def draw(self, p: QPainter) -> None:
        t, one = theme(), self.one
        self._pictures = [str((self.ext.about_name(n) or {}).get("picture") or "") for n in self.names]
        box, near = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.underMouse() or self.hasFocus()
        p.setPen(QPen(t.c("accent" if near else "border"), 1))
        p.setBrush(t.c("elevated" if near else "surface"))
        p.drawRoundedRect(box, t.round(12), t.round(12))
        inner = QRectF(12, 12, self.width() - 24, 0)
        many = max(1, len(self.names))
        wide = min((inner.width() - 6 * (many - 1)) / many, 260.0)
        high = min(88.0, wide * 0.467)
        for i, name in enumerate(self.names):
            paint_art(p, QRectF(inner.left() + i * (wide + 6), inner.top() + (88 - high) / 2, wide, high), self._pictures[i], self, name, 6)
        y = 110.0

        def write(words: str, size: float, colour: str, *, bold: bool = False, right: str = "") -> None:
            nonlocal y
            font, room = _font(size, bold), inner.width()
            if right:
                small = _font(9)
                taken = QFontMetricsF(small).horizontalAdvance(right)
                p.setFont(small)
                p.setPen(t.c("text_muted"))
                p.drawText(QRectF(inner.right() - taken - 2, y, taken + 4, 22), Qt.AlignmentFlag.AlignVCenter, right)
                room -= taken + 14
            p.setFont(font)
            p.setPen(t.c(colour))
            p.drawText(QRectF(inner.left(), y, room, 22), Qt.AlignmentFlag.AlignVCenter, QFontMetricsF(font).elidedText(words, Qt.TextElideMode.ElideRight, room))
            y += 23
        write(one.title, 11.4, "text", bold=True, right="  ·  ".join(filter(None, (one.shop, left_words(one)))))
        write(self.costs, 9.8, "success" if one.costs[0] else "text_muted", bold=True)
        write(tr("wish_bundle_wanted", names=", ".join(self.wanted)) if self.wanted else ", ".join(one.games), 9.2, "accent" if self.wanted else "text_muted", bold=bool(self.wanted))
        write(tr("wish_bundle_open"), 9, "text" if near else "text_faint")

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.page.show_bundle(self.one)

    def keyPressEvent(self, e):                                  # noqa: N802
        self.page.show_bundle(self.one) if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Space) else super().keyPressEvent(e)


class BundleGame(QWidget):
    """One game in a bundle: its picture and name, whether somebody has it already, and a heart to want it."""

    WIDE, HIGH = 174, 122

    def __init__(self, ext, name: str):
        super().__init__()
        self.ext, self.name = ext, name
        self.setFixedSize(self.WIDE, self.HIGH)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.has = ext.has(name)
        self.setToolTip(name)
        if not self.has:
            self.heart = IconButton("heart", tr("wish_chip_tip"), 28, 14, self)
            self.heart.move(self.WIDE - 34, 5)
            self.heart.clicked.connect(self._turn)
            self._say()

    def _say(self) -> None:
        self.on = self.ext.find(self.name) is not None
        self.heart.set_icon_name("heart_filled" if self.on else "heart")

    def _turn(self) -> None:
        there = self.ext.find(self.name)
        if there is not None:
            self.ext.drop(there.key)
        else:
            about = self.ext.about_name(self.name) or {}
            self.ext.add(self.name, app=str(about.get("app") or ""), picture=str(about.get("picture") or ""))
        self._say()

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        t, p = theme(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        about = self.ext.about_name(self.name) or {}
        paint_art(p, QRectF(0, 0, self.WIDE, 83), str(about.get("picture") or ""), self, self.name)
        font = _font(9, True)
        p.setFont(font)
        p.setPen(t.c("text"))
        p.drawText(QRectF(0, 87, self.WIDE, 17), Qt.AlignmentFlag.AlignVCenter, QFontMetricsF(font).elidedText(self.name, Qt.TextElideMode.ElideRight, self.WIDE))
        if self.has:
            p.setFont(_font(8.4))
            p.setPen(t.c("success"))
            p.drawText(QRectF(0, 103, self.WIDE, 16), Qt.AlignmentFlag.AlignVCenter, tr("wish_owned"))


class OneBundle(PlayraxDialog):
    """What is in a bundle, by what has to be paid for it."""

    INSIDE = True

    def __init__(self, ext, one, parent=None):
        from . import bundle_words
        super().__init__(one.title, parent, size=(820, 720), subtitle="  ·  ".join(filter(None, (one.shop, left_words(one)))))
        self.ext = ext
        self.body.addWidget(label(bundle_words(one) + (". " + tr("wish_bundle_how") + "." if len(one.tiers) > 1 and not one.own_choice else ""), "muted", wrap=True))
        scroll, inside = ScrollArea(), QWidget()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay = QVBoxLayout(inside)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(8)
        for i, (price, names) in enumerate(one.tiers):
            if i:
                lay.addSpacing(10)
            lay.addWidget(label(tr("wish_tier_own" if not price else "wish_tier_first" if not i else "wish_tier_more", price=price), bold=True, size=11.4))
            holder = QWidget()
            flow = FlowLayout(holder, 12, 12)
            for name in names:
                flow.addWidget(BundleGame(ext, name))
            lay.addWidget(holder)
        lay.addStretch()
        scroll.setWidget(inside)
        self.body.addWidget(scroll, 1)
        ext.news.named.connect(self._named)
        has = sum(ext.has(g) for g in one.games)
        if has:
            self.body.addWidget(label(tr("wish_bundle_have", n=has, of=len(one.games)), "success", size=9.4))
        self.add_footer_button(tr("wish_done"), on_click=self.accept)
        self.add_footer_button(tr("wish_open_at", shop=one.shop), "primary", lambda: ext.api.ui.open_url(one.address))

    def _named(self) -> None:
        if shiboken6.isValid(self):
            for one in self.findChildren(BundleGame):
                one.update()


# ── the page ─────────────────────────────────────────────────────────────────
class Coming(QWidget):
    """Prices on their way: who is asked and how far that is, or with ``many`` the places of the games that come next."""

    def __init__(self, ext, many: int = 0, parent=None):
        super().__init__(parent)
        self.ext, self.many = ext, many
        self.setFixedHeight(min(many, 3) * (WishRow.HIGH + 10) if many else 42)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._ticker = QTimer(self)
        self._ticker.setInterval(33)
        self._ticker.timeout.connect(self.update)

    def showEvent(self, e):                                      # noqa: N802 – Qt
        super().showEvent(e)
        self._ticker.start()

    def hideEvent(self, e):                                      # noqa: N802 – Qt
        super().hideEvent(e)
        self._ticker.stop()

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        t, p = theme(), QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        if self.many:
            self._places(p, t)
            return
        who, many, of = self.ext.step or ("steam", 0, 0)
        wide, share = float(self.width()), many / of if of else 0.0
        p.setFont(_font(10.4, True))
        p.setPen(t.c("text"))
        p.drawText(QRectF(0, 0, wide - 90, 22), Qt.AlignmentFlag.AlignVCenter, QFontMetricsF(p.font()).elidedText(tr(f"wish_step_{who}"), Qt.TextElideMode.ElideRight, wide - 90))
        p.setFont(_font(9.2))
        p.setPen(t.c("text_muted"))
        if of:
            p.drawText(QRectF(0, 0, wide, 22), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, tr("wish_step_of", n=many, of=of))
        bar = QRectF(0, 30, wide, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(t.c("text", 0.1))
        p.drawRoundedRect(bar, 2, 2)
        p.setBrush(t.c("accent"))
        now = time.monotonic()
        if share:
            p.drawRoundedRect(QRectF(0, 30, max(4.0, wide * share), 4), 2, 2)
        else:                                                    # nobody has answered yet
            at = (now * 0.6) % 1.25 - 0.25
            p.drawRoundedRect(QRectF(max(0.0, wide * at), 30, min(wide * 0.25, wide * (1 - at), wide * (at + 0.25)), 4), 2, 2)

    def _places(self, p: QPainter, t) -> None:
        now, wide = time.monotonic(), float(self.width())
        for i in range(min(self.many, 3)):
            box = QRectF(0.5, 0.5 + i * (WishRow.HIGH + 10), wide - 1, WishRow.HIGH - 1)
            glow = 0.045 + 0.03 * (0.5 + 0.5 * math.sin(now * 3.2 - i * 0.7))
            p.setPen(QPen(t.c("border"), 1))
            p.setBrush(t.c("surface"))
            p.setOpacity(1.0 - 0.28 * i)
            p.drawRoundedRect(box, t.round(10), t.round(10))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("text", glow))
            art = 120 if wide < 620 else WishRow.ART.width()
            p.drawRoundedRect(QRectF(10, box.top() + 9.5, art, WishRow.ART.height()), t.round(6), t.round(6))
            for y, long, high in ((16, 0.30, 13), (42, 0.16, 12), (68, 0.42, 20)):
                p.drawRoundedRect(QRectF(art + 26, box.top() + y, (wide - art - 60) * long, high), 4, 4)


class WishlistPage(QWidget):
    def __init__(self, ext, parent=None):
        super().__init__(parent)
        self.ext, self.on = ext, "wishes"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(12)
        self._top = QHBoxLayout()
        self._top.setContentsMargins(26, 0, 26, 0)
        self._top.setSpacing(10)
        self._top.addWidget(label(tr("wish_title"), "title"))
        self._top.addSpacing(8)
        self.chips = {}
        for key, words in (("wishes", tr("wish_mine")), ("bundles", tr("wish_bundles"))):
            chip = Chip(words)
            chip.setFixedHeight(28)
            chip.setChecked(key == self.on)
            chip.clicked.connect(lambda _on, k=key: self.to(k))
            self._top.addWidget(chip)
            self.chips[key] = chip
        self._top.addStretch()
        lay.addLayout(self._top)

        self.bar = QWidget()
        bar = FlowLayout(self.bar, 8, 8)
        bar.setContentsMargins(26, 0, 26, 0)
        self.add_btn = button(tr("wish_add"), "primary", icon_name="plus", on_click=self.add_one)
        self.steam_btn = button("", icon_name="download", on_click=self._steam)
        self.words = SearchField(tr("wish_filter"))
        self.words.setFixedWidth(190)
        self.words.textChanged.connect(lambda _t: self._from_the_top())
        self.order = QComboBox()
        for key in ORDERS:
            self.order.addItem(tr(f"wish_order_{key}"), key)
        self.order.setCurrentIndex(max(0, self.order.findData(ext.config.get("order"))))
        self.order.currentIndexChanged.connect(lambda _i: ext.config.set("order", self.order.currentData()))
        self.shows = {}
        for one in (self.add_btn, self.steam_btn, self.words, self.order):
            bar.addWidget(one)
        for key in SHOWS:
            chip = self.shows[key] = Chip(tr(f"wish_show_{key}"))
            chip.setFixedHeight(32)
            chip.clicked.connect(lambda _on, k=key: ext.config.set("show", k))
            bar.addWidget(chip)
        self.only = Chip(tr("wish_only_steam"))
        self.only.setFixedHeight(32)
        self.only.setToolTip(tr("wish_only_steam_tip"))
        self.only.clicked.connect(lambda on: ext.config.set("places_out", [p for p in PLACES if p != "steam"] if on else []))
        bar.addWidget(self.only)
        lay.addWidget(self.bar)

        self.bundle_bar = QWidget()
        bar = FlowLayout(self.bundle_bar, 8, 8)
        bar.setContentsMargins(26, 0, 26, 0)
        self.which, self.kinds = "all", {}
        for key in ("all", "wanted", "soon"):
            chip = self.kinds[key] = Chip(tr(f"wish_bundles_{key}"))
            chip.setFixedHeight(28)
            chip.setChecked(key == "all")
            chip.clicked.connect(lambda _on, k=key: self._bundles_of(k))
            bar.addWidget(chip)
        lay.addWidget(self.bundle_bar)

        self.scroll = ScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _v: self.rows.place())
        inside = QWidget()
        self.list = QVBoxLayout(inside)
        self.list.setContentsMargins(26, 0, 26, 26)
        self.list.setSpacing(10)
        self.rows = WishRows(self)
        self.rows.hide()
        self.scroll.setWidget(inside)
        lay.addWidget(self.scroll, 1)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(200)                              # prices come in by the dozen: once for all that came together
        self._soon.timeout.connect(self.refresh)
        ext.news.changed.connect(self._soon.start)
        ext.news.named.connect(self._named)
        self._two = None
        self.refresh()

    # ── what is shown ──
    def to(self, key: str) -> None:
        self.on = key
        for name, chip in self.chips.items():
            chip.setChecked(name == key)
        self._from_the_top()

    def _from_the_top(self) -> None:
        self.scroll.verticalScrollBar().setValue(0)
        self.refresh()

    def _bundles_of(self, which: str) -> None:
        self.which = which
        for key, chip in self.kinds.items():
            chip.setChecked(key == which)
        self._from_the_top()

    def _named(self) -> None:
        for card in self.findChildren(BundleCard):
            card.named()

    def showEvent(self, e):                                      # noqa: N802 – Qt
        super().showEvent(e)
        self.ext.looked()

    def resizeEvent(self, e):                                    # noqa: N802 – Qt
        super().resizeEvent(e)
        if self.on == "bundles" and self._two is not None and (self.width() >= 1000) != self._two:
            self._soon.start()

    def _sorted(self) -> list:
        ext, order, show = self.ext, self.ext.config.get("order"), self.ext.config.get("show")
        words = self.words.text().casefold().split()
        some = [w for w in ext.wishes.values() if not ext.waiting(w) and all(x in w.title.casefold() for x in words)]
        best = {w.key: ext.best(w) for w in some}
        fits = {"sale": lambda w: best[w.key] is not None and best[w.key].off > 0, "price": lambda w: bool(ext.why(w)), "watched": ext.wanted, "later": lambda w: not w.out}.get(show)
        some = [w for w in some if fits is None or fits(w)]
        keys = {"off": lambda w: (ext.owned(w), not ext.why(w), -(best[w.key].off if best[w.key] else -1), w.title.casefold()), "price": lambda w: (best[w.key] is None, best[w.key].price if best[w.key] else 0), "name": lambda w: w.title.casefold(), "added": lambda w: -w.added}
        return sorted(some, key=keys.get(order, keys["off"]))

    def refresh(self) -> None:
        if not shiboken6.isValid(self):
            return
        ext, wishes = self.ext, self.on == "wishes"
        at = self.scroll.verticalScrollBar().value()
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget() is self.rows:
                self.rows.hide()
            elif item.widget() is not None:
                discard(item.widget())
        self.bar.setVisible(wishes and bool(ext.wishes))
        self.bundle_bar.setVisible(not wishes)
        self.chips["wishes"].setText(tr("wish_mine") + (f"  {len(ext.wishes)}" if ext.wishes else ""))
        self.chips["bundles"].setText(tr("wish_bundles") + (f"  {len(ext.shown_bundles())}" if ext.bundles else ""))
        for chip in self.chips.values():
            chip.updateGeometry()
        synced = bool(ext.config.get("steam_sync"))
        self.steam_btn.setText(tr("wish_steam_on" if synced else "wish_steam_go"))
        self.steam_btn.set_icon_name("check" if synced else "download")
        for key, chip in self.shows.items():
            chip.setChecked(key == (ext.config.get("show") or "all"))
        self.only.setChecked(ext.places() == {"steam"})
        self._wishes() if wishes else self._bundles()
        if self.isVisible():
            ext.looked()
        self._foot()
        self.list.addStretch()
        QTimer.singleShot(0, self, lambda: self.scroll.verticalScrollBar().setValue(at))

    def _wishes(self) -> None:
        ext = self.ext
        if not ext.wishes:
            self.list.addWidget(self._begin())
            return
        some = self._sorted()
        behind = sum(ext.waiting(w) for w in ext.wishes.values())
        if ext.busy and (behind or not ext.when):
            self.list.addWidget(Coming(ext))
        elif time.time() < ext.wait_until:
            self.list.addWidget(label(tr("wish_wait", time=clocks.text(ext.wait_until + 60)), "warning", wrap=True, size=9.4))
        self.list.addWidget(self.rows)
        self.rows.setVisible(bool(some))
        self.rows.put(some)
        if behind:
            self.list.addWidget(Coming(ext, behind))
        if not some and not behind:
            self.list.addWidget(EmptyState("search", tr("wish_nothing_fits"), tr("wish_nothing_fits_text")))

    def _begin(self) -> QWidget:
        """An empty list: the two ways to begin, and what this is for."""
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 40, 0, 0)
        lay.setSpacing(10)
        lay.addWidget(EmptyState("heart", tr("wish_empty"), tr("wish_empty_text")))
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch()
        self.go = button(tr("wish_steam_go"), "primary", icon_name="download", on_click=self._steam)
        self.go.setMinimumHeight(40)
        row.addWidget(self.go)
        other = button(tr("wish_add"), icon_name="plus", on_click=self.add_one)
        other.setMinimumHeight(40)
        row.addWidget(other)
        row.addStretch()
        lay.addLayout(row)
        return holder

    def _bundles(self) -> None:
        ext = self.ext
        self.list.addWidget(label(tr("wish_bundles_text"), "muted", wrap=True, size=9.6))
        some = ext.shown_bundles()
        mine = {b.id for w in ext.wishes.values() for b in ext.in_bundles(w)}
        if self.which == "wanted":
            some = [b for b in some if b.id in mine]
        some.sort(key=(lambda b: b.ends or 1e12) if self.which == "soon" else (lambda b: (b.id not in mine, -b.began)))
        self._two = self.width() >= 1000
        across = 2 if self._two else 1
        for i in range(0, len(some), across):
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            for one in some[i:i + across]:
                row.addWidget(BundleCard(self, one), 1)
            if len(some[i:i + across]) < across:
                row.addStretch(1)
            self.list.addWidget(holder)
        if not some:
            self.list.addWidget(EmptyState("gift", tr("wish_no_bundles_wanted" if self.which == "wanted" else "wish_no_bundles"), ""))

    def _foot(self) -> None:
        ext = self.ext
        credit = QWidget()
        row = QHBoxLayout(credit)
        row.setContentsMargins(0, 6, 0, 0)
        row.setSpacing(6)
        age = int((time.time() - ext.when) / 60)
        row.addWidget(label(tr("wish_looking") if ext.busy else "" if not ext.when else tr("wish_just_now") if age < 2 else tr("wish_ago_minutes", n=age) if age < 90 else tr("wish_ago_hours", n=round(age / 60)), "faint", size=8.8))
        again = button(tr("wish_look"), "link", on_click=ext.look)
        again.setEnabled(not ext.busy)
        again.setToolTip(ext.trouble)
        row.addWidget(again)
        row.addSpacing(16)
        row.addWidget(label(tr("wish_credit"), "faint", size=8.8))
        for name, address in (*deals.CREDITS, *((("gg.deals", "https://gg.deals"),) if ext.config.get("grey") else ())):
            row.addWidget(button(name, "link", on_click=lambda _=False, a=address: ext.api.ui.open_url(a)))
        row.addStretch()
        self.list.addWidget(credit)

    # ── what can be done ──
    def _steam(self) -> None:
        ext = self.ext
        if ext.config.get("steam_sync"):
            menu = make_menu(self)
            menu.addAction(icon("refresh", 14), tr("wish_steam_again")).triggered.connect(ext.look)
            menu.addAction(icon("external", 14), tr("wish_steam_page")).triggered.connect(lambda: ext.api.ui.open_url("https://store.steampowered.com/wishlist/"))
            menu.addSeparator()
            menu.addAction(icon("close", 14), tr("wish_steam_stop")).triggered.connect(lambda: ext.config.set("steam_sync", False))
            popup_below(menu, self.steam_btn)
            menu.deleteLater()
            return
        self.steam_btn.setEnabled(False)

        def done(many: int, there: bool) -> None:
            if not shiboken6.isValid(self):
                return
            self.steam_btn.setEnabled(True)
            if there:
                ext.toast(tr("wish_steam_done", n=many), "success")
            else:
                ext.api.ui.alert(tr("wish_steam_go"), tr("wish_steam_nothing"))
        ext.bring(done)

    def add_one(self) -> None:
        dialog = AddWish(self.ext, self.window())
        dialog.exec()
        dialog.deleteLater()

    def show_one(self, one) -> None:
        dialog = OneWish(self.ext, one, self.window())
        dialog.exec()
        dialog.deleteLater()

    def show_bundle(self, one) -> None:
        dialog = OneBundle(self.ext, one, self.window())
        dialog.exec()
        dialog.deleteLater()

    def menu(self, one, under: QWidget) -> None:
        menu = make_menu(self)
        menu.addAction(icon("list", 14), tr("wish_prices")).triggered.connect(lambda: self.show_one(one))
        heard = self.ext.wanted(one)
        menu.addAction(icon("star" if heard else "star_filled", 14), tr("wish_unwatch" if heard else "wish_watch")).triggered.connect(lambda: self.ext.watch(one.key, not heard))
        if one.app:
            menu.addAction(icon("external", 14), "Steam").triggered.connect(lambda: self.ext.api.ui.open_url(f"https://store.steampowered.com/app/{one.app}/"))
            menu.addAction(icon("external", 14), "SteamDB").triggered.connect(lambda: self.ext.api.ui.open_url(f"https://steamdb.info/app/{one.app}/"))
        menu.addSeparator()
        menu.addAction(icon("trash", 14), tr("wish_drop")).triggered.connect(lambda: self.ext.drop(one.key))
        popup_below(menu, under)
        menu.deleteLater()

    def set_room(self, room: int) -> None:
        self._top.setContentsMargins(26, 0, max(26, room + 14), 0)

    def corner_buttons(self) -> list:
        return [("gear", tr("wish_settings"), lambda _under: self.ext.api.ui.open_settings("ext:wishlist:wishlist"))]


class Settings(QWidget):
    def __init__(self, ext, parent=None):
        super().__init__(parent)
        from . import HOURS
        self.ext, config = ext, ext.config
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        lay.setSpacing(14)

        def toggle(card: Card, key: str) -> ToggleRow:
            row = ToggleRow(tr(f"wish_set_{key}"), tr(f"wish_set_{key}_hint"), bool(config.get(key)))
            row.toggled.connect(lambda on: config.set(key, bool(on)))
            card.add(row)
            return row

        def choice(card: Card, key: str, some: list) -> None:
            box = QComboBox()
            for value, words in some:
                box.addItem(words, value)
            box.setCurrentIndex(max(0, box.findData(config.get(key))))
            box.currentIndexChanged.connect(lambda _i: config.set(key, box.currentData()))
            card.add(FormRow(tr(f"wish_set_{key}"), box, tr(f"wish_set_{key}_hint")))

        def chips(title: str, hint: str, key: str, some: list) -> None:
            if not some:
                return
            card, holder = Card(), QWidget()
            card.add(label(tr(title), bold=True))
            card.add(label(tr(hint), "muted", wrap=True, size=9))
            flow = FlowLayout(holder, 6, 6)
            for value, name in some:
                chip = Chip(name)
                chip.setChecked(value not in (config.get(key) or []))
                chip.clicked.connect(lambda on, v=value, k=key: config.set(k, [s for s in config.get(k) or [] if s != v] + ([] if on else [v])))
                flow.addWidget(chip)
            card.add(holder)
            lay.addWidget(card)
        card = Card()
        card.add(label(tr("wish_hear_title"), bold=True))
        choice(card, "which", [(k, tr(f"wish_which_{k}")) for k in ("all", "mine", "chosen")])
        choice(card, "badge", [(k, tr(f"wish_badge_{k}")) for k in ("new", "all", "off")])
        lay.addWidget(card)

        card = Card()
        card.add(label(tr("wish_when_to_tell"), bold=True))
        toggle(card, "tell")
        choice(card, "off", [(0, tr("wish_never")), *((n, tr("wish_off_at", n=n)) for n in (10, 20, 25, 33, 50, 66, 75, 80, 90))])
        choice(card, "under", [(0, tr("wish_any_price")), *((n, tr("wish_at_most", price=f"${n}")) for n in (5, 10, 15, 20, 30, 40))])
        for key in ("lowest", "bundles", "free", "released", "new_bundles", "owned"):
            toggle(card, key)
        lay.addWidget(card)
        chips("wish_places", "wish_places_hint", "places_out", [(k, name or tr("wish_other_place")) for k, name in PLACES.items()])
        chips("wish_shops", "wish_shops_hint", "shops_out", list(SHOPS.items()))
        card = Card()
        card.add(label(tr("wish_grey_name"), bold=True))
        card.add(label(tr("wish_grey_set"), "muted", wrap=True, size=9))
        self.grey = label("", size=9.4, wrap=True)
        row = QHBoxLayout()
        row.addWidget(self.grey, 1)
        self.grey_go = button("", on_click=lambda: (ask_grey(ext, self.window()), self._say_grey()))
        row.addWidget(self.grey_go)
        card.body.addLayout(row)
        self.grey_tell = toggle(card, "grey_tell")
        lay.addWidget(card)
        self._say_grey()

        chips("wish_bundle_shops", "wish_bundle_shops_hint", "bundle_shops_out", [(s, s) for s in sorted({b.shop for b in ext.bundles} | set(config.get("bundle_shops_out") or []))])
        card = Card()
        toggle(card, "steam_sync")
        choice(card, "hours", [(h, tr("wish_every", n=h)) for h in HOURS])
        country = QLineEdit(str(config.get("country") or ""))
        country.setPlaceholderText(ext.country)
        country.setMaxLength(2)
        country.setFixedWidth(70)
        country.editingFinished.connect(lambda: config.set("country", country.text().strip().upper()))
        card.add(FormRow(tr("wish_country"), country, tr("wish_country_hint")))
        row = QHBoxLayout()
        self.go = button(tr("wish_look"), icon_name="refresh", on_click=ext.look)
        row.addWidget(self.go)
        row.addWidget(button(tr("wish_clear"), icon_name="trash", on_click=self._clear))
        row.addStretch()
        card.body.addLayout(row)
        lay.addWidget(card)
        lay.addWidget(label(tr("wish_dollars"), "muted", wrap=True, size=9))
        lay.addStretch()
        ext.news.changed.connect(self._heard)

    def _heard(self) -> None:
        if shiboken6.isValid(self):
            self.go.setEnabled(not self.ext.busy)
            self._say_grey()

    def _say_grey(self) -> None:
        if not shiboken6.isValid(self):
            return
        on = bool(self.ext.config.get("grey"))
        self.grey.setText(tr("wish_grey_bad_key") if on and self.ext.grey_trouble == "key" else tr("wish_grey_is_on" if on else "wish_grey_is_off"))
        self.grey_go.setText(tr("wish_grey_change" if on else "wish_grey_about"))
        self.grey_tell.setVisible(on and bool(self.ext.config.get("grey_any")))

    def _clear(self) -> None:
        if confirm(self, tr("wish_clear"), tr("wish_clear_text"), ok_text=tr("wish_clear"), danger=True):
            self.ext.config.set("steam_sync", False)
            for key in list(self.ext.wishes):
                self.ext.drop(key)


__all__ = ["AddWish", "GreyMarket", "OneBundle", "OneWish", "Settings", "WishlistPage"]
