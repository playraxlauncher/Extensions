import json
import tarfile

import pytest

from conftest import load_extension
from playrax.api.run import Progress, StepError

load_extension("vintage_story")
C = __import__("playrax_ext_vintage_story.core", fromlist=["x"])


def test_custom_data_folder(tmp_path):
    f = C.folders({"dataFolder": str(tmp_path)})
    assert f.versions == tmp_path / "versions" and f.instances == tmp_path / "instances"


def test_required_dotnet(tmp_path):
    (tmp_path / "Vintagestory.runtimeconfig.json").write_text(json.dumps(
        {"runtimeOptions": {"framework": {"name": "Microsoft.NETCore.App", "version": "10.0.0"}}}))
    assert C.required_dotnet(tmp_path) == 10
    assert C.required_dotnet(tmp_path / "missing") == 0


def test_instances_and_compatible_release(tmp_path):
    f = C.folders({"dataFolder": str(tmp_path)})
    inst = C.create_instance(f, "My/World", "1.22.3")
    assert inst.dir.name == "My_World" and inst.mods_dir.is_dir()
    assert [i.name for i in C.list_instances(f)] == ["My/World"]
    mod = {"releases": [{"modversion": "2", "tags": ["1.22.5"]}, {"modversion": "1", "tags": ["1.22.3"]}]}
    assert C.compatible_release(mod, "1.22.3")["modversion"] == "1"
    assert C.compatible_release(mod, "1.22.4")["modversion"] == "2"      # same minor series
    assert C.compatible_release(mod, "1.19.8") is None


# ── fetching, updating and starting ──────────────────────────────────────────


def _version(f, version="1.22.3", dotnet=0):
    folder = f.versions / version
    folder.mkdir(parents=True)
    (folder / "Vintagestory").write_text("")
    if dotnet:
        (folder / "Vintagestory.runtimeconfig.json").write_text(json.dumps(
            {"runtimeOptions": {"framework": {"version": f"{dotnet}.0.0"}}}))
    return folder


@pytest.fixture
def place(tmp_path):
    f = C.folders({"dataFolder": str(tmp_path / "vs")})
    C.ensure(f)
    return f


def test_a_version_is_unpacked_out_of_its_own_folder(place, tmp_path, monkeypatch):
    game = tmp_path / "src" / "vintagestory"
    game.mkdir(parents=True)
    (game / "Vintagestory").write_text("")

    def fetched(url, dest, progress, text, checksum=""):
        with tarfile.open(dest, "w:gz") as tar:
            tar.add(game, "vintagestory")
    monkeypatch.setattr(C, "download", fetched)
    target = C.install_version(place, {"version": "1.22.3", "filename": "vs.tar.gz", "url": "x"}, Progress())
    assert (target / "Vintagestory").exists() and C.installed_versions(place) == ["1.22.3"]
    assert not list(place.downloads.iterdir()) and [p.name for p in place.versions.iterdir()] == ["1.22.3"]


def test_what_has_to_be_downloaded_is_known_before_starting(place, monkeypatch):
    inst = C.create_instance(place, "One", "1.22.3")
    monkeypatch.setattr(C, "dotnet_runtimes", lambda f: {})
    assert C.missing(place, inst, {})
    _version(place, dotnet=10)
    assert C.missing(place, inst, {}), "the game is here and .NET is not"
    assert not C.missing(place, inst, {"autoDownloadDotnet": False})
    with pytest.raises(StepError, match="dotnet-runtime-10"):
        C.command(place, inst, {})
    monkeypatch.setattr(C, "dotnet_runtimes", lambda f: {10: "/net"})
    assert not C.missing(place, inst, {})
    cmd, env, cwd = C.command(place, inst, {})
    assert cmd == [str(place.versions / "1.22.3" / "Vintagestory"), "--dataPath", str(inst.data_path)]
    assert env == {"DOTNET_ROOT": "/net"} and cwd == str(place.versions / "1.22.3")


def _release(name, version):
    return {"filename": name, "mainfile": "https://x", "modidstr": "carry", "modversion": version, "releaseid": 1}


def test_an_update_that_does_not_arrive_costs_nothing(place, monkeypatch):
    """The old one was deleted first, so losing the connection lost the mod."""
    inst = C.create_instance(place, "One", "1.22.3")
    monkeypatch.setattr(C, "download", lambda url, dest, *a, **k: dest.write_text("old"))
    C.install_mod(inst, {"name": "Carry On"}, _release("carry-1.zip", "1"), Progress())

    def broken(*_a, **_k):
        raise StepError("no connection")
    monkeypatch.setattr(C, "download", broken)
    with pytest.raises(StepError):
        C.install_mod(inst, {"name": "Carry On"}, _release("carry-2.zip", "2"), Progress())
    assert [p.name for p in C.installed_mods(inst)] == ["carry-1.zip"]


def test_updating_a_mod_that_is_off_leaves_it_off(place, monkeypatch):
    inst = C.create_instance(place, "One", "1.22.3")
    monkeypatch.setattr(C, "download", lambda url, dest, *a, **k: dest.write_text("x"))
    C.install_mod(inst, {"name": "Carry On"}, _release("carry-1.zip", "1"), Progress())
    C.set_mod_enabled(inst.mods_dir / "carry-1.zip", False)
    C.install_mod(inst, {"name": "Carry On"}, _release("carry-2.zip", "2"), Progress())
    assert [p.name for p in C.installed_mods(inst)] == ["carry-2.zip.disabled"]
    assert list(C.mod_index(inst)) == ["carry-2.zip"]


def test_only_versions_nothing_uses_are_spare(place):
    _version(place, "1.21.0")
    _version(place, "1.22.3")
    C.create_instance(place, "One", "1.22.3")
    assert C.unused_versions(place) == ["1.21.0"]


# ── its windows ──────────────────────────────────────────────────────────────
@pytest.fixture
def windows(manager, place, monkeypatch, qapp):
    ctl = manager.extensions["vintage_story"].instance.controller
    ui = __import__(type(ctl).__module__ + ".ui", fromlist=["x"])
    monkeypatch.setitem(ctl.settings, "dataFolder", str(place.root))
    # Answered on the spot, and never by the internet.
    published = [{"version": "1.23.0", "channel": "stable", "size": "600 MB", "filename": "x"}]

    def now(fn, *args, on_done=None, on_error=None, until=None, **_kw):
        fake = {"available_versions": published, "dotnet_runtimes": {8: "system"}, "search_mods": [MOD],
                "mod_details": MOD}
        on_done(fake[fn.__name__] if fn.__name__ in fake else fn(*args))
    monkeypatch.setattr(ui, "run_async", now)
    return ctl, ui


MOD = {"modid": 1, "name": "Carry On", "author": "copygirl", "downloads": 5, "modidstrs": ["carry"],
       "releases": [{**_release("carry-1.zip", "1"), "tags": ["1.22.3"]}]}


def test_the_editor_offers_versions_that_are_not_here_yet(windows, place):
    ctl, ui = windows
    _version(place)
    inst = C.create_instance(place, "One", "1.22.3")
    dialog = ui.InstanceDialog(ctl, inst)
    versions = [dialog.version.itemData(i) for i in range(dialog.version.count())]
    assert versions == ["1.23.0", "1.22.3"] and dialog.version.currentData() == "1.22.3"
    assert inst.version == "1.22.3", "looking is not choosing"


def test_switching_a_mod_off_in_the_list(windows, place):
    from PySide6.QtCore import Qt
    ctl, ui = windows
    inst = C.create_instance(place, "One", "1.22.3")
    (inst.mods_dir / "carry.zip").write_text("")
    dialog = ui.InstanceDialog(ctl, inst)
    row = dialog.mods.topLevelItem(0)
    row.setCheckState(0, Qt.CheckState.Unchecked)
    assert [p.name for p in C.installed_mods(inst)] == ["carry.zip.disabled"]
    row.setCheckState(0, Qt.CheckState.Checked)
    assert [p.name for p in C.installed_mods(inst)] == ["carry.zip"]


def test_every_window_opens(windows, place, manager):
    ctl, ui = windows
    _version(place, "1.21.0")
    inst = C.create_instance(place, "One", "1.22.3")
    tab = ui.InstancesTab(ctl, None)
    assert "1 instance" in tab.title.text()
    browser = ui.ModBrowser(ctl, inst)
    browser._search()
    assert browser.results.count() == 1 and browser.install.isEnabled()
    assert "Made for" in browser.compat.text()
    new = ui.NewInstanceDialog(ctl)
    assert new.version.currentData() == "1.23.0"
    page = ui.SettingsPage(ctl)
    assert "1.21.0" in page.versions.text() and page.tidy.isEnabled()
    assert [p.name for p in page._spare()] == ["1.21.0"]
