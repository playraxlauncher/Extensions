"""Instance and mod-loader icons.

The set ships with Playrax in ``assets/icons``: the loader logos (Fabric,
Quilt, Forge, NeoForge, Ornithe, Babric, Better than Adventure!, Horizon) and the instance icons from Prism
Launcher – see ``assets/icons/CREDITS.md``. An instance can also use any
image of your own, kept next to it as ``icon.png``.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap

ICON_DIR = Path(__file__).parent / "assets" / "icons"

# Which bundled icon a loader uses when an instance has none of its own.
LOADER_ICON = {"none": "grass", "fabric": "fabricmc", "quilt": "quiltmc", "forge": "forge",
               "neoforge": "neoforged", "ornithe": "ornithe", "babric": "babric", "bta": "bta", "horizon": "horizon",
               "liteloader": "liteloader", "rift": "rift", "modloader": "modloader"}
BUILTIN_PREFIX = "builtin:"


@lru_cache(maxsize=1)
def builtin_names() -> tuple[str, ...]:
    if not ICON_DIR.is_dir():
        return ()
    names = {p.stem for p in ICON_DIR.iterdir() if p.suffix.lower() in (".svg", ".png")}
    # loaders first, then the rest alphabetically
    loaders = [n for n in LOADER_ICON.values() if n in names]
    return tuple(loaders + sorted(names - set(loaders)))


def builtin_path(name: str) -> Path | None:
    for ext in (".svg", ".png"):
        p = ICON_DIR / f"{name}{ext}"
        if p.exists():
            return p
    return None


@lru_cache(maxsize=256)
def _render(path: str, size: int, dpr: float) -> QPixmap:
    px = int(size * dpr)
    if path.lower().endswith(".svg"):
        pix = QIcon(path).pixmap(QSize(px, px))
    else:
        raw = QPixmap(path)
        if raw.isNull():
            return QPixmap()
        # keep pixel art crisp, smooth everything else
        mode = Qt.TransformationMode.FastTransformation if raw.width() <= 64 \
            else Qt.TransformationMode.SmoothTransformation
        pix = raw.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, mode)
    pix.setDevicePixelRatio(dpr)
    return pix


def pixmap(name_or_path: str, size: int, dpr: float = 2.0) -> QPixmap:
    """Icon by bundled name, ``builtin:name`` or a path on disk."""
    if not name_or_path:
        return QPixmap()
    if name_or_path.startswith(BUILTIN_PREFIX):
        name_or_path = name_or_path[len(BUILTIN_PREFIX):]
    path = Path(name_or_path)
    if not path.is_absolute():
        found = builtin_path(name_or_path)
        if found is None:
            return QPixmap()
        path = found
    elif not path.exists():
        return QPixmap()
    return _render(str(path), size, dpr)


def loader_icon_name(loader: str) -> str:
    return LOADER_ICON.get(loader, "grass")


def instance_icon(inst, size: int) -> QPixmap:
    """An instance's icon: its own image, a chosen bundled one, else its loader's logo."""
    custom = inst.icon_path
    if custom is not None:
        pix = pixmap(str(custom), size)
        if not pix.isNull():
            return pix
    chosen = str(inst.config.get("icon") or "")
    if chosen.startswith(BUILTIN_PREFIX):
        pix = pixmap(chosen, size)
        if not pix.isNull():
            return pix
    return pixmap(loader_icon_name(inst.loader[0]), size)


def clear_cache() -> None:
    _render.cache_clear()
