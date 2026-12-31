"""One of these games, as Playrax sees it: its state, its work and its page."""

from __future__ import annotations

import time

from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from playrax.api import Extension, require, tr
from playrax.api.game import Ask, GameController
from playrax.api.run import Step, format_size
from playrax.api.ui import Card, FlowLayout, button, label, section_label

from . import states
from .launcher import Launcher

ModsPage = require("migoto_mods").ModsPage

#: How long the helper's answer is trusted before it is asked again.
STATUS_AGE = 300


class AnimeGame(GameController):
    """Subclass it, name the game, and give it a :class:`Launcher`."""

    launcher: Launcher
    requires = ("git", "cargo")
    platform = "windows"
    install_note = ("Playrax builds a small helper from the an-anime-team launcher SDK, which needs "
                    "git and cargo and takes a few minutes the first time. After that it downloads "
                    "the game, which is large.")

    def __init__(self, folder=None):
        super().__init__(folder)
        self._status: dict = {}
        self._mods_update = False
        self._checked_at = 0.0
        self._checking = False

    # ── keeping up with the game ─────────────────────────────────────────
    def setup(self, api):
        super().setup(api)
        # Nobody should have to press "check for updates": the helper is asked
        # when the library loads and whenever the game is looked at, and the
        # Play button turns into Update on its own.
        api.events.on("library_loaded", lambda games: self.check())
        api.events.on("game_selected", self._on_selected)
        return self

    def _on_selected(self, game) -> None:
        if game is not None and game.extension_id == self.ext_id:
            self.check()

    def check(self, *, force: bool = False) -> None:
        """Ask the helper where the game stands – off the interface thread, always."""
        if self._checking or not self.launcher.built():
            return
        if not force and time.time() - self._checked_at < STATUS_AGE:
            return
        self._checking = True

        def done(result) -> None:
            self._checking = False
            self._know(*result)
            self.api.games.updated(self.game())

        def failed(_exc) -> None:
            self._checking = False
            self._checked_at = time.time()

        self.api.jobs.run_async(lambda: (self.launcher.status(), self.launcher.mods_update_waiting()),
                                on_done=done, on_error=failed)

    def _know(self, status: dict, mods_update: bool) -> None:
        self._status, self._mods_update = status, mods_update
        self._checked_at = time.time()

    # ── state ────────────────────────────────────────────────────────────
    def installed(self) -> bool:
        return self.launcher.built() and self.launcher.installed()

    def state(self) -> str:
        return str(self._status.get("state") or "")

    def status(self) -> dict:
        """The last answer the helper gave, as it was given."""
        return dict(self._status)

    def play_state(self) -> str:
        """What the big button offers. All of it is already known here, so there is no
        second, slower check to wait for: the button and the line beside it used to
        disagree for a quarter of an hour."""
        if not self.installed():
            return "missing"
        return "update" if self.update_waiting() else "ready"

    def update_waiting(self) -> bool:
        """Only what pressing Update can actually clear: the patch authors' advice is not that."""
        return self.state() in states.UPDATE_STATES or self._mods_update

    def version(self) -> str:
        return self.launcher.game_version()

    def runner_label(self) -> str:
        return self.launcher.wine_label()

    def wine(self):
        runner = self.launcher.runner()
        return (runner, self.launcher.prefix) if runner is not None else (None, None)

    def status_text(self) -> str:
        """Where it stands, then which build – the same order for every game."""
        if not self.launcher.built():
            return tr("gameext_not_installed")
        if not self.launcher.installed():
            return tr("gameext_not_downloaded")
        version, state = self.version(), self.state()

        def say(key: str, bare: str) -> str:
            return tr(key, version=version) if version else tr(bare)

        if self._mods_update:
            return say("gameext_mods_update", "gameext_mods_update_plain")
        if state in states.UPDATE_STATES:
            return say("gameext_update_from", "gameext_update_ready")
        # Advice from the patch's authors is on the game's own page, where
        # somebody who wants it will find it. Here it made a game that works
        # look like one that does not.
        if state in ("", "unknown", *states.SETTLED_STATES, *states.ADVISORY_STATES):
            return say("gameext_ready_version", "gameext_ready_to_play")
        # A state of its own that is in the way: "Needs a Wine build".
        detail = states.SHORT_STATE.get(state, state.replace("-", " ").capitalize())
        return f"{detail} · {version}" if version else detail

    def gate(self):
        """The telemetry servers are blocked before the game is ever started.

        Asked once: if the helper still reports them reachable after that, it
        is said on the game's page instead of standing in the way of the game.
        """
        if not self.installed() or self.state() != "telemetry":
            return None
        if self.game_folder.state().get("telemetry_blocked"):
            return None
        return "Block telemetry", lambda game: self.block_telemetry()

    # ── the work ─────────────────────────────────────────────────────────
    def install_steps(self, ask: Ask) -> list[Step]:
        return [Step("Building Playrax's helper", self.launcher.build_all),
                Step("Choosing the best Wine build", self.launcher.use_best_wine),
                Step("Preparing Wine, DXVK and the prefix", lambda p: self.launcher.cli(["prepare"], p)),
                Step(f"Downloading {self.spec.name}", lambda p: self.launcher.cli(["update"], p)),
                Step("Checking the game over", self._look)]

    def update_steps(self) -> list[Step]:
        """What the game is asking for *when the update runs*, and nothing else.

        Looked up as a step rather than beforehand, because what is known here
        can be five minutes old and the wrong command changes nothing.
        """
        return [Step("Checking Playrax's helper", self.launcher.refresh_helper),
                Step("Looking at what the game needs", self._look),
                Step(f"Updating {self.spec.name}", self._bring_up_to_date)]

    def _bring_up_to_date(self, progress) -> None:
        before = self.state()
        # Only when there is no usable Wine: it is a network round trip, and
        # done every time it made each update look like more than it was.
        if before == "wine-missing" or not self._status.get("wine_selected"):
            progress.text("Choosing the best Wine build")
            self.launcher.use_best_wine(progress)
            before = str(self.launcher.status(progress).get("state") or "")
        commands = states.update_commands(before, self.spec.name)
        for command, title in commands:
            progress.text(title)
            self.launcher.cli([command], progress)
        if self._mods_update and self.launcher.loader().ready():
            progress.text(f"Updating XXMI and {self.launcher.importer}")
            self.launcher.install_mods(progress)
        if not commands and not self._mods_update:
            progress.line(tr("gameext_up_to_date", name=self.spec.name))
        self._know(self.launcher.check_moved(before, progress), self.launcher.mods_update_waiting())

    def repair_steps(self, ask: Ask) -> list[Step]:
        return [Step("Checking Playrax's helper", self.launcher.refresh_helper),
                Step("Checking every game file", lambda p: self.launcher.cli(["repair"], p)),
                Step("Checking the game over", self._look)]

    def _look(self, progress) -> None:
        self._know(self.launcher.status(progress), self.launcher.mods_update_waiting())

    def block_telemetry(self) -> bool:
        def blocked() -> None:
            self.game_folder.save(telemetry_blocked=True)
            self.refresh()
        return self.start("Blocking the telemetry servers",
                          [Step("Editing /etc/hosts", lambda p: self.launcher.cli(["telemetry"], p)),
                           Step("Checking the game over", self._look)], on_success=blocked)

    def rebuild(self) -> bool:
        return self.start("Rebuilding Playrax's helper",
                          [Step("Building Playrax's helper", self.launcher.build_all),
                           Step("Checking the game over", self._look)])

    def newest_wine(self) -> bool:
        return self.start("Installing the newest Wine build",
                          [Step("Downloading Wine", self.launcher.use_best_wine)])

    def launch_spec(self):
        return self.launcher.launch_command()

    def uninstall(self) -> None:
        self.launcher.uninstall()
        self.game_folder.uninstall()
        self._know({}, False)

    # ── mods, through the migoto_mods library ────────────────────────────
    def mod_loader(self):
        return self.launcher.loader()

    def mods_enabled(self) -> bool:
        return self.launcher.mods_enabled()

    def set_mods_enabled(self, on: bool) -> None:
        self.launcher.set_mods_enabled(on)

    def install_mods(self) -> bool:
        if not self.installed():
            return False                    # it is put in the game's own folder
        return self.start("Setting up XXMI",
                          [Step(f"Installing XXMI and {self.launcher.importer}", self.launcher.install_mods),
                           Step("Checking the game over", self._look)])

    # ── where it all lives in the window ─────────────────────────────────
    def properties_pages(self):
        return [(tr("gameext_tab"), lambda game, parent: SetupPage(self, parent))]

    def tabs(self):
        return [(tr("mods_tab"), lambda game, parent: ModsPage(self, parent))]

    def open_folder(self) -> None:
        self.api.ui.open_path(self.launcher.game_dir)

    def _games(self) -> list[dict]:
        specs = super()._games()
        specs[0]["size_path"] = str(self.launcher.game_dir)
        specs[0]["uses_prefix"] = str(self.launcher.prefix)
        return specs


class SetupPage(QWidget):
    """Everything about the game that is not day to day.

    It installs, updates and chooses its Wine build by itself; what is here is
    for the times that is not enough.
    """

    def __init__(self, ctl: AnimeGame, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 12, 10, 12)
        lay.setSpacing(14)

        card = Card()
        lay.addWidget(card)
        self.state = card.add(label("", size=12.5, bold=True))
        self.detail = card.add(label("", "muted", wrap=True, size=9))
        row = FlowLayout(h_spacing=8, v_spacing=8)
        self.primary = button("", "primary", on_click=self._primary)
        self.update_btn = button("Check for updates", icon_name="refresh",
                                 on_click=lambda: self._started(ctl.update_now()))
        self.repair_btn = button("Check and repair", on_click=lambda: self._started(ctl.repair()))
        self.folder_btn = button("Open folder", icon_name="folder", on_click=ctl.open_folder)
        for widget in (self.primary, self.update_btn, self.repair_btn, self.folder_btn):
            row.addWidget(widget)
        card.body.addLayout(row)

        # Nothing below means anything until the helper is here to do it.
        self.rest = QWidget()
        outer, lay = lay, QVBoxLayout(self.rest)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(14)
        outer.addWidget(self.rest)
        outer.addStretch()

        lay.addWidget(section_label("Wine"))
        wine = Card()
        lay.addWidget(wine)
        top = QHBoxLayout()
        self.wine_state = label("", size=11)
        top.addWidget(self.wine_state, 1)
        self.wine_btn = button("Install the newest build", on_click=lambda: self._started(ctl.newest_wine()))
        top.addWidget(self.wine_btn)
        wine.body.addLayout(top)
        wine.add(label("The build the an-anime-team components list marks as current – the same one the "
                       "community launchers use.", "muted", wrap=True, size=8.5))

        lay.addWidget(section_label("Extras"))
        extra = Card()
        lay.addWidget(extra)
        more = FlowLayout(h_spacing=8, v_spacing=8)
        self.telemetry_btn = button("Block the telemetry servers",
                                    on_click=lambda: self._started(ctl.block_telemetry()))
        self.rebuild_btn = button("Rebuild Playrax's helper", on_click=lambda: self._started(ctl.rebuild()))
        self.uninstall_btn = button("Uninstall", "danger", icon_name="trash", on_click=self._uninstall)
        for widget in (self.telemetry_btn, self.rebuild_btn, self.uninstall_btn):
            more.addWidget(widget)
        extra.body.addLayout(more)
        extra.add(label("Blocking telemetry writes the game's telemetry servers into /etc/hosts and asks "
                        "for your password once. Playrax offers it in place of Play before the game is "
                        "first started.", "muted", wrap=True, size=8.5))
        if ctl.api is not None:
            for event in ("job_started", "job_finished", "game_updated"):
                ctl.api.events.on(event, lambda *_: self.refresh(), until=self)
        self.refresh()

    def refresh(self) -> None:
        ctl, launcher = self.ctl, self.ctl.launcher
        built, installed, busy = launcher.built(), ctl.installed(), ctl.busy()
        name = ctl.spec.name
        self.state.setText(tr("gameext_ready", name=name) if installed
                           else tr("gameext_not_installed_title", name=name))
        status = ctl.status()
        text = states.STATE_TEXT.get(ctl.state(), "")
        size = status.get("download_size") or 0
        if size:
            text = f"{text} ({format_size(size)} to download)"
        if installed and ctl.version():
            text = f"{text} · version {ctl.version()}".strip(" ·")
        self.detail.setText(text or (str(launcher.game_dir) if installed else ctl.install_note))
        self.primary.setText(tr("gameext_play") if installed else tr("gameext_install"))
        self.primary.setEnabled(not busy)
        self.rest.setVisible(built)
        for widget in (self.update_btn, self.repair_btn):
            widget.setVisible(built)
        for widget in (self.update_btn, self.repair_btn, self.wine_btn, self.telemetry_btn,
                       self.rebuild_btn, self.uninstall_btn):
            widget.setEnabled(built and not busy)
        self.folder_btn.setVisible(launcher.game_dir.is_dir())
        using = launcher.wine_label()
        self.wine_state.setText(f"Using {using}" if using else "No Wine build yet")

    def _started(self, ok: bool) -> None:
        """Get out of the way, so the work can be watched where it is shown."""
        if ok:
            parent = self.parent()
            while parent is not None and not isinstance(parent, QDialog):
                parent = parent.parent()
            if parent is not None:
                parent.accept()
                return
        self.refresh()

    def _primary(self) -> None:
        if self.ctl.installed():
            self._started(True)
            self.ctl.play_from_page()
        else:
            self._started(self.ctl.install())

    def _uninstall(self) -> None:
        self.ctl.ask_uninstall()
        self.refresh()


class AnimeGameExtension(Extension):
    """One of these games, as an extension. Name the :attr:`game_class` and that is all."""

    game_class: type[AnimeGame]

    def activate(self) -> None:
        self.game = self.game_class(folder=self.dir)
        self.game.setup(self.api)
        if hasattr(self.api.library, "saves"):
            self.api.library.saves(lambda game: "online" if game.extension_id == self.id else {})      # all of it is on their servers


__all__ = ["AnimeGame", "AnimeGameExtension", "SetupPage"]
