"""A game's setup, settings, saves and mods in the window, and the options that hold for all of them.

Every page asks their code what there is, draws it, and hands each change
straight back to it.
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QTimer, QObject, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QSlider, QTabWidget, QVBoxLayout,
                               QWidget)

from playrax.api import tr
from playrax.api.run import Progress, Step, format_size
from playrax.api.ui import Card, FormRow, RunnerCombo, ScrollArea, Spinner, ToggleRow, button, label, section_label

from . import setup
from .keys import Capture


class _Said(QObject):
    """What is being done just now, from a worker's thread to the page."""

    text = Signal(str)


class Page(QWidget):
    """A page that has to ask before it can draw. Subclasses give :meth:`fetch` and :meth:`draw`."""

    preferred_size = (760, 620)

    def __init__(self, shelf, parent=None):
        super().__init__(parent)
        self.shelf, self.api, self.service = shelf, shelf.api, shelf.service
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 10, 4, 4)
        outer.setSpacing(8)
        top = QHBoxLayout()
        self.spinner = Spinner(16)
        top.addWidget(self.spinner)
        self.word = label("", "muted", wrap=True)
        top.addWidget(self.word, 1)
        outer.addLayout(top)
        self.scroll = ScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(ScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll, 1)
        self._said = _Said()
        self._said.text.connect(self.say)
        self._asked = 0
        self.reload()

    def say(self, text: str) -> None:
        self.word.setText(text)
        self.word.setVisible(bool(text))

    def progress(self) -> Progress:
        said = self._said
        return Progress(report=lambda text, done, total: said.text.emit(f"{text}  {done}/{total}" if total else text))

    # ── asking and drawing ──
    def fetch(self):
        raise NotImplementedError

    def draw(self, said, lay: QVBoxLayout) -> None:
        raise NotImplementedError

    def reload(self) -> None:
        self._asked += 1
        asked = self._asked
        self.spinner.show()

        def ask():
            self.service.ensure()
            return self.fetch()

        def answered(said):
            if asked != self._asked:
                return
            self.spinner.hide()
            self.say("")
            at = self.scroll.verticalScrollBar().value()
            body = QWidget()
            lay = QVBoxLayout(body)
            lay.setContentsMargins(0, 0, 10, 0)
            lay.setSpacing(10)
            self.draw(said, lay)
            lay.addStretch()
            self.scroll.setWidget(body)
            self.scroll.verticalScrollBar().setValue(at)

        def failed(exc):
            if asked != self._asked:
                return
            self.spinner.hide()
            self.say(str(exc))
            if self.service.setup() is not None:           # their code is being built: look again shortly
                QTimer.singleShot(2000, self, self.reload)

        self.api.jobs.run_async(ask, on_done=answered, on_error=failed, until=self)

    def do(self, fn, *, reload: bool = True, done=None) -> None:
        """One change, off the interface's thread, and the page asked for again."""
        self.spinner.show()

        def over(answer):
            self.spinner.hide()
            if done:
                done(answer)
            if reload:
                self.reload()

        def failed(exc):
            self.spinner.hide()
            self.reload()
            self.api.ui.alert(tr("recomp_title"), str(exc), kind="error")

        self.api.jobs.run_async(fn, on_done=over, on_error=failed, until=self)

    def ask(self, cmd: str, args: dict | None = None, **more) -> None:
        self.do(lambda: self.service.call(cmd, args), **more)


def _combo() -> QComboBox:
    """A list that keeps to its place: a long name in it must not push the page wider than its window."""
    box = QComboBox()
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    box.setMinimumContentsLength(14)
    box.setMinimumWidth(190)
    return box


def _row(*widgets, stretch: int = -1) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(8)
    for i, widget in enumerate(widgets):
        row.addWidget(widget, 1 if i == stretch else 0)
    if stretch < 0:
        row.addStretch()
    return row


class GamePage(Page):
    def __init__(self, ctl, parent=None):
        self.ctl, self.id, self.recomp = ctl, ctl.game_id, ctl.recomp
        super().__init__(ctl.shelf, parent)

    def title(self) -> str:
        return ""

    def close_dialog(self) -> None:
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QDialog):
            parent = parent.parentWidget()
        if parent is not None:
            parent.accept()


# ── setting it up ────────────────────────────────────────────────────────────
class SetupPage(GamePage):
    _last_folder = ""              # where the file before this one was: the next is usually beside it

    def title(self) -> str:
        return tr("recomp_tab_setup")

    def fetch(self):
        return self.shelf.ask_status(self.id)

    def draw(self, said: setup.Setup, lay) -> None:
        self.shelf.sync()
        game = self.ctl.game()
        if game is not None:
            self.api.games.updated(game)
        head = Card()
        head.add(label(tr("recomp_ready") if said.ready else tr("recomp_needs_setup"), bold=True, size=12))
        why = setup.why_not(said)
        if why:
            head.add(label(why, "muted", wrap=True))
        if said.problem:
            head.add(label(said.problem, "error", wrap=True))
        if said.system_old:
            head.add(label(tr("recomp_system_old", what=", ".join(said.system_old)), "error", wrap=True))
        lay.addWidget(head)

        if said.files:
            card = Card()
            card.add(section_label(tr("recomp_your_files")))
            card.add(label(tr("recomp_your_files_note"), "muted", wrap=True, size=9))
            for row in said.files:
                card.add(self._file(row))
            lay.addWidget(card)

        if said.options:
            card = Card()
            card.add(section_label(tr("recomp_extras")))
            for option, name, note, on in said.options:
                toggle = ToggleRow(name, note, on)
                toggle.toggled.connect(lambda state, option=option: self.ask("set_prepare_opts", {"id": self.id, "opts": {option: state}}))
                card.add(toggle)
            lay.addWidget(card)

        buttons = []
        if not said.ready or said.label:
            text = tr("recomp_set_up") if not said.ready else tr("recomp_set_up_again")
            run = button(text, "primary", on_click=lambda: self._run(said))
            run.setEnabled(said.can_run and not self.api.process.busy(self.ctl.game()))
            buttons.append(run)
        if said.spare:
            buttons.append(button(setup.spare_words(said), on_click=self._free))
        if buttons:
            lay.addLayout(_row(*buttons))
        if said.label and not said.ready:
            lay.addWidget(label(said.label, "faint", wrap=True, size=9))

        if said.actions:
            card = Card()
            card.add(section_label(tr("recomp_more_of_the_game")))
            for action, name, note, kind in said.actions:
                press = button(name, "danger" if kind == "clear" else None, on_click=lambda _=False, a=action, n=name, k=kind: self._action(a, n, k))
                card.body.addLayout(_row(press, label(note, "muted", wrap=True, size=9), stretch=1))
            lay.addWidget(card)

    def _file(self, row: setup.File) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(3)
        name = row.label + (f"  ({tr('recomp_optional')})" if row.optional else "")
        lay.addWidget(label(name, wrap=True, bold=True))
        if row.help:
            lay.addWidget(label(row.help, "muted", wrap=True, size=9))
        if row.included:
            where = tr("recomp_included")
        elif row.path:
            where = f"{row.path}   ({tr('recomp_found')})" if row.found else row.path
        else:
            where = tr("recomp_not_chosen")
        lay.addWidget(label(where, "faint", wrap=True, size=9))
        buttons = []
        if row.file:
            buttons.append(button(tr("recomp_choose_file"), compact=True, on_click=lambda: self._pick(row, folder=False)))
        if row.folder:
            buttons.append(button(tr("recomp_choose_folder"), compact=True, on_click=lambda: self._pick(row, folder=True)))
        if row.path and not row.found and row.id:
            buttons.append(button(tr("recomp_clear"), compact=True, on_click=lambda: self.do(lambda: setup.pick_file(self.service, self.id, row, ""))))
        lay.addLayout(_row(*buttons))
        return box

    def _pick(self, row: setup.File, folder: bool) -> None:
        start = row.path or self._last_folder
        chosen = self.api.ui.ask_folder(row.label, start) if folder else self.api.ui.ask_file(row.label, row.filters(), start)
        if chosen:
            self._last_folder = str(Path(chosen).parent)
            self.do(lambda: setup.pick_file(self.service, self.id, row, str(chosen)))

    def _run(self, said: setup.Setup) -> None:
        title = tr("recomp_setting_up_named", name=self.ctl.spec.name)

        def work(progress):
            setup.run(self.service, self.id, progress)
            self.shelf.ask_status(self.id)

        def done():
            self.shelf.sync()
            self.ctl.refresh()

        if self.ctl.start(title, [Step(title, work)], done):
            self.close_dialog()

    def _free(self) -> None:
        if self.api.ui.confirm(tr("recomp_free_title"), tr("recomp_free_text"), ok_text=tr("recomp_free_ok")):
            self.ask("free_up_space", {"id": self.id})

    def _action(self, action: str, name: str, kind: str) -> None:
        if kind == "clear" and not self.api.ui.confirm(name, tr("recomp_clear_text"), ok_text=name, danger=True):
            return
        self.ask("game_action", {"id": self.id, "action": action}, reload=False)


# ── its own settings ─────────────────────────────────────────────────────────
class SettingsPage(GamePage):
    advanced = False

    def title(self) -> str:
        return tr("recomp_tab_settings")

    def fetch(self):
        said = setup.read(self.service.call("game_setup", {"id": self.id}))
        versions = self._quietly("versions", {"id": self.recomp}) or []
        programs = self._quietly("start_with_programs", {"id": self.recomp}) or []
        return said, versions, programs, self.shelf.folders()

    def _quietly(self, cmd, args):
        try:
            return self.service.call(cmd, args)
        except Exception as exc:                           # noqa: BLE001 – a part of the page that can do without
            self.api.log.info("recomp: %s: %s", cmd, exc)
            return None

    def draw(self, said, lay) -> None:
        settings, versions, programs, folders = said
        groups: dict[str, list] = {}
        for choice in settings.choices:
            if choice.advanced and not self.advanced:
                continue
            groups.setdefault(choice.group, []).append(choice)
        for group, choices in groups.items():
            card = Card()
            if group:
                card.add(section_label(group))
            for choice in choices:
                card.add(self._choice(choice))
            lay.addWidget(card)
        if not settings.choices:
            lay.addWidget(label(tr("recomp_no_settings"), "muted", wrap=True))
        if any(c.advanced for c in settings.choices):
            more = ToggleRow(tr("recomp_advanced"), "", self.advanced)
            more.toggled.connect(self._show_advanced)
            lay.addWidget(more)

        record = self.ctl.record()
        card = Card()
        card.add(section_label(tr("recomp_updates_and_files")))
        auto = ToggleRow(tr("recomp_auto_update"), tr("recomp_auto_update_note"), bool(record.get("auto_update")))
        auto.toggled.connect(lambda on: self._option(autoUpdate=on))
        card.add(auto)
        rebuild = ToggleRow(tr("recomp_rebuild"), tr("recomp_rebuild_note"), bool(record.get("rebuild_after_update")))
        rebuild.toggled.connect(lambda on: self._option(rebuildAfterUpdate=on))
        card.add(rebuild)
        if versions:
            box = _combo()
            for v in versions:
                box.addItem(f"{v.get('name') or v.get('tag')}  ·  {str(v.get('date') or '')[:10]}", v.get("tag"))
            box.setCurrentIndex(max(0, box.findData(record.get("tag"))))
            card.body.addLayout(_row(label(tr("recomp_version")), box, button(tr("recomp_install_version"), on_click=lambda: self._version(box.currentData())), stretch=1))
        if programs:
            box = _combo()
            box.addItems(programs)
            box.setCurrentIndex(max(0, box.findText(str(record.get("exe") or ""))))
            box.textActivated.connect(lambda name: self.ask("set_exe", {"id": self.recomp, "path": f"{record.get('path')}/{name}"}))
            card.body.addLayout(_row(label(tr("recomp_program")), box, stretch=1))
        here = str(record.get("path") or "")
        others = [f for f in folders if here and not here.startswith(f.rstrip("/") + "/")]
        card.body.addLayout(_row(button(tr("recomp_open_folder"), on_click=self.ctl.open_folder),
                                 *[button(tr("recomp_move_to", folder=f), on_click=lambda _=False, f=f: self._move(f)) for f in others]))
        other = self.ctl.other_build()
        if other:
            card.body.addLayout(_row(button(tr(f"recomp_change_to_{other}"), on_click=self.ctl.change_build)))
        lay.addWidget(card)

    def _show_advanced(self, on: bool) -> None:
        self.advanced = on
        self.reload()

    def _choice(self, choice: setup.Choice) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 3, 0, 3)
        lay.setSpacing(3)
        if choice.bindings:
            return self._bindings(choice, box, lay)
        row = QHBoxLayout()
        row.addWidget(label(choice.label, wrap=True), 1)
        if choice.slider:
            row.addWidget(self._slider(choice))
        else:
            combo = _combo()
            combo.addItems(list(choice.choices))
            if choice.own:
                combo.insertItem(0, choice.own)            # a value the game holds that is none of theirs
                combo.setCurrentIndex(0)
            else:
                combo.setCurrentIndex(choice.current)
            combo.setEnabled(choice.applies)
            shift = 1 if choice.own else 0
            combo.activated.connect(lambda i, c=choice: i - shift >= 0 and self.ask("set_game_setting", {"id": self.id, "setting": c.id, "choice": i - shift}))
            row.addWidget(combo)
        lay.addLayout(row)
        if choice.help:
            lay.addWidget(label(choice.help, "muted", wrap=True, size=9))
        return box

    def _slider(self, choice: setup.Choice) -> QWidget:
        low, high, step, value = choice.slider
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        bar = QSlider(Qt.Orientation.Horizontal)
        bar.setRange(0, max(1, round((high - low) / step)))
        try:
            now = float("".join(c for c in value if c in "0123456789.-"))
        except ValueError:
            now = low
        bar.setValue(round((now - low) / step))
        bar.setFixedWidth(180)
        bar.setEnabled(choice.applies)
        said = label(value)
        said.setMinimumWidth(54)
        at = lambda: low + bar.value() * step              # noqa: E731
        bar.valueChanged.connect(lambda _: said.setText(f"{at():g}"))
        set_it = lambda: self.ask("set_game_slider", {"id": self.id, "setting": choice.id, "value": at()})  # noqa: E731
        bar.sliderReleased.connect(set_it)
        bar.actionTriggered.connect(lambda action: action != 7 and set_it())     # keys and clicks; 7 is dragging
        row.addWidget(bar)
        row.addWidget(said)
        return holder

    def _bindings(self, choice: setup.Choice, box, lay) -> QWidget:
        head = [label(choice.label, bold=True), button(tr("recomp_reset_keys"), compact=True,
                on_click=lambda: self.ask("reset_game_bindings", {"id": self.id, "setting": choice.id}))]
        lay.addLayout(_row(*head, stretch=0))
        if choice.help:
            lay.addWidget(label(choice.help, "muted", wrap=True, size=9))
        for action, name, bound, pad in choice.bindings:
            press = button("  ·  ".join(bound) or tr("recomp_no_key"), compact=True, on_click=lambda _=False, a=action, n=name, k=bound, p=pad: self._bind(choice, a, n, list(k), p, add=False))
            add = button("+", compact=True, on_click=lambda _=False, a=action, n=name, k=bound, p=pad: self._bind(choice, a, n, list(k), p, add=True))
            press.setEnabled(choice.applies)
            add.setEnabled(choice.applies and len(bound) < choice.most)
            clear = button("×", compact=True, on_click=lambda _=False, a=action: self.ask("set_game_binding", {"id": self.id, "setting": choice.id, "action": a, "keys": []}))
            clear.setEnabled(choice.applies and bool(bound))
            lay.addLayout(_row(label(name, wrap=True), press, add, clear, stretch=0))
        return box

    def _bind(self, choice, action: str, name: str, bound: list, pad: bool, add: bool) -> None:
        ask = Capture(self.api, name, pad=pad, parent=self.window())
        if ask.exec() != QDialog.DialogCode.Accepted:
            return
        keys = [*bound, ask.name] if add else [ask.name]
        self.ask("set_game_binding", {"id": self.id, "setting": choice.id, "action": action, "keys": list(dict.fromkeys(keys))})

    def _option(self, **changed) -> None:
        asked = {"id": self.recomp, "args": None, "autoUpdate": None, "rebuildAfterUpdate": None, "modsAuto": None, **changed}
        self.ask("set_game_options", asked, reload=False)

    def _version(self, tag: str) -> None:
        if not tag or tag == self.ctl.record().get("tag"):
            return
        title = tr("recomp_updating", name=self.ctl.spec.name)
        from . import work

        def get(progress):
            work.install(self.service, self.recomp, progress, tag=tag)
            self.shelf.updated(self.recomp)
            self.shelf.after_install(self.recomp, progress)

        if self.ctl.start(title, [Step(title, get)]):
            self.close_dialog()

    def _move(self, folder: str) -> None:
        title = tr("recomp_moving", name=self.ctl.spec.name)

        def move(progress):
            def heard(name, said, progress):
                if name == "move":
                    progress.stage("disk")
                    progress.text(title, int(said.get("done") or 0), int(said.get("total") or 0))
            self.service.follow("move_game", {"id": self.recomp, "to": folder, "useThere": False}, progress, hears=heard, cancel="")

        if self.ctl.start(title, [Step(title, move)]):
            self.close_dialog()


# ── saves, backups, mods ─────────────────────────────────────────────────────
def _when(stamp) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(int(stamp or 0)))


class SavesPage(GamePage):
    def title(self) -> str:
        return tr("recomp_tab_saves")

    def fetch(self):
        saves, backups, mods, log = {}, [], None, None
        for name, cmd, args in (("saves", "saves_info", {"id": self.id}), ("backups", "backups", {"id": self.recomp}),
                                ("mods", "mods_state", {"id": self.id}), ("log", "recent_log", {"id": self.id, "since": 0})):
            try:
                said = self.service.call(cmd, args)
            except Exception as exc:                       # noqa: BLE001 – a game without saves has no such page part
                self.api.log.info("recomp: %s: %s", cmd, exc)
                continue
            if name == "saves":
                saves = said or {}
            elif name == "backups":
                backups = said or []
            elif name == "mods":
                mods = said
            else:
                log = said
        return saves, backups, mods, log

    def draw(self, said, lay) -> None:
        saves, backups, mods, log = said
        card = Card()
        card.add(section_label(tr("recomp_saves")))
        if not saves.get("spots"):
            card.add(label(tr("recomp_no_saves"), "muted", wrap=True))
        else:
            for spot in saves["spots"]:
                card.add(label(spot.get("path", ""), "faint", wrap=True, size=9))
            card.body.addLayout(_row(button(tr("recomp_back_up_now"), on_click=lambda: self.ask("saves_backup", {"id": self.id})),
                                     button(tr("recomp_open_saves"), on_click=lambda: self.ask("saves_open", {"id": self.id}, reload=False))))
            for copy in (saves.get("local") or [])[:12]:
                text = f"{_when(copy.get('when'))}  ·  {format_size(int(copy.get('size') or 0))}"
                card.body.addLayout(_row(label(text), button(tr("recomp_restore"), compact=True,
                                    on_click=lambda _=False, c=copy: self._restore("saves_restore", {"id": self.id, "name": c.get("name"), "v": None}, _when(c.get("when")))), stretch=0))
        lay.addWidget(card)

        card = Card()
        card.add(section_label(tr("recomp_backups")))
        card.add(label(tr("recomp_backups_note"), "muted", wrap=True, size=9))
        card.body.addLayout(_row(button(tr("recomp_back_up_now"), on_click=lambda: self.ask("backup_now", {"id": self.recomp}))))
        for copy in backups[:8]:
            text = f"{_when(copy.get('when'))}  ·  {format_size(int(copy.get('size') or 0))}"
            card.body.addLayout(_row(label(text), button(tr("recomp_restore"), compact=True,
                                on_click=lambda _=False, c=copy: self._restore("restore_backup", {"id": self.recomp, "name": c.get("name")}, _when(c.get("when")))), stretch=0))
        lay.addWidget(card)

        if mods:
            card = Card()
            card.add(section_label(tr("recomp_mods")))
            for mod in mods.get("installed") or []:
                card.body.addLayout(_row(label(f"{mod.get('name')}  {mod.get('version') or ''}"), button(tr("recomp_remove"), "danger", compact=True,
                                    on_click=lambda _=False, m=mod: self.ask("mod_remove", {"id": self.id, "full": m.get("full")})), stretch=0))
            for other in mods.get("others") or []:
                card.add(label(str(other), "muted"))
            card.body.addLayout(_row(button(tr("recomp_open_mods"), on_click=lambda: self.ask("open_mods", {"id": self.id}, reload=False))))
            community = mods.get("community")
            if community:
                card.add(button(tr("recomp_browse_mods"), "ghost", on_click=lambda: self.api.ui.open_url(f"https://thunderstore.io/c/{community}/")))
            elif mods.get("gamebanana"):
                card.add(button(tr("recomp_browse_mods"), "ghost", on_click=lambda: self.api.ui.open_url(f"https://gamebanana.com/games/{mods['gamebanana']}")))
            lay.addWidget(card)

        card = Card()
        card.add(section_label(tr("recomp_if_it_fails")))
        row = [button(tr("recomp_clean_start"), on_click=lambda: self.ask("clean_start_next", {"id": self.recomp}, reload=False,
                                                                           done=lambda _: self.api.ui.toast(tr("recomp_clean_start_done"), "success")))]
        if log:
            row.append(button(tr("recomp_open_log"), on_click=lambda: self.api.ui.open_path(log[0])))
        row.append(button(tr("recomp_engine_log"), on_click=lambda: self.api.ui.open_path(self.service.log_file)))
        card.body.addLayout(_row(*row))
        if log and log[1]:
            card.add(label(str(log[1])[-1600:], "faint", wrap=True, size=8))
        lay.addWidget(card)

    def _restore(self, cmd: str, args: dict, when: str) -> None:
        if self.api.ui.confirm(tr("recomp_restore_title"), tr("recomp_restore_text", when=when), ok_text=tr("recomp_restore"), danger=True):
            self.ask(cmd, args)


PAGES = (SetupPage, SettingsPage, SavesPage)


class SetupWindow(QDialog):
    """A game's three pages in a window of their own, opened from its Set Up button."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setWindowTitle(ctl.spec.name)
        self.resize(760, 660)
        lay = QVBoxLayout(self)
        lay.addWidget(label(ctl.spec.name, "title", wrap=True))
        tabs = QTabWidget()
        first = SetupPage(ctl)
        tabs.addTab(first, first.title())
        made = {0}

        def fill(index: int) -> None:                      # the others ask only once they are looked at
            if index in made:
                return
            made.add(index)
            tabs.widget(index).layout().addWidget(PAGES[index](ctl))

        for kind in PAGES[1:]:
            holder = QWidget()
            QVBoxLayout(holder).setContentsMargins(0, 0, 0, 0)
            tabs.addTab(holder, tr({SettingsPage: "recomp_tab_settings", SavesPage: "recomp_tab_saves"}[kind]))
        tabs.currentChanged.connect(fill)
        lay.addWidget(tabs, 1)
        lay.addWidget(button(tr("recomp_close"), on_click=self.accept), alignment=Qt.AlignmentFlag.AlignRight)
        self.finished.connect(self._closed)

    def _closed(self) -> None:
        service = self.ctl.shelf.service
        if service.running():                              # what was picked and not set up goes, as with theirs
            self.ctl.shelf.api.jobs.run_async(service.call, "setup_end", {"id": self.ctl.game_id}, on_error=lambda _exc: None)


class ProtonPage(QWidget):
    """Which Proton a Windows game runs with. Their launcher has nothing for that, so Playrax keeps it."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 12, 10, 12)
        lay.setSpacing(12)
        card = Card()
        self.runner = RunnerCombo()
        self.runner.set_current_id(ctl.proton())
        self.runner.currentIndexChanged.connect(lambda _i: ctl.use_proton(self.runner.current_id()))
        card.add(FormRow(tr("recomp_proton"), self.runner, tr("recomp_proton_hint")))
        card.add(label(tr("recomp_proton_shared"), "muted", wrap=True, size=9))
        row = QHBoxLayout()
        row.addWidget(button(tr("recomp_proton_all"), icon_name="sliders", compact=True, on_click=lambda: ctl.api.ui.open_settings("runners")))
        row.addStretch()
        card.body.addLayout(row)
        lay.addWidget(card)
        lay.addStretch()


# ── what holds for every game ────────────────────────────────────────────────
TOGGLES = ("proton", "auto_install", "check_updates", "auto_update_all", "backup_before_update", "keep_downloads", "hide_ai")


class OptionsPage(Page):
    """Settings → RecompLauncher: their launcher-wide options, as their code keeps them."""

    def fetch(self):
        state = self.service.call("get_state")
        return state, self.service.call("libraries"), self.service.builder.version, self.service.version_now()

    def draw(self, said, lay) -> None:
        state, libraries, built, running = said
        settings = state.get("settings") or {}
        card = Card()
        for key in TOGGLES:
            row = ToggleRow(tr(f"recomp_opt_{key}"), tr(f"recomp_opt_{key}_note"), bool(settings.get(key)))
            row.toggled.connect(lambda on, key=key: self._set(**{key: on}))
            card.add(row)
        lay.addWidget(card)

        card = Card()
        card.add(section_label(tr("recomp_folders")))
        for lib in libraries or []:
            text = f"{lib.get('path')}  ·  {tr('recomp_free_space', size=format_size(int(lib.get('free') or 0)))}"
            row = [label(text, wrap=True)]
            if lib.get("default"):
                row.append(label(tr("recomp_default_folder"), "muted"))
            else:
                row.append(button(tr("recomp_make_default"), compact=True, on_click=lambda _=False, p=lib.get("path"): self._default(settings, p)))
                row.append(button(tr("recomp_remove"), compact=True, on_click=lambda _=False, p=lib.get("path"): self._set(library_dirs=[d for d in settings.get("library_dirs") or [] if d != p])))
            card.body.addLayout(_row(*row, stretch=0))
        card.body.addLayout(_row(button(tr("recomp_add_folder"), on_click=lambda: self._add(settings, "library_dirs"))))
        lay.addWidget(card)

        card = Card()
        card.add(section_label(tr("recomp_rom_folders")))
        card.add(label(tr("recomp_rom_folders_note"), "muted", wrap=True, size=9))
        for folder in settings.get("rom_dirs") or []:
            card.body.addLayout(_row(label(str(folder), wrap=True), button(tr("recomp_remove"), compact=True,
                                on_click=lambda _=False, f=folder: self._set(rom_dirs=[d for d in settings.get("rom_dirs") or [] if d != f])), stretch=0))
        card.body.addLayout(_row(button(tr("recomp_add_folder"), on_click=lambda: self._add(settings, "rom_dirs"))))
        lay.addWidget(card)

        card = Card()
        card.add(section_label(tr("recomp_their_code")))
        card.add(label(tr("recomp_their_code_note", version=built or running or "-"), "muted", wrap=True, size=9))
        card.body.addLayout(_row(button(tr("recomp_check_now"), on_click=self._update_engine),
                                 button(tr("recomp_project_page"), on_click=lambda: self.api.ui.open_url("https://github.com/elripalda/RecompLauncher"))))
        lay.addWidget(card)

    def _set(self, **changed) -> None:
        def save():
            settings = dict(self.service.call("get_state").get("settings") or {})
            settings.update(changed)
            self.service.call("save_settings", {"settings": settings})

        self.do(save, done=lambda _: self.shelf.sync())

    def _default(self, settings: dict, path: str) -> None:
        others = [d for d in settings.get("library_dirs") or [] if d != path]
        if settings.get("library_dir"):
            others.append(settings["library_dir"])
        self._set(library_dir=path, library_dirs=others)

    def _add(self, settings: dict, key: str) -> None:
        chosen = self.api.ui.ask_folder(tr("recomp_add_folder"))
        if chosen:
            self._set(**{key: [*(settings.get(key) or []), str(chosen)]})

    def _update_engine(self) -> None:
        progress = self.progress()

        def update():
            release = self.service.builder.newest()
            if not self.service.builder.wanted(release) and self.service.builder.ready():
                return ""
            self.service.stop()
            return self.service.build(progress, release)

        def updated(version):
            self.api.ui.toast(tr("recomp_engine_updated", version=version) if version else tr("recomp_engine_newest"), "success")
            self.shelf.look(force=True)

        self.do(update, done=updated)
