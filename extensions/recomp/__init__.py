"""RecompLauncher's games in Playrax.

The catalogue, the installing, the setup, the settings, saves and mods are all
done by RecompLauncher's own code (https://recomplauncher.com/, by elripalda,
GPL-3.0-or-later). That code is built here, from their release, into an engine
with no window: their launcher is never started. Playrax shows everything in
its own store, library and console mode.
"""

from __future__ import annotations

import shutil
import time
from inspect import signature

from PySide6.QtCore import QTimer

from playrax.api import ArtworkProvider, Extension
from playrax.api.run import Cancelled, Step

from .console import Screens
from .engine.build import missing
from .games import LOOK_EVERY, Shelf
from .pages import ProtonPage, OptionsPage, SavesPage, SettingsPage, SetupPage, SetupWindow
from .records import Records
from .service import Service
from .shop import Catalogue as ConsoleCatalogue
from .shop import Store, StorePage

#: How often the library is looked over, in seconds.
TICK = 15
#: What the job that builds their code goes by.
ENGINE_JOB = "recomp-engine"
#: What an earlier version of this extension kept (their AppImage and its screens), and no longer needs.
LEFT_OVER = ("launcher", "web")


class RecompLauncher(Extension):
    def activate(self) -> None:
        self.records = Records()
        self.service = Service(self.api, self.records)
        self.catalogue = self.service.catalogue
        self.shelf = Shelf(self, self.service, self.records, self.catalogue)
        self.screens = Screens(self.shelf)
        self.store = Store(self.shelf)
        self.windows: dict = {}
        self._busy = False
        self._maintaining = self._asking = False
        self._looked = time.monotonic() - LOOK_EVERY + 45    # the first look is soon after starting

        ui = self.api.ui
        ui.store_section(self.tr("recomp_title"), lambda parent: StorePage(self.store, parent), icon="gamepad", id="recomp",
                         catalogue=ConsoleCatalogue(self.store), hosts=("recompstore.com", "recomplauncher.com"))
        ui.settings_page(self.tr("recomp_title"), lambda parent=None: OptionsPage(self.shelf, parent), icon="gamepad", id="recomp")
        self.screens.register()
        self.api.artwork.provide(ArtworkProvider(name=self.id, fetch=lambda game, kind: self.shelf.art(str(game.entry.get("key", "")), kind),
                                                 handles=lambda game: game.extension_id == self.id, kinds=("cover", "hero", "logo", "icon")))
        self.api.artwork.provide(ArtworkProvider(name=f"{self.id}-logo", fetch=lambda _game, _kind: self.shelf.logo(), last=True,
                                                 handles=lambda game: game.extension_id == self.id, kinds=("icon",)))
        self.api.events.on("game_stopped", self._stopped)
        self.api.events.on("job_finished", self._job_finished)
        self.api.events.on("app_quit", lambda *_: self.service.close())
        self.api.process.hold_restart(lambda: self._busy or bool(self.service.builder.phase))
        self.service.listen(self._heard)
        self.service.needed = lambda: self.prepare_engine()

        self._timer = QTimer()
        self._timer.setInterval(TICK * 1000)
        self._timer.timeout.connect(self.tick)
        self._timer.start()
        self.api.jobs.run_async(self._start_off, on_done=lambda _: self.shelf.sync(), on_error=lambda exc: self.log.info("%s", exc))
        self.shelf.sync(tell=False)                          # the library is read after this, and there may be no window yet

    def deactivate(self) -> None:
        self._timer.stop()
        self.shelf.closed = True
        self.service.forget(self._heard)
        self.service.close()

    def _start_off(self) -> None:
        """Read the catalogue that is on the disk, and clear away what the old way of doing this left.

        Off the interface's thread. Nothing is fetched here: the store gets the
        list when it is opened, and :meth:`maintain` keeps it current after that.
        """
        for name in LEFT_OVER:
            shutil.rmtree(self.api.storage.path(name, "x").parent, ignore_errors=True)
        self.catalogue.entries()

    # ── what is heard ──
    def _heard(self, name: str, payload) -> None:
        if name == "game" and isinstance(payload, dict):
            self.shelf.game_said(payload)
        elif name == "engine-stopped":
            self.shelf.engine_stopped()
        elif name == "toast" and isinstance(payload, str):          # what their screens would have said
            self.api.ui.toast(payload, "info", 8000)
        elif name == "playrax-notice" and isinstance(payload, dict):
            if payload.get("title") != "Quick menu":                # theirs is not there; Playrax has its own
                self.api.ui.toast(" – ".join(str(payload.get(k) or "") for k in ("title", "body")).strip(" –"), "info", 8000)
        elif name == "playrax-achievement" and isinstance(payload, dict):
            title = str(payload.get("title") or "")
            if title:
                self.api.ui.toast(self.tr("recomp_achievement", name=title), "success", 7000)

    def _stopped(self, game, *_) -> None:
        if game.extension_id == self.id:
            self.shelf.stopped(game)

    def _job_finished(self, *_) -> None:
        if self.api.jobs.state(ENGINE_JOB) is None:
            self.api.ui.withdraw("building")
        QTimer.singleShot(0, self.shelf.sync)

    # ── the engine, the first time ──
    def prepare_engine(self, again: bool = False) -> None:
        """Build their code, where this computer has none of it yet. On the interface's thread.

        ``again`` is somebody pressing Try again. Without it, what went wrong once is not tried over and over.
        """
        service = self.service
        if service.builder.ready() or self._asking or self.api.jobs.state(ENGINE_JOB) is not None:
            return
        if (service.error or service.lacking) and not again:
            return
        self._asking = True
        service.error, service.lacking = "", []

        def build(progress):
            try:
                service.build(progress)
            except Cancelled:
                service.error = self.tr("recomp_setup_stopped")
                raise

        def failed(exc):
            service.error = str(exc)
            self.log.warning("recomp: %s", exc)

        def answered(lacking):
            self._asking = False
            if lacking:
                service.lacking = lacking
                return
            title = self.tr("recomp_preparing")
            if self._job(title, build, self._engine_there, failed):
                # Nobody has asked for this by itself, and a computer that is suddenly busy looks as if something was wrong with it.
                self.api.ui.notice("building", self.tr("recomp_notice"), self.tr("recomp_why_busy"), standing=True)

        def no_answer(exc):
            self._asking = False
            failed(exc)

        self.api.jobs.run_async(missing, on_done=answered, on_error=no_answer)

    def _job(self, title: str, build, good, bad) -> bool:
        more = {"about": self.tr("recomp_why_busy")} if "about" in signature(self.api.jobs.start_task).parameters else {}          # from Playrax 2.76
        return self.api.jobs.start_task(ENGINE_JOB, title, [Step(title, build)], on_success=good, on_error=bad, **more)

    def _engine_there(self) -> None:
        self.api.ui.toast(self.tr("recomp_setup_done"), "success", 7000)
        self.shelf.changed()
        self._after_maintaining(bool(self.shelf.installed_items()))

    # ── looking after it ──
    def tick(self) -> None:
        self.shelf.sync()
        if not self.service.builder.ready() and not self.api.process.running():
            self.prepare_engine()
        if self.service.running():
            def look():
                engine = self.service.engine
                busy = engine is not None and engine.busy()
                if not busy:
                    self.service.rest()
                return busy

            self.api.jobs.run_async(look, on_done=lambda busy: setattr(self, "_busy", busy), on_error=lambda exc: self.log.info("%s", exc))
        else:
            self._busy = False
        if time.monotonic() - self._looked > LOOK_EVERY:
            self.maintain()

    def maintain(self) -> None:
        """A newer catalogue, a newer release of their code, and the installed games' new versions."""
        if self._maintaining or self.api.process.running():   # not while a game runs: the next tick asks again
            return
        self._maintaining, self._looked = True, time.monotonic()
        installed = bool(self.shelf.installed_items())

        def ask():
            if (installed or self.catalogue.entries()) and self.catalogue.stale():
                self.catalogue.fetch()
                self.catalogue.entries()
            builder = self.service.builder
            if not builder.ready() or missing():            # the first build is prepare_engine's
                return None
            release = builder.newest()
            return release if builder.wanted(release) else None

        def answered(release):
            if release is None:
                self._after_maintaining(installed)
                return

            def build(progress):
                self.service.stop()
                self.service.build(progress, release)

            title = self.tr("recomp_building", version=release["version"])
            if not self._job(title, build, lambda: self._after_maintaining(installed), lambda exc: self.log.warning("recomp: %s", exc)):
                self._after_maintaining(installed)
            self._maintaining = False

        def failed(exc):
            self._maintaining = False
            self.log.info("recomp: looking for what is new: %s", exc)

        self.api.jobs.run_async(ask, on_done=answered, on_error=failed)

    def _after_maintaining(self, installed: bool) -> None:
        self._maintaining = False
        settings = self.records.settings()
        if installed and self.service.builder.ready() and (settings.get("check_updates", True) or settings.get("auto_update_all")):
            self.shelf.look()

    # ── a game's pages ──
    def properties_pages(self, ctl):
        proton = [(self.tr("recomp_tab_proton"), lambda game, parent: ProtonPage(ctl, parent))] if ctl.record().get("proton") else []
        return [(self.tr("recomp_tab_setup"), lambda game, parent: SetupPage(ctl, parent)), *proton,
                (self.tr("recomp_tab_settings"), lambda game, parent: SettingsPage(ctl, parent)),
                (self.tr("recomp_tab_saves"), lambda game, parent: SavesPage(ctl, parent))]

    def open_setup(self, ctl) -> None:
        """A game's setup: the console's own page where that is what somebody is using, and a window otherwise."""
        game = ctl.game()
        self.screens.opened(ctl.game_id)
        if game is not None and self.api.ui.show_console_page("setup", game):
            return
        window = self.windows.get(ctl.game_id)
        if window is None:
            window = self.windows[ctl.game_id] = SetupWindow(ctl, self.api.window)
            window.finished.connect(lambda _=0, gid=ctl.game_id: self.windows.pop(gid, None))
        window.show()
        window.raise_()
        window.activateWindow()
