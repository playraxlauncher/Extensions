"""What their code has installed, as games in Playrax's library.

Each is a :class:`~playrax.api.game.GameController`, so it is installed,
updated, played and removed like any other game in Playrax; every one of
those is done by their code. A release that carries several games is as many
games here, as it is in their library.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from playrax.api.game import GameController
from playrax.api.run import Cancelled, GameSpec, InstalledGame, Progress, Step, StepError, resolve

from . import setup, work
from .catalogue import PART

def outside(folder: str) -> list[Path]:
    """The folders beside its own that a port says it keeps things in: Breath of the Wild unpacks the game there, which
    is most of what it takes on the disk. Said in the ``recomplauncher.json`` that comes with it."""
    try:
        said = (Path(folder) / "recomplauncher.json").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return []
    homes = {"local": os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share"),
             "config": os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")}
    named = re.findall(r'\{(local|config)\}/([^"/\\{}]+)', said)
    return list(dict.fromkeys(Path(homes[kind]) / name for kind, name in named if name.strip(". ")))


#: How often their code is asked what is new for the installed games.
LOOK_EVERY = 6 * 3600
#: A game's "process" in Playrax: it lasts as long as their code says the game does.
WHILE = 'while [ -e "$1" ]; do sleep 1; done'


@dataclass(frozen=True)
class Item:
    """One game to have in the library: a release of theirs, or one of the games it carries."""

    id: str                       # theirs: "recomp" or "recomp--game"
    recomp: str
    name: str
    sub: str = ""


def title_of(recomp: str, record: dict, listed, settings: dict, titles: dict) -> str:
    """What a release goes by in the library: the name of the game itself, so that pictures and descriptions are
    found for it, unless somebody has renamed it or asked their launcher for the projects' own names."""
    ui = settings.get("ui") or {}
    game = str(record.get("game") or (listed.game if listed else "") or titles.get(recomp) or "")
    if ui.get("game_names") is False:
        game = ""
    return str((ui.get("names") or {}).get(recomp) or game or record.get("name") or (listed.name if listed else recomp))


def items(installed: dict, sets: dict, catalogue: dict, settings: dict, titles: dict | None = None) -> dict[str, Item]:
    """``{their id: Item}`` for everything installed.

    ``sets`` is their answer about releases that carry several games, as last
    heard; before that the catalogue's own list of them is what there is.
    ``titles`` are the games' names as they were last seen, for before the
    catalogue has been read.
    """
    renamed = (settings.get("ui") or {}).get("names") or {}
    names = {recomp: title_of(recomp, record, catalogue.get(recomp), settings, titles or {}) for recomp, record in installed.items()}
    given = list(names.values())
    out: dict[str, Item] = {}
    for recomp, record in installed.items():
        listed = catalogue.get(recomp)
        name, project = names[recomp], str(record.get("name") or (listed.name if listed else recomp))
        if given.count(name) > 1 and project != name and recomp not in renamed:
            name = f"{name} ({project})"                   # two ports of one game
        known = sets.get(recomp)
        if known:
            editions = known.get("editions") or {}
            games = {str(g["id"]): str(g.get("name") or g["id"]) for g in known.get("games") or [] if g.get("id")}
            leads = [str(g["id"]) for g in known.get("games") or [] if g.get("id") and not g.get("edition_of")]
            parts = [(editions.get(lead) or lead, games.get(editions.get(lead) or lead, lead)) for lead in leads]
        else:
            parts = list(listed.parts) if listed else []
        if len(parts) < 2:
            out[recomp] = Item(recomp, recomp, name)
            continue
        for sub, sub_name in parts:
            full = f"{recomp}{PART}{sub}"
            out[full] = Item(full, recomp, str(renamed.get(full) or sub_name), sub)
    return out


class RecompGame(GameController):
    """One of their games, in Playrax's library."""

    editable_metadata = ("playtime",)

    def __init__(self, shelf: "Shelf", item: Item):
        super().__init__(folder=shelf.ext.dir)
        self.shelf, self.game_id, self.recomp = shelf, item.id, item.recomp
        self.ext_id = shelf.ext.id
        self.game_folder = InstalledGame(shelf.ext.id, shelf.api.storage.path("games", item.id, "x").parent)
        self.describe(item)

    def assets_dir(self) -> Path:
        """Nowhere. The extension's own logo would stand for the game and keep its real pictures from being looked
        for; see :meth:`Shelf.logo` for when nobody has one."""
        return self.game_folder.root / "assets"

    def describe(self, item: Item) -> None:
        """What the catalogue says of it, once there is one, and the name it goes by now."""
        listed = self.shelf.catalogue.loaded().get(item.recomp)
        self.listed = listed is not None
        self.homepage = f"https://github.com/{listed.repo}" if listed and listed.repo.count("/") == 1 else "https://recomplauncher.com/"
        self.spec = GameSpec(
            key=item.id, name=item.name,
            description="\n\n".join(t for t in (listed.blurb, listed.about) if t) if listed else "",
            genres=list(listed.genres) if listed else [], developers=[listed.author] if listed and listed.author else [],
            publishers=[listed.publisher] if listed and listed.publisher else [], game_modes=list(listed.modes) if listed else [],
            release_year=(listed.year or None) if listed else None)

    # ── what it is ──
    def record(self) -> dict:
        return self.shelf.records.entry(self.recomp)

    def installed(self) -> bool:
        return self.shelf.records.there(self.recomp)

    @property
    def platform(self) -> str:
        program = str(self.record().get("exe") or self.record().get("asset") or "")
        if program:
            return "windows" if program.lower().endswith((".exe", ".bat")) else "linux"
        listed = self.shelf.catalogue.get(self.recomp)
        return "windows" if listed and listed.runs() == "proton" else "linux"

    def version(self) -> str:
        record = self.record()
        return str(record.get("version") or record.get("tag") or "")

    def runner_label(self) -> str:
        return (self.shelf.runner_name(self.proton()) or "Proton") if self.platform == "windows" else ""

    def status_text(self) -> str:
        if self.installed() and self.shelf.needs_setup(self.game_id):
            return self.api.tr("recomp_needs_setup")
        return super().status_text()

    def gate(self):
        if not self.installed() or not self.shelf.needs_setup(self.game_id):
            return None
        if (self.shelf.kept("status").get(self.game_id) or {}).get("reason") == "rebuild":
            # Set up once already: an update is waiting to be built, and nothing has to be chosen again.
            return self.api.tr("recomp_finish_update"), lambda game: self.finish_update()
        return self.api.tr("recomp_set_up"), lambda game: self.shelf.open_setup(self)

    def finish_update(self) -> None:
        """Build an updated game from the files chosen before. Their own build does only what is not done yet."""
        def build(progress):
            said = self.shelf.ask_status(self.game_id)
            if not said.ready and said.can_run:
                setup.run(self.shelf.service, self.game_id, progress, said)
                said = self.shelf.ask_status(self.game_id)
            if not said.ready and not said.can_run:            # a file has gone since: its page asks for it
                self.shelf.service.on_gui(lambda: self.shelf.open_setup(self))

        title = self.api.tr("recomp_finishing", name=self.spec.name)
        self.start(title, [Step(title, build)])

    # ── getting it ──
    def install_steps(self, ask):
        folders = self.shelf.folders()
        chosen = None
        if len(folders) > 1:
            chosen = ask.choice(self.spec.name, self.api.tr("recomp_where"), folders)
            if chosen is None:
                return []
        return [Step(self.api.tr("recomp_installing", name=self.spec.name),
                     lambda progress: work.install(self.shelf.service, self.recomp, progress, folder=chosen)),
                Step(self.api.tr("recomp_setting_up"), lambda progress: self.shelf.after_install(self.recomp, progress, fresh=True))]

    def update_waiting(self) -> bool:
        return self.installed() and self.recomp in self.shelf.updates()

    def update_steps(self):
        tag = self.shelf.updates().get(self.recomp)
        if not tag:
            return []

        def get(progress):
            work.install(self.shelf.service, self.recomp, progress, tag=tag)
            self.shelf.updated(self.recomp)

        return [Step(self.api.tr("recomp_updating", name=self.spec.name), get),
                Step(self.api.tr("recomp_setting_up"), lambda progress: self.shelf.after_install(self.recomp, progress))]

    def other_build(self) -> str:
        """``linux`` or ``windows``: the build it could be switched to, or ``""`` where there is only the one."""
        listed = self.shelf.catalogue.get(self.recomp)
        if not listed or not {"linux", "windows"} <= set(listed.systems):
            return ""
        return "linux" if self.platform == "windows" else "windows"

    def change_build(self) -> None:
        system = self.other_build()
        if not system or not self.api.ui.confirm(self.spec.name, self.api.tr("recomp_change_build_text"),
                                                 ok_text=self.api.tr(f"recomp_change_to_{system}")):
            return
        tag = str(self.record().get("tag") or "") or None
        title = self.api.tr("recomp_installing", name=self.spec.name)
        self.start(title, [Step(title, lambda progress: work.install(self.shelf.service, self.recomp, progress, tag=tag, system=system)),
                           Step(self.api.tr("recomp_setting_up"), lambda progress: self.shelf.after_install(self.recomp, progress))])

    def repair_steps(self, ask):
        """The same version again: their install writes the release's files anew and leaves the player's."""
        tag = str(self.record().get("tag") or "") or None
        return [Step(self.api.tr("recomp_installing", name=self.spec.name),
                     lambda progress: work.install(self.shelf.service, self.recomp, progress, tag=tag)),
                Step(self.api.tr("recomp_setting_up"), lambda progress: self.shelf.after_install(self.recomp, progress))]

    def start(self, title, steps, on_success=None) -> bool:
        """As every job of an extension's game, and taking its turn among the downloads."""
        game = self.game()
        if self.api is None or game is None or not steps:
            return False

        def done():
            (on_success or self.refresh)()
            self.shelf.job_over(self.recomp)

        return self.api.jobs.start(game, title, steps, on_success=done, on_error=lambda _exc: self.shelf.job_over(self.recomp), queue="downloads")

    def _install_finished(self) -> None:
        self.refresh()
        self._tell("game_installed")

    def ask_uninstall(self) -> None:
        game = self.game()
        if game is None or self.api.process.busy(game):
            self.api.ui.alert(self.spec.name, self.api.tr("recomp_busy_game"), kind="warning")
            return

        def known(keeps) -> None:
            self._ask_how(keeps is not False)

        # Their question first: can a copy of its saves be made before the folder goes?
        self.api.jobs.run_async(self.shelf.service.call, "uninstall_keeps_saves", {"id": self.recomp},
                                on_done=known, on_error=lambda _exc: known(True))

    def _ask_how(self, keeps: bool) -> None:
        """Remove it, the ways their window offers: with a copy of the saves, all of it, or the folder left alone."""
        tr = self.api.tr
        others = [c.spec.name for c in self.shelf.games.values() if c.recomp == self.recomp and c is not self and c.game_id in self.shelf.wanted]
        text = [tr("recomp_uninstall_text", path=str(self.record().get("path") or ""))]
        if others:
            text.append(tr("recomp_uninstall_pack", names=", ".join(others)))
        if not keeps:
            text.append(tr("recomp_uninstall_no_copy"))
        ways = [(tr("recomp_remove_keeping"), True, True)] if keeps else []
        ways += [(tr("recomp_remove_all"), True, False), (tr("recomp_remove_folder_stays"), False, True)]
        chosen = self.api.ui.ask_choice(tr("recomp_uninstall_title", name=self.spec.name), "\n\n".join(text), [w for w, _d, _k in ways])
        way = next((w for w in ways if w[0] == chosen), None)
        if way is None:
            return
        _words, delete, keep = way
        title = tr("recomp_uninstalling", name=self.spec.name)
        said: dict = {}

        def done():
            self.shelf.forget(self.recomp)
            self._tell("game_uninstalled")
            self._report(said, delete)

        self.start(title, [Step(title, lambda _progress: said.update(self.uninstall(delete, keep)))], done)

    def _report(self, said: dict, delete: bool) -> None:
        """What their code could not do or kept, said as their window says it."""
        tr, path = self.api.tr, str(said.get("path") or "")
        if said.get("left"):
            self.api.ui.toast(tr("recomp_left_in_use", path=path), "warning", 12000)
        elif delete and said.get("kept"):
            self.api.ui.toast(tr("recomp_folder_stayed", path=path), "warning", 12000)
        if said.get("kept_copy"):
            self.api.ui.toast(tr("recomp_copy_kept", path=str(said["kept_copy"])), "info", 12000)
        if said.get("saves_kept"):
            self.api.ui.toast(tr("recomp_saves_kept"), "info", 9000)

    def uninstall(self, delete: bool = True, keep: bool = True) -> dict:
        return self.shelf.service.call("uninstall", {"id": self.recomp, "deleteFiles": delete, "keepSaves": keep}, timeout=1800) or {}

    def open_folder(self) -> None:
        folder = self.record().get("path")
        if folder:
            self.api.ui.open_path(folder)

    def extra_actions(self):
        if not self.installed():
            return []
        return [(self.api.tr("recomp_setup_and_settings"), lambda: self.shelf.open_setup(self)),
                (self.api.tr("recomp_project_page"), lambda: self.api.ui.open_url(self.homepage))]

    def properties_pages(self):
        return self.shelf.ext.properties_pages(self)

    # ── starting it ──
    def launch_entry(self) -> dict:
        kept = self.game_folder.state().get("launch")
        if kept is not None:
            return dict(kept)
        # Never set in Playrax: what was typed into their launcher is shown.
        theirs = str(self.record().get("args") or "")
        return {"args": theirs} if theirs and "%command%" not in theirs else {}

    def launch_options_text(self) -> str:
        """Playrax's launch options for it, written the way their code reads them (which is Steam's way)."""
        command, env = self._with_launch_options(["%command%"], {})
        before_it = self.shelf.proton_words(self)
        command = [part for word in command for part in ((*before_it, word) if word == "%command%" else (word,))]

        def word(text: str) -> str:
            text = str(text).replace('"', "")
            return f'"{text}"' if not text or any(c.isspace() for c in text) else text

        before = [word(f"{name}={value}") for name, value in env.items() if not name.upper().startswith("RECOMPLAUNCHER")]
        return " ".join([*before, *(word(w) for w in command)])

    # ── what a Windows one runs with ──
    def proton(self) -> str:
        """What was chosen for this game, as Playrax writes runners down. "" goes with the usual one, as every other game does."""
        return str(self.game_folder.state().get("proton") or "")

    def use_proton(self, runner_id: str) -> None:
        self.game_folder.save(proton=runner_id or None)
        self.shelf.sync()

    def play(self, game) -> None:
        if not self.installed():
            self.install()
        elif self.shelf.needs_setup(self.game_id):
            self.shelf.open_setup(self)
        else:
            self.shelf.play(self)

    def launch_spec(self):
        raise StepError(self.api.tr("recomp_only_from_playrax"))

    def _games(self) -> list[dict]:
        if self.game_id not in self.shelf.wanted:
            return []
        said = super()._games()
        record = self.record()
        said[0].update(size_path=str(record.get("path") or self.game_folder.root), install_size=int(record.get("size") or 0) or self.install_size,
                       size_paths=[str(p) for p in outside(record.get("path") or "")], movable=False)
        if record.get("proton") and record.get("path"):
            # All of their Windows games run in one folder, which their launcher has beside its own things.
            said[0].update(platform="windows", prefix=str(self.shelf.records.folder / "proton"), program=str(Path(record["path"]) / str(record.get("exe") or "")),
                           proton_version=self.proton(), use_proton=self.use_proton, runner_label=self.runner_label())
        return said


#: Their command begins with the Proton they have found. This puts the chosen one in its place, and leaves everything else to them.
WITH_PROTON = """#!/bin/sh
# Playrax: runs a game of RecompLauncher's with the Proton chosen for it. Used as "with-proton FOLDER %command%".
chosen="$1"; shift
[ -x "$chosen/proton" ] || exec "$@"
case "${1##*/}" in
  proton) shift; exec "$chosen/proton" "$@" ;;
  umu-run) PROTONPATH="$chosen"; export PROTONPATH; exec "$@" ;;
  *) exec "$@" ;;
esac
"""


class Shelf:
    """Their games as Playrax has them, and what is kept between starts about them."""

    def __init__(self, ext, service, records, catalogue):
        self.ext, self.api = ext, ext.api
        self.service, self.records, self.catalogue = service, records, catalogue
        self.state = self.api.storage.store("state.json")
        self.games: dict[str, RecompGame] = {}
        self.wanted: dict[str, Item] = {}
        self.coming: dict[str, Item] = {}              # being installed, by their id
        self.flags: dict[str, Path] = {}               # games running, by release
        self._shown: tuple = ()
        self._runners: dict[str, tuple[float, str]] = {}
        self._flag = 0
        self.checking = False
        self.closed = False
        #: Whoever draws something that depends on what is installed or set up.
        self.watchers: list = []
        for flag in self.api.storage.path("running", "x").parent.iterdir():
            flag.unlink(missing_ok=True)              # left by a Playrax that did not end well

    # ── what is kept ──
    def kept(self, key: str) -> dict:
        said = self.state.peek().get(key)
        return said if isinstance(said, dict) else {}

    def keep(self, key: str, name: str, value) -> None:
        with self.state.edit() as data:
            if value is None:
                data.setdefault(key, {}).pop(name, None)
            else:
                data.setdefault(key, {})[name] = value

    def updates(self) -> dict:
        """``{release id: newer tag}``, as their last check said."""
        return self.kept("updates")

    def updated(self, recomp: str) -> None:
        self.keep("updates", recomp, None)

    def needs_setup(self, game_id: str) -> bool:
        said = self.kept("status").get(game_id)
        return bool(said) and not said.get("ready", True)

    def folders(self) -> list[str]:
        settings = self.records.settings()
        return [str(f) for f in dict.fromkeys([settings.get("library_dir"), *(settings.get("library_dirs") or [])]) if f]

    # ── the library ──
    def controller(self, item: Item) -> RecompGame:
        ctl = self.games.get(item.id)
        if ctl is None:
            ctl = self.games[item.id] = RecompGame(self, item)
            ctl.setup(self.api)
        elif item.name != ctl.spec.name or (not ctl.listed and item.recomp in self.catalogue.loaded()):
            ctl.describe(item)
        return ctl

    def installed_items(self) -> dict[str, Item]:
        there = {rid: rec for rid, rec in self.records.installed().items() if self.records.there(rid)}
        catalogue, titles = self.catalogue.loaded(), self.kept("titles")
        for rid in there:
            listed = catalogue.get(rid)
            if listed and listed.game and titles.get(rid) != listed.game:
                self.keep("titles", rid, listed.game)
        return items(there, self.kept("sets"), catalogue, self.records.settings(), self.kept("titles"))

    def sync(self, tell: bool = True) -> None:
        """Make the library say what is installed. On the interface's thread."""
        if self.closed:
            return
        wanted = self.installed_items()
        for rid, item in list(self.coming.items()):
            if rid not in wanted:
                wanted[rid] = item
        self.wanted = wanted
        for item in wanted.values():
            self.controller(item)
        shown = tuple(sorted((i.id, i.name, self.needs_setup(i.id), str(self.records.entry(i.recomp).get("tag") or ""),
                              self.games[i.id].listed) for i in wanted.values()))
        if shown != self._shown:
            self._shown = shown
            if tell:
                self.api.games.changed()
                self.changed()

    def changed(self) -> None:
        for watcher in list(self.watchers):
            watcher()

    def game_of(self, key: str) -> RecompGame | None:
        return self.games.get(key)

    def install(self, recomp: str) -> bool:
        """Get a game from the store. It is in the library while it comes."""
        recomp = recomp.split(PART)[0]
        have = next((i for i in self.wanted.values() if i.recomp == recomp and i.id in self.games and self.records.there(recomp)), None)
        if have is not None:
            self.show(have.id)
            return False
        listed = self.catalogue.get(recomp)
        item = Item(recomp, recomp, title_of(recomp, {}, listed, self.records.settings(), self.kept("titles")))
        self.coming[recomp] = item
        ctl = self.controller(item)
        self.sync()
        self.api.games.changed()
        started = ctl.install()
        if not started:
            self.job_over(recomp)
        self.changed()
        return started

    def installing(self, recomp: str) -> bool:
        return recomp in self.coming

    def show(self, game_id: str) -> None:
        game = self.api.games.find(game_id)
        if game is not None:
            self.api.ui.select_game(game)

    def job_over(self, recomp: str) -> None:
        self.coming.pop(recomp, None)
        self.sync()
        self.api.games.changed()
        self.changed()

    def forget(self, recomp: str) -> None:
        """A release is gone."""
        with self.state.edit() as data:
            for key in ("sets", "updates", "status", "pushed"):
                for name in [n for n in data.get(key, {}) if n.split(PART)[0] == recomp]:
                    del data[key][name]
        self.coming.pop(recomp, None)
        self.sync()
        self.api.games.changed()
        self.changed()

    # ── asking their code (never on the interface's thread) ──
    def ask_about(self, recomp: str) -> None:
        """What a release is made of, and whether each of its games is set up."""
        sets = self.service.call("recomp_games") or {}
        self.keep("sets", recomp, sets.get(recomp))
        installed = {recomp: self.records.entry(recomp)}
        for item in items(installed, sets, self.catalogue.entries(), self.records.settings()).values():
            self.ask_status(item.id)

    def ask_status(self, game_id: str) -> setup.Setup:
        said = setup.read(self.service.call("game_setup", {"id": game_id}))
        self.keep("status", game_id, {"ready": said.ready, "reason": said.reason, "detail": said.detail})
        return said

    def after_install(self, recomp: str, progress: Progress, fresh: bool = False) -> None:
        """Set up what can be set up without asking anything, the way their launcher does by itself."""
        self.ask_about(recomp)
        settings, record = self.records.settings(), self.records.entry(recomp)
        if not (settings.get("auto_install", True) if fresh else record.get("rebuild_after_update") or settings.get("auto_install", True)):
            return
        mine = items({recomp: record}, self.kept("sets"), self.catalogue.entries(), settings)
        for item in mine.values():
            said = self.ask_status(item.id)
            # Nothing to ask: no files at all on a first install, and on an update the files it already has.
            if said.ready or not said.can_run or (fresh and said.files):
                continue
            try:
                setup.run(self.service, item.id, progress, said)
            except Cancelled:
                raise
            except StepError as exc:                  # the game is installed: what is left is on its setup page
                progress.line(str(exc))
            self.ask_status(item.id)

    def check(self, force: bool = False) -> None:
        """Ask for new versions and where each game stands."""
        newer = self.service.call("check_updates", {"force": force}, timeout=900) or {}
        sets = self.service.call("recomp_games") or {}
        with self.state.edit() as data:
            data["updates"], data["sets"] = newer, sets
        for game_id in items({r: v for r, v in self.records.installed().items() if self.records.there(r)}, sets,
                             self.catalogue.entries(), self.records.settings()):
            try:
                self.ask_status(game_id)
            except StepError as exc:
                self.api.log.info("recomp: %s: %s", game_id, exc)

    def look(self, force: bool = False, done=None) -> None:
        """:meth:`check` in the background, then what follows from it."""
        if self.checking or self.closed:
            return
        self.checking = True

        def over(_answer=None):
            self.checking = False
            self.sync()
            for ctl in list(self.games.values()):
                if ctl.game_id in self.wanted and ctl.installed():
                    ctl.check_for_update_now()
            self.update_by_itself()
            self.changed()
            if done:
                done(None)

        def failed(exc):
            self.checking = False
            self.api.log.info("recomp: looking for updates: %s", exc)
            if done:
                done(exc)

        self.api.jobs.run_async(self.check, force, on_done=over, on_error=failed)

    def update_by_itself(self) -> None:
        """Start the updates their settings say are not to be asked about."""
        everything = bool(self.records.settings().get("auto_update_all"))
        started: set[str] = set()
        for ctl in list(self.games.values()):
            if ctl.game_id not in self.wanted or ctl.recomp in started or ctl.recomp not in self.updates():
                continue
            record, game = ctl.record(), ctl.game()
            if game is not None and (everything or record.get("auto_update")) and not record.get("pinned") and not self.api.process.busy(game):
                started.add(ctl.recomp)
                ctl.update_now()

    # ── playing ──
    def open_setup(self, ctl: RecompGame) -> None:
        self.ext.open_setup(ctl)

    def play(self, ctl: RecompGame) -> None:
        game, tr = ctl.game(), self.api.tr
        if game is None:
            return
        self.api.process.preparing(game, tr("recomp_starting"))
        wanted = ctl.launch_options_text()

        def go():
            self.push_options(ctl, wanted)
            self.service.call("play", {"id": ctl.game_id, "replace": False, "bigPicture": False, "program": None}, timeout=900)

        def over(_answer):
            self.api.process.preparing(game, None)

        def failed(exc: BaseException):
            self.api.process.preparing(game, None)
            why = str(exc)
            if why.startswith(("NEED_COPY", "NEED_REBUILD", "NEED_BUILD", "NEED_FILE")):
                self.keep("status", ctl.game_id, {"ready": False, "reason": "rebuild" if "BUILD" in why else "files", "detail": ""})
                self.api.games.updated(game)
                self.open_setup(ctl)
            elif why.startswith("NEED_UPDATE"):
                self.look(force=True)
                self.api.process.failed(game, tr("recomp_needs_update"))
            elif why.startswith("NEED_PYTHON"):
                self.api.process.failed(game, tr("recomp_needs_python"))
            elif why.startswith("PICK_EXE"):
                self.open_setup(ctl)
                self.api.ui.toast(tr("recomp_pick_program"), "info", 8000)
            else:
                self.api.process.failed(game, why.split("|", 1)[-1] if why.startswith("NEED_") else why)

        self.api.jobs.run_async(go, on_done=over, on_error=failed)

    def runner_name(self, runner_id: str) -> str:
        """What that is called just now. Kept for a moment: every game asks, and it means looking at the disk."""
        when, name = self._runners.get(runner_id, (float("-inf"), ""))
        if time.monotonic() - when > 5:
            found = resolve(runner_id) or resolve("")
            name = found.name if found is not None else ""
            self._runners[runner_id] = (time.monotonic(), name)
        return name

    def proton_words(self, ctl: RecompGame) -> list[str]:
        """What is put in front of a Windows game so that it runs with the Proton chosen in Playrax. Their launcher takes the newest
        one in Steam's folders for all of them, and has nothing to choose another with."""
        if not ctl.record().get("proton"):
            return []
        runner = resolve(ctl.proton()) or resolve("")
        if runner is None or not runner.is_proton:
            return []
        script = self.api.storage.path("with-proton")
        if not script.is_file() or script.read_text(encoding="utf-8") != WITH_PROTON:
            script.write_text(WITH_PROTON, encoding="utf-8")
        script.chmod(0o755)
        return [str(script), str(runner.path)]

    def push_options(self, ctl: RecompGame, wanted: str) -> None:
        """Hand their code the launch options before it starts the game."""
        theirs = str(ctl.record().get("args") or "")
        pushed = self.kept("pushed").get(ctl.recomp)
        mine = " ".join(f'"{word}"' if " " in word else word for word in self.proton_words(ctl))
        if mine and "%command%" in theirs and ctl.game_folder.state().get("launch") is None and (pushed is None or theirs != pushed):
            wanted = theirs.replace("%command%", f"{mine} %command%", 1)            # typed into their launcher: it stays, with the Proton in it
        if wanted == "%command%":
            if ctl.game_folder.state().get("launch") is None and pushed is None:
                return                                # nothing chosen in Playrax: theirs stay as they are
            wanted = ""
        if wanted != theirs:
            self.service.call("set_game_options", {"id": ctl.recomp, "args": wanted, "autoUpdate": None, "rebuildAfterUpdate": None, "modsAuto": None})
        self.keep("pushed", ctl.recomp, wanted)

    def game_said(self, said: dict) -> None:
        """Their code says a game started or stopped."""
        recomp, state = str(said.get("id") or ""), str(said.get("state") or "")
        sub = str(said.get("game") or "")
        if state == "running":
            self.sync()
            key = next((k for k in (sub, f"{recomp}{PART}{sub}", recomp) if k in self.wanted), None) \
                or next((i.id for i in self.wanted.values() if i.recomp == recomp), None)
            game = self.api.games.find(key) if key else None
            if game is None or recomp in self.flags or self.api.process.is_running(game):
                return
            self._flag += 1
            flag = self.flags[recomp] = self.api.storage.path("running", f"{self._flag}")
            flag.touch()
            self.api.process.preparing(game, None)
            self.api.process.launch(game, ["sh", "-c", WHILE, "recomp", str(flag)])
            self.api.process.follow(game, said.get("pid") or 0)
        elif state == "stopped":
            flag = self.flags.pop(recomp, None)
            if flag is not None:
                flag.unlink(missing_ok=True)
                code = said.get("code")
                if code and int(said.get("secs") or 0) < 20:
                    name = next((c.spec.name for c in self.games.values() if c.recomp == recomp), recomp)
                    self.api.ui.toast(self.api.tr("recomp_ended_badly", name=name, code=code), "error", 9000)

    def stopped(self, game) -> None:
        """Stop pressed in Playrax: the game still runs there, so their code is told to close it."""
        key = str(game.entry.get("key", ""))
        recomp = key.split(PART)[0]
        flag = self.flags.pop(recomp, None)
        if flag is not None and flag.exists():
            flag.unlink(missing_ok=True)
            self.api.jobs.run_async(self.service.call, "stop", {"id": recomp})

    def engine_stopped(self) -> None:
        for flag in self.flags.values():
            flag.unlink(missing_ok=True)
        self.flags.clear()

    # ── pictures ──
    def art(self, key: str, kind: str) -> str:
        recomp, _, sub = key.partition(PART)
        record = self.records.entry(recomp)
        own = {"cover": "cover_file", "hero": "hero_file", "logo": "logo_file", "icon": "icon_file"}[kind]
        if record.get(own) and Path(str(record[own])).is_file():
            return str(record[own])                   # a picture they chose for it in their launcher
        if sub:
            for game in (self.kept("sets").get(recomp) or {}).get("games") or []:
                if game.get("id") == sub and str(game.get(kind) or "").startswith("https://"):
                    return str(game[kind])
        listed = self.catalogue.entries().get(recomp)
        return str(getattr(listed, kind, "") or "") if listed else ""

    def logo(self) -> str:
        """What a game wears for an icon when nobody has a picture of it: RecompLauncher's own."""
        return str(self.ext.dir / "assets" / "icon.png")
