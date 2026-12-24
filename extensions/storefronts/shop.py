"""The stores' own shops, in one window of Playrax's: a tab for each, signed in where its library is.

What is shown is the store's own website. Playrax puts nothing into a page and
reads nothing out of one – it only looks at the address, to know a game
somebody has already, and when something may have been bought.

It is a window of its own and not a page in Playrax's. Qt has to take a window
down and make it anew to put a browser into it, and on Wayland that is Playrax
going away and coming back somewhere else.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from urllib.parse import quote_plus

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QFontMetrics, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMainWindow, QStackedWidget, QVBoxLayout, QWidget

from playrax.api import Extension, theme, tr
from playrax.api.ui import ElidedLabel, IconButton, button, icon, icon_names, label, make_menu, popup_below

from .signin import web_available
from .web import quiet_page

log = logging.getLogger("playrax.ext.storefronts")

#: What a page may be loaded from. Anything else is for a program, and handed to the store.
PAGES = {"http", "https", "about", "data", "blob", "chrome-error"}
#: Between two looks at a library because something may have been bought.
PATIENCE = 30.0
#: How long the pages are kept after the window was closed.
KEPT = 5 * 60 * 1000
#: Chromium's number for a load that was called off, which is no failure.
CALLED_OFF = -3


def shown(url: QUrl) -> str:
    """An address as it is read: whose page it is, and where on it."""
    if url.scheme() not in ("http", "https"):
        return ""
    host = url.host().removeprefix("www.")
    path = url.path().rstrip("/")
    return f"{host}{path}" if url.scheme() == "https" else f"http://{host}{path}"


def wanted(text: str, search: str) -> str:
    """What somebody typed: an address, or something to look for in the store."""
    text = text.strip()
    if not text:
        return ""
    if re.match(r"https?://\S+$", text):
        return text
    if not re.search(r"\s", text) and re.match(r"(?:[\w-]+\.)+[a-z]{2,}(?:[/?#]|$)", text, re.I):
        return "https://" + text
    return search.replace("{}", quote_plus(text)) if search else ""


# ── small parts ──────────────────────────────────────────────────────────────
class Tabs(QWidget):
    """The stores by name. Plain text, and a line under the one that is open."""

    chosen = Signal(str)
    GAP, HEIGHT = 22, 38

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names: list[tuple[str, str]] = []
        self.current = ""
        self._over = ""
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(self.HEIGHT)

    def set_names(self, names: list) -> None:
        self.names = list(names)
        self.setVisible(len(names) > 1)
        self.updateGeometry()
        self.update()

    def set_current(self, key: str) -> None:
        self.current = key
        self.update()

    def _font(self):
        from PySide6.QtGui import QFont
        return theme.font(10, QFont.Weight.DemiBold)

    def places(self) -> list:
        metrics, x, out = QFontMetrics(self._font()), 0.0, []
        for key, name in self.names:
            wide = metrics.horizontalAdvance(name)
            out.append((key, name, QRectF(x, 0, wide, self.height())))
            x += wide + self.GAP
        return out

    def sizeHint(self) -> QSize:                           # noqa: N802 – Qt
        places = self.places()
        return QSize(int(places[-1][2].right()) + 2 if places else 0, self.HEIGHT)

    minimumSizeHint = sizeHint                             # noqa: N815 – Qt

    def _at(self, x: float) -> str:
        return next((key for key, _name, box in self.places() if box.left() - self.GAP / 2 <= x <= box.right() + self.GAP / 2), "")

    def mouseMoveEvent(self, event) -> None:               # noqa: N802 – Qt
        self._over = self._at(event.position().x())
        self.update()

    def leaveEvent(self, _event) -> None:                  # noqa: N802 – Qt
        self._over = ""
        self.update()

    def mousePressEvent(self, event) -> None:              # noqa: N802 – Qt
        key = self._at(event.position().x())
        if key and event.button() == Qt.MouseButton.LeftButton:
            self.chosen.emit(key)

    def paintEvent(self, _event) -> None:                  # noqa: N802 – Qt
        t, p = theme.current(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setFont(self._font())
        for key, name, box in self.places():
            here = key == self.current
            p.setPen(t.c("text" if here or key == self._over else "text_muted"))
            p.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
            if here:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(t.c("accent"))
                p.drawRoundedRect(QRectF(box.left(), self.height() - 3, box.width(), 2), 1, 1)
        p.end()


class Line(QWidget):
    """How far a page has loaded, as a line one can overlook."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(2)
        self.part = 0.0

    def set_part(self, part: float) -> None:
        if part != self.part:
            self.part = part
            self.update()

    def paintEvent(self, _event) -> None:                  # noqa: N802 – Qt
        t, p = theme.current(), QPainter(self)
        p.fillRect(QRectF(0, 1, self.width(), 1), t.c("text", 0.08))
        if 0.0 < self.part < 1.0:
            p.fillRect(QRectF(0, 0, self.width() * max(0.06, self.part), 2), t.c("accent"))
        p.end()


class Address(QLineEdit):
    """The address of the page, and the search of the store. It is whole while somebody is in it."""

    entered = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.url = QUrl()
        self.setProperty("role", "search")                 # the same field as the library's, with room for a sign in front
        self._sign = QLabel(self)
        self._sign.setFixedSize(16, 16)
        self.returnPressed.connect(lambda: self.entered.emit(self.text()))

    def set_url(self, url: QUrl) -> None:
        self.url = QUrl(url)
        safe = url.scheme() == "https"
        self._sign.setVisible(safe or url.scheme() == "http")
        self._sign.setPixmap(icon("shield" if safe else "warning", 14).pixmap(14, 14))
        self._sign.setToolTip(tr("shop_encrypted" if safe else "shop_not_encrypted", host=url.host()))
        if not self.hasFocus():
            self._short()

    def resizeEvent(self, event) -> None:                  # noqa: N802 – Qt
        super().resizeEvent(event)
        self._sign.move(10, (self.height() - 16) // 2)

    def _short(self) -> None:
        self.setText(shown(self.url))
        self.setCursorPosition(0)

    def focusInEvent(self, event) -> None:                 # noqa: N802 – Qt
        super().focusInEvent(event)
        self.setText(self.url.toString() if self.url.scheme() in ("http", "https") else "")
        QTimer.singleShot(0, self.selectAll)

    def focusOutEvent(self, event) -> None:                # noqa: N802 – Qt
        super().focusOutEvent(event)
        if event.reason() != Qt.FocusReason.PopupFocusReason:
            self._short()

    def keyPressEvent(self, event) -> None:                # noqa: N802 – Qt
        if event.key() == Qt.Key.Key_Escape:
            self.clearFocus()
            return
        super().keyPressEvent(event)


# ── one store ────────────────────────────────────────────────────────────────
class Place(QStackedWidget):
    """One store's pages: the shop, and on top of it whatever that opens – a payment, a "sign in with"."""

    moved = Signal()                                       # the address, or whether something is loading
    said = Signal(str, object)                             # a sentence, and what can be done about it

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.views: list = []
        self.part = 0.0
        self.bought = False
        self._looked = 0.0
        self._screen = None
        self._zoom = float(store.config.get("shop_zoom") or 1.0)
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.timeout.connect(self._look_now)
        self.trouble = QWidget()
        column = QVBoxLayout(self.trouble)
        column.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.setSpacing(12)
        self.trouble_text = label("", "muted", wrap=True)
        self.trouble_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.trouble_text.setFixedWidth(420)
        column.addWidget(self.trouble_text)
        column.addWidget(button(tr("store_try_again"), icon_name="refresh", on_click=self.reload), 0, Qt.AlignmentFlag.AlignHCenter)
        self.addWidget(self.trouble)
        store.web.used_by(self.close_pages)

    # ── the pages ──
    @property
    def view(self):
        return self.views[-1] if self.views else None

    @property
    def url(self) -> QUrl:
        return self.view.url() if self.view is not None else QUrl()

    def open(self, address: str = "") -> None:
        """Go to an address, or to the front page if nothing is open yet."""
        if not self.views:
            self._add()
            address = address or self.store.shop_home
        if address:
            while len(self.views) > 1:
                self._close(self.view)
            self.view.setUrl(QUrl(address))
        self.setCurrentWidget(self.view)

    def _add(self):
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView
        place = self

        class Page(QWebEnginePage):
            def acceptNavigationRequest(self, url, _kind, main):  # noqa: N802 – Qt
                return place.may_go(url, main, self)

            def createWindow(self, _kind):                 # noqa: N802 – Qt
                return place._add().page()

            def javaScriptConsoleMessage(self, *_args):    # noqa: N802 – Qt
                pass                                       # a store's own chatter is not for Playrax's log

        view = QWebEngineView(self)
        page = Page(self.store.web.profile(), view)
        quiet_page(page, theme.current().c("base"))
        view.setPage(page)
        view.setZoomFactor(self._zoom)
        view.urlChanged.connect(lambda _url: self.moved.emit())
        view.titleChanged.connect(lambda _title: self.moved.emit())
        view.loadProgress.connect(lambda part, v=view: self._progress(v, part / 100))
        page.loadingChanged.connect(lambda info, v=view: self._loading(v, info))
        page.renderProcessTerminated.connect(lambda *_: self._fail(tr("shop_crashed", store=self.store.store_name)))
        page.windowCloseRequested.connect(lambda v=view: self._close(v))
        page.fullScreenRequested.connect(lambda asked, v=view: self._full(v, asked))
        self.views.append(view)
        self.addWidget(view)
        self.setCurrentWidget(view)
        self.moved.emit()
        return view

    def _close(self, view) -> None:
        """Something the shop opened is done with. The shop itself stays."""
        if view not in self.views or len(self.views) == 1:
            return
        self.views.remove(view)
        self.removeWidget(view)
        self._drop(view)
        self.setCurrentWidget(self.view)
        self.part = 0.0
        self.moved.emit()

    @staticmethod
    def _drop(view) -> None:
        try:
            view.stop()
            page = view.page()
            view.setPage(None)
            page.deleteLater()
            view.setParent(None)
            view.deleteLater()
        except RuntimeError:
            pass

    def close_pages(self) -> None:
        self._again.stop()
        if self._screen is not None:
            self._screen.close()
        views, self.views = self.views, []
        for view in reversed(views):
            self.removeWidget(view)
            self._drop(view)
        self.part = 0.0
        self.moved.emit()

    # ── where it goes ──
    def may_go(self, url: QUrl, main: bool, page) -> bool:
        address = url.toString()
        if url.scheme() not in PAGES:
            # Meant for the store's own launcher, or for a mail program.
            self.only_a_file(page)
            QTimer.singleShot(0, lambda: self._app_link(address))
            return False
        self.look_at(address, main)
        return True

    def _app_link(self, address: str) -> None:
        if not self.store.app_link(address):
            self.said.emit(tr("shop_no_launcher", store=self.store.store_name), None)

    def only_a_file(self, page) -> None:
        """What was opened for a download, or for a program, never shows anything. It goes away again."""
        view = self.view
        if view is not None and len(self.views) > 1 and view.page() is page and view.url().toString() in ("", "about:blank"):
            QTimer.singleShot(0, lambda: self._close(view))

    def look_at(self, address: str, main: bool = True) -> None:
        """Something may be bought there; and once it is left again, that may have happened."""
        pattern = self.store.shop_bought
        if pattern is not None and re.search(pattern, address):
            self.bought = True
        elif main:
            self.look_again()

    def look_again(self) -> None:
        """Ask the store for the library, if there is a reason to, and not over and over."""
        if self.bought and not self._again.isActive():
            self.bought = False
            self._again.start(int(1000 * max(0.0, self._looked + PATIENCE - time.monotonic())))

    def _look_now(self) -> None:
        self._looked = time.monotonic()
        self.store.refresh(quiet=True)

    def _progress(self, view, part: float) -> None:
        if view is self.view:
            self.part = part
            self.moved.emit()

    def _loading(self, view, info) -> None:
        kind = type(info)
        if info.status() == kind.LoadStatus.LoadStartedStatus:
            if view is self.view:
                self.setCurrentWidget(view)
        elif info.status() == kind.LoadStatus.LoadFailedStatus and view is self.view and info.errorCode() != CALLED_OFF \
                and info.errorDomain() not in (kind.ErrorDomain.NoErrorDomain, kind.ErrorDomain.HttpStatusCodeDomain):
            log.info("%s: %s", self.store.store_name, info.errorString())
            self._fail(tr("shop_unreachable", store=self.store.store_name, host=info.url().host() or self.store.store_name))
        self.moved.emit()

    def _fail(self, text: str) -> None:
        self.trouble_text.setText(text)
        self.setCurrentWidget(self.trouble)
        self.part = 0.0
        self.moved.emit()

    # ── what the buttons do ──
    @property
    def can_go_back(self) -> bool:
        return self.view is not None and (len(self.views) > 1 or self.view.history().canGoBack())

    @property
    def can_go_on(self) -> bool:
        return self.view is not None and self.view.history().canGoForward()

    @property
    def loading(self) -> bool:
        return self.view is not None and self.view.page().isLoading()

    def back(self) -> None:
        if self.view is None:
            return
        if self.view.history().canGoBack():
            self.view.back()
            self.setCurrentWidget(self.view)
        else:
            self._close(self.view)

    def forward(self) -> None:
        if self.can_go_on:
            self.view.forward()

    def reload(self) -> None:
        if self.view is None:
            self.open()
        elif self.loading:
            self.view.stop()
        elif self.view.url().isEmpty():
            self.view.setUrl(QUrl(self.store.shop_home))
        else:
            self.view.reload()
            self.setCurrentWidget(self.view)

    def zoom(self, by: int) -> None:
        self._zoom = 1.0 if by == 0 else min(3.0, max(0.5, round(self._zoom + by * 0.1, 1)))
        for view in self.views:
            view.setZoomFactor(self._zoom)
        self.store.config.set("shop_zoom", self._zoom)

    def rest(self, resting: bool) -> None:
        """A shop nobody is looking at does nothing, unless it is in the middle of something."""
        for view in self.views:
            page = view.page()
            state = page.LifecycleState
            try:
                if not resting:
                    page.setLifecycleState(state.Active)
                elif page.recommendedState() != state.Active:
                    page.setLifecycleState(state.Frozen)
            except RuntimeError:
                pass

    def _full(self, view, asked) -> None:
        asked.accept()
        if asked.toggleOn() and self._screen is None:
            self._screen = Screen(view, self)
        elif not asked.toggleOn() and self._screen is not None:
            self._screen.close()

    def screen_closed(self) -> None:
        self._screen = None


class Screen(QWidget):
    """A trailer over the whole screen. The page moves here, and goes back when it is over."""

    def __init__(self, view, place):
        from PySide6.QtWebEngineWidgets import QWebEngineView
        super().__init__(None)
        self.home, self.place = view, place
        self.setWindowTitle(place.store.store_name)
        self.view = QWebEngineView(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.view)
        page = view.page()
        self.view.setPage(page)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, lambda: page.triggerAction(page.WebAction.ExitFullScreen))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setScreen(place.screen())
        self.showFullScreen()

    def closeEvent(self, event) -> None:                   # noqa: N802 – Qt
        page = self.view.page()
        if self.home in self.place.views:
            self.home.setPage(page)
        self.place.screen_closed()
        super().closeEvent(event)


# ── the window ───────────────────────────────────────────────────────────────
class ShopWindow(QMainWindow):
    def __init__(self, shops):
        super().__init__(None)
        self.shops = shops
        self.places: dict[str, Place] = {}
        self.current = ""
        self._owned = None
        self._said = None
        self.setMinimumSize(720, 480)
        size = shops.config.get("size") or []
        self.resize(*(size if len(size) == 2 else (1280, 860)))
        window = shops.api.window
        if window is not None:
            self.setWindowIcon(window.windowIcon())
        middle = QWidget()
        self.setCentralWidget(middle)
        column = QVBoxLayout(middle)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        top = QWidget()
        rows = QVBoxLayout(top)
        rows.setContentsMargins(14, 6, 14, 8)
        rows.setSpacing(6)
        self.tabs = Tabs()
        self.tabs.chosen.connect(lambda key: self.show_store(key))
        rows.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.back_btn = IconButton("chevron_left", tr("shop_back"), 32)
        self.on_btn = IconButton("chevron_right", tr("shop_forward"), 32)
        self.again_btn = IconButton("refresh", tr("shop_reload"), 32)
        self.home_btn = IconButton("home", tr("shop_home"), 32)
        for one, what in ((self.back_btn, "back"), (self.on_btn, "forward"), (self.again_btn, "reload")):
            one.clicked.connect(lambda _=False, w=what: self.place and getattr(self.place, w)())
            row.addWidget(one)
        self.home_btn.clicked.connect(lambda: self.place and self.place.open(self.place.store.shop_home))
        row.addWidget(self.home_btn)
        row.addSpacing(6)
        self.address = Address()
        self.address.entered.connect(self._entered)
        row.addWidget(self.address, 1)
        row.addSpacing(6)
        self.owned_btn = button(tr("shop_owned"), icon_name="check", on_click=self._show_owned)
        row.addWidget(self.owned_btn)
        self.sign_btn = button(tr("store_signin"), "primary", on_click=self._sign_in)
        row.addWidget(self.sign_btn)
        self.out_btn = IconButton("external", tr("shop_elsewhere"), 32)
        self.out_btn.clicked.connect(self._elsewhere)
        row.addWidget(self.out_btn)
        rows.addLayout(row)
        column.addWidget(top)
        self.line = Line()
        column.addWidget(self.line)
        self.stack = QStackedWidget()
        column.addWidget(self.stack, 1)

        self.foot = QWidget()
        row = QHBoxLayout(self.foot)
        row.setContentsMargins(16, 6, 10, 6)
        row.setSpacing(10)
        self.foot_text = ElidedLabel("", role="muted", size=9)
        row.addWidget(self.foot_text, 1)
        self.foot_btn = button("", on_click=self._foot_pressed)
        row.addWidget(self.foot_btn)
        close = IconButton("close", tr("dlg_close"), 26, 12)
        close.clicked.connect(self.foot.hide)
        row.addWidget(close)
        self.foot.hide()
        column.addWidget(self.foot)

        for keys, what in (("Alt+Left", lambda: self.place.back()), ("Alt+Right", lambda: self.place.forward()), ("F5", lambda: self.place.reload()),
                           ("Ctrl+R", lambda: self.place.reload()), ("Ctrl+L", self.address.setFocus), ("Ctrl+W", self.close), ("Ctrl+Tab", self._next),
                           ("Ctrl++", lambda: self.place.zoom(1)), ("Ctrl+=", lambda: self.place.zoom(1)), ("Ctrl+-", lambda: self.place.zoom(-1)),
                           ("Ctrl+0", lambda: self.place.zoom(0))):
            QShortcut(QKeySequence(keys), self, lambda w=what: w() if self.place is not None else None)
        self._gone = QTimer(self)                          # closed for a while: nobody is coming back to these pages
        self._gone.setSingleShot(True)
        self._gone.setInterval(KEPT)
        self._gone.timeout.connect(self.let_go)
        self.stores_changed()

    @property
    def place(self) -> Place | None:
        return self.places.get(self.current)

    # ── the stores ──
    def stores_changed(self) -> None:
        there = self.shops.stores
        for key in [k for k in self.places if k not in there]:
            place = self.places.pop(key)
            place.close_pages()
            self.stack.removeWidget(place)
            place.deleteLater()
        self.tabs.set_names([(key, store.store_name) for key, store in there.items()])
        if self.current not in there:
            self.current = ""
        self.refresh()

    def show_store(self, key: str, address: str = "") -> None:
        store = self.shops.stores.get(key)
        if store is None:
            return
        before = self.place
        if before is not None and key != self.current:
            before.look_again()
            before.rest(True)
        place = self.places.get(key)
        if place is None:
            place = self.places[key] = Place(store)
            place.moved.connect(self.refresh)
            place.said.connect(self.say)
            self.stack.addWidget(place)
        self.current = key
        self.shops.config.set("last", key)
        self.tabs.set_current(key)
        self.stack.setCurrentWidget(place)
        place.rest(False)
        place.open(address)
        self.refresh()

    def _next(self) -> None:
        keys = list(self.shops.stores)
        if self.current in keys:
            self.show_store(keys[(keys.index(self.current) + 1) % len(keys)])

    # ── what is around the page ──
    def refresh(self) -> None:
        place = self.place
        if place is None:
            return
        store = place.store
        title = place.view.title() if place.view is not None else ""
        self.setWindowTitle(f"{title or store.store_name} – Playrax")
        self.address.set_url(place.url)
        self.address.setPlaceholderText(tr("shop_search", store=store.store_name) if store.shop_search else "")
        self.back_btn.setEnabled(place.can_go_back)
        self.on_btn.setEnabled(place.can_go_on)
        loading = place.loading
        self.again_btn.set_icon_name("close" if loading else "refresh")
        self.again_btn.setToolTip(tr("shop_stop" if loading else "shop_reload"))
        self.line.set_part(place.part if loading else 0.0)
        self._owned = store.shop_game(place.url.toString()) if place.view is not None else None
        self.owned_btn.setVisible(self._owned is not None)
        self.sign_btn.setVisible(store.needs_account and not store.account)
        self.sign_btn.setToolTip(tr("shop_sign_in_hint" if store.shop_signs_in else "shop_sign_in_library_hint", store=store.store_name))

    def _entered(self, text: str) -> None:
        place = self.place
        address = wanted(text, place.store.shop_search) if place is not None else ""
        if address:
            place.view.setFocus()
            place.open(address)

    def _show_owned(self) -> None:
        if self._owned is not None and self.place is not None:
            self.place.store.show_in_library(self._owned.id)

    def _sign_in(self) -> None:
        place = self.place
        if place is not None and place.store.sign_in_from(self):
            if place.store.shop_signs_in:
                place.reload()                             # it is the same session, and the page can say so now
            self.refresh()

    def _elsewhere(self) -> None:
        place = self.place
        if place is None:
            return
        address = place.url.toString() or place.store.shop_home
        also = place.store.shop_also(address)
        if not also:
            self.shops.api.ui.open_url(address)
            return
        menu = make_menu(self.out_btn)
        for text, what in [(tr("shop_elsewhere"), lambda: self.shops.api.ui.open_url(address)), *also]:
            menu.addAction(text).triggered.connect(lambda _=False, w=what: w())
        popup_below(menu, self.out_btn)
        menu.deleteLater()

    def say(self, text: str, action=None) -> None:
        """A sentence under the page. ``action`` is ``(what the button says, what it does)``."""
        self._said = action
        self.foot_text.setText(text)
        self.foot_btn.setVisible(action is not None)
        if action is not None:
            self.foot_btn.setText(action[0])
        self.foot.setVisible(bool(text))

    def _foot_pressed(self) -> None:
        if self._said is not None:
            self._said[1]()

    # ── coming and going ──
    def changeEvent(self, event) -> None:                  # noqa: N802 – Qt
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.place is not None:
            if self.isActiveWindow():
                self.place.look_at(self.place.url.toString(), main=False)
            else:
                self.place.look_again()                    # off to Playrax, perhaps to see what was bought

    def showEvent(self, event) -> None:                    # noqa: N802 – Qt
        super().showEvent(event)
        self._gone.stop()
        if self.place is not None:
            self.place.rest(False)

    def closeEvent(self, event) -> None:                   # noqa: N802 – Qt
        if not self.isMaximized() and not self.isFullScreen():
            self.shops.config.set("size", [self.width(), self.height()])
        super().closeEvent(event)
        for place in self.places.values():
            place.look_again()
            QTimer.singleShot(0, lambda p=place: p.rest(True))
        self._gone.start()

    def let_go(self) -> None:
        for place in self.places.values():
            place.close_pages()


# ── the part of the extension that is always there ───────────────────────────
_running = None


def shops():
    """The shops that are there, or ``None`` before anything has been started."""
    return _running


class Shops(Extension):
    """The button beside the library's search, and the window behind it. The stores put themselves in."""

    def activate(self) -> None:
        global _running
        self.stores: dict = {}
        self.window: ShopWindow | None = None
        self._button = None
        self._downloads: list = []
        self.on("extension_unloaded", self.remove)
        self.on("game_started", lambda _game: self._make_room())
        self.on("app_quit", self.close)
        _running = self

    def deactivate(self) -> None:
        global _running
        if _running is self:
            _running = None
        self.close()

    def close(self) -> None:
        """Put the window and every session away. The stores stay, and it can all be opened again."""
        window, self.window = self.window, None
        if window is not None:
            window.let_go()
            window.close()
            window.deleteLater()
        for store in self.stores.values():
            store.web.close()

    def add(self, store) -> None:
        if store.shop_home:
            self.stores[store.id] = store
            self.stores = dict(sorted(self.stores.items(), key=lambda one: one[1].store_name.lower()))
            self._changed()

    def remove(self, ext_id: str) -> None:
        store = self.stores.pop(ext_id, None)
        if store is not None:
            self._changed()
            store.web.close()

    def _changed(self) -> None:
        if self.stores and self._button is None:
            self._button = self.api.ui.toolbar_button("cart" if "cart" in icon_names() else "bag", tr("shop_title"), self.open, id="shop")
        if self.window is not None:
            self.window.stores_changed()

    def open(self, key: str = "", address: str = "") -> None:
        """Show a store: the one asked for, or the one that was open last."""
        if key not in self.stores:
            last = self.config.get("last")
            key = last if last in self.stores else next(iter(self.stores), "")
        store = self.stores.get(key)
        if store is None:
            return
        if not web_available():                            # without Qt's browser there is still the person's own
            self.api.ui.open_url(address or store.shop_home)
            return
        if self.window is None:
            self.window = ShopWindow(self)
        window = self.window
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
        window.show()
        window.raise_()
        window.activateWindow()
        window.show_store(key, address)

    def signed_out(self, store) -> None:
        """Its pages went with the session. Whoever is looking at it gets the shop as anybody sees it."""
        window = self.window
        if window is not None and window.isVisible() and window.current == store.id:
            window.show_store(store.id)

    def _make_room(self) -> None:
        """A game has begun. Pages of a window that is closed only take memory from it."""
        if self.window is not None and not self.window.isVisible():
            self.window.let_go()

    def arrived(self, store, games: list) -> None:
        """There are games in the library that were not there before."""
        window = self.window
        if window is None or not window.isVisible() or not games:
            return
        text = tr("shop_arrived", name=games[0].title) if len(games) == 1 else tr("shop_arrived_several", count=len(games))
        window.say(text, (tr("shop_show"), lambda: store.show_in_library(games[0].id)))
        window.refresh()

    # ── what is downloaded from a page ──
    def download(self, wanted) -> None:
        """A file a page offers goes where files go that are downloaded."""
        page, window = wanted.page(), self.window
        if window is not None and window.place is not None:
            window.place.only_a_file(page)
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation) or str(Path.home())
        wanted.setDownloadDirectory(folder)
        wanted.accept()
        self._downloads.append(wanted)
        name, state = wanted.downloadFileName(), type(wanted).DownloadState
        last = [0.0]

        def say(text: str, action=None) -> None:
            if self.window is not None:
                self.window.say(text, action)

        def going() -> None:
            if time.monotonic() - last[0] < 0.4 or wanted.isFinished():
                return
            last[0] = time.monotonic()
            total = wanted.totalBytes()
            say(tr("shop_downloading", name=name, part=f"{100 * wanted.receivedBytes() // total} %" if total > 0 else "…"), (tr("dlg_cancel"), wanted.cancel))

        def over() -> None:
            if not wanted.isFinished() or wanted not in self._downloads:
                return
            self._downloads.remove(wanted)
            if wanted.state() == state.DownloadCompleted:
                say(tr("shop_downloaded", name=name), (tr("gameext_open_folder"), lambda: self.api.ui.open_path(folder)))
            else:
                say("" if wanted.state() == state.DownloadCancelled else tr("shop_download_failed", name=name))

        wanted.receivedBytesChanged.connect(going)
        wanted.isFinishedChanged.connect(over)
        going()


__all__ = ["Address", "Place", "ShopWindow", "Shops", "Tabs", "shops", "shown", "wanted"]
