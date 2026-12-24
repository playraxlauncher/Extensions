"""Small UI helpers shared by the Minecraft extension's windows."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QHBoxLayout, QProgressBar, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QWidget)

from playrax.api import theme, tr
from playrax.api.ui import PlayraxDialog, alert, label

from . import net, tasks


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


def format_played(seconds: float | None) -> str:
    """Play time down to the second: "3 sec", "5 min", "2.5 h" – Playrax's own wording from a minute up."""
    from playrax.api.run import format_playtime
    seconds = int(seconds or 0)
    if seconds <= 0:
        return "—"
    if seconds < 60:
        return T("mc_time_seconds", "{n} sec", n=seconds)
    return format_playtime(seconds / 60)


class NoteDelegate(QStyledItemDelegate):
    """A list row with a quieter half: ``name\\tnote`` at the two ends, ``name\\nnote`` one over the other."""

    EDGE = 10

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        # From the item, not from the option: that has had its line breaks
        # changed for ones of Qt's own, and its icon goes when it is cleared.
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        icon = QIcon(index.data(Qt.ItemDataRole.DecorationRole) or QIcon())
        under = "\n" in text
        name, _, note = text.partition("\n" if under else "\t")
        opt.text, opt.icon = "", QIcon()
        style = opt.widget.style() if opt.widget is not None else None
        if style is not None:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        t = theme.current()
        box = option.rect.adjusted(self.EDGE, 0, -self.EDGE, 0)
        if not icon.isNull():
            size = option.decorationSize if option.decorationSize.isValid() else QSize(28, 28)
            icon.paint(painter, box.left() - 2, box.top(), max(28, size.width()), box.height())
            box.setLeft(box.left() + max(28, size.width()) + 8)
        middle, left = Qt.AlignmentFlag.AlignVCenter, Qt.AlignmentFlag.AlignLeft
        painter.save()
        painter.setFont(theme.font(10))
        painter.setPen(t.c("text"))
        if under:
            half = box.height() // 2
            painter.drawText(box.adjusted(0, 3, 0, -half), middle | left, name)
            painter.setFont(theme.font(8.5))
            painter.setPen(t.c("text_muted"))
            low = box.adjusted(0, half, 0, -4)
            painter.drawText(low, middle | left,
                             painter.fontMetrics().elidedText(note, Qt.TextElideMode.ElideRight, low.width()))
        else:
            painter.drawText(box, middle | left, name)
            painter.setFont(theme.font(8.5))
            painter.setPen(t.c("text_muted"))
            painter.drawText(box, middle | Qt.AlignmentFlag.AlignRight, note)
        painter.restore()


class ProgressView(QWidget):
    """A status line, an exact bar and the numbers under it."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        from PySide6.QtWidgets import QVBoxLayout
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.status = label(T("mc_working", "Working…"), wrap=True)
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self.detail = label("", "muted", size=8.5)
        row.addWidget(self.detail, 1)
        self.percent = label("", "muted", size=8.5)
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.percent)
        lay.addLayout(row)

    def show_snapshot(self, snapshot: tuple) -> None:
        text, done, total, bdone, btotal = snapshot
        self.status.setText(text or T("mc_working", "Working…"))
        numbers = []
        if total > 1 or (total == 1 and not btotal):
            numbers.append(T("mc_files_of", "{done} of {total}", done=done, total=total))
        if btotal > 0:
            numbers.append(f"{net.format_bytes(bdone)} / {net.format_bytes(btotal)}")
        elif bdone > 0:
            numbers.append(net.format_bytes(bdone))
        self.detail.setText("  ·  ".join(numbers))
        if btotal > 0:
            fraction = min(1.0, bdone / btotal)
        elif total > 0:
            fraction = min(1.0, done / total)
        else:
            fraction = -1.0
        if fraction < 0:
            self.bar.setRange(0, 0)
            self.percent.setText("")
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(fraction * 1000))
            self.percent.setText(f"{fraction * 100:.0f}%")


class ProgressDialog(PlayraxDialog):
    """Runs ``job(progress)`` off the GUI thread with a cancellable, exact progress window."""

    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(title, parent, size=(560, 220))
        self.setMinimumWidth(560)
        self.view = ProgressView()
        self.body.addWidget(self.view)
        self.cancel_btn = self.add_footer_button(tr("dlg_cancel"), on_click=self._cancel)
        self.close_button.clicked.disconnect()
        self.close_button.clicked.connect(self._cancel)
        self.result: Any = None
        self.error: BaseException | None = None
        self._token = 0
        self._finished = False

    def _cancel(self) -> None:
        if self._finished:
            return
        tasks.cancel(self._token)
        self.cancel_btn.setEnabled(False)
        self.view.status.setText(T("mc_cancelling", "Cancelling…"))

    def reject(self) -> None:          # Esc and the close button only ask the job to stop
        self._cancel()

    def _done(self, result) -> None:
        self._finished = True
        self.result = result
        self.accept()

    def _failed(self, exc) -> None:
        self._finished = True
        self.error = exc
        super().reject()

    def run(self, job: Callable[[net.Progress], Any]) -> bool:
        """Blocks (modal) until the job ends. Returns True on success."""
        self._token = tasks.run(self, job, progress=True, heavy=True, title=self.windowTitle() or "Minecraft", on_done=self._done,
                                on_error=self._failed, on_progress=self.view.show_snapshot)
        if not self._finished:
            self.exec()
        if isinstance(self.error, net.Cancelled):
            return False
        if self.error is not None:
            alert(self.parent(), T("mc_failed_title", "Something went wrong"), str(self.error), kind="error")
            return False
        return True


def run_with_progress(parent: QWidget | None, title: str, job: Callable[[net.Progress], Any]) -> tuple[bool, Any]:
    """Run ``job`` with a progress window. ``job`` must not hold widgets – it runs on another thread."""
    dlg = ProgressDialog(title, parent)
    ok = dlg.run(job)
    result = dlg.result
    dlg.deleteLater()
    return ok, result
