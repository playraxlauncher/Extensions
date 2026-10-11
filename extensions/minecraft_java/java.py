"""Finding a suitable Java, and installing Mojang's own Java runtimes when none fits."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from . import net, versions as V

log = logging.getLogger("playrax.ext.minecraft_java")

RUNTIME_INDEX = ("https://launchermeta.mojang.com/v1/products/java-runtime/"
                 "2ec0cc96c44e5a76b9c8b7c39df7210883d12871/all.json")

_SEARCH_ROOTS = (Path("/usr/lib/jvm"), Path("/usr/lib64/jvm"), Path("/usr/local/lib/jvm"), Path("/opt"),
                 Path.home() / ".sdkman/candidates/java", Path.home() / ".jdks",
                 Path.home() / ".local/share/jdks")


@dataclass(frozen=True)
class JavaInstall:
    path: str          # .../bin/java
    version: str       # "21.0.7", "1.8.0_402"
    major: int
    source: str        # "system" | "mojang" | "custom"

    @property
    def label(self) -> str:
        return f"Java {self.major} ({self.version}) · {self.path}"


_cache: list[JavaInstall] | None = None
_lock = threading.Lock()


def parse_major(version: str) -> int:
    m = re.match(r"(\d+)(?:\.(\d+))?", version or "")
    if not m:
        return 0
    first = int(m.group(1))
    if first == 1 and m.group(2):
        return int(m.group(2))     # 1.8.0_xxx → 8
    return first


def probe(java: str) -> JavaInstall | None:
    """Version of a java binary: the ``release`` file when present, else ``java -version``."""
    p = Path(java)
    try:
        p = p.resolve()
    except OSError:
        return None
    if not p.is_file() or not os.access(p, os.X_OK):
        return None
    version = ""
    release = p.parent.parent / "release"
    if release.is_file():
        m = re.search(r'^JAVA_VERSION="([^"]+)"', release.read_text(errors="replace"), re.M)
        if m:
            version = m.group(1)
    if not version:
        try:
            r = subprocess.run([str(p), "-version"], capture_output=True, text=True, timeout=15)
            m = re.search(r'version "([^"]+)"', r.stderr + r.stdout)
            version = m.group(1) if m else ""
        except (OSError, subprocess.TimeoutExpired):
            return None
    major = parse_major(version)
    if not major:
        return None
    source = "mojang" if V.RUNTIME_DIR in p.parents else "system"
    return JavaInstall(str(p), version, major, source)


def detect(refresh: bool = False) -> list[JavaInstall]:
    global _cache
    with _lock:
        if _cache is not None and not refresh:
            return list(_cache)
        candidates: list[Path] = []
        if os.environ.get("JAVA_HOME"):
            candidates.append(Path(os.environ["JAVA_HOME"]) / "bin/java")
        for root in _SEARCH_ROOTS:
            if not root.is_dir():
                continue
            for d in sorted(root.iterdir()):
                for sub in ("bin/java", "jre/bin/java"):
                    if (d / sub).exists():
                        candidates.append(d / sub)
                        break
        if V.RUNTIME_DIR.is_dir():
            for d in V.RUNTIME_DIR.iterdir():
                if (d / "bin/java").exists():
                    candidates.append(d / "bin/java")
        which = shutil.which("java")
        if which:
            candidates.append(Path(which))
        found: dict[str, JavaInstall] = {}
        for c in candidates:
            info = probe(str(c))
            if info and info.path not in found:
                found[info.path] = info
        _cache = sorted(found.values(), key=lambda j: (-j.major, j.source != "mojang", j.path))
        return list(_cache)


def pick(major: int, *, exact_only: bool = False) -> JavaInstall | None:
    """Best installed Java for a Minecraft that wants ``major``.

    Exact match first (Mojang runtimes preferred). Old game versions (Java 8)
    break on newer Java, so those only accept 8; modern ones accept newer.
    """
    installs = detect()
    exact = [j for j in installs if j.major == major]
    if exact:
        return sorted(exact, key=lambda j: j.source != "mojang")[0]
    if exact_only or major <= 8:
        return None
    newer = sorted((j for j in installs if j.major > major), key=lambda j: j.major)
    return newer[0] if newer else None


# ── Mojang runtimes ──────────────────────────────────────────────────────────
def runtime_java(component: str) -> Path:
    return V.RUNTIME_DIR / component / "bin" / "java"


def install_runtime(component: str, progress: net.Progress) -> JavaInstall:
    """Download one of Mojang's Java runtimes (``java-runtime-delta`` = 21, …)."""
    progress.stage(f"Java runtime ({component})")
    index = net.get_json(RUNTIME_INDEX)
    platform_key = {"x86_64": "linux", "x86": "linux-i386"}.get(V._os_arch())
    entries = ((index.get(platform_key) or {}).get(component) or []) if platform_key else []
    if not entries:
        raise net.DownloadError(f"Mojang has no Java runtime {component!r} for this computer "
                                f"({V._os_arch()}). Install Java with your package manager instead.")
    manifest_info = entries[0]["manifest"]
    manifest = net.get_json(manifest_info["url"])
    dest = V.RUNTIME_DIR / component
    jobs: list[net.Job] = []
    links: list[tuple[Path, str]] = []
    for rel, info in manifest.get("files", {}).items():
        target = dest / rel
        kind = info.get("type")
        if kind == "directory":
            target.mkdir(parents=True, exist_ok=True)
        elif kind == "file":
            raw = info["downloads"]["raw"]
            jobs.append(net.Job(raw["url"], target, raw.get("sha1", ""), raw.get("size", 0),
                                executable=bool(info.get("executable"))))
        elif kind == "link":
            links.append((target, info.get("target", "")))
    net.download_many(jobs, progress, f"Java runtime ({component})", workers=8)
    for target, link_to in links:
        if link_to and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                target.symlink_to(link_to)
            except OSError:
                pass
    for job in jobs:
        if job.executable:
            os.chmod(job.dest, 0o755)
    info = probe(str(runtime_java(component)))
    if info is None:
        raise net.DownloadError(f"The downloaded Java runtime {component} does not start")
    detect(refresh=True)
    return info


def ensure(major: int, component: str, progress: net.Progress, *, allow_download: bool) -> JavaInstall:
    """Pick a Java for this version, downloading Mojang's runtime if needed and allowed."""
    found = pick(major, exact_only=allow_download)
    if found:
        return found
    if allow_download:
        existing = probe(str(runtime_java(component)))
        if existing:
            return existing
        try:
            return install_runtime(component, progress)
        except net.DownloadError as exc:
            log.warning("Java runtime download failed: %s", exc)
            fallback = pick(major)
            if fallback:
                return fallback
            raise
    raise net.DownloadError(
        f"This Minecraft version needs Java {major}, which isn't installed. Install it with your "
        f"package manager (e.g. jdk{major}-openjdk) or enable “Download Java automatically”.")
