"""What Playrax asks of RecompLauncher's code: one engine, started when needed and built when it must be.

Everything that changes a game goes through here. The blocking calls are for
job and worker threads; what the engine announces is handed to the interface's
thread, where :meth:`Service.listen` hears it.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import TimeoutError as Late
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal

from playrax.api import tr
from playrax.api.run import Cancelled, Progress, StepError

from .catalogue import PART, Catalogue
from .engine.build import PACKAGES, Builder, family
from .engine.client import Busy, Engine, EngineError, launchers
from .records import Records

log = logging.getLogger(__name__)

#: How often their releases are looked at, and how long the engine stays with nothing to do.
LOOK_EVERY = 6 * 3600
IDLE = 10 * 60
#: Downloads and builds go on for hours on a slow line: the wait ends when the engine does.
LONG = 24 * 3600


class _Gui(QObject):
    """A way onto the interface's thread."""

    do = Signal(object)

    def __init__(self):
        super().__init__()
        self.do.connect(lambda fn: fn(), Qt.ConnectionType.QueuedConnection)


@dataclass(frozen=True)
class Setup:
    """What stands between somebody and the games while there is no engine."""

    state: str                     # "starting", "building", "lacking" or "failed"
    text: str                      # what is going on
    time: str = ""                 # how long it may still take
    share: float = -1.0            # of the way, 0 to 1; below 0 where that cannot be said
    command: str = ""              # what installs what is lacking here


def time_left(seconds: float) -> str:
    if seconds <= 0:
        return tr("recomp_left_over")
    if seconds < 75:
        return tr("recomp_left_soon")
    return tr("recomp_left_minutes", count=round(seconds / 60))


class Service:
    def __init__(self, api, records: Records | None = None):
        self.api = api
        self.records = records or Records()
        folder = api.storage.path("engine", "x").parent
        self.builder = Builder(folder, api.net.get_json, api.net.download)
        self.catalogue = Catalogue(self.records.folder, api.storage.cache_dir, api.net.download)
        self.engine: Engine | None = None
        self.lacking: list[str] = []                       # what building was found to need and not to be here
        self.error = ""                                    # why the last first build did not come to anything
        self.needed = lambda: None                         # asked on the interface's thread when there is no engine
        self.gui = _Gui()
        self._listeners: list = []
        self._ears: list = []
        self._ears_lock = threading.Lock()
        self._starting = threading.RLock()
        self._building = threading.Lock()
        self._used = 0.0
        self.looked = time.monotonic() - LOOK_EVERY + 60           # the first look is a minute after starting
        self.closing = False

    # ── hearing from it ──
    def listen(self, fn) -> None:
        """``fn(name, payload)`` on the interface's thread, for everything the engine says."""
        self._listeners.append(fn)

    def forget(self, fn) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    def on_gui(self, fn) -> None:
        self.gui.do.emit(fn)

    def _heard(self, name: str, payload) -> None:
        self._used = time.monotonic()
        with self._ears_lock:
            ears = list(self._ears)
        for hear in ears:                                   # on the reading thread: jobs waiting for this
            hear(name, payload)

        def tell() -> None:
            for fn in list(self._listeners):
                try:
                    fn(name, payload)
                except Exception:                           # noqa: BLE001 – one listener must not stop the rest
                    log.exception("recomp: hearing %s", name)

        self.on_gui(tell)

    def _died(self, engine: Engine) -> None:
        if self.engine is engine:
            self._heard("engine-stopped", None)

    # ── having it ──
    def setup(self) -> Setup | None:
        """``None`` once there is an engine. Quick enough to be asked every second."""
        builder = self.builder
        if builder.ready():
            return None
        if builder.phase:
            share, left = builder.going()
            if builder.phase != "compile":
                doing = tr("recomp_setup_getting")
            elif builder.done >= builder.total - 2:        # their own program: one part, and the longest
                doing = tr("recomp_setup_last")
            else:
                doing = tr("recomp_setup_compiling", done=builder.done, total=builder.total)
            return Setup("building", doing, time_left(left), share)
        if self.lacking:
            command = PACKAGES.get(family(), "")
            return Setup("lacking", tr("recomp_setup_lacking", what=", ".join(self.lacking)), share=0.0, command=command)
        if self.error:
            return Setup("failed", tr("recomp_setup_failed", why=self.error), share=0.0)
        return Setup("starting", tr("recomp_setup_starting"))

    def running(self) -> bool:
        return self.engine is not None and self.engine.alive()

    def version_now(self) -> str:
        return self.engine.version if self.running() else ""

    def ensure(self) -> Engine:
        """The engine, running. Not for the interface's thread.

        Where this computer has none yet, this does not build it: that takes minutes and is shown where it is
        done, see :meth:`setup`. It asks for it to be started on, and says so.
        """
        if not self.builder.ready():
            self.on_gui(self.needed)
            setup = self.setup()
            raise StepError(tr("recomp_setup_wait", what=(setup.time or setup.text) if setup else ""))
        with self._starting:
            if self.closing:
                raise StepError(tr("recomp_closing"))
            self._used = time.monotonic()
            if self.running():
                return self.engine
            if launchers():
                raise StepError(tr("recomp_already_open"))
            engine = Engine(self.builder.binary, self.api.storage.cache_dir / "engine.log", heard=self._heard, died=self._died)
            try:
                engine.start()
            except Busy as exc:
                raise StepError(tr("recomp_engine_busy")) from exc
            except EngineError as exc:
                raise StepError(tr("recomp_engine_failed", why=str(exc))) from exc
            self.engine = engine
            return engine

    def build(self, progress: Progress, release: dict | None = None) -> str:
        """Build the engine from their newest release. Gives its version."""
        with self._building:
            release = release or self.builder.newest()
            if self.builder.ready() and not self.builder.wanted(release):
                return self.builder.version
            text = tr("recomp_building", version=release["version"])
            self.builder.build(release, progress, text)
            return self.builder.version

    def stop(self) -> None:
        with self._starting:
            engine, self.engine = self.engine, None
            if engine is not None:
                engine.stop()

    def call(self, cmd: str, args: dict | None = None, timeout: float = 120.0):
        """One of their commands, and its answer. Not for the interface's thread."""
        engine = self.ensure()
        self._used = time.monotonic()
        try:
            return engine.call(cmd, args, timeout)
        except EngineError as exc:
            raise StepError(str(exc)) from exc

    @contextmanager
    def hearing(self, game_id: str, progress: Progress | None = None):
        """``(engine, news)``: while inside, what the engine says of this game piles up in ``news``.

        ``news`` holds ``(name, payload)``, for a job's thread to take from the front.
        """
        engine = self.ensure()
        recomp = game_id.split(PART)[0]
        news: list = []

        def mine(name, payload) -> None:
            if isinstance(payload, dict) and str(payload.get("id") or "").split(PART)[0] == recomp:
                news.append((name, payload))

        with self._ears_lock:
            self._ears.append(mine)
        try:
            yield engine, news
        finally:
            with self._ears_lock:
                self._ears.remove(mine)

    def follow(self, cmd: str, args: dict, progress: Progress, *, hears=None, cancel: str = "cancel"):
        """A long command of theirs as part of a job: what it says is shown, and Stop stops it there.

        ``hears(name, payload, progress)`` is given what the engine announces meanwhile, on the job's
        own thread.
        """
        game_id = str(args.get("id") or "")
        with self.hearing(game_id, progress) as (engine, news):
            answer = engine.send(cmd, args)
            while True:
                try:
                    return answer.result(0.2)
                except Late:
                    pass
                except EngineError as exc:
                    if str(exc) == "Cancelled":
                        raise Cancelled() from exc
                    raise StepError(str(exc)) from exc
                try:
                    while news:
                        name, payload = news.pop(0)
                        if hears is not None:
                            hears(name, payload, progress)
                    progress.check()
                except Cancelled:
                    if cancel:
                        engine.send(cancel, {"id": game_id})
                    raise
                self.touch()

    def touch(self) -> None:
        """Something is being waited for: the engine is not to be put away."""
        self._used = time.monotonic()

    # ── looking after it ──
    def idle(self) -> bool:
        return self.running() and time.monotonic() - self._used > IDLE

    def rest(self) -> None:
        """Stop an engine nothing has been asked of for a while. Not for the interface's thread."""
        engine = self.engine
        if engine is not None and self.idle():
            if engine.busy():
                self._used = time.monotonic()
            else:
                self.stop()

    def close(self) -> None:
        self.closing = True
        self.stop()

    @property
    def log_file(self) -> Path:
        return self.api.storage.cache_dir / "engine.log"
