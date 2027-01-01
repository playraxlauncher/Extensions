"""Chats as a page of Playrax's window: the chats on the left, what is written in the middle, and whatever belongs to it on the right."""

from __future__ import annotations

import shutil
from pathlib import Path

import shiboken6
from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QAbstractButton, QApplication, QFileDialog, QHBoxLayout, QSplitter, QStackedWidget, QVBoxLayout, QWidget, QWidgetAction

from playrax.api import icons, on_gui, theme, tr
from playrax.api.ui import Chip, ElidedLabel, EmptyState, IconButton, ScrollArea, SearchField, Spinner, button, confirm, discard, label, make_menu, popup_below

from .column import Column
from .composer import Composer, Named, Signs, plain
from .lines import COLUMN, Lines
from .model import Account, Chat, Message, Person, View, Wrong, explain, of
from .pictures import badge, face
from .rail import Rail, Side, mark
from .round import Few, Round
from .sheets import Look, NewChat, Pick, Poll, Pressed, Room, Somebody, empty
from .signs import QUICK
from .start import Start
from .words import happened, line as in_one, many, moment
from playrax.api import clock as clocks

HEAD = 66
ONLY = ("", "new", "people", "rooms")


class Note(QWidget):
    """Something that needs somebody, over what is written: a call, or what an account asks for."""

    def __init__(self, icon: str, title: str, text: str, ways, *, loud: bool = False, rounds=()):
        super().__init__()
        self.loud = loud
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 9, 12, 9)
        row.setSpacing(10)
        sign = label("")
        sign.setPixmap(icons.pixmap(icon, 20, theme.color("accent")))
        row.addWidget(sign)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(label(title, size=10.4, bold=True))
        if text:
            words.addWidget(label(text, "muted", wrap=True, size=9.2))
        row.addLayout(words, 1)
        for i, (words_, run) in enumerate(ways):
            row.addWidget(button(words_, "primary" if not i else None, compact=True, on_click=lambda _=False, run=run: run()))
        for sign_, kind, words_, run in rounds:
            one = Round(sign_, words_, 40, 18, kind)
            one.clicked.connect(lambda _=False, run=run: run())
            row.addWidget(one)

    def paintEvent(self, _):                                     # noqa: N802 – Qt
        p, t = QPainter(self), theme.current()
        p.fillRect(self.rect(), t.c("accent", 0.13 if self.loud else 0.07))


class Me(QWidget):
    """Whose account it is, at the foot of the chats."""

    def __init__(self, page: "ChatsPage", account: Account):
        super().__init__()
        self.page, self.account = page, account
        self.setFixedHeight(50)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        page.hub.came.connect(self.update)

    def paintEvent(self, _):                                     # noqa: N802
        p, t, a = QPainter(self), theme.current(), self.account
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if a.faces:
            face(p, QRectF(14, 9, 32, 32), self.page.hub.pictures, a.picture(a.me.picture) if a.me.picture else "", a.me.name or a.name, state="online" if a.how == "on" else "")
        else:
            mark(p, QRectF(14, 9, 32, 32), a)
        p.setFont(theme.font(10, QFont.Weight.DemiBold))
        p.setPen(t.c("text"))
        p.drawText(QRectF(56, 7, self.width() - 90, 19), Qt.AlignmentFlag.AlignVCenter, a.me.name or a.name)
        p.setFont(theme.font(8.8))
        p.setPen(t.c("text_faint"))
        p.drawText(QRectF(56, 25, self.width() - 90, 17), Qt.AlignmentFlag.AlignVCenter, tr(f"chats_how_{a.how}") if a.how != "on" else a.me.note or a.me.id)
        p.drawPixmap(self.width() - 32, 17, icons.pixmap("gear", 16, t.c("text_muted")))

    def mouseReleaseEvent(self, _):                              # noqa: N802
        self.page.ext.open_settings(self.account.id)


class Everybody(QWidget):
    """At the foot of the chats of several services: that all of them stand, or which does not. A press goes to the accounts."""

    account = None

    def __init__(self, page: "ChatsPage"):
        super().__init__()
        self.page = page
        self.setFixedHeight(50)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):                                     # noqa: N802 – Qt
        p, t, some = QPainter(self), theme.current(), self.page.hub.services
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        x = 14.0
        for account in some[:4]:
            p.setOpacity(1.0 if account.on else 0.45)
            mark(p, QRectF(x, 15, 20, 20), account)
            x += 24
        p.setOpacity(1.0)
        away = [a for a in some if not a.on]
        words = f"{away[0].name}: {tr(f'chats_how_{away[0].how}')}" if away else tr("chats_all_stand", count=len(some))
        p.setFont(theme.font(9.4))
        p.setPen(t.c("warning" if any(a.how in ("offline", "broken") for a in away) else "text_muted"))
        p.drawText(QRectF(x + 6, 0, self.width() - x - 44, self.height()), Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(words, Qt.TextElideMode.ElideRight, round(self.width() - x - 44)))
        p.drawPixmap(self.width() - 32, 17, icons.pixmap("gear", 16, t.c("text_muted")))

    def mouseReleaseEvent(self, _):                              # noqa: N802
        self.page.ext.open_settings("")


class Talk(QWidget):
    """What is written somewhere, with a place to write under it. The page has one, and a thread beside it another."""

    def __init__(self, page: "ChatsPage", *, small: bool = False):
        super().__init__()
        self.page, self.hub, self.small, self.view = page, page.hub, small, None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.lines = Lines(self.hub, page.voice)
        self.lines.look = str(page.ext.config.get("look") or "")
        self.lines.does.connect(self._does)
        self.lines.linked.connect(page.link)
        self.lines.older.connect(lambda: self._read("earlier"))
        self.lines.newer.connect(lambda: self._read("later"))
        self.lines.ended.connect(lambda _on: self._end())
        lay.addWidget(self.lines, 1)
        self.typing = label("", "faint", size=8.8)
        self.typing.setContentsMargins(20, 0, 0, 2)
        self.typing.setFixedHeight(18)
        lay.addWidget(self.typing)
        self.composer = Composer()
        lay.addWidget(self.composer)
        self.closed = label("", "muted", size=9.6, wrap=True)
        self.closed.setContentsMargins(20, 8, 20, 18)
        self.closed.hide()
        lay.addWidget(self.closed)
        self.composer.write.connect(self._write)
        self.composer.attach.connect(self._attach)
        self.composer.typing.connect(lambda on: self._do("typing", on=on) if "typing" in self.account.can and page.ext.config.get("typing") else None)
        self.composer.command.connect(self._command)
        self.composer.edit_last.connect(self._edit_last)
        self.down = IconButton("chevron_down", tr("chats_to_end"), 38, 18)
        self.down.setParent(self)
        theme.styled(self.down, lambda t: f"QToolButton {{ background: {t.c('elevated').name()}; border-radius: 19px; }}")
        self.down.clicked.connect(self._to_end)
        self.down.hide()

    @property
    def account(self) -> Account:
        return self.view.chat.account

    def show_view(self, view: View | None) -> None:
        self.view = view
        self.lines.show_view(view)
        if view is None:
            return
        can = view.chat.account.can
        self.composer.set_can(can, view.chat.account.commands)
        self.widen()
        self.composer.link = view.chat.account.link if hasattr(view.chat.account, "link") else None
        self.composer.clear_over()
        self.refresh()

    def widen(self) -> None:
        """What is written with is as wide as what was written."""
        self.composer.widest = COLUMN if self.view is not None and self.lines.speaks else 0
        self.composer.fit()

    def refresh(self) -> None:
        view = self.view
        if view is None:
            return
        chat = view.chat = self.account.chats.get(view.chat.id, view.chat)
        self.lines.refresh()
        who = view.typing
        self.typing.setText("" if not who or self.lines.at_end else tr("chats_types", name=who[0]) if len(who) == 1 else many("chats_type", len(who)))
        self.composer.setVisible(chat.writes and chat.there == "join")
        self.closed.setText("" if chat.writes or chat.there != "join" else tr("chats_goes_on") if chat.next else tr("chats_no_writing"))
        self.closed.setVisible(bool(self.closed.text()))
        said = tr("chats_write_hidden" if chat.hidden else "chats_write_to_in", name=chat.name) if not view.thread else tr("chats_write_thread")
        self.composer.ask(tr("chats_write_on", words=said, service=self.account.name) if len(self.hub.services) > 1 else said)
        self._end()

    def _end(self) -> None:
        self.down.setVisible(self.view is not None and self.view.there and (not self.lines.at_end or not self.view.live))
        self.down.move(self.width() - 60, self.lines.geometry().bottom() - 52)
        self.down.raise_()
        self.page.read_soon()

    def resizeEvent(self, e):                                    # noqa: N802
        super().resizeEvent(e)
        self.down.move(self.width() - 60, self.lines.geometry().bottom() - 52)

    def _to_end(self) -> None:
        if self.view.live:
            self.lines.to_end()
        else:
            self.page.reopen(self)

    def _read(self, which: str) -> None:
        view = self.view
        if view is None or view.busy:
            return
        view.busy = True

        def over(*_) -> None:
            view.busy = False
        self.account.do(which, {"view": view.name}, over, over)

    # ── doing something ──
    def _do(self, what: str, done=None, **about) -> None:
        self.account.do(what, {"room": self.view.chat.id, "thread": self.view.thread, **about}, done)

    def _write(self, about: dict) -> None:
        self.lines.to_end()
        self._do("write", **about)

    def _attach(self, about: dict) -> None:
        gone = about.pop("gone", False)
        self.lines.to_end()
        self.page.busy(+1, about["name"])

        def over(*_) -> None:
            self.page.busy(-1)
            if gone:
                Path(about["path"]).unlink(missing_ok=True)
        self.account.do("attach", {"room": self.view.chat.id, "thread": self.view.thread, "answers": self.composer.answers.id if self.composer.answers is not None else "", **about}, over, lambda wrong: (over(), self.page.say(explain(wrong))))
        self.composer.reply(None)

    def _edit_last(self) -> None:
        last = next((m for m in reversed(self.view.messages) if m.mine and m.kind in ("text", "emote", "notice") and not m.status), None) if self.view is not None and "edit" in self.account.can else None
        if last is not None:
            self.composer.edit(last)

    def _command(self, what: str, rest: str) -> None:
        chat = self.view.chat
        if not what:
            self.page.say(rest)
        elif what in self.account.commands:
            self.account.do("command", {"name": what, "rest": rest, "room": chat.id}, lambda room: room and self.page.open_room(self.account, room))
        elif what == "join":
            self.account.do("join", {"room": rest}, lambda room: self.page.open_room(self.account, room))
        elif what == "chat":
            self.account.do("chat", {"who": self._who(rest)}, lambda room: self.page.open_room(self.account, room))
        elif what == "leave":
            self.page.leave(chat)
        elif what == "poll":
            self.poll()
        elif what in ("topic", "name"):
            self._do("change", **{what: rest})
        elif what == "nick":
            self.account.do("myself", {"name": rest})
        elif what in ("invite", "remove", "ban", "unban"):
            who, _, why = rest.partition(" ")
            self._do({"remove": "remove_person", "unban": "ban"}.get(what, what), who=self._who(who), reason=why, on=what == "ban")

    def _who(self, name: str) -> str:
        """Somebody by the name they go by here."""
        plain = name.lstrip("@").rstrip(":").casefold()
        return next((p.id for p in self.composer.people if p.name.casefold() == plain), name)

    def poll(self) -> None:
        Poll(lambda about: self._do("poll", **about), self.window()).open()

    def _does(self, what: str, m: Message, about) -> None:
        if what == "more":
            self._menu(m, about)
        elif what == "reply":
            self.composer.reply(m)
        elif what == "edit":
            self.composer.edit(m)
        elif what == "react":
            self._signs(m, about)
        elif what == "like":
            self._do("like", id=m.id, key=about["key"], mine=about.get("mine") or "")
        elif what == "thread":
            self.page.open_thread(m.id)
        elif what == "goto":
            if not self.lines.goto(str(about)):
                self.page.open_at(self.view.chat, str(about))
        elif what == "vote":
            now = [i for i in m.poll.get("mine") or [] if i != about["id"]]
            self._do("vote", id=m.id, answers=[about["id"]] if m.poll["most"] == 1 else now + ([about["id"]] if about["id"] not in (m.poll.get("mine") or []) else []))
        elif what == "file":
            self.page.look(self.view.chat, m)
        elif what == "who":
            self.page.somebody(self.account, m.who, self.view.chat)
        elif what == "failed":
            self._menu(m, self.cursor().pos())

    def _signs(self, m: Message, under: QWidget) -> None:
        """All the signs there are, to answer it with one."""
        some = Signs(self)
        some.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        some.picked.connect(lambda sign: self._like(m, sign))
        self.lines.hold(m)
        some.destroyed.connect(lambda *_: shiboken6.isValid(self) and self.lines.hold(None))
        some.at(under)

    def _like(self, m: Message, sign: str) -> None:
        had = next((like for like in m.likes if like["key"] == sign), {})
        self._do("like", id=m.id, key=sign, mine=had.get("mine") or "")

    def _menu(self, m: Message, where) -> None:
        can, menu, good = self.account.can, make_menu(self), m.kind not in ("deleted", "locked") and not m.status
        if m.status == "failed":
            menu.addAction(tr("chats_again"), lambda: self._do("again", id=m.id))
            menu.addAction(tr("chats_drop"), lambda: self._do("drop", id=m.id))
        if "like" in can and good:
            few, row, under = Few(QUICK, {like["key"] for like in m.likes if like.get("mine")}), QWidgetAction(menu), where if isinstance(where, QWidget) else self.lines.bar
            few.picked.connect(lambda sign: (menu.close(), self._like(m, sign)))
            few.more.connect(lambda: (menu.close(), QTimer.singleShot(0, self, lambda: self._signs(m, under))))
            row.setDefaultWidget(few)
            menu.addAction(row)
            menu.addSeparator()
        some = [("chats_reply", "reply" in can and good, lambda: self.composer.reply(m)), ("chats_thread", "thread" in can and good and not self.view.thread, lambda: self.page.open_thread(m.id)),
                ("chats_edit", "edit" in can and good and m.mine and m.kind in ("text", "emote", "notice"), lambda: self.composer.edit(m)), ("chats_copy_marked", bool(self.lines.marked()), lambda: QGuiApplication.clipboard().setText(self.lines.marked())),
                ("chats_copy", good and bool(m.text), lambda: QGuiApplication.clipboard().setText(m.text)), ("chats_save", good and bool(m.file), lambda: self.page.save(self.view.chat, m)), ("chats_forward", "forward" in can and good, lambda: self.page.forward(self.view.chat, m)),
                ("chats_unpin" if m.pinned else "chats_pin", "pin" in can and good, lambda: self._do("pin", id=m.id, on=not m.pinned)), ("chats_copy_link", "link" in can and good, lambda: QGuiApplication.clipboard().setText(self.account.link(self.view.chat.id, m.id))),
                ("chats_poll_end", m.kind == "poll" and m.mine and not (m.poll or {}).get("over"), lambda: self._do("close_poll", id=m.id)), ("chats_source", "source" in can and not m.status, lambda: self.page.source(self.view.chat, m)), ("chats_delete", m.deletes and good and "remove" in can, lambda: self._delete(m))]
        signs = {"chats_reply": "reply", "chats_thread": "thread", "chats_edit": "pencil", "chats_copy_marked": "copy", "chats_copy": "copy", "chats_save": "download", "chats_forward": "external", "chats_pin": "pin", "chats_unpin": "pin", "chats_copy_link": "link",
                 "chats_poll_end": "poll", "chats_source": "terminal", "chats_delete": "trash"}
        for words, there, run in some:
            if there:
                if words == "chats_delete":
                    menu.addSeparator()
                menu.addAction(icons.icon(signs[words], 15, theme.color("danger" if words == "chats_delete" else "text_muted")), tr(words), run)
        self.lines.hold(m)                               # what it is about stays lit, with the button it came from
        if isinstance(where, QAbstractButton):
            where.setDown(True)
        try:
            menu.exec(where) if isinstance(where, QPoint) else popup_below(menu, where)
        finally:
            if shiboken6.isValid(self):
                if isinstance(where, QAbstractButton) and shiboken6.isValid(where):
                    where.setDown(False)
                self.lines.hold(None)

    def _delete(self, m: Message) -> None:
        if confirm(self.window(), tr("chats_delete"), tr("chats_delete_sure"), ok_text=tr("chats_delete"), danger=True):
            self._do("remove", id=m.id)


class ChatsPage(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.hub, self.voice = extension, extension.hub, extension.voice
        self.space: Chat | None = None
        self.who: Account | None = None                  # the service that is looked at alone, where there is more than one
        self.only = ""
        self.view: View | None = None
        self.drafts: dict[str, str] = {}
        self._may: dict = {}
        self._side = ""
        self._many = 0
        self._call = None                                # the widget with the call in it
        self._fronts: tuple = ()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(1)
        lay.addWidget(self.split)
        self.split.addWidget(self._left())
        self.split.addWidget(self._middle())
        self.split.addWidget(self._right())
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([max(330 if self.hub.spaces() or len(self.hub.services) > 1 else 0, int(extension.config.get("left") or 330)), 800, 330])
        self.split.splitterMoved.connect(lambda *_: extension.config.set("left", self.split.sizes()[0]))
        self._read = QTimer(self)
        self._read.setSingleShot(True)
        self._read.setInterval(700)
        self._read.timeout.connect(self._seen)
        for signal, run in ((self.hub.changed, self.refresh), (self.hub.accounts_changed, self.refresh), (self.hub.viewed, self._viewed), (self.hub.rings, self._notes), (self.hub.called, self._called), (self.hub.said, self.say)):
            signal.connect(run)
        extension.config.on_change(self._set)
        QApplication.instance().applicationStateChanged.connect(self._came_back)      # what came in the meantime is looked at now
        self.renews = QShortcut(QKeySequence("F5"), self, self.renew, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.refresh()
        self._called()

    def _came_back(self, state) -> None:
        if state == Qt.ApplicationState.ApplicationActive and shiboken6.isValid(self) and self.isVisible():
            self.read_soon()

    def renew(self) -> None:
        """Ask every service for everything anew, because something seems to be missing."""
        self.again.setEnabled(False)
        QTimer.singleShot(2500, self, lambda: self.again.setEnabled(True))
        self.hub.refresh()
        self.say(tr("chats_refreshing"))

    def _set(self, _values: dict, changed: set) -> None:
        if "look" in changed and shiboken6.isValid(self):
            for talk in (self.talk, self.beside):
                talk.lines.set_look(str(self.ext.config.get("look") or ""))
                talk.widen()

    # ── what it is made of ──
    def _left(self) -> QWidget:
        whole = self.left = QWidget()
        whole.setMinimumWidth(250)
        whole.setMaximumWidth(560)
        row = QHBoxLayout(whole)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.rail = Rail(self.hub, self.ext.sign)
        self.rail.chosen.connect(self._to_space)
        self.rail.asked.connect(lambda space, where: (self._to_space(space), self._space_menu(where)))
        row.addWidget(self.rail)
        side = Side()
        row.addWidget(side, 1)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(HEAD - 8)
        top = QHBoxLayout(head)
        top.setContentsMargins(18, 6, 10, 0)
        top.setSpacing(2)
        self.name = ElidedLabel(tr("chats_title"), size=14.5, bold=True)
        top.addWidget(self.name, 1)
        self.of_space = plain(IconButton("more", tr("chats_more"), 34, 18))
        self.of_space.clicked.connect(lambda: self._space_menu(self.of_space))
        top.addWidget(self.of_space)
        self.again = plain(IconButton("refresh", tr("chats_refresh"), 34, 16))
        self.again.clicked.connect(self.renew)
        top.addWidget(self.again)
        self.plus = plain(IconButton("pencil", tr("chats_new_chat"), 34, 17))
        self.plus.clicked.connect(lambda: self.new_chat(space=self.space))
        top.addWidget(self.plus)
        lay.addWidget(head)
        holder = QHBoxLayout()
        holder.setContentsMargins(14, 0, 14, 10)
        self.search = SearchField(tr("chats_search"))
        self.search.textChanged.connect(lambda _t: self.refresh())
        self.search.returnPressed.connect(self._first)
        holder.addWidget(self.search)
        lay.addLayout(holder)
        self.filters = QWidget()
        row = QHBoxLayout(self.filters)
        row.setContentsMargins(14, 0, 4, 6)
        row.setSpacing(4)
        self.chips = {}
        for only in ONLY:
            one = self.chips[only] = Chip(tr(f"chats_only_{only or 'all'}"))
            one.setCheckable(True)
            one.clicked.connect(lambda _=False, only=only: self._only(only))
            row.addWidget(one)
        row.addStretch()
        lay.addWidget(self.filters)
        self.column = Column(self.hub)
        self.column.shut = set(self.ext.config.get("shut") or ["low"])
        self.column.folded.connect(lambda _n: self.ext.config.set("shut", sorted(self.column.shut)))
        self.column.opened.connect(self.open)
        self.column.asked.connect(self._chat_menu)
        lay.addWidget(self.column, 1)
        self.feet = QVBoxLayout()
        self.feet.setContentsMargins(0, 0, 0, 0)
        self.feet.setSpacing(0)
        lay.addLayout(self.feet)
        return whole

    def _middle(self) -> QWidget:
        self.stack = QStackedWidget()
        self.stack.setMinimumWidth(380)
        self.front = QWidget()
        QVBoxLayout(self.front).setContentsMargins(0, 0, 0, 0)
        self.stack.addWidget(self.front)
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.head = QWidget()
        self.head.setFixedHeight(HEAD)
        self._top = top = QHBoxLayout(self.head)
        top.setContentsMargins(20, 0, 16, 0)
        top.setSpacing(4)
        self.face = QWidget()
        self.face.setFixedSize(46, 46)
        self.face.paintEvent = self._paint_face
        self.hub.came.connect(self.face.update)
        top.addWidget(self.face)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addStretch()
        line = QHBoxLayout()
        line.setSpacing(6)
        self.title = ElidedLabel("", size=13, bold=True)
        self.lock = label("")
        line.addWidget(self.lock)
        line.addWidget(self.title, 1)
        words.addLayout(line)
        self.under = ElidedLabel("", role="muted", size=9.2)
        words.addWidget(self.under)
        words.addStretch()
        top.addLayout(words, 1)
        self.tools = {}
        for what, icon, name, run in (("call", "phone", "chats_call", lambda: self._call_now(False)), ("video", "video", "chats_video_call", lambda: self._call_now(True)), ("search", "search", "chats_search_here", lambda: self._show_side("search")), ("people", "users", "chats_members", lambda: self._show_side("people")), ("more", "more", "chats_more", self._more)):
            one = self.tools[what] = plain(IconButton(icon, tr(name), 36, 18))
            one.clicked.connect(run)
            top.addWidget(one)
        lay.addWidget(self.head)
        self.notes = QVBoxLayout()
        self.notes.setContentsMargins(0, 0, 0, 0)
        self.notes.setSpacing(1)
        lay.addLayout(self.notes)
        self.sheet = QSplitter(Qt.Orientation.Vertical)
        self.sheet.setChildrenCollapsible(False)
        self.sheet.setHandleWidth(5)
        self.call_room = QWidget()
        QVBoxLayout(self.call_room).setContentsMargins(0, 0, 0, 0)
        self.call_room.setMinimumHeight(220)
        self.call_room.hide()
        self.sheet.addWidget(self.call_room)
        self.talk = Talk(self)
        self.sheet.addWidget(self.talk)
        self.sheet.setStretchFactor(0, 3)
        self.sheet.setStretchFactor(1, 2)
        lay.addWidget(self.sheet, 1)
        self.asked = QWidget()                           # an invitation, in place of what is written
        QVBoxLayout(self.asked)
        self.asked.hide()
        lay.addWidget(self.asked, 1)
        self.stack.addWidget(page)
        self.start = Start(self.hub)
        self.start.opened.connect(self.open)
        self.start.chosen.connect(self._to_space)
        self.start.new_chat.connect(lambda account: self.new_chat(account=account))
        self.start.find.connect(lambda account: self.ext.find(account, "", self.window()))
        self.start.settings.connect(self.ext.open_settings)
        self.stack.addWidget(self.start)
        return self.stack

    def _right(self) -> QWidget:
        self.side = Side()
        self.side.setMinimumWidth(280)
        self.side.setMaximumWidth(560)
        lay = QVBoxLayout(self.side)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(HEAD)
        self._side_top = top = QHBoxLayout(head)
        top.setContentsMargins(16, 0, 12, 0)
        self.side_title = ElidedLabel("", size=12, bold=True)
        top.addWidget(self.side_title, 1)
        self.side_plus = plain(IconButton("plus", tr("chats_invite"), 32, 16))
        self.side_plus.clicked.connect(self._invite)
        top.addWidget(self.side_plus)
        away = plain(IconButton("close", tr("chats_close"), 32, 14))
        away.clicked.connect(lambda: self._show_side(""))
        top.addWidget(away)
        lay.addWidget(head)
        self.side_search = SearchField("")
        self.side_search.returnPressed.connect(self._search)
        self.side_search.textChanged.connect(lambda _t: self._fill_people() if self._side == "people" else None)
        holder = QHBoxLayout()
        holder.setContentsMargins(16, 0, 16, 8)
        holder.addWidget(self.side_search)
        lay.addLayout(holder)
        self.side_stack = QStackedWidget()
        lay.addWidget(self.side_stack, 1)
        area, inside = ScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(ScrollArea.Shape.NoFrame)
        self.side_list = QVBoxLayout(inside)
        self.side_list.setContentsMargins(14, 0, 10, 14)
        self.side_list.setSpacing(2)
        self.side_list.addStretch()
        area.setWidget(inside)
        self.side_stack.addWidget(area)
        self.beside = Talk(self, small=True)
        self.side_stack.addWidget(self.beside)
        self.side.hide()
        return self.side

    def set_room(self, width: int) -> None:
        """The window has its bell in the corner."""
        shown = self.side.isVisible()
        self._room = width
        self._top.setContentsMargins(20, 0, 16 if shown else 16 + width, 0)
        self._side_top.setContentsMargins(16, 0, 12 + width, 0)

    # ── as it is now ──
    def refresh(self) -> None:
        some = self.hub.on
        on = bool(some)
        self.left.setVisible(on)
        if self.space is not None:
            self.space = self.space.account.chats.get(self.space.id)
        services = self.hub.services
        several = len(services) > 1
        if self.who is not None and (not several or self.who not in services):
            self.who = None
        # With several services only the spaces of the one that is looked at are there: all of them together are nobody's list.
        self.rail.show_spaces(self.hub.spaces(self.who) if not several or self.who is not None else [], self.space or self.who, services if several else None)
        self.of_space.setVisible(self.space is not None)
        self.name.setText(self.space.name if self.space is not None else self.who.name if self.who is not None else tr("chats_title"))
        for only, chip in self.chips.items():
            chip.setChecked(only == self.only)
        waits = any(account.how in ("starting", "getting") for account in self.hub.accounts)
        self.column.nothing = tr("chats_none_yet") if waits else tr("chats_none_like_that") if self.only or self.search.text().strip() or self.space is not None else tr("chats_none")
        apart = several and self.who is None and str(self.ext.config.get("group") or "") != "kind"
        self.column.show_parts(self.hub.sorted(account=self.who, space=self.space, only=self.only, words=self.search.text(), apart=apart), marks=several and self.who is None and not apart)
        self.start.show_for(self.who or (self.space.account if self.space is not None else None))
        shown = [self.who] if self.who is not None else services if not several else [None]
        if [w.account for w in self._feet()] != shown:
            for one in self._feet():
                self.feet.removeWidget(one)
                discard(one)
            for account in shown:
                self.feet.addWidget(Me(self, account) if account is not None else Everybody(self))
        for one in self._feet():
            one.update()
        self._show_front()
        if self.view is not None:
            chat = self.view.chat.account.chats.get(self.view.chat.id)
            if chat is None or not self.view.chat.account.on:
                self.shut()
            else:
                was, self.view.chat = self.view.chat.there, chat
                if was != chat.there == "join":
                    return self.reopen(self.talk)
                self._head()
                self._ask_people()
                self.talk.refresh()
        self._notes()

    def _feet(self) -> list[Me]:
        return [self.feet.itemAt(i).widget() for i in range(self.feet.count())]

    def _show_front(self) -> None:
        """Until there is an account: how to get one."""
        ready = bool(self.hub.on)
        if ready:
            self._fronts = ()
            self.stack.setCurrentIndex(1 if self.view is not None else 2)
            return
        now = (tuple((a.id, "none" if a.nobody else a.how) for a in self.hub.accounts), tuple(s.ext_id for s in self.ext.offers()))
        self.stack.setCurrentIndex(0)
        if now == self._fronts:
            return
        self._fronts = now
        lay = self.front.layout()
        while lay.count():
            discard(lay.takeAt(0).widget())
        lay.addWidget(self.ext.front(self.front))

    def _notes(self) -> None:
        now = [(r.id, r.room) for r in self.hub.ringing] + [(a.id, a.title) for a in self.hub.asks()]
        if now == getattr(self, "_noted", None):
            return
        self._noted = now
        while self.notes.count():
            discard(self.notes.takeAt(0).widget())
        for r in self.hub.ringing:
            self.notes.addWidget(Note("phone", tr("chats_calls", who=r.who), r.name if r.name != r.who else "", [], loud=True, rounds=[
                ("phone", "good", tr("chats_answer"), lambda r=r: self._answer(r, False)), ("video", "good", tr("chats_answer_video"), lambda r=r: self._answer(r, True)), ("phone_off", "danger", tr("chats_decline"), lambda r=r: self.hub.decline(r))]))
        for ask in self.hub.asks():
            self.notes.addWidget(Note(ask.icon, ask.title, ask.text, ask.ways))

    def _answer(self, ring, video: bool) -> None:
        self.open_room(ring.account, ring.room)
        self.hub.answer(ring, video=video)

    # ── one chat ──
    def open(self, chat: Chat, at: str = "") -> None:
        if self.view is not None:
            if self.view.chat.key == chat.key and not at and self.view.live:
                return
            self.drafts[self.view.chat.key] = self.talk.composer.words()
            self.view.chat.account.shut(self.view)
        self._show_side("")
        self.column.at = chat.key
        self.view = chat.account.open(chat, at=at)
        self._goto = at
        self._may = {}
        self.stack.setCurrentIndex(1)
        self.talk.show_view(self.view)
        self.talk.composer.set_words(self.drafts.pop(chat.key, ""))
        self.talk.composer.people = []
        self._count = -1
        if "may" in chat.account.can and chat.there == "join":
            chat.account.do("may", {"room": chat.id}, lambda may, view=self.view: setattr(self, "_may", may) if view is self.view else None, lambda _w: None)
        self._head()
        self.refresh()
        self.talk.composer.paper.setFocus()

    def open_room(self, account: Account, room: str) -> None:
        """One by its id, which may only now be on its way."""
        def look(times: int = 40) -> None:
            chat = account.chats.get(room)
            if chat is not None and (chat.there == "join" or times < 25):
                self.open(chat)
            elif times:
                QTimer.singleShot(150, self, lambda: look(times - 1))
        look()

    def open_at(self, chat: Chat, id: str) -> None:
        self.open(chat, at=id)

    def open_thread(self, id: str) -> None:
        if self.beside.view is not None:
            self.beside.view.chat.account.shut(self.beside.view)
        self._show_side("thread")
        self.beside.show_view(self.view.chat.account.open(self.view.chat, thread=id))
        self.beside.composer.people = self.talk.composer.people
        self.beside.composer.paper.setFocus()

    def reopen(self, talk: Talk) -> None:
        chat, self.view = self.view.chat, None
        self.open(chat)

    def shut(self) -> None:
        view, self.view = self.view, None
        if view is not None:
            view.chat.account.shut(view)
        self.talk.show_view(None)
        self._show_side("")
        self.column.at = ""
        self.stack.setCurrentIndex(2)

    def _viewed(self, view: View) -> None:
        if view is self.view:
            self.talk.refresh()
            if self._goto and self.talk.lines.goto(self._goto):
                self._goto = ""
        elif view is self.beside.view:
            self.beside.refresh()

    def _paint_face(self, _e) -> None:
        if self.view is None:
            return
        chat, p = self.view.chat, QPainter(self.face)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        badge(p, QRectF(0, 3, 40, 40), self.hub.pictures, chat, state=chat.state)
        if len(self.hub.services) > 1:
            mark(p, QRectF(0, 1, 15, 15), chat.account, around=theme.current().c("base"))

    def _head(self) -> None:
        chat = self.view.chat
        can, there = chat.account.can, chat.there == "join"
        self.title.setText(chat.name)
        self.lock.setPixmap(icons.pixmap("lock", 14, theme.color("success")))
        self.lock.setVisible(chat.hidden)
        self.lock.setToolTip(tr("chats_hidden_on"))
        state = tr(f"chats_state_{chat.state}") if chat.kind == "person" and chat.state else ""
        self.under.setText("  ·  ".join(filter(None, [chat.account.name if len(self.hub.services) > 1 else "", chat.note or state if chat.kind == "person" else many("chats_people", chat.people) if chat.people else "", " ".join(chat.topic.split())])))
        calls = there and chat.account.call.room != chat.id
        for what, on in (("call", "call" in can and calls), ("video", "video" in can and calls), ("search", "search" in can and there), ("people", "members" in can and there), ("more", there)):
            self.tools[what].setVisible(on)
        self.tools["call"].setToolTip(tr("chats_join_call" if chat.calling else "chats_call"))
        self.face.update()
        self.sheet.setVisible(there)
        self.asked.setVisible(not there)
        if not there:
            self._invited(chat)

    def _invited(self, chat: Chat) -> None:
        if getattr(self, "_invited_to", None) == (chat.key, chat.there) and self.asked.layout().count():
            return
        self._invited_to = (chat.key, chat.there)
        lay = self.asked.layout()
        while lay.count():
            one = lay.takeAt(0).widget()
            if one is not None:
                discard(one)
        row = QWidget()
        ways = QHBoxLayout(row)
        if chat.there == "invite":
            ways.addWidget(button(tr("chats_accept"), "primary", on_click=lambda: chat.account.do("join", {"room": chat.id})))
            ways.addWidget(button(tr("chats_refuse"), on_click=lambda: chat.account.do("leave", {"room": chat.id})))
            if chat.by and "ignore" in chat.account.can:
                ways.addWidget(button(tr("chats_refuse_ignore"), "ghost", on_click=lambda: (chat.account.do("leave", {"room": chat.id}), chat.account.do("ignore", {"who": chat.by, "on": True}))))
        else:
            ways.addWidget(button(tr("chats_take_back"), on_click=lambda: chat.account.do("leave", {"room": chat.id})))
        lay.addWidget(EmptyState("chat", chat.name, tr("chats_invite_text" if chat.there == "invite" else "chats_knocked_text", name=chat.byName or "?", id=chat.by), row))

    # ── having read it ──
    def read_soon(self) -> None:
        self._read.start()

    def _seen(self) -> None:
        if not self.isVisible() or not self.window().isActiveWindow():
            return
        for talk in (self.talk, self.beside):
            view = talk.view
            if view is None or not view.there or not view.live or not talk.lines.at_end or not talk.isVisible() or "seen" not in view.chat.account.can:
                continue
            last = view.order[-1] if view.order else ""
            self.ext.read(view.chat.id)
            if (view.chat.new or view.thread) and getattr(view, "told", None) != (last, view.chat.new):
                view.told = (last, view.chat.new)
                view.chat.account.do("seen", {"room": view.chat.id, "thread": view.thread, "quietly": not self.ext.config.get("receipts")}, None, lambda _w: None)

    def showEvent(self, e):                                      # noqa: N802
        super().showEvent(e)
        self._called()
        self.read_soon()

    def hideEvent(self, e):                                      # noqa: N802
        super().hideEvent(e)
        self._put_call_away()

    # ── beside it ──
    def _show_side(self, what: str) -> None:
        if what == self._side and what != "thread":
            what = ""
        if self._side == "thread" and what != "thread" and self.beside.view is not None:
            self.beside.view.chat.account.shut(self.beside.view)
            self.beside.show_view(None)
        self._side = what
        self.side.setVisible(bool(what))
        self.set_room(getattr(self, "_room", 0))
        if not what:
            return
        self.side_title.setText(tr(f"chats_side_{what}"))
        self.side_stack.setCurrentIndex(1 if what == "thread" else 0)
        self.side_search.setVisible(what in ("search", "people"))
        self.side_search.clear()
        self.side_search.setPlaceholderText(tr("chats_search_here" if what == "search" else "chats_find_people"))
        self.side_plus.setVisible(what == "people" and bool(self._may.get("invite")))
        empty(self.side_list)
        if what == "people":
            self._count = -1
            self._ask_people()
            self._fill_people()
        elif what == "search":
            self.side_search.setFocus()
        elif what in ("pins", "threads"):
            self._waits()
            self.view.chat.account.do(what, {"room": self.view.chat.id}, lambda some, view=self.view: self._fill(view, what, some))

    def _waits(self) -> None:
        empty(self.side_list)
        self.side_list.insertWidget(0, Spinner(22), 0, Qt.AlignmentFlag.AlignHCenter)

    def _fill(self, view: View, what: str, some: list[dict]) -> None:
        if view is not self.view or self._side != what:
            return
        empty(self.side_list)
        if not some:
            self.side_list.insertWidget(0, label(tr("chats_nothing_found" if what == "search" else "chats_nothing_there"), "muted"))
        for one in some:
            m = of(Message, one)
            about = Person(m.id, m.name, m.picture, note=f"{clocks.text(moment(m.time), '%d.%m. %H:%M')}  {in_one(m)}")
            self.side_list.insertWidget(self.side_list.count() - 1, Pressed(Named(self.hub, view.chat.account, about), lambda m=m: self.open_thread(m.id) if what == "threads" else self.talk.lines.goto(m.id) or self.open_at(view.chat, m.id)))

    def _search(self) -> None:
        words = self.side_search.text().strip()
        if self._side == "search" and words:
            self._waits()
            self.view.chat.account.do("search", {"room": self.view.chat.id, "words": words}, lambda some, view=self.view: self._fill(view, "search", some), lambda w: (empty(self.side_list), self.say(explain(w))))

    def _ask_people(self) -> None:
        """Who is in it, asked again whenever somebody has come or gone."""
        chat = self.view.chat
        if "members" in chat.account.can and chat.there == "join" and self._count != chat.people:
            self._count = chat.people
            chat.account.do("members", {"room": chat.id}, lambda some, view=self.view: self._members(view, some), lambda _w: None)

    def _members(self, view: View, some: list[dict]) -> None:
        if view is not self.view:
            return
        self._people = [of(Person, p) for p in some]
        self.talk.composer.people = [p for p in self._people if p.there == "join" and p.id != view.chat.account.me.id]
        if self._side == "people":
            self._fill_people()

    def _fill_people(self) -> None:
        wanted = self.side_search.text().strip().casefold()
        empty(self.side_list)
        last = None
        for p in [p for p in getattr(self, "_people", []) if wanted in f"{p.name} {p.id}".casefold()][:250]:
            part = "ban" if p.there == "ban" else "invite" if p.there in ("invite", "knock") else "100" if p.level >= 100 else "50" if p.level >= 50 else "0"
            if part != last:
                last = part
                self.side_list.insertWidget(self.side_list.count() - 1, label(tr(f"chats_level_{part}s"), "muted", size=9.2, bold=True))
            self.side_list.insertWidget(self.side_list.count() - 1, Pressed(Named(self.hub, self.view.chat.account, p), lambda p=p: self.somebody(self.view.chat.account, p.id, self.view.chat, p.level)))

    def _invite(self) -> None:
        from playrax.api.ui import ask_text
        who = ask_text(self.window(), tr("chats_invite"), tr("chats_invite_ask"), placeholder=self.view.chat.account.example if hasattr(self.view.chat.account, "example") else "")
        if who:
            self.view.chat.account.do("invite", {"room": self.view.chat.id, "who": who.strip()}, lambda _v: self.say(tr("chats_was_invited", name=who)))

    # ── menus ──
    def _only(self, only: str) -> None:
        self.only = only
        self.refresh()

    def _space_menu(self, where) -> None:
        """What can be done with the space that is open."""
        menu = make_menu(self)
        can = self.space.account.can
        if "inside" in can:
            menu.addAction(tr("chats_space_rooms"), self._inside)
        elif "directory" in can:
            menu.addAction(tr("chats_find_rooms"), lambda: self.find_rooms(self.space.account, self.space.id))
        if "inside" in can or "make" in can:
            menu.addAction(tr("chats_new_here"), lambda: self.new_chat(space=self.space))
        menu.addAction(tr("chats_details"), lambda: Room(self.hub, self.space, self.window()).open())
        popup_below(menu, where) if isinstance(where, QWidget) else menu.exec(where)

    def _to_space(self, what) -> None:
        """A space, a whole service, or everything there is."""
        self.space = what if isinstance(what, Chat) else None
        self.who = what if isinstance(what, Account) else what.account if isinstance(what, Chat) and len(self.hub.services) > 1 else None
        self.refresh()

    def _inside(self) -> None:
        """What is in the space, also what somebody is not in yet."""
        sheet = NewChat(self.hub, self.open_room, self.window(), account=self.space.account)
        sheet.to("find") if "find" in sheet.buttons else None
        self.space.account.do("inside", {"room": self.space.id}, sheet.good(sheet._rooms), sheet.good(sheet.say))
        sheet.open()

    def find_rooms(self, account: Account, place: str = "") -> None:
        """The rooms there are to join, at one of an account's places."""
        sheet = NewChat(self.hub, self.open_room, self.window(), account=account)
        sheet.pick(place)
        sheet.open()

    def _first(self) -> None:
        some = [c for _n, part in self.hub.sorted(account=self.who, space=self.space, only=self.only, words=self.search.text()) for c in part]
        if some:
            self.search.clear()
            self.open(some[0])

    def new_chat(self, space: Chat | None = None, account: Account | None = None) -> None:
        able = {"chat", "make", "join"}
        if any(a.can & able for a in self.hub.on):
            some = account or self.who or (self.view.chat.account if self.view is not None else None)
            NewChat(self.hub, self.open_room, self.window(), account=some if some is not None and some.can & able else None, space=space).open()

    def _more(self) -> None:
        self._chat_menu(self.view.chat, self.tools["more"], here=True)

    def _chat_menu(self, chat: Chat, where, *, here: bool = False) -> None:
        can, do, menu = chat.account.can, chat.account.do, make_menu(self)
        about = {"room": chat.id}
        if chat.there == "join":
            if here:
                for words, what in (("chats_side_pins", "pins"), ("chats_side_threads", "threads")):
                    if what in can:
                        menu.addAction(tr(words), lambda what=what: self._show_side(what))
                if "poll" in can:
                    menu.addAction(tr("chats_poll"), self.talk.poll)
                menu.addSeparator()
            if "details" in can:
                menu.addAction(tr("chats_details"), lambda: Room(self.hub, chat, self.window()).open())
            if "tag" in can:
                menu.addAction(tr("chats_unfavourite" if chat.first else "chats_favourite"), lambda: do("tag", {**about, "first": not chat.first}))
                menu.addAction(tr("chats_not_low" if chat.low else "chats_low"), lambda: do("tag", {**about, "low": not chat.low}))
            if "seen" in can:
                if chat.new:
                    menu.addAction(tr("chats_mark_read"), lambda: do("seen", {**about, "quietly": not self.ext.config.get("receipts")}))
                elif "mark" in can:
                    menu.addAction(tr("chats_mark_unread"), lambda: do("mark", {**about, "on": True}))
            if "loud" in can:
                sub = menu.addMenu(tr("chats_loud"))
                for how in ("", "all", "mentions", "none"):
                    act = sub.addAction(tr(f"chats_loud_{how or 'usual'}"), lambda how=how: do("loud", {**about, "how": how}))
                    act.setCheckable(True)
                    act.setChecked(chat.loud == how)
            if chat.with_:
                menu.addAction(tr("chats_person"), lambda: self.somebody(chat.account, chat.with_, chat))
            if "link" in can:
                menu.addAction(tr("chats_copy_link"), lambda: QGuiApplication.clipboard().setText(chat.account.link(chat.alias or chat.id)))
            menu.addSeparator()
        if "leave" in can:
            menu.addAction(tr("chats_leave" if chat.there == "join" else "chats_refuse"), lambda: self.leave(chat))
        popup_below(menu, where) if isinstance(where, QWidget) else menu.exec(where)

    def leave(self, chat: Chat) -> None:
        if chat.there != "join" or confirm(self.window(), tr("chats_leave"), tr("chats_leave_sure", name=chat.name), ok_text=tr("chats_leave"), danger=True):
            chat.account.do("leave", {"room": chat.id})

    # ── things to look at ──
    def somebody(self, account: Account, who: str, room: Chat | None = None, level: int | None = None) -> None:
        if "profile" in account.can:
            found = next((p.level for p in getattr(self, "_people", []) if p.id == who), 0) if level is None else level
            Somebody(self.hub, account, who, self.open_room, self.window(), room=room, level=found, may=self._may).open()

    def look(self, chat: Chat, m: Message) -> None:
        def there(file: str) -> None:
            if m.kind == "audio":
                self.voice.toggle(m.id, file)
            elif m.kind in ("image", "sticker", "video"):
                Look((m.file or {}).get("name") or "", file, m.kind, lambda: self.save(chat, m), self.window()).open()
            else:
                self.save(chat, m)
        self._have(chat, m, there)

    def _have(self, chat: Chat, m: Message, then) -> None:
        """The file itself, once it is there."""
        file = chat.account.file(chat, m)
        if file:
            return then(file)
        self.busy(+1, (m.file or {}).get("name") or "")

        def came() -> None:
            now = chat.account.file(chat, m, wanted=False)
            if now or chat.account.missed(m):
                chat.account.came.disconnect(came)
                self.busy(-1)
                then(now) if now else self.say(explain(Wrong("nowhere")))
        chat.account.came.connect(came)

    def save(self, chat: Chat, m: Message) -> None:
        name = Path((m.file or {}).get("name") or "file").name
        folder = Path.home() / "Downloads"
        to, _ = QFileDialog.getSaveFileName(self.window(), tr("chats_save"), str((folder if folder.is_dir() else Path.home()) / name))
        if to:
            self._have(chat, m, lambda file: self.ext.api.jobs.run_async(shutil.copyfile, file, to, on_done=lambda _r: self.say(tr("chats_saved", name=Path(to).name)), on_error=lambda exc: self.say(str(exc))))

    def forward(self, chat: Chat, m: Message) -> None:
        Pick(self.hub, tr("chats_forward"), lambda to: chat.account.do("forward", {"room": chat.id, "id": m.id, "to": to.id}, lambda _v: self.say(tr("chats_forwarded", name=to.name))), self.window(), account=chat.account).open()

    def source(self, chat: Chat, m: Message) -> None:
        from playrax.api.ui import alert
        chat.account.do("source", {"room": chat.id, "id": m.id}, lambda words: alert(self.window(), tr("chats_source"), happened(m) or in_one(m, named=True), details=words))

    def link(self, address: str) -> None:
        """Somebody's name, a room, or a page out in the world."""
        account = self.view.chat.account if self.view is not None else None
        target = account.target(address) if hasattr(account, "target") else ""
        if target.startswith("@"):
            self.somebody(account, target, self.view.chat)
        elif target:
            chat = next((c for c in account.chats.values() if target in (c.id, c.alias)), None)
            if chat is not None:
                self.open(chat)
            else:
                sheet = NewChat(self.hub, self.open_room, self.window(), account=account)
                sheet.to("find")
                sheet.search.setText(target)
                sheet.open()
        elif address.startswith(("https://", "http://", "mailto:")):
            self.ext.api.ui.open_url(address)

    # ── a call ──
    def _call_now(self, video: bool) -> None:
        self.hub.join(self.view.chat, video=video)

    def _called(self) -> None:
        """Have the call on the page while there is one. It goes on when the page is not looked at."""
        account = self.hub.in_call
        if account is None or not self.isVisible():
            self._put_call_away()
        elif self._call is None:
            self._call = self.ext.call_view(account, self.call_room)
            if self._call is not None:
                self.call_room.layout().addWidget(self._call)
                self.call_room.show()
                chat = account.chats.get(account.call.room)
                if chat is not None and (self.view is None or self.view.chat.key != chat.key):
                    on_gui(self.open, chat)
        if self.view is not None:
            self._head()

    def _put_call_away(self) -> None:
        call, self._call = self._call, None
        if call is not None:
            self.call_room.hide()
            call.let_go() if hasattr(call, "let_go") else None
            self.call_room.layout().removeWidget(call)
            discard(call)

    # ── small things ──
    def busy(self, many: int, name: str = "") -> None:
        self._many = max(0, self._many + many)
        self.ext.api.ui.status(tr("chats_moving", name=name) if self._many and name else "" if not self._many else tr("chats_moving", name=""))

    def say(self, words: str) -> None:
        if words:
            self.ext.api.ui.toast(words)


__all__ = ["ChatsPage"]
