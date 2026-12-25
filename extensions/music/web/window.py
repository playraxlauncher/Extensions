"""The page of a service, to be seen: for signing in, and for whatever only the page itself has."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

from playrax.api import tr
from playrax.api.ui import PlayraxDialog, button, label


class Window(PlayraxDialog):
    """``page`` goes on without it: closing this only means that nobody looks any more."""

    INSIDE = True                                 # over Playrax's own window, and not another one
    LIVE = True                                   # in console mode it is shown as it is, with a pointer

    def __init__(self, page, title: str, gone, *, view: QWebEngineView | None = None, note: str = ""):
        super().__init__(title or tr("music_sign_in"), QApplication.activeWindow() if title else None, size=(1180, 820))
        self._page, self._gone = page, gone
        if note:
            self.body.addWidget(label(note, "muted", wrap=True, size=9.5))
        self._lent = view is not None              # it is only borrowed, and goes back out of sight
        self.view = view or QWebEngineView(self)
        if view is None:
            view = self.view
            view.setPage(page)
        view.hide()
        view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, False)
        self.body.addWidget(view, 1)
        view.show()
        self.footer.addStretch()
        self.footer.addWidget(button(tr("music_done"), "primary", on_click=self.accept))
        if not title:
            page.titleChanged.connect(self.setWindowTitle)
            page.urlChanged.connect(self._where)
        self.finished.connect(lambda _r: self._left())

    def _where(self, address: QUrl) -> None:
        self.setWindowTitle(address.host())       # by the address, and not by what the page calls itself

    def _left(self) -> None:
        gone, self._gone = self._gone, None
        view = self.view
        if self._lent:
            view.hide()
            view.setParent(None)
            view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            view.show()
        else:
            view.setPage(None)
        if gone is not None:
            gone()
        QTimer.singleShot(0, self.deleteLater)


__all__ = ["Window"]
