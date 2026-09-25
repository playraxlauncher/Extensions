"""Instance icon picker: the bundled set, your own image, or the loader's logo."""

from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QImage
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QListView, QListWidget,
                               QListWidgetItem)

from playrax.api.ui import PlayraxDialog, button, label

from . import icons
from .instances import Instance
from .ui_common import T

ROLE_NAME = Qt.ItemDataRole.UserRole + 1


class IconPicker(PlayraxDialog):
    """Returns the value for the instance's ``icon`` setting (or None to keep the default)."""

    def __init__(self, inst: Instance, parent=None):
        super().__init__(T("mc_icon_title", "Instance icon"), parent, size=(640, 520), subtitle=inst.name)
        self.inst = inst
        self.chosen: str | None = None
        self.body.addWidget(label(T("mc_icon_hint", "Pick an icon, or use an image of your own "
                                    "(PNG/JPG, square looks best)."), "muted", wrap=True, size=8.5))
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setIconSize(QSize(56, 56))
        self.grid.setGridSize(QSize(78, 78))
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setSpacing(4)
        self.grid.setStyleSheet("QListWidget{background:transparent;border:none;}")
        self.grid.itemDoubleClicked.connect(lambda _: self._accept_choice())
        current = str(inst.config.get("icon") or "")
        for name in icons.builtin_names():
            item = QListWidgetItem(QIcon(icons.pixmap(name, 56)), "")
            item.setData(ROLE_NAME, icons.BUILTIN_PREFIX + name)
            item.setToolTip(name)
            self.grid.addItem(item)
            if current == icons.BUILTIN_PREFIX + name:
                self.grid.setCurrentItem(item)
        self.body.addWidget(self.grid, 1)

        row = QHBoxLayout()
        row.addWidget(button(T("mc_icon_upload", "Use my own image…"), icon_name="upload", on_click=self._upload))
        row.addWidget(button(T("mc_icon_default", "Use the loader's logo"), on_click=self._reset))
        row.addStretch()
        self.body.addLayout(row)
        self.add_footer_button(T("mc_cancel", "Cancel"), on_click=self.reject)
        self.add_footer_button(T("mc_icon_use", "Use icon"), "primary", on_click=self._accept_choice)

    def _accept_choice(self) -> None:
        item = self.grid.currentItem()
        if item is not None:
            self.chosen = item.data(ROLE_NAME)
            self.accept()

    def _upload(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, T("mc_icon_upload", "Use my own image…"), str(Path.home()),
                                              "Images (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not path:
            return
        img = QImage(path)
        dest = self.inst.dir / "icon.png"
        if img.isNull():
            shutil.copy2(path, dest)
        else:
            side = min(img.width(), img.height())
            img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side)
            if side > 256:
                img = img.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
            img.save(str(dest), "PNG")
        icons.clear_cache()
        self.chosen = "file"
        self.accept()

    def _reset(self) -> None:
        (self.inst.dir / "icon.png").unlink(missing_ok=True)
        icons.clear_cache()
        self.chosen = ""
        self.accept()


def choose_icon(inst: Instance, parent=None) -> bool:
    """Show the picker and store the result on the instance. True if something changed."""
    dlg = IconPicker(inst, parent)
    if not dlg.exec() or dlg.chosen is None:
        return False
    if dlg.chosen == "file":
        inst.set("icon", None)            # icon.png next to the instance wins anyway
    elif dlg.chosen == "":
        inst.set("icon", None)
    else:
        (inst.dir / "icon.png").unlink(missing_ok=True)
        inst.set("icon", dlg.chosen)
    icons.clear_cache()
    return True
