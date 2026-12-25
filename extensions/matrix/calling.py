"""The call on the screen: Element Call as it is, with a line of Playrax's own buttons under it.

It lives in the page out of sight and is only shown here, so it goes on when
somebody looks at something else.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QStackedLayout, QVBoxLayout, QWidget

from playrax.api import icons, theme, tr
from playrax.api.ui import EmptyState, IconButton, Spinner, button, label


class CallView(QWidget):
    def __init__(self, account, parent=None):
        super().__init__(parent)
        from PySide6.QtWebEngineWidgets import QWebEngineView
        self.account = account
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        room = QWidget()
        self.stack = QStackedLayout(room)
        waits = QWidget()
        column = QVBoxLayout(waits)
        column.addStretch()
        column.addWidget(Spinner(28), 0, Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(label(tr("matrix_call_begins"), "muted"), 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch()
        self.stack.addWidget(waits)
        self.view = QWebEngineView()
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.stack.addWidget(self.view)
        self.stack.addWidget(EmptyState("phone", tr("matrix_call_over"), ""))
        lay.addWidget(room, 1)
        self.bar = QWidget()
        self.bar.setFixedHeight(52)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(16, 0, 16, 0)
        row.setSpacing(6)
        self.lock = label("")
        self.lock.setPixmap(icons.pixmap("lock", 14, theme.color("success")))
        self.lock.setToolTip(tr("matrix_call_hidden"))
        row.addWidget(self.lock)
        self.name = label("", size=10.4, bold=True)
        row.addWidget(self.name)
        row.addStretch()
        self.mic, self.camera, self.deaf = IconButton("mic", "", 38, 18), IconButton("video", "", 38, 18), IconButton("headphones", "", 38, 18)
        self.mic.clicked.connect(lambda: account.do("set_call", {"mic": not account.call.mic}))
        self.camera.clicked.connect(lambda: account.do("set_call", {"camera": not account.call.camera}))
        self.deaf.clicked.connect(lambda: account.do("deaf", {"on": not account.deaf}))
        for one in (self.mic, self.camera, self.deaf):
            row.addWidget(one)
        row.addWidget(button(tr("matrix_hang_up"), "danger", icon_name="phone_off", compact=True, on_click=lambda: account.do("leave_call", {})))
        lay.addWidget(self.bar)
        self._shown = False
        account.called.connect(self.refresh)
        account.engine.asks_screen.connect(self._screen)
        self.refresh()

    def refresh(self) -> None:
        account, call = self.account, self.account.call
        if not call.room:
            self.let_go()
            self.stack.setCurrentIndex(2)
            self.bar.hide()
            return
        self.name.setText(call.name)
        self.lock.setVisible(call.hidden)
        for one, on, icon, words in ((self.mic, call.mic, "mic", "mute"), (self.camera, call.camera, "video", "camera"), (self.deaf, not account.deaf, "headphones", "deaf")):
            one.setIcon(icons.icon(icon if on else f"{icon}_off", 18, None if on else theme.color("danger")))
            one.setToolTip(tr(f"matrix_{words}_{'off' if on else 'on'}"))
            one.setEnabled(call.there)
        self.stack.setCurrentIndex(1 if call.there or self._shown else 0)
        if self.isVisible():
            self._take()

    def _take(self) -> None:
        """Have the page in here. It can only be shown in one place at a time."""
        page = self.account.engine.page
        if page is not None and self.account.call.room and self.view.page() is not page:
            self.view.setPage(page)
            self._shown = True
            self.stack.setCurrentIndex(1)

    def let_go(self) -> None:
        """The page goes on out of sight."""
        page = self.account.engine.page
        if page is not None and self._shown and self.view.page() is page:
            from PySide6.QtWebEngineCore import QWebEnginePage
            self.view.setPage(QWebEnginePage(self.view))
            page.setVisible(True)
        self._shown = False

    def showEvent(self, e):                                      # noqa: N802 – Qt
        super().showEvent(e)
        self.refresh()

    def hideEvent(self, e):                                      # noqa: N802
        self.let_go()
        super().hideEvent(e)

    def _screen(self, asks) -> None:
        """Which screen or window to show to the others."""
        if not self.isVisible():
            return
        from playrax.api.ui import make_menu
        some = [(model.data(model.index(i)), model.index(i), way) for model, way in ((asks.screensModel(), asks.selectScreen), (asks.windowsModel(), asks.selectWindow)) for i in range(model.rowCount())]
        if len(some) == 1:
            return some[0][2](some[0][1])
        menu, chosen = make_menu(self), []
        for words, index, way in some:
            menu.addAction(str(words)[:70], lambda index=index, way=way: chosen.append((index, way)))
        menu.exec(self.mapToGlobal(self.bar.geometry().topLeft()))
        if chosen:
            chosen[0][1](chosen[0][0])
        else:
            asks.cancel()


__all__ = ["CallView"]
