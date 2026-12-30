"""The page with what somebody wishes for, the bundles there are, and the one in Settings."""

from __future__ import annotations

import time

import shiboken6
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import Card, Chip, EmptyState, FlowLayout, FormRow, IconButton, PlayraxDialog, ScrollArea, SearchField, ToggleRow, button, confirm, discard, icon, label, make_menu, picture, popup_below, theme

from . import deals
from .deals import SHOPS

ORDERS = ("off", "price", "name", "added")


def _font(size: float, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(theme().families())
    font.setPointSizeF(size)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


class WishRow(QWidget):
    """One game: its picture, the best price there is and where, how low it ever was, and what it is on Steam."""

    HIGH = 92

    def __init__(self, page: "WishlistPage", one):
        super().__init__(page)
        self.page, self.ext, self.one = page, page.ext, one
        self.setFixedHeight(self.HIGH)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setAccessibleName(one.title)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 12, 0)
        row.setSpacing(6)
        row.addStretch()
        best = self.ext.best(one)
        self.get = button(tr("wish_get"), "primary" if self.ext.why(one) else None, on_click=lambda: self.ext._open(one))
        self.get.setEnabled(best is not None or bool(one.app))
        row.addWidget(self.get)
        more = IconButton("more", tr("wish_more"), 32, 15)
        more.clicked.connect(lambda: page.menu(one, more))
        row.addWidget(more)

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        from . import money
        t, p, one, ext = theme(), QPainter(self), self.one, self.ext
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(t.c("border"), 1))
        p.setBrush(t.c("elevated" if self.underMouse() else "surface"))
        p.drawRoundedRect(box, t.round(10), t.round(10))
        art, shape = QRectF(10, 10, 154, 72), QPainterPath()
        shape.addRoundedRect(art, t.round(6), t.round(6))
        p.save()
        p.setClipPath(shape)
        p.fillRect(art, t.c("elevated"))
        found = picture(one.picture, 320, self) if one.picture else None
        if found is not None and not found.isNull():
            k = min(found.width() / art.width(), found.height() / art.height())
            part = QRectF(0, 0, art.width() * k, art.height() * k)
            part.moveCenter(QRectF(found.rect()).center())
            p.drawImage(art, found, part)
        else:
            p.drawPixmap(round(art.center().x() - 11), round(art.center().y() - 11), icon("heart", 22, t.c("text_faint")).pixmap(22, 22))
        p.restore()
        x, end = 180.0, float(self.get.x() - 14)
        room = end - x

        def write(at_x: float, y: float, words: str, size: float, colour: str, *, bold: bool = False, wide: float = 0.0) -> float:
            font = _font(size, bold)
            metrics = QFontMetricsF(font)
            words = metrics.elidedText(words, Qt.TextElideMode.ElideRight, wide or max(0.0, end - at_x))
            p.setFont(font)
            p.setPen(t.c(colour))
            p.drawText(QRectF(at_x, y, metrics.horizontalAdvance(words) + 4, 22), Qt.AlignmentFlag.AlignVCenter, words)
            return metrics.horizontalAdvance(words)
        now, best, why = ext.prices.get(one.key), ext.best(one), ext.why(one)
        write(x, 10, one.title if not one.title.startswith("#") else tr("wish_looking"), 11, "text", bold=True, wide=room)
        if ext.owned(one):
            write(x, 34, tr("wish_owned"), 9.4, "success")
        elif not one.out:
            write(x, 34, tr("wish_not_out"), 9.4, "text_muted")
        elif best is None:
            write(x, 34, tr("wish_no_price") if now is not None else tr("wish_looking"), 9.4, "text_muted")
        else:
            at = x + write(x, 34, money(best.price), 12.5, "success" if why else "text", bold=True) + 10
            if best.off:
                at += write(at, 34, f"−{best.off} %", 9.8, "success", bold=True) + 8
                wide = write(at, 34, money(best.usual), 9.2, "text_faint")
                p.drawLine(QPointF(at, 45), QPointF(at + wide, 45))
                at += wide + 10
            write(at, 34, SHOPS[best.shop], 9.4, "text_muted")
        some = []
        if why:
            some.append(tr(f"wish_why_{why}"))
        if one.target:
            some.append(tr("wish_target_is", price=money(one.target)))
        if now is not None and now.lowest and best is not None and best.price > now.lowest + 0.005:
            some.append(tr("wish_lowest_was", price=money(now.lowest), when=time.strftime("%m/%Y", time.localtime(now.lowest_when)) if now.lowest_when else "–"))
        if now is not None and now.steam and not (best is not None and best.shop == "1" and now.steam == money(best.price)):
            some.append(f"Steam {now.steam}" + (f" (−{now.steam_off} %)" if now.steam_off else ""))
        if ext.in_bundles(one):
            some.append(tr("wish_in_bundle"))
        write(x, 58, "  ·  ".join(some), 8.8, "text_muted")

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.page.show_one(self.one)

    def contextMenuEvent(self, _e):                              # noqa: N802
        self.page.menu(self.one, self)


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
    """Every shop's price for one game, and what somebody would pay."""

    INSIDE = True

    def __init__(self, ext, one, parent=None):
        from . import money
        super().__init__(one.title, parent, size=(600, 600))
        self.ext, self.one = ext, one
        now = ext.prices.get(one.key) or deals.Prices()
        row = QHBoxLayout()
        self.target = QLineEdit(f"{one.target:.2f}" if one.target else "")
        self.target.setPlaceholderText(tr("wish_target_none"))
        self.target.setMaximumWidth(130)
        row.addWidget(label(tr("wish_target"), size=10))
        row.addWidget(self.target)
        row.addStretch()
        self.quiet = ToggleRow(tr("wish_quiet"), "", one.quiet)
        self.body.addLayout(row)
        self.body.addWidget(self.quiet)
        if ext.lines.get(one.key):
            self.body.addWidget(PriceLine(ext.lines[one.key], now.lowest))
        if now.lowest:
            self.body.addWidget(label(tr("wish_lowest_was", price=money(now.lowest), when=time.strftime("%d.%m.%Y", time.localtime(now.lowest_when)) if now.lowest_when else "–"), "muted"))
        scroll, inside = ScrollArea(), QWidget()
        scroll.setWidgetResizable(True)
        lay = QVBoxLayout(inside)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        out = ext.shops()
        for deal in sorted(now.deals, key=lambda d: d.price):
            holder = QWidget()
            line = QHBoxLayout(holder)
            line.setContentsMargins(4, 3, 0, 3)
            line.addWidget(label(SHOPS[deal.shop], None if deal.shop in out else "faint"), 1)
            if deal.off:
                line.addWidget(label(f"−{deal.off} %", "success", size=9.2))
            line.addWidget(label(money(deal.price) + (f"   ({now.steam})" if deal.shop == "1" and now.steam and now.steam != money(deal.price) else ""), bold=True))
            line.addWidget(button(tr("wish_get"), compact=True, on_click=lambda _=False, a=deal.address: ext.api.ui.open_url(a)))
            lay.addWidget(holder)
        if not now.deals:
            lay.addWidget(label(tr("wish_no_price"), "muted", wrap=True))
        for bundle in ext.in_bundles(one):
            lay.addWidget(button(f"{bundle.title} – {bundle.shop}", icon_name="gift", on_click=lambda _=False, a=bundle.address: ext.api.ui.open_url(a)))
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
        self.ext.change(self.one.key, target=target, quiet=self.quiet.isChecked())
        self.accept()

    def _drop(self) -> None:
        self.ext.drop(self.one.key)
        self.accept()


class AddWish(PlayraxDialog):
    """Finding a game, or bringing the whole list from Steam."""

    INSIDE = True

    def __init__(self, ext, parent=None):
        super().__init__(tr("wish_add"), parent, size=(620, 600))
        self.ext, self._ticket = ext, 0
        self.words = SearchField(tr("wish_search"))
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(500)
        self._typed.timeout.connect(self._look)
        self.words.textChanged.connect(lambda _t: self._typed.start())
        self.words.returnPressed.connect(self._look)
        self.body.addWidget(self.words)
        self.scroll, inside = ScrollArea(), QWidget()
        self.scroll.setWidgetResizable(True)
        self.list = QVBoxLayout(inside)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(2)
        self.list.addStretch()
        self.scroll.setWidget(inside)
        self.body.addWidget(self.scroll, 1)
        self.said = label("", "muted", wrap=True)
        self.body.addWidget(self.said)
        card = Card()
        card.add(label(tr("wish_steam"), bold=True))
        card.add(label(tr("wish_steam_text"), "muted", wrap=True, size=9))
        row = QHBoxLayout()
        self.who = QLineEdit(str(ext.config.get("steam_who") or ""))
        self.who.setPlaceholderText("https://steamcommunity.com/id/…")
        row.addWidget(self.who, 1)
        self.bring = button(tr("wish_steam_go"), on_click=self._bring)
        row.addWidget(self.bring)
        card.body.addLayout(row)
        self.body.addWidget(card)
        self.add_footer_button(tr("wish_done"), "primary", self.accept)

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
                self.list.insertWidget(self.list.count() - 1, self._line(one))
        self.ext.run_async(deals.search, words, on_done=there, on_error=lambda exc: shiboken6.isValid(self) and self.said.setText(tr("wish_no_answer")))

    def _line(self, one) -> QWidget:
        from . import money
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(4, 3, 0, 3)
        row.addWidget(label(one.title, wrap=True), 1)
        row.addWidget(label(money(one.cheapest) if one.cheapest else "", "muted"))
        there = self.ext.find(one.title, one.app) is not None
        add = button(tr("wish_there" if there else "wish_add_one"), compact=True)
        add.setEnabled(not there)
        add.clicked.connect(lambda: (self.ext.add(one.title, app=one.app, shark=one.shark, picture=one.picture), add.setText(tr("wish_there")), add.setEnabled(False)))
        row.addWidget(add)
        return holder

    def _bring(self) -> None:
        who = self.who.text().strip()
        if not who:
            return
        self.bring.setEnabled(False)

        def done(many: int, wrong: str) -> None:
            if shiboken6.isValid(self):
                self.bring.setEnabled(True)
                self.said.setText(wrong or tr("wish_steam_done", n=many))
        self.ext.bring(who, done)


class BundleCard(Card):
    def __init__(self, ext, one):
        super().__init__()
        row = QHBoxLayout()
        column = QVBoxLayout()
        column.setSpacing(2)
        column.addWidget(label(one.title, bold=True, wrap=True))
        left = (one.ends - time.time()) / 86400 if one.ends else 0
        column.addWidget(label("  ·  ".join(filter(None, (one.shop, tr("wish_games", n=len(one.games)), (tr("wish_days", n=round(left)) if left >= 2 else tr("wish_hours", n=max(1, round(left * 24)))) if left else ""))), "muted", size=9))
        row.addLayout(column, 1)
        row.addWidget(button(tr("wish_get"), on_click=lambda: ext.api.ui.open_url(one.address)))
        self.body.addLayout(row)
        mine = {deals.plain(w.title) for w in ext.wishes.values()}
        for price, games in one.tiers:
            holder = QWidget()
            flow = FlowLayout(holder, 6, 5)
            words = label(price or "–", "accent", size=9.4, bold=True)
            words.setFixedHeight(22)
            words.setMinimumWidth(54)
            flow.addWidget(words)
            for name in games[:24]:
                chip = Chip(name, checkable=True, small=False)
                chip.setChecked(deals.plain(name) in mine)
                chip.setToolTip(tr("wish_chip_tip"))
                chip.clicked.connect(lambda on, n=name: ext.add(n) if on else (w := ext.find(n)) is not None and ext.drop(w.key))
                flow.addWidget(chip)
            self.add(holder)


class WishlistPage(QWidget):
    def __init__(self, ext, parent=None):
        super().__init__(parent)
        self.ext, self.on = ext, "wishes"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 14, 0, 0)
        lay.setSpacing(8)
        self._top = QHBoxLayout()
        self._top.setContentsMargins(26, 0, 26, 0)
        self._top.addWidget(label(tr("wish_title"), "title"))
        self._top.addStretch()
        lay.addLayout(self._top)
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(26, 0, 26, 0)
        row.setSpacing(8)
        self.chips = {}
        for key, words in (("wishes", tr("wish_title")), ("bundles", tr("wish_bundles"))):
            chip = Chip(words)
            chip.setChecked(key == self.on)
            chip.clicked.connect(lambda _on, k=key: self.to(k))
            row.addWidget(chip)
            self.chips[key] = chip
        self.said = label("", "muted", size=9)
        row.addWidget(self.said)
        self.again = IconButton("refresh", tr("wish_look"), 28, 13)
        self.again.clicked.connect(ext.look)
        row.addWidget(self.again)
        row.addStretch()
        self.order = QComboBox()
        for key in ORDERS:
            self.order.addItem(tr(f"wish_order_{key}"), key)
        self.order.setCurrentIndex(max(0, self.order.findData(ext.config.get("order"))))
        self.order.currentIndexChanged.connect(lambda _i: ext.config.set("order", self.order.currentData()))
        row.addWidget(self.order)
        self.add_btn = button(tr("wish_add"), "primary", icon_name="plus", on_click=self.add_one)
        row.addWidget(self.add_btn)
        lay.addWidget(holder)
        self.scroll = ScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        self.list = QVBoxLayout(inside)
        self.list.setContentsMargins(26, 6, 26, 26)
        self.list.setSpacing(10)
        self.scroll.setWidget(inside)
        lay.addWidget(self.scroll, 1)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(60)
        self._soon.timeout.connect(self.refresh)
        ext.news.changed.connect(self._soon.start)
        self.refresh()

    def to(self, key: str) -> None:
        self.on = key
        for name, chip in self.chips.items():
            chip.setChecked(name == key)
        self.scroll.verticalScrollBar().setValue(0)
        self.refresh()

    def _sorted(self) -> list:
        ext, order = self.ext, self.ext.config.get("order")
        best = {w.key: ext.best(w) for w in ext.wishes.values()}
        keys = {"off": lambda w: (not ext.why(w), -(best[w.key].off if best[w.key] else -1), w.title.casefold()), "price": lambda w: (best[w.key] is None, best[w.key].price if best[w.key] else 0), "name": lambda w: w.title.casefold(), "added": lambda w: -w.added}
        return sorted(ext.wishes.values(), key=keys.get(order, keys["off"]))

    def refresh(self) -> None:
        if not shiboken6.isValid(self):
            return
        ext = self.ext
        while self.list.count():
            item = self.list.takeAt(0)
            if item.widget() is not None:
                discard(item.widget())
        age = int((time.time() - ext.when) / 60)
        self.said.setText(tr("wish_looking") if ext.busy else "" if not ext.when else tr("wish_just_now") if age < 2 else tr("wish_ago_minutes", n=age) if age < 90 else tr("wish_ago_hours", n=round(age / 60)))
        self.said.setToolTip(ext.trouble)
        self.again.setEnabled(not ext.busy)
        self.order.setVisible(self.on == "wishes")
        if self.on == "wishes":
            for one in self._sorted():
                self.list.addWidget(WishRow(self, one))
            if not ext.wishes:
                self.list.addWidget(EmptyState("heart", tr("wish_empty"), tr("wish_empty_text")))
        else:
            some = ext.shown_bundles()
            mine = {b.id for w in ext.wishes.values() for b in ext.in_bundles(w)}
            for one in sorted(some, key=lambda b: (b.id not in mine, -b.began)):
                self.list.addWidget(BundleCard(ext, one))
            if not some:
                self.list.addWidget(EmptyState("gift", tr("wish_no_bundles"), ""))
        credit = QWidget()
        row = QHBoxLayout(credit)
        row.setContentsMargins(0, 6, 0, 0)
        row.addWidget(label(tr("wish_credit"), "faint", size=8.8))
        for name, address in deals.CREDITS:
            row.addWidget(button(name, "link", on_click=lambda _=False, a=address: ext.api.ui.open_url(a)))
        row.addStretch()
        self.list.addWidget(credit)
        self.list.addStretch()

    def add_one(self) -> None:
        dialog = AddWish(self.ext, self.window())
        dialog.exec()
        dialog.deleteLater()

    def show_one(self, one) -> None:
        dialog = OneWish(self.ext, one, self.window())
        dialog.exec()
        dialog.deleteLater()

    def menu(self, one, under: QWidget) -> None:
        menu = make_menu(self)
        menu.addAction(icon("list", 14), tr("wish_prices")).triggered.connect(lambda: self.show_one(one))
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

        def toggle(card: Card, key: str) -> None:
            row = ToggleRow(tr(f"wish_set_{key}"), tr(f"wish_set_{key}_hint"), bool(config.get(key)))
            row.toggled.connect(lambda on: config.set(key, bool(on)))
            card.add(row)

        def choice(card: Card, key: str, some: list) -> None:
            box = QComboBox()
            for value, words in some:
                box.addItem(words, value)
            box.setCurrentIndex(max(0, box.findData(config.get(key))))
            box.currentIndexChanged.connect(lambda _i: config.set(key, box.currentData()))
            card.add(FormRow(tr(f"wish_set_{key}"), box, tr(f"wish_set_{key}_hint")))
        card = Card()
        row = QHBoxLayout()
        self.go = button(tr("wish_look"), "primary", icon_name="refresh", on_click=ext.look)
        row.addWidget(self.go)
        row.addStretch()
        card.body.addLayout(row)
        choice(card, "hours", [(h, tr("wish_every", n=h)) for h in HOURS])
        lay.addWidget(card)
        card = Card()
        card.add(label(tr("wish_when_to_tell"), bold=True))
        toggle(card, "tell")
        choice(card, "off", [(0, tr("wish_never")), *((n, tr("wish_off_at", n=n)) for n in (10, 20, 25, 33, 50, 66, 75, 80, 90))])
        for key in ("lowest", "bundles", "free", "released", "new_bundles", "owned"):
            toggle(card, key)
        lay.addWidget(card)
        for title, key, some in (("wish_shops", "shops_out", list(SHOPS.items())), ("wish_bundle_shops", "bundle_shops_out", [(s, s) for s in sorted({b.shop for b in ext.bundles} | set(config.get("bundle_shops_out") or []))])):
            if not some:
                continue
            card, holder = Card(), QWidget()
            card.add(label(tr(title), bold=True))
            flow = FlowLayout(holder, 6, 6)
            for value, name in some:
                chip = Chip(name)
                chip.setChecked(value not in (config.get(key) or []))
                chip.clicked.connect(lambda on, v=value, k=key: config.set(k, [s for s in config.get(k) or [] if s != v] + ([] if on else [v])))
                flow.addWidget(chip)
            card.add(holder)
            lay.addWidget(card)
        card = Card()
        country = QLineEdit(str(config.get("country") or ""))
        country.setPlaceholderText(ext.country)
        country.setMaxLength(2)
        country.editingFinished.connect(lambda: config.set("country", country.text().strip().upper()))
        card.add(FormRow(tr("wish_country"), country, tr("wish_country_hint")))
        row = QHBoxLayout()
        row.addWidget(button(tr("wish_clear"), icon_name="trash", on_click=self._clear))
        row.addStretch()
        card.body.addLayout(row)
        lay.addWidget(card)
        lay.addWidget(label(tr("wish_dollars"), "muted", wrap=True, size=9))
        lay.addStretch()
        ext.news.changed.connect(lambda: shiboken6.isValid(self) and self.go.setEnabled(not ext.busy))

    def _clear(self) -> None:
        if confirm(self, tr("wish_clear"), tr("wish_clear_text"), ok_text=tr("wish_clear"), danger=True):
            for key in list(self.ext.wishes):
                self.ext.drop(key)


__all__ = ["AddWish", "OneWish", "Settings", "WishlistPage"]
