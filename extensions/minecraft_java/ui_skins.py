"""The Skins window: a library of skins, a 3D preview, and wearing one.

The preview draws Minecraft's player model the way the game lays a skin out –
six boxes with their overlay layer, classic or slim arms, old 64×32 skins
converted the way the game converts them, and the cape when there is one – in
plain QPainter, turned with the mouse.
"""

from __future__ import annotations

import logging
import math
import zipfile
from pathlib import Path

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QSizePolicy, QVBoxLayout,
                               QWidget)

from playrax.api import theme
from playrax.api.ui import (FlowLayout, FormRow, PlayraxDialog, Segmented, Spinner, alert, ask_text, button,
                            confirm, label, make_menu, section_label)

from . import accounts as A, skins as S, tasks, versions as V
from .ui_common import T

log = logging.getLogger("playrax.ext.minecraft_java")


# ── images ───────────────────────────────────────────────────────────────────
def png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    return bytes(data)


def load(data: bytes) -> QImage | None:
    image = QImage()
    if not image.loadFromData(data, "PNG"):
        return None
    return image.convertToFormat(QImage.Format.Format_ARGB32)


# Minecraft's conversion of an old 64×32 skin: the left arm and leg are the
# right ones, mirrored, face by face (dest x1, y1, x2, y2, source x1, y1, x2, y2;
# a destination given right to left is mirrored).
_LEGACY_COPIES = (
    (24, 48, 20, 52, 4, 16, 8, 20), (28, 48, 24, 52, 8, 16, 12, 20),
    (20, 52, 16, 64, 8, 20, 12, 32), (24, 52, 20, 64, 4, 20, 8, 32),
    (28, 52, 24, 64, 0, 20, 4, 32), (32, 52, 28, 64, 12, 20, 16, 32),
    (40, 48, 36, 52, 44, 16, 48, 20), (44, 48, 40, 52, 48, 16, 52, 20),
    (36, 52, 32, 64, 48, 20, 52, 32), (40, 52, 36, 64, 44, 20, 48, 32),
    (44, 52, 40, 64, 40, 20, 44, 32), (48, 52, 44, 64, 52, 20, 56, 32),
)


def to_modern(image: QImage) -> QImage:
    """A skin in the 64×64 layout, whatever it came as."""
    if image.height() >= 64:
        return image.copy(0, 0, 64, 64).convertToFormat(QImage.Format.Format_ARGB32)
    out = QImage(64, 64, QImage.Format.Format_ARGB32)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.drawImage(0, 0, image.copy(0, 0, 64, 32))
    p.end()
    # The game's "Notch hack": an old skin whose hat layer has no transparency
    # at all is treated as having no hat – such skins filled it by accident.
    hat = [(x, y) for x in range(32, 64) for y in range(16)]
    if all(out.pixelColor(x, y).alpha() >= 128 for x, y in hat):
        for x, y in hat:
            out.setPixelColor(x, y, Qt.GlobalColor.transparent)
    for dx1, dy1, dx2, dy2, sx1, sy1, sx2, sy2 in _LEGACY_COPIES:
        w, h = sx2 - sx1, sy2 - sy1
        for yy in range(h):
            for xx in range(w):
                tx = dx1 - 1 - xx if dx1 > dx2 else dx1 + xx
                out.setPixelColor(tx, dy1 + yy, image.pixelColor(sx1 + xx, sy1 + yy))
    return out


def to_legacy(image: QImage) -> QImage:
    """The top half – what Minecraft before 1.8 reads."""
    return to_modern(image).copy(0, 0, 64, 32)


def looks_slim(image: QImage) -> bool:
    """Slim skins leave the last two columns of the right arm empty."""
    if image.height() < 64:
        return False
    return all(image.pixelColor(x, y).alpha() == 0 for x in (54, 55) for y in range(20, 32))


def valid_skin(image: QImage | None) -> str:
    """An error message, or ``""`` when ``image`` is a usable skin."""
    if image is None:
        return T("mc_skin_not_png", "That file is not a PNG image.")
    if image.width() != 64 or image.height() not in (32, 64):
        return T("mc_skin_size", "A skin is 64×64 pixels (or 64×32 for an old one); this is {w}×{h}.",
                 w=image.width(), h=image.height())
    return ""


def mannequin() -> QImage:
    """A plain grey figure, for when no Minecraft is installed to borrow Steve from."""
    image = QImage(64, 64, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    for rect, shade in (((0, 0, 32, 16), 170), ((0, 16, 56, 16), 140), ((16, 16, 24, 16), 120),
                        ((16, 48, 32, 16), 140)):
        p.fillRect(QRect(*rect), QColor(shade, shade, shade + 8))
    p.end()
    return image


def default_skin() -> QImage | None:
    """Steve, from whichever Minecraft is installed – the skin a player without one wears."""
    members = ("assets/minecraft/textures/entity/player/wide/steve.png", "assets/minecraft/textures/entity/steve.png",
               "mob/char.png")
    if V.VERSIONS_DIR.is_dir():
        for folder in sorted(V.VERSIONS_DIR.iterdir(), reverse=True):
            jar = folder / f"{folder.name}.jar"
            if not jar.is_file():
                continue
            try:
                with zipfile.ZipFile(jar) as z:
                    names = set(z.namelist())
                    for member in members:
                        if member in names:
                            image = load(z.read(member))
                            if image is not None:
                                return image
            except (OSError, zipfile.BadZipFile):
                continue
    return None


# ── the model ────────────────────────────────────────────────────────────────
def _box_regions(u: int, v: int, w: int, h: int, d: int) -> dict:
    """Where each face of a box is on the skin (Minecraft's unwrapping)."""
    return {"top": (u + d, v, w, d), "bottom": (u + d + w, v, w, d), "right": (u, v + d, d, h),
            "front": (u + d, v + d, w, h), "left": (u + d + w, v + d, d, h), "back": (u + 2 * d + w, v + d, w, h)}


def _parts(slim: bool) -> list[tuple[str, tuple, dict, dict | None, float]]:
    """``(group, box, base regions, overlay regions, overlay inflation)``; the player faces +z."""
    aw = 3 if slim else 4
    return [
        ("head", (-4, 24, -4, 4, 32, 4), _box_regions(0, 0, 8, 8, 8), _box_regions(32, 0, 8, 8, 8), 0.5),
        ("body", (-4, 12, -2, 4, 24, 2), _box_regions(16, 16, 8, 12, 4), _box_regions(16, 32, 8, 12, 4), 0.25),
        ("rarm", (-4 - aw, 12, -2, -4, 24, 2), _box_regions(40, 16, aw, 12, 4), _box_regions(40, 32, aw, 12, 4),
         0.25),
        ("larm", (4, 12, -2, 4 + aw, 24, 2), _box_regions(32, 48, aw, 12, 4), _box_regions(48, 48, aw, 12, 4), 0.25),
        ("rleg", (-4, 0, -2, 0, 12, 2), _box_regions(0, 16, 4, 12, 4), _box_regions(0, 32, 4, 12, 4), 0.25),
        ("lleg", (0, 0, -2, 4, 12, 2), _box_regions(16, 48, 4, 12, 4), _box_regions(0, 48, 4, 12, 4), 0.25),
    ]


_CAPE = {"back": (1, 1, 10, 16), "front": (12, 1, 10, 16), "left": (0, 1, 1, 16), "right": (11, 1, 1, 16),
         "top": (1, 0, 10, 1), "bottom": (11, 0, 10, 1)}


def _faces(box: tuple) -> dict:
    """Each face's corners – top-left, top-right, bottom-right, bottom-left as seen from outside – and normal."""
    x0, y0, z0, x1, y1, z1 = box
    return {
        "front": (((x0, y1, z1), (x1, y1, z1), (x1, y0, z1), (x0, y0, z1)), (0, 0, 1)),
        "back": (((x1, y1, z0), (x0, y1, z0), (x0, y0, z0), (x1, y0, z0)), (0, 0, -1)),
        "right": (((x0, y1, z0), (x0, y1, z1), (x0, y0, z1), (x0, y0, z0)), (-1, 0, 0)),
        "left": (((x1, y1, z1), (x1, y1, z0), (x1, y0, z0), (x1, y0, z1)), (1, 0, 0)),
        "top": (((x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)), (0, 1, 0)),
        "bottom": (((x0, y0, z1), (x1, y0, z1), (x1, y0, z0), (x0, y0, z0)), (0, -1, 0)),
    }


def _inflate(box: tuple, by: float) -> tuple:
    x0, y0, z0, x1, y1, z1 = box
    return (x0 - by, y0 - by, z0 - by, x1 + by, y1 + by, z1 + by)


def paint_player(p: QPainter, area: QRectF, skin: QImage, slim: bool, yaw: float, pitch: float,
                 cape: QImage | None = None) -> None:
    """Draw the player in ``area``, turned ``yaw`` degrees and seen ``pitch`` degrees from above.

    Each face is one image laid onto its parallelogram, so a frame is a few
    dozen draws however busy the skin's layers are. What makes that correct is
    the order: the parts are boxes that do not overlap, and for any two of them
    one lies wholly to one side of the other along some axis – the one on the
    camera's side of that axis is drawn later. Within a part the base goes
    first and its overlay layer over it.
    """
    skin = to_modern(skin)
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    toward_camera = (-sy * cp, sp, cy * cp)            # depth = position · this
    scale = min(area.height() / 40.0, area.width() / 26.0)
    ox, oy = area.center().x(), area.center().y()

    def project(point):
        x, y, z = point
        x2, z2 = x * cy + z * sy, -x * sy + z * cy
        return QPointF(ox + x2 * scale, oy - (y * cp - z2 * sp - 16) * scale)

    def facing(normal) -> bool:
        return sum(a * b for a, b in zip(normal, toward_camera)) > 1e-6

    parts = []                                         # (box used for ordering, layers to draw)
    for _name, box, base, overlay, inflate in _parts(slim):
        layers = [(box, base, skin, True, None)]
        if overlay:
            layers.append((_inflate(box, inflate), overlay, skin, False, None))
        parts.append((box, layers))
    if cape is not None and cape.width() >= 22 and cape.height() >= 17:
        angle = math.radians(CAPE_TILT)
        ca, sa = math.cos(angle), math.sin(angle)

        def tilt(point):                     # hung from the shoulders, swung back at the bottom
            x, y, z = point
            dy, dz = y - 24, z + 2
            return x, 24 + dy * ca - dz * sa, -2 + dy * sa + dz * ca

        texture = cape if cape.width() == 64 else cape.scaled(64, 32)
        parts.append(((-5, 8, -3, 5, 24, -2), [((-5, 8, -3, 5, 24, -2), _CAPE,
                                                 texture.convertToFormat(QImage.Format.Format_ARGB32), True, tilt)]))

    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    for _box, layers in _back_to_front(parts, toward_camera):
        for box, regions, texture, opaque, turn in layers:
            for face, (corners, normal) in _faces(box).items():
                if turn is not None:
                    corners = tuple(turn(c) for c in corners)
                    origin = turn((0, 0, 0))
                    normal = tuple(a - b for a, b in zip(turn(normal), origin))
                if not facing(normal):
                    continue
                u, v, w, h = regions[face]
                if w <= 0 or h <= 0:
                    continue
                tl, tr, _br, bl = (project(c) for c in corners)
                p.setTransform(QTransform((tr.x() - tl.x()) / w, (tr.y() - tl.y()) / w, (bl.x() - tl.x()) / h,
                                          (bl.y() - tl.y()) / h, tl.x(), tl.y()))
                # A hair wider than the face, so neighbouring faces meet without a seam.
                p.drawImage(QRectF(-0.03, -0.03, w + 0.06, h + 0.06), _face_image(texture, (u, v, w, h), opaque))
    p.restore()


#: How far the cape swings back from the shoulders, in degrees – about what it
#: does in the game when the player stands still.
CAPE_TILT = 8.0

_face_cache: dict[tuple, QImage] = {}


def _face_image(texture: QImage, region: tuple, opaque: bool) -> QImage:
    """One face's pixels, cut once. The base layer is opaque in the game, whatever the file says."""
    key = (texture.cacheKey(), region, opaque)
    image = _face_cache.get(key)
    if image is None:
        if len(_face_cache) > 4000:
            _face_cache.clear()
        image = texture.copy(QRect(*region))
        if opaque:
            image = image.convertToFormat(QImage.Format.Format_RGB32)
        _face_cache[key] = image
    return image


def _back_to_front(parts: list, toward_camera: tuple) -> list:
    """The parts in drawing order: whatever another part hides goes first."""
    def depth(box):
        centre = ((box[0] + box[3]) / 2, (box[1] + box[4]) / 2, (box[2] + box[5]) / 2)
        return sum(a * b for a, b in zip(centre, toward_camera))

    def behind(a, b) -> bool | None:
        """Whether ``a`` has to be drawn before ``b`` – ``None`` when neither hides the other."""
        for k in range(3):
            if a[k + 3] <= b[k] + 1e-6 and abs(toward_camera[k]) > 1e-6:
                return toward_camera[k] > 0        # a is on the low side; the camera on the high one
            if b[k + 3] <= a[k] + 1e-6 and abs(toward_camera[k]) > 1e-6:
                return toward_camera[k] < 0
        return None

    remaining = sorted(parts, key=lambda part: depth(part[0]))
    ordered = []
    while remaining:
        # The first part nothing else left has to be drawn before; the farthest one if they all do.
        pick = next((part for part in remaining
                     if not any(other is not part and behind(other[0], part[0]) for other in remaining)),
                    remaining[0])
        remaining.remove(pick)
        ordered.append(pick)
    return ordered


def render(skin: QImage, slim: bool, size: QSize, *, yaw: float = 28, pitch: float = 10,
           cape: QImage | None = None, ratio: float = 1.0) -> QPixmap:
    pixmap = QPixmap(size * ratio)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    paint_player(p, QRectF(0, 0, size.width(), size.height()), skin, slim, yaw, pitch, cape)
    p.end()
    return pixmap


class SkinView(QWidget):
    """The player, turned by dragging."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.skin: QImage | None = None
        self.cape: QImage | None = None
        self.slim = False
        self.yaw, self.pitch = 28.0, 10.0
        self._drag: QPointF | None = None
        self.setMinimumSize(220, 300)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip(T("mc_skin_drag", "Drag to turn"))

    def show_skin(self, skin: QImage | None, slim: bool, cape: QImage | None = None) -> None:
        self.skin, self.slim, self.cape = skin, slim, cape
        self.update()

    def mousePressEvent(self, e):
        self._drag = e.position()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._drag is None:
            return
        delta = e.position() - self._drag
        self._drag = e.position()
        self.yaw = (self.yaw + delta.x() * 0.8) % 360
        self.pitch = max(-15.0, min(45.0, self.pitch + delta.y() * 0.4))
        self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        if self.skin is None:
            p.setPen(theme.current().c("text_muted"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, T("mc_skin_none", "No skin to show"))
            return
        paint_player(p, QRectF(self.rect()).adjusted(8, 8, -8, -8), self.skin, self.slim, self.yaw, self.pitch,
                     self.cape)


class SkinTile(QWidget):
    """One skin in the library: its picture and its name."""

    clicked = Signal(str)
    W, H = 104, 150

    def __init__(self, skin_id: str, name: str, picture: QPixmap | None, parent=None):
        super().__init__(parent)
        self.skin_id = skin_id
        self.name = name
        self.picture = picture
        self.selected = False
        self.worn = False
        self._hover = False
        self.setFixedSize(self.W, self.H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(name)

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.skin_id)

    def paintEvent(self, _):
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        bg = t.c("raised")
        if self._hover:
            bg = bg.lighter(114) if t.dark else bg.darker(105)
        p.setBrush(bg)
        p.setPen(t.c("accent") if self.selected else t.c("border"))
        p.drawRoundedRect(r, t.round(9), t.round(9))
        if self.picture is not None:
            p.drawPixmap(QRect(12, 6, self.W - 24, self.H - 40), self.picture)
        else:
            p.setPen(t.c("text_muted"))
            p.drawText(QRect(0, 0, self.W, self.H - 30), Qt.AlignmentFlag.AlignCenter, "+")
        p.setFont(theme.font(8.5, QFont.Weight.DemiBold if self.worn else QFont.Weight.Normal))
        p.setPen(t.c("accent") if self.worn else t.c("text"))
        text = p.fontMetrics().elidedText(self.name, Qt.TextElideMode.ElideRight, self.W - 12)
        p.drawText(QRect(6, self.H - 30, self.W - 12, 24), Qt.AlignmentFlag.AlignCenter, text)


# ── the window ───────────────────────────────────────────────────────────────
DEFAULT_ID = "default"


class SkinsDialog(PlayraxDialog):
    """Choose a player, choose a skin, wear it."""

    def __init__(self, ctl, parent=None, *, player: str | None = None):
        super().__init__(T("mc_skins_title", "Skins"), parent, size=(900, 640), resizable=True,
                         subtitle=T("mc_skins_sub", "A Microsoft account wears its skin everywhere. An offline "
                                    "name wears it in singleplayer, on LAN and on offline-mode servers."))
        self.ctl = ctl
        self._default = default_skin() or mannequin()
        self._thumbs: dict[str, QPixmap] = {}
        self.selected: str | None = None
        self.worn_skin: QImage | None = None
        self.worn_slim = False
        self.worn_cape: QImage | None = None
        self.worn_id: str | None = None
        self.capes: list[dict] = []
        self._busy = 0

        body = QHBoxLayout()
        body.setSpacing(22)
        self.body.addLayout(body, 1)

        left = QVBoxLayout()
        left.setSpacing(6)
        self.view = SkinView()
        self.view.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.view.setFixedWidth(260)
        left.addWidget(self.view, 1)
        self.caption = label("", "muted", wrap=True, size=8.5)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        left.addWidget(self.caption)
        body.addLayout(left)

        right = QVBoxLayout()
        right.setSpacing(10)
        self.who = QComboBox()
        self.who.setMinimumWidth(260)
        right.addWidget(FormRow(T("mc_skins_player", "Player"), self.who, control_stretch=1))
        self.status_row = QHBoxLayout()
        self.spinner = Spinner(14)
        self.spinner.hide()
        self.status_row.addWidget(self.spinner)
        self.status = label("", "muted", wrap=True, size=8.5)
        self.status_row.addWidget(self.status, 1)
        right.addLayout(self.status_row)

        right.addWidget(section_label(T("mc_skins_library", "Your skins")))
        self.grid_host = QWidget()
        self.grid = FlowLayout(self.grid_host, 8, 8)
        right.addWidget(self.grid_host)

        self.details = QWidget()
        d = QVBoxLayout(self.details)
        d.setContentsMargins(0, 4, 0, 0)
        d.setSpacing(8)
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(40)
        self.name_edit.editingFinished.connect(self._renamed)
        d.addWidget(FormRow(T("mc_skin_name", "Name"), self.name_edit, control_stretch=1))
        self.arms = Segmented([("classic", T("mc_skin_classic", "Classic arms")),
                               ("slim", T("mc_skin_slim", "Slim arms"))])
        self.arms.changed.connect(self._arms_changed)
        arms_row = QHBoxLayout()
        arms_row.addWidget(self.arms)
        arms_row.addStretch()
        self.remove_btn = button(T("mc_skin_remove", "Remove from library"), icon_name="trash",
                                 on_click=self._remove)
        arms_row.addWidget(self.remove_btn)
        d.addLayout(arms_row)
        right.addWidget(self.details)

        self.cape_combo = QComboBox()
        self.cape_combo.currentIndexChanged.connect(self._cape_chosen)
        self.cape_row = FormRow(T("mc_skin_cape", "Cape"), self.cape_combo, control_stretch=1)
        right.addWidget(self.cape_row)
        right.addStretch()
        body.addLayout(right, 1)

        # Left-hand buttons are put in front of each other, so the last one added comes first.
        self.add_footer_button(T("mc_skin_folder", "Open skins folder"), on_click=self._open_folder, left=True)
        self.add_btn = self.add_footer_button(T("mc_skin_add", "Add a skin…"), on_click=self._add_menu, left=True)
        # Skins dropped into the folder by hand show up while the window is open.
        from PySide6.QtCore import QFileSystemWatcher, QTimer
        S.folder().mkdir(parents=True, exist_ok=True)
        self._watcher = QFileSystemWatcher([str(S.folder())], self)
        self._reload = QTimer(self)
        self._reload.setSingleShot(True)
        self._reload.setInterval(400)
        self._reload.timeout.connect(self._folder_changed)
        self._watcher.directoryChanged.connect(lambda _p: self._reload.start())
        self.add_footer_button(T("dlg_close", "Close"), on_click=self.accept)
        self.wear_btn = self.add_footer_button(T("mc_skin_wear", "Wear this skin"), "primary", on_click=self._wear)

        self._fill_players(player)
        self.who.currentIndexChanged.connect(lambda _i: self._player_changed())
        self._rebuild_grid()
        self._player_changed()

    # ── players ──
    def _fill_players(self, wanted: str | None) -> None:
        names = [str(self.ctl.settings.get("username") or "Player")]
        for inst in self.ctl.instances():
            own = str(inst.config.get("username") or "").strip()
            if own and inst.config.get("overrideUsername") and own not in names:
                names.append(own)
        for account in A.accounts():
            self.who.addItem(T("mc_account_ms", "{name} · Microsoft", name=account.get("name", "?")),
                             ("ms", account["id"]))
        for name in names:
            self.who.addItem(T("mc_skins_offline", "{name} · offline", name=name), ("offline", name))
        default = A.choice({}, self.ctl.settings)
        if wanted is None:
            wanted = default if default != A.OFFLINE else names[0]
        for i in range(self.who.count()):
            if self.who.itemData(i)[1] == wanted:
                self.who.setCurrentIndex(i)
                break

    def _target(self) -> tuple[str, str]:
        return self.who.currentData() or ("offline", "Player")

    def _player_changed(self) -> None:
        kind, ident = self._target()
        self.cape_row.setVisible(kind == "ms")
        self.capes = []
        self.worn_cape = None
        if kind == "offline":
            skin = S.offline_skin(ident)
            self.worn_id = skin["id"] if skin else DEFAULT_ID
            self._set_worn(load(S.png_path(skin["id"]).read_bytes()) if skin else self._default,
                           bool(skin and skin["variant"] == "slim"))
            self._busy_text("")
        else:
            self.worn_id = None
            self._set_worn(None, False)
            self._busy_text(T("mc_skins_loading", "Asking Minecraft what {name} wears…",
                              name=self.who.currentText().split(" · ")[0]))
            tasks.run(self, _ms_state, ident, on_done=lambda st, a=ident: self._got_ms(a, st),
                      on_error=self._failed)
        self._select(self.worn_id if self.worn_id else None)

    def _got_ms(self, account_id: str, state: dict) -> None:
        if self._target() != ("ms", account_id):
            return
        self._busy_text("")
        self.capes = state["capes"]
        skin = load(state["skin_png"]) if state.get("skin_png") else self._default
        cape = load(state["cape_png"]) if state.get("cape_png") else None
        self.worn_cape = cape
        self._set_worn(skin, state.get("variant") == "slim")
        self.worn_id = self._library_id_for(state.get("skin_png"))
        if self.worn_id is None and state.get("skin_png") and skin is not None and not valid_skin(skin):
            # What the account wears goes in the library too, so it can be worn again later.
            name = self.who.currentText().split(" · ")[0]
            self.worn_id = S.add(state["skin_png"], name, state.get("variant"))["id"]
            self._rebuild_grid()
        self.cape_combo.blockSignals(True)
        self.cape_combo.clear()
        self.cape_combo.addItem(T("mc_skin_no_cape", "No cape"), "")
        for c in self.capes:
            self.cape_combo.addItem(c["name"], c["id"])
            if c["active"]:
                self.cape_combo.setCurrentIndex(self.cape_combo.count() - 1)
        self.cape_combo.setEnabled(bool(self.capes))
        self.cape_combo.blockSignals(False)
        self._select(self.worn_id)

    def _library_id_for(self, png: bytes | None) -> str | None:
        if not png:
            return DEFAULT_ID
        image = load(png)
        if image is None:
            return None
        wanted = png_bytes(to_modern(image))
        for s in S.library():
            other = load(S.png_path(s["id"]).read_bytes())
            if other is not None and png_bytes(to_modern(other)) == wanted:
                return s["id"]
        return None

    def _set_worn(self, skin: QImage | None, slim: bool) -> None:
        self.worn_skin, self.worn_slim = skin, slim
        self._refresh_tiles()

    # ── the library ──
    def _rebuild_grid(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.tiles: dict[str, SkinTile] = {}
        entries = [(DEFAULT_ID, T("mc_skin_default", "Default"), self._default, False, 0)]
        for s in S.library():
            path = S.png_path(s["id"])
            image = load(path.read_bytes())
            if image is None or valid_skin(image):
                continue                     # not a skin – a stray file in the folder
            entries.append((s["id"], s["name"], image, s["variant"] == "slim", path.stat().st_mtime))
        ratio = self.devicePixelRatioF()
        for skin_id, name, image, slim, *stamp in entries:
            key = f"{skin_id}:{slim}:{stamp[0] if stamp else 0}"
            if key not in self._thumbs and image is not None:
                self._thumbs[key] = render(image, slim, QSize(SkinTile.W - 24, SkinTile.H - 40), ratio=ratio)
            tile = SkinTile(skin_id, name, self._thumbs.get(key))
            tile.clicked.connect(self._select)
            self.grid.addWidget(tile)
            self.tiles[skin_id] = tile
        self._refresh_tiles()

    def _refresh_tiles(self) -> None:
        for skin_id, tile in getattr(self, "tiles", {}).items():
            tile.selected = skin_id == self.selected
            tile.worn = skin_id == self.worn_id
            tile.update()

    def _select(self, skin_id: str | None) -> None:
        self.selected = skin_id
        entry = S.get(skin_id) if skin_id and skin_id != DEFAULT_ID else None
        self.details.setVisible(entry is not None)
        if entry is not None:
            self.name_edit.setText(entry["name"])
            self.arms.blockSignals(True)
            self.arms.set_value(entry["variant"])
            self.arms.blockSignals(False)
        self._refresh_tiles()
        self._preview()
        self.wear_btn.setEnabled(skin_id is not None and skin_id != self.worn_id and not self._busy)

    def _preview(self) -> None:
        if self.selected == DEFAULT_ID:
            self.view.show_skin(self._default, False, self.worn_cape)
            self.caption.setText(T("mc_skin_default", "Default"))
        elif self.selected:
            entry = S.get(self.selected)
            image = load(S.png_path(self.selected).read_bytes()) if entry else None
            self.view.show_skin(image, bool(entry and entry["variant"] == "slim"), self.worn_cape)
            self.caption.setText(entry["name"] if entry else "")
        else:
            self.view.show_skin(self.worn_skin, self.worn_slim, self.worn_cape)
            self.caption.setText(T("mc_skin_worn", "What {name} wears now",
                                   name=self.who.currentText().split(" · ")[0]))
        if self.selected and self.selected == self.worn_id:
            self.caption.setText(self.caption.text() + " · " + T("mc_skin_wearing", "wearing"))

    def _renamed(self) -> None:
        if self.selected and self.selected != DEFAULT_ID:
            new_id = S.update(self.selected, name=self.name_edit.text())
            if self.worn_id == self.selected:
                self.worn_id = new_id
            self._rebuild_grid()
            self._select(new_id)

    def _arms_changed(self, value) -> None:
        if self.selected and self.selected != DEFAULT_ID:
            S.update(self.selected, variant=str(value))
            self._rebuild_grid()
            self._select(self.selected)

    def _remove(self) -> None:
        entry = S.get(self.selected) if self.selected else None
        if entry is None:
            return
        if not confirm(self, T("mc_skin_remove", "Remove from library"),
                       T("mc_skin_remove_text", "Move “{name}.png” from the skins folder to the trash? Offline "
                         "names wearing it go back to the default skin; a Microsoft account keeps what it "
                         "wears.", name=entry["name"])):
            return
        S.remove(entry["id"])
        self._rebuild_grid()
        self._player_changed()

    def _open_folder(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        S.folder().mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(S.folder())))

    def _folder_changed(self) -> None:
        keep = self.selected if (self.selected == DEFAULT_ID or S.get(self.selected or "")) else None
        self._rebuild_grid()
        self._select(keep)

    # ── adding ──
    def _add_menu(self) -> None:
        menu = make_menu(self)
        menu.addAction(T("mc_skin_from_file", "From a file…")).triggered.connect(self._add_file)
        menu.addAction(T("mc_skin_from_player", "From a player's name…")).triggered.connect(self._add_player)
        menu.exec(self.add_btn.mapToGlobal(self.add_btn.rect().bottomLeft()))

    def _add_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, T("mc_skin_from_file", "From a file…"), str(Path.home()),
                                              T("mc_skin_files", "Skins (*.png)"))
        if not path:
            return
        data = Path(path).read_bytes()
        self._keep(data, Path(path).stem, None)

    def _add_player(self) -> None:
        name = ask_text(self, T("mc_skin_from_player", "From a player's name…"),
                        T("mc_skin_player_name", "Player name:"))
        if not name or not name.strip():
            return
        self._busy_text(T("mc_skin_fetching", "Fetching {name}'s skin…", name=name.strip()))
        # by_player_name answers (picture, arms, the player's exact name).
        tasks.run(self, S.by_player_name, name,
                  on_done=lambda r: (self._busy_text(""), self._keep(r[0], r[2], r[1])),
                  on_error=self._failed)

    def _keep(self, data: bytes, name: str, variant: str | None) -> None:
        image = load(data)
        problem = valid_skin(image)
        if problem:
            alert(self, T("mc_skin_add", "Add a skin…"), problem, kind="error")
            return
        variant = variant or ("slim" if looks_slim(image) else "classic")
        entry = S.add(data, name, variant)
        self._rebuild_grid()
        self._select(entry["id"])

    # ── wearing ──
    def _wear(self) -> None:
        if not self.selected:
            return
        kind, ident = self._target()
        skin_id = self.selected
        if kind == "offline":
            S.set_offline_skin(ident, None if skin_id == DEFAULT_ID else skin_id)
            self._player_changed()
            self._select(skin_id)
            self._busy_text(T("mc_skin_offline_done", "{name} wears it from the next launch.", name=ident))
            return
        entry = S.get(skin_id)
        self._busy_text(T("mc_skin_uploading", "Sending the skin to Minecraft…"))
        if skin_id == DEFAULT_ID:
            tasks.run(self, S.ms_reset, ident, on_done=lambda st: self._worn_ms(ident), on_error=self._failed)
        else:
            png = S.png_path(skin_id).read_bytes()
            tasks.run(self, S.ms_upload, ident, png, entry["variant"], on_done=lambda st: self._worn_ms(ident),
                      on_error=self._failed)

    def _worn_ms(self, account_id: str) -> None:
        self._busy_text(T("mc_skin_ms_done", "Done – it shows everywhere within a minute or so."))
        keep = self.selected
        self._player_changed()
        self.selected = keep

    def _cape_chosen(self, _index: int) -> None:
        kind, ident = self._target()
        if kind != "ms" or not self.capes:
            return
        cape_id = self.cape_combo.currentData() or None
        self._busy_text(T("mc_skin_cape_saving", "Changing the cape…"))
        tasks.run(self, S.ms_set_cape, ident, cape_id, on_done=lambda st: self._worn_ms(ident),
                  on_error=self._failed)

    # ── status ──
    def _busy_text(self, text: str) -> None:
        self._busy = 1 if text and text.endswith("…") else 0
        self.spinner.setVisible(bool(self._busy))
        self.status.setProperty("role", "muted")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(text)
        if hasattr(self, "wear_btn"):
            self.wear_btn.setEnabled(bool(self.selected) and self.selected != self.worn_id and not self._busy)

    def _failed(self, exc) -> None:
        self._busy = 0
        self.spinner.hide()
        self.status.setProperty("role", "error")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.status.setText(str(exc))
        self.wear_btn.setEnabled(bool(self.selected) and self.selected != self.worn_id)


def _ms_state(account_id: str) -> dict:
    """What a Microsoft account wears, with the images (worker side)."""
    state = S.ms_profile(account_id)
    out = {"capes": state["capes"], "variant": (state["skin"] or {}).get("variant", "classic")}
    if state["skin"] and state["skin"].get("url"):
        out["skin_png"] = S.download(state["skin"]["url"])
    active = next((c for c in state["capes"] if c["active"] and c.get("url")), None)
    if active:
        out["cape_png"] = S.download(active["url"])
    return out


def open_skins(ctl, parent, player: str | None = None) -> None:
    dialog = SkinsDialog(ctl, parent, player=player)
    dialog.exec()
    dialog.deleteLater()
