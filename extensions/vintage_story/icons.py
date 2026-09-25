"""Instance icons.

An instance shows its own ``icon.png`` if it has one, otherwise Vintage
Story's own icon, taken from any installed game version (the game ships it,
so nothing has to be bundled here). When no version is installed yet we fall
back to Playrax's generic cube.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap

from playrax.api import icons as app_icons

from . import core as C

FALLBACK_COLOR = "#b58a4b"


@lru_cache(maxsize=128)
def _render(path: str, size: int, mtime: float, dpr: float) -> QPixmap:
    px = int(size * dpr)
    raw = QPixmap(str(path))
    if raw.isNull():
        return QPixmap()
    pix = raw.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    pix.setDevicePixelRatio(dpr)
    return pix


def from_path(path: Path | None, size: int, dpr: float = 2.0) -> QPixmap:
    if path is None or not path.exists():
        return QPixmap()
    return _render(str(path), size, path.stat().st_mtime, dpr)


def instance_pixmap(f: C.Folders, inst: C.Instance, size: int) -> QPixmap:
    pix = from_path(C.instance_icon(f, inst), size)
    return pix if not pix.isNull() else app_icons.pixmap("cube", size, FALLBACK_COLOR)


def game_pixmap(f: C.Folders, size: int) -> QPixmap:
    pix = from_path(C.game_icon(f), size)
    return pix if not pix.isNull() else app_icons.pixmap("cube", size, FALLBACK_COLOR)


def set_instance_icon(inst: C.Instance, source: Path) -> None:
    """Copy an image of the user's choosing next to the instance, square and small."""
    img = QImage(str(source))
    dest = inst.dir / "icon.png"
    if img.isNull():
        raise C.VSError(f"{source.name} is not an image Playrax can read.")
    side = min(img.width(), img.height())
    img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side)
    if side > 256:
        img = img.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    img.save(str(dest), "PNG")
    clear_cache()


def clear_instance_icon(inst: C.Instance) -> None:
    (inst.dir / "icon.png").unlink(missing_ok=True)
    clear_cache()


def clear_cache() -> None:
    _render.cache_clear()
