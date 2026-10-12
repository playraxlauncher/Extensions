"""Minecraft: Java Edition for Playrax.

Instances (vanilla, Fabric, Quilt, Forge, NeoForge, Ornithe, Babric,
LiteLoader, Rift, Risugami's ModLoader, and Better than Adventure!
as a game of its own), Modrinth mods, resource packs,
shaders and modpacks with update tracking, automatic Java selection and
Microsoft or offline accounts. Instances live in ``<data root>/games/mc`` – the same place
and format as the old standalone mc-launcher, so existing instances just work.
"""

from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from playrax.api import Extension
from playrax.api.run import LaunchError

from . import instances as IM, net, tasks, versions as V
from .instances import GLOBAL_DEFAULTS, Instance
from .logfilter import Log4jXmlFilter
from .ui_common import T

log = logging.getLogger("playrax.ext.minecraft_java")

ASSETS = Path(__file__).parent / "assets"
MAIN_KEY = "minecraft_java"
GAME_NAME = "Minecraft: Java Edition"
DEFAULT_SECTION = "default"
UPDATE_EVERY_MS = 6 * 3600 * 1000


def controller() -> "Controller":
    """The running controller – for the extension's own pages, and for tests."""
    assert MinecraftJava.current is not None, "the Minecraft extension is not running"
    return MinecraftJava.current.controller


class Controller(QObject):
    instances_changed = Signal()
    selection_changed = Signal(str)
    layout_changed = Signal()
    updates_changed = Signal()
    accounts_changed = Signal()

    def __init__(self, api):
        super().__init__()
        self.api = api
        stored = api.load_json("settings.json", {}) or {}
        self.settings: dict = {**GLOBAL_DEFAULTS, **stored}
        first_run = not stored
        if "waylandX11Compat" in stored:
            if stored.get("waylandX11Compat") is False and "displayServer" not in stored:
                self.settings["displayServer"] = "wayland"
            self.settings.pop("waylandX11Compat", None)
        self._sessions: dict[str, tuple[str, object, float]] = {}   # game id → (instance id, spec, start)
        self._instances: list[Instance] | None = None
        self.updates: dict[str, dict] = dict(api.load_json("updates.json", {}) or {})
        self._update_job = 0
        self._update_timer = QTimer(self)
        self._update_timer.setInterval(UPDATE_EVERY_MS)
        self._update_timer.timeout.connect(self.check_updates)
        V.ensure_dirs()
        if first_run:
            # Installed just now: half of this computer's memory, kept as an
            # ordinary setting from here on – changing it is the person's call.
            self.set_setting("maxMemory", max(1024, IM.total_ram_mib() // 2))
        from . import accounts, skins
        accounts.STORE = api.data_dir / "accounts.json"
        skins.DATA = api.data_dir
        skins.migrate()

    def start(self) -> None:
        self._gc_guard = tasks.GcGuard()
        self._gc_guard.start()
        self._update_timer.start()
        QTimer.singleShot(15_000, self.check_updates)

    def stop(self) -> None:
        self._update_timer.stop()
        from . import skins
        skins.stop_server()
        guard = getattr(self, "_gc_guard", None)
        if guard is not None:
            guard.stop()

    # ── settings ──
    def set_setting(self, key: str, value) -> None:
        self.settings[key] = value
        self.api.save_json("settings.json", {k: v for k, v in self.settings.items()
                                             if GLOBAL_DEFAULTS.get(k, object()) != v
                                             or k in ("selected", "layout")})
        if key == "libraryEntries":
            self.api.refresh_library()

    # ── Microsoft accounts ──
    def account_added(self, account_id: str) -> None:
        self.accounts_changed.emit()
        self._refresh_status()

    def account_removed(self, account_id: str) -> None:
        from . import accounts
        accounts.remove(account_id)
        if self.settings.get("account") == account_id:
            self.set_setting("account", accounts.OFFLINE)
        self.accounts_changed.emit()
        self._refresh_status()

    # ── instances ──
    def instances(self, refresh: bool = False) -> list[Instance]:
        if self._instances is None or refresh:
            self._instances = IM.list_all()
        return list(self._instances)

    def instance(self, instance_id: str) -> Instance | None:
        return next((i for i in self.instances() if i.id == instance_id), None) or IM.get(instance_id)

    def changed(self) -> None:
        self._instances = None
        self.instances_changed.emit()
        self._refresh_status()
        if self.settings.get("libraryEntries"):
            self.api.refresh_library()

    def selected(self) -> Instance | None:
        items = self.instances()
        sel = self.settings.get("selected")
        found = next((i for i in items if i.id == sel), None)
        if found:
            return found
        ordered = self.ordered_ids()
        return next((i for iid in ordered for i in items if i.id == iid), None) or (items[0] if items else None)

    def select(self, inst: Instance) -> None:
        if self.settings.get("selected") != inst.id:
            self.set_setting("selected", inst.id)
            self.selection_changed.emit(inst.id)
            self._refresh_status()

    def _refresh_status(self) -> None:
        """Redraw the line next to Play now, not at the next periodic refresh."""
        game = self.main_game()
        if game is not None:
            try:
                self.api.games.updated(game)
            except Exception:
                log.debug("status refresh failed", exc_info=True)

    # ── sections and order (the Instances tab's layout) ──
    def layout(self) -> list[dict]:
        """``[{id, name, collapsed, items: [instance ids]}]`` – every instance in exactly one section.

        Instances nobody has placed yet join the first section, newest last;
        ones that no longer exist drop out.
        """
        stored = self.settings.get("layout") or []
        sections = [{"id": str(s.get("id") or uuid.uuid4().hex[:8]), "name": str(s.get("name") or ""),
                     "collapsed": bool(s.get("collapsed")), "items": [str(i) for i in s.get("items") or []]}
                    for s in stored if isinstance(s, dict)]
        if not any(s["id"] == DEFAULT_SECTION for s in sections):
            sections.insert(0, {"id": DEFAULT_SECTION, "name": "", "collapsed": False, "items": []})
        existing = {i.id: i for i in self.instances()}
        placed: set[str] = set()
        for s in sections:
            s["items"] = [i for i in s["items"] if i in existing and not (i in placed or placed.add(i))]
        loose = [i for i in existing.values() if i.id not in placed]
        if loose:
            loose.sort(key=lambda i: float(i.config.get("created", 0) or 0))
            target = next(s for s in sections if s["id"] == DEFAULT_SECTION)
            target["items"] += [i.id for i in loose]
        return sections

    def save_layout(self, sections: list[dict]) -> None:
        self.set_setting("layout", [{"id": s["id"], "name": s.get("name", ""), "collapsed": bool(s.get("collapsed")),
                                     "items": list(s.get("items", []))} for s in sections])
        self.layout_changed.emit()

    def ordered_ids(self) -> list[str]:
        return [iid for s in self.layout() for iid in s["items"]]

    def move_instance(self, instance_id: str, section_id: str, index: int) -> None:
        sections = self.layout()
        for s in sections:
            if instance_id in s["items"]:
                old = s["items"].index(instance_id)
                s["items"].remove(instance_id)
                if s["id"] == section_id and old < index:
                    index -= 1
        target = next((s for s in sections if s["id"] == section_id), sections[0])
        target["items"].insert(max(0, min(index, len(target["items"]))), instance_id)
        target["collapsed"] = False
        self.save_layout(sections)

    def add_section(self, name: str, *, after: str | None = None) -> str:
        sections = self.layout()
        new = {"id": uuid.uuid4().hex[:8], "name": name.strip() or T("mc_new_section", "New section"),
               "collapsed": False, "items": []}
        at = next((i + 1 for i, s in enumerate(sections) if s["id"] == after), len(sections))
        sections.insert(at, new)
        self.save_layout(sections)
        return new["id"]

    def rename_section(self, section_id: str, name: str) -> None:
        sections = self.layout()
        for s in sections:
            if s["id"] == section_id:
                s["name"] = name.strip()
        self.save_layout(sections)

    def delete_section(self, section_id: str) -> None:
        """Remove a section; its instances go back to the first one, not anywhere else."""
        if section_id == DEFAULT_SECTION:
            return
        sections = self.layout()
        gone = next((s for s in sections if s["id"] == section_id), None)
        if gone is None:
            return
        sections.remove(gone)
        sections[0]["items"] += gone["items"]
        self.save_layout(sections)

    def set_collapsed(self, section_id: str, collapsed: bool) -> None:
        sections = self.layout()
        for s in sections:
            if s["id"] == section_id:
                s["collapsed"] = collapsed
        self.save_layout(sections)

    def move_section(self, section_id: str, index: int) -> None:
        sections = self.layout()
        cur = next((i for i, s in enumerate(sections) if s["id"] == section_id), None)
        if cur is None:
            return
        moved = sections.pop(cur)
        if cur < index:
            index -= 1
        sections.insert(max(0, min(index, len(sections))), moved)
        self.save_layout(sections)

    def section_of(self, instance_id: str) -> str:
        return next((s["id"] for s in self.layout() if instance_id in s["items"]), DEFAULT_SECTION)

    # ── modpack updates ──
    def check_updates(self, *, manual: bool = False) -> None:
        if tasks.running(self._update_job):
            return
        if not manual and not self.settings.get("checkModpackUpdates", True) and \
                not any(i.config.get("checkUpdates") for i in self.instances()):
            return
        from . import modpacks
        settings = dict(self.settings)
        if manual:
            settings["checkModpackUpdates"] = True
        candidates = [i for i in self.instances() if i.modpack.get("project_id")]
        self._update_job = tasks.run(self, modpacks.check_all, candidates, settings,
                                     on_done=self._got_updates,
                                     on_error=lambda exc: log.info("modpack update check: %s", exc))

    def checking_updates(self) -> bool:
        return tasks.running(self._update_job)

    def _got_updates(self, found: dict) -> None:
        self.updates = {k: v for k, v in found.items()}
        self.api.save_json("updates.json", self.updates)
        self.updates_changed.emit()
        shown = [iid for iid in self.updates if (self.instance(iid) or None) is not None
                 and (self.instance(iid).config.get("markUpdates", True))]
        if shown:
            names = ", ".join(self.instance(iid).name for iid in shown[:3]) + ("…" if len(shown) > 3 else "")
            self.api.ui.notice("modpack-updates", T("mc_updates_notice", "Modpack updates available"),
                               T("mc_updates_notice_text", "New versions for {names}.", names=names),
                               standing=True)
        else:
            self.api.ui.withdraw("modpack-updates")

    def update_for(self, inst: Instance) -> dict | None:
        """The pending update shown for ``inst`` – ``None`` when there is none or it is hidden."""
        info = self.updates.get(inst.id)
        if info is None or not inst.config.get("markUpdates", True):
            return None
        if inst.modpack.get("version_id") == info.get("version_id"):
            return None
        return info

    def forget_update(self, instance_id: str) -> None:
        if self.updates.pop(instance_id, None) is not None:
            self.api.save_json("updates.json", self.updates)
            self.updates_changed.emit()
            if not self.updates:
                self.api.ui.withdraw("modpack-updates")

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
        return any(entry[0] == inst.id and self.api.process.is_running(gid)
                   for gid, entry in self._sessions.items())

    def play(self, inst: Instance) -> None:
        """Start ``inst`` the way the big Play button would."""
        game = self.game_for(inst)
        if game is None:
            return
        if game.entry.get("key") == MAIN_KEY:
            self.select(inst)
            if self.api.is_running(game) and self.running_instance(game) != inst.id:
                self.api.ui.toast(T("mc_already_running", "Minecraft is already running – stop it first or "
                                    "turn on “Show instances in the library” to run several at once."), "error")
                return
        if self.api.is_running(game):
            return
        self.api.process.play(game)

    # ── launching ──
    def launch(self, game, inst: Instance | None = None) -> None:
        if inst is None:
            key = str(game.entry.get("key", ""))
            if key.startswith("instance:"):
                inst = IM.get(key.split(":", 1)[1])
            inst = inst or self.selected()
        if inst is None:
            self.open_add()
            return
        if self.api.process.preparing_text(game) is not None:
            return
        if self.api.is_running(game):
            raise LaunchError(T("mc_already_running", "Minecraft is already running – stop it first or "
                                "turn on “Show instances in the library” to run several at once."))
        if game.entry.get("key") == MAIN_KEY:
            self.select(inst)
        from . import launch as L
        self.api.set_preparing(game, T("mc_preparing", "Preparing {name}…", name=inst.name))
        game_id, inst_id, inst_name = game.id, inst.id, inst.name

        def report(snapshot) -> None:
            if self.api.process.preparing_text(game) is not None:
                self.api.set_preparing(game, net.describe(snapshot))

        def done(spec) -> None:
            try:
                self.api.launch_process(game, spec.cmd, spec.env, spec.cwd, output_filter=Log4jXmlFilter())
            except LaunchError as exc:
                self.api.launch_failed(game, str(exc))
                return
            except Exception as exc:              # never let a launch take the launcher down
                log.exception("launch failed")
                self.api.launch_failed(game, str(exc))
                return
            self._sessions[game_id] = (inst_id, spec, time.time())
            self.instances_changed.emit()

        def failed(exc) -> None:
            if isinstance(exc, net.Cancelled):
                self.api.set_preparing(game, None)
                return
            log.warning("Minecraft launch failed: %s", exc)
            self.api.launch_failed(game, T("mc_launch_failed", "{name} could not be started:\n{error}",
                                           name=inst_name, error=str(exc)))

        gsettings = dict(self.settings)
        gsettings["_screen"] = _screen_size()
        tasks.run(self, L.prepare_job, inst, gsettings, progress=True, heavy=True,
                  on_progress=report, on_done=done, on_error=failed)

    def on_game_stopped(self, game, code: int, seconds: int) -> None:
        entry = self._sessions.pop(getattr(game, "id", ""), None)
        if entry is None:
            return
        inst_id, spec, started = entry
        inst = IM.get(inst_id)
        if inst is not None:
            try:
                inst.record_session(seconds)
                # No notification: the person was looking at the game when it
                # closed. Why it did is kept with the instance, and its tile
                # says so until the next session ends well.
                inst.set("lastCrash", self._why_it_closed(inst, code, seconds, started))
            except OSError:
                log.warning("could not record play time for %s", inst_id)
        from . import launch as L
        L.run_post_exit(spec)
        self.changed()

    def _why_it_closed(self, inst: Instance, code: int, seconds: int, started: float) -> dict | None:
        """``{title, text, file, when}`` when a session ended in a crash, else ``None``."""
        if code in (-15, 143, 130, -2, -9, 137):
            return None                  # stopped on purpose
        if code == 0 and seconds > 60:
            return None                  # a normal session; only a quick exit is worth a look
        from . import crash
        try:
            found = crash.diagnose(inst.game_dir, started)
        except Exception:
            found = None
        if found is None and code == 0:
            return None
        return {"title": found.title if found else T("mc_crashed_title", "{name} crashed", name=inst.name),
                "text": found.text if found else T("mc_crashed", "It closed with exit code {code}. The Logs "
                                                   "page has the details.", code=code),
                "file": str(found.file) if found and found.file else "", "when": time.time()}

    def open_crash(self, inst: Instance) -> None:
        """The log that says why ``inst`` last crashed."""
        info = inst.config.get("lastCrash") or {}
        self._open_logs(inst.id, Path(info["file"]) if info.get("file") else None)

    def _open_logs(self, instance_id: str, path: Path | None) -> None:
        inst = IM.get(instance_id)
        if inst is not None:
            self.open_editor(inst, "logs", log_file=path)

    # ── game specs ──
    def _images(self) -> dict:
        imgs = {k: str(ASSETS / f"{k}.png") for k in ("hero", "logo", "icon", "cover")
                if (ASSETS / f"{k}.png").exists()}
        imgs.update({"logo_anchor_x": 0.5, "logo_anchor_y": 0.42, "logo_scale": 0.42})
        return imgs

    def _status(self, game):
        running = self.running_instance(game)
        if running:
            inst = self.instance(running)
            return T("mc_status_playing", "Playing"), inst.name if inst else running
        inst = self.selected()
        if inst is None:
            return T("mc_status_instance", "Instance"), T("mc_status_none", "None yet – Play creates one")
        return T("mc_status_instance", "Instance"), inst.name

    def games(self) -> list[dict]:
        from .ui_instances import InstancesTab
        metadata = {
            "description": T("mc_description",
                             "Explore infinite worlds and build anything from the simplest of homes to the "
                             "grandest of castles. Minecraft: Java Edition is the original version of the "
                             "best-selling game of all time, with unmatched modding support.\n\nManage "
                             "instances with Fabric, Quilt, Forge, NeoForge, Ornithe, Babric, LiteLoader, Rift, "
                             "or ModLoader, play Better than Adventure!, and install mods, resource packs, shaders and modpacks straight "
                             "from Modrinth."),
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
            "properties": self._properties(),
            "actions": [(T("mc_action_new", "New Minecraft instance…"), lambda g: self.open_add()),
                        (T("mc_action_updates", "Check modpacks for updates"),
                         lambda g: self.check_updates(manual=True)),
                        (T("mc_action_open_root", "Open Minecraft folder"), lambda g: self.open_path(V.ROOT))],
        }]
        if self.settings.get("libraryEntries"):
            for inst in self.instances():
                specs.append({
                    "key": f"instance:{inst.id}", "name": f"{inst.name} (Minecraft)", "platform": "linux",
                    "metadata": {**metadata, "description": f"{inst.describe()}\n\n" + metadata["description"]},
                    "images": self._images(), "launch": lambda g, i=inst.id: self.launch(g, IM.get(i)),
                    "status": lambda g, d=inst.describe(): d, "size_path": str(inst.dir),
                    "properties": self._properties(),
                    "actions": [(T("mc_action_edit", "Edit instance…"),
                                 lambda g, i=inst.id: self._edit_by_id(i)),
                                (T("mc_action_open_folder", "Open instance folder"),
                                 lambda g, d=inst.dir: self.open_path(d))],
                })
        return specs

    def _properties(self) -> list:
        """The game's Properties: the same settings as Settings → Minecraft – accounts, Java, defaults."""
        def page(game, parent):
            from .ui_settings import SettingsPage
            return SettingsPage(self, parent, embedded=True)
        return [(T("mc_properties_tab", "Minecraft"), page)]

    def _edit_by_id(self, instance_id: str) -> None:
        inst = IM.get(instance_id)
        if inst is not None:
            self.open_editor(inst)

    # ── windows ──
    def open_add(self, section: str = "") -> None:
        from .ui_add import AddInstanceDialog
        AddInstanceDialog.open(self, self.api.main_window, section)

    def open_editor(self, inst: Instance, page: str = "", *, log_file: Path | None = None) -> None:
        from .ui_editor import InstanceEditor
        InstanceEditor.open(self, inst, self.api.main_window, page, log_file=log_file)

    def open_path(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        self.api.ui.open_path(path)


def _screen_size() -> tuple[int, int] | None:
    """The primary screen in pixels (asked on the GUI thread; the launch job cannot)."""
    try:
        from PySide6.QtGui import QGuiApplication
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return None
        size, ratio = screen.size(), screen.devicePixelRatio()
        return round(size.width() * ratio), round(size.height() * ratio)
    except Exception:                        # noqa: BLE001 – a guess is fine
        return None


class MinecraftJava(Extension):
    """Minecraft: Java Edition – instances, loaders, mods and launching."""

    current: "MinecraftJava | None" = None

    def activate(self) -> None:
        self.controller = Controller(self.api)
        type(self).current = self
        self.api.games.provide(self.controller.games, id="minecraft_java")
        self.api.events.on("game_stopped", self.controller.on_game_stopped)
        self.api.ui.settings_page("Minecraft", self._settings_page, icon="grid")
        self.controller.start()

    def deactivate(self) -> None:
        if self.controller is not None:
            self.controller.stop()
        type(self).current = None
        self.controller = None

    def _settings_page(self, parent):
        from .ui_settings import SettingsPage
        return SettingsPage(self.controller, parent)
