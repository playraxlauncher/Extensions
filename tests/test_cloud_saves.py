"""Cloud saves of the stores. No cloud is asked here, and no save of anybody's is touched: both sides are folders of the test."""

import importlib
import json
import shutil
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from playrax.api.run import StepError


@pytest.fixture(scope="module")
def saves(manager):
    manager.require("storefronts")
    return importlib.import_module("playrax_ext_storefronts.saves")


class Cloud:
    """A store with one game, and a folder in the place of its cloud. ``breaks`` is how it goes wrong."""

    has_saves, needs_account, account, store_name = True, False, "", "Shop"

    def __init__(self, tmp_path, saves):
        self.folder, self.cloud, self.asked, self.breaks, self.said = tmp_path / "save", tmp_path / "cloud", [], "", []
        self.folder.mkdir()
        self.cloud.mkdir()
        self.place = saves.Place(self.folder)
        stores = {}

        class Kept(dict):
            def peek(self):
                return self

            def edit(self):
                return self

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        def path(*parts):
            out = tmp_path.joinpath("storage", *parts)
            out.parent.mkdir(parents=True, exist_ok=True)
            return out
        self.config, self.entry = {}, {}
        note = lambda name: lambda *a, **_k: self.said.append((name, a[0]))          # noqa: E731
        self.api = SimpleNamespace(storage=SimpleNamespace(store=lambda name: stores.setdefault(name, Kept()), path=path),
                                   ui=SimpleNamespace(toast=note("toast"), notify=note("notify"), withdraw=note("withdraw")), games=SimpleNamespace(find=lambda key: key), process=SimpleNamespace(busy=lambda _g: False))
        self.saves = saves.Saves(self)

    def game(self, key):
        return SimpleNamespace(id=key, title="Willow") if key == "g" else None

    def record(self, key):
        return {"path": "x"} if key == "g" else None

    def launch_entry(self, _key):
        return self.entry

    def _title(self, _key):
        return "Willow"

    def save_places(self, _game, _record):
        return [self.place]

    def save_pull(self, _game, _place, into):
        assert not list(into.iterdir()), "it is only ever given an empty folder"
        self.asked.append("pull")
        if self.breaks == "pull":
            raise StepError("the line was cut")
        shutil.copytree(self.cloud, into, dirs_exist_ok=True)

    def save_push(self, _game, _place, out_of):
        assert out_of != self.folder and self.folder not in out_of.parents, "nor is it shown the real one"
        self.asked.append("push")
        if self.breaks == "push":
            raise StepError("the line was cut")
        shutil.rmtree(self.cloud)
        shutil.copytree(out_of, self.cloud)
        if self.breaks == "half":
            next(self.cloud.rglob("*.sav")).write_text("hal")


@pytest.fixture
def store(tmp_path, saves):
    return Cloud(tmp_path, saves)


def put(folder: Path, **files) -> None:
    for name, words in files.items():
        path = folder / f"{name}.sav"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(words)


def held(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): p.read_text() for p in sorted(folder.rglob("*")) if p.is_file()}


# ── deciding ─────────────────────────────────────────────────────────────────
def test_which_way_it_goes(saves):
    cases = {("a", "a", None): "same", ("a", "a", "b"): "same", ("a", "", None): "push", ("", "a", None): "pull", ("", "a", "a"): "pull", ("a", "b", None): "ask", ("a", "b", "b"): "push", ("a", "b", "a"): "pull", ("a", "b", "c"): "ask", ("a", "", "a"): "ask", ("a", "", "b"): "ask", ("", "", None): "same"}
    for (here, there, last), wanted in cases.items():
        assert saves.decide(here, there, last) == wanted, (here, there, last)


# ── bringing both together ───────────────────────────────────────────────────
def test_a_save_goes_there_and_comes_to_another_computer(store, saves):
    put(store.folder, one="level 3")
    assert store.saves.sync("g") == "push" and held(store.cloud) == {"one.sav": "level 3"}
    assert store.saves.sync("g") == "same"
    put(store.cloud, one="level 9", two="bonus")                  # somebody has played elsewhere
    assert store.saves.sync("g") == "pull" and held(store.folder) == {"one.sav": "level 9", "two.sav": "bonus"}
    put(store.folder, one="level 10")
    (store.folder / "two.sav").unlink()
    assert store.saves.sync("g") == "push" and held(store.cloud) == {"one.sav": "level 10"}, "what was deleted here is gone there as well"


def test_when_both_have_changed_somebody_is_asked_and_nothing_happens_before(store):
    put(store.folder, one="mine")
    put(store.cloud, one="theirs")
    assert store.saves.sync("g") == "ask", "also the very first time"
    assert (held(store.folder), held(store.cloud)) == ({"one.sav": "mine"}, {"one.sav": "theirs"})
    assert store.saves.sync("g", lambda _h, _t: "") == "ask" and held(store.folder) == {"one.sav": "mine"}
    asked = []
    assert store.saves.sync("g", lambda here, there: asked.append((len(here.files), there.size)) or "there") == "pull"
    assert asked == [(1, 6)] and held(store.folder) == {"one.sav": "theirs"}
    path, _at, whose, _size = store.saves.archives("g")[0]
    with zipfile.ZipFile(path) as box:
        assert whose == "here" and box.read("one.sav") == b"mine", "the other one is still there"


def test_an_empty_folder_never_replaces_anything(store):
    put(store.folder, one="level 3")
    store.saves.sync("g")
    shutil.rmtree(store.folder)                                    # a new prefix
    assert store.saves.sync("g") == "pull" and held(store.folder) == {"one.sav": "level 3"}
    shutil.rmtree(store.folder)
    assert store.saves.sync("g", force="here") == "same" and held(store.cloud) == {"one.sav": "level 3"}
    shutil.rmtree(store.cloud)
    store.cloud.mkdir()
    put(store.folder, one="level 4")
    assert store.saves.sync("g", force="there") == "same" and held(store.folder) == {"one.sav": "level 4"}


def test_a_name_in_other_capitals_is_the_same_file(store):
    """The cloud has it from Windows, where that is one name. What had just come was then deleted for not being in the cloud."""
    put(store.folder, Slot="level 3", keep="x")
    put(store.cloud, slot="level 9")
    assert store.saves.sync("g", force="there") == "pull" and held(store.folder) == {"Slot.sav": "level 9"}
    asked = len(store.asked)
    assert store.saves.sync("g") == "same" and store.asked[asked:] == ["pull"], "and that is no change to be sent"
    put(store.folder, Slot="level 10")
    assert store.saves.sync("g") == "push" and held(store.cloud) == {"Slot.sav": "level 10"}


def test_folders_in_other_capitals(store):
    (store.folder / "Profile").mkdir()
    (store.folder / "Profile" / "A.sav").write_text("1")
    (store.cloud / "profile").mkdir()
    (store.cloud / "profile" / "a.sav").write_text("2")
    store.saves.sync("g", force="there")
    assert held(store.folder) == {"Profile/A.sav": "2"}


def test_a_cloud_that_is_suddenly_empty_is_asked_about(store):
    put(store.folder, one="level 3")
    assert store.saves.sync("g") == "push"
    shutil.rmtree(store.cloud)
    store.cloud.mkdir()
    put(store.folder, one="level 4")
    assert store.saves.sync("g") == "ask" and held(store.cloud) == {}
    assert store.saves.sync("g", lambda here, there: "there") == "same" and held(store.folder) == {"one.sav": "level 4"}
    assert store.saves.sync("g", lambda here, there: "here") == "push" and held(store.cloud) == {"one.sav": "level 4"}


def test_an_answer_that_did_not_come_is_asked_for_once_more(store):
    """A tool that ends well without having fetched anything. The save here must not go over the newer one there."""
    put(store.folder, one="level 3")
    put(store.cloud, one="level 9")
    real, times = store.save_pull, []

    def once_silent(game, place, into):
        times.append(1)
        if len(times) > 1:
            real(game, place, into)
    store.save_pull = once_silent
    assert store.saves.sync("g") == "ask" and held(store.cloud) == {"one.sav": "level 9"} and held(store.folder) == {"one.sav": "level 3"}


@pytest.mark.parametrize("how", ["pull", "push", "half"])
def test_a_line_that_is_cut_costs_nothing(store, how):
    put(store.folder, one="level 3")
    store.saves.sync("g")
    put(store.folder, one="level 4")
    store.breaks = how
    with pytest.raises(StepError):
        store.saves.sync("g")
    assert held(store.folder) == {"one.sav": "level 4"} and store.saves.states["g"][0] == "wrong"
    store.breaks = ""
    if how == "half":                                              # what is there now is neither: that is somebody's to say
        assert store.saves.sync("g") == "ask" and store.saves.sync("g", force="here") == "push"
    else:
        assert store.saves.sync("g") == "push", "it is tried again, and is not taken for sent"
    assert held(store.cloud) == {"one.sav": "level 4"}


def test_a_download_that_is_cut_leaves_the_save_alone(store):
    put(store.folder, one="level 3")
    store.saves.sync("g")
    put(store.cloud, one="level 9")
    store.breaks = "pull"
    with pytest.raises(StepError):
        store.saves.sync("g")
    assert held(store.folder) == {"one.sav": "level 3"}


def test_only_what_belongs_to_the_save_is_touched(store, saves):
    store.place = saves.Place(store.folder, only=["*.sav", "profile/"], never=["old.sav"])
    put(store.folder, one="a", old="b")
    (store.folder / "game.exe").write_text("program")
    put(store.cloud, two="c")
    store.saves.sync("g", force="there")
    assert held(store.folder) == {"two.sav": "c", "old.sav": "b", "game.exe": "program"}
    put(store.folder, two="d")
    store.saves.sync("g")
    assert held(store.cloud) == {"two.sav": "d"}


def test_too_much_is_no_save(store, saves, monkeypatch):
    monkeypatch.setattr(saves, "MOST_FILES", 2)
    put(store.folder, a="1", b="2", c="3")
    with pytest.raises(saves.TooMuch):
        store.saves.sync("g")
    assert held(store.cloud) == {}


def test_a_file_that_is_a_way_out_is_not_followed(store, tmp_path):
    (tmp_path / "secret").write_text("nobody's business")
    (store.folder / "link.sav").symlink_to(tmp_path / "secret")
    put(store.folder, one="a")
    store.saves.sync("g")
    assert held(store.cloud) == {"one.sav": "a"}


# ── what was put by ──────────────────────────────────────────────────────────
def test_one_can_be_had_back_and_goes_to_the_cloud(store):
    put(store.folder, one="level 3")
    store.saves.sync("g")
    put(store.folder, one="level 4", two="x")
    store.saves.sync("g")
    old = next(a for a in store.saves.archives("g") if zipfile.ZipFile(a[0]).read("one.sav") == b"level 3")
    store.saves.restore("g", old[0])
    assert held(store.folder) == {"one.sav": "level 3"}
    assert store.saves.sync("g") == "push" and held(store.cloud) == {"one.sav": "level 3"}
    assert any("two.sav" in zipfile.ZipFile(a[0]).namelist() for a in store.saves.archives("g")), "and what was there before is kept too"


def test_only_so_many_are_kept(store, saves):
    for n in range(saves.KEEP + 6):
        put(store.folder, one=f"level {n}")
        store.saves.sync("g")
    assert len(store.saves.archives("g")) == saves.KEEP


def test_an_archive_cannot_write_elsewhere(store, tmp_path):
    put(store.folder, one="a")
    store.saves.sync("g")
    path = store.saves.shelf("g") / "20260101-000000_saves_here-aaaaaaaaaa.zip"
    with zipfile.ZipFile(path, "w") as box:
        box.writestr("../out.sav", "x")
    with pytest.raises(StepError):
        store.saves.restore("g", path)
    assert held(store.folder) == {"one.sav": "a"}


# ── around a game ────────────────────────────────────────────────────────────
def test_nothing_that_goes_wrong_keeps_anybody_from_playing(store):
    put(store.folder, one="a")
    store.breaks = "pull"
    store.saves.before("g", lambda _t: None)
    assert store.said == [("toast", "The saves of Willow could not be synced. It starts with the one on this computer.")]
    store.breaks = ""
    store.config["cloud_saves"] = False
    store.asked.clear()
    store.saves.before("g", lambda _t: None)
    store.saves.after("g", wait=0)
    assert not store.asked
    store.config.clear()
    store.entry = {"cloud_saves": False}
    store.saves.after("g", wait=0)
    assert not store.asked


def test_after_a_game_it_is_sent_or_said(store):
    put(store.folder, one="a")
    store.saves.after("g", wait=0)
    assert held(store.cloud) == {"one.sav": "a"} and store.said[-1][0] == "withdraw"
    asked = len(store.asked)
    store.saves.before("g", lambda _t: None)
    assert len(store.asked) == asked, "only a moment ago"
    put(store.folder, one="b")
    store.breaks = "push"
    store.saves.after("g", wait=0)
    assert store.said[-1] == ("notify", "The save of Willow is not in the cloud")
    store.breaks = ""
    store.saves.catch_up()                                         # the next time Playrax starts
    assert held(store.cloud) == {"one.sav": "b"}
    asked = len(store.asked)
    store.saves.catch_up()
    assert len(store.asked) == asked, "nothing has changed, and nobody is asked"


# ── where the saves are ──────────────────────────────────────────────────────
@pytest.fixture
def prefix(tmp_path):
    user = tmp_path / "compat/pfx/drive_c/users/steamuser"
    for part in ("AppData/Local", "AppData/LocalLow", "AppData/Roaming", "Documents", "Saved Games"):
        (user / part).mkdir(parents=True)
    return user


def test_where_epic_says_they_are(manager, prefix, tmp_path, monkeypatch, saves):
    epic = manager.extensions["epic_games"].instance
    monkeypatch.setattr(type(epic), "home_dir", property(lambda _s: tmp_path / "leg"))
    monkeypatch.setattr(epic, "compat_dir", lambda _g: tmp_path / "compat")
    monkeypatch.setattr(epic, "user", lambda: {"account_id": "me42"})
    (tmp_path / "leg/metadata").mkdir(parents=True)
    (prefix / "AppData/Local/willow").mkdir()
    one, record = SimpleNamespace(id="W", title="Willow"), {"path": str(tmp_path / "game")}

    def places(folder, **more):
        about = {"CloudSaveFolder": {"value": folder}, **{k: {"value": v} for k, v in more.items()}}
        (tmp_path / "leg/metadata/W.json").write_text(json.dumps({"metadata": {"customAttributes": about}}))
        return epic.save_places(one, record)
    found = places("{AppData}/Willow/{EpicID}/Saves", CloudIncludeList="*.sav,Slots/", CloudExcludeList="*.log")[0]
    assert found.folder == prefix / "AppData/Local/willow/me42/Saves", "in the capitals that are on the disk"
    assert found.takes("a/b.sav") and found.takes("Slots/x") and not found.takes("c.log") and not found.takes("d.txt")
    assert places("{UserSavedGames}\\Willow")[0].folder == prefix / "Saved Games/Willow"
    assert places("{AppData}/../Roaming/W")[0].folder == prefix / "AppData/Roaming/W"
    assert places("{InstallDir}/Saved")[0].folder == tmp_path / "game/Saved"
    for no in ("", "{InstallDir}", "{UserDir}/", "{Something}/x", "{AppData}/%x%/y", "/etc"):
        assert places(no) == [], no


def test_where_gog_says_they_are(manager, prefix, tmp_path, monkeypatch, saves):
    gog = manager.extensions["gog"].instance
    monkeypatch.setattr(gog, "compat_dir", lambda _g: tmp_path / "compat")
    game = tmp_path / "game"
    game.mkdir()
    (game / "goggame-7.info").write_text(json.dumps({"clientId": "123"}))
    one, record = SimpleNamespace(id="7", title="Meadow"), {"path": str(game), "platform": "windows"}
    says = {"enabled": True, "locations": [{"name": "saves", "location": "<?SAVED_GAMES?>/Meadow"}, {"name": "odd", "location": "<?NOWHERE?>/x"}, {"name": "all", "location": "<?DOCUMENTS?>"}]}
    asked = []
    monkeypatch.setattr(gog, "_get", lambda address, *_a: asked.append(address) or {"content": {"Windows": {"cloudStorage": says}}})

    def places():
        with gog.api.storage.store("cloud.json").edit() as data:
            data.clear()
        return [(p.name, p.folder) for p in gog.save_places(one, record)]
    assert places() == [("saves", prefix / "Saved Games/Meadow")]
    gog.save_places(one, record)
    assert len(asked) == 1, "it is remembered"
    says = {"enabled": True, "locations": []}
    assert places() == [("__default", prefix / "AppData/Local/GOG.com/Galaxy/Applications/123/Storage/Shared/Files")]
    says = {"enabled": False, "locations": []}
    assert places() == []
    assert gog.save_places(one, {**record, "platform": "linux"}) == []


@pytest.mark.parametrize("name", ["epic_games", "gog"])
def test_a_tool_that_only_mentions_an_error_is_not_believed(manager, name, monkeypatch, tmp_path):
    """Both of them end well when a file did not come."""
    store = manager.extensions[name].instance
    module, said, ran = sys.modules[f"playrax_ext_{name}"], [""], []
    monkeypatch.setattr(store, "ensure_tools", lambda *_a: None)
    monkeypatch.setattr(module.stores, "ask", lambda cmd, *_a, **_k: ran.append([str(c) for c in cmd]) or module.stores.Answer(0, "", said[0]))
    one, place = SimpleNamespace(id="G", title="Willow"), SimpleNamespace(name="saves", folder=tmp_path / "real")
    store.save_pull(one, place, tmp_path)
    store.save_push(one, place, tmp_path)
    assert "--skip-upload" in ran[0] and "--force-upload" in ran[1] and all(str(tmp_path) in cmd and str(tmp_path / "real") not in cmd for cmd in ran)
    said[0] = "[SAVES] INFO: Downloading\n[SAVES] ERROR: Downloading file failed"
    with pytest.raises(StepError, match="Downloading file failed"):
        store.save_pull(one, place, tmp_path)


# ── what is seen ─────────────────────────────────────────────────────────────
def test_the_question_and_the_page(manager, qapp, saves, monkeypatch, tmp_path):
    from playrax.api.ui import button  # noqa: F401 – there has to be an interface
    epic = manager.extensions["epic_games"].instance
    dialogs, pages = importlib.import_module("playrax_ext_storefronts.dialogs"), importlib.import_module("playrax_ext_storefronts.pages")
    one = dialogs.WhichSave(epic, saves.Copy({"a": "1"}, 2000, time.time()), saves.Copy({"a": "2", "b": "3"}, 9000, time.time() - 90000))
    assert one.chosen == ""
    one._take("there")
    assert one.chosen == "there"
    one.deleteLater()
    game = SimpleNamespace(id="W", title="Willow")
    monkeypatch.setattr(epic.api.jobs, "run_async", lambda fn, *a, on_done=None, **_k: on_done([saves.Place(tmp_path)]) if on_done else None)
    place = saves.Place(tmp_path, "epic")
    (tmp_path / "x.sav").write_text("x")
    epic.saves.archive("W", place, tmp_path, saves.look(tmp_path), "here")
    page = pages.SavesPage(epic, game)
    assert page.said.text() == "Not synced yet." and page.list.count() == 1 and not page.shelf.isHidden()
    page._turn(False)
    assert epic.launch_entry("W") == {"cloud_saves": False} and not epic.saves.wanted("W")
    page._turn(True)
    assert "cloud_saves" not in epic.launch_entry("W")
    page.deleteLater()
    shutil.rmtree(epic.saves.shelf("W"))


def test_a_store_says_when_it_has_no_cloud_for_a_game(manager, prefix, tmp_path):
    """Somebody played a game from Epic and could not tell whether its save was with Epic. It has none for that game."""
    import json
    from types import SimpleNamespace
    manager.require("epic_games")
    epic = manager.extensions["epic_games"].instance
    meta = epic.home_dir / "metadata"
    meta.mkdir(parents=True, exist_ok=True)
    for key, said in (("none", {}), ("some", {"CloudSaveFolder": {"value": "{AppData}/Thing"}})):
        (meta / f"{key}.json").write_text(json.dumps({"metadata": {"customAttributes": said}}))
    assert [epic.has_cloud(SimpleNamespace(id=k), {}) for k in ("none", "some", "unknown")] == [False, True, None]
    manager.require("gog")
    gog = manager.extensions["gog"].instance
    assert gog.has_cloud(SimpleNamespace(id="1"), {"platform": "linux", "path": str(tmp_path)}) is False

