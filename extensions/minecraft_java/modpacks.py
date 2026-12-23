"""Instances made from Modrinth modpacks, and keeping them up to date.

An instance made from a pack remembers which project and version it came
from, and exactly which files the pack put where (with their hashes), in
``instance.json → modpack``. That record is what makes an update safe:

* a file the old version listed and the new one does not is removed – but
  only if it is still the file the pack installed;
* files the player added themselves are never touched;
* settings the pack ships (its "overrides") are replaced only where the
  player has not changed them since.
"""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

from . import content as C, instances as IM, java as J, loaders as LD, modrinth as MR, net, versions as V
from . import install as I

log = logging.getLogger("playrax.ext.minecraft_java")


def pack_versions(project_id: str) -> list[dict]:
    """The pack's versions, newest first."""
    found = MR.project_versions(project_id)
    return sorted(found, key=lambda v: -MR._timestamp(v.get("date_published", "")))


def _download_pack(version: dict, progress: net.Progress) -> Path:
    file = MR.primary_file(version)
    if file is None or not file.get("filename", "").endswith(".mrpack"):
        raise net.DownloadError("This modpack version has no .mrpack file to install")
    dest = V.TMP_DIR / "modpacks" / file["filename"]
    net.fetch(net.Job(file["url"], dest, (file.get("hashes") or {}).get("sha1", ""), int(file.get("size") or 0)),
              progress, f"Downloading {version.get('name') or file['filename']}")
    return dest


def _loader_for(index: dict, settings: dict, progress: net.Progress) -> str:
    mc, loader, lv = MR.mrpack_loader(index)
    if not mc:
        raise net.DownloadError("The modpack does not say which Minecraft it is for")
    V.ensure_vanilla_json(mc)
    java_path = None
    if loader in ("forge", "neoforge"):
        merged = V.resolve(mc)
        java_path = J.ensure(V.java_major(merged), V.java_component(merged), progress,
                             allow_download=bool(settings.get("autoDownloadJava", True))).path
    return LD.install(loader, mc, lv, progress, java_path)


def create_from_file(progress: net.Progress, name: str, path: Path, settings: dict,
                     source: dict | None = None, extra: dict | None = None) -> IM.Instance:
    """A new instance from a ``.mrpack``. ``source`` names the Modrinth project/version it came from."""
    index = MR.read_mrpack(path)
    version_id = _loader_for(index, settings, progress)
    inst = IM.create(name, version_id, extra)
    try:
        record = MR.install_mrpack_files(path, inst, progress, int(settings.get("downloadWorkers") or 8))
        _remember(inst, index, record, source)
        I.install_version(version_id, progress, workers=int(settings.get("downloadWorkers") or 8))
    except Exception:
        # Half of a pack is not an instance anybody asked for. Made a moment
        # ago and with nothing of the player's in it, so not to the trash.
        shutil.rmtree(inst.dir, ignore_errors=True)
        raise
    return inst


def create_from_modrinth(progress: net.Progress, name: str, project: dict, version: dict,
                         settings: dict, extra: dict | None = None) -> IM.Instance:
    path = _download_pack(version, progress)
    extra = dict(extra or {})
    if project.get("icon_url"):
        extra.setdefault("iconUrl", project["icon_url"])
    inst = create_from_file(progress, name, path, settings, {
        "project_id": project.get("id") or project.get("project_id") or version.get("project_id", ""),
        "slug": project.get("slug", ""), "version_id": version.get("id", ""),
        "version_number": version.get("version_number", ""), "title": project.get("title", ""),
        "icon_url": project.get("icon_url", ""), "published": version.get("date_published", ""),
    }, extra)
    _fetch_icon(inst, project.get("icon_url") or "")
    path.unlink(missing_ok=True)
    return inst


def _fetch_icon(inst: IM.Instance, url: str) -> None:
    if not url or (inst.dir / "icon.png").exists():
        return
    try:
        raw = inst.dir / ".playrax" / "pack-icon"
        net.download(net.Job(url, raw), retries=1)
        from PySide6.QtGui import QImage
        img = QImage(str(raw))
        if not img.isNull():
            img.scaled(128, 128).save(str(inst.dir / "icon.png"), "PNG")
        raw.unlink(missing_ok=True)
    except Exception as exc:
        log.debug("modpack icon: %s", exc)


def _remember(inst: IM.Instance, index: dict, record: dict, source: dict | None) -> None:
    pack = dict(source or {})
    pack.update({"name": index.get("name", "") or pack.get("title", ""),
                 "version": index.get("versionId", "") or pack.get("version_number", ""),
                 "files": record.get("files", {}), "overrides": record.get("overrides", {}),
                 "installed": time.time()})
    if not pack.get("project_id"):
        pack["source"] = "mrpack"
    inst.reload()
    inst.config["modpack"] = pack
    inst.save()


# ── updates ──────────────────────────────────────────────────────────────────
_STABILITY = {"release": 0, "beta": 1, "alpha": 2}


def latest_for(inst: IM.Instance) -> dict | None:
    """The newest version of the instance's pack when it is newer than what is installed.

    An update stays on the instance's Minecraft version, and is never less
    stable than what is installed: a pack on a release is not offered an
    alpha, and a 1.21.1 pack is not moved to 26.3 because that is newer.
    Moving to another Minecraft version is a choice for the Version page,
    not something to be nudged into.
    """
    pack = inst.modpack
    pid = pack.get("project_id")
    if not pid:
        return None
    found = pack_versions(pid)
    if not found:
        return None
    current_id = pack.get("version_id", "")
    current = next((v for v in found if v.get("id") == current_id), None)
    installed_at = MR._timestamp(pack.get("published", "")) if pack.get("published") else 0.0
    if not installed_at and current is not None:
        installed_at = MR._timestamp(current.get("date_published", ""))
    allowed = _STABILITY.get((current or {}).get("version_type", "release"), 0)
    mc = inst.mc_version
    candidates = [v for v in found
                  if _STABILITY.get(v.get("version_type", "release"), 0) <= allowed
                  and (not mc or mc in (v.get("game_versions") or []))]
    if not candidates:
        return None
    newest = max(candidates, key=lambda v: MR._timestamp(v.get("date_published", "")))
    if newest.get("id") == current_id or MR._timestamp(newest.get("date_published", "")) <= installed_at:
        return None
    return newest


def check_all(instances: list[IM.Instance], settings: dict) -> dict[str, dict]:
    """``{instance id: newer version}`` for every instance that wants checking."""
    out: dict[str, dict] = {}
    for inst in instances:
        if not inst.modpack.get("project_id") or not inst.wants_update_checks(settings):
            continue
        try:
            newer = latest_for(inst)
        except net.DownloadError as exc:
            log.info("modpack update check for %s: %s", inst.name, exc)
            continue
        if newer is not None:
            out[inst.id] = {"version_id": newer.get("id", ""), "version_number": newer.get("version_number", ""),
                            "name": newer.get("name", ""), "published": newer.get("date_published", ""),
                            "game_versions": newer.get("game_versions", []), "loaders": newer.get("loaders", []),
                            "changelog": (newer.get("changelog") or "")[:4000]}
    return out


def update(progress: net.Progress, instance_id: str, version_id: str, settings: dict) -> str:
    """Move an instance to another version of its pack. Returns the version number."""
    inst = IM.get(instance_id)
    if inst is None:
        raise RuntimeError("The instance no longer exists")
    pack = inst.modpack
    version = net.get_json(f"{MR.API}/version/{version_id}")
    path = _download_pack(version, progress)
    index = MR.read_mrpack(path)
    # A new Minecraft or loader is installed first and the instance moved to it
    # last: whatever fails on the way, what is there still starts.
    mc, loader, lv = MR.mrpack_loader(index)
    new_version = inst.version
    if (mc, loader, lv) != (inst.mc_version, inst.loader[0], inst.loader[1] if loader != "none" else ""):
        new_version = _loader_for(index, settings, progress)

    old_files: dict[str, str] = dict(pack.get("files") or {})
    new_rels = {rel for rel, _job in MR.mrpack_jobs(index, inst.game_dir)}
    # Files the player disabled stay disabled in the new version.
    off = {rel: twin for rel in {*old_files, *new_rels}
           if (target := MR.safe_target(inst.game_dir, rel)) is not None
           and (twin := target.with_name(target.name + C.DISABLED)).exists()}

    def take_out_the_old() -> None:
        progress.stage("Removing what the new version no longer has")
        for rel, sha1 in old_files.items():
            target = MR.safe_target(inst.game_dir, rel)
            if rel in new_rels or target is None:
                continue
            for candidate in (target, target.with_name(target.name + C.DISABLED)):
                if candidate.is_file() and (not sha1 or net.sha1_file(candidate) == sha1):
                    candidate.unlink(missing_ok=True)
                    C.remove_index(candidate.parent, candidate.name)

    record = MR.install_mrpack_files(path, inst, progress, int(settings.get("downloadWorkers") or 8),
                                     keep_changed=dict(pack.get("overrides") or {}),
                                     before_placing=take_out_the_old)
    for rel, twin in off.items():
        fresh = MR.safe_target(inst.game_dir, rel)
        if rel in new_rels and fresh is not None and fresh.exists():
            twin.unlink(missing_ok=True)
            C.set_enabled(fresh, False)
    if new_version != inst.version:
        inst.set("loaderBackup", inst.version, save=False)
        inst.set("version", new_version)
    pack.update({"version_id": version.get("id", ""), "version_number": version.get("version_number", ""),
                 "published": version.get("date_published", "")})
    _remember(inst, index, record, pack)
    inst = IM.get(instance_id) or inst
    I.install_version(inst.version, progress, workers=int(settings.get("downloadWorkers") or 8))
    shutil.rmtree(V.TMP_DIR / "modpacks", ignore_errors=True)
    return version.get("version_number", "")
