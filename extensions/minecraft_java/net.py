"""HTTP helpers: JSON requests and verified, parallel file downloads."""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests

log = logging.getLogger("playrax.ext.minecraft_java")

USER_AGENT = "Playrax/2.0 (github.com/SwightsNotFound/Playrax)"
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


def get_json(url: str, *, params: dict | None = None, timeout: float = 30, method: str = "GET",
             json_body: Any = None, headers: dict | None = None) -> Any:
    try:
        r = session().request(method, url, params=params, json=json_body, timeout=timeout, headers=headers)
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


def sha1_file(path: Path) -> str:
    h = hashlib.sha1()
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


def download(job: Job, cancel: threading.Event | None = None, retries: int = 3) -> None:
    if not job.url:
        raise DownloadError(f"no download URL for {job.dest.name}")
    job.dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = job.dest.with_name(job.dest.name + f".{os.getpid()}.{threading.get_ident()}.part")
    last: Exception | None = None
    for attempt in range(retries):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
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
            time.sleep(0.8 * (attempt + 1))
    raise DownloadError(f"{job.url}: {last}")


class Progress:
    """Throttled ``callback(text, done, total)`` shared by worker threads."""

    def __init__(self, callback: Callable[[str, int, int], None] | None = None,
                 cancel: threading.Event | None = None):
        self._cb = callback
        self.cancel = cancel or threading.Event()
        self._lock = threading.Lock()
        self._last = 0.0
        self.text = ""
        self.done = 0
        self.total = 0

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def stage(self, text: str, total: int = 0) -> None:
        self.check()
        with self._lock:
            self.text, self.done, self.total = text, 0, total
        self._emit(force=True)

    def step(self, n: int = 1) -> None:
        with self._lock:
            self.done += n
        self._emit()

    def _emit(self, force: bool = False) -> None:
        if self._cb is None:
            return
        now = time.monotonic()
        if not force and now - self._last < 0.1 and self.done < self.total:
            return
        self._last = now
        try:
            self._cb(self.text, self.done, self.total)
        except Exception:
            pass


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
    progress.stage(text, len(todo))
    failures: list[str] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futures = {pool.submit(download, job, progress.cancel): job for job in todo}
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
