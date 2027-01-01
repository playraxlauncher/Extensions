"""What there is to see until a chat is open: one service as itself, or all of them, each under its own name."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import theme, tr
from playrax.api.ui import ScrollArea, button, discard, label

from .model import Account, Chat
from .pictures import badge
from .rail import mark
from .words import line, when

#: How many chats a service shows here: when it is looked at alone, and beside others.
ALONE, BESIDE = 8, 4
WIDE = 760


class Row(QWidget):
    """One chat, as one line to press."""

    opened = Signal(object)
    TALL = 56

    def __init__(self, hub, chat: Chat):
        super().__init__()
        self.hub, self.chat = hub, chat
        self.setFixedHeight(self.TALL)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(chat.name)
        hub.came.connect(self.update)

    def paintEvent(self, _e):                                    # noqa: N802 – Qt
        p, t, chat = QPainter(self), theme.current(), self.chat
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        fresh = chat.new and chat.loud != "none"
        if self.underMouse() or self.hasFocus():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("text", 0.06))
            p.drawRoundedRect(QRectF(self.rect()), t.round(10), t.round(10))
        side = QRectF(10, (self.height() - 38) / 2, 38, 38)
        badge(p, side, self.hub.pictures, chat)
        x, end = side.right() + 14, self.width() - 12.0
        p.setFont(theme.font(8.6))
        told = when(chat.time) if chat.last else ""
        wide = p.fontMetrics().horizontalAdvance(told)
        p.setPen(t.c("accent" if fresh else "text_faint"))
        p.drawText(QRectF(end - wide - 2, 9, wide + 2, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, told)
        font = theme.font(10.6, QFont.Weight.DemiBold if fresh else QFont.Weight.Medium)
        p.setFont(font)
        p.setPen(t.c("text"))
        p.drawText(QRectF(x, 8, end - x - wide - 10, 20), Qt.AlignmentFlag.AlignVCenter, QFontMetrics(font).elidedText(chat.name, Qt.TextElideMode.ElideRight, round(end - x - wide - 10)))
        if fresh:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(t.c("accent"))
            p.drawEllipse(QRectF(end - 8, 35, 8, 8))
            end -= 16
        font = theme.font(9.2)
        p.setFont(font)
        p.setPen(t.c("text" if fresh else "text_muted"))
        said = " ".join((line(chat.last, named=chat.kind != "person") if chat.last else chat.topic).split())
        p.drawText(QRectF(x, 30, end - x, 19), Qt.AlignmentFlag.AlignVCenter, QFontMetrics(font).elidedText(said, Qt.TextElideMode.ElideRight, round(end - x)))

    def enterEvent(self, _e):                                    # noqa: N802
        self.update()

    def leaveEvent(self, _e):                                    # noqa: N802
        self.update()

    def mouseReleaseEvent(self, e):                              # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.opened.emit(self.chat)

    def keyPressEvent(self, e):                                  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.opened.emit(self.chat)
        else:
            super().keyPressEvent(e)


class Mark(QWidget):
    """A service's sign."""

    def __init__(self, account: Account, side: int):
        super().__init__()
        self.account = account
        self.setFixedSize(side, side)

    def paintEvent(self, _e):                                    # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        mark(p, QRectF(self.rect()), self.account)


class Start(ScrollArea):
    """``show_for(account)`` is one service on its own, ``show_for(None)`` all of them apart from each other."""

    opened = Signal(object)                       # a Chat
    chosen = Signal(object)                       # a service to look at alone
    new_chat = Signal(object)                     # at an account
    find = Signal(object)
    settings = Signal(str)

    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self.who: Account | None = None
        self._shown: tuple = ()
        self.setWidgetResizable(True)
        self.setFrameShape(ScrollArea.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inside = QWidget()
        across = QHBoxLayout(inside)
        across.setContentsMargins(28, 24, 28, 28)
        middle = QWidget()
        middle.setMaximumWidth(WIDE)
        across.addStretch(1)
        across.addWidget(middle, 100)
        across.addStretch(1)
        self.list = QVBoxLayout(middle)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(2)
        self.setWidget(inside)
        hub.changed.connect(self.refresh)
        hub.accounts_changed.connect(self.refresh)

    def show_for(self, who: Account | None) -> None:
        self.who = who
        self.refresh()

    def _accounts(self) -> list[Account]:
        services = self.hub.services
        return [self.who] if self.who in services else services

    def recent(self, account: Account, many: int) -> list[Chat]:
        chats = [c for c in account.chats.values() if c.kind != "space" and c.there == "join" and not c.low]
        return sorted(chats, key=lambda c: (not (c.new and c.loud != "none"), not c.first, -c.time))[:many]

    def _signature(self, accounts: list[Account], many: int) -> tuple:
        return (len(self.hub.services), tuple(
            (a.id, a.how, a.me.name, tuple((c.key, c.name, c.time, c.unread, c.mentions, c.marked, bool(c.last)) for c in self.recent(a, many)))
            for a in accounts))

    def refresh(self) -> None:
        accounts = self._accounts()
        many = ALONE if len(accounts) == 1 else BESIDE
        now = self._signature(accounts, many)
        if now == self._shown:
            return
        self._shown = now
        while self.list.count():
            one = self.list.takeAt(0).widget()
            if one is not None:
                discard(one)
        if not accounts:
            return
        if len(accounts) > 1:
            new = sum(c.new and c.loud != "none" for c in self.hub.chats())
            self.list.addWidget(label(tr("chats_title"), size=19, bold=True))
            self.list.addWidget(label(tr("chats_hello_new", count=new) if new > 1 else tr("chats_hello_one") if new else tr("chats_hello_none"), "muted", size=10))
        for i, account in enumerate(accounts):
            if len(accounts) > 1 or i:
                self.list.addSpacing(22)
            self.list.addWidget(self._head(account, alone=len(accounts) == 1))
            self.list.addSpacing(8)
            some = self.recent(account, many)
            for chat in some:
                row = Row(self.hub, chat)
                row.opened.connect(self.opened)
                self.list.addWidget(row)
            if not some:
                words = tr(f"chats_how_{account.how}") if account.how in ("starting", "getting") else tr("chats_start_empty", name=account.name)
                self.list.addWidget(label(words, "faint", size=9.6, wrap=True))
        self.list.addStretch()

    def _head(self, account: Account, *, alone: bool) -> QWidget:
        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(10, 0, 0, 0)
        row.setSpacing(12)
        row.addWidget(Mark(account, 44 if alone else 30))
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(label(account.name, size=17 if alone else 12.5, bold=True))
        name = account.me.name or account.me.id
        said = tr("chats_signed_as", name=name) if name and account.on else tr(f"chats_how_{account.how}")
        if account.on and account.how != "on":
            said = f"{said}  ·  {tr(f'chats_how_{account.how}')}"
        words.addWidget(label(said, "muted", size=9.4))
        row.addLayout(words, 1)
        if account.on:
            if "directory" in account.can:
                row.addWidget(button(tr("chats_find_rooms"), None, compact=True, icon_name="search", on_click=lambda _=False, a=account: self.find.emit(a)))
            if alone and ("chat" in account.can or "join" in account.can):
                row.addWidget(button(tr("chats_new_chat"), None, compact=True, icon_name="pencil", on_click=lambda _=False, a=account: self.new_chat.emit(a)))
        if not alone:
            row.addWidget(button(tr("chats_start_only", name=account.name), "ghost", compact=True, on_click=lambda _=False, a=account: self.chosen.emit(a)))
        row.addWidget(button(tr("chats_start_settings"), "ghost", compact=True, icon_name="gear", on_click=lambda _=False, a=account: self.settings.emit(a.id)))
        return head


__all__ = ["Row", "Start"]
