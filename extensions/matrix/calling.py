"""The call on the screen: Element Call as it is, with a line of Playrax's own buttons under it.

It lives in the page out of sight and is only shown here, so it goes on when
somebody looks at something else.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QStackedLayout, QVBoxLayout, QWidget

from playrax.api import icons, require, theme, tr
from playrax.api.ui import EmptyState, Spinner, label

chats = require("chats")
Round, line_of = chats.Round, chats.line_of


class Whole(QWidget):
    """The call over all of the window, and that over all of the screen. It stays in the same window, so that the picture does not stop for a moment."""

    def __init__(self, window: QWidget, what: QWidget, leave):
        super().__init__(window)
        self._window, self._was = window, window.windowState()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(what)
        what.show()
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, leave, context=Qt.ShortcutContext.WindowShortcut)
        window.installEventFilter(self)
        self.setGeometry(window.rect())
        self.show()
        self.raise_()
        window.showFullScreen()

    def eventFilter(self, watched, event):                       # noqa: N802 – Qt
        if watched is self._window and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._window.rect())
        return False

    def end(self) -> None:
        self._window.removeEventFilter(self)
        self.hide()
        self.deleteLater()
        if not self._was & Qt.WindowState.WindowFullScreen:
            self._window.setWindowState(self._was)

    def paintEvent(self, _e):                                    # noqa: N802
        QPainter(self).fillRect(self.rect(), theme.color("base"))


class CallView(QWidget):
    def __init__(self, account, parent=None):
        super().__init__(parent)
        from PySide6.QtWebEngineWidgets import QWebEngineView
        self.account = account
        self._home = QVBoxLayout(self)
        self._home.setContentsMargins(0, 0, 0, 0)
        self._home.setSpacing(0)
        #: The picture and the buttons. It is what goes over the whole screen.
        self.all = QWidget()
        lay = QVBoxLayout(self.all)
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
        self.bar = self._bar()
        lay.addWidget(self.bar)
        self._home.addWidget(self.all)
        self._over: Whole | None = None
        self._shown = False
        self._since = 0.0
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        account.called.connect(self.refresh)
        account.engine.asks_screen.connect(self._screen)
        account.engine.full.connect(self._picture_full)
        self.refresh()

    def _bar(self) -> QWidget:
        """Whose call it is on the left, what is pressed all the time in the middle, and the rest on the right."""
        account, bar = self.account, QWidget()
        bar.setFixedHeight(74)
        grid = QGridLayout(bar)
        grid.setContentsMargins(18, 0, 18, 0)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(2, 1)
        words = QHBoxLayout()
        words.setSpacing(8)
        self.lock = label("")
        self.lock.setPixmap(icons.pixmap("lock", 14, theme.color("success")))
        self.lock.setToolTip(tr("matrix_call_hidden"))
        self.name, self.long = label("", size=10.4, bold=True), label("", "muted", size=9.4)
        for one in (self.lock, self.name, self.long):
            words.addWidget(one)
        words.addStretch(1)
        self.about = QWidget()
        self.about.setLayout(words)
        words.setContentsMargins(0, 0, 0, 0)
        grid.addWidget(self.about, 0, 0)
        self.mic, self.camera, self.share, self.hand, self.deaf = (Round(sign, "", 46, 20) for sign in ("mic", "video", "screen", "smile", "headphones"))
        self.away = Round("phone_off", tr("matrix_hang_up"), 46, 21, "danger")
        self.mic.clicked.connect(lambda: account.do("set_call", {"mic": not account.call.mic}))
        self.camera.clicked.connect(lambda: account.do("set_call", {"camera": not account.call.camera}))
        self.share.clicked.connect(lambda: account.engine.press("screen"))
        self.hand.clicked.connect(lambda: account.engine.press("hand"))
        self.deaf.clicked.connect(lambda: account.do("deaf", {"on": not account.deaf}))
        self.away.clicked.connect(lambda: account.do("leave_call", {}))
        middle = QWidget()
        middle.setLayout(line_of(self.mic, self.camera, self.share, self.hand, self.deaf, self.away))
        grid.addWidget(middle, 0, 1)
        self.gear, self.whole = Round("gear", tr("matrix_call_settings"), 38, 18), Round("fullscreen", tr("matrix_call_full"), 38, 18)
        self.gear.quiet = self.whole.quiet = True
        self.gear.clicked.connect(lambda: account.engine.press("settings"))
        self.whole.clicked.connect(lambda: self.set_full(self._over is None))
        rest = QWidget()
        side = line_of(self.gear, self.whole, gap=4)
        side.insertStretch(0, 1)
        rest.setLayout(side)
        grid.addWidget(rest, 0, 2)
        return bar

    def refresh(self) -> None:
        account, call = self.account, self.account.call
        if not call.room:
            self.set_full(False)
            self.let_go()
            self.stack.setCurrentIndex(2)
            self.bar.hide()
            self._clock.stop()
            self._since = 0.0
            return
        self.name.setText(call.name if len(call.name) < 28 else f"{call.name[:26]}…")
        self.lock.setVisible(call.hidden)
        for one, on, icon, words in ((self.mic, call.mic, "mic", "mute"), (self.camera, call.camera, "video", "camera"), (self.deaf, not account.deaf, "headphones", "deaf")):
            one.be(icon if on else f"{icon}_off", "plain" if on else "off", tr(f"matrix_{words}_{'off' if on else 'on'}"))
            one.setEnabled(call.there)
        some, sharing = account.hands["some"], account.hands["sharing"]
        self.share.be("screen", "accent" if sharing else "plain", tr("matrix_share_off" if sharing else "matrix_share_on"))
        self.hand.say(tr("matrix_hand"))
        for one, what in ((self.share, "screen"), (self.hand, "hand"), (self.gear, "settings")):
            one.setVisible(what in some)
        if call.there and not self._since:
            self._since = time.monotonic()
            self._clock.start()
        self._tick()
        self.stack.setCurrentIndex(1 if call.there or self._shown else 0)
        if self.isVisible() or self._over is not None:
            self._take()

    def _tick(self) -> None:
        gone = int(time.monotonic() - self._since) if self._since else 0
        self.long.setText(f"{gone // 3600}:{gone // 60 % 60:02}:{gone % 60:02}" if gone >= 3600 else f"{gone // 60}:{gone % 60:02}" if self._since else "")

    def resizeEvent(self, e):                                    # noqa: N802 – Qt
        super().resizeEvent(e)
        self.about.setVisible(self.width() > 620)

    # ── over the whole screen ──
    def _picture_full(self, on: bool) -> None:
        """Somebody has pressed that on one of the pictures in the call. Nothing but the picture is seen then."""
        if self.isVisible() or self._over is not None:
            self.set_full(on, bare=True)

    def set_full(self, on: bool, *, bare: bool = False) -> None:
        if on == (self._over is not None):
            if on:
                self.bar.setVisible(not bare)
            return
        if on:
            self._over = Whole(self.window(), self.all, self._leave_full)
            self.bar.setVisible(not bare)
        else:
            over, self._over = self._over, None
            self._home.addWidget(self.all)
            self.all.show()
            self.bar.setVisible(bool(self.account.call.room))
            over.end()
        self.whole.say(tr("matrix_call_full_off" if on else "matrix_call_full"))

    def _leave_full(self) -> None:
        """The way out is the same for both: what the page has over the whole screen it takes back itself."""
        page = self.account.engine.page
        if page is not None:
            page.triggerAction(page.WebAction.ExitFullScreen)
        self.set_full(False)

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
        self.set_full(False)
        self.let_go()
        super().hideEvent(e)

    def _screen(self, asks) -> None:
        """Which screen or window to show to the others."""
        if not self.isVisible() and self._over is None:
            return
        from playrax.api.ui import make_menu
        some = [(model.data(model.index(i)), model.index(i), way) for model, way in ((asks.screensModel(), asks.selectScreen), (asks.windowsModel(), asks.selectWindow)) for i in range(model.rowCount())]
        if len(some) == 1:
            return some[0][2](some[0][1])
        menu, chosen = make_menu(self), []
        for words, index, way in some:
            menu.addAction(str(words)[:70], lambda index=index, way=way: chosen.append((index, way)))
        menu.exec(self.share.mapToGlobal(self.share.rect().topLeft()))
        if chosen:
            chosen[0][1](chosen[0][0])
        else:
            asks.cancel()


__all__ = ["CallView"]
