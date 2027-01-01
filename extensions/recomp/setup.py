"""What there is to set up and to choose for one game, as their code says it, and what is done about it.

One list of :class:`Row` is made from their answer and drawn twice: in the
window (``pages``) and in console mode (``console``). Nothing here decides
what a game needs; it is all in the answer to ``game_setup``.
"""

from __future__ import annotations

import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from playrax.api import tr
from playrax.api.run import Cancelled, Progress, StepError, format_size

from .catalogue import PART

#: The parts of a setup step, as their code names them, in order.
STEPS = ("queued", "read", "verify", "extras", "setup")


@dataclass
class File:
    """A file or folder of the player's that a game asks for."""

    id: str                       # its input, "" for the game copy itself
    label: str
    path: str = ""
    help: str = ""
    optional: bool = False
    file: bool = True
    folder: bool = False
    extensions: tuple = ()
    included: bool = False        # the player's own copy already holds it
    found: bool = False           # found in their folders, not picked

    def filters(self) -> str:
        if not self.extensions:
            return ""
        return f"{self.label} ({' '.join('*.' + e for e in self.extensions)});;{tr('recomp_all_files')} (*)"


@dataclass
class Choice:
    """One of a game's own settings."""

    id: str
    label: str
    help: str = ""
    choices: tuple = ()
    current: int = 0
    group: str = ""
    advanced: bool = False
    applies: bool = True
    own: str = ""                 # a value the game holds that is none of the choices
    slider: tuple = ()            # (min, max, step, value)
    bindings: tuple = ()          # ((action key, label, keys, takes a controller), …)
    most: int = 0


@dataclass
class Setup:
    """Their answer to ``game_setup``, as Playrax reads it."""

    ready: bool = True
    reason: str = ""
    detail: str = ""
    changed: bool = False
    files: list = field(default_factory=list)
    options: list = field(default_factory=list)    # (id, label, help, on) of its setup step
    choices: list = field(default_factory=list)
    actions: list = field(default_factory=list)    # (id, label, help, kind)
    label: str = ""                                # what its setup step does, in its developer's words
    kept: bool = False
    spare: int = 0                                 # bytes Free Up Space would give back
    problem: str = ""
    system_old: tuple = ()

    @property
    def missing(self) -> list:
        return [f for f in self.files if not (f.path or f.optional or f.included or (self.kept and not f.id))]

    @property
    def can_run(self) -> bool:
        return not self.missing and not self.problem

    @property
    def wants_files(self) -> bool:
        return any(not (f.optional or f.included) for f in self.files)


def read(said: dict | None) -> Setup:
    """A :class:`Setup` from their answer. ``None`` is theirs for a game that has nothing to set up."""
    if not said:
        return Setup()
    status = said.get("status") or {}
    out = Setup(ready=bool(status.get("ready", True)), reason=str(status.get("reason") or ""), detail=str(status.get("detail") or ""),
                changed=bool(status.get("changed")), label=str(said.get("prepare_label") or ""), kept=bool(said.get("kept")),
                problem=str(said.get("inputs_error") or ""), spare=int((said.get("spare") or {}).get("size") or 0))
    found = said.get("found") or {}
    if said.get("needs"):
        kind = str(said.get("kind") or "iso")
        out.files.append(File("", str(said["needs"]), str(said.get("copy") or ""), file=kind != "folder", folder=kind != "iso",
                              extensions=tuple(said.get("copy_extensions") or ())))
    for row in said.get("inputs") or []:
        if row.get("runtime") or row.get("active") is False:
            continue
        path = str(row.get("path") or "")
        out.files.append(File(str(row["id"]), str(row.get("label") or row["id"]), path or str(found.get(row["id"]) or ""), str(row.get("help") or ""),
                              optional=bool(row.get("optional")), file=bool(row.get("file")), folder=bool(row.get("folder")),
                              extensions=tuple(row.get("extensions") or ()), included=bool(row.get("included")),
                              found=not path and row["id"] in found))
    for option in said.get("prepare_options") or []:
        if option.get("id"):
            out.options.append((str(option["id"]), str(option.get("label") or option["id"]), str(option.get("help") or ""), bool(option.get("on", option.get("value")))))
    for s in said.get("settings") or []:
        slider = s.get("slider") or {}
        bound = s.get("bindings") or {}
        out.choices.append(Choice(
            str(s["id"]), str(s.get("label") or s["id"]), str(s.get("help") or ""), tuple(str(c) for c in s.get("choices") or ()),
            int(s.get("current") or 0), str(s.get("group") or ""), bool(s.get("advanced")), bool(s.get("applies", True)), str(s.get("own") or ""),
            slider=(float(slider["min"]), float(slider["max"]), float(slider.get("step") or 1), str(slider.get("value") or "")) if slider else (),
            bindings=tuple((str(a.get("key")), str(a.get("label")), tuple(a.get("keys") or ()), bool(a.get("pad"))) for a in bound.get("actions") or ()),
            most=int(bound.get("max") or 0)))
    out.actions = [(str(a["id"]), str(a.get("label") or a["id"]), str(a.get("help") or ""), str(a.get("kind") or "open")) for a in said.get("actions") or []]
    out.system_old = tuple(str(t.get("need") or t.get("what") or t) if isinstance(t, dict) else str(t) for t in said.get("system_old") or ())
    return out


def pick_file(service, game_id: str, row: File, path: str) -> None:
    """Give a game one of the player's files (``""`` takes it away). Their code checks it.

    Each one is kept as soon as it is picked. Their window holds picks back in a
    "setup session" instead, and every ``setup_begin`` starts that anew: a page
    that asks again after a pick lost the one before it.
    """
    if row.id:
        service.call("setup_input_set", {"id": game_id, "input": row.id, "path": path or None})
    elif path:
        service.call("set_game_copy", {"id": game_id, "path": path})


def why_not(said: Setup) -> str:
    """One line on why a game is not ready to play."""
    if said.ready:
        return ""
    if said.reason in ("copy", "files") and not said.can_run:
        return tr("recomp_needs_files")
    if said.reason == "rebuild":
        return tr("recomp_needs_rebuild")
    return said.detail or tr("recomp_needs_setup")


def step_words(step: str) -> str:
    return tr({"queued": "recomp_step_queued", "read": "recomp_step_read", "verify": "recomp_step_verify",
               "extras": "recomp_step_extras"}.get(step, "recomp_step_setup"))


def run(service, game_id: str, progress: Progress, said: Setup | None = None) -> None:
    """Set the game up, as their Easy Setup's button does. For a job's thread.

    Their run goes on by itself after the call has answered, and says how it
    stands as it goes; this waits for it to say it is done, or why not.
    """
    said = said or read(service.call("game_setup", {"id": game_id}))
    copy = next((f.path for f in said.files if not f.id), "")
    named = any(f.id for f in said.files) or not copy
    # Picks that were only found in the player's folders are theirs to keep now.
    for row in said.files:
        if row.found and row.path:
            pick_file(service, game_id, row, row.path)
    with service.hearing(game_id, progress) as (engine, news):
        try:
            if named:
                service.call("setup_inputs_run", {"id": game_id, "copy": copy or None})
            else:
                service.call("setup_copy", {"id": game_id, "path": copy})
            # Their build runs on whatever Playrax's job does: a pause has to stop it where it is. Only what
            # works in this game's folder, so that another game being played through the engine is left alone.
            folder = str(service.records.entry(game_id.split(PART)[0]).get("path") or "")
            with progress.holding(engine.process.pid, under=folder) if folder else nullcontext():
                _wait(service, engine, news, game_id, progress)
        finally:
            try:
                service.call("setup_end", {"id": game_id})
            except StepError:
                pass


def _wait(service, engine, news: list, game_id: str, progress: Progress) -> None:
    try:
        _follow_setup(service, engine, news, game_id, progress)
    except Cancelled:
        service.call("setup_cancel", {"id": game_id})
        raise


def _follow_setup(service, engine, news: list, game_id: str, progress: Progress) -> None:
    quiet = time.monotonic()
    while True:
        while news:
            name, event = news.pop(0)
            if name != "setup" or event.get("id") != game_id:
                continue
            quiet = time.monotonic()
            step = str(event.get("step") or "")
            if step == "done":
                return
            if step == "error":
                raise StepError(str(event.get("text") or tr("recomp_setup_failed")))
            total = int(event.get("total") or 0)
            done = int(event.get("done") or 0) if total else int(float(event.get("pct") or 0) * 100)
            progress.text(step_words(step), done, total or 100)
            if event.get("text"):
                progress.line(str(event["text"]))
        progress.check()
        if not engine.alive():
            raise StepError(tr("recomp_engine_stopped"))
        # A run that has ended says so. One that is over without a word, and gone from their
        # list of runs, has been too quiet to wait for.
        if time.monotonic() - quiet > 30:
            if game_id not in (service.call("setup_status") or {}):
                status = read(service.call("game_setup", {"id": game_id}))
                if status.ready:
                    return
                raise StepError(why_not(status))
            quiet = time.monotonic()
        service.touch()
        time.sleep(0.2)


def spare_words(said: Setup) -> str:
    return tr("recomp_free_up", size=format_size(said.spare)) if said.spare else ""


def file_name(path: str) -> str:
    return Path(path).name if path else ""
