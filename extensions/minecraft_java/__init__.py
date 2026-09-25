"""Minecraft: Java Edition for Playrax.

Instances (vanilla, Fabric, Quilt, Forge, NeoForge, Ornithe, Babric), Modrinth
mods/resource packs/shaders/modpacks, automatic Java selection and offline
accounts. Instances live in ``<data root>/games/mc`` – the same place and
format as the old standalone mc-launcher, so existing instances just work.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from playrax.api import Extension, run_async
from playrax.api.run import LaunchError

from . import instances as IM, net, versions as V
from .instances import GLOBAL_DEFAULTS, Instance
from .logfilter import Log4jXmlFilter
from .ui_common import T

log = logging.getLogger("playrax.ext.minecraft_java")

ASSETS = Path(__file__).parent / "assets"
MAIN_KEY = "minecraft_java"
GAME_NAME = "Minecraft: Java Edition"

def controller() -> "Controller":
    """The running controller – for the extension's own pages, and for tests."""
    assert MinecraftJava.current is not None, "the Minecraft extension is not running"
    return MinecraftJava.current.controller


class Controller(QObject):
    instances_changed = Signal()
    selection_changed = Signal(str)

    def __init__(self, api):
        super().__init__()
        self.api = api
        self.settings: dict = {**GLOBAL_DEFAULTS, **(api.load_json("settings.json", {}) or {})}
        self._sessions: dict[str, tuple[str, object]] = {}      # game id → (instance id, LaunchSpec)
        self._instances: list[Instance] | None = None
        V.ensure_dirs()

    # ── settings ──
    def set_setting(self, key: str, value) -> None:
        self.settings[key] = value
        self.api.save_json("settings.json", {k: v for k, v in self.settings.items()
                                             if GLOBAL_DEFAULTS.get(k, object()) != v or k == "selected"})
        if key == "libraryEntries":
            self.api.refresh_library()

    # ── instances ──
    def instances(self, refresh: bool = False) -> list[Instance]:
        if self._instances is None or refresh:
            self._instances = IM.list_all()
        return list(self._instances)

    def changed(self) -> None:
        self._instances = None
        self.instances_changed.emit()
        if self.settings.get("libraryEntries"):
            self.api.refresh_library()

    def selected(self) -> Instance | None:
        items = self.instances()
        sel = self.settings.get("selected")
        found = next((i for i in items if i.id == sel), None)
        if found:
            return found
        return max(items, key=lambda i: (i.last_played, i.config.get("created", 0)), default=None)

    def select(self, inst: Instance) -> None:
        if self.settings.get("selected") != inst.id:
            self.set_setting("selected", inst.id)
            self.selection_changed.emit(inst.id)

    # ── library entries ──
    def main_game(self):
        return self.api.games.find(MAIN_KEY)

    def game_for(self, inst: Instance):
        """The library entry that runs ``inst`` (its own entry if enabled, else the main one)."""
        if self.settings.get("libraryEntries"):
            g = self.api.games.find(f"instance:{inst.id}")
            if g is not None:
                return g
        return self.main_game()

    def running_instance(self, game) -> str | None:
        if game is None or not self.api.is_running(game):
            return None
        entry = self._sessions.get(game.id)
        return entry[0] if entry else None

    def is_instance_running(self, inst: Instance) -> bool:
        procs = self.api.app.processes
        return any(iid == inst.id and procs.is_running(gid) for gid, (iid, _) in self._sessions.items())

    # ── launching ──
    def launch(self, game, inst: Instance | None = None) -> None:
        if inst is None:
            key = str(game.entry.get("key", ""))
            if key.startswith("instance:"):
                inst = IM.get(key.split(":", 1)[1])
            inst = inst or self.selected()
        if inst is None:
            from .ui_add import AddInstanceDialog
            AddInstanceDialog.open(self, self.api.main_window)
            return
        if self.api.app.processes.preparing_text(game.id) is not None:
            return
        if self.api.is_running(game):
            raise LaunchError(T("mc_already_running", "Minecraft is already running – stop it first or "
                                "turn on “Show instances in the library” to run several at once."))
        if game.entry.get("key") == MAIN_KEY:
            self.select(inst)
        from . import launch as L
        self.api.set_preparing(game, T("mc_preparing", "Preparing {name}…", name=inst.name))

        def report(text: str, done: int, total: int) -> None:
            line = f"{text} {done}/{total}" if total > 1 else text
            self.api.set_preparing(game, line)

        progress = net.Progress(report)

        def done(spec):
            try:
                self.api.launch_process(game, spec.cmd, spec.env, spec.cwd, output_filter=Log4jXmlFilter())
            except LaunchError as exc:
                self.api.launch_failed(game, str(exc))
                return
            self._sessions[game.id] = (inst.id, spec)
            self.instances_changed.emit()

        def failed(exc: Exception):
            if isinstance(exc, net.Cancelled):
                self.api.set_preparing(game, None)
                return
            log.warning("Minecraft launch failed: %s", exc)
            self.api.launch_failed(game, T("mc_launch_failed", "Minecraft could not be started:\n{error}",
                                           error=str(exc)))

        run_async(L.prepare, inst, dict(self.settings), progress, on_done=done, on_error=failed)

    def on_game_stopped(self, game, code: int, seconds: int) -> None:
        entry = self._sessions.pop(game.id, None)
        if entry is None:
            return
        inst_id, spec = entry
        inst = IM.get(inst_id)
        if inst is not None:
            inst.record_session(seconds)
        from . import launch as L
        L.run_post_exit(spec)
        self._instances = None
        self.instances_changed.emit()
        if code not in (0, -15, 143, 130) and seconds < 20:
            self.api.notify(GAME_NAME, T("mc_crashed", "{name} closed right after starting (exit code {code}). "
                                         "Open the console for details.", name=inst.name if inst else inst_id,
                                         code=code))

    # ── game specs ──
    def _images(self) -> dict:
        imgs = {k: str(ASSETS / f"{k}.png") for k in ("hero", "logo", "icon", "cover")
                if (ASSETS / f"{k}.png").exists()}
        imgs.update({"logo_anchor_x": 0.5, "logo_anchor_y": 0.42, "logo_scale": 0.42})
        return imgs

    def _status(self, game) -> str:
        running = self.running_instance(game)
        if running:
            inst = IM.get(running)
            return T("mc_status_running", "Playing {name}", name=inst.name if inst else running)
        inst = self.selected()
        return T("mc_status_selected", "Instance: {name}", name=inst.name) if inst else \
            T("mc_status_none", "No instance yet – Play creates one")

    def games(self) -> list[dict]:
        from .ui_instances import InstancesTab
        metadata = {
            "description": T("mc_description",
                             "Explore infinite worlds and build anything from the simplest of homes to the "
                             "grandest of castles. Minecraft: Java Edition is the original version of the "
                             "best-selling game of all time, with unmatched modding support.\n\nManage "
                             "instances with Fabric, Quilt, Forge or NeoForge, and install mods, resource "
                             "packs, shaders and modpacks straight from Modrinth."),
            "genres": ["Sandbox", "Survival", "Adventure"], "developers": ["Mojang Studios"],
            "publishers": ["Microsoft"], "player_perspectives": ["First person", "Third person"],
            "game_modes": ["Single player", "Multiplayer"], "themes": ["Open world", "Fantasy"],
            "release_year": 2011,
        }
        specs = [{
            "key": MAIN_KEY, "name": GAME_NAME, "platform": "linux", "metadata": metadata,
            "images": self._images(), "launch": self.launch,
            "tabs": [(T("mc_tab_instances", "Instances"), lambda game, parent: InstancesTab(self, game, parent))],
            "default_tab": 1, "status": self._status, "size_path": str(V.ROOT),
            "actions": [(T("mc_action_new", "New Minecraft instance…"), lambda g: self.open_add()),
                        (T("mc_action_open_root", "Open Minecraft folder"), lambda g: self.open_path(V.ROOT))],
        }]
        if self.settings.get("libraryEntries"):
            for inst in self.instances():
                specs.append({
                    "key": f"instance:{inst.id}", "name": f"{inst.name} (Minecraft)", "platform": "linux",
                    "metadata": {**metadata, "description": f"{inst.describe()}\n\n" + metadata["description"]},
                    "images": self._images(), "launch": lambda g, i=inst: self.launch(g, IM.get(i.id)),
                    "status": lambda g, i=inst: i.describe(), "size_path": str(inst.dir),
                    "actions": [(T("mc_action_edit", "Edit instance…"), lambda g, i=inst: self.open_editor(i)),
                                (T("mc_action_open_folder", "Open instance folder"),
                                 lambda g, i=inst: self.open_path(i.dir))],
                })
        return specs

    # ── windows ──
    def open_add(self) -> None:
        from .ui_add import AddInstanceDialog
        AddInstanceDialog.open(self, self.api.main_window)

    def open_editor(self, inst: Instance, page: str = "") -> None:
        from .ui_editor import InstanceEditor
        InstanceEditor.open(self, inst, self.api.main_window, page)

    def open_path(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        win = self.api.main_window
        if win is not None and hasattr(win, "open_path"):
            win.open_path(path)


class MinecraftJava(Extension):
    """Minecraft: Java Edition – instances, loaders, mods and launching."""

    current: "MinecraftJava | None" = None

    def activate(self) -> None:
        self.controller = Controller(self.api)
        type(self).current = self
        self.api.games.provide(self.controller.games, id="minecraft_java")
        self.api.events.on("game_stopped", self.controller.on_game_stopped)
        self.api.ui.settings_page("Minecraft", self._settings_page, icon="grid")

    def deactivate(self) -> None:
        type(self).current = None
        self.controller = None

    def _settings_page(self, parent):
        from .ui_settings import SettingsPage
        return SettingsPage(self.controller, parent)
