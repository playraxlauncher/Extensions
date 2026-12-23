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
        fake = {"available_versions": published, "dotnet_runtimes": {8: "system"}}
        on_done(fake[fn.__name__] if fn.__name__ in fake else fn(*args))
    monkeypatch.setattr(ui, "run_async", now)
    return ctl, ui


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
    assert "1 instance" in tab.board._title_text
    assert "1.22.3" in tab.board._tiles[inst.id].card.detail
    section = ctl.sections.add("Modded")
    second = C.create_instance(place, "Two", "1.22.3")
    ctl.sections.put(second.id, section)
    tab.board.rebuild()
    assert [view.items for view in tab.board.sections.views] == [[inst.id], [second.id]]
    ctl.sections.put(inst.id, section)
    tab.board.rebuild()
    assert [view.isHidden() for view in tab.board.sections.views] == [True, False], "nothing is ungrouped"
    new = ui.NewInstanceDialog(ctl)
    assert new.version.currentData() == "1.23.0"
    page = ui.SettingsPage(ctl)
    assert "1.21.0" in page.versions.text() and page.tidy.isEnabled()
    assert [p.name for p in page._spare()] == ["1.21.0"]


# ── the mod database ─────────────────────────────────────────────────────────
def _mod(number, name, *, ids=(), downloads=0, **more):
    return {"modid": number, "name": name, "modidstrs": list(ids) or [name.lower().replace(" ", "")], "type": "mod",
            "downloads": downloads, "assetid": number, **more}


@pytest.fixture
def database(place, monkeypatch, manager):
    """The mod site: what it has, and what it has been asked."""
    ctl = manager.extensions["vintage_story"].instance.controller
    catalogue = __import__(type(ctl).__module__ + ".catalogue", fromlist=["x"])
    mods = [_mod(1, "Carry On", downloads=9, tags=["Utility"], side="both"),
            _mod(2, "Salty Carry", downloads=50, side="client"),
            _mod(3, "Primitive Survival", downloads=30, summary="carry water", side="both"),
            _mod(4, "Old Thing", downloads=99), {**_mod(5, "A Tool"), "type": "externaltool"}]
    asked = []

    def answer(url, **params):
        asked.append((url.rsplit("/", 1)[1], params))
        if url.endswith("/gameversions"):
            return {"gameversions": [{"name": v, "tagid": i} for i, v in enumerate(("1.21.6", "1.22.0", "1.22.3"))]}
        if "gameversions[]" in params:
            return {"mods": [m for m in mods if m["modid"] != 4]}
        return {"mods": mods}

    monkeypatch.setattr(catalogue.C, "_get_json", answer)
    catalogue.C._lists.clear()
    inst = catalogue.C.create_instance(place, "One", "1.22.3")
    return catalogue, catalogue.ModCatalogue(place, inst), inst, asked, mods


def _names(shelf, text="", **filters):
    from playrax.api.browser import Query
    filters = {"version": "1.22", **filters}
    return [e.title for e in shelf.search(Query(text, "downloads", filters)).entries]


def test_the_whole_database_is_fetched_once_and_searched_here(database):
    _m, shelf, _inst, asked, _mods = database
    assert _names(shelf) == ["Salty Carry", "Primitive Survival", "Carry On"]      # and no tools
    assert _names(shelf, version="")[0] == "Old Thing"
    for text in ("c", "ca", "car", "carry"):
        _names(shelf, text)
    assert [what for what, _ in asked].count("mods") == 2                          # everything, and what fits
    assert [p["gameversions[]"] for _w, p in asked if p] == [[1, 2]]               # every 1.22, and no 1.21


def test_the_name_somebody_typed_comes_before_what_only_mentions_it(database):
    _m, shelf, *_ = database
    assert _names(shelf, "carry on") == ["Carry On"]
    assert _names(shelf, "carry") == ["Carry On", "Salty Carry", "Primitive Survival"]
    assert _names(shelf, "carry", side="client") == ["Salty Carry"]


def test_an_old_list_is_used_at_once_and_replaced_behind(database, place):
    import os
    import time
    m, shelf, _inst, asked, mods = database
    _names(shelf)
    for path in place.cache.glob("mods-*.json"):
        os.utime(path, (1, 1))
    m.C._lists.clear()                                                             # as after a restart
    mods.append(_mod(6, "Brand New", downloads=1000))
    told = []
    shelf.updated = lambda: told.append(1)
    assert "Brand New" not in _names(shelf)
    end = time.time() + 5
    while not told and time.time() < end:
        time.sleep(0.01)
    time.sleep(0.05)
    assert "Brand New" in _names(shelf)


def test_what_a_mod_needs_comes_along(place, monkeypatch):
    """The game leaves out a mod whose dependency is missing, and says so only in its log."""
    import json
    import zipfile
    inst = C.create_instance(place, "One", "1.22.3")
    shop = {"food": {"cooking": "1.0"}, "cooking": {"game": "1.22.0", "shelves": "*"}, "shelves": {}, "odd": {"gone": ""}}

    def fetch(url, dest, *_a, **_k):
        with zipfile.ZipFile(dest, "w") as zf:
            zf.writestr("modinfo.json", json.dumps({"modid": url, "name": url.title(), "version": "1",
                                                    "dependencies": shop[url]}))
    monkeypatch.setattr(C, "download", fetch)
    monkeypatch.setattr(C, "mod_details", lambda modid: {"name": modid.title(), "modid": modid, "releases": [
        {**_release(f"{modid}.zip", "1"), "modidstr": modid, "mainfile": modid, "tags": ["1.22.3"]}]}
        if modid in shop else {})
    for name in ("food", "odd"):
        mod = C.mod_details(name)
        C.install_mod(inst, mod, mod["releases"][0], Progress())
    came, problems = C.install_needed(inst, Progress())
    assert came == ["Cooking", "Shelves"]
    assert len(problems) == 1 and "gone" in problems[0]
    assert sorted(C.installed_by_id(inst)) == ["cooking", "food", "odd", "shelves"]
    C.remove_mod(inst, inst.mods_dir / "food.zip")
    assert "food.zip" not in C.mod_index(inst) and not (inst.mods_dir / "food.zip").exists()


@pytest.fixture
def shop(database, monkeypatch):
    """Mods that need each other, and what was downloaded of them."""
    import json
    import zipfile
    catalogue, shelf, inst, _asked, mods = database
    core, known, fetched = catalogue.C, {}, []

    def add(number, name, version="1.0", tags=("1.22.3",), **needs):
        mod = known.setdefault(name, {"modid": number, "name": name.title(), "releases": []})
        mod["releases"].insert(0, {"modversion": version, "filename": f"{name}-{version}.zip", "tags": list(tags),
                                   "mainfile": f"{name} {version}", "modidstr": name, "releaseid": number * 100
                                   + len(mod["releases"]), "needs": needs})
        if all(m["modid"] != number for m in mods):
            mods.append(_mod(number, name.title(), ids=[name]))

    def download(url, dest, *_a, **_k):
        fetched.append(url)
        name, version = url.split(" ")
        release = next(r for r in known[name]["releases"] if r["modversion"] == version)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as zf:
            zf.writestr("modinfo.json", json.dumps({"modid": name, "name": name.title(), "version": version,
                                                    "dependencies": release["needs"]}))
        return dest
    monkeypatch.setattr(core, "download", download)
    monkeypatch.setattr(core, "mod_details", lambda modid: next(
        (m for name, m in known.items() if str(modid) in (name, str(m["modid"]))), {}))
    return core, shelf, inst, add, fetched


def _queue(shelf, *numbers):
    from playrax.api.browser import Entry
    return shelf.plan([(Entry(str(n), str(n)), None) for n in numbers], Progress())


def test_a_queue_of_mods_is_worked_out_as_one_before_anything_is_installed(shop):
    core, shelf, inst, add, fetched = shop
    add(10, "food", cooking="1.0")
    add(11, "cooking", game="1.22.0", shelves="*")
    add(12, "shelves")
    add(13, "decor", shelves="1.0")
    plan = _queue(shelf, 10, 13)
    assert [(i.entry.title, i.needed_by) for i in plan.items] == [
        ("Food", []), ("Decor", []), ("Cooking", ["10"]), ("Shelves", ["13", "11"])]
    assert not plan.problems and core.installed_mods(inst) == []
    before = len(fetched)
    shelf.install_all(plan.items, Progress())
    assert len(fetched) == before, "they were here already"
    assert sorted(core.installed_by_id(inst)) == ["cooking", "decor", "food", "shelves"]
    assert not (shelf.folders.cache / "queue").exists()


def test_a_needed_mod_that_is_too_old_or_off_is_seen_to(shop):
    core, shelf, inst, add, _fetched = shop
    add(10, "food", cooking="2.0", shelves="")
    add(11, "cooking", "1.0")
    add(12, "shelves")
    shelf.install_all(_queue(shelf, 11, 12).items, Progress())
    core.set_mod_enabled(core.installed_by_id(inst)["shelves"]["path"], False)
    assert "Cooking 2.0" in _queue(shelf, 10).problems[0], "there is no newer one"
    add(11, "cooking", "2.1")
    plan = _queue(shelf, 10)
    assert [(i.entry.title, i.replaces) for i in plan.items] == [("Food", ""), ("Cooking", "1.0")]
    assert "Shelves" in plan.already[0] and not plan.problems
    shelf.install_all(plan.items, Progress())
    there = core.installed_by_id(inst)
    assert there["cooking"]["version"] == "2.1" and not there["shelves"]["path"].name.endswith(core.OFF)
    assert len(core.installed_mods(inst)) == 3


def test_what_cannot_work_is_said_before_it_is_installed(shop):
    _core, shelf, _inst, add, _fetched = shop
    add(10, "food", gone="1.0", game="1.22.9")
    add(11, "ancient", tags=("1.18.0",))
    said = " ".join(_queue(shelf, 10, 11).problems)
    assert "needs gone" in said and "1.22.9 or newer" in said and "Ancient has no release" in said


def test_only_updates_that_run_here_are_offered(place, monkeypatch):
    inst = C.create_instance(place, "One", "1.22.3")
    monkeypatch.setattr(C, "download", lambda url, dest, *a, **k: dest.write_text("x"))
    for name in ("a", "b"):
        C.install_mod(inst, {"name": name.upper()}, {**_release(f"{name}.zip", "1.0"), "modidstr": name}, Progress())
    monkeypatch.setattr(C, "_get_json", lambda url, **p: {"updates": {"a": {}, "b": {}}})
    newer = {"a": ["1.23.0"], "b": ["1.22.3"]}
    monkeypatch.setattr(C, "mod_details", lambda modid: {"name": modid, "releases": [
        {**_release("n.zip", "2.0"), "tags": newer[modid]}, {**_release("o.zip", "1.0"), "tags": ["1.22.3"]}]})
    assert [(u["name"], u["release"]["modversion"]) for u in C.mod_updates(inst)] == [("B", "2.0")]
