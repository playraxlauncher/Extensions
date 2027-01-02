"""The long things their code does, waited for on a job's thread."""

from __future__ import annotations

import threading
import time

from playrax.api import tr
from playrax.api.run import Cancelled, Progress, StepError

#: How long an install may say nothing before their list of installs is asked about it.
QUIET = 20


def which_build(service, game_id: str, progress: Progress) -> str:
    """Their question for a release with a build for Linux and one for Windows: ``linux`` or ``windows``."""
    answered, said = threading.Event(), []
    listed = service.catalogue.get(game_id)

    def ask() -> None:
        linux, windows = tr("recomp_build_linux"), tr("recomp_build_windows")
        try:
            said.append(service.api.ui.ask_choice(tr("recomp_which_build", name=listed.name if listed else game_id),
                                                  tr("recomp_which_build_note"), [linux, windows]))
            said.append(windows)
        finally:
            answered.set()

    service.on_gui(ask)
    while not answered.wait(0.2):
        progress.check()
        service.touch()
    if not said or said[0] is None:
        raise Cancelled()
    return "windows" if said[0] == said[-1] else "linux"


def install(service, game_id: str, progress: Progress, *, folder: str | None = None, tag: str | None = None,
            system: str | None = None) -> None:
    """Get a game, or another version of it. Their call answers at once and the download says how it stands."""
    asked = {"id": game_id, "dir": folder, "tag": tag, "system": system}
    with service.hearing(game_id, progress) as (engine, news):
        service.call("install", asked)
        quiet = time.monotonic()
        while True:
            try:
                # Before anything is reported: a report waits while paused, and their download would go on behind it.
                if progress.paused:
                    _pause(service, news, game_id, progress)
                    progress.check()                       # stopped while paused: not started again
                    service.call("install", asked)         # goes on from what it has
                    quiet = time.monotonic()
                progress.check()
                while news and not progress.paused:
                    name, event = news.pop(0)
                    if name != "install":
                        continue
                    quiet = time.monotonic()
                    phase = str(event.get("phase") or "")
                    if phase == "done":
                        return
                    if phase == "error" and str(event.get("msg") or "").startswith("PICK_BUILD|"):
                        release = str(event["msg"]).split("|")[1]          # the files it named are that release's
                        asked.update(tag=release or asked["tag"], system=which_build(service, game_id, progress))
                        news.clear()                           # before asking again: the answer may come at once
                        service.call("install", asked)
                        break
                    if phase == "error":
                        raise StepError(str(event.get("msg") or tr("recomp_install_failed")))
                    if phase == "cancelled":
                        raise Cancelled()
                    done, total = int(event.get("done") or 0), int(event.get("total") or 0)
                    progress.stage("disk" if phase in ("verify", "unpack") else "download")
                    progress.text(tr({"verify": "recomp_checking", "unpack": "recomp_unpacking"}.get(phase, "recomp_downloading")), done, total)
            except Cancelled:
                # "cancel" throws away what has come down. Playrax closing is not that: it goes on next time.
                service.call("pause" if progress.leaving else "cancel", {"id": game_id})
                raise
            if not engine.alive():
                raise StepError(tr("recomp_engine_stopped"))
            if time.monotonic() - quiet > QUIET:
                jobs = service.call("install_jobs") or []
                if not any(str(j.get("id")) == game_id for j in jobs):
                    if service.records.there(game_id):
                        return
                    raise StepError(tr("recomp_install_failed"))
                quiet = time.monotonic()
            service.touch()
            time.sleep(0.2)


def newer_proton(service, progress: Progress) -> str:
    """The current GE-Proton, put where their launcher and Steam both find it. Its name."""
    phases = {"verify": "recomp_checking", "unpack": "recomp_unpacking"}

    def hears(name: str, event: dict, progress: Progress) -> None:
        if name == "ge_progress":
            phase = str(event.get("phase") or "")
            progress.stage("disk" if phase in phases else "download")
            progress.text(tr(phases.get(phase, "recomp_downloading")), int(event.get("done") or 0), int(event.get("total") or 0))
    return str(service.follow("ge_proton_install", {"id": "ge-proton"}, progress, hears=hears, cancel=""))


def _pause(service, news: list, game_id: str, progress: Progress) -> None:
    """Have their download stop where it is, and wait here until it is to go on."""
    service.call("pause", {"id": game_id})
    until = time.monotonic() + 10
    while time.monotonic() < until:                        # it has to have stopped before it can be started again
        if not any(str(j.get("id")) == game_id and j.get("phase") not in ("paused", "cancelled") for j in service.call("install_jobs") or []):
            break
        time.sleep(0.2)
    progress.wait()
    news.clear()                                           # what it said while stopping is not how it goes now
