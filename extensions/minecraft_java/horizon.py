"""Horizon: Minecraft written again in Rust, as a game of its own.

It is not a mod loader. It is a whole client that opens the same worlds and
joins the same servers, with a mod system of its own, and none of Minecraft in
it: it makes what it needs out of the copy somebody has bought. That is why it
wants the real thing installed, and an account that owns it.

It is run the way its own documentation asks other launchers to – the Launch
API, ``docs/api/launch-guide.md`` in its repository:

1. a build is fetched from its releases, and used only when the list of
   checksums it is on is signed with Horizon's key;
2. ``horizon-prepare`` turns the player's own game files into Horizon's, once
   for each kind of build;
3. ``horizon-client`` is started with the folder of the instance, and the
   sign-in in a file it reads once and deletes.

There is a new build most hours and only the last week of them is kept, so an
instance follows the newest unless it is told not to.

Horizon has imitators, and at least one of them steals passwords. Nothing here
is fetched from anywhere but the project's own releases.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import tarfile
import threading
import time
from pathlib import Path

from playrax.api import read_json, write_json

from . import net, signing, versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

NAME = "Horizon"
SITE = "https://playhorizon.dev"
RELEASES = "https://api.github.com/repos/horizon-rust/horizon/releases/tags/nightly"
ARCHIVE = "horizon-linux-x86_64.tar.gz"
#: What Horizon's releases are signed with: ``crates/horizon-release-sign/release-keys.txt``.
KEYS = ("MU4oiIQcCxkZvbwSjjXs7SySCuM6ywRQ3nGaJYZG0gw=", "m++JJAsVOqwwVfOArWR4yvwctB7mxJbeapvFs2ZcUfw=")
#: "Nightly 2026-12-23 · fe2aeab" – and the signature is for exactly that one.
_TITLE = re.compile(r"^Nightly (\d{4}-\d{2}-\d{2}) · ([0-9a-f]{7,40})$")
GETTING_READY = "Horizon is getting itself ready, which it does once"
#: How often an instance that follows the newest build looks for one.
LOOK_EVERY = 6 * 3600
#: The line of the Launch API this was written for. Within it, a newer one only adds.
LAUNCH_API = "0.1."


class HorizonError(RuntimeError):
    """Something about Horizon that cannot go on. The message is meant for the person."""


def root() -> Path:
    return V.ROOT / "horizon"


def build_dir(build: str) -> Path:
    return root() / "builds" / Path(build).name


def about(inst_config: dict) -> dict:
    """``{build, minecraft, follow}`` of an instance."""
    found = inst_config.get("horizon")
    return dict(found) if isinstance(found, dict) else {}


def describe(inst_config: dict) -> str:
    h = about(inst_config)
    when = re.search(r"\d{4}-\d{2}-\d{2}", str(h.get("build") or ""))
    return f"Horizon · {h.get('minecraft') or '?'}" + (f" · {when[0]}" if when else "")


# ── builds ───────────────────────────────────────────────────────────────────
def newest(*, fresh: bool = False) -> dict:
    """``{build, title, url, size}`` of the newest build there is. Kept for a while."""
    cache = root() / "newest.json"
    known = read_json(cache, {}) or {}
    if not fresh and known.get("build") and time.time() - float(known.get("asked") or 0) < 600:
        return known
    release = net.get_json(RELEASES)
    title = _TITLE.match(str(release.get("name") or "").strip())
    if title is None:
        raise HorizonError("Horizon's newest release is not named the way it should be, so it cannot be checked. "
                           "Try again later.")
    files = {str(a.get("name")): a for a in release.get("assets") or []}
    missing = [n for n in (ARCHIVE, "SHA256SUMS", "SHA256SUMS.v2.sig") if n not in files]
    if missing:
        raise HorizonError(f"Horizon's newest release has no {missing[0]}. It may still be on its way – try again "
                           "in a few minutes.")
    found = {"build": f"nightly-{title[1]}-{title[2]}", "title": str(release["name"]), "asked": time.time(),
             "size": int(files[ARCHIVE].get("size") or 0),
             **{key: str(files[name].get("browser_download_url"))
                for key, name in (("url", ARCHIVE), ("sums", "SHA256SUMS"), ("signature", "SHA256SUMS.v2.sig"))}}
    cache.parent.mkdir(parents=True, exist_ok=True)
    write_json(cache, found)
    return found


def checksum(build: str, sums: str, signature: str) -> str:
    """What the archive's SHA-256 has to be, from a list that Horizon signed for this very build."""
    if not signing.verify_text(KEYS, f"horizon release {build}\n".encode() + sums.encode("utf-8"), signature):
        raise HorizonError(f"The checksums of {build} are not signed by Horizon. It was not installed.")
    for line in sums.splitlines():
        digest, _, name = line.partition("  ")
        if name.strip() == ARCHIVE and re.fullmatch(r"[0-9a-f]{64}", digest):
            return digest
    raise HorizonError(f"{build} has no checksum for {ARCHIVE}.")


def is_installed(build: str) -> bool:
    return bool(build) and (build_dir(build) / "playrax.json").is_file()


def install_build(progress: net.Progress, found: dict | None = None) -> str:
    """Fetch the newest build, unless it is here. Its id."""
    found = found or newest()
    build = found["build"]
    if is_installed(build):
        return build
    progress.stage(f"Checking who made Horizon {found['title'].removeprefix('Nightly ')}")
    wanted = checksum(build, net.get_text(found["sums"]), net.get_text(found["signature"]))
    archive = root() / f"{build}.tar.gz"
    fresh = root() / "builds" / f".{build}.new"
    try:
        net.fetch(net.Job(found["url"], archive, size=found["size"]), progress, "Downloading Horizon")
        if net.sha256_file(archive) != wanted:
            raise HorizonError("The download of Horizon is not what Horizon published. It was not installed.")
        progress.stage("Unpacking Horizon")
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        with tarfile.open(archive) as tar:
            tar.extractall(fresh, filter="data")
        inside = next((p for p in fresh.iterdir() if (p / "horizon-client").is_file()), None)
        if inside is None:
            raise HorizonError("There is no game in the download of Horizon.")
        api = {"client": _asked(inside / "horizon-client"), "prepare": _asked(inside / "horizon-prepare")}
        write_json(inside / "playrax.json", {"build": build, "title": found["title"], **api})
        shutil.rmtree(build_dir(build), ignore_errors=True)
        inside.rename(build_dir(build))
    finally:
        archive.unlink(missing_ok=True)
        shutil.rmtree(fresh, ignore_errors=True)
    return build


def _asked(program: Path) -> dict:
    """What a program of a build says it can do."""
    try:
        said = subprocess.run([str(program), "--launch-api"], capture_output=True, text=True, timeout=30,
                              cwd=str(program.parent))
        answer = json.loads(said.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise HorizonError(f"Horizon does not run on this computer: {exc}") from exc
    if not str(answer.get("launch_api") or "").startswith(LAUNCH_API):
        raise HorizonError(f"This build of Horizon is started in a way Playrax does not know yet "
                           f"(Launch API {answer.get('launch_api') or '?'}). Look for an update of this extension.")
    return answer


def said(build: str) -> dict:
    """``{client, prepare}`` – what a build that is here said about itself."""
    return read_json(build_dir(build) / "playrax.json", {}) or {}


def minecraft_of(build: str) -> str:
    return str((said(build).get("client") or {}).get("minecraft") or "")


def options_of(build: str, program: str = "client") -> set[str]:
    return {str(o.get("name")) for o in (said(build).get(program) or {}).get("options") or []}


def tidy(in_use: set[str]) -> None:
    """Take away the builds no instance plays, but for the one before: it is there to go back to."""
    folder = root() / "builds"
    spare = sorted((p for p in folder.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name not in in_use),
                   key=lambda p: p.stat().st_mtime, reverse=True) if folder.is_dir() else []
    for path in spare[1:]:
        shutil.rmtree(path, ignore_errors=True)


def settle(inst, progress: net.Progress, *, look: bool = False) -> str:
    """Which build an instance plays, installed. The newest, if it follows that and it is time to look.

    Not being able to look is no reason not to play: the one that is here is
    played. Only an instance with none at all needs the network.
    """
    h = about(inst.config)
    build = str(h.get("build") or "")
    here = is_installed(build)
    due = look or not here or (h.get("follow", True) and time.time() - float(h.get("looked") or 0) > LOOK_EVERY)
    if not due:
        return build
    try:
        progress.stage("Looking for a newer Horizon" if here else "Looking for Horizon")
        got = install_build(progress, newest(fresh=look))
    except (net.DownloadError, HorizonError) as exc:
        if not here or look:
            raise
        log.info("staying on %s: %s", build, exc)
        return build
    adopt(inst, got)
    from . import instances as IM
    tidy({str(about(other.config).get("build")) for other in IM.list_all() if other.is_horizon} | {got, build})
    return got


def adopt(inst, build: str) -> None:
    """Have an instance play ``build`` from here on."""
    inst.config["horizon"] = {**about(inst.config), "build": build, "minecraft": minecraft_of(build),
                              "looked": time.time()}
    inst.config["version"] = minecraft_of(build)
    inst.save()


# ── its share of the player's own game ───────────────────────────────────────
def prepared_dir(build: str) -> Path:
    """Where the resources for a build are. Builds that want the same ones share them."""
    p = said(build).get("prepare") or {}
    return root() / "prepared" / f"{p.get('minecraft')}-{p.get('schema')}.{p.get('output_version')}"


def is_prepared(build: str) -> bool:
    out = prepared_dir(build)
    if not out.is_dir():
        return False
    try:
        return subprocess.run([str(build_dir(build) / "horizon-prepare"), "--check", "--output", str(out)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
                              cwd=str(build_dir(build))).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def prepare(build: str, java_home: Path, progress: net.Progress) -> Path:
    """Have Horizon make its resources out of the Minecraft that is installed. It takes a minute or so, once."""
    out = prepared_dir(build)
    if is_prepared(build):
        return out
    mc = minecraft_of(build)
    server = ((V.load(mc).get("downloads") or {}).get("server")) or {}
    jar = root() / f"server-{mc}.jar"
    if server.get("url"):
        net.fetch(net.Job(server["url"], jar, server.get("sha1", ""), int(server.get("size") or 0)), progress,
                  f"Minecraft {mc}'s server, which Horizon reads the rules from")
    progress.stage(GETTING_READY)
    here = build_dir(build)
    cmd = [str(here / "horizon-prepare"), "--prepare", "--server-jar", str(jar),
           "--version-json", str(V.version_json_path(mc)), "--client-jar", str(V.VERSIONS_DIR / mc / f"{mc}.jar"),
           "--libraries-dir", str(V.LIBRARIES_DIR), "--assets-dir", str(V.ASSETS_DIR),
           "--java-home", str(java_home), "--output", str(out), "--complete", "--progress", "json"]
    out.parent.mkdir(parents=True, exist_ok=True)
    # It would rather have whichever Java is on the PATH. This is the one that was seen to.
    trouble = _follow(cmd, here, progress, {**os.environ, "JAVA_HOME": str(java_home)})
    if trouble:
        raise HorizonError(f"Horizon could not get itself ready: {trouble}")
    jar.unlink(missing_ok=True)                 # sixty megabytes nobody asks for again until the next Minecraft
    return out


def _follow(cmd: list[str], cwd: Path, progress: net.Progress, env: dict[str, str]) -> str:
    """Run a preparation and pass on what it says. Why it failed, or nothing."""
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", start_new_session=True)
    last: list[str] = []
    errors = threading.Thread(target=lambda: last.extend(proc.stderr.read().splitlines()[-4:]), daemon=True)
    errors.start()
    over = threading.Event()

    def watch() -> None:                        # it can be quiet for a minute, and Cancel is not to wait for that
        while not over.wait(0.3):
            if progress.cancel.is_set():
                _end(proc)
                return
    threading.Thread(target=watch, daemon=True).start()
    trouble, done = "", 0
    try:
        for line in proc.stdout:
            try:
                about_it = json.loads(line)
            except ValueError:
                continue
            if not isinstance(about_it, dict):
                continue
            if about_it.get("error"):
                trouble = str(about_it["error"])
            if isinstance(about_it.get("fraction"), (int, float)):
                now = min(100, int(about_it["fraction"] * 100))
                if now > done:
                    done = now
                    progress.set_text(f"{GETTING_READY}  ·  {now}%")
        code = proc.wait()
    finally:
        over.set()
    progress.check()
    errors.join(timeout=2)
    if code == 0:
        return ""
    return trouble or "\n".join(last).strip() or f"it stopped with code {code}"


def _end(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        pass


# ── starting it ──────────────────────────────────────────────────────────────
def session_file(auth: dict) -> Path:
    """The sign-in, for the game alone: it reads this once and deletes it.

    Never on the command line, where every program on the computer can read
    it. In memory where there is such a folder, and not on a disk.
    """
    folder = Path(os.environ.get("XDG_RUNTIME_DIR") or "")
    if not str(folder) or not folder.is_dir():
        folder = root()
        folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"playrax-horizon-{os.getpid()}-{time.monotonic_ns()}.json"
    data = {"name": auth["name"], "uuid": auth["uuid"], "access_token": auth["token"], "user_type": "msa"}
    if auth.get("xuid") not in (None, "", "0"):
        data["xuid"] = auth["xuid"]
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(data, out)
    return path


def command(build: str, game_dir: Path, session: Path, *, width: int = 0, height: int = 0,
            fullscreen: bool = False) -> list[str]:
    """The command that starts it – with nothing in it the build did not say it takes."""
    known = options_of(build)
    cmd = [str(build_dir(build) / "horizon-client")]
    for option, value in (("--resources", str(prepared_dir(build))), ("--game-dir", str(game_dir)),
                          ("--home", str(game_dir)), ("--width", str(width) if width and height else ""),
                          ("--height", str(height) if width and height else ""), ("--session-file", str(session))):
        if value and option in known:
            cmd += [option, value]
    if fullscreen and "--fullscreen" in known:
        cmd.append("--fullscreen")
    return cmd
