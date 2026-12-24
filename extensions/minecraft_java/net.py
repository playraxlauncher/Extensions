"""HTTP helpers: JSON requests and verified, parallel file downloads."""

from __future__ import annotations

import hashlib
import logging
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests

from playrax.api import __playrax__, read_json, write_json

log = logging.getLogger("playrax.ext.minecraft_java")

USER_AGENT = f"Playrax/{__playrax__} (+https://github.com/playraxlauncher/Playrax)"
_local = threading.local()


class Cancelled(Exception):
    pass


class DownloadError(Exception):
    pass


def session() -> requests.Session:
    """One pooled session per thread (thousands of small asset downloads)."""
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers["User-Agent"] = USER_AGENT
        adapter = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=16, max_retries=2)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        _local.session = s
    return s


#: For questions, as opposed to files: one for every thread, so that whichever
#: asks next finds a connection already open.
_asking = requests.Session()
_asking.headers["User-Agent"] = USER_AGENT
_asking.mount("https://", requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=16, max_retries=2))


def get_json(url: str, *, params: dict | None = None, timeout: float = 30, method: str = "GET",
             json_body: Any = None, headers: dict | None = None) -> Any:
    try:
        r = _asking.request(method, url, params=params, json=json_body, timeout=timeout, headers=headers)
        r.raise_for_status()
        return r.json()
    except (requests.RequestException, ValueError) as exc:
        raise DownloadError(f"{url}: {exc}") from exc


def get_text(url: str, *, timeout: float = 30) -> str:
    try:
        r = session().get(url, timeout=timeout)
        r.raise_for_status()
        return r.text
    except requests.RequestException as exc:
        raise DownloadError(f"{url}: {exc}") from exc


# ── lists to choose from ─────────────────────────────────────────────────────
#: Where the ones that were fetched are kept. ``versions.py`` says where that is.
KEPT: Path | None = None
#: How long one is taken as it is, and how long a newer one is waited for when there is an older.
FRESH, PATIENCE = 1800.0, 4.0
_tired = -1000.0


def patiently(ask: Callable[[], Any], kept: Any = None) -> Any:
    """What ``ask()`` answers, or ``kept`` when that fails or takes its time.

    A name server that does not answer holds a request up for as long as it
    likes, whatever limit the request itself was given. A list from yesterday
    is on the screen at once and nearly always the same. The question goes on
    by itself, so what comes of it is there the next time.
    """
    answers: queue.Queue = queue.Queue(1)

    def work() -> None:
        try:
            answers.put((ask(), None))
        except Exception as exc:                 # noqa: BLE001 – handed to whoever is waiting
            answers.put((None, exc))
    global _tired
    if kept is None:
        return ask()
    threading.Thread(target=work, name="mc-list", daemon=True).start()
    try:
        # Whoever was slow a moment ago is not waited for again: a loader needs three lists, one after the other.
        found, trouble = answers.get(timeout=PATIENCE if time.monotonic() - _tired > 60 else PATIENCE / 10)
    except queue.Empty:
        _tired = time.monotonic()
        log.info("a list took too long, the last one is used")
        return kept
    if trouble is not None:
        log.warning("using the list from before: %s", trouble)
        return kept
    return found


def get_list(url: str, *, headers: dict | None = None, text: bool = False) -> Any:
    """:func:`get_json` or :func:`get_text` for something to choose from, kept for when the server cannot be asked."""
    file = KEPT / f"{hashlib.sha1(url.encode()).hexdigest()}.json" if KEPT is not None else None
    before = read_json(file, None) if file is not None else None
    kept = before.get("data") if isinstance(before, dict) else None
    if kept is not None and time.time() - float(before.get("at") or 0) < FRESH:
        return kept

    def ask() -> Any:
        found = get_text(url) if text else get_json(url, headers=headers)
        if file is not None and found:
            write_json(file, {"at": time.time(), "url": url, "data": found}, indent=None)
        return found
    return patiently(ask, kept)


def sha256_file(path: Path) -> str:
    return _hashed(path, hashlib.sha256())


def sha1_file(path: Path) -> str:
    return _hashed(path, hashlib.sha1())


def _hashed(path: Path, h) -> str:
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Job:
    url: str
    dest: Path
    sha1: str = ""
    size: int = 0
    executable: bool = False

    def satisfied(self, verify: bool = False) -> bool:
        """File already present (size check, or a full hash check with ``verify``)."""
        try:
            st = self.dest.stat()
        except OSError:
            return False
        if self.size and st.st_size != self.size:
            return False
        if st.st_size == 0 and self.size != 0:
            return False
        if verify and self.sha1:
            return sha1_file(self.dest) == self.sha1
        return True


def download(job: Job, cancel: threading.Event | None = None, retries: int = 3,
             on_bytes: Callable[[int], None] | None = None) -> None:
    """Fetch one file, verified. ``on_bytes(n)`` hears about every chunk as it lands."""
    if not job.url:
        raise DownloadError(f"no download URL for {job.dest.name}")
    job.dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = job.dest.with_name(job.dest.name + f".{os.getpid()}.{threading.get_ident()}.part")
    last: Exception | None = None
    for attempt in range(retries):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        received = 0
        try:
            h = hashlib.sha1()
            with session().get(job.url, stream=True, timeout=(15, 60)) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_content(1 << 16):
                        if cancel is not None and cancel.is_set():
                            raise Cancelled()
                        fh.write(chunk)
                        h.update(chunk)
                        received += len(chunk)
                        if on_bytes is not None:
                            on_bytes(len(chunk))
            if job.sha1 and h.hexdigest() != job.sha1.lower():
                raise DownloadError(f"checksum mismatch for {job.dest.name}")
            if job.executable:
                os.chmod(tmp, 0o755)
            os.replace(tmp, job.dest)
            return
        except Cancelled:
            tmp.unlink(missing_ok=True)
            raise
        except (requests.RequestException, OSError, DownloadError) as exc:
            last = exc
            tmp.unlink(missing_ok=True)
            if on_bytes is not None and received:
                on_bytes(-received)          # the retry starts again from nothing
            answer = getattr(exc, "response", None)
            if answer is not None and answer.status_code in (401, 403, 404, 410):
                break                        # not there, and asking again will not put it there
            if attempt + 1 < retries:
                wait = 0.8 * (attempt + 1)
                if cancel is None:
                    time.sleep(wait)
                elif cancel.wait(wait):
                    raise Cancelled() from None
    raise DownloadError(f"{job.url}: {last}")


class Progress:
    """Throttled progress shared by worker threads: a stage, files and bytes.

    The callback is handed a snapshot ``(text, done, total, bytes_done,
    bytes_total)``; ``total``/``bytes_total`` of 0 mean "not known".
    """

    def __init__(self, callback: Callable[[tuple], None] | None = None,
                 cancel: threading.Event | None = None):
        self._cb = callback
        self.cancel = cancel or threading.Event()
        self._lock = threading.Lock()
        self._last = 0.0
        self.text = ""
        self.done = 0
        self.total = 0
        self.bytes_done = 0
        self.bytes_total = 0

    def set_callback(self, callback: Callable[[tuple], None] | None) -> None:
        self._cb = callback

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def stage(self, text: str, total: int = 0, bytes_total: int = 0) -> None:
        self.check()
        with self._lock:
            self.text, self.done, self.total = text, 0, total
            self.bytes_done, self.bytes_total = 0, bytes_total
        self._emit(force=True)

    def step(self, n: int = 1) -> None:
        with self._lock:
            self.done += n
        self._emit(force=self.done >= self.total > 0)

    def add_bytes(self, n: int) -> None:
        with self._lock:
            self.bytes_done = max(0, self.bytes_done + n)
        self._emit()

    def set_text(self, text: str) -> None:
        with self._lock:
            self.text = text
        self._emit(force=True)

    def snapshot(self) -> tuple:
        with self._lock:
            return self.text, self.done, self.total, self.bytes_done, self.bytes_total

    def _emit(self, force: bool = False) -> None:
        if self._cb is None:
            return
        now = time.monotonic()
        if not force and now - self._last < 0.08:
            return
        self._last = now
        try:
            self._cb(self.snapshot())
        except Exception:
            pass


def describe(snapshot: tuple) -> str:
    """``Libraries 12 / 40 · 3.4 MB / 10.2 MB`` – exact numbers for a snapshot."""
    text, done, total, bdone, btotal = snapshot
    parts = [text] if text else []
    if total > 1 or (total == 1 and btotal == 0):
        parts.append(f"{done} / {total}")
    if btotal > 0:
        parts.append(f"{format_bytes(bdone)} / {format_bytes(btotal)}")
    elif bdone > 0:
        parts.append(format_bytes(bdone))
    return "  ·  ".join(parts)


def format_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def fetch(job: Job, progress: Progress, text: str, *, verify: bool = False) -> None:
    """One file with exact progress, unless it is already there."""
    if job.satisfied(verify):
        return
    progress.stage(text, 1, job.size)
    download(job, progress.cancel, 3, progress.add_bytes)
    progress.step()


def download_many(jobs: list[Job], progress: Progress, text: str, *, workers: int = 8,
                  verify: bool = False) -> None:
    """Download everything missing; raises :class:`DownloadError` listing failures."""
    seen: set[Path] = set()
    todo: list[Job] = []
    for job in jobs:
        if job.dest in seen:
            continue
        seen.add(job.dest)
        if not job.satisfied(verify):
            todo.append(job)
    if not todo:
        return
    sizes_known = all(job.size for job in todo)
    progress.stage(text, len(todo), sum(job.size for job in todo) if sizes_known else 0)
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(download, job, progress.cancel, 3, progress.add_bytes): job for job in todo}
        for fut in as_completed(futures):
            try:
                fut.result()
            except Cancelled:
                progress.cancel.set()
            except DownloadError as exc:
                failures.append(str(exc))
                log.warning("download failed: %s", exc)
            progress.step()
    progress.check()
    if failures:
        more = f" (+{len(failures) - 3} more)" if len(failures) > 3 else ""
        raise DownloadError(f"{len(failures)} file(s) failed to download: " + "; ".join(failures[:3]) + more)
