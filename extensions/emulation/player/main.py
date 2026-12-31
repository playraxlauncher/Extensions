"""Playrax's own player for a game of a console or an old computer.

It is a program of its own, so that a core that falls over takes nothing with
it, and Playrax sees it like any other game. It is given one file that says
what to play and how (see ``Job``), and talks to Playrax over a socket while
the game runs: Playrax's menu over the game is the menu of this one too.

    python main.py job.json
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from PySide6.QtCore import QEvent, QObject, QPointF, Qt, QTimer                   # noqa: E402
from PySide6.QtGui import QCursor, QGuiApplication, QIcon                          # noqa: E402
from PySide6.QtNetwork import QLocalServer                                         # noqa: E402

import libretro                                                                     # noqa: E402
import sdl                                                                          # noqa: E402
from libretro import ANALOG, JOYPAD, KEYBOARD, MASK, MOUSE, POINTER                 # noqa: E402
from screen import FILTERS, Look, Screen                                            # noqa: E402

#: ``RETRO_DEVICE_ID_JOYPAD_*`` in its order, by what the button is called on a modern controller.
JOYPAD_IDS = ("b", "y", "select", "start", "up", "down", "left", "right", "a", "x", "l", "r", "l2", "r2", "l3", "r3")
#: Which button of the controller each of the console's is, unless somebody says otherwise. The console's B is the lowest one, as on a Super Nintendo.
PAD_MAP = {"b": "south", "a": "east", "y": "west", "x": "north", "select": "view", "start": "menu", "up": "up", "down": "down", "left": "left",
           "right": "right", "l": "l1", "r": "r1", "l2": "l2", "r2": "r2", "l3": "l3", "r3": "r3"}
KEY_MAP = {"up": [Qt.Key.Key_Up], "down": [Qt.Key.Key_Down], "left": [Qt.Key.Key_Left], "right": [Qt.Key.Key_Right],
           "b": [Qt.Key.Key_Z], "a": [Qt.Key.Key_X], "y": [Qt.Key.Key_A], "x": [Qt.Key.Key_S], "start": [Qt.Key.Key_Return, Qt.Key.Key_Enter],
           "select": [Qt.Key.Key_Backspace, Qt.Key.Key_Shift], "l": [Qt.Key.Key_Q], "r": [Qt.Key.Key_W], "l2": [Qt.Key.Key_E], "r2": [Qt.Key.Key_R]}
#: The left stick on the keyboard, for consoles that have one.
STICK_KEYS = {Qt.Key.Key_J: ("lx", -1.0), Qt.Key.Key_L: ("lx", 1.0), Qt.Key.Key_I: ("ly", -1.0), Qt.Key.Key_K: ("ly", 1.0)}
#: ``retro_key`` of the keys that have no letter.
RETRO_KEYS = {Qt.Key.Key_Backspace: 8, Qt.Key.Key_Tab: 9, Qt.Key.Key_Return: 13, Qt.Key.Key_Pause: 19, Qt.Key.Key_Escape: 27, Qt.Key.Key_Space: 32,
              Qt.Key.Key_Delete: 127, Qt.Key.Key_Up: 273, Qt.Key.Key_Down: 274, Qt.Key.Key_Right: 275, Qt.Key.Key_Left: 276, Qt.Key.Key_Insert: 277,
              Qt.Key.Key_Home: 278, Qt.Key.Key_End: 279, Qt.Key.Key_PageUp: 280, Qt.Key.Key_PageDown: 281, Qt.Key.Key_Shift: 304,
              Qt.Key.Key_Control: 306, Qt.Key.Key_Alt: 308, Qt.Key.Key_CapsLock: 301, Qt.Key.Key_Enter: 271,
              **{getattr(Qt.Key, f"Key_F{n}"): 281 + n for n in range(1, 13)}}
SLOTS = 8
#: How much sound is kept waiting, in seconds: less and it crackles, more and a press is heard late.
AHEAD = 0.064


class Job:
    """What the player was asked to do, out of the file it was given."""

    def __init__(self, said: dict):
        self.core = Path(said["core"])
        self.content = Path(said["content"])
        self.system = Path(said["system"])                  # where a console's own files are
        self.saves = Path(said["saves"])                    # this game's own
        self.states = Path(said["states"])
        self.shots = Path(said.get("shots") or said["states"])
        self.title = str(said.get("title") or self.content.stem)
        self.options = {str(k): str(v) for k, v in (said.get("options") or {}).items()}
        self.video = dict(said.get("video") or {})
        self.full_screen = bool(said.get("full_screen", True))
        self.socket = str(said.get("socket") or "")
        self.colours = dict(said.get("colours") or {})
        self.words = dict(said.get("words") or {})
        self.mute = bool(said.get("mute"))
        self.computer = bool(said.get("computer"))          # its games want a keyboard: the keys go to it
        self.stick_is_cross = bool(said.get("stick_is_cross"))
        self.pointer = bool(said.get("pointer"))
        self.buttons = {**PAD_MAP, **(said.get("buttons") or {})}
        self.resume = bool(said.get("resume"))
        self.save_name = str(said.get("save_name") or self.content.stem)   # what the game's own save is filed under
        self.pause_away = bool(said.get("pause_away", True))              # it waits while somebody is elsewhere
        self.language = str(said.get("language") or "en")
        self.screen = str(said.get("screen") or "")


class Player(QObject):
    """One game, from the first frame to the last."""

    def __init__(self, job: Job):
        super().__init__()
        self.job = job
        self.look = Look(job.colours)
        self.screen = Screen(self)
        self.screen.filter = job.video.get("filter") if job.video.get("filter") in FILTERS else "sharp"
        self.screen.integer = bool(job.video.get("integer"))
        self.sdl = sdl.load()
        self.pads = sdl.Pads(self.sdl)
        self.sound = None
        self.core: libretro.Core | None = None
        self.failed = ""
        self.paused = False
        self.fast = False
        self.slot = 0
        self.disk_count = 0
        self.keys: set = set()
        self.pad_state: list = []
        self.mouse_at, self.mouse_moved, self.mouse_down = QPointF(0, 0), QPointF(0, 0), set()
        self.note, self.note_until = "", 0.0
        self.menu_at = -1                                   # the row of the player's own menu, or -1 while it is shut
        self.menu_asked = 0.0
        self.held_since = 0.0
        self.pressed_before: set = set()
        self.done = False
        self.clients: list = []
        self.server: QLocalServer | None = None
        self.next_frame = time.monotonic()
        self.saved_memory: dict[str, bytes] = {}
        self.memory_looked = time.monotonic()
        self._last_present = 0.0
        self.pads_read = 0.0
        self.away_since, self._seen_active, self._waiting = 0.0, False, False
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)

    def word(self, key: str, default: str) -> str:
        return str(self.job.words.get(key) or default)

    # ── starting ─────────────────────────────────────────────────────────
    def start(self) -> None:
        job = self.job
        for folder in (job.system, job.saves, job.states, job.shots):
            folder.mkdir(parents=True, exist_ok=True)
        self.screen.setTitle(job.title)
        self.listen()
        try:
            core = self.core = libretro.Core(job.core, self, system=job.system, saves=job.saves, chosen=job.options, language=job.language)
            if not job.content.exists():
                raise OSError(self.word("gone", "The game file is not there."))
            if not core.load(job.content):
                raise OSError(self.word("refused", "The emulator could not open this game. The file may be damaged, or something it needs is missing."))
            geometry = core.av.geometry
            if core.hw is None:
                if not self.screen.begin():
                    raise OSError(self.word("no_gl", "The graphics card could not be used."))
            else:
                self.screen.hw = core.hw
                self.screen.current()
                self.screen.make_target(geometry.max_width, geometry.max_height, core.hw.depth, core.hw.stencil)
                if core.hw.context_reset:
                    import ctypes
                    ctypes.CFUNCTYPE(None)(core.hw.context_reset)()
        except (OSError, AttributeError, KeyError, ValueError) as exc:
            print(f"player: {type(exc).__name__}: {exc}", file=sys.stderr)
            self.failed = str(exc) or self.word("refused", "The emulator could not open this game.")
            if not self.screen.begin():
                sys.exit(1)
            self.show()
            self.timer.start(50)
            return
        self.screen.turned = core.rotation % 4
        rate = core.av.timing.sample_rate
        self.sound = sdl.Sound(None if job.mute else self.sdl, rate)
        for port in range(2):
            core.plug(port)
        self.read_memory()
        if job.resume:
            auto = job.states / "auto.state"
            if auto.is_file():
                self._pending_resume = auto
        self.show()
        self.next_frame = time.monotonic()
        self.timer.start(1)

    def show(self) -> None:
        screens = QGuiApplication.screens()
        there = next((s for s in screens if s.name() == self.job.screen), None)
        if there is None:
            there = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self.screen.setScreen(there)
        height = 720 if self.core is None or not self.core.loaded else max(480, min(960, self.core.av.geometry.base_height * 3))
        self.screen.resize(round(height * 4 / 3), height)
        if self.job.full_screen:
            self.screen.showFullScreen()
        else:
            self.screen.show()
        self.screen.requestActivate()

    # ── the game goes on ─────────────────────────────────────────────────
    def tick(self) -> None:
        if self.done:
            return
        now = time.monotonic()
        core = self.core
        if now - self.pads_read > 0.008:                     # often enough for a press to be seen in the next frame
            self.pads_read = now
            self.pad_state = self.pads.read()
            self.watch_buttons(now)
        if self.menu_asked and now - self.menu_asked > 0.5:   # nobody answered: the player's own menu will do
            self.menu_asked = 0.0
            self.open_own_menu()
        if core is None or not core.loaded or self.failed or self.paused or self.away(now) or self.menu_at >= 0:
            self.next_frame = now
            if now - self._last_present > 0.05:
                self.present()
            return
        fps = core.av.timing.fps or 60.0
        # A little faster or slower, to keep as much sound waiting as there should be.
        if self.sound.stream:
            fps *= 1 + max(-0.006, min(0.006, (AHEAD - self.sound.waiting()) * 0.12))
        ran = 0
        if self.fast:
            if now >= self.next_frame:
                self.next_frame = now + 1 / fps
                for _ in range(4):
                    self.run_frame()
                    ran += 1
        else:
            while now >= self.next_frame and ran < 3:
                self.run_frame()
                self.next_frame += 1 / fps
                ran += 1
            if now - self.next_frame > 0.1:                   # fell far behind (a slow moment): start counting again
                self.next_frame = now
        if ran:
            pending = getattr(self, "_pending_resume", None)
            if pending is not None:
                self._pending_resume = None
                self.restore(pending)
            self.present()
        if now - self.memory_looked > 5:
            self.memory_looked = now
            self.write_memory()

    def away(self, now: float) -> bool:
        """Whether somebody has been at another window for a moment, and the game waits for them."""
        if not self.job.pause_away or self.screen.isActive():
            self._seen_active = self._seen_active or self.screen.isActive()
            self.away_since = 0.0
            waiting = False
        else:
            self.away_since = self.away_since or now
            waiting = self._seen_active and now - self.away_since > 0.3   # a window that never had the keys is not left
        if waiting != self._waiting:
            self._waiting = waiting
            self.quiet(waiting or self.paused or self.menu_at >= 0)
        return waiting

    def run_frame(self) -> None:
        core = self.core
        if core.hw is not None:
            self.screen.bind_target()
        core.run()
        self.mouse_moved = QPointF(0, 0)

    def present(self) -> None:
        self._last_present = time.monotonic()
        aspect = 0.0
        if self.core is not None and self.core.loaded:
            geometry = self.core.av.geometry
            aspect = geometry.aspect_ratio if geometry.aspect_ratio > 0 else geometry.base_width / max(1, geometry.base_height)
        self.screen.present(aspect, self.over)

    def over(self, p, rect) -> None:
        unit = max(10.0, min(self.screen.height(), self.screen.width()) / 48)
        area = p.viewport()
        ratio = self.screen.devicePixelRatio()
        width, height = area.width() / ratio, area.height() / ratio
        if self.failed:
            from PySide6.QtCore import QRectF
            p.fillRect(QRectF(0, 0, width, height), self.look.c("base"))
            p.setFont(self.look.font(unit * 1.6, True))
            p.setPen(self.look.c("text"))
            p.drawText(QRectF(unit * 4, height * 0.22, width - unit * 8, unit * 4), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.job.title)
            p.setFont(self.look.font(unit * 1.15))
            p.setPen(self.look.c("text_muted"))
            p.drawText(QRectF(unit * 6, height * 0.36, width - unit * 12, height * 0.3), Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap, self.failed)
            p.drawText(QRectF(unit * 4, height * 0.75, width - unit * 8, unit * 3), Qt.AlignmentFlag.AlignCenter, self.word("close_hint", "Press Escape, or any button, to close."))
            return
        if self.note and time.monotonic() < self.note_until:
            self.look.words(p, self.note, QPointF(unit, height - unit), unit)
        if self.fast:
            self.look.words(p, "▶▶", QPointF(width - unit * 4.5, unit * 3), unit)
        if self.menu_at >= 0:
            from PySide6.QtCore import QRectF
            self.look.menu(p, QRectF(0, 0, width, height), self.job.title, [name for name, _run in self.own_rows()], self.menu_at, unit)
        elif self.paused:
            self.look.words(p, self.word("paused", "Paused"), QPointF(unit, unit * 3), unit)

    def say(self, text: str, seconds: float = 2.5) -> None:
        self.note, self.note_until = text, time.monotonic() + seconds

    def message(self, text: str, seconds: float) -> None:
        if text:
            self.say(text, max(1.5, min(seconds, 6.0)))

    def exposed(self) -> None:
        if not self.done and self.screen.context is not None:
            QTimer.singleShot(0, self.present)

    # ── what the core asks of the player ─────────────────────────────────
    def video(self, data, width: int, height: int, pitch: int) -> None:
        if data is None or not width or not height:
            return                                            # the same picture once more
        if data == libretro.HW_FRAME:
            self.screen.take_hw(width, height)
        else:
            self.screen.take(data, width, height, pitch, self.core.pixel)

    def audio(self, data: bytes) -> None:
        if self.sound is not None and not self.fast:
            self.sound.play(data)

    def hardware(self, request) -> bool:
        return self.screen.begin(request.context_type, request.version_major, request.version_minor)

    def proc(self, name: bytes) -> int:
        return self.screen.proc(name)

    def framebuffer(self) -> int:
        return self.screen.framebuffer()

    def resized(self, rebuild: bool) -> None:
        core = self.core
        if core is None:
            return
        if rebuild and core.hw is not None and self.screen.fbo is not None:
            geometry = core.av.geometry
            self.screen.make_target(geometry.max_width, geometry.max_height, core.hw.depth, core.hw.stencil)
        if rebuild and self.sound is not None and abs(core.av.timing.sample_rate - self.sound.rate) > 1:
            self.sound.close()
            self.sound = sdl.Sound(None if self.job.mute else self.sdl, core.av.timing.sample_rate)

    def rumble(self, port: int, strong: bool, strength: int) -> bool:
        return self.pads.rumble(port, strong, strength)

    def shutdown(self) -> None:
        QTimer.singleShot(0, self.quit)

    def poll(self) -> None:
        pass

    def _held(self, port: int, name: str) -> float:
        """How far one of the console's buttons is pressed, from 0 to 1."""
        out = 0.0
        if port < len(self.pad_state):
            held, sticks = self.pad_state[port]
            button = self.job.buttons.get(name, "")
            if button in ("l2", "r2"):
                out = sticks.get(button, 0.0)
                out = out if out > 0.25 else 0.0
            elif button in held:
                out = 1.0
            if self.job.stick_is_cross and name in ("up", "down", "left", "right"):
                x, y = sticks.get("lx", 0.0), sticks.get("ly", 0.0)
                if {"up": y < -0.5, "down": y > 0.5, "left": x < -0.5, "right": x > 0.5}[name]:
                    out = 1.0
        if port == 0 and not self.job.computer and any(k in self.keys for k in KEY_MAP.get(name, ())):
            out = 1.0
        return out

    def input(self, port: int, device: int, index: int, wanted: int) -> int:
        kind = device & 0xFF
        if kind == JOYPAD:
            if wanted == MASK:
                mask = sum(1 << i for i, name in enumerate(JOYPAD_IDS) if self._held(port, name) > 0.5)
                return mask - 0x10000 if mask >= 0x8000 else mask
            return int(wanted < len(JOYPAD_IDS) and self._held(port, JOYPAD_IDS[wanted]) > 0.5)
        if kind == ANALOG:
            if index == 2:                                    # a button that knows how far it is down
                return int(self._held(port, JOYPAD_IDS[wanted]) * 32767) if wanted < len(JOYPAD_IDS) else 0
            axis = ("lx", "ly", "rx", "ry")[index * 2 + wanted] if index < 2 and wanted < 2 else ""
            value = self.pad_state[port][1].get(axis, 0.0) if port < len(self.pad_state) else 0.0
            if port == 0 and not self.job.computer and index == 0:
                for key, (name, way) in STICK_KEYS.items():
                    if name == axis and key in self.keys:
                        value = way
            return int(max(-1.0, min(1.0, value)) * 32767)
        if kind == MOUSE and port == 0:
            if wanted in (0, 1):
                return int(max(-32767, min(32767, self.mouse_moved.x() if wanted == 0 else self.mouse_moved.y())))
            button = {2: Qt.MouseButton.LeftButton, 3: Qt.MouseButton.RightButton, 6: Qt.MouseButton.MiddleButton}.get(wanted)
            return int(button in self.mouse_down)
        if kind == KEYBOARD:
            return int(any(self.retro_key(k) == wanted for k in self.keys))
        if kind == POINTER and port == 0:
            if index:
                return 0
            x, y, inside = self.pointer_at()
            if wanted == 0:
                return x
            if wanted == 1:
                return y
            if wanted == 2:
                return int(inside and Qt.MouseButton.LeftButton in self.mouse_down)
            return int(Qt.MouseButton.LeftButton in self.mouse_down) if wanted == 3 else 0
        return 0

    def pointer_at(self) -> tuple[int, int, bool]:
        if self.core is None:
            return 0, 0, False
        geometry = self.core.av.geometry
        rect = self.screen.place(geometry.aspect_ratio if geometry.aspect_ratio > 0 else geometry.base_width / max(1, geometry.base_height))
        fx = (self.mouse_at.x() - rect.x()) / max(1.0, rect.width())
        fy = (self.mouse_at.y() - rect.y()) / max(1.0, rect.height())
        return (int(max(-1.0, min(1.0, fx * 2 - 1)) * 32767), int(max(-1.0, min(1.0, fy * 2 - 1)) * 32767), 0 <= fx <= 1 and 0 <= fy <= 1)

    # ── the keyboard and the mouse ───────────────────────────────────────
    @staticmethod
    def retro_key(key) -> int:
        found = RETRO_KEYS.get(key)
        if found is not None:
            return found
        number = int(key)
        if 0x41 <= number <= 0x5A:
            return number + 32                               # RETROK_a and on
        return number if 0x20 <= number < 0x7F else 0

    def key(self, event, down: bool) -> None:
        key = Qt.Key(event.key())
        if event.isAutoRepeat() and not self.job.computer:
            return
        if down and self.failed:
            self.quit()
            return
        if down and self.menu_at >= 0:
            self.menu_key(key)
            return
        if down and key == Qt.Key.Key_F12:
            self.ask_menu()
            return
        if down and key == Qt.Key.Key_F11:
            self.screen.showNormal() if self.screen.visibility() == self.screen.Visibility.FullScreen else self.screen.showFullScreen()
            return
        if not self.job.computer and down:
            run = {Qt.Key.Key_Escape: self.ask_menu, Qt.Key.Key_F1: self.ask_menu, Qt.Key.Key_F2: self.save_state, Qt.Key.Key_F4: self.load_state,
                   Qt.Key.Key_F6: lambda: self.pick_slot(-1), Qt.Key.Key_F7: lambda: self.pick_slot(1), Qt.Key.Key_F8: self.screenshot,
                   Qt.Key.Key_F9: lambda: self.set_fast(not self.fast)}.get(key)
            if run is not None:
                run()
                return
        self.keys.add(key) if down else self.keys.discard(key)
        if self.core is not None and self.core.keyboard is not None and not self.paused:
            code = self.retro_key(key)
            text = event.text()
            if code:
                mods = event.modifiers()
                held = (1 if mods & Qt.KeyboardModifier.ShiftModifier else 0) | (2 if mods & Qt.KeyboardModifier.ControlModifier else 0) | (4 if mods & Qt.KeyboardModifier.AltModifier else 0)
                self.core.keyboard(down, code, ord(text[0]) if text else 0, held)

    def mouse(self, at, button, down: bool, double: bool = False) -> None:
        self.mouse_moved += at - self.mouse_at
        self.mouse_at = QPointF(at)
        if button is not None:
            self.mouse_down.add(button) if down else self.mouse_down.discard(button)
            if double and not self.job.pointer and not self.job.computer:
                self.screen.showNormal() if self.screen.visibility() == self.screen.Visibility.FullScreen else self.screen.showFullScreen()
        self.screen.setCursor(Qt.CursorShape.ArrowCursor)
        self._hide_cursor_later()

    def _hide_cursor_later(self) -> None:
        if self.job.pointer or self.job.computer:
            return
        if not hasattr(self, "_cursor"):
            self._cursor = QTimer(self)
            self._cursor.setSingleShot(True)
            self._cursor.timeout.connect(lambda: self.screen.setCursor(Qt.CursorShape.BlankCursor))
        self._cursor.start(2000)

    # ── buttons the player answers to itself ─────────────────────────────
    def watch_buttons(self, now: float) -> None:
        held = set()
        for buttons, sticks in self.pad_state[:1]:
            held |= buttons
        fresh = held - self.pressed_before
        self.pressed_before = held
        if self.failed and fresh:
            self.quit()
            return
        if self.menu_at >= 0:
            for button in fresh:
                self.menu_key({"up": Qt.Key.Key_Up, "down": Qt.Key.Key_Down, "south": Qt.Key.Key_Return, "east": Qt.Key.Key_Escape}.get(button))
            return
        # Select and Start held together is what has always meant "out of here".
        if {"view", "menu"} <= held:
            if not self.held_since:
                self.held_since = now
            elif now - self.held_since > 0.6:
                self.held_since = now + 3600
                self.ask_menu(pad=True)
        else:
            self.held_since = 0.0

    # ── the menu ─────────────────────────────────────────────────────────
    def ask_menu(self, pad: bool = False) -> None:
        """Playrax's menu over the game, if Playrax is there to lay one."""
        if self.clients:
            self.menu_asked = time.monotonic()
            self.tell({"type": "menu", "pad": pad})
        else:
            self.open_own_menu()

    def own_rows(self) -> list:
        rows = [(self.word("resume", "Back to the game"), self.close_own_menu),
                (f"{self.word('save', 'Save state')}  {self.slot + 1}", lambda: (self.close_own_menu(), self.save_state())),
                (f"{self.word('load', 'Load state')}  {self.slot + 1}", lambda: (self.close_own_menu(), self.load_state())),
                (self.word("reset", "Restart the game"), lambda: (self.close_own_menu(), self.reset())),
                (self.word("quit", "Stop playing"), self.quit)]
        return rows

    def open_own_menu(self) -> None:
        if self.menu_at < 0:
            self.menu_at = 0
            self.quiet(True)
            self.present()

    def close_own_menu(self) -> None:
        self.menu_at = -1
        self.quiet(self.paused)

    def menu_key(self, key) -> None:
        rows = self.own_rows()
        if key == Qt.Key.Key_Up:
            self.menu_at = (self.menu_at - 1) % len(rows)
        elif key == Qt.Key.Key_Down:
            self.menu_at = (self.menu_at + 1) % len(rows)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            rows[self.menu_at][1]()
        elif key == Qt.Key.Key_Escape:
            self.close_own_menu()
        self.present()

    def quiet(self, on: bool) -> None:
        if self.sound is not None:
            self.sound.pause(on)

    def set_paused(self, on: bool) -> None:
        if on == self.paused:
            return
        self.paused = on
        self.quiet(on)
        if not on:
            self.next_frame = time.monotonic()
        self.tell_state()

    def set_fast(self, on: bool) -> None:
        self.fast = bool(on)
        if self.core is not None:
            self.core.fast = self.fast
        if not on:
            self.next_frame = time.monotonic()
        self.tell_state()

    def reset(self) -> None:
        if self.core is not None and self.core.loaded:
            self.current()
            self.core.reset()

    def current(self) -> None:
        if self.core is not None and self.core.hw is not None:
            self.screen.current()

    # ── states ───────────────────────────────────────────────────────────
    def state_file(self, slot: int) -> Path:
        return self.job.states / f"slot{slot + 1}.state"

    def pick_slot(self, way: int) -> None:
        self.slot = (self.slot + way) % SLOTS
        self.say(f"{self.word('slot', 'Slot')} {self.slot + 1}" + ("" if self.state_file(self.slot).is_file() else f"  ·  {self.word('empty', 'empty')}"))
        self.tell_state()

    def save_state(self, slot: int | None = None, *, quietly: bool = False, file: Path | None = None) -> bool:
        if self.core is None or not self.core.loaded:
            return False
        if slot is not None:
            self.slot = slot % SLOTS
        target = file or self.state_file(self.slot)
        self.current()
        data = self.core.state()
        if data is None:
            if not quietly:
                self.say(self.word("no_states", "This emulator cannot save states. Save inside the game."), 4)
            return False
        try:
            self.write(target, data)
            image = self.screen.picture()
            if not image.isNull():
                image.scaled(480, 480, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation).save(str(target.with_suffix(".jpg")), "JPEG", 85)
        except OSError as exc:
            self.say(str(exc), 5)
            return False
        if not quietly:
            self.say(f"{self.word('saved', 'Saved to slot')} {self.slot + 1}")
        self.tell_state()
        return True

    def load_state(self, slot: int | None = None) -> None:
        if slot is not None:
            self.slot = slot % SLOTS
        if not self.state_file(self.slot).is_file():
            self.say(f"{self.word('slot', 'Slot')} {self.slot + 1}  ·  {self.word('empty', 'empty')}")
            return
        if self.restore(self.state_file(self.slot)):
            self.say(f"{self.word('loaded', 'Loaded slot')} {self.slot + 1}")
        self.tell_state()

    def restore(self, file: Path) -> bool:
        if self.core is None or not self.core.loaded:
            return False
        self.current()
        try:
            ok = self.core.restore(file.read_bytes())
        except OSError as exc:
            self.say(str(exc), 5)
            return False
        if not ok:
            self.say(self.word("bad_state", "That state could not be loaded."), 4)
        return ok

    def screenshot(self) -> None:
        image = self.screen.picture()
        if image.isNull():
            return
        self.job.shots.mkdir(parents=True, exist_ok=True)
        file = self.job.shots / time.strftime("%Y-%m-%d_%H-%M-%S.png")
        if image.save(str(file), "PNG"):
            self.say(self.word("shot", "Screenshot saved"))

    # ── what the game saves by itself ────────────────────────────────────
    @staticmethod
    def write(file: Path, data: bytes) -> None:
        file.parent.mkdir(parents=True, exist_ok=True)
        fresh = file.with_name(file.name + ".new")
        fresh.write_bytes(data)
        os.replace(fresh, file)

    def _memory_files(self) -> list:
        stem = self.job.save_name
        return [(libretro.MEMORY_SAVE, self.job.saves / f"{stem}.srm"), (libretro.MEMORY_RTC, self.job.saves / f"{stem}.rtc")]

    def read_memory(self) -> None:
        for which, file in self._memory_files():
            if file.is_file():
                try:
                    data = file.read_bytes()
                except OSError as exc:
                    self.say(str(exc), 6)
                    continue
                self.core.put_memory(data, which)
            self.saved_memory[file.name] = self.core.memory(which)

    def write_memory(self) -> None:
        if self.core is None or not self.core.loaded:
            return
        for which, file in self._memory_files():
            data = self.core.memory(which)
            # A save that is all one byte is one that was never made.
            if data and data != self.saved_memory.get(file.name) and data.count(data[:1]) != len(data):
                try:
                    self.write(file, data)
                    self.saved_memory[file.name] = data
                except OSError as exc:
                    self.say(str(exc), 6)

    # ── discs ────────────────────────────────────────────────────────────
    def disks(self) -> tuple[int, int]:
        core = self.core
        if core is None or core.disks is None or not core.loaded:
            return 0, 0
        return core.disks.get_num_images(), core.disks.get_image_index()

    def change_disk(self, index: int) -> None:
        count, _now = self.disks()
        if not 0 <= index < count:
            return
        disks = self.core.disks
        disks.set_eject_state(True)
        disks.set_image_index(index)
        disks.set_eject_state(False)
        self.say(f"{self.word('disc', 'Disc')} {index + 1}")
        self.tell_state()

    # ── Playrax on the other end ─────────────────────────────────────────
    def listen(self) -> None:
        if not self.job.socket:
            return
        QLocalServer.removeServer(self.job.socket)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self.server.listen(self.job.socket):
            print(f"player: {self.server.errorString()}", file=sys.stderr)
            return
        self.server.newConnection.connect(self.connected)

    def connected(self) -> None:
        while self.server.hasPendingConnections():
            client = self.server.nextPendingConnection()
            self.clients.append(client)
            client.readyRead.connect(lambda c=client: self.read(c))
            client.disconnected.connect(lambda c=client: c in self.clients and self.clients.remove(c))
        self.tell_state()

    def read(self, client) -> None:
        while client.canReadLine():
            try:
                said = json.loads(bytes(client.readLine()).decode("utf-8"))
                self.command(said)
            except (ValueError, TypeError, KeyError) as exc:
                print(f"player: {exc}", file=sys.stderr)

    def command(self, said: dict) -> None:
        cmd = said.get("cmd")
        if cmd == "pause":
            self.set_paused(bool(said.get("on")))
        elif cmd == "save":
            self.save_state(said.get("slot"))
        elif cmd == "load":
            self.load_state(said.get("slot"))
        elif cmd == "slot":
            self.slot = int(said.get("slot") or 0) % SLOTS
            self.tell_state()
        elif cmd == "buttons":
            self.job.buttons.update({str(k): str(v) for k, v in (said.get("buttons") or {}).items()})
        elif cmd == "fast":
            self.set_fast(bool(said.get("on")))
        elif cmd == "reset":
            self.reset()
        elif cmd == "disk":
            self.change_disk(int(said.get("index") or 0))
        elif cmd == "option" and self.core is not None:
            self.core.set_option(str(said.get("key")), str(said.get("value")))
            self.tell_state()
        elif cmd == "video":
            if said.get("filter") in FILTERS:
                self.screen.filter = said["filter"]
            if "integer" in said:
                self.screen.integer = bool(said["integer"])
            self.present()
            self.tell_state()
        elif cmd == "screenshot":
            self.screenshot()
        elif cmd == "menu_ok":
            self.menu_asked = 0.0
        elif cmd == "own_menu":
            self.menu_asked = 0.0
            self.open_own_menu()
        elif cmd == "quit":
            self.quit()
        elif cmd == "state":
            self.tell_state()

    def state(self) -> dict:
        slots = []
        for n in range(SLOTS):
            file = self.state_file(n)
            if file.is_file():
                picture = file.with_suffix(".jpg")
                slots.append({"n": n, "time": file.stat().st_mtime, "picture": str(picture) if picture.is_file() else ""})
        count, index = self.disks()
        core = self.core
        return {"type": "state", "title": self.job.title, "core": core.name if core else "", "paused": self.paused, "fast": self.fast, "slot": self.slot,
                "slots": slots, "slot_count": SLOTS, "disks": count, "disk": index, "failed": self.failed, "filter": self.screen.filter,
                "integer": self.screen.integer,
                "options": [{"key": key, **o} for key, o in (core.options.items() if core else ())]}

    def tell(self, what: dict) -> None:
        line = (json.dumps(what) + "\n").encode("utf-8")
        for client in list(self.clients):
            client.write(line)
            client.flush()

    def tell_state(self) -> None:
        if self.clients:
            self.tell(self.state())

    # ── the end ──────────────────────────────────────────────────────────
    def quit(self) -> None:
        if self.done:
            return
        self.done = True
        self.timer.stop()
        core = self.core
        if core is not None and core.loaded and not self.failed:
            self.write_memory()
            if self.job.resume:
                self.save_state(quietly=True, file=self.job.states / "auto.state")
        self.tell({"type": "bye"})
        if self.server is not None:
            self.server.close()
        if self.sound is not None:
            self.sound.close()
        self.screen.hide()
        if core is not None:
            self.current()
            if core.hw is not None and core.hw.context_destroy:
                import ctypes
                ctypes.CFUNCTYPE(None)(core.hw.context_destroy)()
            core.close()
        self.screen.release()
        self.pads.close()
        QGuiApplication.instance().exit(1 if self.failed else 0)


def main(argv: list[str]) -> int:
    job = Job(json.loads(Path(argv[1]).read_text(encoding="utf-8")))
    # Several cores look for OpenGL the X11 way and fail on a Wayland window, so the
    # player is an X11 window where there is an X server, as Proton's games are.
    if os.environ.get("DISPLAY") and not os.environ.get("PLAYRAX_PLAYER_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"
        os.environ.setdefault("QT_XCB_GL_INTEGRATION", "xcb_glx")
    elif os.environ.get("PLAYRAX_PLAYER_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = os.environ["PLAYRAX_PLAYER_PLATFORM"]
    QGuiApplication.setDesktopFileName("playrax")
    app = QGuiApplication(argv[:1])
    app.setApplicationName("Playrax")
    app.setApplicationDisplayName(job.title)
    app.setQuitOnLastWindowClosed(False)
    icon = str(job.colours.get("icon") or "")
    if icon:
        app.setWindowIcon(QIcon(icon))
    player = Player(job)
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        signal.signal(getattr(signal, name), lambda *_: QTimer.singleShot(0, player.quit))
    # A signal is only noticed between two steps of Python, and the timer makes sure there are some.
    player.start()
    status = app.exec()
    sys.stdout.flush()
    sys.stderr.flush()
    # Some cores crash while the process is taken apart, after everything of theirs has been saved.
    os._exit(status)


if __name__ == "__main__":
    main(sys.argv)
