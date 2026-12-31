"""Keys, mouse and controller buttons, by the names their code writes into a game's settings."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QVBoxLayout

from playrax.api import tr
from playrax.api.ui import button, label

_K = Qt.Key
NAMES = {
    _K.Key_Space: "Space", _K.Key_Return: "Return", _K.Key_Enter: "Return", _K.Key_Tab: "Tab", _K.Key_Backspace: "Backspace",
    _K.Key_Shift: "Shift", _K.Key_Control: "Ctrl", _K.Key_Alt: "Alt", _K.Key_AltGr: "Alt", _K.Key_Up: "Up", _K.Key_Down: "Down",
    _K.Key_Left: "Left", _K.Key_Right: "Right", _K.Key_PageUp: "Page Up", _K.Key_PageDown: "Page Down", _K.Key_CapsLock: "Caps Lock",
    _K.Key_Minus: "Minus", _K.Key_Equal: "Equal", _K.Key_Semicolon: "Semicolon", _K.Key_Apostrophe: "Quote", _K.Key_Comma: "Comma",
    _K.Key_Period: "Period", _K.Key_Slash: "Slash", _K.Key_Backslash: "Backslash", _K.Key_BracketLeft: "BracketLeft",
    _K.Key_BracketRight: "BracketRight", _K.Key_QuoteLeft: "Backquote", _K.Key_Home: "Home", _K.Key_End: "End",
    _K.Key_Insert: "Insert", _K.Key_Delete: "Delete",
}
MOUSE = {Qt.MouseButton.LeftButton: "Mouse Left", Qt.MouseButton.MiddleButton: "Mouse Middle", Qt.MouseButton.RightButton: "Mouse Right",
         Qt.MouseButton.BackButton: "Mouse 4", Qt.MouseButton.ForwardButton: "Mouse 5"}
PAD = {"south": "A", "east": "B", "west": "X", "north": "Y", "l1": "LB", "r1": "RB", "l2": "LT", "r2": "RT", "l3": "LS", "r3": "RS",
       "view": "Back", "menu": "Start", "up": "D-Pad Up", "down": "D-Pad Down", "left": "D-Pad Left", "right": "D-Pad Right"}


def name_of(key: int, text: str = "") -> str:
    if _K.Key_A <= key <= _K.Key_Z:
        return chr(key)
    if _K.Key_0 <= key <= _K.Key_9:
        return chr(key)
    if _K.Key_F1 <= key <= _K.Key_F12:
        return f"F{key - _K.Key_F1 + 1}"
    if key in NAMES:
        return NAMES[key]
    return text.upper() if len(text) == 1 and text.strip() else ""


class Capture(QDialog):
    """Waits for the next key, button or wheel turn. Escape, or ten seconds of nothing, leaves it."""

    def __init__(self, api, action: str, pad: bool, parent=None):
        super().__init__(parent)
        self.name = ""
        self.pad = pad
        self.setWindowTitle(action)
        self.setMinimumSize(360, 160)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 16)
        lay.addWidget(label(action, "title", wrap=True))
        lay.addWidget(label(tr("recomp_press_any" if pad else "recomp_press_key"), "muted", wrap=True))
        lay.addStretch()
        cancel = button(tr("recomp_cancel"), on_click=self.reject)
        cancel.setFocusPolicy(Qt.FocusPolicy.NoFocus)      # so that Return and Space can be chosen
        lay.addWidget(cancel, alignment=Qt.AlignmentFlag.AlignRight)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        QTimer.singleShot(10000, self.reject)
        QTimer.singleShot(150, self.setFocus)
        if pad:
            api.ui.on_pad(self, self._pad)

    def _got(self, name: str) -> None:
        if name:
            self.name = name
            self.accept()

    def _pad(self, pressed: str) -> None:
        self._got(PAD.get(pressed, ""))

    def keyPressEvent(self, event):                       # noqa: N802 – Qt
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
        elif not event.isAutoRepeat():
            self._got(name_of(event.key(), event.text()))

    def mousePressEvent(self, event):                     # noqa: N802
        self._got(MOUSE.get(event.button(), ""))

    def wheelEvent(self, event):                          # noqa: N802
        turn = event.angleDelta().y()
        if turn:
            self._got("Wheel Up" if turn > 0 else "Wheel Down")

    def event(self, event):
        # Tab would move the focus before keyPressEvent hears of it.
        if event.type() == event.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self._got("Tab")
            return True
        return super().event(event)
