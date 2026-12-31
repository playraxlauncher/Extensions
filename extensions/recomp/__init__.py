"""RecompLauncher inside Playrax.

Everything is theirs (https://recomplauncher.com/, by elripalda, GPL-3.0-or-later):
their catalogue, their installing and setting up, their saves, mods, controllers
and settings. Playrax downloads their own release, keeps it up to date, runs it
with its window out of sight and shows its screens as a page of its own. What it
installs is in Playrax's library too. Nothing about which games there are, or
what may be done with them, is decided here: that is the launcher's catalogue.
"""

from __future__ import annotations

import itertools
import re
import subprocess
import threading
import time
from concurrent.futures import Future
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, Qt, QTimer, Signal

from playrax.api import ArtworkProvider, Extension, paths
from playrax.api.game import GameController
from playrax.api.run import GameSpec, InstalledGame, Progress, Step, StepError

from .control import AlreadyOpen, ControlError, Session, others
from .records import Records
from .upstream import Upstream, UpstreamError

#: How often their releases are looked at, and how long the launcher stays up with nothing to do.
LOOK_EVERY = 6 * 3600
IDLE = 10 * 60
TICK = 15
#: A game's "process" in Playrax: it lasts as long as the launcher says the game does.
WHILE = 'while [ -e "$1" ]; do sleep 1; done'


def events_of(screens: Path) -> set[str]:
    """Every event their screens listen for, read out of their own scripts, so that new ones are heard too."""
    found = {"game"}
    for script in Path(screens).glob("*.js"):
        found.update(re.findall(r"(?:\.listen|ownListen)\(\s*'([\w:/-]+)'", script.read_text(encoding="utf-8", errors="replace")))
    return {e for e in found if not e.startswith("tauri://")}      # those are their window's; the page makes its own


class _Gui(QObject):
    """A way onto the interface's thread from the launcher's and the server's."""

    do = Signal(object)

    def __init__(self):
        super().__init__()
        self.do.connect(lambda fn: fn(), Qt.ConnectionType.QueuedConnection)


class Recomp(GameController):
    """One of the games RecompLauncher has installed, in Playrax's library."""

    editable_metadata = "all"

    def __init__(self, ext: "RecompLauncher", game_id: str):
        super().__init__(folder=ext.dir)
        self.x, self.game_id = ext, game_id
        self.ext_id = ext.id
        self.game_folder = InstalledGame(ext.id, paths.INSTALLED_GAMES_DIR / ext.id / game_id)
        self.homepage = "https://recomplauncher.com/"
        about = ext.records.about(game_id)
        self.spec = GameSpec(key=game_id, name=about.pop("name"), **about)

    def entry(self) -> dict:
        return self.x.records.installed().get(self.game_id) or {}

    def installed(self) -> bool:
        return self.x.records.there(self.game_id)

    def version(self) -> str:
        entry = self.entry()
        return str(entry.get("version") or entry.get("tag") or "")

    def install_steps(self, ask):
        return []

    def play(self, game) -> None:
        self.x.play(game, self.game_id)

    def launch_spec(self):
        """For a shortcut outside Playrax: their own way of starting one game."""
        if not self.x.upstream.unpacked():
            raise StepError(self.x.tr("recomp_gone"))
        return [str(self.x.upstream.run), "--play", self.game_id], self.x.upstream.settings(), str(self.x.upstream.folder)

    def ask_uninstall(self) -> None:
        game, tr = self.game(), self.x.tr
        if game is None or self.api.process.busy(game):
            self.api.ui.alert(self.spec.name, tr("recomp_busy_game"), kind="warning")
            return
        if not self.api.ui.confirm(tr("recomp_uninstall_title", name=self.spec.name), tr("recomp_uninstall_text"),
                                   ok_text=tr("recomp_uninstall_ok"), danger=True):
            return
        title = tr("recomp_uninstalling", name=self.spec.name)
        self.start(title, [Step(title, lambda _progress: self.uninstall())], self.x.sync)

    def uninstall(self) -> None:
        self.x.call("uninstall", {"id": self.game_id, "deleteFiles": True, "keepSaves": True}, timeout=900)

    def open_folder(self) -> None:
        folder = self.entry().get("path")
        if folder:
            self.api.ui.open_path(folder)

    def extra_actions(self):
        return [(self.x.tr("recomp_open_there"), lambda: self.x.open_at(self.game_id))]

    def _games(self) -> list[dict]:
        if not self.installed():
            return []
        said = super()._games()
        said[0].update(size_path=str(self.entry().get("path") or ""), install_size=int(self.entry().get("size") or 0), movable=False)
        return said


class RecompLauncher(Extension):
    def activate(self) -> None:
        self.records = Records()
        self.upstream = Upstream(self.api.storage.path("launcher", "x").parent, self.api.net.get_json, self.api.net.download)
        self.controllers: dict[str, Recomp] = {}
        self.session: Session | None = None
        self.site = None
        self.page = None
        self.profile = None
        #: Whether a game, a download or a setup is under way there.
        self.busy = False
        #: Whether its screens are being shown here, so their own window steps aside.
        self.showing = False
        self._starting = threading.RLock()
        self._asking = threading.Lock()
        self._answers: dict[str, Future] = {}
        self._numbers = itertools.count(1)
        self._flags: dict[str, Path] = {}
        self._quiet_since = 0.0
        self._looked = time.monotonic() - LOOK_EVERY + 60    # the first look is a minute after starting
        self._closing = False
        self._there: set[str] = set()
        self._sync_due = False
        self._gui = _Gui()
        pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        self._pictures = [self.records.folder / "covers", Path(pictures) / "RecompLauncher"]
        for flag in self.api.storage.path("running", "x").parent.iterdir():
            flag.unlink(missing_ok=True)                    # left by a Playrax that did not end well

        self.api.ui.sidebar_item(self.tr("recomp_title"), self._page, icon="gamepad", id="recomp", web=True)
        self.api.artwork.provide(ArtworkProvider(name=self.id, fetch=self._art, handles=lambda game: game.extension_id == self.id,
                                                 kinds=("cover", "hero", "logo", "icon")))
        self.api.events.on("game_stopped", self._stopped)
        self.api.process.hold_restart(lambda: self.busy)
        self._timer = QTimer()
        self._timer.setInterval(TICK * 1000)
        self._timer.timeout.connect(self.tick)
        self._timer.start()
        self.sync(tell=False)                               # the library is read after this, and there may be no window yet

    def deactivate(self) -> None:
        self._closing = True
        self._timer.stop()
        if self.page is not None:
            self.page.fullscreen(False)
        session, self.session = self.session, None
        if session is not None and not self.busy:           # a download or a game of theirs is left to finish
            session.stop()
        if self.site is not None:
            self.site.close()
            self.site = None

    # ── the library ──
    def sync(self, tell: bool = True) -> None:
        """Put in the library what their launcher has installed, and take out what it no longer has."""
        there = {game_id for game_id in self.records.installed() if self.records.there(game_id)}
        for game_id in sorted(there - set(self.controllers)):
            self.controllers[game_id] = Recomp(self, game_id)
            self.controllers[game_id].setup(self.api)
        if there != self._there:
            self._there = there
            if tell:
                self.api.games.changed()

    def _sync_now(self) -> None:
        self._sync_due = False
        if not self._closing:
            self.sync()

    def _art(self, game, kind: str) -> str:
        return self.records.picture(str(game.entry.get("key", "")), kind)

    # ── the launcher ──
    def ensure(self, progress: Progress | None = None) -> Session:
        """The launcher running and listening, got first if need be. Not for the interface's thread."""
        with self._starting:
            if self._closing:
                raise ControlError("Playrax is closing")
            if self.session is not None and self.session.alive():
                return self.session
            self._get(progress)
            session = Session(self.upstream.run, self.api.storage.cache_dir / "launcher.log",
                              events_of(self.upstream.screens), heard=self._heard, env=self.upstream.environment())
            session.died = lambda: self._died(session)
            session.start()
            if self.upstream.follow(session.version, progress, self.tr("recomp_downloading")):
                session.events = sorted(events_of(self.upstream.screens))
            if self.showing:
                session.take_over()
            else:
                session.listen()
            self.session, self._quiet_since = session, time.monotonic()
            return session

    def _get(self, progress: Progress | None = None) -> None:
        """Have their release here and unpacked."""
        if not self.upstream.have():
            self.upstream.install(self.upstream.newest(), progress, self.tr("recomp_downloading"))
        self.upstream.unpack()

    def stop_launcher(self) -> None:
        with self._starting:
            session, self.session = self.session, None
            if session is not None:
                session.stop()
            self.busy = False

    def call(self, cmd: str, args: dict | None = None, timeout: float = 120.0):
        """Have their launcher do one of its commands, and give its answer. Not for the interface's thread."""
        session = self.ensure()
        key = f"px-{next(self._numbers)}"
        answer = self._answers[key] = Future()
        try:
            with self._asking:
                session.invoke(cmd, args, key)
            return answer.result(timeout)
        finally:
            self._answers.pop(key, None)

    def _heard(self, message: dict) -> None:
        """One thing the launcher said, on the relay's thread."""
        if "r" in message:
            answer = self._answers.get(message["r"])
            if answer is not None:
                if message.get("ok"):
                    answer.set_result(message.get("v"))
                else:
                    answer.set_exception(ControlError(str(message.get("v"))))
                return
        elif message.get("e") == "game":
            said = dict(message.get("p") or {})
            self._gui.do.emit(lambda: self.game_said(said))
        elif message.get("e") in ("install", "setup") and not self._sync_due:
            self._sync_due = True                            # their library may have changed: look, once for a burst of these
            self._gui.do.emit(lambda: QTimer.singleShot(2000, self._sync_now))
        if self.site is not None:
            self.site.mail.post(message)

    def _died(self, session: Session) -> None:
        def gone() -> None:
            if self.session is not session:
                return
            self.session, self.busy = None, False
            for answer in list(self._answers.values()):
                if not answer.done():
                    answer.set_exception(ControlError(self.tr("recomp_closed")))
            for flag in self._flags.values():
                flag.unlink(missing_ok=True)
            self._flags.clear()
            self.sync()
            if self.page is not None and self.showing:
                self.showing = False
                self.page.fullscreen(False)
                self.page.say(self.tr("recomp_closed"), self.tr("recomp_again"), self.open_screens)
        self._gui.do.emit(gone)

    # ── its screens ──
    def _page(self, parent=None):
        from .page import Page
        page = self.page = Page(self, parent)
        page.destroyed.connect(lambda *_: setattr(self, "page", None) if self.page is page else None)
        return page

    def open_screens(self) -> None:
        page = self.page
        if page is None:
            return
        self.showing = True
        page.say(self.tr("recomp_starting"))
        progress = Progress(report=lambda _text, done, total: self._gui.do.emit(lambda: self.page and self.page.progress(done, total)))

        def prepare():
            fresh = self.session is None or not self.session.alive()
            session = self.ensure(progress)
            if not fresh:
                session.take_over()                          # it was running by itself until now
            if self.site is None:
                self.site = self._new_site()
            return self.site

        self.api.jobs.run_async(prepare, on_done=self._screens_ready, on_error=self._screens_not)

    def _new_site(self):
        from .server import Site
        site = Site(self.upstream.screens, self.records.folder, self._pictures, self.asked, int(self.config.get("port") or 0))
        self.config.set("port", site.port)
        return site

    def _screens_ready(self, site) -> None:
        if self.page is not None:
            self.page.show_screens(site)

    def _screens_not(self, exc: BaseException) -> None:
        self.showing = False
        if self.page is None:
            return
        if isinstance(exc, AlreadyOpen):
            self.page.say(self.tr("recomp_already_open"), self.tr("recomp_close_it"), self.close_other)
        else:
            self.log.warning("could not show RecompLauncher: %s", exc)
            self.page.say(self.tr("recomp_failed", why=str(exc)), self.tr("recomp_again"), self.open_screens)

    def close_other(self) -> None:
        """Somebody's own RecompLauncher is open and they said to close it: the way its menu does."""
        if self.page is not None:
            self.page.say(self.tr("recomp_starting"))

        def close():
            self._get()
            subprocess.run([str(self.upstream.run), "--quit"], env=self.upstream.environment(), timeout=20, capture_output=True)
            for _ in range(20):
                if not others():
                    return
                time.sleep(0.5)

        self.api.jobs.run_async(close, on_done=lambda _: self.open_screens(), on_error=self._screens_not)

    def open_at(self, game_id: str, *, play: bool = False) -> None:
        """Their screens, on a game's page; ``play`` presses their Play, which asks whatever it has to."""
        self.api.ui.show_page("recomp")
        tries = [0]

        def when_there() -> None:
            tries[0] += 1
            if self.site is None or self.page is None or self.page.view is None:
                if tries[0] < 600:                           # the first time there is a launcher to download
                    QTimer.singleShot(500, when_there)
                return
            self.site.mail.post({"e": "open-game", "p": game_id})
            if play and re.fullmatch(r"[\w./:-]+", game_id):
                QTimer.singleShot(2000, lambda: self.page and self.page.script(f"window.playGame && window.playGame('{game_id}')"))

        QTimer.singleShot(200, when_there)

    def asked(self, what: str, said: dict):
        """What their screens ask of the window they think they are in. On a thread of the server's."""
        if what == "invoke":
            self._invoke(str(said["cmd"]), dict(said.get("args") or {}), str(said["id"]))
        elif what == "emit":
            if self.session is not None:
                self.session.run("await window.__TAURI__.event.emit(args.name, args.payload); return { v: true };",
                                 {"name": str(said.get("name")), "payload": said.get("payload")})
        elif what == "window":
            return self._on_gui(lambda: self._window(said))
        elif what == "dialog":
            return self._on_gui(lambda: self._dialog(said), 600)
        return None

    def _invoke(self, cmd: str, args: dict, key: str) -> None:
        answer = {"r": key, "ok": True, "v": None}
        try:
            if cmd in ("prepare_tv_mode", "leave_tv_mode"):   # Big Picture is this page filling the screen, not their window
                on = cmd == "prepare_tv_mode"
                self._gui.do.emit(lambda: self.page and self.page.fullscreen(on))
            elif cmd == "set_ui_scale":                        # their window's zoom is this page's zoom
                factor = min(2.0, max(0.5, float(args.get("scale") or 1)))
                self._gui.do.emit(lambda: self.page and self.page.zoom(factor))
            elif cmd == "open_url" and str(args.get("url", "")).startswith(("http://", "https://")):
                url = str(args["url"])                       # a shop's address goes to that shop in Playrax
                self._gui.do.emit(lambda: self.api.ui.open_link(url))
            elif cmd == "update_launcher":                   # theirs would start itself again without us
                threading.Thread(target=self._update_from_screens, args=(key,), name="recomp-update", daemon=True).start()
                return
            else:
                session = self.ensure()
                with self._asking:
                    session.invoke(cmd, args, key)
                return
        except Exception as exc:                             # noqa: BLE001 – their page shows it
            answer.update(ok=False, v=str(exc))
        if self.site is not None:
            self.site.mail.post(answer)

    def _update_from_screens(self, key: str) -> None:
        try:
            self.update_launcher()
            site = self.site
            self._gui.do.emit(lambda: self.page and site and self.page.show_screens(site))
        except Exception as exc:                             # noqa: BLE001 – their page shows it
            if self.site is not None:
                self.site.mail.post({"r": key, "ok": False, "v": str(exc)})

    def update_launcher(self, release: dict | None = None) -> None:
        release = release or self.upstream.newest()
        with self._starting:
            if release["version"] == self.upstream.version:
                return
            self.stop_launcher()
            self.upstream.install(release, None, self.tr("recomp_downloading"))
            if self.showing:
                self.ensure()

    def _on_gui(self, fn, timeout: float = 30.0):
        done, out = threading.Event(), []

        def run() -> None:
            try:
                out.append(fn())
            finally:
                done.set()

        self._gui.do.emit(run)
        done.wait(timeout)
        return out[0] if out else None

    def _window(self, said: dict):
        if self.page is None or self.page.view is None:
            return False
        if said.get("do") == "fullscreen":
            return self.page.fullscreen(bool(said.get("on")))
        return self.page.view.isWindow()

    def _dialog(self, options: dict):
        from PySide6.QtWidgets import QFileDialog
        parent = self.page.window() if self.page is not None else None
        title = str(options.get("title") or "")
        start = str(options.get("defaultPath") or Path.home())
        if options.get("directory"):
            return QFileDialog.getExistingDirectory(parent, title, start) or None
        filters = ";;".join(f"{f.get('name', '')} ({' '.join('*.' + e for e in f.get('extensions') or ['*'])})"
                            for f in options.get("filters") or [])
        if options.get("multiple"):
            return QFileDialog.getOpenFileNames(parent, title, start, filters)[0] or None
        return QFileDialog.getOpenFileName(parent, title, start, filters)[0] or None

    # ── playing ──
    def play(self, game, game_id: str) -> None:
        self.api.process.preparing(game, self.tr("recomp_starting"))

        def failed(exc: BaseException) -> None:
            self.api.process.preparing(game, None)
            if str(exc).startswith("NEED_"):                 # it wants a file or a setup first: their screens ask for it
                self.open_at(game_id, play=True)
            elif isinstance(exc, AlreadyOpen):
                self.api.process.failed(game, self.tr("recomp_already_open"))
            else:
                self.api.process.failed(game, str(exc))

        self.api.jobs.run_async(self.call, "play", {"id": game_id}, 900, on_done=lambda _: self.api.process.preparing(game, None),
                                on_error=failed)

    def game_said(self, said: dict) -> None:
        """Their launcher says a game started or stopped, whoever pressed Play."""
        game_id, state = str(said.get("id") or ""), said.get("state")
        self.sync()
        if state == "running":
            game = self.api.games.find(game_id)
            if game is None or self.api.process.is_running(game):
                return
            flag = self._flags[game_id] = self.api.storage.path("running", str(next(self._numbers)))
            flag.touch()
            self.api.process.preparing(game, None)
            self.api.process.launch(game, ["sh", "-c", WHILE, "recomp", str(flag)])
        elif state == "stopped":
            flag = self._flags.pop(game_id, None)
            if flag is not None:
                flag.unlink(missing_ok=True)

    def _stopped(self, game, *_) -> None:
        """Stop pressed in Playrax: the game is still running there, so their launcher is told to close it."""
        if game.extension_id != self.id:
            return
        game_id = str(game.entry.get("key", ""))
        flag = self._flags.pop(game_id, None)
        if flag is not None and flag.exists():
            flag.unlink(missing_ok=True)
            self.api.jobs.run_async(self.call, "stop", {"id": game_id})

    # ── looking after it ──
    def tick(self) -> None:
        self.sync()
        session = self.session
        if session is not None and session.alive():
            self.api.jobs.run_async(self._check, session, on_error=lambda exc: self.log.info("%s", exc))
        elif self.upstream.version and time.monotonic() - self._looked > LOOK_EVERY:
            self._looked = time.monotonic()
            self.api.jobs.run_async(self.maintain, on_error=lambda exc: self.log.info("looking for updates: %s", exc))

    def _check(self, session: Session) -> None:
        status = session.status()
        visible = bool((status.get("window") or {}).get("visible"))
        self.busy = bool(status.get("downloads") or status.get("setups") or status.get("running"))
        if self.showing and visible:
            session.hide()                                   # opened from its tray icon: the page is here
            self._gui.do.emit(lambda: self.api.ui.show_page("recomp"))
        if self.busy or self.showing or visible:
            self._quiet_since = time.monotonic()
        elif time.monotonic() - self._quiet_since > IDLE:
            self.stop_launcher()

    def maintain(self) -> None:
        """With nobody looking: take a newer launcher, and let it update the games if its settings say so."""
        if self.showing or self.session is not None or others():     # their own, open, does this itself
            return
        if self.api.process.running():                              # not while a game runs: the next tick asks again
            self._looked = time.monotonic() - LOOK_EVERY
            return
        try:
            self.update_launcher(self.upstream.newest())
        except (UpstreamError, OSError) as exc:
            self.log.info("no newer RecompLauncher for now: %s", exc)
        settings = self.records.settings()
        if self._there and (settings.get("auto_update_all") or settings.get("check_updates")):
            self.ensure()                                    # it looks for itself, and is stopped when it is done
