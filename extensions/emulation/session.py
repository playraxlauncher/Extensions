"""A game that runs in Playrax's own player, seen from Playrax: what is said to it, and its part of the menu over the game.

The player is a program of its own and listens on a socket. It says how things
stand whenever they change, and asks for the menu when somebody presses its
button for one. Playrax's menu is that menu: a card on it has the save slots,
the picture and the emulator's own settings.
"""

from __future__ import annotations

import json
import time

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QLocalSocket

from playrax.api.types import ConsolePage, ConsoleRow, HomeCard

FILTERS = ("sharp", "smooth", "lines")
#: The four buttons on the right of a controller as the console had them, and by the letters printed on them.
SWAPPED = {"a": "south", "b": "east", "x": "west", "y": "north"}
#: How long a player is waited for before it is taken not to be coming.
PATIENCE = 120


class Running(QObject):
    """One game in the player, from its start until it says goodbye."""

    def __init__(self, ext, game_id: str, socket: str, core: str):
        super().__init__()
        self.ext, self.game_id, self.path, self.core = ext, game_id, socket, core
        self.state: dict = {}
        self.paused_for_menu = False
        self._since = time.monotonic()
        self._buffer = b""
        self.socket = QLocalSocket(self)
        self.socket.readyRead.connect(self._read)
        self.retry = QTimer(self)
        self.retry.setInterval(200)
        self.retry.timeout.connect(self._connect)
        self.retry.start()

    def _connect(self) -> None:
        state = self.socket.state()
        if state == QLocalSocket.LocalSocketState.ConnectedState:
            self.retry.stop()
        elif time.monotonic() - self._since > PATIENCE:
            self.retry.stop()
        elif state == QLocalSocket.LocalSocketState.UnconnectedState:
            self.socket.connectToServer(self.path)

    def close(self) -> None:
        self.retry.stop()
        self.socket.abort()

    def send(self, cmd: str, **more) -> None:
        if self.socket.state() == QLocalSocket.LocalSocketState.ConnectedState:
            self.socket.write((json.dumps({"cmd": cmd, **more}) + "\n").encode("utf-8"))
            self.socket.flush()

    def _read(self) -> None:
        self._buffer += bytes(self.socket.readAll())
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            try:
                said = json.loads(line)
                kind = said.get("type")
            except (ValueError, AttributeError):
                continue
            if kind == "state":
                self.state = said
                self.ext.api.ui.home_changed()
            elif kind == "menu":
                self.ext.menu_wanted(self, bool(said.get("pad")))
            elif kind == "bye":
                self.ext.player_gone(self.game_id)

    def pause(self, on: bool) -> None:
        self.send("pause", on=on)

    # ── its part of the menu ─────────────────────────────────────────────
    def _slot(self, number: int) -> dict:
        return next((s for s in self.state.get("slots") or [] if s.get("n") == number), {})

    def _when(self, number: int) -> str:
        saved = self._slot(number).get("time")
        if not saved:
            return self.ext.tr("emu_slot_empty")
        minutes = int(max(0, time.time() - saved) // 60)
        if minutes < 1:
            return self.ext.tr("emu_just_now")
        if minutes < 60:
            return self.ext.tr("emu_minutes_ago", count=minutes)
        return time.strftime("%d %b %H:%M", time.localtime(saved))

    def _named(self, number: int) -> str:
        return self.ext.tr("emu_slot", number=number + 1)

    def card(self, game):
        if not self.state or self.state.get("failed"):
            return None
        slot = int(self.state.get("slot") or 0)
        return HomeCard(title=self.ext.tr("emu_card"), note=f"{self._named(slot)}  ·  {self._when(slot)}", icon="gamepad", page=self.page, name=self.ext.tr("emu_card"))

    def page(self) -> ConsolePage:
        t, state = self.ext.tr, self.state
        slot, count = int(state.get("slot") or 0), int(state.get("slot_count") or 8)
        there = bool(self._slot(slot))
        rows = [
            ConsoleRow(t("emu_save_state"), hint=f"{self._named(slot)}  ·  {self._when(slot)}", icon="download", run=lambda: self._save(slot), id="save"),
            ConsoleRow(t("emu_load_state"), hint=self._named(slot), icon="upload", dim=not there, run=(lambda: self._load(slot)) if there else None, id="load"),
            ConsoleRow(t("emu_slot_word"), value=f"{slot + 1}", hint=self._when(slot), picture=str(self._slot(slot).get("picture") or ""), icon="layers",
                       turn=lambda way: self._pick((slot + way) % count), id="slot"),
            ConsoleRow(t("emu_all_slots"), icon="list", rows=self._slots, id="slots"),
            ConsoleRow(t("emu_fast"), icon="next", on=bool(state.get("fast")), run=self._fast, id="fast"),
            ConsoleRow(t("emu_screenshot"), icon="image", run=lambda: self.send("screenshot"), id="shot"),
        ]
        if int(state.get("disks") or 0) > 1:
            rows.append(ConsoleRow(t("emu_discs"), value=t("emu_disc", number=int(state.get("disk") or 0) + 1), icon="disc", rows=self._discs, id="discs"))
        rows.append(ConsoleRow(t("emu_picture"), head=True, id="picture"))
        look = str(state.get("filter") or "sharp")
        rows.append(ConsoleRow(t("emu_filter"), value=t(f"emu_filter_{look}"), icon="eye", id="filter",
                               turn=lambda way: self._video(filter=FILTERS[(FILTERS.index(look) + way) % len(FILTERS)]),
                               run=lambda: self._video(filter=FILTERS[(FILTERS.index(look) + 1) % len(FILTERS)])))
        rows.append(ConsoleRow(t("emu_whole"), hint=t("emu_whole_hint"), icon="grid", on=bool(state.get("integer")), run=lambda: self._video(integer=not state.get("integer")), id="whole"))
        swapped = bool(self.ext.config.get("swap_buttons"))
        rows.append(ConsoleRow(t("emu_swap"), hint=t("emu_swap_hint"), icon="gamepad", on=swapped, run=lambda: self._swap(not swapped), id="swap"))
        if any(o.get("shown", True) and len(o.get("values") or []) > 1 for o in state.get("options") or []):
            rows.append(ConsoleRow(t("emu_core_settings"), hint=t("emu_core_settings_hint"), icon="sliders", rows=self._options, id="options"))
        rows.append(ConsoleRow(t("emu_restart"), icon="refresh", danger=True, run=self._restart, id="restart"))
        return ConsolePage(title=t("emu_card"), note=str(state.get("core") or ""), rows=rows)

    def _slots(self) -> list:
        count = int(self.state.get("slot_count") or 8)
        out = []
        for number in range(count):
            there = bool(self._slot(number))
            out.append(ConsoleRow(self._named(number), hint=self._when(number), picture=str(self._slot(number).get("picture") or ""), icon="layers", id=f"slot{number}",
                                  rows=lambda n=number, there=there: [
                                      ConsoleRow(self.ext.tr("emu_save_here"), icon="download", run=lambda: self._save(n), id="save"),
                                      ConsoleRow(self.ext.tr("emu_load_state"), icon="upload", dim=not there, run=(lambda: self._load(n)) if there else None, id="load")]))
        return out

    def _discs(self) -> list:
        now = int(self.state.get("disk") or 0)
        return [ConsoleRow(self.ext.tr("emu_disc", number=n + 1), icon="disc", on=n == now, run=lambda n=n: self._disc(n), id=f"disc{n}")
                for n in range(int(self.state.get("disks") or 0))]

    def _options(self) -> list:
        out = []
        for option in self.state.get("options") or []:
            values = [list(v) for v in option.get("values") or []]
            if not option.get("shown", True) or len(values) < 2:
                continue
            at = next((i for i, v in enumerate(values) if v[0] == option.get("value")), 0)

            def step(way: int, key=option["key"], values=values, at=at):
                self._option(key, values[(at + way) % len(values)][0])
            out.append(ConsoleRow(str(option.get("name") or option["key"]), value=str(values[at][1] or values[at][0]), turn=step, run=lambda step=step: step(1), id=option["key"]))
        return out

    # ── what is pressed ──────────────────────────────────────────────────
    def _save(self, slot: int) -> None:
        self.state["slot"] = slot
        self.send("save", slot=slot)

    def _load(self, slot: int) -> None:
        self.state["slot"] = slot
        self.send("load", slot=slot)
        self.ext.api.ui.close_game_menu()

    def _pick(self, slot: int) -> None:
        self.state["slot"] = slot
        self.send("slot", slot=slot)

    def _fast(self) -> None:
        on = not self.state.get("fast")
        self.state["fast"] = on
        self.send("fast", on=on)
        if on:
            self.ext.api.ui.close_game_menu()                   # so that it is seen to work

    def _restart(self) -> None:
        self.send("reset")
        self.ext.api.ui.close_game_menu()

    def _disc(self, number: int) -> None:
        self.state["disk"] = number
        self.send("disk", index=number)

    def _video(self, **values) -> None:
        self.state.update(values)
        self.send("video", **values)
        self.ext.config.set("video", {**(self.ext.config.get("video") or {}), **values})

    def _swap(self, on: bool) -> None:
        self.ext.config.set("swap_buttons", on)
        self.send("buttons", buttons=SWAPPED if on else {"a": "east", "b": "south", "x": "north", "y": "west"})

    def _option(self, key: str, value: str) -> None:
        for option in self.state.get("options") or []:
            if option.get("key") == key:
                option["value"] = value
        self.send("option", key=key, value=value)
        self.ext.save_core_option(self.core, key, value)


__all__ = ["FILTERS", "Running", "SWAPPED"]
