"""The page in Playrax that RecompLauncher's screens are shown on."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, QUrl
from PySide6.QtWidgets import QApplication, QLabel, QProgressBar, QStackedLayout, QVBoxLayout, QWidget

from playrax.api.ui import button, theme

#: Where each button of a controller goes in their own names for them.
PAD = {"south": "a", "east": "b", "west": "x", "north": "y", "l1": "lb", "r1": "rb", "l2": "lt", "r2": "rt",
       "l3": "ls", "r3": "rs", "view": "view", "menu": "menu", "up": "up", "down": "down", "left": "left", "right": "right"}


class Page(QWidget):
    def __init__(self, ext, parent=None):
        super().__init__(parent)
        self.ext = ext
        self.view = None
        self.site = None
        self._asked = False
        self._action = None
        self.stack = QStackedLayout(self)

        waiting = QWidget()
        box = QVBoxLayout(waiting)
        box.addStretch(1)
        self.words = QLabel()
        self.words.setWordWrap(True)
        self.words.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.words.setStyleSheet(f"color: {theme().text_muted};")
        self.bar = QProgressBar()
        self.bar.setMaximumWidth(360)
        self.bar.setTextVisible(False)
        self.again = button("", "primary")
        self.again.clicked.connect(lambda: self._action and self._action())
        box.addWidget(self.words)
        box.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignHCenter)
        box.addWidget(self.again, 0, Qt.AlignmentFlag.AlignHCenter)
        box.addStretch(1)
        self.stack.addWidget(waiting)
        self.say("")

    def showEvent(self, event):                              # noqa: N802 – Qt
        super().showEvent(event)
        if not self._asked:
            self._asked = True
            self.ext.open_screens()

    def say(self, text: str, button_text: str = "", action=None) -> None:
        self.words.setText(text)
        self.bar.setVisible(False)
        self.again.setText(button_text)
        self.again.setVisible(bool(button_text))
        self._action = action
        self.stack.setCurrentIndex(0)

    def progress(self, done: int, total: int) -> None:
        self.bar.setVisible(total > 0)
        if total > 0:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * done / total))

    def show_screens(self, site) -> None:
        if self.view is None:
            self.view = _view(self.ext, site)
            self.view.left = lambda: self.fullscreen(False)
            self.stack.addWidget(self.view)
            self.ext.api.ui.on_pad(self.view, self.pad)
        self.site = site
        self.view.setUrl(QUrl(site.address))
        self.stack.setCurrentWidget(self.view)

    def fullscreen(self, on: bool) -> bool:
        """Their Big Picture mode fills the screen: the view leaves Playrax's window for as long, and comes back to it."""
        view = self.view
        if view is None:
            return False
        if on and not view.isWindow():
            screen = self.window().screen()
            self.stack.removeWidget(view)
            view.setParent(None)
            view.setWindowTitle("RecompLauncher")
            view.setScreen(screen)
            view.setGeometry(screen.geometry())
            view.showFullScreen()
            view.activateWindow()
            view.setFocus()
        elif not on and view.isWindow():
            self.stack.addWidget(view)
            self.stack.setCurrentWidget(view)
            self.window().activateWindow()
            view.setFocus()
        return view.isWindow()

    def pad(self, button_name: str) -> None:
        if self.site is not None and self.view is not None and button_name in PAD:
            self.site.mail.post({"e": "pad", "p": {"b": PAD[button_name], "kind": "xbox"}})

    def script(self, code: str) -> None:
        if self.view is not None:
            self.view.page().runJavaScript(code)

    def zoom(self, factor: float) -> None:
        if self.view is not None:
            self.view.setZoomFactor(factor)


def _view(ext, site):
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView

    class Screens(QWebEnginePage):
        def acceptNavigationRequest(self, url, kind, main):  # noqa: N802 – Qt
            address = url.toString()
            if address.startswith((site.origin + "/", site.plugins_origin + "/", "about:")):
                return True
            if main and url.scheme() in ("http", "https"):
                ext.api.ui.open_link(address)
            return False                                     # a dropped file is not a place to go

    class View(QWebEngineView):
        """Their window takes files dropped on it: a ROM, a disc image. So does this."""

        #: Puts it back in the page, when it has the whole screen and is told to close.
        left = staticmethod(lambda: None)

        def __init__(self):
            super().__init__()
            self.setAcceptDrops(True)
            self.installEventFilter(self)
            self.loadFinished.connect(lambda _ok: self.focusProxy() and self.focusProxy().installEventFilter(self))

        def eventFilter(self, watched, event):               # noqa: N802 – Qt
            kind = event.type()
            if watched is self and kind == QEvent.Type.Close and self.isWindow():
                event.ignore()
                self.left()
                return True
            if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop) and event.mimeData().hasUrls():
                paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
                if paths:
                    at = event.position()
                    said = {"paths": paths, "position": {"x": at.x(), "y": at.y()}}
                    if kind != QEvent.Type.DragMove:
                        site.mail.post({"e": "tauri://drag-enter" if kind == QEvent.Type.DragEnter else "tauri://drag-drop", "p": said})
                    event.acceptProposedAction()
                    return True
            if kind == QEvent.Type.DragLeave:
                site.mail.post({"e": "tauri://drag-leave", "p": None})
            return super().eventFilter(watched, event)

    app = QApplication.instance()
    profile = getattr(ext, "profile", None)
    if profile is None:
        profile = ext.profile = QWebEngineProfile("playrax-recomp", app)
        profile.setPersistentStoragePath(str(ext.api.storage.path("web", "x").parent))
        profile.setCachePath(str(ext.api.storage.cache_dir / "web"))
    view = View()
    page = Screens(profile, view)
    for wanted in (QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard,):
        page.settings().setAttribute(wanted, True)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
    page.setBackgroundColor(Qt.GlobalColor.black)
    view.setPage(page)
    view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    return view
