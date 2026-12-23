"""osu!, Hytale, Mindustry and Luanti: what is fetched, and where their mods go."""

import json
import zipfile

import pytest

from playrax.api.browser import Entry, Query
from playrax.api.run import Progress, StepError


def _module(name, part=""):
    return __import__(f"playrax_ext_{name}{part}", fromlist=["x"])


@pytest.fixture
def game(manager):
    """The controller of one of them, uninstalled again afterwards."""
    made = []

    def get(name):
        controller = manager.extensions[name].instance.game
        made.append(controller)
        return controller
    yield get
    import shutil
    for controller in made:
        shutil.rmtree(controller.game_folder.root, ignore_errors=True)


# ── osu! ─────────────────────────────────────────────────────────────────────
def test_osu_is_unpacked_and_knows_when_it_is_old(game, monkeypatch):
    osu, O = game("osu"), _module("osu")
    release = {"tag_name": "2026.1.0-lazer", "assets": [
        {"name": "osu.AppImage.zsync"}, {"name": "osu.AppImage", "browser_download_url": "u", "digest": "sha256:ab"}]}
    monkeypatch.setattr(O, "get_json", lambda url: release)
    asked = {}

    def download(url, dest, *_a, checksum=""):
        asked.update(url=url, checksum=checksum)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("image")
        return dest

    def unpacks(cmd, _progress, cwd, **_k):
        (cwd / "squashfs-root").mkdir()
        (cwd / "squashfs-root" / "AppRun").write_text(release["tag_name"])
    monkeypatch.setattr(O, "download", download)
    monkeypatch.setattr(O, "run", unpacks)
    assert not osu.installed()
    osu.install_steps(None)[0].run(Progress())
    assert asked == {"url": "u", "checksum": "ab"} and osu.version() == "2026.1.0" and not osu.update_waiting()
    assert not (osu.game_folder.root / "osu.AppImage").exists(), "180 MB nobody needs again"
    command, env, _cwd = osu.launch_spec()
    assert command == [str(osu.build / "AppRun")] and env == {"OSU_EXTERNAL_UPDATE_PROVIDER": "1"}

    release["tag_name"] = "2026.2.0-lazer"
    assert osu.update_waiting()
    monkeypatch.setattr(O, "run", lambda *a, **k: None)              # an update that goes wrong
    with pytest.raises(StepError):
        osu.update_steps()[0].run(Progress())
    assert (osu.build / "AppRun").read_text() == "2026.1.0-lazer", "costs nothing"


# ── Hytale ───────────────────────────────────────────────────────────────────
def test_the_hytale_launcher_is_checked_and_may_be_run(game, monkeypatch, tmp_path):
    hytale, H = game("hytale"), _module("hytale")
    monkeypatch.setattr(H, "get_json", lambda url: {"version": "1", "download_url": {"linux": {"amd64": {
        "url": "u", "sha256": "cd"}}}})
    seen = []

    def download(url, dest, *_a, checksum=""):
        seen.append(checksum)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as zf:
            zf.writestr("hytale-launcher", "x")
        return dest
    monkeypatch.setattr(H, "download", download)
    hytale.install_steps(None)[0].run(Progress())
    assert hytale.installed() and seen == ["cd"] and hytale.launcher.stat().st_mode & 0o100
    monkeypatch.setattr(H, "get_json", lambda url: {"download_url": {"windows": {}}})
    with pytest.raises(StepError):
        H.newest()
    monkeypatch.setattr(H.ctypes.util, "find_library", lambda name: None)
    assert "webkit2gtk-4.1" in hytale.missing_tools()[0]


# ── Mindustry ────────────────────────────────────────────────────────────────
def _mod(repo, stars, build, java=False, **more):
    return {"repo": repo, "name": repo.split("/")[1], "author": "[red]Me[]", "stars": stars, "hasJava": java,
            "minGameVersion": str(build), "version": "[blue]1.0", "lastUpdated": "2026", "description": "x", **more}


@pytest.fixture
def shelf(game, monkeypatch, tmp_path):
    mindustry, M = game("mindustry"), _module("mindustry", ".mods")
    monkeypatch.setenv("MINDUSTRY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(type(mindustry), "build_number", lambda self: 160)
    mods = [_mod("a/Java", 5, 160, True), _mod("b/Script", 9, 146), _mod("c/OldJava", 50, 146, True),
            _mod("d/Future", 70, 170), _mod("e/Ancient", 90, 105)]

    def fetch(url, dest, **_k):
        if not url.endswith("mods.json"):
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(mods))
        return dest
    monkeypatch.setattr(M, "fetch", fetch)
    return M, M.ModCatalogue(mindustry)


def test_only_mods_the_game_would_load_are_offered(shelf):
    _m, shelf = shelf
    assert [e.title for e in shelf.search(Query(filters={"fits": "yes"})).entries] == ["Script", "Java"]
    assert shelf.search(Query(filters={"fits": ""})).total == 5
    assert shelf.search(Query(filters={"fits": "yes", "kind": "java"})).entries[0].author == "Me"


def test_a_mindustry_mod_goes_where_the_game_would_put_it(shelf, monkeypatch):
    M, shelf = shelf
    asked = []
    monkeypatch.setattr(M, "get_json", lambda url: {"assets": [
        {"name": "x-desktop.jar", "browser_download_url": "desktop"},
        {"name": "dexed-x.jar", "browser_download_url": "dexed"}]})
    monkeypatch.setattr(M, "download", lambda url, dest, *a, **k: (asked.append(url), dest.write_text("m"), dest)[2])
    java, script = (Entry(m["repo"], m["repo"], data=m) for m in shelf._mods()[:2])
    shelf.install(java, None, Progress())
    shelf.install(script, None, Progress())
    assert asked == ["dexed", "https://github.com/b/Script/archive/HEAD.zip"]
    assert sorted(p.name for p in M.mods_folder().iterdir()) == ["aJava.jar", "bScript.zip"]
    assert shelf.installed() == {"a/Java": "1.0", "b/Script": "1.0"}
    (M.mods_folder() / "own.zip").write_text("m")                    # and one put there by hand
    assert [e.title for e in shelf.shelf()].count("own") == 1
    for entry in shelf.shelf():
        shelf.remove(entry)
    assert list(M.mods_folder().iterdir()) == []


def test_the_java_that_comes_along_is_used_first(game, monkeypatch):
    mindustry, M = game("mindustry"), _module("mindustry")
    monkeypatch.setattr(M.shutil, "which", lambda name: "/usr/bin/java")
    monkeypatch.setattr(M, "java_version", lambda java: 11)
    assert mindustry.java() == "" and not mindustry.install_steps(None)[0].skip_if()
    own = mindustry.game_folder.root / "java" / "bin" / "java"
    own.parent.mkdir(parents=True)
    own.touch()
    assert mindustry.java() == str(own) and mindustry.install_steps(None)[0].skip_if()


# ── Luanti ───────────────────────────────────────────────────────────────────
@pytest.fixture
def content(monkeypatch, tmp_path, manager):
    assert manager.extensions["luanti"].instance is not None
    L = _module("luanti", ".content")
    monkeypatch.setattr(L, "user_folder", lambda: tmp_path / "user")
    L._lists.clear()
    mods = [{"author": a, "name": n, "title": n.title(), "type": "mod"} for a, n in
            (("x", "animals"), ("x", "mobs"), ("y", "fork_of_mobs"), ("x", "paths"))]
    needed = {"x/animals": [("mobs", ["z/a_whole_game", "y/fork_of_mobs", "x/mobs"]), ("farming", ["z/a_whole_game"]),
                            ("default", ["z/other"])],
              "x/mobs": [("paths", ["x/paths"])], "x/paths": []}

    def ask(path, **params):
        if path == "packages/":
            return mods if params["type"] == "mod" else []
        package = path.removeprefix("packages/").rsplit("/", 2)[0]
        if path.endswith("releases/"):
            return [{"id": 7, "url": f"/{package}.zip", "sha256": "", "title": "1"}]
        return {package: [{"name": n, "packages": p, "is_optional": False} for n, p in needed.get(package, [])]}
    monkeypatch.setattr(L, "ask", ask)

    def download(url, dest, *_a, **_k):
        with zipfile.ZipFile(dest, "w") as zf:
            name = url.rsplit("/", 1)[1].removesuffix(".zip")
            zf.writestr(f"{name}-main/init.lua", "")
            zf.writestr(f"{name}-main/mod.conf", f"name = {name}\ndescription = About it\nrelease = 1\n")
        return dest
    monkeypatch.setattr(L, "download", download)
    return L, L.ContentCatalogue(), mods, tmp_path / "user"


def test_a_luanti_mod_brings_what_it_needs_unless_a_game_has_it(content):
    L, shelf, mods, user = content
    (user / "games" / "mine" / "mods" / "default").mkdir(parents=True)
    (user / "games" / "mine" / "mods" / "default" / "init.lua").touch()
    notes = shelf.install(Entry("x/animals", "Animals", data=mods[0]), None, Progress())
    assert sorted(p.name for p in (user / "mods").iterdir()) == ["animals", "mobs", "paths"], "the mod, not a fork"
    assert "Mobs, Paths" in notes[0] and "farming" in notes[1] and "default" not in notes[1]


def test_what_is_installed_is_marked_the_way_luanti_marks_it(content):
    L, shelf, mods, user = content
    shelf.install(Entry("x/mobs", "Mobs", data=mods[1]), None, Progress())
    conf = L.read_conf(user / "mods" / "mobs" / "mod.conf")
    assert conf == {"name": "mobs", "description": "About it", "title": "Mobs", "author": "x", "release": "7"}
    assert shelf.installed()["x/mobs"] == "7"
    (user / "mods" / "own").mkdir()
    assert {e.title for e in shelf.shelf()} == {"Mobs", "Paths", "own"}
    shelf.remove(Entry("x/mobs", "Mobs"))
    assert "x/mobs" not in shelf.installed() and (user / "mods" / "own").is_dir()


def test_an_archive_that_is_broken_leaves_the_old_one(content, monkeypatch):
    L, shelf, mods, user = content
    shelf.install(Entry("x/paths", "Paths", data=mods[3]), None, Progress())
    monkeypatch.setattr(L, "download", lambda url, dest, *a, **k: dest.write_text("not a zip"))
    with pytest.raises(Exception):
        shelf.install(Entry("x/paths", "Paths", data=mods[3]), None, Progress())
    assert sorted(p.name for p in (user / "mods").iterdir()) == ["paths"]
    assert (user / "mods" / "paths" / "init.lua").is_file()


# ── Boom Beach ───────────────────────────────────────────────────────────────
def test_boom_beach_says_why_it_will_not_start(game, monkeypatch, tmp_path):
    """Its launcher starts the game and closes; the game's protection stops it, and nothing was ever on screen."""
    boom, B = game("boom_beach"), _module("boom_beach")
    exe = tmp_path / "launcher.exe"
    monkeypatch.setattr(B.G, "launcher_path", lambda: exe)
    asked, answers, played = [], [], []
    monkeypatch.setattr(B.Ask, "confirm", lambda self, title, text, **k: (asked.append(text), answers.pop(0))[1])
    monkeypatch.setattr(type(boom), "play", lambda self, g: played.append(g))

    assert boom.gate() is None and boom.play_state() == "missing"
    answers.append(False)
    assert boom.install_steps(B.Ask(None)) == [] and "protected process" in asked[0]     # before 600 MB, not after

    exe.touch()
    label, explain = boom.gate()
    assert label and "blocked" in boom.status_text()
    answers.append(False)
    explain("game")
    assert played == [] and boom.gate() is not None
    answers.append(True)
    explain("game")
    assert played == ["game"] and boom.gate() is None, "said once; it may start one day"


def test_the_pictures_of_boom_beach_are_its_own(manager):
    images = manager.extensions["boom_beach"].instance.game._games()[0]["images"]
    assert {"hero", "logo", "cover", "icon"} <= set(images)      # none left to be looked up by name
