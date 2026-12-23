"""The "Instances" tab shown in the Minecraft game view.

The sections, the tiles and dragging them about are Playrax's
(:mod:`playrax.api.board`). What a tile says and what can be done with one is
here.
"""

from __future__ import annotations

import functools

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import QVBoxLayout, QWidget

from playrax.api import icons
from playrax.api.board import ICON, Board, Card
from playrax.api.run import format_last_played
from playrax.api.ui import EmptyState, IconButton, alert, ask_text, button, confirm, make_menu

from . import icons as mc_icons, instances as IM, versions as V
from .instances import Instance
from .ui_common import T, format_played, run_with_progress


def card_for(inst: Instance, update: dict | None) -> Card:
    """What the tile of an instance says."""
    never = T("mc_never_played", "Never played")
    seconds, when = inst.total_seconds, format_last_played(inst.last_played) if inst.last_played else never
    crash = inst.config.get("lastCrash") if isinstance(inst.config.get("lastCrash"), dict) else None
    pack = inst.modpack.get("name", "")
    tip = [inst.name, inst.describe()]
    if pack:
        tip.append(T("mc_tile_pack", "Modpack: {name} {version}", name=pack,
                     version=inst.modpack.get("version_number") or inst.modpack.get("version", "")))
    if seconds > 0:
        tip.append(T("mc_tile_played", "Played {time}", time=format_played(seconds)))
    tip.append(when)
    if update:
        tip.append(T("mc_tile_update", "Update available: {v}", v=update.get("version_number", "")))
    if crash:
        tip.append(T("mc_tile_crashed", "Last time it crashed: {why}",
                     why=f"{crash.get('title', '')} – {crash.get('text', '')}"))
    return Card(inst.id, inst.name, inst.describe(), f"{format_played(seconds)}  ·  {when}" if seconds > 0 else when,
                mc_icons.instance_icon(inst, ICON), "\n".join(tip), pack,
                T("mc_tile_needs_update", "Update available") if update else "",
                T("mc_tile_crashed_short", "Crashed: {title}", title=crash.get("title", "")) if crash else "")


# ── jobs (worker side – no widgets) ──────────────────────────────────────────
def _update_pack_job(instance_id: str, version_id: str, settings: dict, progress) -> str:
    from . import modpacks
    return modpacks.update(progress, instance_id, version_id, settings)


def _duplicate_job(inst: Instance, name: str, progress) -> str:
    progress.stage(T("mc_duplicating", "Copying instance…"))
    return IM.duplicate(inst, name).id


def _repair_job(version: str, workers: int, progress) -> None:
    from . import install as I
    I.install_version(version, progress, workers=workers, verify=True)


# ── the tab ──────────────────────────────────────────────────────────────────
class InstancesTab(QWidget):
    def __init__(self, ctl, game, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.game = game
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        empty = EmptyState("cube", T("mc_empty_title", "No instances yet"),
                           T("mc_empty_text", "An instance is a separate Minecraft installation with its "
                             "own version, mod loader, mods and worlds."),
                           button(T("mc_create_first", "Create an instance"), "primary", icon_name="plus",
                                  on_click=lambda: ctl.open_add()))
        self.board = Board(ctl.sections, self._cards, self, new_text=T("mc_new_instance", "New instance"),
                           search_text=T("mc_search_instances", "Search instances…"), empty=empty,
                           title=self._in_words, state=self._state)
        lay.addWidget(self.board)
        folder = IconButton("folder", T("mc_action_open_root", "Open Minecraft folder"), 34)
        folder.clicked.connect(lambda: ctl.open_path(V.INSTANCES_DIR))
        self.board.bar.addWidget(folder)
        self.board.clicked.connect(self._clicked)
        self.board.activated.connect(self._play)
        self.board.play_clicked.connect(self._play_or_stop)
        self.board.menu_requested.connect(self._menu)
        self.board.new_requested.connect(lambda section: ctl.open_add(section) if section else ctl.open_add())
        for signal in (ctl.instances_changed, ctl.layout_changed, ctl.updates_changed):
            signal.connect(self.board.refresh)
        ctl.selection_changed.connect(lambda _: self.board.refresh_state())
        # Through the API, not the launcher's process manager. `until=self`
        # because an event handler, unlike a Qt connection, would otherwise
        # outlive this widget and keep calling into tiles that are gone.
        for event in ("game_started", "game_stopped"):
            ctl.api.events.on(event, lambda *_: QTimer.singleShot(0, self.board, self.board.refresh_state), until=self)

    def _cards(self) -> list[Card]:
        return [card_for(inst, self.ctl.update_for(inst)) for inst in self.ctl.instances()]

    @staticmethod
    def _in_words(cards: list[Card]) -> str:
        n, updates = len(cards), sum(1 for card in cards if card.waiting)
        text = T("mc_instances_count", "{n} instances", n=n) if n != 1 else T("mc_instances_one", "1 instance")
        if updates:
            text += "  ·  " + (T("mc_updates_count", "{n} updates", n=updates) if updates != 1
                               else T("mc_updates_one", "1 update"))
        return text

    def _state(self) -> tuple[str, set[str]]:
        chosen = self.ctl.selected()
        return chosen.id if chosen is not None else "", {
            i.id for i in self.ctl.instances() if self.ctl.is_instance_running(i)}

    # ── instance actions ──
    def _inst(self, instance_id: str) -> Instance | None:
        return self.ctl.instance(instance_id)

    def _clicked(self, instance_id: str) -> None:
        inst = self._inst(instance_id)
        if inst is not None:
            self.ctl.select(inst)
            self.board.refresh_state()

    def _play(self, instance_id: str) -> None:
        inst = self._inst(instance_id)
        if inst is not None:
            self.ctl.play(inst)

    def _play_or_stop(self, instance_id: str) -> None:
        inst = self._inst(instance_id)
        if inst is None:
            return
        if self.ctl.is_instance_running(inst):
            game = self.ctl.game_for(inst)
            if game is not None:
                self.ctl.api.stop(game)
            return
        self.ctl.play(inst)

    def _menu(self, instance_id: str, pos: QPoint) -> None:
        inst = self._inst(instance_id)
        if inst is None:
            return
        menu = make_menu(self)
        running = self.ctl.is_instance_running(inst)
        menu.addAction(icons.icon("stop" if running else "play", 14),
                       T("mc_menu_stop", "Stop") if running else T("mc_menu_play", "Play")).triggered.connect(
            lambda: self._play_or_stop(instance_id))
        menu.addSeparator()
        menu.addAction(icons.icon("sliders", 14), T("mc_menu_edit", "Edit…")).triggered.connect(
            lambda: self.ctl.open_editor(inst))
        menu.addAction(icons.icon("puzzle", 14), T("mc_menu_mods", "Mods…")).triggered.connect(
            lambda: self.ctl.open_editor(inst, "mods"))
        menu.addAction(icons.icon("logs", 14), T("mc_menu_logs", "Logs…")).triggered.connect(
            lambda: self.ctl.open_editor(inst, "logs"))
        if inst.config.get("lastCrash"):
            menu.addAction(icons.icon("warning", 14), T("mc_menu_why_crashed", "Why it crashed…")).triggered.connect(
                lambda: self.ctl.open_crash(inst))
        menu.addAction(icons.icon("folder", 14), T("mc_menu_folder", "Open folder")).triggered.connect(
            lambda: self.ctl.open_path(inst.dir))
        info = self.ctl.update_for(inst)
        if info:
            menu.addAction(icons.icon("download", 14), T("mc_menu_update", "Update modpack to {v}…",
                                                          v=info.get("version_number", ""))).triggered.connect(
                lambda: self.ctl.open_editor(inst, "modpack"))
        self.board.add_move_menu(menu, instance_id)
        menu.addSeparator()
        menu.addAction(icons.icon("pencil", 14), T("mc_menu_rename", "Rename…")).triggered.connect(
            lambda: self._rename(inst))
        menu.addAction(icons.icon("image", 14), T("mc_menu_icon", "Change icon…")).triggered.connect(
            lambda: self._change_icon(inst))
        menu.addAction(icons.icon("copy", 14), T("mc_menu_duplicate", "Duplicate…")).triggered.connect(
            lambda: self._duplicate(inst))
        menu.addAction(icons.icon("refresh", 14), T("mc_menu_repair", "Verify and repair files")).triggered.connect(
            lambda: self._repair(inst))
        menu.addSeparator()
        act = menu.addAction(icons.icon("trash", 14), T("mc_menu_delete", "Delete…"))
        act.setEnabled(not running)
        act.triggered.connect(lambda: self._delete(inst))
        menu.exec(pos)

    def _rename(self, inst: Instance) -> None:
        name = ask_text(self, T("mc_rename_title", "Rename instance"), T("mc_rename_prompt", "New name:"), inst.name)
        if name and name.strip() and name != inst.name:
            inst.set("name", name.strip())
            self.ctl.changed()

    def _change_icon(self, inst: Instance) -> None:
        from .ui_icon import choose_icon
        if choose_icon(inst, self.window()):
            self.ctl.changed()

    def _duplicate(self, inst: Instance) -> None:
        name = ask_text(self, T("mc_duplicate_title", "Duplicate instance"),
                        T("mc_duplicate_prompt", "Name of the copy (worlds, mods and settings are copied):"),
                        T("mc_copy_of", "{name} (copy)", name=inst.name))
        if not name:
            return
        section = self.ctl.sections.of(inst.id)
        ok, new_id = run_with_progress(self.window(), T("mc_duplicating", "Copying instance…"),
                                       functools.partial(_duplicate_job, inst, name))
        if ok and new_id:
            self.ctl.changed()
            items = next((s["items"] for s in self.ctl.sections.all() if s["id"] == section), [])
            at = items.index(inst.id) + 1 if inst.id in items else len(items)
            self.ctl.move_instance(new_id, section, at)

    def _repair(self, inst: Instance) -> None:
        if inst.is_horizon:
            from . import ui_horizon as UH
            job = functools.partial(UH._again_job, inst)
        else:
            job = functools.partial(_repair_job, inst.version, int(self.ctl.settings.get("downloadWorkers") or 8))
        ok, _ = run_with_progress(self.window(), T("mc_repairing", "Verifying {name}…", name=inst.name), job)
        if ok:
            self.ctl.api.ui.toast(T("mc_repaired", "{name}: all game files are OK.", name=inst.name), "success")

    def _delete(self, inst: Instance) -> None:
        if not confirm(self, T("mc_delete_title", "Delete instance?"),
                       T("mc_delete_text", "“{name}” and everything in it – worlds, mods, screenshots – will be "
                         "moved to the trash.", name=inst.name),
                       ok_text=T("mc_delete_ok", "Delete"), danger=True):
            return
        try:
            IM.delete(inst)
        except OSError as exc:
            alert(self, T("mc_failed_title", "Something went wrong"), str(exc), kind="error")
            return
        if self.ctl.settings.get("selected") == inst.id:
            self.ctl.set_setting("selected", None)
        self.ctl.forget_update(inst.id)
        self.ctl.changed()
