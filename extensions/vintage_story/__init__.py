"""Vintage Story for Playrax (replaces the old standalone VSLauncher).

Game versions are downloaded once (official CDN, MD5-checked) and shared;
every instance gets its own ``--dataPath`` with worlds, mods and settings.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal

from playrax.api import Extension
from playrax.api import run as gamekit
from playrax.api.board import Sections
from playrax.api.run import LaunchError, Step

from . import core as C

ASSETS = Path(__file__).resolve().parent / "assets"
MAIN_KEY = "vintage_story"
GAME_NAME = "Vintage Story"


class Controller(QObject):
    changed = Signal()

    def __init__(self, api):
        super().__init__()
        self.api = api
        self.settings: dict = {"autoDownloadDotnet": True, **(api.load_json("settings.json", {}) or {})}
        self._session: tuple[str, str] | None = None     # (game id, instance id)
        self.sections = Sections(lambda: self.settings.get("layout"), lambda found: self.set_setting("layout", found),
                                 self._instance_ids)

    def set_setting(self, key, value) -> None:
        self.settings[key] = value
        self.api.save_json("settings.json", self.settings)

    def folders(self) -> C.Folders:
        return C.folders(self.settings)

    def instances(self) -> list[C.Instance]:
        return C.list_instances(self.folders())

    def _instance_ids(self) -> list[str]:
        """Oldest first, which is the order new ones join the end of."""
        return [i.id for i in sorted(self.instances(), key=lambda i: float(i.config.get("created") or 0))]

    def selected(self) -> C.Instance | None:
        items = self.instances()
        found = next((i for i in items if i.id == self.settings.get("selected")), None)
        return found or max(items, key=lambda i: i.last_played, default=None)

    def select(self, inst: C.Instance) -> None:
        if self.settings.get("selected") != inst.id:
            self.set_setting("selected", inst.id)
            self.changed.emit()

    def running_instance(self) -> str | None:
        if self._session and self.api.process.is_running(self._session[0]):
            return self._session[1]
        return None

    # windows
    def open_new(self, section: str = "") -> bool:
        from .ui import NewInstanceDialog
        return bool(NewInstanceDialog(self, self.api.main_window, section).exec())

    def open_editor(self, inst: C.Instance) -> None:
        from .ui import InstanceDialog
        InstanceDialog(self, inst, self.api.main_window).exec()
        self.changed.emit()

    def open_mods(self, inst: C.Instance | None, parent=None) -> None:
        if inst is None:
            self.open_new()
            return
        from playrax.api.browser import BrowserDialog
        from .catalogue import ModCatalogue
        from .ui import T
        dlg = BrowserDialog(T("vs_mods_title", "Mods for {name}", name=inst.name), ModCatalogue(self.folders(), inst),
                            parent or self.api.main_window, subtitle=f"Vintage Story {inst.version}")
        dlg.exec()
        dlg.deleteLater()
        self.changed.emit()

    # launching
    def launch(self, game) -> None:
        """Start the selected instance, once whatever it needs is here.

        Anything to download is a job, so its progress is on the Play button
        and it can be stopped like any other.
        """
        inst = self.selected()
        if inst is None:
            if self.open_new():
                self.launch(game)
            return
        if self.api.process.busy(game):
            return
        self.api.set_preparing(game, f"Preparing {inst.name}…")
        f, settings = self.folders(), dict(self.settings)

        def look():
            return None if C.missing(f, inst, settings) else C.command(f, inst, settings)

        def ready(found):
            if found is not None:
                self._start(game, inst, *found)
                return
            self.api.set_preparing(game, None)
            self.api.start_job(game, f"Getting {inst.name} ready",
                               [Step("Downloading", lambda p: C.fetch_missing(f, inst, settings, p))],
                               on_success=lambda: self.launch(game))

        self.api.jobs.run_async(look, on_done=ready,
                                on_error=lambda exc: self.api.launch_failed(game, str(exc)))

    def _start(self, game, inst: C.Instance, cmd: list[str], env: dict, cwd: str) -> None:
        try:
            self.api.launch_process(game, cmd, env, cwd)
        except LaunchError as exc:
            self.api.launch_failed(game, str(exc))
            return
        self._session = (game.id, inst.id)
        self.changed.emit()

    def on_game_stopped(self, game, code, seconds) -> None:
        if self._session and self._session[0] == game.id:
            inst_id = self._session[1]
            self._session = None
            inst = next((i for i in self.instances() if i.id == inst_id), None)
            if inst is not None:
                inst.record_session(seconds)
            self.changed.emit()

    def status(self, game) -> tuple[str, str]:
        """``(caption, value)`` for the line beside the Play button."""
        running = self.running_instance()
        inst = self.selected()
        if running:
            playing = next((i.name for i in self.instances() if i.id == running), running)
            return "Playing", playing
        return "Instance", f"{inst.name} ({inst.version})" if inst else "None yet – Play makes one"

    def games(self) -> list[dict]:
        from .ui import InstancesTab
        return [{
            "key": MAIN_KEY, "name": GAME_NAME, "platform": "linux",
            "metadata": {
                # https://www.vintagestory.at/
                "description": "Vintage Story is an uncompromising wilderness survival sandbox game inspired by "
                               "eldritch horror themes. Find yourself in a ruined world reclaimed by nature and "
                               "permeated by unnerving temporal disturbances. Relive the advent of human "
                               "civilization, or take your own path.",
                "genres": ["Survival", "Sandbox", "Crafting"], "developers": ["Anego Studios"],
                "publishers": ["Anego Studios"], "game_modes": ["Single player", "Multiplayer"],
                "player_perspectives": ["First person", "Third person"], "themes": ["Open world", "Survival"],
                "release_year": 2016,
            },
            "images": gamekit.images(ASSETS, (0.5, 0.42, 0.40)),
            "launch": self.launch,
            "tabs": [("Instances", lambda game, parent: InstancesTab(self, game, parent))],
            "default_tab": 1, "status": self.status, "size_path": str(self.folders().root), "movable": True,
            "actions": [("New Vintage Story instance…", lambda g: self.open_new())],
        }]


class VintageStory(Extension):
    """Vintage Story – instances, mods and launching."""

    current: "VintageStory | None" = None

    def activate(self) -> None:
        self.controller = Controller(self.api)
        type(self).current = self
        self.api.games.provide(self.controller.games, id="vintage_story")
        if hasattr(self.api.library, "saves"):           # Playrax 2.44 backs them up
            self.api.library.saves(self._worlds)
        self.api.events.on("game_stopped", self.controller.on_game_stopped)
        self.api.ui.settings_page("Vintage Story", self._settings_page)
        # Anything the old standalone launcher left in ~/.vs_launcher comes
        # in once, so the game stops living outside Playrax entirely. Beside
        # everything else: on another drive that is gigabytes to copy.
        if not self.controller.settings.get("dataFolder") and C.legacy_root() is not None:
            self.api.jobs.run_async(C.migrate_legacy, on_done=self._brought_in)

    def _worlds(self, game) -> dict:
        """The worlds of every instance."""
        if game.extension_id != self.id or self.controller is None:
            return {}
        return {inst.id: inst.data_path / "Saves" for inst in self.controller.instances() if (inst.data_path / "Saves").is_dir()}

    def _brought_in(self, lines: list[str]) -> None:
        for line in lines:
            self.log.info("Vintage Story: %s", line)
        if lines and self.controller is not None:
            self.controller.changed.emit()

    def deactivate(self) -> None:
        type(self).current = None
        self.controller = None

    def _settings_page(self, parent):
        from .ui import SettingsPage
        return SettingsPage(self.controller, parent)


def controller() -> "Controller | None":
    """The running controller – for the extension's own pages, and for tests."""
    return VintageStory.current.controller if VintageStory.current is not None else None
