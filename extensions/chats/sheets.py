"""What lies over the page: starting a chat, what a room is like, who somebody is, a poll to ask, and a picture or a film to look at."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QFont, QMovie, QPainter, QPixmap
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QSlider, QVBoxLayout, QWidget

from playrax.api import theme, tr
from playrax.api.ui import FormRow, IconButton, PlayraxDialog, ScrollArea, SearchField, Spinner, ToggleRow, button, confirm, discard, label

from .composer import Named
from .model import Chat, Person, explain, of
from .pictures import face, glyph
from .voice import silent
from .words import long, many


class Sheet(PlayraxDialog):
    INSIDE = LIVE = True

    def __init__(self, title: str, parent=None, *, size=(520, 560), subtitle: str = ""):
        super().__init__(title, parent, size=size, subtitle=subtitle)
        self.wrong = label("", "error", wrap=True, size=9.5)
        self.wrong.hide()

    def say(self, what="") -> None:
        import shiboken6
        if shiboken6.isValid(self):
            self.wrong.setText(explain(what) if isinstance(what, Exception) else str(what))
            self.wrong.setVisible(bool(what))

    def good(self, run):
        """Only while it is still open: an answer may take longer than that."""
        import shiboken6
        return lambda *a: run(*a) if shiboken6.isValid(self) else None

    def listed(self) -> tuple[ScrollArea, QVBoxLayout]:
        area, inside = ScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(ScrollArea.Shape.NoFrame)
        lay = QVBoxLayout(inside)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(2)
        lay.addStretch()
        area.setWidget(inside)
        return area, lay


def empty(lay: QVBoxLayout) -> None:
    while lay.count() > 1:
        one = lay.takeAt(0).widget()
        if one is not None:
            discard(one)


class Pressed(QWidget):
    """A line that can be pressed, with buttons at its end."""

    def __init__(self, inside: QWidget, run=None, *buttons):
        super().__init__()
        self.run = run
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(inside, 1)
        for one in buttons:
            row.addWidget(one)
        if run is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, e):                              # noqa: N802 – Qt
        if self.run is not None and self.rect().contains(e.position().toPoint()):
            self.run()


class NewChat(Sheet):
    """With somebody, a new room, or one there is already."""

    def __init__(self, hub, opened, parent=None, *, account=None, space: Chat | None = None):
        super().__init__(tr("chats_new_chat"), parent, size=(560, 620))
        self.hub, self.opened, self.space = hub, opened, space
        self.some = [a for a in hub.on if a.can & {"chat", "make", "join"}]
        self.account = account or (space.account if space is not None else self.some[0])
        self._picture = None
        if len(self.some) > 1:
            self.body.addWidget(label(tr("chats_new_where"), "muted", size=9.6))
            row = QHBoxLayout()
            row.setSpacing(8)
            self.services = {}
            for i, one in enumerate(self.some):
                b = self.services[one.id] = button(one.name, icon_name=f"mark:{one.letter}:{one.colour}", on_click=lambda _=False, i=i: self._other(i))
                b.setCheckable(True)
                b.setChecked(one is self.account)
                row.addWidget(b)
            row.addStretch()
            self.body.addLayout(row)
        self.row = QHBoxLayout()
        self.body.addLayout(self.row)
        self.place = ""                                 # where it is looked, for an account with more than one such place
        self.page = QWidget()
        self.body.addWidget(self.page, 1)
        self.body.addWidget(self.wrong)
        self._typed = QTimer(self)
        self._typed.setSingleShot(True)
        self._typed.setInterval(350)
        self._typed.timeout.connect(self._look)
        self._tabs()

    def _other(self, i: int) -> None:
        self.account, self.place = self.some[i], ""
        for id, one in self.services.items():
            one.setChecked(id == self.account.id)
        self._tabs()

    def _tabs(self) -> None:
        while self.row.count():
            one = self.row.takeAt(0).widget()
            if one is not None:
                discard(one)
        can = self.account.can
        self.ways = [(w, tr(f"chats_way_{w}")) for w, needs in (("people", "chat"), ("find", "directory" if "directory" in can else "join"), ("make", "make")) if needs in can]
        self.buttons = {}
        for way, words in self.ways:
            one = self.buttons[way] = button(words, compact=True, on_click=lambda _=False, way=way: self.to(way))
            one.setCheckable(True)
            self.row.addWidget(one)
        self.row.addStretch()
        self.to("make" if self.space is not None and "make" in can else self.ways[0][0])

    def pick(self, place: str = "") -> None:
        """Look for a room, at one place of those there are."""
        self.place = place
        if "find" in self.buttons:
            self.to("find")

    def to(self, way: str) -> None:
        self.way = way
        for name, one in self.buttons.items():
            one.setChecked(name == way)
        self.say()
        old, self.page = self.page, QWidget()
        self.body.replaceWidget(old, self.page)
        discard(old)
        lay = QVBoxLayout(self.page)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(8)
        if way == "make":
            return self._make(lay)
        self.search = SearchField(tr(f"chats_{way}_ask"))
        self.search.textChanged.connect(lambda _t: self._typed.start())
        self.search.returnPressed.connect(self._enter)
        places = self.account.places()
        if places and self.place not in [id for id, _name in places]:
            self.place = places[0][0]
        if len(places) > 1:
            where = QComboBox()
            for id, name in places:
                where.addItem(tr("chats_on_place", name=name), id)
            where.setCurrentIndex(max(0, where.findData(self.place)))
            where.currentIndexChanged.connect(lambda _i: (setattr(self, "place", where.currentData()), empty(self.list), self._look()))
            lay.addWidget(where)
        lay.addWidget(self.search)
        lay.addWidget(label(tr(f"chats_{way}_hint_{self.account.id}") if not tr(f"chats_{way}_hint_{self.account.id}").startswith("chats_") else tr(f"chats_{way}_hint"), "muted", wrap=True, size=9.2))
        area, self.list = self.listed()
        lay.addWidget(area, 1)
        self.search.setFocus()
        self._look()

    # ── finding ──
    def _look(self) -> None:
        words = self.search.text().strip()
        if self.way == "people":
            known = [Person(c.with_ or c.id, c.name, c.picture, c.state, c.note) for c in self.account.chats.values() if c.kind == "person" and words.casefold() in f"{c.name} {c.with_}".casefold()]
            self._people(known[:12])
            if words and "people" in self.account.can:
                self.account.do("people", {"words": words}, self.good(lambda some: self._people([of(Person, p) for p in some] or known) if self.search.text().strip() == words else None), self.good(self.say))
        elif "directory" in self.account.can and (self.account.places() or not words.startswith(("#", "!", "matrix:", "https://matrix.to"))):
            server = self.place
            if not self.account.places():               # a server may be named first
                server, words = (words.split(" ", 1) + [""])[:2] if words and "." in words.split(" ")[0] and "/" not in words.split(" ")[0] else ("", words)
            if self.list.count() == 1:
                self._say_below(tr("chats_looking"))
            self.account.do("directory", {"words": words, "server": server}, self.good(lambda found: self._rooms(found["rooms"], found.get("note") or "")), self.good(self.say))

    def _people(self, some: list[Person]) -> None:
        empty(self.list)
        for one in some:
            self.list.insertWidget(self.list.count() - 1, Pressed(Named(self.hub, self.account, one), lambda one=one: self._chat(one.id)))

    def _say_below(self, words: str) -> None:
        self.list.insertWidget(self.list.count() - 1, label(words, "muted", wrap=True, size=9.6))

    def _rooms(self, some: list[dict], note: str = "") -> None:
        self.say()
        empty(self.list)
        if note or not some:
            self._say_below(note or tr("chats_none_found"))
        for r in some:
            about = Person(r["id"], r["name"], r.get("picture") or "", note="  ·  ".join(filter(None, [many("chats_people", r["people"]) if r.get("people") else "", " ".join((r.get("topic") or "").split())])))
            go = button(tr("chats_open" if r["there"] else "chats_join"), compact=True, on_click=lambda _=False, r=r: self._join(r["id"] if r["there"] else r.get("alias") or r["id"], r.get("via")))
            self.list.insertWidget(self.list.count() - 1, Pressed(Named(self.hub, self.account, about), None, go))

    def _enter(self) -> None:
        words = self.search.text().strip()
        if words and self.way == "people":
            self._chat(words)
        elif words and self.account.is_address(words):
            self._join(words)
        else:
            self._look()

    def _chat(self, who: str) -> None:
        self.account.do("chat", {"who": who, "server": self.place}, self.good(self._there), self.good(self.say))

    def _join(self, room: str, via=None) -> None:
        for front in ("https://matrix.to/#/", "matrix:r/"):
            room = f"#{room[len(front):]}" if room.startswith(front) and front.endswith("r/") else room.removeprefix(front)
        self.account.do("join", {"room": room.split("?")[0], "via": via or [], "server": self.place}, self.good(self._there), self.good(self.say))

    def _there(self, room: str) -> None:
        self.accept()
        self.opened(self.account, room)

    # ── a new one ──
    def _make(self, lay: QVBoxLayout) -> None:
        can = self.account.can
        self.name, self.topic, self.alias = QLineEdit(), QLineEdit(), QLineEdit()
        lay.addWidget(FormRow(tr("chats_name"), self.name, control_stretch=2))
        if "change" in can:
            lay.addWidget(FormRow(tr("chats_topic"), self.topic, control_stretch=2))
        self.is_space = ToggleRow(tr("chats_make_space"), tr("chats_make_space_hint"), False)
        self.open_ = ToggleRow(tr("chats_make_open"), tr("chats_make_open_hint"), False)
        self.hidden = ToggleRow(tr("chats_make_hidden"), tr("chats_make_hidden_hint"), True)
        for one, there in ((self.is_space, "space" in can and self.space is None), (self.open_, "open" in can), (self.hidden, "encrypt" in can)):
            one.setVisible(there)
            lay.addWidget(one)
        self.alias_row = FormRow(tr("chats_address"), self.alias, control_stretch=2)
        self.alias_row.hide()
        lay.addWidget(self.alias_row)
        self.open_.toggled.connect(lambda on: (self.alias_row.setVisible(on and "open" in can), self.hidden.setChecked(not on) if on else None))
        self.is_space.toggled.connect(lambda on: self.hidden.setVisible(not on and "encrypt" in can))
        lay.addStretch()
        row = QHBoxLayout()
        self.spinner = Spinner(16)
        self.spinner.hide()
        row.addStretch()
        row.addWidget(self.spinner)
        self.go = button(tr("chats_make"), "primary", on_click=self._made)
        row.addWidget(self.go)
        lay.addLayout(row)
        self.name.returnPressed.connect(self._made)
        self.name.setFocus()

    def _made(self) -> None:
        name = self.name.text().strip()
        if not name or not self.go.isEnabled():
            return
        self.go.setEnabled(False)
        self.spinner.show()
        about = {"name": name, "topic": self.topic.text().strip(), "space": self.is_space.isChecked(), "open": self.open_.isChecked(), "alias": self.alias.text().strip().lstrip("#").split(":")[0], "hidden": self.hidden.isChecked() and not self.is_space.isChecked(), "inside": self.space.id if self.space is not None else ""}
        self.account.do("make", about, self.good(self._there), self.good(lambda wrong: (self.go.setEnabled(True), self.spinner.hide(), self.say(wrong))))


class Room(Sheet):
    """What a room is like, and what somebody may change about it."""

    def __init__(self, hub, chat: Chat, parent=None):
        super().__init__(chat.name, parent, size=(560, 660), subtitle=chat.alias)
        self.hub, self.chat, self.account = hub, chat, chat.account
        area, self.list = self.listed()
        self.list.setSpacing(10)
        self.body.addWidget(area, 1)
        self.body.addWidget(self.wrong)
        self.account.do("details", {"room": chat.id}, self.good(self._show), self.good(self.say))

    def _add(self, widget: QWidget) -> QWidget:
        self.list.insertWidget(self.list.count() - 1, widget)
        return widget

    def _change(self, **what) -> None:
        self.say()
        self.account.do("change", {"room": self.chat.id, **what}, None, self.good(self.say))

    def _show(self, d: dict) -> None:
        may = d.get("may") or {}
        for key, words in (("name", "chats_name"), ("topic", "chats_topic")):
            if key in d:
                line = QLineEdit(d[key])
                line.setEnabled(bool(may.get(key)))
                line.editingFinished.connect(lambda key=key, line=line, had=[d[key]]: line.text().strip() != had[0] and (had.__setitem__(0, line.text().strip()), self._change(**{key: line.text().strip()})))
                self._add(FormRow(tr(words), line, control_stretch=2))
        if may.get("picture"):
            self._add(button(tr("chats_change_picture"), compact=True, icon_name="image", on_click=self._picture))
        if "encrypt" in self.account.can:
            row = self._add(ToggleRow(tr("chats_hidden"), tr("chats_hidden_on" if d["hidden"] else "chats_hidden_off"), d["hidden"]))
            row.setEnabled(bool(may.get("hide")) and not d["hidden"])
            row.toggled.connect(lambda on: self._hide(row) if on else None)
        for key, may_, options in (("rule", "rules", ("invite", "public", "knock", "restricted")), ("history", "history", ("joined", "invited", "shared", "world_readable"))):
            if key in d:
                box = QComboBox()
                for option in options:
                    if option != "restricted" or d[key] == option:
                        box.addItem(tr(f"chats_{key}_{option}"), option)
                box.setCurrentIndex(max(0, box.findData(d[key])))
                box.setEnabled(bool(may.get(may_)))
                box.activated.connect(lambda _i, key=key, box=box: self._change(**{key: box.currentData()}))
                self._add(FormRow(tr(f"chats_{key}"), box, control_stretch=2))
        if "listed" in d and may.get("rules"):
            self._add(ToggleRow(tr("chats_listed"), tr("chats_listed_hint"), d["listed"])).toggled.connect(lambda on: self._change(listed=on))
        for key, now in (d.get("levels") or {}).items():
            self._add(self._level(tr(f"chats_level_{key}"), now, may.get("levels"), lambda level, key=key: self._change(levels={key: level})))
        if "call" in d and "call" in self.account.can:
            self._add(self._level(tr("chats_level_call"), d["call"], may.get("levels"), lambda level: self._change(call=level)))
        if d.get("version"):
            self._add(label(tr("chats_version", version=d["version"], id=self.chat.id), "faint", wrap=True, size=8.6)).setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

    def _level(self, words: str, now: int, may, run) -> FormRow:
        box = QComboBox()
        for level in (0, 50, 100):
            box.addItem(tr(f"chats_level_{level}"), level)
        if box.findData(now) < 0:
            box.addItem(str(now), now)
        box.setCurrentIndex(box.findData(now))
        box.setEnabled(bool(may))
        box.activated.connect(lambda _i: run(box.currentData()))
        return FormRow(words, box, control_stretch=1)

    def _hide(self, row) -> None:
        if confirm(self, tr("chats_hidden"), tr("chats_hidden_sure"), ok_text=tr("chats_hidden_do")):
            row.setEnabled(False)
            self._change(hidden=True)
        else:
            row.setChecked(False)

    def _picture(self) -> None:
        file, _ = QFileDialog.getOpenFileName(self, tr("chats_change_picture"), str(Path.home()), "*.png *.jpg *.jpeg *.webp *.gif")
        if file:
            self._change(picture={"path": file, "type": mimetypes.guess_type(file)[0] or "image/png"})


class Somebody(Sheet):
    """Who somebody is, whether that is certain, and what can be done about them in a room."""

    def __init__(self, hub, account, who: str, opened, parent=None, *, room: Chat | None = None, level: int = 0, may: dict | None = None):
        super().__init__(tr("chats_person"), parent, size=(470, 560))
        self.hub, self.account, self.who, self.opened, self.room, self.may = hub, account, who, opened, room, may or {}
        self.head = QWidget()
        self.head.setFixedHeight(92)
        self.person = Person(who, who)
        self.head.paintEvent = self._paint
        hub.came.connect(self.head.update)
        self.body.addWidget(self.head)
        self.trust = label("", "muted", wrap=True, size=9.6)
        self.trust.hide()
        self.body.addWidget(self.trust)
        area, self.list = self.listed()
        self.body.addWidget(area, 1)
        self.body.addWidget(self.wrong)
        self.level = level
        account.do("profile", {"who": who}, self.good(self._known), self.good(lambda _w: self._known({"id": who, "name": who})))
        if "trust" in account.can and who != account.me.id:
            account.do("trust", {"who": who}, self.good(self._trust), lambda _w: None)

    def _paint(self, _e) -> None:
        p, t = QPainter(self.head), theme.current()
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        one = self.person
        if self.account.faces:
            face(p, QRectF(0, 6, 76, 76), self.hub.pictures, self.account.picture(one.picture) if one.picture else "", one.name, state=one.state)
        else:
            glyph(p, QRectF(0, 6, 76, 76), "@")
        p.setPen(t.c("text"))
        p.setFont(theme.font(15, QFont.Weight.DemiBold))
        p.drawText(QRectF(94, 14, self.head.width() - 94, 28), Qt.AlignmentFlag.AlignVCenter, one.name)
        p.setPen(t.c("text_muted"))
        p.setFont(theme.font(9.6))
        p.drawText(QRectF(94, 44, self.head.width() - 94, 20), Qt.AlignmentFlag.AlignVCenter, one.id)
        p.drawText(QRectF(94, 62, self.head.width() - 94, 20), Qt.AlignmentFlag.AlignVCenter, one.note)

    def _known(self, about: dict) -> None:
        self.person = of(Person, about)
        self.head.update()
        empty(self.list)
        can, me = self.account.can, self.who == self.account.me.id
        some = []
        if not me:
            some += [("chats_write_to", "chat", self._chat)] if "chat" in can else []
            some += [("chats_unignore" if about.get("ignored") else "chats_ignore", "eye_off", lambda: self._do("ignore", who=self.who, on=not about.get("ignored")))] if "ignore" in can else []
            if self.room is not None:
                here = {"room": self.room.id, "who": self.who}
                some += [(f"chats_make_{level}", "shield", lambda level=level: self._do("level", **here, level=level)) for level in (0, 50, 100) if self.may.get("levels") and level != self.level and level <= self.may.get("level", 0) and self.level < self.may.get("level", 0)]
                some += [("chats_remove_from", "close", lambda: self._reason("remove_person", **here))] if self.may.get("remove") and self.level < self.may.get("level", 0) else []
                some += [("chats_ban_from", "warning", lambda: self._reason("ban", **here, on=True))] if self.may.get("ban") and self.level < self.may.get("level", 0) else []
        for words, icon, run in some:
            self.list.insertWidget(self.list.count() - 1, button(tr(words, name=self.person.name), "ghost", icon_name=icon, on_click=lambda _=False, run=run: run()))
        both = [self.account.chats[r] for r in about.get("rooms") or [] if r in self.account.chats]
        if both and not me:
            self.list.insertWidget(self.list.count() - 1, label(tr("chats_both_in"), "muted", size=9.4, bold=True))
            for chat in both[:12]:
                self.list.insertWidget(self.list.count() - 1, Pressed(Named(self.hub, self.account, Person(chat.id, chat.name, chat.picture, note=chat.topic)), lambda chat=chat: (self.accept(), self.opened(self.account, chat.id))))

    def _trust(self, about: dict) -> None:
        if not about.get("keys") and not about.get("devices"):
            return
        self.trust.setText(tr("chats_trust_changed" if about.get("changed") or about.get("was") and not about["good"] else "chats_trust_good" if about["good"] else "chats_trust_no", count=len(about.get("devices") or [])))
        self.trust.show()
        if about.get("changed") or about.get("was") and not about["good"]:
            self.list.insertWidget(0, button(tr("chats_trust_accept"), "ghost", icon_name="shield", on_click=lambda: self._do("accept_change", who=self.who)))
        if about.get("keys") and not about["good"]:
            self.list.insertWidget(0, button(tr("chats_compare"), "ghost", icon_name="shield", on_click=lambda: (self.accept(), self.account.do("compare", {"who": self.who}))))

    def _chat(self) -> None:
        self.account.do("chat", {"who": self.who}, self.good(lambda room: (self.accept(), self.opened(self.account, room))), self.good(self.say))

    def _reason(self, what: str, **about) -> None:
        if confirm(self, tr(f"chats_{'ban' if what == 'ban' else 'remove'}_from", name=self.person.name), tr("chats_sure", name=self.person.name), danger=True):
            self._do(what, **about)

    def _do(self, what: str, **about) -> None:
        self.account.do(what, about, self.good(lambda _v: self.accept()), self.good(self.say))


class Poll(Sheet):
    def __init__(self, asked, parent=None):
        super().__init__(tr("chats_poll"), parent, size=(480, 480))
        self.asked = asked
        self.asks = QLineEdit()
        self.asks.setPlaceholderText(tr("chats_poll_asks"))
        self.body.addWidget(self.asks)
        self.lines: list[QLineEdit] = []
        self.rows = QVBoxLayout()
        self.body.addLayout(self.rows)
        for _ in range(2):
            self._more()
        self.body.addWidget(button(tr("chats_poll_more"), "ghost", icon_name="plus", on_click=self._more), 0, Qt.AlignmentFlag.AlignLeft)
        self.several = ToggleRow(tr("chats_poll_several"), "", False)
        self.secret = ToggleRow(tr("chats_poll_secret"), "", False)
        self.body.addWidget(self.several)
        self.body.addWidget(self.secret)
        self.body.addStretch()
        self.body.addWidget(button(tr("chats_poll_ask"), "primary", on_click=self._go), 0, Qt.AlignmentFlag.AlignRight)

    def _more(self) -> None:
        if len(self.lines) < 20:
            line = QLineEdit()
            line.setPlaceholderText(tr("chats_poll_answer", number=len(self.lines) + 1))
            self.lines.append(line)
            self.rows.addWidget(line)
            line.setFocus() if len(self.lines) > 2 else None

    def _go(self) -> None:
        answers = [line.text().strip() for line in self.lines if line.text().strip()]
        if self.asks.text().strip() and len(answers) > 1:
            self.accept()
            self.asked({"asks": self.asks.text().strip(), "answers": answers, "most": len(answers) if self.several.isChecked() else 1, "secret": self.secret.isChecked()})


class Pick(Sheet):
    """One of the chats: where to pass something on to."""

    def __init__(self, hub, title: str, picked, parent=None, *, account=None):
        super().__init__(title, parent, size=(460, 560))
        self.hub, self.picked, self.account = hub, picked, account
        self.search = SearchField(tr("chats_search"))
        self.search.textChanged.connect(self._show)
        self.body.addWidget(self.search)
        area, self.list = self.listed()
        self.body.addWidget(area, 1)
        self._show("")

    def _show(self, words: str) -> None:
        empty(self.list)
        for chat in [c for _n, some in self.hub.sorted(words=words) for c in some if c.there == "join" and c.writes and self.account in (None, c.account)][:40]:
            self.list.insertWidget(self.list.count() - 1, Pressed(Named(self.hub, chat.account, Person(chat.id, chat.name, chat.picture, note=chat.topic)), lambda chat=chat: (self.accept(), self.picked(chat))))


class Look(Sheet):
    """A picture or a film, large."""

    def __init__(self, title: str, file: str, kind: str, save, parent=None):
        super().__init__(title, parent, size=(1100, 760))
        self.file, self.kind, self._player, self._movie, self._pix = file, kind, None, None, QPixmap()
        self.sheet = QWidget()
        self.sheet.setMinimumSize(QSize(320, 200))
        self.sheet.paintEvent = self._paint
        self.body.addWidget(self.sheet, 1)
        row = QHBoxLayout()
        if kind == "video":
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
            self._player, self._out, self._sink = QMediaPlayer(self), QAudioOutput(self), QVideoSink(self)
            self._out.setMuted(silent())
            self._player.setAudioOutput(self._out)
            self._player.setVideoSink(self._sink)
            self._sink.videoFrameChanged.connect(lambda _f: self.sheet.update())
            self._player.errorOccurred.connect(lambda *_: self.say(tr("chats_no_film")))
            self.toggle = IconButton("pause", "", 34, 18)
            self.toggle.clicked.connect(lambda: self._player.pause() if self._player.isPlaying() else self._player.play())
            self._player.playingChanged.connect(lambda on: self.toggle.setIcon(self._icon("pause" if on else "play")))
            self.slide, self.time = QSlider(Qt.Orientation.Horizontal), label("", "muted", size=9.2)
            self._player.durationChanged.connect(lambda n: self.slide.setRange(0, n))
            self._player.positionChanged.connect(lambda n: (self.slide.setValue(n) if not self.slide.isSliderDown() else None, self.time.setText(f"{long(n)} / {long(self._player.duration())}")))
            self.slide.sliderMoved.connect(self._player.setPosition)
            for one, share in ((self.toggle, 0), (self.slide, 1), (self.time, 0)):
                row.addWidget(one, share)
            self._player.setSource(QUrl.fromLocalFile(file))
            self._player.play()
        else:
            self._movie = QMovie(file)
            if self._movie.isValid() and self._movie.frameCount() != 1:
                self._movie.frameChanged.connect(lambda _n: self.sheet.update())
                self._movie.start()
            else:
                self._movie = None
                self._pix = QPixmap(file)
            row.addStretch()
        row.addWidget(button(tr("chats_save"), icon_name="download", on_click=save))
        self.body.addWidget(self.wrong)
        self.body.addLayout(row)

    @staticmethod
    def _icon(name: str):
        from playrax.api.ui import icon
        return icon(name, 18)

    def _paint(self, _e) -> None:
        p, box = QPainter(self.sheet), QRectF(self.sheet.rect())
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._player is not None:
            image = self._sink.videoFrame().toImage()
            if image.isNull():
                return
            side = image.size().scaled(self.sheet.size(), Qt.AspectRatioMode.KeepAspectRatio)
            p.drawImage(QRectF(box.center().x() - side.width() / 2, box.center().y() - side.height() / 2, side.width(), side.height()), image)
            return
        pix = self._movie.currentPixmap() if self._movie is not None else self._pix
        if pix.isNull():
            return
        side = pix.size() if pix.width() <= box.width() and pix.height() <= box.height() else pix.size().scaled(self.sheet.size(), Qt.AspectRatioMode.KeepAspectRatio)
        p.drawPixmap(QRectF(box.center().x() - side.width() / 2, box.center().y() - side.height() / 2, side.width(), side.height()), pix, QRectF(pix.rect()))

    def done(self, how: int) -> None:
        if self._player is not None:
            self._player.stop()
        super().done(how)


__all__ = ["Look", "NewChat", "Pick", "Poll", "Pressed", "Room", "Sheet", "Somebody", "empty"]
