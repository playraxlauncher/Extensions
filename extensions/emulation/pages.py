"""The page in Settings, and a game's own in Properties."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.run import format_size
from playrax.api.ui import Card, ElidedLabel, FlowLayout, FormRow, IconButton, ToggleRow, button, label, section_label

from . import systems


def short(path) -> str:
    """A path as people write it, with ``~`` for their own folder."""
    path, home = str(path), str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def way_choice(ext, system: str, chosen: str, *, usual: str = "") -> QComboBox:
    """The ways to play a system. The first entry leaves it to Playrax, or to what is set for the system."""
    box = QComboBox()
    box.addItem(tr("emu_automatic", name=ext.way_name(usual or ext.usual(system))), "")
    for way in ext.ways(system):
        box.addItem(ext.way_name(way) + ("" if ext.ready(way) else f"  ·  {tr('emu_not_here')}"), way)
    box.setCurrentIndex(max(0, box.findData(chosen)))
    return box


class SettingsPage(QWidget):
    def __init__(self, ext, parent=None):
        super().__init__(parent)
        self.ext = ext
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(20, 14, 20, 14)
        self.lay.setSpacing(14)

        self.folders = Card()
        self.lay.addWidget(self.folders)
        self.systems = Card()
        self.lay.addWidget(self.systems)
        card = Card()
        full = ToggleRow(tr("emu_full_screen"), tr("emu_full_screen_hint"), bool(ext.config.get("full_screen", True)))
        full.toggled.connect(lambda on: ext.config.set("full_screen", bool(on)))
        card.add(full)
        card.add(label(tr("emu_no_games_no_bios"), "faint", wrap=True, size=8.5))
        self.lay.addWidget(card)
        self.lay.addStretch()
        self.refresh()

    def _fresh(self, name: str) -> Card:
        """An empty card in the place of the one that was there: rows come and go."""
        old, new = getattr(self, name), Card()
        self.lay.replaceWidget(old, new)
        old.hide()
        old.deleteLater()
        setattr(self, name, new)
        return new

    def refresh(self) -> None:
        ext, count = self.ext, self.ext.count()
        card = self._fresh("folders")
        card.add(section_label(tr("emu_folders")))
        if not ext.folders:
            card.add(label(tr("emu_folders_none"), "muted", wrap=True))
        for folder in ext.folders:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(ElidedLabel(short(folder["path"])), 1)
            system = systems.BY_ID.get(folder.get("system") or "")
            gone = not Path(folder["path"]).expanduser().is_dir()
            if system is not None or gone:
                row.addWidget(label(tr("emu_folder_gone") if gone else system.name, "warning" if gone else "muted", size=9))
            remove = IconButton("close", tr("emu_folder_forget"), 26, 12)
            remove.clicked.connect(lambda _=False, p=folder["path"]: ext.remove_folder(p))
            row.addWidget(remove)
            card.body.addLayout(row)
        row = FlowLayout(h_spacing=8, v_spacing=8)
        row.addWidget(button(tr("emu_add_folder"), None if ext.folders else "primary", icon_name="plus", on_click=ext.add_folder))
        look = button(tr("emu_searching") if ext.searching else tr("emu_search"), icon_name="refresh", on_click=ext.search)
        look.setEnabled(bool(ext.folders) and not ext.searching)
        row.addWidget(look)
        card.body.addLayout(row)

        card = self._fresh("systems")
        card.setVisible(bool(count))
        card.add(section_label(tr("emu_systems")))
        for system in systems.SYSTEMS:
            if system.id in count:
                card.add(self._row(system, count[system.id]))

    def _row(self, system, games: int) -> QWidget:
        ext = self.ext
        control = QWidget()
        lay = QHBoxLayout(control)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        chosen = str((ext.config.get("emulators") or {}).get(system.id) or "")
        way = ext.usual(system.id)
        best = next((w for w in ext.ways(system.id) if ext.ready(w)), ext.ways(system.id)[0])
        box = way_choice(ext, system.id, chosen, usual=best)
        box.currentIndexChanged.connect(lambda _i: self._chosen(system.id, box.currentData()))
        lay.addWidget(box, 1)
        if not ext.ready(way):
            busy = ext.api.jobs.running(f"{ext.id}.{way}")
            get = button(tr("emu_get_short"), "primary", icon_name="download", on_click=lambda: self._get(way))
            get.setEnabled(not busy)
            lay.addWidget(get)
        else:
            lay.addWidget(button(tr("emu_open"), on_click=lambda: ext.open_emulator(way)))
        hint = tr("emu_game") if games == 1 else tr("emu_games", count=games)
        needs, folder, inside = ext.missing_bios(system.id, way) if ext.ready(way) else ([], None, False)
        if needs:
            hint += "  ·  " + (tr("emu_bios_hint_inside", files=", ".join(needs)) if inside else tr("emu_bios_hint", files=", ".join(needs), folder=short(folder)))
        return FormRow(system.name, control, hint, control_stretch=2)

    def _chosen(self, system: str, way: str) -> None:
        self.ext.set_usual(system, way or "")
        self.refresh()

    def _get(self, way: str) -> None:
        self.ext.fetch_emulator(way)
        self.refresh()


class GamePage(QWidget):
    """What a game is played with, which disc of it, and where it is."""

    def __init__(self, ext, key: str, parent=None):
        super().__init__(parent)
        self.ext, self.key = ext, key
        rom, entry = ext.rom(key) or {}, ext.launch_entry(key)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 12, 10, 12)
        lay.setSpacing(14)
        if not rom:
            lay.addStretch()
            return
        system = systems.BY_ID[rom["system"]]
        card = Card()
        card.add(label(system.name, size=12.5, bold=True))
        facts = [short(rom["path"])]
        if rom.get("size"):
            facts.append(format_size(rom["size"]))
        card.add(label("\n".join(facts), "muted", wrap=True, size=9))
        row = FlowLayout(h_spacing=8, v_spacing=8)
        row.addWidget(button(tr("gameext_open_folder"), icon_name="folder", on_click=lambda: ext.api.ui.open_path(Path(rom["path"]).parent)))
        way = ext.way_of(key, system.id)
        if ext.ready(way):
            row.addWidget(button(tr("emu_open_emulator", name=ext.way_name(way).split(" · ")[0]), on_click=lambda: ext.open_emulator(way)))
        card.body.addLayout(row)
        lay.addWidget(card)

        how = Card()
        box = way_choice(ext, system.id, str(entry.get("emulator") or ""))
        box.currentIndexChanged.connect(lambda _i: self._chosen(box.currentData()))
        how.add(FormRow(tr("emu_play_with"), box, tr("emu_play_with_hint"), control_stretch=2))
        discs = rom.get("discs") or []
        if len(discs) > 1:
            disc = QComboBox()
            disc.addItem(tr("emu_all_discs"), 0)
            for number in range(1, len(discs) + 1):
                disc.addItem(tr("emu_disc", number=number), number)
            disc.setCurrentIndex(max(0, disc.findData(int(entry.get("disc") or 0))))
            disc.currentIndexChanged.connect(lambda _i: ext.save_launch_entry(key, {"disc": disc.currentData() or None}))
            how.add(FormRow(tr("emu_discs"), disc, tr("emu_discs_hint"), control_stretch=2))
        lay.addWidget(how)
        lay.addStretch()

    def _chosen(self, way: str) -> None:
        self.ext.save_launch_entry(self.key, {"emulator": way or None})
        self.ext.api.games.changed()
