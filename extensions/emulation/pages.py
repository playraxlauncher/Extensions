"""The page in Settings, and a game's own in Properties."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.run import format_size
from playrax.api.ui import Card, ElidedLabel, FlowLayout, FormRow, IconButton, PlayraxDialog, ToggleRow, button, label, section_label

from . import systems
from .guide import HowItWorks, playing, short


def way_choice(ext, system: str, chosen: str, *, usual: str = "") -> QComboBox:
    """The ways to play a system. The first entry leaves it to Playrax, or to what is set for the system."""
    box = QComboBox()
    box.addItem(tr("emu_automatic", name=ext.way_name(usual or ext.usual(system))), "")
    for way in ext.ways(system):
        box.addItem(ext.way_name(way) + ("" if ext.ready(way) else f"  ·  {tr('emu_not_here')}"), way)
    box.setCurrentIndex(max(0, box.findData(chosen)))
    return box


class SettingsPage(QWidget):
    """How it works for whoever has nothing yet, and then the consoles somebody has, each with how it stands."""

    def __init__(self, ext, parent=None):
        super().__init__(parent)
        self.ext = ext
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(20, 14, 20, 14)
        self.lay.setSpacing(14)
        self.consoles = Card()
        self.lay.addWidget(self.consoles)
        self.folders = Card()
        self.lay.addWidget(self.folders)
        card = Card()
        full = ToggleRow(tr("emu_full_screen"), tr("emu_full_screen_hint"), bool(ext.config.get("full_screen", True)))
        full.toggled.connect(lambda on: ext.config.set("full_screen", bool(on)))
        card.add(full)
        away = ToggleRow(tr("emu_pause_away"), tr("emu_pause_away_hint"), bool(ext.config.get("pause_away", True)))
        away.toggled.connect(lambda on: ext.config.set("pause_away", bool(on)))
        card.add(away)
        resume = ToggleRow(tr("emu_resume"), tr("emu_resume_hint"), bool(ext.config.get("resume")))
        resume.toggled.connect(lambda on: ext.config.set("resume", bool(on)))
        card.add(resume)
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
        card = self._fresh("consoles")
        row = FlowLayout(h_spacing=8, v_spacing=8)
        if count:
            card.add(section_label(tr("emu_consoles")))
            for system in systems.SYSTEMS:
                if system.id in count:
                    card.add(self._row(system, count[system.id]))
            row.addWidget(button(tr("emu_set_up_other"), icon_name="plus", on_click=ext.set_up))
            row.addWidget(button(tr("emu_how"), icon_name="info", on_click=self._explain))
        else:
            card.add(label(tr("emu_hello_title"), size=12.5, bold=True))
            card.add(HowItWorks())
            row.addWidget(button(tr("emu_set_up"), "primary", icon_name="gamepad", on_click=ext.set_up))
            if not ext.folders:
                row.addWidget(button(tr("emu_have_folder"), icon_name="folder", on_click=lambda: ext.add_folder()))
        card.body.addLayout(row)

        card = self._fresh("folders")
        card.setVisible(bool(ext.folders))
        card.add(section_label(tr("emu_folders")))
        for folder in ext.folders:
            line = QHBoxLayout()
            line.setSpacing(8)
            line.addWidget(ElidedLabel(short(folder["path"])), 1)
            system = systems.BY_ID.get(folder.get("system") or "")
            gone = not Path(folder["path"]).expanduser().is_dir()
            if system is not None or gone:
                line.addWidget(label(tr("emu_folder_gone") if gone else system.name, "warning" if gone else "muted", size=9))
            remove = IconButton("close", tr("emu_folder_forget"), 26, 12)
            remove.clicked.connect(lambda _=False, p=folder["path"]: ext.remove_folder(p))
            line.addWidget(remove)
            card.body.addLayout(line)
        card.add(label(tr("emu_folders_hint"), "faint", wrap=True, size=8.5))
        row = FlowLayout(h_spacing=8, v_spacing=8)
        row.addWidget(button(tr("emu_add_folder"), icon_name="plus", on_click=lambda: ext.add_folder()))
        look = button(tr("emu_searching") if ext.searching else tr("emu_search"), icon_name="refresh", on_click=ext.search)
        look.setEnabled(not ext.searching)
        row.addWidget(look)
        card.body.addLayout(row)

    def _row(self, system, games: int) -> QWidget:
        ext = self.ext
        missing, words = ext.standing_of(system.id)
        control = QWidget()
        lay = QHBoxLayout(control)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addStretch()
        lay.addWidget(button(tr("emu_finish") if missing else tr("emu_details"), "primary" if missing else None, on_click=lambda: ext.open_console(system.id)))
        many = tr("emu_game") if games == 1 else tr("emu_games", count=games)
        return FormRow(system.name, control, f"{many}  ·  {words}", control_stretch=0)

    def _explain(self) -> None:
        dialog = PlayraxDialog(tr("emu_how"), self.window(), resizable=False)
        dialog.setMinimumWidth(560)
        dialog.body.addWidget(HowItWorks())
        dialog.add_footer_button(tr("dlg_close"), "primary", on_click=dialog.accept)
        dialog.adjustSize()
        dialog.exec()
        dialog.deleteLater()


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
        row.addWidget(button(tr("emu_about_console", system=system.name), on_click=lambda: ext.open_console(system.id)))
        if ext.ready(way) and not way.startswith("core:"):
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
        said = Card()
        said.add(section_label(tr("emu_playing")))
        said.add(playing(way, ext.emulator_name(way)))
        lay.addWidget(said)
        lay.addStretch()

    def _chosen(self, way: str) -> None:
        self.ext.save_launch_entry(self.key, {"emulator": way or None})
        self.ext.api.games.changed()
