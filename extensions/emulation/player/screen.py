"""The window a game is in: its picture, and the few words that lie over it."""

from __future__ import annotations

import ctypes as C

from PySide6.QtCore import QByteArray, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QOpenGLContext, QPainter, QPainterPath, QSurface, QSurfaceFormat, QWindow
from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat, QOpenGLPaintDevice, QOpenGLTextureBlitter

from libretro import HW_OPENGL, HW_OPENGL_CORE, HW_OPENGLES2, HW_OPENGLES3, HW_OPENGLES_VERSION, PIXEL_565, PIXEL_XRGB

GL_TEXTURE_2D, GL_NEAREST, GL_LINEAR, GL_MIN, GL_MAG = 0x0DE1, 0x2600, 0x2601, 0x2801, 0x2800
GL_COLOR_BUFFER, GL_DEPTH_BUFFER, GL_STENCIL_BUFFER = 0x4000, 0x100, 0x400
GL_BLEND, GL_CULL, GL_DEPTH_TEST, GL_STENCIL_TEST, GL_SCISSOR, GL_DITHER = 0x0BE2, 0x0B44, 0x0B71, 0x0B90, 0x0C11, 0x0BD0

#: How the picture can be made larger.
FILTERS = ("sharp", "smooth", "lines")


def surface_format(kind: int = 0, major: int = 0, minor: int = 0) -> QSurfaceFormat:
    """What kind of OpenGL a core asked for. Without one asking, what Qt paints with."""
    fmt = QSurfaceFormat()
    fmt.setSwapInterval(0)                                  # the game is paced by its sound, not by the screen
    if kind in (HW_OPENGLES2, HW_OPENGLES3, HW_OPENGLES_VERSION):
        fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGLES)
        fmt.setVersion(2 if kind == HW_OPENGLES2 else major or 3, 0 if kind != HW_OPENGLES_VERSION else minor)
        return fmt
    fmt.setRenderableType(QSurfaceFormat.RenderableType.OpenGL)
    if kind == HW_OPENGL:
        fmt.setVersion(max(3, major), minor)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CompatibilityProfile)
    else:
        fmt.setVersion(*max((major, minor), (3, 3)))
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    return fmt


class Screen(QWindow):
    """Draws what it is given. ``owner`` is told about keys, the mouse and being closed."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setSurfaceType(QSurface.SurfaceType.OpenGLSurface)
        self.context: QOpenGLContext | None = None          # what the window is drawn with
        self.core_context: QOpenGLContext | None = None     # and what a core that uses the card draws with
        self.fbo: QOpenGLFramebufferObject | None = None
        self.blitter: QOpenGLTextureBlitter | None = None
        self.paint_device: QOpenGLPaintDevice | None = None
        self.hw = None                                      # what the core asked for, where it draws with the card itself
        self.image: QImage | None = None                    # the last picture of one that does not
        self._held = b""
        self.size_of_frame = (320, 240)
        self.frame_is_hw = False
        self.filter = "sharp"
        self.integer = False
        self.turned = 0                                     # quarter turns, anticlockwise

    # ── OpenGL ───────────────────────────────────────────────────────────
    def begin(self, kind: int = 0, major: int = 0, minor: int = 0) -> bool:
        """Make the window's OpenGL. A ``kind`` is a core asking for one of its own.

        The two are kept apart, sharing only the picture: a core leaves its state
        lying about and counts on finding it there again, and drawing the window
        over it made some of them read from nowhere and fall over.
        """
        if self.context is None:
            fmt = surface_format(kind, major, minor)
            self.setFormat(fmt)
            self.create()
            context = QOpenGLContext(self)
            context.setFormat(fmt)
            if not context.create() or not context.makeCurrent(self):
                return False
            self.context = context
        if kind and self.core_context is None:
            core = QOpenGLContext(self)
            core.setFormat(surface_format(kind, major, minor))
            core.setShareContext(self.context)
            if not core.create() or not core.makeCurrent(self):
                return False
            self.core_context = core
        return True

    def current(self) -> bool:
        """Make the context the core runs in the current one."""
        context = self.core_context or self.context
        return context is not None and context.makeCurrent(self)

    def _ours(self) -> bool:
        return self.context is not None and self.context.makeCurrent(self)

    def proc(self, name: bytes) -> int:
        context = self.core_context or self.context
        found = context.getProcAddress(QByteArray(name)) if context is not None else None
        return int(found) if found else 0

    def make_target(self, width: int, height: int, depth: bool, stencil: bool) -> None:
        """Where a core that draws with the graphics card draws to."""
        self.current()
        fmt = QOpenGLFramebufferObjectFormat()
        if stencil:
            fmt.setAttachment(QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
        elif depth:
            fmt.setAttachment(QOpenGLFramebufferObject.Attachment.Depth)
        width, height = max(width, 64), max(height, 64)
        if self.fbo is None or self.fbo.width() < width or self.fbo.height() < height:
            self.fbo = QOpenGLFramebufferObject(QSize(width, height), fmt)

    def framebuffer(self) -> int:
        return self.fbo.handle() if self.fbo is not None else 0

    def bind_target(self) -> None:
        """Before the core draws: its context, with the place it draws to bound."""
        if self.current():
            (self.core_context or self.context).functions().glBindFramebuffer(0x8D40, self.framebuffer())

    # ── what came from the core ──────────────────────────────────────────
    def take(self, data: int, width: int, height: int, pitch: int, pixel: int) -> None:
        fmt = QImage.Format.Format_RGB32 if pixel == PIXEL_XRGB else QImage.Format.Format_RGB16 if pixel == PIXEL_565 else QImage.Format.Format_RGB555
        self._held = C.string_at(data, pitch * (height - 1) + width * (4 if pixel == PIXEL_XRGB else 2)).ljust(pitch * height, b"\0")
        self.image = QImage(self._held, width, height, pitch, fmt)
        self.size_of_frame, self.frame_is_hw = (width, height), False

    def take_hw(self, width: int, height: int) -> None:
        self.size_of_frame, self.frame_is_hw = (width, height), True

    def picture(self) -> QImage:
        """The frame as it stands, at its own size: for a save state's little picture, and for screenshots."""
        width, height = self.size_of_frame
        if self.frame_is_hw and self.fbo is not None and self._ours():
            # Copied in the window's own context: reading in the core's would trip over what it left set.
            copy = QOpenGLFramebufferObject(QSize(width, height))
            copy.bind()
            gl = self.context.functions()
            gl.glViewport(0, 0, width, height)
            self._blit(gl, QRectF(0, 0, width, height), 1.0, QSize(width, height), turned=0)
            image = copy.toImage().convertToFormat(QImage.Format.Format_RGB32)
            copy.release()
        else:
            image = self.image.copy() if self.image is not None else QImage()
        if self.turned and not image.isNull():
            from PySide6.QtGui import QTransform
            image = image.transformed(QTransform().rotate(-90 * self.turned))
        return image

    def place(self, aspect: float) -> QRectF:
        """Where the picture goes, in the window's own units."""
        width, height = self.size_of_frame
        wide, high = float(self.width()), float(self.height())
        shape = aspect if aspect > 0 else width / max(1, height)
        if self.turned % 2:
            shape, width, height = 1 / shape, height, width
        if self.integer:
            ratio = self.devicePixelRatio()
            times = max(1, int(min(high * ratio / height, wide * ratio / (height * shape))))
            h = height * times / ratio
        else:
            h = min(high, wide / shape)
        w = h * shape
        return QRectF(round((wide - w) / 2), round((high - h) / 2), round(w), round(h))

    # ── drawing ──────────────────────────────────────────────────────────
    def present(self, aspect: float, over=None) -> None:
        """Draw the last frame, and ``over(painter, rect of the game)`` on top."""
        if not self.isExposed() or not self._ours():
            return
        gl = self.context.functions()
        ratio = self.devicePixelRatio()
        whole = QSize(round(self.width() * ratio), round(self.height() * ratio))
        QOpenGLFramebufferObject.bindDefault()
        gl.glViewport(0, 0, whole.width(), whole.height())
        gl.glClearColor(0.0, 0.0, 0.0, 1.0)
        gl.glClear(GL_COLOR_BUFFER | GL_DEPTH_BUFFER | GL_STENCIL_BUFFER)
        rect = self.place(aspect)
        if self.frame_is_hw and self.fbo is not None:
            self._blit(gl, rect, ratio, whole)
        if self.paint_device is None:
            self.paint_device = QOpenGLPaintDevice()
        self.paint_device.setSize(whole)
        self.paint_device.setDevicePixelRatio(ratio)
        p = QPainter(self.paint_device)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.filter == "smooth")
        if not self.frame_is_hw and self.image is not None:
            if self.turned:
                p.save()
                p.translate(rect.center())
                p.rotate(-90 * self.turned)
                w, h = (rect.height(), rect.width()) if self.turned % 2 else (rect.width(), rect.height())
                p.drawImage(QRectF(-w / 2, -h / 2, w, h), self.image)
                p.restore()
            else:
                p.drawImage(rect, self.image)
        if self.filter == "lines":
            self._lines(p, rect)
        if over is not None:
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            over(p, rect)
        p.end()
        self.context.swapBuffers(self)

    def _blit(self, gl, rect: QRectF, ratio: float, whole: QSize, turned: int | None = None) -> None:
        if self.blitter is None:
            self.blitter = QOpenGLTextureBlitter()
            self.blitter.create()
        width, height = self.size_of_frame
        texture = self.fbo.texture()
        gl.glBindTexture(GL_TEXTURE_2D, texture)
        how = GL_LINEAR if self.filter == "smooth" else GL_NEAREST
        gl.glTexParameteri(GL_TEXTURE_2D, GL_MIN, how)
        gl.glTexParameteri(GL_TEXTURE_2D, GL_MAG, how)
        bottom = bool(self.hw and self.hw.bottom_left_origin)
        # The part of the texture that holds the frame: its lower left corner
        # where the core draws from the bottom up, its first rows otherwise.
        size = self.fbo.size()
        part = QRectF(0, 0 if bottom else size.height() - height, width, height)
        origin = QOpenGLTextureBlitter.Origin.OriginBottomLeft if bottom else QOpenGLTextureBlitter.Origin.OriginTopLeft
        source = QOpenGLTextureBlitter.sourceTransform(part, size, origin)
        target = QRectF(rect.x() * ratio, rect.y() * ratio, rect.width() * ratio, rect.height() * ratio)
        view = QRect(0, 0, whole.width(), whole.height())
        where = QOpenGLTextureBlitter.targetTransform(target, view)
        turned = self.turned if turned is None else turned
        if turned:
            where.rotate(90 * turned, 0, 0, 1)
        self.blitter.bind()
        self.blitter.blit(texture, where, source)
        self.blitter.release()

    def _lines(self, p: QPainter, rect: QRectF) -> None:
        """A dark line under each line of the picture, as on the tubes these were made for."""
        height = self.size_of_frame[1]
        step = rect.height() / max(1, height)
        if step < 2.5 or height > 600:
            return
        dark = QColor(0, 0, 0, 90)
        for n in range(height):
            p.fillRect(QRectF(rect.x(), rect.y() + n * step + step * 0.62, rect.width(), step * 0.38), dark)

    def release(self) -> None:
        if self.current():
            self.fbo = None
        if self._ours() and self.blitter is not None:
            self.blitter.destroy()
            self.blitter = None

    # ── what is done to the window ───────────────────────────────────────
    def keyPressEvent(self, e):                                  # noqa: N802 – Qt
        self.owner.key(e, True)

    def keyReleaseEvent(self, e):                                # noqa: N802
        self.owner.key(e, False)

    def mouseMoveEvent(self, e):                                 # noqa: N802
        self.owner.mouse(e.position(), None, False)

    def mousePressEvent(self, e):                                # noqa: N802
        self.owner.mouse(e.position(), e.button(), True)

    def mouseReleaseEvent(self, e):                              # noqa: N802
        self.owner.mouse(e.position(), e.button(), False)

    def mouseDoubleClickEvent(self, e):                          # noqa: N802
        self.owner.mouse(e.position(), e.button(), True, double=True)

    def closeEvent(self, e):                                     # noqa: N802
        self.owner.quit()
        e.accept()

    def exposeEvent(self, e):                                    # noqa: N802
        self.owner.exposed()

    def resizeEvent(self, e):                                    # noqa: N802
        self.owner.exposed()


class Look:
    """The colours of Playrax's theme, for what is drawn over a game."""

    def __init__(self, colours: dict):
        self.colours = colours

    def c(self, name: str, alpha: float = 1.0) -> QColor:
        colour = QColor(self.colours.get(name) or {"base": "#14151a", "surface": "#1c1e25", "text": "#f2f2f4", "text_muted": "#a9abb6", "accent": "#7c8cff"}.get(name, "#ffffff"))
        colour.setAlphaF(alpha)
        return colour

    def font(self, size: float, bold: bool = False) -> QFont:
        font = QFont(self.colours.get("font") or "Sans Serif")
        font.setPixelSize(max(9, round(size)))
        font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        return font

    def words(self, p: QPainter, text: str, at: QPointF, size: float, alpha: float = 1.0) -> None:
        """A few words on a dark ground, their lower left corner at ``at``."""
        p.setFont(self.font(size, True))
        measure = QFontMetrics(p.font())
        box = QRectF(at.x(), at.y() - measure.height() - size, measure.horizontalAdvance(text) + size * 1.8, measure.height() + size)
        shape = QPainterPath()
        shape.addRoundedRect(box, size * 0.55, size * 0.55)
        p.fillPath(shape, self.c("base", 0.86 * alpha))
        p.setPen(self.c("text", alpha))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def menu(self, p: QPainter, area: QRectF, title: str, rows: list[str], at: int, unit: float) -> None:
        """The player's own short menu, for where Playrax's cannot be laid over the game."""
        p.fillRect(area, self.c("base", 0.72))
        high = unit * 2.5
        box = QRectF(area.center().x() - unit * 12, area.center().y() - (len(rows) + 1.4) * high / 2, unit * 24, (len(rows) + 1.4) * high)
        shape = QPainterPath()
        shape.addRoundedRect(box, unit, unit)
        p.fillPath(shape, self.c("surface", 0.97))
        p.setFont(self.font(unit * 1.15, True))
        p.setPen(self.c("text_muted"))
        p.drawText(QRectF(box.x(), box.y() + unit * 0.4, box.width(), high), Qt.AlignmentFlag.AlignCenter,
                   QFontMetrics(p.font()).elidedText(title, Qt.TextElideMode.ElideRight, round(box.width() - unit * 2)))
        p.setFont(self.font(unit * 1.2))
        for i, row in enumerate(rows):
            line = QRectF(box.x() + unit * 0.6, box.y() + (i + 1.2) * high, box.width() - unit * 1.2, high - unit * 0.3)
            if i == at:
                chosen = QPainterPath()
                chosen.addRoundedRect(line, unit * 0.6, unit * 0.6)
                p.fillPath(chosen, self.c("accent"))
            p.setPen(self.c("base" if i == at else "text"))
            p.drawText(line, Qt.AlignmentFlag.AlignCenter, row)


__all__ = ["FILTERS", "Look", "Screen", "surface_format", "HW_OPENGL_CORE"]
