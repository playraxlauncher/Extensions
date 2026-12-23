"""Horizon: only what Horizon signed, only on the player's own game, and mods that are the ones that were reviewed."""

import base64
import hashlib
import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from playrax.api.browser import Entry, Query
from playrax.api.run import Progress


@pytest.fixture
def hz(manager, tmp_path, monkeypatch):
    """``(horizon, horizon_mods, signing)`` with a folder of their own."""
    manager.require("minecraft_java")
    H, HM, S = (__import__(f"playrax_ext_minecraft_java.{n}", fromlist=["x"]) for n in (
        "horizon", "horizon_mods", "signing"))
    monkeypatch.setattr(H, "root", lambda: tmp_path / "horizon")
    monkeypatch.setattr(HM, "_held", None)
    return H, HM, S


# ── signatures ───────────────────────────────────────────────────────────────
# Signing is only needed to have something to check, and is as short as this.
def _sign(S, seed, message):
    h = hashlib.sha512(seed).digest()
    a = (int.from_bytes(h[:32], "little") & ((1 << 254) - 8)) | (1 << 254)

    def packed(p):
        inverse = pow(p[2], S._P - 2, S._P)
        x, y = p[0] * inverse % S._P, p[1] * inverse % S._P
        return (y | ((x & 1) << 255)).to_bytes(32, "little")
    key = packed(S._times(a, S._BASE))
    r = int.from_bytes(hashlib.sha512(h[32:] + message).digest(), "little") % S._L
    first = packed(S._times(r, S._BASE))
    k = int.from_bytes(hashlib.sha512(first + key + message).digest(), "little") % S._L
    return key, first + ((r + k * a) % S._L).to_bytes(32, "little")


def test_a_signature_is_checked_as_the_standard_says(hz):
    """The second and third examples of RFC 8032."""
    S = hz[2]
    for key, message, signature in (
            ("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
             "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb"
             "4302aeeb00d291612bb0c00"),
            ("fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
             "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e97"
             "16ed28dc027beceea1ec40a")):
        key, message, signature = (bytes.fromhex(x) for x in (key, message, signature))
        assert S.verify(key, message, signature)
        assert not S.verify(key, message + b"!", signature)
        assert not S.verify(key, message, signature[:-1] + bytes([signature[-1] ^ 1]))
        assert not S.verify(key[::-1], message, signature)
    assert not S.verify(b"", b"", b"") and not S.verify_text(("not base64",), b"", "neither")


def test_a_minisign_signature_covers_the_file_and_its_comment(hz):
    S = hz[2]
    seed, number, data = b"\x07" * 32, b"12345678", b"the mod"
    key, made = _sign(S, seed, hashlib.blake2b(data).digest())
    comment = "timestamp:1"
    whole = _sign(S, seed, made + comment.encode())[1]

    def text(what):
        return base64.b64encode(what).decode()
    public = "untrusted comment: key\n" + text(b"Ed" + number + key)
    signature = f"untrusted comment: x\n{text(b'ED' + number + made)}\ntrusted comment: {comment}\n{text(whole)}\n"
    assert S.verify_minisign(public, data, signature)
    assert not S.verify_minisign(public, data + b"?", signature)
    assert not S.verify_minisign(public, data, signature.replace("timestamp:1", "timestamp:2"))
    assert not S.verify_minisign(public, data, "") and not S.verify_minisign("", data, signature)


# ── a build ──────────────────────────────────────────────────────────────────
CLIENT = {"launch_api": "0.1.1", "minecraft": "26.4.1", "content": {"mod": {"api": ["0.2"]}, "shader": {"api": ["0.2"]}},
          "options": [{"name": n} for n in ("--resources", "--game-dir", "--home", "--width", "--height",
                                            "--fullscreen", "--session-file")]}
PREPARE = {"launch_api": "0.1.1", "minecraft": "26.4.1", "java_major": 25, "schema": 7, "output_version": 6}
BUILD = "nightly-2026-12-23-abcdef1"


@pytest.fixture
def release(hz, monkeypatch):
    """Horizon's newest release, with a client and a preparer that are shell scripts."""
    H, _HM, S = hz
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        for name, answer in (("horizon-client", CLIENT), ("horizon-prepare", PREPARE)):
            script = ("#!/bin/sh\ncase \"$1\" in\n--launch-api) echo '" + json.dumps(answer) + "';;\n"
                      "--check) test -f \"$3/done\";;\n"
                      "--prepare) shift; while [ $# -gt 0 ]; do [ \"$1\" = --output ] && out=\"$2\"; shift; done\n"
                      "  echo '{\"fraction\": 0.5}'; echo '{\"message\": \"half\"}'\n"
                      "  if [ -n \"$BROKEN\" ]; then echo '{\"error\": \"no room\"}'; exit 1; fi\n"
                      "  mkdir -p \"$out\"; echo \"$JAVA_HOME\" > \"$out/done\";;\nesac\n").encode()
            info = tarfile.TarInfo(f"horizon-linux-x86_64/{name}")
            info.size, info.mode = len(script), 0o755
            tar.addfile(info, io.BytesIO(script))
    site = {"archive": packed.getvalue()}
    sums = f"{hashlib.sha256(site['archive']).hexdigest()}  {H.ARCHIVE}\n"
    key, signature = _sign(S, b"\x01" * 32, f"horizon release {BUILD}\n{sums}".encode())
    monkeypatch.setattr(H, "KEYS", (base64.b64encode(key).decode(),))
    site.update(sums=sums, signature=base64.b64encode(signature).decode())
    monkeypatch.setattr(H.net, "get_json", lambda url, **_k: {"name": "Nightly 2026-12-23 · abcdef1", "assets": [
        {"name": n, "browser_download_url": w} for n, w in ((H.ARCHIVE, "archive"), ("SHA256SUMS", "sums"),
                                                            ("SHA256SUMS.v2.sig", "signature"))]})
    monkeypatch.setattr(H.net, "get_text", lambda url, **_k: site[url])

    def fetch(job, *_a, **_k):
        job.dest.parent.mkdir(parents=True, exist_ok=True)
        job.dest.write_bytes(site.get(job.url, b"jar"))
    monkeypatch.setattr(H.net, "fetch", fetch)
    return H, site


def test_a_build_that_horizon_signed_is_installed(release):
    H, _site = release
    assert H.install_build(H.net.Progress()) == BUILD and H.is_installed(BUILD)
    assert H.minecraft_of(BUILD) == "26.4.1" and "--session-file" in H.options_of(BUILD)
    assert [p.name for p in (H.root() / "builds").iterdir()] == [BUILD] and not list(H.root().glob("*.tar.gz"))


@pytest.mark.parametrize("what", ["sums", "signature", "archive", "key"])
def test_a_build_that_is_not_what_horizon_signed_is_refused(release, monkeypatch, what):
    H, site = release
    if what == "sums":
        site["sums"] = site["sums"].replace("a", "b")
    elif what == "signature":
        site["signature"] = base64.b64encode(bytes(64)).decode()
    elif what == "archive":
        site["archive"] += b"!"
    else:
        monkeypatch.setattr(H, "KEYS", H.KEYS[:0] + ("m++JJAsVOqwwVfOArWR4yvwctB7mxJbeapvFs2ZcUfw=",))
    with pytest.raises(H.HorizonError):
        H.install_build(H.net.Progress())
    assert not H.is_installed(BUILD) and not list((H.root() / "builds").glob("*")), "nothing of it is left"


def test_yesterdays_build_cannot_be_passed_off_as_todays(release, monkeypatch):
    """The list is signed for one build by name, so an old one with a hole in it is of no use to anybody."""
    H, _site = release
    found = {**H.newest(), "build": "nightly-2026-12-24-abcdef1"}
    with pytest.raises(H.HorizonError, match="not signed"):
        H.install_build(H.net.Progress(), found)


def _instance(H, folder, **more):
    IM = __import__("playrax_ext_minecraft_java.instances", fromlist=["x"])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "instance.json").write_text(json.dumps({"name": "Rusty", "type": "horizon", "version": "26.4.1",
                                                      "horizon": {"build": BUILD, "minecraft": "26.4.1", **more}}))
    return IM.Instance(folder)


def test_an_instance_follows_the_newest_build_but_does_not_depend_on_it(release, monkeypatch, tmp_path):
    H, _site = release
    inst = _instance(H, tmp_path / "Rusty", build="")
    assert H.settle(inst, H.net.Progress()) == BUILD
    inst.reload()
    assert H.about(inst.config)["build"] == BUILD and inst.describe() == "Horizon · 26.4.1 · 2026-12-23"
    assert inst.loader == ("horizon", BUILD) and inst.modrinth_loaders == []
    asked = []
    monkeypatch.setattr(H, "newest", lambda **_k: asked.append(1) or (_ for _ in ()).throw(H.net.DownloadError("off")))
    assert H.settle(inst, H.net.Progress()) == BUILD and not asked, "it looked a moment ago"
    inst.config["horizon"]["looked"] = 1
    assert H.settle(inst, H.net.Progress()) == BUILD and asked, "no network, and it plays all the same"
    inst.config["horizon"].update(follow=False)
    asked.clear()
    assert H.settle(inst, H.net.Progress()) == BUILD and not asked


def test_its_resources_are_made_once_and_out_of_the_players_own_game(release, monkeypatch, tmp_path):
    H, _site = release
    H.install_build(H.net.Progress())
    monkeypatch.setattr(H.V, "load", lambda mc: {"downloads": {"server": {"url": "server"}}})
    said = []
    progress = H.net.Progress(lambda s: said.append(s[0]))
    monkeypatch.setenv("BROKEN", "1")
    with pytest.raises(H.HorizonError, match="no room"):
        H.prepare(BUILD, tmp_path / "java", progress)
    assert not H.is_prepared(BUILD)
    monkeypatch.delenv("BROKEN")
    out = H.prepare(BUILD, tmp_path / "java", progress)
    assert (out / "done").read_text().strip() == str(tmp_path / "java") and H.is_prepared(BUILD)
    assert any("50%" in text for text in said) and out.name == "26.4.1-7.6"
    monkeypatch.setattr(H, "_follow", lambda *a: pytest.fail("again?"))
    assert H.prepare(BUILD, tmp_path / "java", progress) == out


def test_the_sign_in_is_never_on_the_command_line(release, monkeypatch, tmp_path):
    H, _site = release
    L = __import__("playrax_ext_minecraft_java.launch", fromlist=["x"])
    A = __import__("playrax_ext_minecraft_java.accounts", fromlist=["x"])
    inst = _instance(H, tmp_path / "Rusty", build="")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    with pytest.raises(RuntimeError, match="owns it"):
        L.prepare_job(L.net.Progress(), inst, {"account": "offline"})
    assert not H.is_installed(BUILD), "not even fetched for somebody who cannot play it"

    monkeypatch.setattr(A, "choice", lambda *_a: "someone")
    monkeypatch.setattr(A, "for_launch", lambda *_a: {"id": "ab" * 16, "name": "Alex", "token": "s3cret", "xuid": "9"})
    monkeypatch.setattr(L.I, "install_version", lambda *_a, **_k: {})
    monkeypatch.setattr(H, "is_prepared", lambda build: True)
    inst.config.update(overrideWindow=True, windowWidth=1600, windowHeight=900, launchMaximised=True)
    spec = L.prepare_job(L.net.Progress(), inst, {"downloadWorkers": 2})
    assert "s3cret" not in " ".join(spec.cmd) and "s3cret" not in json.dumps(spec.env)
    session = Path(spec.cmd[spec.cmd.index("--session-file") + 1])
    assert session.stat().st_mode & 0o777 == 0o600
    assert json.loads(session.read_text()) == {"name": "Alex", "uuid": "ab" * 16, "access_token": "s3cret",
                                               "user_type": "msa", "xuid": "9"}
    assert spec.cmd[0].endswith(f"{BUILD}/horizon-client") and "--fullscreen" in spec.cmd
    assert spec.cmd[spec.cmd.index("--width") + 1] == "1600"
    assert spec.cmd[spec.cmd.index("--game-dir") + 1] == str(inst.game_dir)
    L.run_post_exit(spec)
    assert not session.exists(), "gone, also when the game never came to read it"


def test_builds_nobody_plays_go_but_for_the_last_one(hz):
    import os
    H = hz[0]
    for n, name in enumerate(("one", "two", "three", "four")):
        (H.root() / "builds" / name).mkdir(parents=True)
        os.utime(H.root() / "builds" / name, (n + 1, n + 1))
    H.tidy({"four"})
    assert sorted(p.name for p in (H.root() / "builds").iterdir()) == ["four", "three"]


# ── versions ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("version, wants, ok", [
    ("1.4.0", "^1", True), ("2.0.0", "^1", False), ("1.4.0", "1.2", True), ("1.1.0", "1.2", False),
    ("0.3.1", "^0.3", True), ("0.4.0", "^0.3", False), ("0.0.4", "^0.0.3", False), ("1.2.9", "~1.2", True),
    ("1.3.0", "~1.2", False), ("1.5.0", ">=1, <2", True), ("2.0.0", ">=1, <2", False), ("1.0.0", "=1.0.0", True),
    ("1.0.1", "=1.0.0", False), ("9.9.9", "*", True), ("1.2.3", "", True), ("1.2.3-beta.1", "^1.2", True)])
def test_what_a_mod_asks_for_is_read_the_way_cargo_reads_it(hz, version, wants, ok):
    assert hz[1].meets(version, wants) is ok


# ── the list, and the folder ─────────────────────────────────────────────────
@pytest.fixture
def shop(hz, monkeypatch, tmp_path):
    """Horizon's list, the files on it, and an instance on a build that is here."""
    H, HM, _S = hz
    (H.build_dir(BUILD)).mkdir(parents=True)
    (H.build_dir(BUILD) / "playrax.json").write_text(json.dumps({"client": CLIENT, "prepare": PREPARE}))
    inst = _instance(H, tmp_path / "Rusty")
    listed, files, fetched = {"schema": 1, "projects": [], "revoked": []}, {}, []

    def add(name, version="1.0.0", *, kind="mod", game="26.4.1", needs="", says="", **more):
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as zf:
            zf.writestr("horizon-shaders.toml" if kind == "shader" else "horizon-mod.toml",
                        f'id = "{says or name}"\nname = "{name.title()}"\nversion = "{version}"\napi = "0.2"\n'
                        f"[dependencies]\n{needs}\n")
        raw = packed.getvalue()
        file_name = f"{name}-{version}{'.hshader' if kind == 'shader' else '.hmod'}"
        url = f"https://github.com/horizon-rust/horizon-mods/releases/download/{name}-{version}/{file_name}"
        files[url] = raw
        project = next((p for p in listed["projects"] if p["id"] == name), None)
        if project is None:
            project = {"id": name, "kind": kind, "name": name.title(), "summary": f"About {name}", "versions": [],
                       "source": f"https://github.com/me/{name}", "downloads": 1, "categories": ["utility"], **more}
            listed["projects"].append(project)
        project["versions"].insert(0, {"version": version, "game": game, "api": "0.2", "file": {
            "name": file_name, "url": url, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}})
        return project
    monkeypatch.setattr(HM, "index", lambda: listed)

    def download(job, *_a, **_k):
        fetched.append(job.url)
        job.dest.parent.mkdir(parents=True, exist_ok=True)
        job.dest.write_bytes(files[job.url])
    monkeypatch.setattr(HM.net, "download", download)
    return HM, inst, add, HM.HorizonCatalogue(inst, HM.KINDS["mod"]), (listed, files, fetched)


def _queue(shelf, *names):
    return shelf.plan([(Entry(n, n), None) for n in names], Progress())


def test_only_what_runs_here_is_offered(shop):
    HM, _inst, add, shelf, _site = shop
    add("zoom", game="26.3")
    add("fresh")
    add("ancient", game="26.2")
    add("later", api="x")["versions"][0]["api"] = "0.3"
    add("compiled", kind="native-mod")
    add("sunset", kind="shader")
    shown = lambda **f: {e.id for e in shelf.search(Query(filters=f)).entries}                 # noqa: E731
    assert shown() == {"zoom", "fresh"}, "26.3's run on 26.4.1, by Horizon's own word"
    assert shown(which=HM.NATIVE) == {"compiled"}
    page = shelf.open(shelf.search(Query(filters={"which": HM.NATIVE})).entries[0], Query())
    assert page.releases == [] and "compiled together" in page.warning
    assert "Horizon's own launcher" in _queue(shelf, "compiled").problems[0]
    shaders = HM.HorizonCatalogue(shelf.inst, HM.KINDS["shader"])
    assert [e.id for e in shaders.search(Query()).entries] == ["sunset"]


def test_what_a_mod_needs_comes_along_and_all_of_it_is_on(shop):
    HM, inst, add, shelf, (_listed, _files, fetched) = shop
    add("base", "2.0.0")
    add("base", "1.5.0")["versions"].reverse()          # newest first: 2.0.0, then the one that is wanted
    add("minimap", needs='base = "^1"\nextra = { version = "1", optional = true }\nhost = { version = "1", side = "server" }')
    plan = _queue(shelf, "minimap")
    assert [(i.entry.id, i.release.name, i.needed_by) for i in plan.items] == [
        ("minimap", "1.0.0", []), ("base", "1.5.0", ["minimap"])] and not plan.problems
    assert not (inst.game_dir / "horizon-mods").exists()
    (inst.game_dir / HM.SWITCHES).write_text("something.else:1\nmod.other:false\n")
    before = len(fetched)
    shelf.install_all(plan.items, Progress())
    assert len(fetched) == before
    assert sorted(p.name for p in (inst.game_dir / "horizon-mods").glob("*.hmod")) == ["base.hmod", "minimap.hmod"]
    assert (inst.game_dir / HM.SWITCHES).read_text().splitlines()[:2] == ["something.else:1", "mod.other:false"]
    assert HM.switches(inst) == {"other": False, "minimap": True, "base": True}
    assert shelf.installed() == {"base": "1.5.0", "minimap": "1.0.0"}
    shelf.remove(Entry("minimap", "Minimap"))
    assert shelf.installed() == {"base": "1.5.0"} and "minimap" not in HM.switches(inst)


def test_an_update_leaves_a_mod_that_was_off_off(shop):
    HM, inst, add, shelf, _site = shop
    add("zoom")
    shelf.install_all(_queue(shelf, "zoom").items, Progress())
    HM.switch(inst, {"zoom": False})
    assert HM.updates(inst, HM.KINDS["mod"]) == []
    add("zoom", "1.1.0")
    assert [(e.id, have) for e, have in HM.updates(inst, HM.KINDS["mod"])] == [("zoom", "1.0.0")]
    plan = _queue(shelf, "zoom")
    assert plan.items[0].replaces == "1.0.0"
    shelf.install_all(plan.items, Progress())
    assert shelf.installed() == {"zoom": "1.1.0"} and HM.switches(inst) == {"zoom": False}
    add("needs_zoom", needs='zoom = "1"')
    plan = _queue(shelf, "needs_zoom")
    assert "Zoom" in plan.already[0]
    shelf.install_all(plan.items, Progress())
    assert HM.switches(inst) == {"zoom": True, "needs_zoom": True}, "something needs it now"


@pytest.mark.parametrize("harm", ["changed", "says", "elsewhere", "signature"])
def test_a_file_that_is_not_the_one_that_was_reviewed_never_gets_near_the_game(shop, harm):
    HM, inst, add, shelf, (_listed, files, _f) = shop
    project = add("zoom", says="something_else" if harm == "says" else "")
    file = project["versions"][0]["file"]
    if harm == "changed":
        files[file["url"]] = files[file["url"]][:-1] + b"!"
    elif harm == "elsewhere":
        file["url"] = "https://example.org/zoom.hmod"
    elif harm == "signature":
        project["key"] = base64.b64encode(b"Ed" + bytes(8) + bytes(32)).decode()
    with pytest.raises(HM.net.DownloadError):
        _queue(shelf, "zoom")
    assert not (inst.game_dir / "horizon-mods").exists() and not list(shelf._staging.glob("*"))


def test_a_mod_that_was_taken_down_is_refused_and_switched_off(shop):
    HM, inst, add, shelf, (listed, _files, _f) = shop
    add("zoom")
    add("fine")
    shelf.install_all(_queue(shelf, "zoom", "fine").items, Progress())
    listed["revoked"].append({"id": "zoom", "reason": "It read the chat."})
    assert "zoom" not in {e.id for e in shelf.search(Query()).entries}
    assert HM.turn_off_what_was_taken_down(inst) == ["Zoom: It read the chat."]
    assert HM.switches(inst) == {"zoom": False, "fine": True}


# ── the windows ──────────────────────────────────────────────────────────────
def test_its_pages_open_and_switch_mods(shop, qapp, monkeypatch):
    import time
    from types import SimpleNamespace
    HM, inst, add, shelf, _site = shop
    UH = __import__("playrax_ext_minecraft_java.ui_horizon", fromlist=["x"])
    add("zoom")
    shelf.install_all(_queue(shelf, "zoom").items, Progress())
    page = UH.HorizonContentPage(SimpleNamespace(settings={}), inst, HM.KINDS["mod"])
    end = time.time() + 5
    while not page._items and time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)
    row = page.tree.topLevelItem(0)
    assert row.text(0) == "Zoom" and row.text(1) == "1.0.0"
    page._toggle([row])
    assert HM.switches(inst) == {"zoom": False}
    other = inst.game_dir.parent / "dropped.hmod"
    with zipfile.ZipFile(other, "w") as zf:
        zf.writestr("horizon-mod.toml", 'id = "dropped"\nname = "Dropped"\nversion = "1.0.0"\napi = "0.2"\n')
    page._loading = False
    page._copy_in([other])
    assert HM.switches(inst) == {"zoom": False, "dropped": True}
    told = []
    monkeypatch.setattr(UH, "alert", lambda *a, **k: told.append(a[1]))
    (jar := inst.game_dir.parent / "fabric.jar").write_bytes(b"")
    page._copy_in([jar])
    assert told, "a Java mod is of no use to it"


def test_the_extension_does_not_know_a_lookalike(hz):
    """One of them steals passwords, and looks the part."""
    H, HM, _S = hz
    source = "".join(Path(m.__file__).read_text() for m in (H, HM))
    assert "horizonlauncher.net" not in source and H.SITE == "https://playhorizon.dev"
    assert HM._ADDRESS.match("https://github.com/horizon-rust/horizon-mods/releases/download/a-1/a-1.hmod")
    for bad in ("http://github.com/a/b/releases/download/c/d.hmod", "https://github.com.evil.org/a/b/releases/download/c/d",
                "https://github.com/a/b/releases/download/c/../../../d", "https://gitlab.com/a/b/releases/download/c/d"):
        assert not HM._ADDRESS.match(bad), bad


