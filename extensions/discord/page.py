"""Discord as a page of Playrax's window: chats and servers on the left, what is written in the middle, and the call over it."""

from __future__ import annotations

import html

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QBrush, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import EmptyState, IconButton, button, label

from .console import when
from .film import Film

KEY = Qt.ItemDataRole.UserRole
#: How large a face is in the lists, and a picture somebody sent at most.
FACE, PICTURE = 28, QSize(420, 260)


def round_(file: str, size: int = FACE * 2) -> QPixmap:
    """A face, cut to a circle."""
    whole = QPixmap(file)
    if whole.isNull():
        return whole
    whole = whole.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    whole = whole.copy((whole.width() - size) // 2, (whole.height() - size) // 2, size, size)
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(whole))
    p.drawEllipse(0, 0, size, size)
    p.end()
    return out


class DiscordPage(QWidget):
    def __init__(self, extension, parent=None):
        super().__init__(parent)
        self.ext, self.app, self.pictures = extension, extension.app, extension.pictures
        self.setObjectName("discord")
        self.setStyleSheet("#discord QListWidget, #discord QTextBrowser { background: transparent; border: none; }")       # words on the page, and no boxes
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)
        self._how, self._shown = "", {}
        self.before = QWidget()
        QVBoxLayout(self.before)
        self.stack.addWidget(self.before)
        self.stack.addWidget(self._build())
        self.app.changed.connect(self.refresh)
        self.pictures.came.connect(self._faces)
        self.refresh()

    def _list(self, wide: int) -> QListWidget:
        out = QListWidget()
        out.setFixedWidth(wide)
        out.setIconSize(QSize(FACE, FACE))
        out.setFrameShape(QListWidget.Shape.NoFrame)
        out.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        out.itemClicked.connect(self._pressed)
        return out

    def _build(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(18, 14, 18, 14)
        row.setSpacing(14)
        self.places, self.channels = self._list(210), self._list(210)
        row.addWidget(self.places)
        row.addWidget(self.channels)
        column = QVBoxLayout()
        column.setSpacing(10)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 48, 0)             # the window has its bell there
        self.title = label("", "title")
        head.addWidget(self.title, 1)
        self.where = label("", "muted")
        head.addWidget(self.where)
        self.mute = button("", icon_name="mic", on_click=lambda: self.app.do("mute"))
        self.deaf = button("", icon_name="headphones", on_click=lambda: self.app.do("deaf"))
        self.leave = button(tr("discord_leave"), "danger", icon_name="phone_off", on_click=lambda: self.app.do("leave"))
        for one in (self.mute, self.deaf, self.leave):
            head.addWidget(one)
        out = IconButton("external", tr("discord_show", name=self.app.name))
        out.clicked.connect(lambda: self.app.show(self.ext.api))
        head.addWidget(out)
        column.addLayout(head)
        self.film = Film(self.app)
        self.film.hide()
        column.addWidget(self.film, 2)
        self.text = QTextBrowser()
        self.text.setOpenLinks(False)
        self.text.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.text.anchorClicked.connect(self._link)
        column.addWidget(self.text, 1)
        self.line = QLineEdit()
        self.line.setMaxLength(1900)
        self.line.returnPressed.connect(self._send)
        column.addWidget(self.line)
        row.addLayout(column, 1)
        return page

    # ── until it is there ──
    def _until(self, how: str) -> None:
        name, lay = self.app.name, self.before.layout()
        while lay.count():
            lay.takeAt(0).widget().deleteLater()
        does = {"off": ("discord_start", self.app.start), "elsewhere": ("discord_restart", self.app.restart), "login": ("discord_show", lambda: self.app.show(self.ext.api))}.get(how)
        lay.addWidget(EmptyState("chat", tr(f"discord_is_{how or 'off'}", name=name), tr(f"discord_is_{how or 'off'}_text", name=name), button(tr(does[0], name=name), "primary", on_click=does[1]) if does is not None else None))

    # ── as it is now ──
    def refresh(self) -> None:
        how = self.app.how
        self.stack.setCurrentIndex(1 if how == "on" else 0)
        if how != "on":
            if how != self._how:
                self._until(how)
            self._how = how
            return
        self._how = how
        s = self.app.state
        chats = {d["id"] for d in s["dms"]}
        self._fill(self.places, "places", [(f"guildsnav___{g['id']}", g["name"], g["mentions"], g["picture"], g["on"]) for g in s["guilds"] if g["id"] not in chats], [("home", tr("discord_chats"), 0, "", False)])
        self._fill(self.channels, "channels", [(d["key"], d["name"], d["unread"], d["picture"], d["on"]) for d in s["dms"]]
                   or [("" if c["head"] else f"channels___{c['id']}", c["name"] if c["head"] or not c["voice"] else f"{c['name']}  ({len(c['people'])})", c["mentions"], "", c["on"]) for c in s["channels"]])
        v = s["voice"]
        self.title.setText(s["title"])
        self.where.setText(v.get("where", "") if v.get("in") else "")
        for one in (self.mute, self.deaf, self.leave):
            one.setVisible(bool(v.get("in")))
        self.mute.setText(tr("discord_unmute" if v.get("mute") else "discord_mute"))
        self.deaf.setText(tr("discord_undeaf" if v.get("deaf") else "discord_deaf"))
        self.film.setVisible(self.film.there)
        self.line.setVisible(s["writes"])
        self.line.setPlaceholderText(s["ask"] or tr("discord_write"))
        if s["messages"] != self._shown.get("messages"):
            self._shown["messages"] = s["messages"]
            self._write_out(s["messages"])

    def _fill(self, where: QListWidget, name: str, some: list[tuple], first: list[tuple] = ()) -> None:
        some = [*first, *some]
        if some == self._shown.get(name):
            return
        self._shown[name] = some
        at = where.verticalScrollBar().value()
        where.clear()
        for key, words, news, picture, on in some:
            item = QListWidgetItem(f"{words}   • {news}" if news else words)
            item.setData(KEY, (key, picture))
            if not key:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            if on:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            where.addItem(item)
        where.verticalScrollBar().setValue(at)
        self._faces()

    def _faces(self) -> None:
        for where in (self.places, self.channels):
            for i in range(where.count()):
                item = where.item(i)
                file = self.pictures.of((item.data(KEY) or ("", ""))[1])
                if file and item.icon().isNull():
                    item.setIcon(QIcon(round_(file)))
        if "messages" in self._shown:
            self._write_out(self._shown["messages"])

    def _write_out(self, some: list[dict]) -> None:
        bar = self.text.verticalScrollBar()
        end = bar.value() >= bar.maximum() - 30
        at, out = bar.value(), []
        for m in some:
            if not m["joined"]:
                out.append(f'<p style="margin:12px 0 2px 0"><b>{html.escape(m["who"])}</b> &nbsp;<small>{when(m["time"])}</small></p>')
            if m["answers"]:
                out.append(f'<p style="margin:0 0 0 12px"><small>↪ {html.escape(m["answered"])}: {html.escape(m["answers"])}</small></p>')
            words = html.escape("\n".join(filter(None, [m["words"], *(f"📎 {f}" for f in m["files"])]))).replace("\n", "<br>")
            if words:
                out.append(f'<p style="margin:0">{words}</p>')
            file = self.pictures.of(m["image"])
            if file:
                size = QPixmap(file).size()
                size = size.scaled(PICTURE, Qt.AspectRatioMode.KeepAspectRatio) if size.width() > PICTURE.width() or size.height() > PICTURE.height() else size
                out.append(f'<p style="margin:4px 0"><img src="{QUrl.fromLocalFile(file).toString()}" width="{size.width()}" height="{size.height()}"></p>')
            if m["liked"]:
                out.append(f'<p style="margin:2px 0"><small>{html.escape("   ".join(f"{sign} {many}" for sign, many in m["liked"]))}</small></p>')
        self.text.setHtml("".join(out))
        bar.setValue(bar.maximum() if end else at)

    # ── what is pressed ──
    def _pressed(self, item: QListWidgetItem) -> None:
        key = (item.data(KEY) or ("", ""))[0]
        if key == "home":
            self.app.do("home")
        elif key:
            self.app.do("go", key)

    def _send(self) -> None:
        words = self.line.text().strip()
        if words:
            self.line.clear()
            self.app.do("say", words)

    def _link(self, url: QUrl) -> None:
        self.ext.api.ui.open_url(url.toString())


__all__ = ["DiscordPage"]
