"""Background work that can never take the interface down with it.

Every crash of the launcher that came from this extension had the same shape:
a worker thread let go of the last reference to something that owned a Qt
widget – a dialog captured in a callback, a progress window captured in a
lambda – and Qt then destroyed that widget on the wrong thread. Qt does not
survive that.

The rule here is that a worker thread is never the last one holding anything.
Everything a job was given, and everything it reports back to, is kept alive
by a registry that only the GUI thread touches; the worker drops its own
references *before* it says it has finished, and the GUI thread lets go last.

    tasks.run(self, fn, arg, on_done=self._got, on_error=self._failed)
    tasks.run(self, job, progress=True, on_progress=self._moved, heavy=True)

``owner`` is the widget the answer is for. When it has gone by the time the
answer arrives, the callbacks are simply not called.
"""

from __future__ import annotations

import itertools
import logging
import queue
import threading
import traceback
import weakref
from dataclasses import dataclass, field
from typing import Any, Callable

import shiboken6
from PySide6.QtCore import QCoreApplication, QObject, QThread, Signal, Slot

from . import net

log = logging.getLogger("playrax.ext.minecraft_java")

_DONE, _ERROR, _PROGRESS = 0, 1, 2
QUICK_THREADS = 8


class _Hub(QObject):
    """Lives on the GUI thread for the whole session; workers only emit on it."""
    deliver = Signal(int, int, object)

    @Slot(int, int, object)
    def _receive(self, token: int, kind: int, payload: object) -> None:
        _deliver(token, kind, payload)


@dataclass
class _Entry:
    owner: Any                      # weakref.ref | None
    on_done: Callable | None
    on_error: Callable | None
    on_progress: Callable | None
    keep: tuple                     # fn, args, kwargs – released on the GUI thread
    progress: net.Progress | None = None
    finished: bool = False


@dataclass
class _Carrier:
    """What a worker is handed. It empties this before reporting back."""
    token: int
    fn: Any
    args: tuple
    kwargs: dict
    progress: Any = None
    extra: dict = field(default_factory=dict)


_hub: _Hub | None = None
_entries: dict[int, _Entry] = {}
_ids = itertools.count(1)
_quick: "queue.Queue[_Carrier | None]" = queue.Queue()
_quick_threads: list[threading.Thread] = []
_lock = threading.Lock()


def _gui_thread() -> bool:
    app = QCoreApplication.instance()
    return app is None or QThread.currentThread() == app.thread()


def _get_hub() -> _Hub:
    global _hub
    if _hub is None:
        _hub = _Hub()
        app = QCoreApplication.instance()
        if app is not None:
            _hub.moveToThread(app.thread())
        _hub.deliver.connect(_hub._receive)
    return _hub


def _emit(token: int, kind: int, payload: object) -> None:
    hub = _hub
    if hub is None:
        return
    try:
        hub.deliver.emit(token, kind, payload)
    except RuntimeError:            # the application is shutting down
        pass


def _progress_callback(token: int):
    """A progress callback that holds nothing but a number."""
    def report(snapshot):
        _emit(token, _PROGRESS, snapshot)
    return report


#: Playrax's way of being told that something would be cut off by closing it
#: (``api.jobs.under_way``), once the extension is running. An older one has none.
under_way: Callable | None = None


def _announced(carrier: _Carrier, title: str) -> None:
    """Do a job that closing Playrax would cut off, and have it say so for as long as it takes."""
    progress = carrier.progress

    def percent() -> int | None:
        _text, done, total, bytes_done, bytes_total = progress.snapshot()
        return bytes_done * 100 // bytes_total if bytes_total else done * 100 // total if total else None
    with under_way(title, percent=percent if progress is not None else None):
        _execute(carrier)


def _execute(carrier: _Carrier) -> None:
    token = carrier.token
    fn, args, kwargs, progress = carrier.fn, carrier.args, carrier.kwargs, carrier.progress
    carrier.fn = carrier.args = carrier.kwargs = carrier.progress = None
    kind, payload = _DONE, None
    try:
        if progress is not None:
            payload = fn(progress, *args, **kwargs)
        else:
            payload = fn(*args, **kwargs)
    except BaseException as exc:            # noqa: BLE001 – reported, never raised here
        kind, payload = _ERROR, exc
        if not isinstance(exc, net.Cancelled):
            log.debug("background job failed:\n%s", traceback.format_exc())
    # Let go of everything before saying so: the registry on the GUI thread
    # still holds all of it, so none of these is the last reference.
    del fn, args, kwargs, progress
    _emit(token, kind, payload)
    del payload


def _quick_worker() -> None:
    while True:
        carrier = _quick.get()
        if carrier is None:
            return
        _execute(carrier)
        del carrier


def _ensure_quick_threads() -> None:
    with _lock:
        alive = [t for t in _quick_threads if t.is_alive()]
        _quick_threads[:] = alive
        while len(_quick_threads) < QUICK_THREADS:
            t = threading.Thread(target=_quick_worker, name=f"mc-quick-{len(_quick_threads)}", daemon=True)
            t.start()
            _quick_threads.append(t)


def run(owner: QObject | None, fn: Callable, *args, on_done: Callable | None = None,
        on_error: Callable | None = None, on_progress: Callable | None = None,
        progress: bool | net.Progress = False, heavy: bool = False, title: str = "", **kwargs) -> int:
    """Run ``fn(*args, **kwargs)`` off the GUI thread; answers come back on it.

    With ``progress`` the job is called as ``fn(progress, *args)`` and every
    report reaches ``on_progress(snapshot)``. ``heavy`` gives the job a thread
    of its own – for installs that may take minutes – instead of a place in
    the shared queue of quick lookups. Returns a token for :func:`cancel`.
    ``title`` is for one that should not be cut off: Playrax asks before it
    closes while that is going on.

    ``fn`` and its arguments must not hold widgets: they are what a worker
    thread touches. The callbacks may, and usually do.
    """
    _get_hub()
    token = next(_ids)
    prog: net.Progress | None = None
    if isinstance(progress, net.Progress):
        prog = progress
        prog.set_callback(_progress_callback(token))
    elif progress:
        prog = net.Progress(_progress_callback(token))
    owner_ref = None
    if owner is not None:
        try:
            owner_ref = weakref.ref(owner)
        except TypeError:
            owner_ref = None
    _entries[token] = _Entry(owner_ref, on_done, on_error, on_progress, (fn, args, kwargs), prog)
    carrier = _Carrier(token, fn, args, kwargs, prog)
    if heavy:
        told = bool(title) and under_way is not None
        threading.Thread(target=_announced if told else _execute, args=(carrier, title) if told else (carrier,), name=f"mc-job-{token}", daemon=True).start()
    else:
        _ensure_quick_threads()
        _quick.put(carrier)
    return token


def cancel(token: int) -> None:
    """Ask a job that took a ``progress`` to stop at its next checkpoint."""
    entry = _entries.get(token)
    if entry is not None and entry.progress is not None:
        entry.progress.cancel.set()


def running(token: int) -> bool:
    entry = _entries.get(token)
    return entry is not None and not entry.finished


def _owner_alive(entry: _Entry) -> bool:
    if entry.owner is None:
        return True
    obj = entry.owner()
    return obj is not None and shiboken6.isValid(obj)


def _deliver(token: int, kind: int, payload: object) -> None:
    if kind == _PROGRESS:
        entry = _entries.get(token)
        if entry is None or entry.on_progress is None or not _owner_alive(entry):
            return
        try:
            entry.on_progress(payload)
        except Exception:
            log.exception("progress callback failed")
        return
    entry = _entries.pop(token, None)
    if entry is None:
        return
    entry.finished = True
    callback = entry.on_done if kind == _DONE else entry.on_error
    if callback is not None and _owner_alive(entry):
        try:
            callback(payload)
        except Exception:
            log.exception("callback failed")
    elif kind == _ERROR and entry.on_error is None and not isinstance(payload, net.Cancelled):
        log.warning("background job failed: %s", payload)
    # ``entry`` – and with it the job, its arguments and the callbacks – goes
    # here, on the GUI thread.
