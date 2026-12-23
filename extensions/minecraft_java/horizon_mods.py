"""Horizon's own mods, shaders and packs: the reviewed list of them, and the folders they go in.

Nothing made for Java runs in Horizon, so none of this has to do with
Modrinth. There is one list, kept and reviewed by the project, and a file on
it is installed only when it is exactly the one that was reviewed.

Most of the mods on it are *native*: Rust source that is compiled together
with the game, by Horizon's own launcher, again for every build. Its
documentation asks launchers that do not build the game not to offer those,
and so they are only listed for whoever asks to see them.

What goes where is Horizon's Content API, ``docs/api/content.md`` in its
repository.
"""

from __future__ import annotations

import hashlib
import logging
import re
import shutil
import threading
import time
import tomllib
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from playrax.api import read_json, write_json
from playrax.api.browser import Catalogue, Entry, Filter, Found, Item, Outcome, Page, Plan, Query, Release
from playrax.api.run import Cancelled, Progress

from . import content as C, horizon as H, net, signing
from .instances import Instance
from .ui_common import T

log = logging.getLogger("playrax.ext.minecraft_java")

INDEX = "https://horizon-rust.github.io/horizon-mods/index.json"
PAGE = "https://playhorizon.dev/mods"
#: The newest kind of list there is that this can read.
SCHEMA = 1
FRESH = 30 * 60
#: The largest a file may be, by the rules of the list.
LARGEST = 64 * 1024 * 1024
#: What was made for these runs on the newer one as well, by Horizon's own word.
ALSO_RUNS = {"26.4.1": ("26.4", "26.3")}
_ADDRESS = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/releases/download/[^/?#]+/[\w.+-]+$")
REGISTRY = "horizon-rust/horizon-mods"

#: Horizon's folders, as the instance editor's pages have them.
KINDS = {
    "mod": C.Kind("mod", "horizon-mods", "Mods", "mod", (".hmod",), False, True),
    "resourcepack": C.Kind("resourcepack", "resourcepacks", "Resource packs", "resource pack", (".zip",), False, True),
    "shader": C.Kind("shader", "shaderpacks", "Shader packs", "shader pack", (".hshader", ".zip"), False, True),
}
#: Which of the list's own kinds each of them shows.
LISTED = {"mod": ("mod",), "resourcepack": ("resourcepack",), "shader": ("shader", "shaderpack")}
NATIVE = "native-mod"
SWITCHES = "horizon-mods.txt"
MANIFESTS = ("horizon-mod.toml", "horizon-shaders.toml")


# ── the list ─────────────────────────────────────────────────────────────────
_lock = threading.Lock()
_held: tuple[float, dict] | None = None


def index() -> dict:
    """The whole list. Five megabytes, so it is kept; an old one is better than none."""
    global _held
    path = H.root() / "mods.json"
    with _lock:
        if _held is not None and time.time() - _held[0] < FRESH:
            return _held[1]
        when = path.stat().st_mtime if path.is_file() else 0.0
        found = read_json(path, None) if when else None
        if found is None or time.time() - when > FRESH:
            try:
                newer = net.get_json(INDEX)
                if not isinstance(newer, dict) or int(newer.get("schema") or 0) > SCHEMA:
                    raise net.DownloadError("Horizon's list of mods is in a form Playrax does not know yet. Look for "
                                            "an update of this extension.")
                path.parent.mkdir(parents=True, exist_ok=True)
                write_json(path, newer, indent=None)
                found, when = newer, time.time()
            except net.DownloadError:
                if found is None:
                    raise
                log.info("Horizon's list of mods stays as old as it is")
        _held = (time.time(), found)
        return found


def projects() -> dict[str, dict]:
    return {str(p.get("id")): p for p in index().get("projects") or [] if p.get("versions")}


def taken_down(project_id: str, sha256: str = "") -> str:
    """Why something is not to be installed any more, or nothing."""
    for gone in index().get("revoked") or []:
        if gone.get("id") == project_id and gone.get("sha256") in (None, "", sha256):
            return str(gone.get("reason") or "It was taken down.")
    return ""


def why_not(project: dict, version: dict, build: str) -> str:
    """Why a version will not run on a build, or nothing."""
    client = H.said(build).get("client") or {}
    loads, mc, kind = client.get("content") or {}, str(client.get("minecraft") or ""), project.get("kind")
    if kind == NATIVE:
        return "is compiled together with the game, which only Horizon's own launcher does"
    if gone := taken_down(str(project.get("id")), str((version.get("file") or {}).get("sha256"))):
        return f"was taken down: {gone}"
    game = str(version.get("game") or "")
    if kind != "resourcepack" and game != mc and game not in ALSO_RUNS.get(mc, ()):
        return f"is made for Minecraft {game}"
    knows = (loads.get("mod" if kind == "mod" else "shader") or {}).get("api") or []
    if kind in ("mod", "shader") and str(version.get("api")) not in knows:
        return f"needs another version of Horizon (API {version.get('api')})"
    wasm = version.get("wasm") or {}
    if wasm.get("legacy_transport") or set(wasm.get("denied_calls") or ()) - set(wasm.get("unused_denied_calls") or ()):
        return "was made for an older Horizon"
    return ""


def best(project: dict, build: str, wants: str = "") -> dict | None:
    """The newest version that runs on a build, and that a requirement is content with."""
    return next((v for v in project.get("versions") or [] if not why_not(project, v, build)
                 and meets(str(v.get("version") or ""), wants)), None)


# ── versions, the way Cargo writes what it wants ─────────────────────────────
def _numbers(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", re.split(r"[-+]", text.strip(), maxsplit=1)[0])[:3])


def meets(version: str, wants: str) -> bool:
    """Whether a version is one that ``^1``, ``~1.2``, ``>=1, <2``, ``=1.0.0`` or ``*`` asks for."""
    have = (_numbers(version) + (0, 0, 0))[:3]
    for part in (p.strip() for p in wants.split(",")):
        if not part or part == "*":
            continue
        sign = re.match(r"^(\^|~|>=|<=|>|<|=)?", part)[0]
        given = _numbers(part[len(sign):])
        if not given:
            continue
        full = (given + (0, 0, 0))[:3]
        if "*" in part or (sign == "=" and len(given) < 3):
            ok = have[:len(given)] == given
        elif sign == "~":
            ok = have >= full and have[:min(2, len(given))] == given[:2]
        elif sign in ("", "^"):
            # Up to the first number that is not nought, which is where Cargo lets nothing change.
            fixed = next((i for i, n in enumerate(given) if n), len(given) - 1) + 1
            ok = have >= full and have[:fixed] == given[:fixed]
        else:
            ok = {">=": have >= full, "<=": have <= full, ">": have > full, "<": have < full, "=": have == full}[sign]
        if not ok:
            return False
    return True


# ── a file, and whether it is the right one ──────────────────────────────────
def manifest(path: Path) -> dict:
    """What a mod or a Horizon shader says about itself, from its file or its folder. ``{}`` for anything else."""
    try:
        if path.is_dir():
            raw = next((path / name).read_bytes() for name in MANIFESTS if (path / name).is_file())
        else:
            with zipfile.ZipFile(path) as zf:
                raw = zf.read(next(name for name in MANIFESTS if name in zf.namelist()))
        return tomllib.loads(raw.decode("utf-8"))
    except (OSError, StopIteration, KeyError, zipfile.BadZipFile, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return {}


def check(project: dict, version: dict, path: Path) -> None:
    """Raise unless a file is the very one that was reviewed, by everything the list says about it."""
    name, listed = project.get("name") or project["id"], version["file"]
    raw = path.read_bytes()
    if len(raw) != int(listed.get("size") or -1) or hashlib.sha256(raw).hexdigest() != listed.get("sha256"):
        raise net.DownloadError(f"The download of {name} is not the file that was reviewed. It was not installed.")
    if project.get("key") and not signing.verify_minisign(str(project["key"]), raw, str(listed.get("signature") or "")):
        raise net.DownloadError(f"{name} is not signed by its author. It was not installed.")
    if project.get("kind") in ("mod", "shader"):
        said = manifest(path)
        if str(said.get("id")) != project["id"] or str(said.get("version")) != str(version.get("version")):
            raise net.DownloadError(f"{name} says it is something else than the list does. It was not installed.")
        if "native" in said:
            raise net.DownloadError(f"{name} has code in it that Playrax cannot build. It was not installed.")


def address(project: dict, version: dict) -> str:
    """Where a file is – which can only be the registry's own releases, or those of the project's repository."""
    url = str((version.get("file") or {}).get("url") or "")
    found = _ADDRESS.match(url)
    source = str(project.get("source") or "").removesuffix(".git").rstrip("/").lower()
    if found is None or not (found[1] == REGISTRY or source == f"https://github.com/{found[1]}".lower()):
        raise net.DownloadError(f"{project.get('name')} is to be fetched from somewhere it should not be.")
    if int(version["file"].get("size") or 0) > LARGEST:
        raise net.DownloadError(f"{project.get('name')} is larger than a mod may be.")
    return url


# ── what is in the folder ────────────────────────────────────────────────────
def _record(inst: Instance, kind: C.Kind) -> Path:
    return inst.game_dir / kind.folder / ".playrax.json"


def switches(inst: Instance) -> dict[str, bool]:
    """Which mods are on. One Horizon has no line for is off."""
    try:
        lines = (inst.game_dir / SWITCHES).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    return {m[1]: m[2] == "true" for m in (re.match(r"^\s*mod\.([a-z0-9_]+):(true|false)\s*$", x) for x in lines) if m}


def switch(inst: Instance, changes: dict[str, bool | None]) -> None:
    """Turn mods on or off, or – with ``None`` – forget them. The rest of the file is Horizon's, and stays."""
    path = inst.game_dir / SWITCHES
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        lines = []
    kept = [x for x in lines if (m := re.match(r"^\s*mod\.([a-z0-9_]+):", x)) is None or m[1] not in changes]
    kept += [f"mod.{name}:{'true' if on else 'false'}" for name, on in changes.items() if on is not None]
    fresh = path.with_name(path.name + ".new")
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh.write_text("".join(f"{x}\n" for x in kept), encoding="utf-8")
    fresh.replace(path)


@dataclass
class There:
    """One thing that is installed."""

    path: Path
    id: str = ""                         # "" for a pack nobody has written anything down about
    name: str = ""
    version: str = ""
    on: bool = True
    needs: dict[str, str] = field(default_factory=dict)


def needs_of(said: dict) -> dict[str, str]:
    """``{mod id: which versions}`` that one cannot do without, as a player of the game."""
    out = {}
    for name, wants in (said.get("dependencies") or {}).items() if isinstance(said.get("dependencies"), dict) else ():
        if isinstance(wants, dict):
            if wants.get("optional") or wants.get("side") == "server":
                continue
            wants = wants.get("version") or ""
        out[str(name)] = str(wants)
    return out


def there(inst: Instance, kind: C.Kind) -> list[There]:
    """Everything of a kind in the game folder, by name."""
    folder = inst.game_dir / kind.folder
    if not folder.is_dir():
        return []
    known, on = read_json(_record(inst, kind), {}) or {}, switches(inst) if kind.key == "mod" else {}
    out = []
    for path in folder.iterdir():
        if path.name.startswith(".") or not (path.is_dir() or path.name.lower().endswith(kind.exts)):
            continue
        said, wrote = manifest(path), known.get(path.name) or {}
        if path.is_dir() and kind.key == "mod" and not said:
            continue
        name = str(said.get("id") or wrote.get("id") or "")
        out.append(There(path, name, str(said.get("name") or wrote.get("name") or path.stem),
                         str(said.get("version") or wrote.get("version") or ""),
                         on.get(name, False) if kind.key == "mod" else True, needs_of(said)))
    return sorted(out, key=lambda t: t.name.lower())


def remove(inst: Instance, kind: C.Kind, path: Path) -> None:
    said = manifest(path)
    C.trash(path)
    known = read_json(_record(inst, kind), {}) or {}
    if known.pop(path.name, None) is not None:
        write_json(_record(inst, kind), known)
    if kind.key == "mod" and said.get("id"):
        switch(inst, {str(said["id"]): None})


def turn_off_what_was_taken_down(inst: Instance) -> list[str]:
    """Switch off mods the list has since warned about, as Horizon's own launcher does: ``["Name: why"]``."""
    out, changes = [], {}
    for item in there(inst, KINDS["mod"]):
        if item.on and item.path.is_file() and \
                (why := taken_down(item.id, net.sha256_file(item.path))):
            changes[item.id] = False
            out.append(f"{item.name}: {why}")
    if changes:
        switch(inst, changes)
    return out


# ── browsing ─────────────────────────────────────────────────────────────────
class HorizonCatalogue(Catalogue):
    """Horizon's list, for one instance and one kind of thing."""

    instant = True

    def __init__(self, inst: Instance, kind: C.Kind, workers: int = 4):
        super().__init__()
        self.inst, self.kind, self.workers = inst, kind, workers
        self.build = inst.loader[1]
        self.placeholder = {"mod": "cube", "shader": "bolt"}.get(kind.key, "image")
        self.prompt = T("mc_hz_search", "Search Horizon's {kind}…", kind=kind.title.lower())
        self._staging = H.root() / "queue"
        self._switch_on: list[There] = []

    def sorts(self) -> list[tuple[str, str]]:
        return [("downloads", T("mc_sort_downloads", "Downloads")), ("updated", T("mc_sort_updated", "Recently updated")),
                ("stars", T("mc_hz_stars", "Most stars")), ("name", T("mc_col_name", "Name"))]

    def filters(self) -> list[Filter]:
        out = [Filter("category", self._categories, first=[("", T("mc_all_categories", "All categories"))])]
        if self.kind.key == "mod":
            out.append(Filter("which", [("", T("mc_hz_runs", "Mods that run here")),
                                        (NATIVE, T("mc_hz_native", "Native mods (cannot be added here)"))]))
        return out

    def _shown(self, which: str) -> list[dict]:
        if which == NATIVE:
            return [p for p in projects().values() if p.get("kind") == NATIVE]
        return [p for p in projects().values() if p.get("kind") in LISTED[self.kind.key]
                and best(p, self.build) is not None]

    def _categories(self) -> list[tuple[str, str]]:
        names = {c for p in self._shown("") for c in p.get("categories") or ()}
        return [(c, c.replace("-", " ").capitalize()) for c in sorted(names)]

    @staticmethod
    def _entry(p: dict) -> Entry:
        words = [c.replace("-", " ").capitalize() for c in p.get("categories") or ()]
        return Entry(p["id"], p.get("name") or p["id"], p.get("summary") or "", ", ".join(p.get("authors") or ()),
                     p.get("icon") or "", int(p.get("downloads") or 0), int(p.get("stars") or 0), p.get("updated") or "",
                     tuple(words), f"{PAGE}/{p['id']}", p)

    def search(self, query: Query) -> Found:
        found = self._shown(query.filters.get("which") or "")
        if category := query.filters.get("category"):
            found = [p for p in found if category in (p.get("categories") or ())]
        words = query.text.lower().split()
        for word in words:
            found = [p for p in found if word in " ".join((str(p.get("name")), p["id"], str(p.get("summary")), *(
                p.get("tags") or ()), *(p.get("authors") or ()))).lower()]
        order = query.sort or "downloads"
        if order == "name":
            found.sort(key=lambda p: str(p.get("name")).lower())
        else:
            found.sort(key=lambda p: p.get(order) or ("" if order == "updated" else 0), reverse=True)
        if words:                                # what is called that, before what only mentions it
            found.sort(key=lambda p: " ".join(words) not in str(p.get("name")).lower())
        return Found([self._entry(p) for p in found[query.offset:query.offset + query.limit]], len(found))

    def open(self, entry: Entry, query: Query) -> Page:
        p = entry.data
        page = Page(p.get("description") or p.get("summary") or "", True, pictures=list(p.get("screenshots") or ()),
                    links=[(T("mc_link_source", "Source"), p["source"])] if p.get("source") else [])
        if p.get("kind") == NATIVE:
            page.warning = T("mc_hz_native_why", "This mod is compiled together with the game, again for every build. "
                             "Only Horizon's own launcher does that, so it cannot be added from here.")
            return page
        for v in p.get("versions") or []:
            why = why_not(p, v, self.build)
            page.releases.append(Release(str(v.get("version")), str(v.get("version")), why or f"Minecraft {v.get('game')}",
                                         v.get("published") or "", not why, v.get("changelog") or "", v))
        page.releases.sort(key=lambda r: not r.fits)
        if not p.get("key"):
            page.warning = T("mc_hz_unsigned", "Reviewed by the Horizon project, and not signed by its author.")
        return page

    def question(self, entry: Entry, release: Release) -> str:
        return "" if release.fits else T("mc_hz_mismatch", "This version {why}. It will not load.", why=release.note)

    # ── what is there ──
    def installed(self) -> dict[str, str]:
        return {t.id: t.version for t in there(self.inst, self.kind) if t.id}

    def remove(self, entry: Entry) -> None:
        for t in there(self.inst, self.kind):
            if t.id == entry.id:
                remove(self.inst, self.kind, t.path)

    # ── installing what is in the queue ──
    def _file(self, version: dict) -> Path:
        return self._staging / f"{version['file']['sha256']}-{Path(str(version['file']['name'])).name}"

    def _get(self, project: dict, version: dict, cancel: threading.Event) -> None:
        path = self._file(version)
        if path.is_file():
            return
        net.download(net.Job(address(project, version), path, size=int(version["file"]["size"])), cancel)
        try:
            check(project, version, path)
        except net.DownloadError:
            path.unlink(missing_ok=True)
            raise

    def plan(self, chosen: list[tuple[Entry, Release | None]], progress: Progress) -> Plan:
        """What was picked and what that needs. A mod says so only in its file, so the files are fetched for it."""
        plan = Plan()
        known = projects()
        here = {t.id: t for t in there(self.inst, self.kind) if t.id}
        items: dict[str, Item] = {}
        off: dict[str, There] = {}
        waiting = [(entry.id, release.data if release is not None else None, "", "") for entry, release in chosen]
        while waiting:
            ready: list[Item] = []
            for key, version, asking, wants in waiting:
                project = known.get(key)
                by = f" ({items[asking].entry.title} needs it)" if asking else ""
                if project is None:
                    plan.problems.append(f"{key} is not on Horizon's list{by}.")
                    continue
                version = version or best(project, self.build, wants)
                if version is None:
                    plan.problems.append(f"{project['name']} {why_not(project, project['versions'][0], self.build)}{by}."
                                         if not best(project, self.build) else
                                         f"{project['name']} has no version that is {wants}{by}.")
                    continue
                if key in items:
                    if items[key].needed_by and asking and asking not in items[key].needed_by:
                        items[key].needed_by.append(asking)
                    continue
                old = here.get(key)
                name = str(version.get("version"))
                items[key] = Item(self._entry(project), Release(name, name, data=version), [asking] if asking else [],
                                  old.version if old is not None and old.version != name else "",
                                  int(version["file"].get("size") or 0), (project, version))
                plan.items.append(items[key])
                ready.append(items[key])
            waiting = []
            try:
                with ThreadPoolExecutor(self.workers) as pool:
                    jobs = [(item, pool.submit(self._get, *item.data, progress.cancel)) for item in ready]
                    for item, job in jobs:
                        progress.text(f"Seeing what {item.entry.title} needs")
                        job.result()
            except net.Cancelled:
                raise Cancelled() from None
            for item in ready if self.kind.key == "mod" else ():
                for need, wants in needs_of(manifest(self._file(item.data[1]))).items():
                    have = here.get(need)
                    if need in items:
                        if items[need].needed_by and item.entry.id not in items[need].needed_by:
                            items[need].needed_by.append(item.entry.id)
                        if not meets(items[need].release.name, wants):
                            plan.problems.append(f"{item.entry.title} needs {items[need].entry.title} {wants}.")
                    elif have is not None and meets(have.version, wants):
                        if have.on:
                            plan.already.append(have.name)
                        else:
                            off[need] = have
                            plan.already.append(T("mc_switched_on", "{name} (is off, and will be switched on)",
                                                  name=have.name))
                    else:
                        waiting.append((need, None, item.entry.id, wants))
        plan.already = list(dict.fromkeys(plan.already))
        self._switch_on = list(off.values())
        return plan

    def install_all(self, items: list[Item], progress: Progress) -> Outcome:
        """Everything is here and checked by now, so this only puts it in its place and switches it on."""
        try:
            for n, item in enumerate(items):
                progress.text(f"Installing {item.entry.title}", n, len(items))
                self._get(*item.data, progress.cancel)
        except net.Cancelled:
            raise Cancelled() from None
        folder = self.inst.game_dir / self.kind.folder
        folder.mkdir(parents=True, exist_ok=True)
        here = {t.id: t for t in there(self.inst, self.kind) if t.id}
        known = read_json(_record(self.inst, self.kind), {}) or {}
        for item in items:
            project, version = item.data
            name = f"{project['id']}.hmod" if self.kind.key == "mod" else Path(str(version["file"]["name"])).name
            fresh = folder / f".{name}.new"
            shutil.move(str(self._file(version)), str(fresh))
            old = here.get(project["id"])
            if old is not None:
                known.pop(old.path.name, None)
                shutil.rmtree(old.path) if old.path.is_dir() else old.path.unlink(missing_ok=True)
            fresh.replace(folder / name)
            known[name] = {"id": project["id"], "name": project.get("name"), "version": str(version.get("version"))}
        write_json(_record(self.inst, self.kind), known)
        if self.kind.key == "mod":
            # One that was off stays off. A new one is off until it is said to be on, and nobody adds a mod for that.
            switch(self.inst, {item.entry.id: True for item in items
                               if item.entry.id not in here or here[item.entry.id].on}
                   | {t.id: True for t in self._switch_on})
        shutil.rmtree(self._staging, ignore_errors=True)
        return Outcome()


def updates(inst: Instance, kind: C.Kind) -> list[tuple[Entry, str]]:
    """``(what, the version that is here)`` for everything with a newer version that runs on the instance's build."""
    from playrax.api.run import version_key
    known, out = projects(), []
    for t in there(inst, kind):
        project = known.get(t.id)
        newer = best(project, inst.loader[1]) if project is not None else None
        if newer is not None and version_key(str(newer.get("version"))) > version_key(t.version or "0"):
            out.append((HorizonCatalogue._entry(project), t.version))
    return out
