"""The same setup, settings and saves in console mode, as rows Playrax paints in its theme.

Playrax asks a page for its rows about once a second, on the interface's
thread, so what their code said is held here and asked for again after each
change.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer

import time
from pathlib import Path

from PySide6.QtWidgets import QDialog

from playrax.api import tr
from playrax.api.run import Step, format_size
from playrax.api.types import ConsolePage, ConsoleRow

from . import setup
from .keys import Capture
from .pages import TOGGLES


class Held:
    """What was last heard, by a name; asked for again after a change."""

    def __init__(self, shelf):
        self.shelf, self.api, self.service = shelf, shelf.api, shelf.service
        self.said: dict = {}
        self.asking: set = set()
        self.trouble: dict = {}

    def get(self, key, fetch):
        """What is held, or ``None`` while it is on its way for the first time."""
        if key not in self.said and key not in self.asking and key not in self.trouble:
            self.ask(key, fetch)
        return self.said.get(key)

    def ask(self, key, fetch) -> None:
        self.asking.add(key)

        def done(said):
            self.asking.discard(key)
            self.said[key] = said
            self.trouble.pop(key, None)
            self.api.ui.home_changed()

        def failed(exc):
            self.asking.discard(key)
            self.trouble[key] = str(exc)
            self.api.ui.home_changed()
            if self.service.setup() is not None:           # their code is being built: look again shortly
                QTimer.singleShot(3000, lambda: (self.forget(key), self.api.ui.home_changed()))

        self.api.jobs.run_async(fetch, on_done=done, on_error=failed)

    def forget(self, key) -> None:
        self.said.pop(key, None)
        self.trouble.pop(key, None)

    def change(self, key, fetch, fn, done=None) -> None:
        """Do ``fn`` off the interface's thread, then ask again."""

        def over(answer):
            if done:
                done(answer)
            self.ask(key, fetch)

        def failed(exc):
            self.api.ui.toast(str(exc), "error", 8000)
            self.ask(key, fetch)

        self.api.jobs.run_async(fn, on_done=over, on_error=failed)


class Screens:
    def __init__(self, shelf):
        self.shelf, self.api, self.service = shelf, shelf.api, shelf.service
        self.held = Held(shelf)
        self.browsing: dict = {}                       # game id -> (what for, folder shown)
        self.picked_in: dict = {}                      # game id -> where the last file was picked
        self.advanced: set = set()

    def register(self) -> None:
        def ours(game) -> bool:
            ctl = self._ctl(game)
            return ctl is not None and ctl.installed()

        ui = self.api.ui
        ui.console_page(tr("recomp_tab_setup"), self.setup_page, icon="sliders", id="setup", games=True, predicate=ours, order=10)
        ui.console_page(tr("recomp_tab_settings"), self.settings_page, icon="gear", id="settings", games=True, predicate=ours, order=11)
        ui.console_page(tr("recomp_tab_saves"), self.saves_page, icon="folder", id="saves", games=True, predicate=ours, order=12)
        ui.console_page(tr("recomp_title"), self.options_page, icon="gamepad", id="options", order=40)

    def _ctl(self, game):
        if game is None or game.extension_id != self.shelf.ext.id:
            return None
        return self.shelf.games.get(str(game.entry.get("key", "")))

    def opened(self, game_id: str) -> None:
        """A page is about to be opened from a button: ask afresh, and not in the middle of choosing a file."""
        self.browsing.pop(game_id, None)
        for key in [k for k in self.held.said if k[-1] == game_id]:
            self.held.forget(key)

    def _waiting(self, title: str, key) -> ConsolePage:
        why = self.held.trouble.get(key)
        if why:
            return ConsolePage(title, rows=[ConsoleRow(why, lines=6, dim=True), ConsoleRow(tr("recomp_try_again"), icon="refresh", run=lambda: self.held.forget(key))])
        words = "recomp_asking"
        return ConsolePage(title, rows=[ConsoleRow(tr(words), lines=4, dim=True)])

    # ── choosing a file or a folder with a controller ──
    def _browse(self, page_key: str, title: str, chosen, start: str = "", folder: bool = False, extensions: tuple = ()) -> None:
        here = Path(start) if start else Path.home()
        while not here.is_dir() and here != here.parent:
            here = here.parent
        self.browsing[page_key] = (title, chosen, here, folder, extensions)
        self.api.ui.home_changed()

    def _browser(self, page_key: str) -> ConsolePage:
        title, chosen, here, folder, extensions = self.browsing[page_key]

        def go(path: Path):
            self.browsing[page_key] = (title, chosen, path, folder, extensions)
            self.api.ui.home_changed()

        def take(path: Path):
            self.browsing.pop(page_key, None)
            chosen(str(path))
            self.api.ui.home_changed()

        def cancel():
            self.browsing.pop(page_key, None)
            self.api.ui.home_changed()

        rows = [ConsoleRow(tr("recomp_cancel"), icon="chevron_left", id="cancel", run=cancel)]
        if folder:
            rows.append(ConsoleRow(tr("recomp_use_folder"), str(here), icon="check", id="use", run=lambda: take(here)))
        if here != here.parent:
            rows.append(ConsoleRow("..", icon="folder", id="up", run=lambda: go(here.parent)))
        if here == Path.home():
            for mounted in (Path("/run/media"), Path("/mnt")):
                if mounted.is_dir():
                    rows.append(ConsoleRow(str(mounted), icon="folder", id=str(mounted), run=lambda m=mounted: go(m)))
        try:
            inside = sorted(here.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))
        except OSError as exc:
            inside = []
            rows.append(ConsoleRow(str(exc), dim=True))
        wanted = {f".{e.lower().lstrip('.')}" for e in extensions}
        shown = 0
        for path in inside:
            if path.name.startswith(".") or shown >= 300:
                continue
            if path.is_dir():
                rows.append(ConsoleRow(path.name, icon="folder", id=path.name, run=lambda p=path: go(p)))
            elif not folder and (not wanted or path.suffix.lower() in wanted):
                rows.append(ConsoleRow(path.name, format_size(path.stat().st_size), icon="play", id=path.name, run=lambda p=path: take(p)))
            else:
                continue
            shown += 1
        return ConsolePage(title, note=str(here), rows=rows)

    # ── setting up ──
    def setup_page(self, game) -> ConsolePage:
        ctl, title = self._ctl(game), tr("recomp_tab_setup")
        if ctl is None:
            return ConsolePage(title)
        gid = ctl.game_id
        if gid in self.browsing:
            return self._browser(gid)
        key = ("setup", gid)

        def fetch():
            return self.shelf.ask_status(gid)

        said = self.held.get(key, fetch)
        if said is None:
            return self._waiting(title, key)
        running = self.api.jobs.running(game)
        rows = []
        if said.problem:
            rows.append(ConsoleRow(said.problem, lines=4, danger=True))
        for row in said.files:
            where = tr("recomp_included") if row.included else row.path or tr("recomp_not_chosen")
            rows.append(ConsoleRow(row.label, where, value=tr("recomp_optional") if row.optional else "", icon="check" if row.path or row.included else "folder",
                                   id=f"file:{row.id}", lines=3, run=None if row.included else lambda r=row: self._choose(gid, key, fetch, r),
                                   more=(lambda r=row: [ConsoleRow(tr("recomp_clear"), run=lambda: self.held.change(key, fetch, lambda: setup.pick_file(self.service, gid, r, "")))])
                                   if row.path and row.id and not row.found else None))
            if row.help:
                rows.append(ConsoleRow(row.help, dim=True, lines=5, id=f"help:{row.id}"))
        for option, name, note, on in said.options:
            rows.append(ConsoleRow(name, note, on=on, id=f"opt:{option}", run=lambda o=option, v=on: self.held.change(
                key, fetch, lambda: self.service.call("set_prepare_opts", {"id": gid, "opts": {o: not v}}))))
        if running:
            rows.append(ConsoleRow(tr("recomp_setting_up"), dim=True, id="running"))
        elif not said.ready or said.label:
            words = tr("recomp_set_up") if not said.ready else tr("recomp_set_up_again")
            rows.append(ConsoleRow(words, said.label if not said.ready else "", icon="play", look="pill", strong=True, id="run",
                                   dim=not said.can_run, run=(lambda: self._run(ctl, key)) if said.can_run else None))
        if said.spare:
            rows.append(ConsoleRow(setup.spare_words(said), icon="trash", id="spare", run=lambda: self.api.ui.confirm(
                tr("recomp_free_title"), tr("recomp_free_text"), ok_text=tr("recomp_free_ok")) and self.held.change(
                key, fetch, lambda: self.service.call("free_up_space", {"id": gid}))))
        for action, name, note, kind in said.actions:
            rows.append(ConsoleRow(name, note, icon="trash" if kind == "clear" else "folder", id=f"act:{action}", danger=kind == "clear",
                                   run=lambda a=action, n=name, k=kind: self._action(gid, a, n, k)))
        note = tr("recomp_ready") if said.ready else setup.why_not(said)
        return ConsolePage(title, note=f"{ctl.spec.name} · {note}", rows=rows)

    def _choose(self, gid: str, key, fetch, row: setup.File) -> None:
        def chosen(path: str):
            self.picked_in[gid] = str(Path(path).parent)
            self.held.change(key, fetch, lambda: setup.pick_file(self.service, gid, row, path))

        def browse(folder: bool):
            start = str(Path(row.path).parent) if row.path else self.picked_in.get(gid, "")
            self._browse(gid, row.label, chosen, start, folder, row.extensions)

        if row.file and row.folder:
            answer = self.api.ui.ask_choice(row.label, row.help, [tr("recomp_choose_file"), tr("recomp_choose_folder")])
            if answer is not None:
                browse(answer == tr("recomp_choose_folder"))
        else:
            browse(row.folder)

    def _run(self, ctl, key) -> None:
        gid = ctl.game_id
        title = tr("recomp_setting_up_named", name=ctl.spec.name)

        def work(progress):
            setup.run(self.service, gid, progress)
            self.shelf.ask_status(gid)

        def done():
            self.held.forget(key)
            self.shelf.sync()
            ctl.refresh()

        ctl.start(title, [Step(title, work)], done)
        self.api.ui.home_changed()

    def _action(self, gid: str, action: str, name: str, kind: str) -> None:
        if kind == "clear" and not self.api.ui.confirm(name, tr("recomp_clear_text"), ok_text=name, danger=True):
            return
        self.api.jobs.run_async(self.service.call, "game_action", {"id": gid, "action": action},
                                on_error=lambda exc: self.api.ui.toast(str(exc), "error", 8000))

    # ── its settings ──
    def settings_page(self, game) -> ConsolePage:
        ctl, title = self._ctl(game), tr("recomp_tab_settings")
        if ctl is None:
            return ConsolePage(title)
        gid = ctl.game_id
        key = ("settings", gid)

        def fetch():
            return setup.read(self.service.call("game_setup", {"id": gid}))

        said = self.held.get(key, fetch)
        if said is None:
            return self._waiting(title, key)

        def change(cmd, args):
            self.held.change(key, fetch, lambda: self.service.call(cmd, args))

        rows, group = [], None
        for choice in said.choices:
            if choice.advanced and gid not in self.advanced:
                continue
            if choice.group != group:
                group = choice.group
                if group:
                    rows.append(ConsoleRow(group, head=True, id=f"group:{group}"))
            rows += self._choice_rows(gid, choice, change)
        if not said.choices:
            rows.append(ConsoleRow(tr("recomp_no_settings"), dim=True, lines=4))
        if any(c.advanced for c in said.choices):
            rows.append(ConsoleRow(tr("recomp_advanced"), on=gid in self.advanced, id="advanced", run=lambda: self.advanced.symmetric_difference_update({gid})))

        record = ctl.record()
        rows.append(ConsoleRow(tr("recomp_updates_and_files"), head=True, id="updates"))
        for field, name, note in (("autoUpdate", "recomp_auto_update", "auto_update"), ("rebuildAfterUpdate", "recomp_rebuild", "rebuild_after_update")):
            on = bool(record.get(note))
            rows.append(ConsoleRow(tr(name), tr(f"{name}_note"), on=on, id=field, run=lambda f=field, v=on: change(
                "set_game_options", {"id": ctl.recomp, "args": None, "autoUpdate": None, "rebuildAfterUpdate": None, "modsAuto": None, f: not v})))
        other = ctl.other_build()
        if other:
            rows.append(ConsoleRow(tr(f"recomp_change_to_{other}"), icon="refresh", id="build", run=ctl.change_build))
        rows.append(ConsoleRow(tr("recomp_uninstall_ok"), icon="trash", danger=True, id="uninstall", run=ctl.ask_uninstall))
        return ConsolePage(title, note=ctl.spec.name, rows=rows)

    def _choice_rows(self, gid: str, choice: setup.Choice, change) -> list:
        rows = []
        if choice.bindings:
            rows.append(ConsoleRow(choice.label, choice.help, head=True, id=f"c:{choice.id}"))
            for action, name, bound, pad in choice.bindings:
                rows.append(ConsoleRow(name, value="  ·  ".join(bound) or tr("recomp_no_key"), id=f"c:{choice.id}:{action}",
                                       run=(lambda a=action, n=name, p=pad: self._bind(gid, choice, a, n, p, change)) if choice.applies else None))
            rows.append(ConsoleRow(tr("recomp_reset_keys"), icon="refresh", id=f"c:{choice.id}:reset",
                                   run=lambda: change("reset_game_bindings", {"id": gid, "setting": choice.id})))
        elif choice.slider:
            low, high, step, value = choice.slider
            try:
                now = float("".join(c for c in value if c in "0123456789.-"))
            except ValueError:
                now = low

            def turn(way, now=now):
                change("set_game_slider", {"id": gid, "setting": choice.id, "value": min(high, max(low, now + way * step))})

            rows.append(ConsoleRow(choice.label, choice.help, value=value, share=(now - low) / (high - low) if high > low else 0.0,
                                   turn=turn if choice.applies else None, id=f"c:{choice.id}", dim=not choice.applies))
        else:
            current = choice.own or (choice.choices[choice.current] if 0 <= choice.current < len(choice.choices) else "")

            def turn(way, choice=choice):
                if choice.choices:
                    index = (0 if way > 0 else len(choice.choices) - 1) if choice.own else (choice.current + way) % len(choice.choices)
                    change("set_game_setting", {"id": gid, "setting": choice.id, "choice": index})

            rows.append(ConsoleRow(choice.label, choice.help, value=current, turn=turn if choice.applies else None,
                                   run=(lambda turn=turn: turn(1)) if choice.applies else None, id=f"c:{choice.id}", dim=not choice.applies))
        return rows

    def _bind(self, gid: str, choice, action: str, name: str, pad: bool, change) -> None:
        ask = Capture(self.api, name, pad=pad, parent=self.api.window)
        if ask.exec() == QDialog.DialogCode.Accepted:
            change("set_game_binding", {"id": gid, "setting": choice.id, "action": action, "keys": [ask.name]})

    # ── saves, backups, mods ──
    def saves_page(self, game) -> ConsolePage:
        ctl, title = self._ctl(game), tr("recomp_tab_saves")
        if ctl is None:
            return ConsolePage(title)
        gid = ctl.game_id
        key = ("saves", gid)

        def fetch():
            out = {}
            for name, cmd, args in (("saves", "saves_info", {"id": gid}), ("backups", "backups", {"id": ctl.recomp}), ("mods", "mods_state", {"id": gid})):
                try:
                    out[name] = self.service.call(cmd, args)
                except Exception as exc:                   # noqa: BLE001 – a game without saves has no such part
                    self.api.log.info("recomp: %s: %s", cmd, exc)
            return out

        said = self.held.get(key, fetch)
        if said is None:
            return self._waiting(title, key)

        def change(cmd, args):
            self.held.change(key, fetch, lambda: self.service.call(cmd, args))

        def restore(cmd, args, when):
            if self.api.ui.confirm(tr("recomp_restore_title"), tr("recomp_restore_text", when=when), ok_text=tr("recomp_restore"), danger=True):
                change(cmd, args)

        def copies(found, cmd, args_of):
            for copy in found[:8]:
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(copy.get("when") or 0)))
                yield ConsoleRow(when, format_size(int(copy.get("size") or 0)), value=tr("recomp_restore"), icon="clock", id=f"{cmd}:{copy.get('name')}",
                                 run=lambda c=copy, w=when: restore(cmd, args_of(c), w))

        saves = said.get("saves") or {}
        rows = [ConsoleRow(tr("recomp_saves"), head=True, id="saves")]
        if saves.get("spots"):
            rows.append(ConsoleRow(tr("recomp_back_up_now"), icon="download", id="save", run=lambda: change("saves_backup", {"id": gid})))
            rows += copies(saves.get("local") or [], "saves_restore", lambda c: {"id": gid, "name": c.get("name"), "v": None})
        else:
            rows.append(ConsoleRow(tr("recomp_no_saves"), dim=True, lines=3, id="nosaves"))
        rows.append(ConsoleRow(tr("recomp_backups"), head=True, id="backups"))
        rows.append(ConsoleRow(tr("recomp_back_up_now"), tr("recomp_backups_note"), icon="download", id="backup", run=lambda: change("backup_now", {"id": ctl.recomp})))
        rows += copies(said.get("backups") or [], "restore_backup", lambda c: {"id": ctl.recomp, "name": c.get("name")})
        mods = said.get("mods")
        if mods and mods.get("installed"):
            rows.append(ConsoleRow(tr("recomp_mods"), head=True, id="mods"))
            for mod in mods["installed"]:
                rows.append(ConsoleRow(str(mod.get("name")), str(mod.get("version") or ""), value=tr("recomp_remove"), id=f"mod:{mod.get('full')}",
                                       run=lambda m=mod: change("mod_remove", {"id": gid, "full": m.get("full")})))
        rows.append(ConsoleRow(tr("recomp_if_it_fails"), head=True, id="fails"))
        rows.append(ConsoleRow(tr("recomp_clean_start"), icon="refresh", id="clean", run=lambda: self.api.jobs.run_async(
            self.service.call, "clean_start_next", {"id": ctl.recomp}, on_done=lambda _: self.api.ui.toast(tr("recomp_clean_start_done"), "success"))))
        return ConsolePage(title, note=ctl.spec.name, rows=rows)

    # ── what holds for every game ──
    def options_page(self, _game=None) -> ConsolePage:
        title, key = tr("recomp_title"), ("options", "")
        if "options" in self.browsing:
            return self._browser("options")

        def fetch():
            return self.service.call("get_state").get("settings") or {}

        settings = self.held.get(key, fetch)
        if settings is None:
            return self._waiting(title, key)

        def save(**changed):
            def work():
                now = dict(self.service.call("get_state").get("settings") or {})
                now.update(changed)
                self.service.call("save_settings", {"settings": now})

            self.held.change(key, fetch, work, done=lambda _: self.shelf.sync())

        rows = [ConsoleRow(tr(f"recomp_opt_{name}"), tr(f"recomp_opt_{name}_note"), on=bool(settings.get(name)), id=name,
                           run=lambda n=name, v=bool(settings.get(name)): save(**{n: not v})) for name in TOGGLES]
        for setting, head in (("library_dirs", "recomp_folders"), ("rom_dirs", "recomp_rom_folders")):
            rows.append(ConsoleRow(tr(head), head=True, id=head))
            if setting == "library_dirs":
                rows.append(ConsoleRow(str(settings.get("library_dir") or ""), value=tr("recomp_default_folder"), icon="folder", id="default", dim=True))
            for folder in settings.get(setting) or []:
                rows.append(ConsoleRow(str(folder), value=tr("recomp_remove"), icon="folder", id=f"{setting}:{folder}",
                                       run=lambda f=folder, s=setting: save(**{s: [d for d in settings.get(s) or [] if d != f]})))
            rows.append(ConsoleRow(tr("recomp_add_folder"), icon="plus", id=f"add:{setting}", run=lambda s=setting: self._browse(
                "options", tr("recomp_add_folder"), lambda path: save(**{s: [*(settings.get(s) or []), path]}), folder=True)))
        rows.append(ConsoleRow(tr("recomp_check_now"), icon="refresh", id="check", run=lambda: self.shelf.look(
            force=True, done=lambda exc: self.api.ui.toast(str(exc) if exc else tr("recomp_checked"), "error" if exc else "success"))))
        return ConsolePage(title, note=tr("recomp_their_code_note", version=self.service.builder.version or "-"), rows=rows)
