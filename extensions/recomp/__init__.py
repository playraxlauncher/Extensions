"""Recompiled games and PC ports of console games, from the projects that make them.

Playrax keeps a list of them, downloads each one from its own releases on
GitHub, keeps it up to date and puts it in the library. It never downloads a
game: the ROM or disc image is the one somebody has already, and they say
where it is.
"""

from __future__ import annotations

import re
import shutil
import threading
from pathlib import Path
from urllib.parse import quote

from playrax.api import ArtworkProvider, Extension, paths
from playrax.api.game import Ask, GameController
from playrax.api.run import GameSpec, InstalledGame, Progress, Step, StepError

from . import releases, roms
from .catalog import ARGUMENT, BY_KEY, COPY, INGAME, N64, PORTS, STORE, Port

THUMBNAILS = "https://thumbnails.libretro.com/{console}/Named_Boxarts/{name}.png"
ROM_FILTER = "Nintendo 64 (*.z64 *.n64 *.v64 *.zip)"


def box_art(port: Port) -> str:
    """The picture of the box, kept by the libretro project. Empty for a port without one."""
    return THUMBNAILS.format(console=quote(port.art[0]), name=quote(port.art[1])) if port.art else ""


def repo_of(text: str) -> str:
    """``owner/name`` out of what somebody typed or pasted. Empty when it is neither."""
    found = re.match(r"^(?:https?://)?(?:www\.)?(?:github\.com/)?([A-Za-z0-9][A-Za-z0-9-]*)/([\w.-]+?)(?:\.git)?(?:[/?#].*)?$", text.strip())
    if not found or found[2] in (".", ".."):
        return ""
    return f"{found[1]}/{found[2]}"


def own_port(repo: str) -> Port:
    """A port somebody added by its address. It asks for its game itself, as far as Playrax knows."""
    name = repo.split("/", 1)[1]
    return Port(key="own_" + re.sub(r"[^a-z0-9]+", "_", repo.lower()), name=name, project=name, repo=repo, asset="", console="",
                keeps=("*.sav", "saves", "Save", "*.cfg", "*.ini", "mods", "portable.txt"))


class Recomp(GameController):
    """One port: installed, updated, started and removed like any other game."""

    editable_metadata = "all"

    def __init__(self, ext: "RecompiledGames", port: Port):
        super().__init__(folder=ext.dir)
        self.x, self.port = ext, port
        self.ext_id = ext.id
        self.game_folder = InstalledGame(ext.id, paths.INSTALLED_GAMES_DIR / ext.id / port.key)
        self.homepage = f"https://github.com/{port.repo}"
        about = f"recomp_about_{port.key}"
        said = ext.tr(about)
        self.spec = GameSpec(key=port.key, name=port.name, description="" if said == about else said, genres=port.genres,
                             publishers=(port.project,), release_year=port.year)
        self.install_label = ""

    # ── where things are ──
    @property
    def files(self) -> Path:
        return self.game_folder.root / "game"

    def program(self) -> Path:
        return self.files / str(self.game_folder.state().get("program") or "")

    def wanted(self) -> bool:
        """Whether it is in the library: set up, or on its way there."""
        state = self.game_folder.state()
        return bool(state.get("installed") or state.get("added"))

    def installed(self) -> bool:
        state = self.game_folder.state()
        return bool(state.get("installed") and state.get("program")) and self.program().is_file()

    def version(self) -> str:
        return str(self.game_folder.state().get("version") or "")

    def rom(self) -> Path | None:
        path = str(self.game_folder.state().get("rom") or "")
        return Path(path) if path and Path(path).is_file() else None

    def made(self) -> bool:
        """Whether the game has already made its own files from the ROM."""
        for name in self.port.made:
            path = Path(name).expanduser()
            if (path if path.is_absolute() else self.program().parent / path).is_file():
                return True
        return False

    # ── the ROM ──
    def ask_rom(self, ask: Ask) -> Path | None:
        """The person's own file of the game, checked against what the port takes. ``None`` when there is none to use."""
        port, tell = self.port, self.x.tr
        if port.console != N64:
            return None
        path = ask.file(tell("recomp_choose_rom", game=port.name, wanted=port.wanted), ROM_FILTER)
        if path is None:
            return None
        data = roms.read(path)
        if data is None:
            ask.tell(port.name, tell("recomp_not_a_rom"), "warning")
            return None
        if not roms.check(port, data):
            # A recompiled game is made of one version's own code and deletes any other.
            if port.give == STORE:
                ask.tell(port.name, tell("recomp_wrong_rom", wanted=port.wanted), "warning")
                return None
            if not ask.confirm(port.name, tell("recomp_odd_rom", wanted=port.wanted), tell("recomp_use_anyway")):
                return None
        return path

    def place_rom(self, progress: Progress | None = None) -> None:
        """Put a copy of the ROM where the port looks for it. The person's own file is only read."""
        port = self.port
        if port.give == INGAME:
            return
        path = self.rom()
        data = roms.read(path) if path else None
        if data is None:
            raise StepError(self.x.tr("recomp_rom_gone", game=port.name))
        target = self.rom_copy()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def rom_copy(self) -> Path:
        port = self.port
        if port.give == STORE:
            return Path(port.place).expanduser()
        if port.give == ARGUMENT:
            return self.program().parent / "rom" / port.place
        return self.program().parent / port.place

    # ── installing and updating ──
    def install_steps(self, ask: Ask) -> list[Step]:
        if self.port.give != INGAME and self.rom() is None:
            chosen = self.ask_rom(ask)
            if chosen is None:
                return []
            self.game_folder.save(rom=str(chosen), added=True)
        return [Step(self.x.tr("recomp_downloading", game=self.port.name), self._fetch),
                Step(self.x.tr("recomp_placing"), self.place_rom)]

    def _newest(self, *, fresh: bool = False) -> dict:
        return releases.pick(releases.newest(self.port.repo, fresh=fresh), self.port.asset)

    def _fetch(self, progress: Progress) -> None:
        found = self._newest(fresh=True)
        state = self.game_folder.state()
        old = self.program() if state.get("program") else None
        new = self.game_folder.root / "new"
        program = releases.fetch(found, new, progress, self.port.program or self.port.project).relative_to(new)
        releases.merge(new, self.files, self.port.keeps)
        if old is not None and old != self.files / program and old.suffix.lower() == ".appimage":
            old.unlink(missing_ok=True)                  # named after its version, so the new one did not replace it
        kept = self.x.kept(self.port.key)
        if kept.is_dir():                                # what was there before it was last removed
            shutil.copytree(kept, self.files, dirs_exist_ok=True)
            shutil.rmtree(kept, ignore_errors=True)
        self.game_folder.save(installed=True, added=True, program=str(program), version=found["version"], build=found["id"])

    def update_waiting(self) -> bool:
        return self.installed() and self._newest()["id"] != self.game_folder.state().get("build")

    def update_steps(self) -> list[Step]:
        return [Step(self.x.tr("recomp_updating", game=self.port.name), self._fetch)]

    # ── playing ──
    def launch_spec(self):
        if not self.installed():
            raise StepError(self.x.tr("recomp_broken", game=self.port.name))
        program, port = self.program(), self.port
        cmd, env = [str(program)], {}
        if port.give != INGAME and self.rom() is not None:
            if port.give == ARGUMENT:
                if not self.made():
                    if not self.rom_copy().is_file():
                        self.place_rom()
                    cmd.append(str(self.rom_copy()))
            elif not self.rom_copy().is_file():
                self.place_rom()
        if program.suffix.lower() == ".appimage" and releases.needs_unpacking():
            env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
        return cmd, env, str(program.parent)

    # ── removing ──
    def uninstall(self) -> None:
        if self.port.give != INGAME and self.game_folder.state().get("program"):
            self.rom_copy().unlink(missing_ok=True)      # the copy Playrax made; saves beside it stay
        releases.move_out(self.files, self.x.kept(self.port.key), self.port.keeps)
        self.game_folder.uninstall()

    def change_rom(self) -> None:
        chosen = self.ask_rom(Ask(self.window))
        if chosen is None:
            return
        self.game_folder.save(rom=str(chosen))
        try:
            self.place_rom()
        except (StepError, OSError) as exc:
            self.api.ui.alert(self.port.name, str(exc), kind="error")
        self.refresh()

    def extra_actions(self):
        actions = [(self.x.tr("recomp_project_page"), lambda: self.api.ui.open_link(self.homepage))]
        if self.port.give != INGAME and self.installed():
            actions.append((self.x.tr("recomp_change_rom"), self.change_rom))
        return actions

    def status_text(self) -> str:
        if not self.installed() and self.port.console != N64:
            return self.x.tr("recomp_asks_itself")
        return super().status_text()

    def _games(self) -> list[dict]:
        if self.port.key not in self.x.controllers or not self.wanted():
            return []
        return super()._games()

    def save_folders(self) -> dict[str, Path]:
        """Where it saves, for Playrax to back up."""
        out = {}
        for number, name in enumerate(self.port.saves):
            path = Path(name).expanduser()
            if path.is_dir():
                out[f"saves{number or ''}"] = path
        for name in ("Save", "saves"):
            path = self.program().parent / name
            if self.installed() and path.is_dir():
                out.setdefault("in_game_folder", path)
        return out


class RecompiledGames(Extension):
    def activate(self) -> None:
        self.controllers: dict[str, Recomp] = {}
        self._stop = threading.Event()
        self.searching = False
        self.page = None
        for port in (*PORTS, *(own_port(repo) for repo in self.own_repos)):
            self._control(port)
        self.api.ui.store_section(self.tr("recomp_title"), self._page, icon="gamepad", id="recomps")
        self.api.artwork.provide(ArtworkProvider(name=self.id, fetch=self._art, handles=lambda game: game.extension_id == self.id, kinds=("cover",)))
        if hasattr(self.api.library, "saves"):
            self.api.library.saves(self._saves)

    def deactivate(self) -> None:
        self._stop.set()

    def _control(self, port: Port) -> Recomp:
        controller = self.controllers[port.key] = Recomp(self, port)
        controller.setup(self.api)
        return controller

    def kept(self, key: str) -> Path:
        """Where the saves of a removed game wait for it to come back."""
        return self.api.storage.path("kept", key, "x").parent

    def _art(self, game, kind: str) -> str:
        controller = self.controllers.get(str(game.entry.get("key", "")))
        return box_art(controller.port) if controller and kind == "cover" else ""

    def _saves(self, game) -> dict:
        if game.extension_id != self.id:
            return {}
        controller = self.controllers.get(str(game.entry.get("key", "")))
        return controller.save_folders() if controller else {}

    def _page(self, parent=None):
        from .page import CataloguePage
        self.page = CataloguePage(self, parent)
        return self.page

    def redraw(self) -> None:
        if self.page is not None:
            try:
                self.page.refresh()
            except RuntimeError:                         # its window has been closed
                self.page = None

    # ── setting one up ──
    def set_up(self, key: str) -> bool:
        controller = self.controllers[key]
        had = controller.wanted()
        controller.game_folder.save(added=True)
        self.api.games.changed()                         # it has to be in the library to have a progress bar
        started = controller.install()
        if not started and not had:
            controller.game_folder.uninstall()
            self.api.games.changed()
        self.redraw()
        return started

    def show(self, key: str) -> None:
        game = self.api.games.find(key)
        if game is not None:
            self.api.ui.select_game(game)

    # ── finding the games somebody already has ──
    def find_in_folder(self) -> None:
        folder = self.api.ui.ask_folder(self.tr("recomp_find_title"), str(self.config.get("rom_folder") or Path.home()))
        if not folder or self.searching:
            return
        self.config.set("rom_folder", str(folder))
        self.searching = True
        self.redraw()
        self.api.jobs.run_async(roms.search, Path(folder), self._stop.is_set, on_done=self._found, on_error=self._not_found)

    def _found(self, found: dict[str, Path]) -> None:
        self.searching = False
        new = []
        for key, path in found.items():
            controller = self.controllers.get(key)
            if controller is not None and controller.rom() is None:
                controller.game_folder.save(rom=str(path), added=True)
                new.append(controller.port.name)
        if new:
            self.api.games.changed()
            self.api.ui.alert(self.tr("recomp_title"), self.tr("recomp_found", games="\n".join(sorted(new))))
        else:
            self.api.ui.alert(self.tr("recomp_title"), self.tr("recomp_found_none"))
        self.redraw()

    def _not_found(self, exc: BaseException) -> None:
        self.searching = False
        self.api.ui.alert(self.tr("recomp_title"), str(exc), kind="error")
        self.redraw()

    # ── ports somebody adds by their address ──
    @property
    def own_repos(self) -> list[str]:
        return [r for r in (repo_of(str(x)) for x in self.config.get("own") or []) if r]

    def add_own(self) -> None:
        typed = self.api.ui.ask_text(self.tr("recomp_add_title"), self.tr("recomp_add_prompt"), placeholder="github.com/owner/project")
        if not typed:
            return
        repo = repo_of(typed)
        if not repo:
            self.api.ui.alert(self.tr("recomp_add_title"), self.tr("recomp_add_bad"), kind="warning")
            return
        if any(port.repo.lower() == repo.lower() for port in PORTS) or repo.lower() in (r.lower() for r in self.own_repos):
            self.api.ui.alert(self.tr("recomp_add_title"), self.tr("recomp_add_there"))
            return
        if not self.api.ui.confirm(self.tr("recomp_add_title"), self.tr("recomp_add_warning", repo=repo), ok_text=self.tr("recomp_add_ok"), danger=True):
            return
        self.api.jobs.run_async(lambda: releases.pick(releases.newest(repo)), on_done=lambda _found: self.added(repo),
                                on_error=lambda exc: self.api.ui.alert(self.tr("recomp_add_title"), str(exc), kind="error"))

    def added(self, repo: str) -> None:
        self.config.set("own", [*self.own_repos, repo])
        port = own_port(repo)
        if port.key in BY_KEY:
            return
        controller = self.controllers.get(port.key) or self._control(port)
        controller.game_folder.save(added=True)
        self.api.games.changed()
        self.redraw()

    def forget_own(self, key: str) -> None:
        controller = self.controllers.get(key)
        if controller is None or key in BY_KEY:
            return
        if controller.installed() and not self.api.ui.confirm(controller.port.name, self.tr("recomp_forget_text"), danger=True):
            return
        controller.uninstall()
        self.config.set("own", [r for r in self.own_repos if own_port(r).key != key])
        del self.controllers[key]
        self.api.games.changed()
        self.redraw()
