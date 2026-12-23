"""Local content of an instance: mods, resource packs and shader packs.

Metadata about where a file came from is kept packwiz-style in
``<folder>/.index/<file stem>.pw.toml`` (what the 1.x launcher and Prism use),
with the icon cached next to it as ``<file stem>.icon.png``.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tomllib
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path

log = logging.getLogger("playrax.ext.minecraft_java")


@dataclass(frozen=True)
class Kind:
    key: str               # Modrinth project_type
    folder: str
    title: str
    singular: str
    exts: tuple[str, ...]
    uses_loader: bool
    mc_filter_default: bool


KINDS: dict[str, Kind] = {
    "mod": Kind("mod", "mods", "Mods", "mod", (".jar",), True, True),
    "resourcepack": Kind("resourcepack", "resourcepacks", "Resource packs", "resource pack", (".zip",), False, True),
    "shader": Kind("shader", "shaderpacks", "Shader packs", "shader pack", (".zip",), False, False),
}

DISABLED = ".disabled"

# Loaders whose mods are not (only) jars: LiteLoader's are ``.litemod``
# files, and Risugami's ModLoader mods mostly came as zips.
MOD_EXTS = {"liteloader": (".litemod", ".jar"), "modloader": (".zip", ".jar")}


def kind_for(loader: str, key: str) -> Kind:
    """``KINDS[key]``, with the file types the instance's loader actually reads."""
    kind = KINDS[key]
    if key == "mod" and loader in MOD_EXTS:
        return replace(kind, exts=MOD_EXTS[loader])
    return kind


@dataclass
class ContentFile:
    path: Path
    enabled: bool
    name: str
    version: str = ""
    description: str = ""
    authors: str = ""
    project_id: str = ""
    version_id: str = ""
    icon_url: str = ""
    icon: Path | None = None
    extra: dict = field(default_factory=dict)

    @property
    def stem(self) -> str:
        return base_name(self.path.name).rsplit(".", 1)[0]


def base_name(filename: str) -> str:
    return filename[: -len(DISABLED)] if filename.endswith(DISABLED) else filename


def index_dir(folder: Path) -> Path:
    return folder / ".index"


def list_files(folder: Path, kind: Kind) -> list[Path]:
    if not folder.is_dir():
        return []
    out = []
    for p in folder.iterdir():
        if p.name.startswith("."):
            continue
        if p.is_file() and base_name(p.name).lower().endswith(kind.exts):
            out.append(p)
        elif p.is_dir() and kind.key != "mod":
            out.append(p)          # unpacked resource/shader pack folder
    return sorted(out, key=lambda x: base_name(x.name).lower())


def read_index(folder: Path, stem: str) -> dict:
    for cand in (f"{stem}.pw.toml", f"{stem}.jar.pw.toml", f"{stem}.zip.pw.toml", f"{stem}.litemod.pw.toml"):
        p = index_dir(folder) / cand
        if p.is_file():
            try:
                return tomllib.loads(p.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError):
                return {}
    return {}


def _toml_str(v: str) -> str:
    return json.dumps(str(v), ensure_ascii=False)


def write_index(folder: Path, filename: str, *, name: str, version: str, project_id: str, version_id: str,
                url: str = "", sha1: str = "", icon_url: str = "", side: str = "both") -> None:
    stem = base_name(filename).rsplit(".", 1)[0]
    lines = [f"name = {_toml_str(name)}", f"filename = {_toml_str(base_name(filename))}",
             f"version = {_toml_str(version)}", f"side = {_toml_str(side)}", ""]
    if url:
        lines += ["[download]", f"url = {_toml_str(url)}", 'hash-format = "sha1"', f"hash = {_toml_str(sha1)}", ""]
    lines += ["[update.modrinth]", f"mod-id = {_toml_str(project_id)}", f"version = {_toml_str(version_id)}"]
    if icon_url:
        lines.append(f"icon_url = {_toml_str(icon_url)}")
    d = index_dir(folder)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{stem}.pw.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")


def remove_index(folder: Path, filename: str) -> None:
    stem = base_name(filename).rsplit(".", 1)[0]
    for suffix in (".pw.toml", ".jar.pw.toml", ".zip.pw.toml", ".litemod.pw.toml", ".icon.png"):
        (index_dir(folder) / f"{stem}{suffix}").unlink(missing_ok=True)


def cached_icon(folder: Path, stem: str) -> Path | None:
    p = index_dir(folder) / f"{stem}.icon.png"
    return p if p.is_file() and p.stat().st_size > 0 else None


# ── reading metadata out of jars/zips ────────────────────────────────────────
def _toml_first(text: str, key: str) -> str:
    m = re.search(rf'^\s*{key}\s*=\s*"""(.*?)"""', text, re.M | re.S) or \
        re.search(rf"^\s*{key}\s*=\s*['\"](.*?)['\"]", text, re.M)
    return m.group(1).strip() if m else ""


def _manifest_version(zf: zipfile.ZipFile) -> str:
    try:
        text = zf.read("META-INF/MANIFEST.MF").decode("utf-8", "replace")
    except KeyError:
        return ""
    m = re.search(r"^Implementation-Version:\s*(\S+)", text, re.M)
    return m.group(1) if m else ""


def read_archive(path: Path) -> dict:
    """``name, version, description, authors, icon_member`` from a mod jar or pack zip."""
    info: dict = {}
    if path.is_dir():
        mcmeta = path / "pack.mcmeta"
        if mcmeta.is_file():
            info.update(_pack_meta(mcmeta.read_bytes()))
        if (path / "pack.png").is_file():
            info["icon_file"] = str(path / "pack.png")
        return info
    try:
        with zipfile.ZipFile(path) as zf:
            names = set(zf.namelist())
            if "fabric.mod.json" in names:
                data = json.loads(zf.read("fabric.mod.json").decode("utf-8", "replace"), strict=False)
                info = {"name": data.get("name") or data.get("id", ""), "version": str(data.get("version", "")),
                        "description": data.get("description", ""),
                        "authors": ", ".join(a if isinstance(a, str) else a.get("name", "")
                                             for a in data.get("authors", []) if a)}
                icon = data.get("icon")
                if isinstance(icon, dict) and icon:
                    icon = icon[max(icon, key=lambda k: int(k) if str(k).isdigit() else 0)]
                if isinstance(icon, str):
                    info["icon_member"] = icon.lstrip("/")
            elif "quilt.mod.json" in names:
                data = json.loads(zf.read("quilt.mod.json").decode("utf-8", "replace"), strict=False)
                ql = data.get("quilt_loader", {})
                meta = ql.get("metadata", {})
                info = {"name": meta.get("name") or ql.get("id", ""), "version": str(ql.get("version", "")),
                        "description": meta.get("description", "")}
                if isinstance(meta.get("icon"), str):
                    info["icon_member"] = meta["icon"].lstrip("/")
            elif {"META-INF/mods.toml", "META-INF/neoforge.mods.toml"} & names:
                member = "META-INF/neoforge.mods.toml" if "META-INF/neoforge.mods.toml" in names else "META-INF/mods.toml"
                text = zf.read(member).decode("utf-8", "replace")
                block = text.split("[[mods]]", 1)[-1]
                version = _toml_first(block, "version")
                if "${" in version:
                    version = _manifest_version(zf) or ""
                info = {"name": _toml_first(block, "displayName") or _toml_first(block, "modId"),
                        "version": version, "description": _toml_first(block, "description"),
                        "authors": _toml_first(block, "authors")}
                logo = _toml_first(block, "logoFile") or _toml_first(text, "logoFile")
                if logo:
                    info["icon_member"] = logo.lstrip("/")
            elif "litemod.json" in names:
                data = json.loads(zf.read("litemod.json").decode("utf-8-sig", "replace"), strict=False)
                info = {"name": data.get("displayName") or data.get("name", ""),
                        "version": str(data.get("version", "")), "description": data.get("description", ""),
                        "authors": str(data.get("author", ""))}
            elif "riftmod.json" in names:
                data = json.loads(zf.read("riftmod.json").decode("utf-8-sig", "replace"), strict=False)
                info = {"name": data.get("name") or data.get("id", ""), "version": str(data.get("version", "")),
                        "description": data.get("description", ""),
                        "authors": ", ".join(str(a) for a in data.get("authors", []) if a)}
                if isinstance(data.get("icon_file"), str):
                    info["icon_member"] = data["icon_file"].lstrip("/")
            elif "mcmod.info" in names:
                raw = zf.read("mcmod.info").decode("utf-8", "replace")
                try:
                    data = json.loads(raw, strict=False)
                    if isinstance(data, dict):
                        data = data.get("modList", [])
                    entry = data[0] if data else {}
                except (ValueError, IndexError, KeyError):
                    entry = {}
                info = {"name": entry.get("name", ""), "version": entry.get("version", ""),
                        "description": entry.get("description", ""),
                        "authors": ", ".join(entry.get("authorList", []) or [])}
                if entry.get("logoFile"):
                    info["icon_member"] = entry["logoFile"].lstrip("/")
            elif "pack.mcmeta" in names:
                info = _pack_meta(zf.read("pack.mcmeta"))
                if "pack.png" in names:
                    info["icon_member"] = "pack.png"
            if info.get("icon_member") and info["icon_member"] not in names:
                info.pop("icon_member")
    except Exception as exc:            # noqa: BLE001 – what a mod says about itself can be anything,
        log.debug("could not read %s: %s", path.name, exc)      # and one of them must not cost the list
    return info


def _pack_meta(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8-sig", "replace"), strict=False)
    except ValueError:
        return {}
    desc = (data.get("pack") or {}).get("description", "")
    if isinstance(desc, list):
        desc = "".join(d.get("text", "") if isinstance(d, dict) else str(d) for d in desc)
    elif isinstance(desc, dict):
        desc = desc.get("text", "")
    return {"description": re.sub(r"§.", "", str(desc))}


def extract_icon(path: Path, member: str, dest: Path) -> Path | None:
    try:
        with zipfile.ZipFile(path) as zf:
            data = zf.read(member)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return dest
    except Exception:                   # noqa: BLE001 – a mod without a picture is still a mod
        return None


def describe(folder: Path, path: Path) -> ContentFile:
    """Everything shown in a content list row (reads the archive; call off the GUI thread)."""
    enabled = not path.name.endswith(DISABLED)
    stem = base_name(path.name).rsplit(".", 1)[0] if path.is_file() else path.name
    idx = read_index(folder, stem)
    meta = read_archive(path)
    mr = (idx.get("update") or {}).get("modrinth") or {}
    item = ContentFile(
        path=path, enabled=enabled,
        name=idx.get("name") or meta.get("name") or stem,
        version=str(idx.get("version") or meta.get("version") or ""),
        description=meta.get("description", ""), authors=meta.get("authors", ""),
        project_id=mr.get("mod-id", ""), version_id=mr.get("version", ""), icon_url=mr.get("icon_url", ""))
    icon = cached_icon(folder, stem)
    if icon is None and meta.get("icon_member"):
        icon = extract_icon(path, meta["icon_member"], index_dir(folder) / f"{stem}.icon.png")
    if icon is None and meta.get("icon_file"):
        icon = Path(meta["icon_file"])
    item.icon = icon
    return item


def throw_away(folder: Path, path: Path) -> None:
    """Into the bin, with what is written down about it."""
    remove_index(folder, path.name)
    trash(path)


def trash(path: Path) -> None:
    """Into the bin – or, where there is none, gone."""
    from PySide6.QtCore import QFile
    try:
        ok = QFile.moveToTrash(str(path))
        if isinstance(ok, tuple):
            ok = ok[0]
    except Exception:
        ok = False
    if not ok:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def set_enabled(path: Path, enabled: bool) -> Path:
    if enabled and path.name.endswith(DISABLED):
        target = path.with_name(path.name[: -len(DISABLED)])
    elif not enabled and not path.name.endswith(DISABLED):
        target = path.with_name(path.name + DISABLED)
    else:
        return path
    path.rename(target)
    return target


# ── Ornithe mapping generations ──────────────────────────────────────────────
_ORNITHE_NAME = re.compile(rb"(?:net/minecraft/unmapped/C_|\b[mfC]_)(\d{7,8})\b")


def mapping_generation(path: Path) -> int | None:
    """Which Ornithe mappings generation a mod was built against, or ``None``.

    The generations name Minecraft's classes and members differently –
    seven digits in generation 1 (``C_0199874``), eight in generation 2
    (``C_62513004``) – and a mod carries those names in its classes and
    refmaps, including in the jars it bundles. Reads the jar; call it off
    the GUI thread.
    """
    counts = {7: 0, 8: 0}

    def scan(zf: zipfile.ZipFile, depth: int) -> None:
        for name in zf.namelist():
            if name.endswith(".class") or (name.endswith(".json") and "refmap" in name):
                try:
                    data = zf.read(name)
                except (KeyError, zipfile.BadZipFile, OSError):
                    continue
                for m in _ORNITHE_NAME.finditer(data):
                    counts[len(m.group(1))] += 1
            elif name.endswith(".jar") and depth < 2:
                try:
                    import io
                    with zipfile.ZipFile(io.BytesIO(zf.read(name))) as inner:
                        scan(inner, depth + 1)
                except (zipfile.BadZipFile, OSError, KeyError):
                    continue

    try:
        with zipfile.ZipFile(path) as zf:
            scan(zf, 0)
    except (OSError, zipfile.BadZipFile):
        return None
    if counts[7] == counts[8] == 0:
        return None
    return 1 if counts[7] > counts[8] else 2
