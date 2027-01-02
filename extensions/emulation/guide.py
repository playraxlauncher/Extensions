"""The way in for somebody who has never done this: which console, and then one step after the other.

A console has a window of its own with what it needs – the games, a program
that plays them, and sometimes a file from the console itself – each with a
mark once it is there. The window looks by itself, so whoever copies a file
sees it arrive.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from playrax.api import tr
from playrax.api.ui import FlowLayout, PlayraxDialog, ScrollArea, SearchField, Spinner, button, hline, icon, label, section_label, theme

from . import cores, roms, systems
from .emulators import BY_ID, KEYS

#: What most people come for, before the long list.
OFTEN = ("nes", "snes", "n64", "gb", "gbc", "gba", "nds", "gc", "wii", "psx", "ps2", "psp", "megadrive", "dreamcast")
#: Games that are a .zip with a name that means something.
BOARDS = ("arcade", "neogeo", "naomi", "model3")


def short(path) -> str:
    """A path as people write it, with ``~`` for their own folder."""
    path, home = str(path), str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def either(words) -> str:
    """``a, b or c``."""
    words = list(dict.fromkeys(words))
    return tr("emu_or", some=", ".join(words[:-1]), last=words[-1]) if len(words) > 1 else "".join(words)


def what_a_game_is(system) -> str:
    """What a game for a system looks like as a file, in a sentence or two."""
    if system.layout != "files":
        return tr(f"emu_files_{system.layout}")
    if system.id in BOARDS:
        return tr("emu_files_arcade")
    some = [e for e in system.endings if e not in (".bin", ".m3u", ".toc", ".mds", ".ccd")][:4] or list(system.endings[:4])
    text = tr("emu_files_one", endings=either(some))
    if ".cue" in system.endings:
        return text + " " + tr("emu_files_disc")
    return text + " " + tr("emu_files_zip" if system.zipped else "emu_files_no_zip")


def base(way: str) -> str:
    """The emulator a way to play is: Playrax's player for every one of its cores."""
    return "player" if way.startswith("core:") else way


# ── what is the same wherever playing is explained ───────────────────────────
def keys_of(way: str) -> list[tuple[str, str]]:
    """``[(what, key)]`` for an emulator, in words."""
    known, out = KEYS.get(base(way), {}), []
    for what in ("menu", "leave", "save", "load") if known.get("leave") == "menu" else ("leave", "menu", "save", "load"):
        key = known.get(what, "")
        if what == "leave" and key == "menu":
            key = tr("emu_key_in_menu")
        elif key.startswith("2x "):
            key = tr("emu_key_twice", press=key[3:])
        if key:
            out.append((tr(f"emu_key_{what}"), key))
    return out


def playing(way: str, name: str) -> QWidget:
    """The controller, the keys, and how to get out again."""
    box = QWidget()
    column = QVBoxLayout(box)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(12)
    keys = keys_of(way)
    if keys:
        grid = QGridLayout()
        grid.setHorizontalSpacing(22)
        grid.setVerticalSpacing(7)
        for i, (what, key) in enumerate(keys):
            grid.addWidget(label(what, "muted"), i, 0)
            grid.addWidget(label(key, bold=True), i, 1)
        grid.setColumnStretch(2, 1)
        column.addLayout(grid)
    player = base(way) == "player"
    column.addWidget(label(tr("emu_player_menu" if player else "emu_leave_always" if keys else "emu_leave_only"), "muted", wrap=True))
    column.addWidget(label(tr(f"emu_pad_{'player' if player else BY_ID[base(way)].pad}", name=name), "muted", wrap=True))
    return box


class HowTo(PlayraxDialog):
    """Said once for every emulator, before the first game: somebody in full screen without a way out is lost."""

    def __init__(self, name: str, way: str, parent=None, *, starting: bool = True):
        player = base(way) == "player"
        self.not_now = False                                  # only the button that says so calls the game off
        super().__init__(tr("emu_howto_player") if player else tr("emu_howto_title", name=name), parent, resizable=False, subtitle=tr("emu_howto_once") if starting else "")
        self.body.setSpacing(14)
        first = "" if player else BY_ID[base(way)].first
        if first and starting:
            self.body.addWidget(label(tr(f"emu_first_{first}", name=name), wrap=True))
            self.body.addWidget(hline())
        self.body.addWidget(playing(way, name))
        if starting:
            self.add_footer_button(tr("emu_not_now"), on_click=self._not_now)
        self.add_footer_button(tr("emu_start_now") if starting else tr("dlg_close"), "primary", on_click=self.accept).setDefault(True)
        self.body.addStretch()
        self.setFixedWidth(520)
        self.adjustSize()


    def _not_now(self) -> None:
        self.not_now = True
        self.reject()


class HowItWorks(QWidget):
    """The three things there are to it, for whoever starts from nothing."""

    def __init__(self, parent=None):
        super().__init__(parent)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        for number, part in enumerate(("games", "emulator", "bios"), 1):
            line = QHBoxLayout()
            line.setSpacing(14)
            count = label(str(number), "muted", size=13, bold=True)
            count.on_console = list
            line.addWidget(count, 0, Qt.AlignmentFlag.AlignTop)
            words = QVBoxLayout()
            words.setSpacing(3)
            words.addWidget(label(tr(f"emu_how_{part}"), bold=True))
            words.addWidget(label(tr(f"emu_how_{part}_text"), "muted", wrap=True))
            line.addLayout(words, 1)
            column.addLayout(line)


# ── which console ────────────────────────────────────────────────────────────
def _begins(name: str, wanted: str) -> bool:
    """Whether one of the words of a name begins with this: ``ps1`` is in ``cps1`` as well, which nobody means."""
    words = name.lower().replace("/", " ").split()
    return any(systems._plain(" ".join(words[i:])).startswith(wanted) for i in range(len(words)))


class ChooseConsole(PlayraxDialog):
    """All of them, the well-known ones first. ``system`` is which, once somebody has pressed one."""

    def __init__(self, ext, parent=None):
        super().__init__(tr("emu_choose_title"), parent, size=(660, 620), subtitle=tr("emu_choose_sub"))
        self.system = ""
        self.body.setSpacing(12)
        self.search = SearchField(tr("emu_choose_search"))
        self.search.textChanged.connect(self._narrow)
        self.body.addWidget(self.search)
        inner = QWidget()
        column = QVBoxLayout(inner)
        column.setContentsMargins(0, 0, 10, 0)
        column.setSpacing(8)
        self._groups: list[tuple[QWidget, QWidget, list]] = []
        have = ext.count()
        makers: dict[str, list] = {}
        for system in systems.SYSTEMS:
            makers.setdefault(system.maker, []).append(system)
        some = {tr("emu_often"): [systems.BY_ID[i] for i in OFTEN]}
        some.update({maker: found for maker, found in makers.items() if len(found) > 2})
        some[tr("emu_others")] = [s for found in makers.values() if len(found) <= 2 for s in found]
        for name, found in some.items():
            head, holder = section_label(name), QWidget()
            flow = FlowLayout(holder, h_spacing=8, v_spacing=8)
            chips = []
            for system in found:
                one = button(system.name, icon_name="check" if system.id in have else None, on_click=lambda _=False, s=system.id: self._take(s))
                flow.addWidget(one)
                chips.append((system, one))
            column.addWidget(head)
            column.addWidget(holder)
            column.addSpacing(6)
            self._groups.append((head, holder, chips))
        self.nothing = label(tr("emu_choose_none"), "muted", wrap=True)
        self.nothing.hide()
        column.addWidget(self.nothing)
        column.addStretch()
        area = ScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(inner)
        self.body.addWidget(area, 1)
        self.add_footer_button(tr("dlg_cancel"), on_click=self.reject)

    def _narrow(self, text: str) -> None:
        wanted, any_ = systems._plain(text), False
        for n, (head, holder, chips) in enumerate(self._groups):
            shown = 0
            for system, one in chips:
                fits = not wanted or any(_begins(name, wanted) for name in (system.name, system.maker, *system.folders))
                one.setVisible(fits and (n > 0 or not wanted))     # found once, and not again among the well-known
                shown += fits and (n > 0 or not wanted)
            head.setVisible(bool(shown))
            holder.setVisible(bool(shown))
            any_ = any_ or bool(shown)
        self.nothing.setVisible(not any_)

    def _take(self, system: str) -> None:
        self.system = system
        self.accept()


# ── one console ──────────────────────────────────────────────────────────────
class Step(QWidget):
    """One thing a console needs: its number, or a mark once it is there."""

    def __init__(self, number: int, title: str, parent=None):
        super().__init__(parent)
        self.number, self._now = number, None
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(14)
        self.mark = QLabel()
        self.mark.on_console = list
        self.mark.setFixedWidth(24)
        self.mark.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        line.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        self.turning = Spinner(24)
        self.turning.hide()
        line.addWidget(self.turning, 0, Qt.AlignmentFlag.AlignTop)
        self.column = QVBoxLayout()
        self.column.setSpacing(5)
        self.column.addWidget(label(title, size=11.5, bold=True))
        self.text = label("", wrap=True)
        self.hint = label("", "muted", wrap=True, size=9)
        self.trouble = label("", "warning", wrap=True, size=9)
        for part in (self.text, self.hint, self.trouble):
            self.column.addWidget(part)
        self.buttons = QWidget()
        self.flow = FlowLayout(self.buttons, h_spacing=8, v_spacing=8)
        self.column.addWidget(self.buttons)
        line.addLayout(self.column, 1)

    def show_state(self, done: bool, text: str, hint: str = "", trouble: str = "", buttons=(), *, busy: bool = False) -> None:
        """``busy`` has a circle turn in front of it, while it is not known yet. ``buttons`` is ``[(words, variant, icon, what it does)]``. They are only made anew when they are others."""
        t = theme()
        self.turning.setVisible(busy)
        self.mark.setVisible(not busy)
        if done:
            self.mark.setPixmap(icon("check", 20, t.success).pixmap(20, 20))
        else:
            self.mark.setText(f"<b>{self.number}</b>")
        for part, words in ((self.text, text), (self.hint, hint), (self.trouble, trouble)):
            part.setText(words)
            part.setVisible(bool(words))
        now = [b[:3] for b in buttons]
        if now != self._now:
            self._now = now
            while self.flow.count():
                old = self.flow.takeAt(0).widget()
                if old is not None:
                    old.hide()
                    old.deleteLater()
            for words, variant, sign, run in buttons:
                self.flow.addWidget(button(words, variant or None, icon_name=sign or None, on_click=run))
        self.buttons.setVisible(bool(buttons))


class ConsoleWindow(PlayraxDialog):
    """What one console needs and what of it is there."""

    #: How often it looks whether something has arrived.
    EVERY = 1500

    def __init__(self, ext, system: str, parent=None):
        self.ext, self.system = ext, systems.BY_ID[system]
        super().__init__(self.system.name, parent, size=(680, 660), subtitle=tr("emu_console_sub"))
        self._seen: tuple = ()
        self._wrong: list = []
        self._looking = self._other = self._looked = False
        self._came = False                                    # files were seen for the first time, and a search for them has begun
        self._way = ""
        inner = QWidget()
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(0, 0, 10, 0)
        self.lay.setSpacing(18)
        self.games = Step(1, tr("emu_step_games"))
        self.emulator = Step(2, tr("emu_step_emulator"))
        self.bios = Step(3, tr("emu_step_bios"))
        for step in (self.games, self.emulator, self.bios):
            self.lay.addWidget(step)
        self.choice: QWidget | None = None
        self.lay.addWidget(hline())
        self.lay.addWidget(label(tr("emu_playing"), size=11.5, bold=True))
        self.how = QWidget()
        self.lay.addWidget(self.how)
        self.lay.addStretch()
        area = ScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(inner)
        self.body.addWidget(area, 1)
        self.help = self.add_footer_button("", on_click=lambda: ext.open_emulator(self._way), left=True)
        self.help.setToolTip(tr("emu_open_why"))
        self.add_footer_button(tr("emu_done"), "primary", on_click=self.accept)
        self._timer = QTimer(self)
        self._timer.setInterval(self.EVERY)
        self._timer.timeout.connect(self.look)
        self._timer.start()
        self.refresh()
        self.look()

    # ── looking ──────────────────────────────────────────────────────────
    def look(self) -> None:
        """Whether something has come or gone, to one side: a drive may have to wake up for it."""
        if self._looking:
            return
        self._looking = True
        folder, system = self.ext.folder_for(self.system.id), self.system

        def work() -> tuple:
            try:
                there = tuple(sorted((e.name, e.stat().st_size if e.is_file() else 0) for e in os.scandir(folder)))[:5000]
            except OSError:
                there = ()
            return there, roms.strangers(folder, system)

        def done(found) -> None:
            self._looking, self._looked = False, True
            seen, self._wrong = found
            self._came = False
            if seen != self._seen:
                first, self._seen = not self._seen, seen
                if seen and not (first and self.ext.count().get(system.id)):
                    self._came = True
                    self.ext.search()
            self.refresh()

        def failed(_exc) -> None:
            self._looking, self._looked = False, True
        self.ext.api.jobs.run_async(work, on_done=done, on_error=failed, until=self)

    # ── showing ──────────────────────────────────────────────────────────
    def refresh(self) -> None:
        ext, system = self.ext, self.system
        way = ext.usual(system.id)
        name = ext.emulator_name(way)
        self._show_games()
        self._show_emulator(way, name)
        self._show_bios(way, name)
        if way != self._way:
            self._way = way
            fresh = playing(way, name)
            self.lay.replaceWidget(self.how, fresh)
            self.how.hide()
            self.how.deleteLater()
            self.how = fresh
        self.help.setText(tr("emu_open_emulator", name=name))
        self.help.setVisible(base(way) != "player" and ext.ready(way))

    def _show_games(self) -> None:
        ext, system = self.ext, self.system
        count, folder = ext.count().get(system.id, 0), ext.folder_for(system.id)
        # Nothing is known of them before the folder was looked at, and that takes a while with many or large ones.
        busy = not count and (ext.searching or not self._looked or bool(self._seen) and self._came)
        if busy:
            some = ext.so_far.get(system.id, 0)
            text, hint = tr("emu_games_looking_some", count=some) if some else tr("emu_games_looking"), tr("emu_games_looking_hint", folder=short(folder))
        elif count:
            text = tr("emu_games_found_one") if count == 1 else tr("emu_games_found", count=count)
            hint = tr("emu_games_more", folder=short(folder))
        else:
            text = tr("emu_games_put", folder=short(folder))
            hint = what_a_game_is(system) + " " + tr("emu_games_own")
        trouble = " ".join(tr("emu_wrong_archive", file=file) if why == "archive" else
                           tr("emu_wrong_system", file=file, system=systems.BY_ID[why].name) if why else tr("emu_wrong_file", file=file, system=system.name)
                           for file, why in self._wrong)
        self.games.show_state(bool(count), text, hint, trouble, [
            (tr("emu_games_open"), "" if count else "primary", "folder", lambda: ext.open_games_folder(system.id)),
            (tr("emu_games_elsewhere"), "", "", self._elsewhere)], busy=busy)

    def _elsewhere(self) -> None:
        if self.ext.add_folder(self.system.id):
            self._seen = ()
            self.refresh()

    def _show_emulator(self, way: str, name: str) -> None:
        ext, system = self.ext, self.system
        busy, ready = ext.api.jobs.running(f"{ext.id}.{way}"), ext.ready(way)
        player = base(way) == "player"
        if player:
            text = tr("emu_emulator_built_in", system=system.name, core=cores.name_of(way[5:]))
        elif ready:
            text = tr("emu_emulator_here", name=name)
        elif busy:
            text = tr("emu_emulator_coming", name=name)
        else:
            text = tr("emu_emulator_get", name=name, system=system.name)
        buttons = [] if ready or busy else [(tr("emu_get", name=name), "primary", "download", lambda: (ext.fetch_emulator(way), self.refresh()))]
        if len(ext.ways(system.id)) > 1 and not self._other:
            buttons.append((tr("emu_other_emulator"), "", "", self._offer_others))
        first = "" if player else BY_ID[base(way)].first
        self.emulator.show_state(ready, text, tr(f"emu_first_{first}", name=name) if first and ready and not ext.has_told(way) else "", "", buttons)

    def _offer_others(self) -> None:
        from .pages import way_choice
        self._other = True
        ext, system = self.ext, self.system.id
        best = next((w for w in ext.ways(system) if ext.ready(w)), ext.ways(system)[0])
        box = way_choice(ext, system, str((ext.config.get("emulators") or {}).get(system) or ""), usual=best)
        box.currentIndexChanged.connect(lambda _i: (ext.set_usual(system, box.currentData() or ""), self.refresh()))
        self.choice = box
        self.emulator.column.addWidget(box)
        self.refresh()

    def _show_bios(self, way: str, name: str) -> None:
        ext, system = self.ext, self.system
        wants = ext.bios_wanted(system.id, way)
        self.bios.setVisible(bool(wants))
        if not wants:
            return
        if wants["here"]:
            self.bios.show_state(True, tr("emu_bios_here"))
            return
        needed, free, folder, ready = wants["needed"], wants["free"], wants["folder"], ext.ready(way)
        files, where = either(wants["names"]), short(folder)
        text, hint = self._bios_words(wants, files, where, name)
        busy = free is not None and ext.api.jobs.running(f"{ext.id}.bios.{free.id}")
        if busy:
            hint = tr("emu_bios_getting")
        elif not ready:
            hint = tr("emu_bios_later", name=name)
        buttons = []
        if free is not None:
            original = free.id == "openbios" and ready and ext.ps1_in_ps3() is not None
            if original:
                buttons.append((tr("emu_ps1_take"), "primary", "check", lambda: (ext.take_ps1(folder), self.refresh())))
            if free.fetched and ready and not busy:
                buttons.append((tr("emu_bios_get_free" if free.id == "openbios" else "emu_bios_get", who=free.who), "" if original else "primary", "download",
                                lambda: (ext.fetch_bios(way, free.id), self.refresh())))
            buttons.append((tr("emu_bios_page", who=free.who), "", "external", lambda: ext.api.ui.open_url(free.page)))
        if wants["guide"]:
            buttons.append((tr("emu_bios_guide", name=name), "", "external", lambda: ext.api.ui.open_url(wants["guide"])))
        if ready and not busy:
            first = "primary" if needed and not (free and free.fetched) else ""
            if wants["inside"]:
                buttons.append((tr("emu_open_emulator", name=name), first, "", lambda: ext.open_emulator(way)))
            else:
                buttons.append((tr("emu_bios_open"), first, "folder", lambda: ext.open_bios_folder(folder)))
            if needed and system.id not in (ext.config.get("bios_ignored") or []):
                buttons.append((tr("emu_bios_anyway"), "", "", lambda: (ext.ignore_bios(system.id), self.refresh())))
        self.bios.show_state(False, text, hint, "", buttons)

    def _bios_words(self, wants: dict, files: str, where: str, name: str) -> tuple[str, str]:
        """What is said of a file that is missing: whether somebody gives it away, and if not, that it is the person's to get."""
        system, free, own = self.system, wants["free"], wants["own"]
        called = tr("emu_bios_like" if wants["like"] else "emu_bios_called", files=files)
        goes = tr("emu_bios_inside", name=name) if wants["inside"] else tr("emu_bios_folder", folder=where)
        if not wants["needed"]:
            more = tr(f"emu_free_{free.id}_how") if free else ""
            return tr("emu_bios_optional", system=system.name), " ".join(filter(None, (called, more, goes)))
        whose = tr("emu_bios_whose", maker=system.maker)
        if free is None:
            return tr("emu_bios_text", system=system.name), f"{called} {whose} {goes}"
        original = tr("emu_ps1_in_ps3" if self.ext.ps1_in_ps3() is None else "emu_ps1_is_in_ps3") if free.id == "openbios" else ""
        hint = tr(f"emu_free_{free.id}_how", name=name, files=files, folder=where, original=original)
        if own:                                         # one is given away and another is not
            hint += " " + tr("emu_bios_also", files=either(own)) + f" {whose} {goes}"
        elif not free.fetched:
            hint += f" {called} {goes}"
        return tr(f"emu_free_{free.id}", system=system.name), hint


__all__ = ["BOARDS", "ChooseConsole", "ConsoleWindow", "HowItWorks", "HowTo", "base", "either", "keys_of", "playing", "short", "what_a_game_is"]
