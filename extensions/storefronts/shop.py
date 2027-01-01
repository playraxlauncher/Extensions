"""The stores' own shops, as parts of Playrax's store: one for each, signed in where its library is.

What is shown is the store's own website. Playrax reads nothing out of a page:
it looks at the address, to know a game somebody has already, and at which
requests a page makes, to know when something was bought. What it does to a
page is only what a store's ``shop_script`` says, and that is to keep it from
asking for a launcher nobody needs here.

A page is in Playrax's window like everything else in its store, or in
console mode's, where a controller moves a pointer over it. It says itself
how it would like to be used there: :meth:`ShopPage.for_console` and what
follows it.
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from urllib.parse import quote_plus

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QKeySequence, QPainter, QShortcut, QWheelEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QStackedWidget, QVBoxLayout, QWidget

from playrax.api import Extension, theme, tr
from playrax.api.ui import ElidedLabel, IconButton, Spinner, Veil, button, icon, label, make_menu, popup_below

from .guide import Guide, NotSignedIn
from .signin import web_available
from .web import quiet_page

log = logging.getLogger("playrax.ext.storefronts")

#: What a page may be loaded from. Anything else is for a program, and handed to the store.
PAGES = {"http", "https", "about", "data", "blob", "chrome-error"}
#: Between two looks at a library because something may have been bought.
PATIENCE = 30.0
#: When the library is asked for again: after leaving a shop, and on coming back to Playrax, if the last time was this long ago in seconds.
WAS_THERE, COMES_BACK = 60, 600
#: How long the pages are kept after somebody has left the shop.
KEPT = 5 * 60 * 1000
#: How long the website is given to take somebody's sign-in, in milliseconds, and how soon it may be told again, in seconds.
PASS_TAKES, PASS_AGAIN = 11_000, 90.0
#: How long a website has, once it is there, to renew a sign-in that has run out, in milliseconds.
RENEWS = 3000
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


def script(source: str, *, inside: bool):
    """Something to run in every page before the page's own scripts do."""
    from PySide6.QtWebEngineCore import QWebEngineScript
    made = QWebEngineScript()
    made.setName("playrax")
    made.setSourceCode(source)
    made.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    made.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld if inside else QWebEngineScript.ScriptWorldId.ApplicationWorld)
    made.setRunsOnSubFrames(False)
    return made


# ── small parts ──────────────────────────────────────────────────────────────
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


class _ItsKeys(QObject):
    """Escape closes something on a page, very often. While somebody is in one it is not for the window round it.

    And a notch of the wheel goes as far as in a browser. Qt has it go sixty
    pixels, which is half of that.
    """

    FURTHER = 1.9
    _mine = False

    def eventFilter(self, watched, event) -> bool:         # noqa: N802 – Qt
        if event.type() == QEvent.Type.Wheel and not self._mine and event.phase() == Qt.ScrollPhase.NoScrollPhase and not event.modifiers():
            turned = event.angleDelta()
            further = QWheelEvent(event.position(), event.globalPosition(), QPoint(), QPoint(round(turned.x() * self.FURTHER), round(turned.y() * self.FURTHER)),
                                  event.buttons(), event.modifiers(), event.phase(), event.inverted())
            self._mine = True
            try:
                QApplication.sendEvent(watched, further)
            finally:
                self._mine = False
            return True
        if event.type() == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Escape:
            event.accept()
            return True
        return False


# ── one store ────────────────────────────────────────────────────────────────
class Place(QStackedWidget):
    """One store's pages: the shop, and on top of it whatever that opens – a payment, a "sign in with"."""

    moved = Signal()                                       # the address, or whether something is loading
    asked = Signal(str)                                    # the website wants somebody to sign in, and where they were going
    said = Signal(str, object)                             # a sentence, and what can be done about it

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.views: list = []
        self.part = 0.0
        self.bought = False
        self._looked = 0.0
        self._screen = None
        self._game = ""                                    # the last page about a game that somebody was on
        self._zoom = float(store.config.get("shop_zoom") or 1.0)
        self._keys = _ItsKeys(self)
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
        # While the website is told who somebody is. What it is told with is in the address, which is not for anybody's eyes.
        self.waiting = QWidget()
        column = QVBoxLayout(self.waiting)
        column.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.setSpacing(12)
        column.addWidget(Spinner(22), 0, Qt.AlignmentFlag.AlignHCenter)
        column.addWidget(label(tr("shop_signing_in", store=store.store_name), "muted"), 0, Qt.AlignmentFlag.AlignHCenter)
        self.addWidget(self.waiting)
        self.bound_for = ""                                # the page that comes after that
        self._been = ""                                    # the last page that was there, and not one that asks to sign in
        self._told = 0                                     # 1 once the browser was sent there, 2 once it has gone
        self._passed = -PASS_AGAIN
        self._sure = False                                 # it was looked whether the website still knows who that is, since the shop was opened
        self._patience = QTimer(self)
        self._patience.setSingleShot(True)
        self._patience.setInterval(PASS_TAKES)
        self._patience.timeout.connect(self._arrived)
        gone = store.web.used_by(self.close_pages)
        self.destroyed.connect(lambda *_: gone())

    # ── the pages ──
    @property
    def view(self):
        return self.views[-1] if self.views else None

    @property
    def url(self) -> QUrl:
        if self.bound_for:
            return QUrl(self.bound_for)
        return self.view.url() if self.view is not None else QUrl()

    def open(self, address: str = "") -> None:
        """Go to an address, or to the front page if nothing is open yet."""
        if not self.views:
            self._add()
            address = address or self.store.shop_home
        if address:
            while len(self.views) > 1:
                self._close(self.view)
            if self.store.can_pass and self.store.account:
                self.bound_for = address                   # nothing is shown until it is known who is looking
                self.setCurrentWidget(self.waiting)
                self.store.web.when_known(lambda: self._go(address))
                return
            self.view.setUrl(QUrl(address))
        self.setCurrentWidget(self.waiting if self.bound_for else self.view)

    # ── one sign-in for the library and the website ──
    def _go(self, address: str) -> None:
        if self.bound_for != address or self.view is None:
            return                                         # somebody has gone somewhere else meanwhile
        if self.store.web.signed_in or not self.may_pass:
            self.bound_for = ""
            self.view.setUrl(QUrl(address))
            self.setCurrentWidget(self.view)
            self.moved.emit()
        else:
            self.sign_in_to(address)

    @property
    def may_pass(self) -> bool:
        """Whether the website can be told who has signed in to the library. Not over and over, when it does not listen."""
        return self.store.can_pass and bool(self.store.account) and time.monotonic() - self._passed > PASS_AGAIN

    def _still_known(self) -> None:
        """The website is there. It renews a sign-in of yesterday's by itself, and where it has not, the library does it."""
        store = self.store
        if self._sure or not store.web_lives or self.bound_for or self.view is None or not self.isVisible() or not store.web.signed_in:
            return
        self._sure = True
        if not store.web.has(store.web_lives) and self.may_pass:
            self.sign_in_to(self._been or store.shop_home)

    def sign_in_to(self, address: str) -> None:
        """Have the website signed in with the library's account, and go on to a page of it."""
        if self.view is None:
            self._add()
        while len(self.views) > 1:
            self._close(self.view)
        self._passed, self._told = time.monotonic(), 0
        self.bound_for = address
        self.setCurrentWidget(self.waiting)
        self._patience.start()
        self.moved.emit()

        def go(there: str) -> None:
            if self.bound_for == address and self.view is not None:
                if there:
                    self._told = 1
                    self.view.setUrl(QUrl(there))
                else:
                    self._arrived()

        def failed(exc) -> None:
            self.store.log.warning("the website could not be signed in: %s", exc)
            go("")
        self.store.api.jobs.run_async(self.store.web_pass, address, on_done=go, on_error=failed, until=self)

    def _arrived(self) -> None:
        """The website knows, or is not going to."""
        address, self.bound_for = self.bound_for, ""
        self._patience.stop()
        if not address or self.view is None:
            return
        here = self.view.url()
        if self._told < 2 or here.isEmpty() or self.store.is_pass(here.toString()):      # it stands where it was told, and that is no page to look at
            self.view.setUrl(QUrl(address))
            self.said.emit(tr("shop_pass_refused", store=self.store.store_name), (tr("store_signin"), self.store.sign_in))
        self.setCurrentWidget(self.view)
        self.moved.emit()

    def _wants_sign_in(self, address: str, page) -> bool:
        """The website asks somebody to sign in, which the library's sign-in does for it. ``True`` when it is not to ask."""
        store = self.store
        if not store.web_asks or not store.can_pass or self.bound_for or not re.search(store.web_asks, address):
            return False
        there = store.after_sign_in(address) or self._been or store.shop_home
        if store.account and not self.may_pass:
            return False                                   # it has just been told, and did not take it: then on its own page
        self.only_a_file(page)
        QTimer.singleShot(0, self, lambda: self.sign_in_to(there) if store.account else self.asked.emit(there))
        return True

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
        if self.store.shop_script:
            page.scripts().insert(script(self.store.shop_script, inside=self.store.script_inside))
        view.setPage(page)
        view.setZoomFactor(self._zoom * self.larger)
        view.urlChanged.connect(lambda url, v=view: self._now_at(v, url))
        view.titleChanged.connect(lambda _title: self.moved.emit())
        veil = Veil(view)                                   # until there is most of a page to look at
        veil.wait()
        view.loadProgress.connect(lambda part, v=view: (self._progress(v, part / 100), part >= 70 and veil.over()))
        view.loadFinished.connect(lambda _ok: veil.over())
        page.loadingChanged.connect(lambda info, v=view: self._loading(v, info))
        page.renderProcessTerminated.connect(lambda *_: self._fail(tr("shop_crashed", store=self.store.store_name)))
        page.windowCloseRequested.connect(lambda v=view: self._close(v))
        page.fullScreenRequested.connect(lambda asked, v=view: self._full(v, asked))
        self.views.append(view)
        self.addWidget(view)
        self.setCurrentWidget(view)
        self._listen(view)
        self.moved.emit()
        return view

    def _listen(self, view) -> None:
        """What takes the keys and the wheel is a widget inside, which is only made with the first page, and again after a crash."""
        inside = view.focusProxy()
        if inside is not None:
            inside.installEventFilter(self._keys)          # a second time changes nothing

    def _now_at(self, view, url: QUrl) -> None:
        address = url.toString()
        if view is self.view and address.startswith("http") and not self.store.is_pass(address) and not (self.store.web_asks and re.search(self.store.web_asks, address)):
            if self.store.is_game_page(address):
                self._game = address
            self._been = address                           # at once: somebody may ask to sign in before a page is all there
        # Not the address it goes back to because it was not let on to another one: only what comes after it has been told.
        if self.bound_for and self._told == 2 and view is self.view and url.scheme() in ("http", "https") and not self.store.is_pass(url.toString()):
            self._arrived()
        self.moved.emit()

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
        self._patience.stop()
        self.bound_for = ""
        self._sure = False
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
        if url.scheme() == "playrax":                      # from a store's ``shop_script``
            QTimer.singleShot(0, self, lambda: self._page_says(url.path()))
            return False
        if main and self.store.shop_client and re.search(self.store.shop_client, address):
            self.only_a_file(page)
            QTimer.singleShot(0, self, lambda: self.said.emit(tr("shop_no_client", store=self.store.store_name), None))
            return False
        if url.scheme() not in PAGES:
            # Meant for the store's own launcher, or for a mail program.
            self.only_a_file(page)
            QTimer.singleShot(0, lambda: self._app_link(address))
            return False
        if main and self._wants_sign_in(address, page):
            return False
        self.look_at(address, main)
        return True

    def _page_says(self, what: str) -> None:
        """A page says that something was bought. Any page could: all that follows is a look at the library, and the way back to the game."""
        if what != "bought" or time.monotonic() - self._thanked < 5:
            return
        self._thanked = time.monotonic()
        self.bought = False
        here = self.view.url().toString() if self.view is not None else ""
        self.store.game_claimed(self._game)
        if not self.store.is_game_page(here):
            self.open(self._game or self.store.shop_home)

    _thanked = -100.0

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
        self._listen(view)
        address = info.url().toString()
        if self.bound_for and view is self.view and self._told:
            if info.status() == kind.LoadStatus.LoadStartedStatus:
                self._told = 2
            elif info.status() == kind.LoadStatus.LoadSucceededStatus and self._told == 2 and not self.store.is_pass(address):
                self._arrived()
        if info.status() == kind.LoadStatus.LoadSucceededStatus and view is self.view and not self._sure:
            QTimer.singleShot(RENEWS, self, self._still_known)
        if info.status() == kind.LoadStatus.LoadStartedStatus:
            if view is self.view and not self.bound_for:
                self.setCurrentWidget(view)
        elif info.status() == kind.LoadStatus.LoadFailedStatus and view is self.view and info.errorCode() != CALLED_OFF \
                and info.errorDomain() not in (kind.ErrorDomain.NoErrorDomain, kind.ErrorDomain.HttpStatusCodeDomain):
            log.info("%s: %s", self.store.store_name, info.errorString())
            self._fail(tr("shop_unreachable", store=self.store.store_name, host=info.url().host() or self.store.store_name))
        self.moved.emit()

    def _fail(self, text: str) -> None:
        self.bound_for = ""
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
            view.setZoomFactor(self._zoom * self.larger)
        self.store.config.set("shop_zoom", self._zoom)

    #: How much larger everything is than at a desk: on a television it is read from across the room.
    larger = 1.0

    def set_larger(self, share: float) -> None:
        self.larger = share
        for view in self.views:
            view.setZoomFactor(self._zoom * share)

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


# ── a shop as a part of the store ────────────────────────────────────────────
class ShopPage(QWidget):
    """One store's shop: the line of a browser over it, and a sentence under it when there is something to say."""

    #: What Playrax's window leaves to it while it is there.
    KEYS = ("Alt+Left", "Alt+Right", "F5", "Ctrl+R", "Ctrl+L")

    def __init__(self, shops, store, parent=None):
        super().__init__(parent)
        self.shops, self.store = shops, store
        self.here = False                                  # on the screen
        self._owned = None
        self._said = None
        self._talking = False                              # something lies over the page that has to be answered first
        self._asking = None                                # and that is what does
        self._going = ""                                   # where somebody was on the way to when they were asked to sign in
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        self.top = QWidget()
        row = QHBoxLayout(self.top)
        row.setContentsMargins(14, 8, 16, 8)
        row.setSpacing(4)
        self.back_btn = IconButton("chevron_left", tr("shop_back"), 32)
        self.on_btn = IconButton("chevron_right", tr("shop_forward"), 32)
        self.again_btn = IconButton("refresh", tr("shop_reload"), 32)
        self.home_btn = IconButton("home", tr("shop_home"), 32)
        for one, what in ((self.back_btn, "back"), (self.on_btn, "forward"), (self.again_btn, "reload")):
            one.clicked.connect(lambda _=False, w=what: getattr(self.place, w)())
            row.addWidget(one)
        self.home_btn.clicked.connect(self.home)
        row.addWidget(self.home_btn)
        row.addSpacing(6)
        self.address = Address()
        self.address.setPlaceholderText(tr("shop_search", store=store.store_name) if store.shop_search else "")
        self.address.entered.connect(self.enter)
        row.addWidget(self.address, 1)
        self.how_btn = IconButton("info", tr("guide_title", store=store.store_name), 32)
        self.how_btn.clicked.connect(lambda _=False: self.explain())
        row.addWidget(self.how_btn)
        row.addSpacing(6)
        self.owned_btn = button(tr("shop_owned"), icon_name="check", on_click=self._show_owned)
        row.addWidget(self.owned_btn)
        self.sign_btn = button(tr("store_signin"), "primary", on_click=self._sign_in)
        row.addWidget(self.sign_btn)
        self.out_btn = IconButton("external", tr("shop_elsewhere"), 32)
        self.out_btn.clicked.connect(self._elsewhere)
        row.addWidget(self.out_btn)
        column.addWidget(self.top)
        self.line = Line()
        column.addWidget(self.line)
        self.place = Place(store)
        self.place.moved.connect(self.refresh)
        self.place.said.connect(self.say)
        self.place.asked.connect(self._asked)
        column.addWidget(self.place, 1)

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

        place = self.place
        for keys, what in (("Alt+Left", place.back), ("Alt+Right", place.forward), ("F5", place.reload), ("Ctrl+R", place.reload), ("Ctrl+L", self.address.setFocus),
                           ("Ctrl++", lambda: place.zoom(1)), ("Ctrl+=", lambda: place.zoom(1)), ("Ctrl+-", lambda: place.zoom(-1)), ("Ctrl+0", lambda: place.zoom(0))):
            QShortcut(QKeySequence(keys), self, what, context=Qt.ShortcutContext.WidgetWithChildrenShortcut if keys.startswith("Ctrl") and keys[5:] in "+=-0"
                      else Qt.ShortcutContext.WindowShortcut)
        self._gone = QTimer(self)                          # away for a while: nobody is coming back to these pages
        self._gone.setSingleShot(True)
        self._gone.setInterval(KEPT)
        self._gone.timeout.connect(place.close_pages)
        shops.pages.append(self)
        self.destroyed.connect(lambda *_, pages=shops.pages, me=id(self): pages.__setitem__(slice(None), [p for p in pages if id(p) != me]))
        self.refresh()

    # ── what Playrax's store asks of it ──
    def go(self, address: str) -> None:
        self.place.open(address)

    def came(self) -> None:
        self.here = True
        self._gone.stop()
        self.place.rest(False)
        self.place.open()
        self.place.look_at(self.place.url.toString(), main=False)
        self.refresh()
        QTimer.singleShot(self.GREETS, self, self._greet)

    #: How long after the shop is there something is said over it, in milliseconds.
    GREETS = 450
    #: How often a page that is still on its way is waited for before it is said that nobody is signed in to it.
    WAITS = 40

    def _greet(self) -> None:
        """How it goes together with the library, the first time; and every time that nobody is signed in."""
        store = self.store
        if store.web.signs and web_available():
            store.web.when_known(self._say_hello)
        else:
            self._say_hello()

    def _say_hello(self) -> None:
        if not self.here or self._talking or self.store._signing:
            return
        if not self.store.config.get("shop_explained"):
            self.explain()
        elif self.store.sign_in_missing:
            self._remind(self.WAITS)

    def _remind(self, waits: int) -> None:
        """Say that nobody is signed in, once the page is there: on its way it may sign somebody in again by itself."""
        if not self.here or self._talking or self.store._signing or not self.store.sign_in_missing:
            return
        if waits and self.place.loading:
            QTimer.singleShot(self.GREETS, self, lambda: self._remind(waits - 1))
            return
        self._ask(NotSignedIn(self.store, self.shops.api.window))

    def explain(self) -> None:
        self.store.config.set("shop_explained", True)
        self._ask(Guide(self.store, self.shops.api.window))

    def _ask(self, dialog) -> None:
        if self._talking:
            dialog.deleteLater()
            return
        self._talking, self._asking = True, dialog
        try:
            dialog.exec()
        finally:
            self._talking, self._asking = False, None
        wants = dialog.wants_sign_in
        dialog.deleteLater()
        if wants:
            QTimer.singleShot(0, self, self._sign_in)      # once that is off the screen

    def no_need_to_ask(self) -> None:
        """Somebody is signed in after all: what says that nobody is goes away again."""
        if isinstance(self._asking, NotSignedIn) and not self.store.sign_in_missing:
            self._asking.reject()

    def went(self) -> None:
        self.here = False
        self.store.look_if_old(WAS_THERE)
        self.place.look_again()                            # off to the library, perhaps to see what was bought
        QTimer.singleShot(0, self, lambda: None if self.here else self.place.rest(True))
        self._gone.start()

    def find(self) -> None:
        self.address.setFocus()

    def escape(self) -> bool:
        """Out of the address first, and only then out of the store."""
        if self.address.hasFocus():
            self.address.clearFocus()
            return True
        return False

    def close_pages(self) -> None:
        self.place.close_pages()

    # ── and what console mode does ──
    def for_console(self, larger: float) -> None:
        """There is no mouse, and no line to type in: what that has is in :meth:`choices`."""
        self.top.hide()
        self.place.set_larger(larger)

    def title(self) -> tuple[str, str]:
        """What to write over it, and whose page it is."""
        title = self.place.view.title() if self.place.view is not None else ""
        return title or self.store.store_name, shown(self.place.url).split("/")[0]

    def part(self) -> float:
        """How far the page has loaded, or 1."""
        return self.place.part if self.place.loading else 1.0

    def back(self) -> bool:
        """A page back. ``False`` when there is none."""
        if not self.place.can_go_back:
            return False
        self.place.back()
        return True

    def choices(self) -> list:
        """``[(words, icon, what it does)]``. One whose last part takes a text is asked for one first."""
        out = [(tr("shop_home"), "home", self.home), (tr("shop_reload"), "refresh", self.place.reload)]
        if self.store.shop_search:
            out.insert(0, (tr("shop_search_word"), "search", self.enter, tr("shop_search", store=self.store.store_name)))
        if self._owned is not None:
            out.insert(0, (tr("shop_owned"), "check", self._show_owned))
        if self.store.sign_in_missing:
            out.append((tr("store_signin"), "users", self._sign_in))
        out.append((tr("guide_title", store=self.store.store_name), "info", self.explain))
        return [*out, (tr("shop_larger"), "plus", lambda: self.place.zoom(1)), (tr("shop_smaller"), "search", lambda: self.place.zoom(-1))]

    # ── what is around the page ──
    def refresh(self) -> None:
        place, store = self.place, self.store
        self.address.set_url(place.url)
        self.back_btn.setEnabled(place.can_go_back)
        self.on_btn.setEnabled(place.can_go_on)
        loading = place.loading
        self.again_btn.set_icon_name("close" if loading else "refresh")
        self.again_btn.setToolTip(tr("shop_stop" if loading else "shop_reload"))
        self.line.set_part(place.part if loading else 0.0)
        self._owned = store.shop_game(place.url.toString()) if place.view is not None else None
        self.owned_btn.setVisible(self._owned is not None)
        self.sign_btn.setVisible(store.sign_in_missing)
        self.sign_btn.setToolTip(tr("shop_website_too" if store.account else "shop_sign_in_hint" if store.shop_signs_in else "shop_sign_in_library_hint", store=store.store_name))

    def home(self) -> None:
        self.place.open(self.store.shop_home)

    def enter(self, text: str) -> None:
        address = wanted(text, self.store.shop_search)
        if address:
            self.place.open(address)
            self.place.view.setFocus()

    def _show_owned(self) -> None:
        if self._owned is not None:
            self.store.show_in_library(self._owned.id)

    def _sign_in(self) -> None:
        self.store.sign_in_where_missing()                 # and every page of it hears of that: see ``signed_in``

    def _asked(self, going: str) -> None:
        """The website wants somebody to sign in who has not anywhere. Once is enough, for both."""
        self._going = going
        if not self.store.sign_in():
            self._going = ""

    def signed_in(self) -> None:
        """Somebody has signed in to the library."""
        going, self._going = self._going, ""
        if self.here and self.store.can_pass and not self.store.web.signed_in:
            self.place.sign_in_to(going or self.place.url.toString() or self.store.shop_home)
        elif self.here and going:
            self.place.open(going)
        elif self.here and not self.store.can_pass and (self.store.shop_signs_in or self.store.web.signed_in):
            self.place.reload()                            # it is the same session, and the page can say so now
        self.refresh()

    def _elsewhere(self) -> None:
        address = self.place.url.toString() or self.store.shop_home
        also = self.store.shop_also(address)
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


class NoBrowser(QWidget):
    """What there is of a shop where Qt has no browser: the way to it in somebody's own."""

    def __init__(self, shops, store, parent=None):
        super().__init__(parent)
        self._open = lambda address="": shops.api.ui.open_url(address or store.shop_home)
        column = QVBoxLayout(self)
        column.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.setSpacing(12)
        text = label(tr("shop_no_browser", store=store.store_name), "muted", wrap=True)
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        text.setFixedWidth(440)
        column.addWidget(text)
        column.addWidget(button(tr("shop_elsewhere"), "primary", icon_name="external", on_click=lambda: self._open()), 0, Qt.AlignmentFlag.AlignHCenter)

    def go(self, address: str) -> None:
        self._open(address)


# ── the part of the extension that is always there ───────────────────────────
_running = None


def shops():
    """The shops that are there, or ``None`` before anything has been started."""
    return _running


def _hosts(store) -> tuple:
    """The addresses that are this shop's own, so that a link to one of its games is shown in it."""
    from urllib.parse import urlsplit
    found = {(urlsplit(address).hostname or "").removeprefix("www.") for address in (store.shop_home, store.home)}
    return tuple(sorted(found - {""}))


class Shops(Extension):
    """What the shops have in common. Each store puts its own into Playrax's store."""

    def activate(self) -> None:
        global _running
        self.stores: dict = {}
        self.pages: list[ShopPage] = []
        self._downloads: list = []
        self.on("extension_unloaded", self.remove)
        self.on("game_started", lambda _game: self._make_room())
        self.on("app_quit", self.close)
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.connect(self._came_back)
        _running = self

    def deactivate(self) -> None:
        global _running
        if _running is self:
            _running = None
        app = QApplication.instance()
        if app is not None:
            app.applicationStateChanged.disconnect(self._came_back)
        self.close()

    def _came_back(self, state) -> None:
        """Somebody was elsewhere – in their own browser, perhaps, or on their phone – and may have bought something there."""
        if state == Qt.ApplicationState.ApplicationActive:
            for store in list(self.stores.values()):
                store.look_if_old(COMES_BACK)

    def website_changed(self, store) -> None:
        """Somebody has signed in to the website, or out of it."""
        for page in self.pages:
            if page.store is store:
                page.refresh()
                page.no_need_to_ask()

    def close(self) -> None:
        """Put every page and every session away. It can all be opened again."""
        for page in list(self.pages):
            page.close_pages()
        for store in self.stores.values():
            store.web.close()

    def add(self, store) -> None:
        if not store.shop_home:
            return
        self.stores[store.id] = store
        self.stores = dict(sorted(self.stores.items(), key=lambda one: one[1].store_name.lower()))
        there = web_available()
        store.api.ui.store_section(store.store_name, lambda parent: (ShopPage if there else NoBrowser)(self, store, parent), icon=store.icon, id="shop",
                                   catalogue=store.catalogue(), web=there, hosts=_hosts(store))

    def remove(self, ext_id: str) -> None:
        store = self.stores.pop(ext_id, None)
        if store is not None:
            for page in [p for p in self.pages if p.store is store]:
                page.close_pages()
            store.web.close()

    def open(self, key: str, address: str = "") -> None:
        """Go to a store's shop."""
        store = self.stores.get(key)
        if store is not None:
            store.api.ui.open_store("shop", address)

    def signed_out(self, store) -> None:
        """Its pages went with the session. Whoever is looking at it gets the shop as anybody sees it."""
        for page in self.pages:
            if page.store is store and page.here:
                page.place.open()
                page.refresh()

    def signed_in(self, store) -> None:
        for page in self.pages:
            if page.store is store:
                page.signed_in()

    def say(self, store, text: str, action=None) -> None:
        """A sentence under a store's page, for whoever is looking at it."""
        for page in self.pages:
            if page.store is store and page.here:
                page.say(text, action)

    def _make_room(self) -> None:
        """A game has begun. Pages nobody is looking at only take memory from it."""
        for page in self.pages:
            if not page.here:
                page.close_pages()

    def arrived(self, store, games: list) -> None:
        """There are games in the library that were not there before."""
        if not games:
            return
        text = tr("shop_arrived", name=games[0].title) if len(games) == 1 else tr("shop_arrived_several", count=len(games))
        for page in self.pages:
            if page.here and page.store is store:
                page.say(text, (tr("shop_show"), lambda: store.show_in_library(games[0].id)))
                page.refresh()

    # ── what is downloaded from a page ──
    def download(self, store, wanted) -> None:
        """A file a page offers goes where files go that are downloaded."""
        page = wanted.page()
        for one in self.pages:
            one.place.only_a_file(page)
        if store.shop_client and re.search(store.shop_client, wanted.url().toString()):
            wanted.cancel()
            self.say(store, tr("shop_no_client", store=store.store_name))
            return
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation) or str(Path.home())
        wanted.setDownloadDirectory(folder)
        wanted.accept()
        self._downloads.append(wanted)
        name, state = wanted.downloadFileName(), type(wanted).DownloadState
        last = [0.0]

        def say(text: str, action=None) -> None:
            for one in self.pages:
                if one.store is store:
                    one.say(text, action)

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


__all__ = ["Address", "NoBrowser", "Place", "ShopPage", "Shops", "shops", "shown", "wanted"]
