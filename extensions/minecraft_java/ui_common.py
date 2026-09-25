"""Small UI helpers shared by the Minecraft extension's windows."""

from __future__ import annotations

import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QProgressBar, QWidget

from playrax.api import tr
from playrax.api import run_async
from playrax.api.ui import PlayraxDialog, alert, label

from . import net

def T(key: str, default: str, **kwargs) -> str:
    """Translated string with an English fallback baked in (``mc_*`` keys in locale files)."""
    text = tr(key)
    if text == key:
        text = default
    if kwargs:
        try:
            text = text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            pass
    return text



class _Bridge(QObject):
    progress = Signal(str, int, int)


class ProgressDialog(PlayraxDialog):
    """Runs ``job(progress)`` on a worker thread with a cancellable progress window."""

    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(title, parent, size=(540, 210))
        self.setMinimumWidth(540)
        self.status = label(T("mc_working", "Working…"), wrap=True)
        self.status.setMinimumHeight(36)
        self.body.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.body.addWidget(self.bar)
        self.detail = label("", "muted", size=8.5)
        self.body.addWidget(self.detail)
        self.cancel_event = threading.Event()
        self.cancel_btn = self.add_footer_button(tr("dlg_cancel"), on_click=self._cancel)
        self.close_button.clicked.disconnect()
        self.close_button.clicked.connect(self._cancel)
        self._bridge = _Bridge()
        self._bridge.progress.connect(self._on_progress)
        self.result: Any = None
        self.error: Exception | None = None

    def _on_progress(self, text: str, done: int, total: int) -> None:
        self.status.setText(text)
        if total > 0:
            self.bar.setRange(0, total)
            self.bar.setValue(done)
            self.detail.setText(f"{done} / {total}")
        else:
            self.bar.setRange(0, 0)
            self.detail.setText("")

    def _cancel(self) -> None:
        self.cancel_event.set()
        self.cancel_btn.setEnabled(False)
        self.status.setText(T("mc_cancelling", "Cancelling…"))

    def reject(self) -> None:          # Esc
        self._cancel()

    def run(self, job: Callable[[net.Progress], Any]) -> bool:
        """Blocks (modal) until the job ends. Returns True on success."""
        progress = net.Progress(lambda t, d, n: self._bridge.progress.emit(t, d, n), self.cancel_event)

        def done(result):
            self.result = result
            self.accept()

        def failed(exc):
            self.error = exc
            super(ProgressDialog, self).reject()

        run_async(job, progress, on_done=done, on_error=failed)
        self.exec()
        if isinstance(self.error, net.Cancelled):
            return False
        if self.error is not None:
            alert(self.parent(), T("mc_failed_title", "Something went wrong"), str(self.error), kind="error")
            return False
        return True


def run_with_progress(parent: QWidget | None, title: str, job: Callable[[net.Progress], Any]) -> tuple[bool, Any]:
    dlg = ProgressDialog(title, parent)
    ok = dlg.run(job)
    return ok, dlg.result

