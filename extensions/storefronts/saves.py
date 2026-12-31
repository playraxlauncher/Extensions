"""Saves in the cloud of a store.

What the stores' tools do with them by themselves is not good enough to leave
somebody's saves to. One deletes what is on the disk before it has fetched
anything, one deletes whatever the cloud does not have, neither says so when
a download has failed, and both go by dates alone. So none of them ever gets
to see the folder a game saves in:

* what is in the cloud is fetched into an empty folder of its own;
* the two are compared by what is in them, and with how they were when they
  were last the same, so that it is known which of them has changed;
* when both have, somebody is asked, and nothing happens before that;
* whatever is about to be replaced is put into an archive first, on either
  side, and can be had back;
* what was sent is fetched back and compared before it counts as sent.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path

from playrax.api import on_gui, tr
from playrax.api.run import StepError

log = logging.getLogger(__name__)

#: As many archives are kept of each game.
KEEP = 12
#: More than this is no save, and somebody has pointed at the wrong folder.
MOST_FILES, MOST_BYTES = 6000, 2 << 30
#: A game's files are looked at this long after it has ended, in seconds: some go on writing for a moment.
SETTLES = 3.0
#: Two looks within this time of each other are one, in seconds.
JUST_NOW = 90.0


@dataclass
class Place:
    """One folder a game saves in. ``name`` is what the store calls it. Only what ``only`` lets through belongs to it, and nothing that ``never`` does."""

    folder: Path
    name: str = "saves"
    only: list[str] = field(default_factory=list)
    never: list[str] = field(default_factory=list)

    def takes(self, relative: str) -> bool:
        return not (self.only and not _fits(relative, self.only) or self.never and _fits(relative, self.never))


def _fits(name: str, patterns: list[str]) -> bool:
    """As Epic means it: the beginning of a path, the end of one, or with stars in it."""
    return any(p.endswith("/") and name.startswith(p) or name.endswith(p) or fnmatch(name, p) for p in patterns if p)


@dataclass
class Copy:
    """What is in a folder: every file with what it holds, by its path."""

    files: dict[str, str] = field(default_factory=dict)
    size: int = 0
    when: float = 0.0                                    # the newest of them

    @property
    def mark(self) -> str:
        """The same for two that hold the same, and nothing for an empty one. Capitals do not count: to Windows, and to a game for it, they are one name."""
        return hashlib.sha256("\n".join(sorted(f"{k.casefold()}\0{v}" for k, v in self.files.items())).encode()).hexdigest() if self.files else ""


class TooMuch(StepError):
    pass


def look(folder: Path, place: Place | None = None) -> Copy:
    out = Copy()
    for path in sorted(folder.rglob("*")) if folder.is_dir() else ():
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(folder).as_posix()
        if place is not None and not place.takes(relative):
            continue
        about = path.stat()
        out.size += about.st_size
        out.when = max(out.when, about.st_mtime)
        if len(out.files) >= MOST_FILES or out.size > MOST_BYTES:
            raise TooMuch(tr("saves_too_much", path=str(folder)))
        with path.open("rb") as file:
            out.files[relative] = hashlib.file_digest(file, "sha256").hexdigest()
    return out


def decide(here: str, there: str, last: str | None) -> str:
    """``same``, ``pull`` what is in the cloud, ``push`` what is here, or ``ask``: from the marks of both, and the one they had when they were last the same."""
    if here == there:
        return "same"
    if not there:
        # There was one the last time. That it is gone may as well be an answer that did not come, and what is there may be newer.
        return "ask" if last and here else "push"
    if not here:
        return "pull"                                    # also a prefix that was made anew: an empty folder is never what somebody wants to keep
    if last and there == last:
        return "push"
    if last and here == last:
        return "pull"
    return "ask"


# ── where Windows' folders are ───────────────────────────────────────────────
def windows_folders(prefix: Path) -> dict[str, Path]:
    """The folders of whoever a prefix is for."""
    users = prefix / "drive_c" / "users"
    user = users / "steamuser"
    if not user.is_dir() and users.is_dir():
        user = next((p for p in sorted(users.iterdir()) if p.is_dir() and p.name.lower() != "public"), user)
    documents = next((user / n for n in ("Documents", "My Documents") if (user / n).exists()), user / "Documents")
    return {"user": user, "local": user / "AppData/Local", "low": user / "AppData/LocalLow", "roaming": user / "AppData/Roaming", "documents": documents, "saved": user / "Saved Games"}


def inside(root: Path, relative: str) -> Path:
    """``relative`` from ``root``, in the capitals it has on the disk as far as it is there."""
    here = root
    for part in re.split(r"[\\/]+", relative.strip()):
        if part in ("", "."):
            continue
        if part == "..":
            here = here.parent
            continue
        exact = here / part
        if not exact.exists() and here.is_dir():
            exact = next((p for p in here.iterdir() if p.name.lower() == part.lower()), exact)
        here = exact
    return here


# ── the one that does it ─────────────────────────────────────────────────────
class Saves:
    """Of one store. The store says where a game's saves are and how they are fetched and sent: ``save_places``, ``save_pull`` and ``save_push``."""

    def __init__(self, store):
        self.store = store
        self.kept = store.api.storage.store("saves.json")        # {game: {place: {"mark", "when"}}}
        self._locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        #: What is to be said about a game: ``{game: (kind, words)}``, kind being "busy", "good", "asks" or "wrong".
        self.states: dict[str, tuple[str, str]] = {}
        self.heard: list[Callable[[str], None]] = []

    # ── whether ──
    def wanted(self, key: str) -> bool:
        return bool(self.store.has_saves and self.store.config.get("cloud_saves", True) and self.store.launch_entry(key).get("cloud_saves") is not False and (self.store.account or not self.store.needs_account))

    def places(self, key: str) -> list[Place]:
        """Not on the interface's thread: a store may have to ask for it."""
        game, record = self.store.game(key), self.store.record(key)
        return self.store.save_places(game, record) if game is not None and record is not None else []

    def _of(self, key: str) -> threading.Lock:
        with self._lock:
            return self._locks.setdefault(key, threading.Lock())

    def say(self, key: str, kind: str, words: str) -> None:
        self.states[key] = (kind, words)
        for call in list(self.heard):
            on_gui(self._tell, call, key)

    def _tell(self, call, key: str) -> None:
        try:
            call(key)
        except RuntimeError:                             # its window is gone
            if call in self.heard:
                self.heard.remove(call)

    # ── bringing both together ──
    def sync(self, key: str, ask: Callable[[Copy, Copy], str] | None = None, *, force: str = "", stop: threading.Event | None = None) -> str:
        """On a worker. What was done: ``none`` for a game without any, ``same``, ``pull``, ``push`` or ``ask`` when somebody has to say.

        ``ask(here, there)`` answers with ``here``, ``there`` or nothing.
        ``force`` is one of the first two, from somebody who has said already.
        """
        with self._of(key):
            some = self.places(key)
            if not some:
                return "none"
            done = "same"
            self.say(key, "busy", tr("saves_busy"))
            try:
                for place in some:
                    if stop is not None and stop.is_set():
                        break
                    one = self._sync_one(key, place, ask, force)
                    done = one if one != "same" and done != "ask" else done
            except BaseException as exc:
                self.say(key, "wrong", str(exc) or type(exc).__name__)
                raise
            self.say(key, "asks" if done == "ask" else "good", tr("saves_both") if done == "ask" else "")
            return done

    def _sync_one(self, key: str, place: Place, ask, force: str) -> str:
        game = self.store.game(key)
        with tempfile.TemporaryDirectory(prefix="playrax-saves-") as made:
            cloud, mine = Path(made, "cloud"), Path(made, "here")
            cloud.mkdir()
            self.store.save_pull(game, place, cloud)
            here, there = look(place.folder, place), look(cloud, place)
            if here.files and not there.files:           # so that nothing is sent over a save that only did not come
                cloud = Path(made, "once more")
                cloud.mkdir()
                self.store.save_pull(game, place, cloud)
                there = look(cloud, place)
            last = ((self.kept.peek().get(key) or {}).get(place.name) or {}).get("mark")
            what = decide(here.mark, there.mark, last)
            if what != "same" and force:
                what = {"here": "push", "there": "pull"}[force]
            if what == "ask":
                answer = ask(here, there) if ask is not None else ""
                if answer not in ("here", "there"):
                    return "ask"
                what = {"here": "push", "there": "pull"}[answer]
            if what == "push" and not here.files or what == "pull" and not there.files:
                return "same"                            # nothing is ever replaced with nothing
            if what == "pull":
                self.archive(key, place, place.folder, here, "here")
                self._put(place, here, cloud, there)
            elif what == "push":
                self.archive(key, place, cloud, there, "cloud")
                self.archive(key, place, place.folder, here, "here")
                _copy(place.folder, mine, here)          # as it is now, whatever still writes in there
                if look(mine).mark != here.mark:
                    raise StepError(tr("saves_moving"))
                self.store.save_push(game, place, mine)
                back = Path(made, "back")
                back.mkdir()
                self.store.save_pull(game, place, back)
                if look(back, place).mark != here.mark:
                    raise StepError(tr("saves_not_there"))
            self._remember(key, place, (there if what == "pull" else here).mark)
            return what

    def _remember(self, key: str, place: Place, mark: str) -> None:
        with self.kept.edit() as data:
            data.setdefault(key, {})[place.name] = {"mark": mark, "when": time.time()}

    @staticmethod
    def _put(place: Place, here: Copy, source: Path, there: Copy) -> None:
        """What is in the cloud in place of what is here. New files come first and whole, and only then do old ones go."""
        place.folder.mkdir(parents=True, exist_ok=True)
        stay = set()
        for relative in there.files:
            target = inside(place.folder, relative)
            stay.add(target)
            if target.is_file() and here.files.get(target.relative_to(place.folder).as_posix()) == there.files[relative]:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            fresh = target.with_name(f".{target.name}.playrax")
            shutil.copy2(source / relative, fresh)
            os.replace(fresh, target)
        for relative in here.files:
            if place.folder / relative not in stay:      # by where it is, and not by its name: that may have other capitals in the cloud
                (place.folder / relative).unlink(missing_ok=True)

    # ── the archives ──
    def shelf(self, key: str) -> Path:
        return self.store.api.storage.path("saves", re.sub(r"[^\w.-]", "_", key), "x").parent

    def archive(self, key: str, place: Place, folder: Path, copy: Copy, whose: str) -> Path | None:
        """Put what is in a folder by. Not twice the same one after another."""
        if not copy.files:
            return None
        shelf, mark = self.shelf(key), f"{whose}-{copy.mark[:10]}"
        shelf.mkdir(parents=True, exist_ok=True)
        # A place's name may be anything a store likes. In the file's name it is only told apart.
        name = re.sub(r"[^\w-]", "", place.name)[:30] or "saves"
        found = next(iter(shelf.glob(f"*_{name}_{mark}.zip")), None)
        if found is not None:
            os.utime(found)
            return found
        path = shelf / f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(copy.when or None))}_{name}_{mark}.zip"
        fresh = path.with_suffix(".new")
        with zipfile.ZipFile(fresh, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as out:
            for relative in copy.files:
                out.write(folder / relative, relative)
        os.replace(fresh, path)
        for old in sorted(shelf.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP:]:
            old.unlink(missing_ok=True)
        return path

    def put_by(self, key: str) -> None:
        """A copy of what is here, before something happens to the folder. On a worker."""
        try:
            for place in self.places(key):
                self.archive(key, place, place.folder, look(place.folder, place), "here")
        except (StepError, OSError) as exc:
            log.warning("the saves of %s could not be put by: %s", key, exc)

    def archives(self, key: str) -> list[tuple[Path, float, str, int]]:
        """``(file, when the save was from, "here" or "cloud", its size)``, the newest first."""
        out = []
        for path in self.shelf(key).glob("*.zip"):
            parts = path.stem.split("_")
            try:
                out.append((path, time.mktime(time.strptime(parts[0], "%Y%m%d-%H%M%S")), parts[-1].split("-")[0], path.stat().st_size))
            except (ValueError, OSError, IndexError):
                continue
        return sorted(out, key=lambda a: -a[1])

    def restore(self, key: str, path: Path) -> None:
        """Have one of them back, on a worker. What is there now is put by first, and the next time both are brought together this is what goes into the cloud."""
        name = path.stem.split("_")[1]
        with self._of(key):
            place = next((p for p in self.places(key) if (re.sub(r"[^\w-]", "", p.name)[:30] or "saves") == name), None)
            if place is None:
                raise StepError(tr("saves_no_place"))
            with tempfile.TemporaryDirectory(prefix="playrax-saves-") as made, zipfile.ZipFile(path) as box:
                if any(n.startswith(("/", "\\")) or ".." in Path(n).parts for n in box.namelist()):
                    raise StepError(tr("saves_no_place"))
                box.extractall(made)
                here, there = look(place.folder, place), look(Path(made))
                self.archive(key, place, place.folder, here, "here")
                self._put(place, here, Path(made), there)

    # ── when a game begins and ends ──
    def fresh(self, key: str) -> bool:
        """Whether both were brought together only a moment ago."""
        some = (self.kept.peek().get(key) or {}).values()
        return bool(some) and all(time.time() - float(p.get("when") or 0) < JUST_NOW for p in some)

    def before(self, key: str, text: Callable[[str], None], stop: threading.Event | None = None) -> None:
        """A game is about to start, on a worker. Nothing that goes wrong with this keeps anybody from playing."""
        if not self.wanted(key) or self.fresh(key):
            return
        try:
            text(tr("saves_before"))
            self.sync(key, self.ask, stop=stop)
        except Exception as exc:                         # noqa: BLE001
            log.warning("the saves of %s: %s", key, exc)
            self.store.api.ui.toast(tr("saves_not_before", name=self.store._title(key)), "error")

    def ask(self, here: Copy, there: Copy) -> str:
        """Put the question to somebody, from a worker, and wait for what they say."""
        answer, said = threading.Event(), [""]

        def show() -> None:
            try:
                from .dialogs import WhichSave
                dialog = WhichSave(self.store, here, there, self.store.api.window)
                dialog.exec()
                said[0] = dialog.chosen
                dialog.deleteLater()
            finally:
                answer.set()
        on_gui(show)
        answer.wait()
        return said[0]

    def after(self, key: str, *, wait: float = SETTLES) -> None:
        """A game is over, on a worker."""
        if not self.wanted(key):
            return
        title = self.store._title(key)
        time.sleep(wait)
        try:
            done = self.sync(key)
        except Exception as exc:                         # noqa: BLE001
            log.warning("the saves of %s: %s", key, exc)
            self.store.api.ui.notify(tr("saves_failed", name=title), tr("saves_failed_text", why=str(exc) or type(exc).__name__), key=f"saves.{key}", action=(tr("saves_again"), lambda: self.now(key)))
            return
        if done == "ask":
            self.store.api.ui.notify(tr("saves_ask_title", name=title), tr("saves_both"), key=f"saves.{key}", action=(tr("saves_choose"), lambda: self.now(key)))
        else:
            self.store.api.ui.withdraw(f"saves.{key}")

    def now(self, key: str, force: str = "", done: Callable[[str], None] | None = None) -> None:
        """Because somebody has pressed a button for it. From the interface."""
        def good(what: str) -> None:
            if what != "ask":
                self.store.api.ui.withdraw(f"saves.{key}")
                self.store.api.ui.toast(tr(f"saves_done_{what}"), "success" if what != "none" else "info")
            if done is not None:
                done(what)

        def bad(exc: Exception) -> None:
            self.store.api.ui.toast(str(exc) or type(exc).__name__, "error")
            if done is not None:
                done("")
        self.store.api.jobs.run_async(lambda: self.sync(key, self.ask, force=force), on_done=good, on_error=bad)

    def catch_up(self) -> None:
        """On a worker, a moment after Playrax has started: what was played last and never sent, because it was closed or there was no connection."""
        for key, some in list(self.kept.peek().items()):
            if not self.wanted(key) or self.store.record(key) is None or self.store.api.process.busy(self.store.api.games.find(key)):
                continue
            try:
                if any(p.name in some and look(p.folder, p).mark not in ("", some[p.name].get("mark")) for p in self.places(key)):
                    self.after(key, wait=0)
            except Exception as exc:                     # noqa: BLE001
                log.info("the saves of %s were not looked at: %s", key, exc)


def _copy(source: Path, target: Path, some: Copy) -> None:
    for relative in some.files:
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / relative, path)


__all__ = ["Copy", "Place", "Saves", "TooMuch", "decide", "inside", "look", "windows_folders"]
