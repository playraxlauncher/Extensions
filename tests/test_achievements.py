"""Achievements: reading the emulator's files, and deciding what is new.

Both save formats are checked against files laid out the way the emulators lay
them out, inside a prefix structured the way a prefix is. The comparison gets
the most attention: announcing somebody's entire back catalogue the first time
the extension runs is the obvious way to get this wrong.
"""

from __future__ import annotations

import json
import pathlib
import time
from types import SimpleNamespace

import pytest


@pytest.fixture(scope="module")
def ach(manager):
    """The extension's module, through the real manager."""
    return manager.require("achievements")


@pytest.fixture
def prefix(tmp_path):
    """A Proton prefix with a Goldberg save folder in it."""
    root = tmp_path / "compatdata" / "480" / "pfx"
    save = root / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "GSE Saves" / "480"
    save.mkdir(parents=True)
    return root, save


# ── Goldberg's JSON ──────────────────────────────────────────────────────────
def test_goldbergs_json_is_read(ach, prefix):
    _, save = prefix
    (save / "achievements.json").write_text(json.dumps({
        "ACH_WIN": {"earned": True, "earned_time": 1700000000},
        "ACH_LOSE": {"earned": False, "earned_time": 0},
        "ACH_COUNT": {"earned": False, "progress": 47, "max_progress": 100},
    }))
    data = ach.sources.read(save / "achievements.json")
    assert data["ACH_WIN"].earned and data["ACH_WIN"].earned_at == 1700000000
    assert not data["ACH_LOSE"].earned
    # A counter part-way along is neither earned nor nothing.
    assert data["ACH_COUNT"].partial and data["ACH_COUNT"].fraction == pytest.approx(0.47)


def test_earned_written_as_a_number_is_still_a_yes(ach, prefix):
    """Some builds write 1 and 0 rather than true and false."""
    _, save = prefix
    (save / "achievements.json").write_text(json.dumps({
        "A": {"earned": 1}, "B": {"earned": 0}}))
    data = ach.sources.read(save / "achievements.json")
    assert data["A"].earned and not data["B"].earned


def test_a_half_written_file_is_not_an_error(ach, prefix):
    """The game may be saving at the moment we look. That is ordinary."""
    _, save = prefix
    (save / "achievements.json").write_text('{"ACH_WIN": {"earned": tr')
    assert ach.sources.read(save / "achievements.json") == {}


# ── CODEX and RUNE's INI ─────────────────────────────────────────────────────
def test_the_ini_format_is_read_and_its_header_is_not_an_achievement(ach, tmp_path):
    """``[SteamAchievements]`` is the file's header, not an achievement.

    Counted as one, it shows up in the list as a locked achievement that can
    never unlock.
    """
    path = tmp_path / "achievements.ini"
    path.write_text(
        "[SteamAchievements]\nCount=2\n\n"
        "[ACH_WIN]\nAchieved=1\nUnlockTime=1700000000\n\n"
        "[ACH_COUNT]\nAchieved=0\nCurProgress=47\nMaxProgress=100\n")
    data = ach.sources.read(path)
    assert set(data) == {"ACH_WIN", "ACH_COUNT"}
    assert data["ACH_WIN"].earned and data["ACH_WIN"].earned_at == 1700000000
    assert data["ACH_COUNT"].progress == 47 and data["ACH_COUNT"].target == 100


# ── finding the file ─────────────────────────────────────────────────────────
def test_a_save_folder_is_found_inside_a_prefix(ach, prefix):
    root, save = prefix
    (save / "achievements.json").write_text("{}")
    found = ach.sources.find_in_prefix(root, "480")
    assert len(found) == 1
    assert found[0].appid == "480" and found[0].emulator == "Goldberg / GSE"


def test_a_prefix_is_accepted_with_or_without_its_pfx_folder(ach, prefix):
    root, save = prefix
    (save / "achievements.json").write_text("{}")
    # compatdata/480 rather than compatdata/480/pfx — both are handed around.
    assert ach.sources.find_in_prefix(root.parent, "480")


def test_another_games_save_folder_is_not_picked_up(ach, prefix):
    root, save = prefix
    (save / "achievements.json").write_text("{}")
    other = save.parent / "730"
    other.mkdir()
    (other / "achievements.json").write_text("{}")
    assert [f.appid for f in ach.sources.find_in_prefix(root, "480")] == ["480"]
    # And without an appid, both are found.
    assert len(ach.sources.find_in_prefix(root)) == 2


def test_folders_that_are_not_app_ids_are_ignored(ach, prefix):
    root, save = prefix
    (save / "achievements.json").write_text("{}")
    junk = save.parent / "settings"
    junk.mkdir()
    (junk / "achievements.json").write_text("{}")
    assert [f.appid for f in ach.sources.find_in_prefix(root)] == ["480"]


def test_the_newest_file_wins_when_a_game_has_two(ach, tmp_path):
    """A game played under two emulators: the one being used is the newer."""
    root = tmp_path / "pfx"
    old = root / "drive_c" / "users" / "Public" / "Documents" / "Steam" / "CODEX" / "480"
    new = root / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "GSE Saves" / "480"
    for folder, name in ((old, "achievements.ini"), (new, "achievements.json")):
        folder.mkdir(parents=True)
        (folder / name).write_text("{}" if name.endswith("json") else "[A]\nAchieved=1\n")
    import os
    os.utime(old / "achievements.ini", (1, 1))
    os.utime(new / "achievements.json", (time.time(), time.time()))

    found = ach.sources.find_in_prefix(root, "480")
    assert len(found) == 2
    assert ach.sources.newest(found).emulator == "Goldberg / GSE"


# ── what counts as new, which is the part worth getting right ────────────────
def test_the_first_reading_announces_nothing(ach):
    """Switching the extension on must not replay a year of achievements."""
    now = {"A": ach.sources.Unlocked("A", earned=True, earned_at=5),
           "B": ach.sources.Unlocked("B", earned=True, earned_at=6)}
    change = ach.sources.compare({}, now)
    assert not change.any


def test_a_newly_earned_achievement_is_reported(ach):
    before = {"A": ach.sources.Unlocked("A", earned=False)}
    after = {"A": ach.sources.Unlocked("A", earned=True, earned_at=99)}
    change = ach.sources.compare(before, after)
    assert [e.key for e in change.unlocked] == ["A"]


def test_an_achievement_that_was_already_earned_is_not_reported_again(ach):
    before = {"A": ach.sources.Unlocked("A", earned=True, earned_at=5)}
    after = {"A": ach.sources.Unlocked("A", earned=True, earned_at=5)}
    assert not ach.sources.compare(before, after).any


def test_progress_moving_is_reported_separately_from_unlocking(ach):
    before = {"A": ach.sources.Unlocked("A", progress=10, target=100)}
    after = {"A": ach.sources.Unlocked("A", progress=20, target=100)}
    change = ach.sources.compare(before, after)
    assert not change.unlocked and [e.key for e in change.progressed] == ["A"]


def test_several_unlocks_come_back_in_the_order_they_happened(ach):
    before = {"A": ach.sources.Unlocked("A"), "B": ach.sources.Unlocked("B")}
    after = {"A": ach.sources.Unlocked("A", earned=True, earned_at=200),
             "B": ach.sources.Unlocked("B", earned=True, earned_at=100)}
    change = ach.sources.compare(before, after)
    assert [e.key for e in change.unlocked] == ["B", "A"]


def test_an_achievement_appearing_for_the_first_time_already_earned_counts(ach):
    """A game patched to add achievements writes keys that were not there."""
    before = {"A": ach.sources.Unlocked("A", earned=True, earned_at=1)}
    after = {**before, "NEW": ach.sources.Unlocked("NEW", earned=True, earned_at=2)}
    assert [e.key for e in ach.sources.compare(before, after).unlocked] == ["NEW"]


# ── the readable half, from Steam ────────────────────────────────────────────
STEAM_ANSWER = {
    "response": {"achievements": [
        {"internal_name": "ACH_WIN", "localized_name": "Winner",
         "localized_desc": "Win a game.", "icon": "win.jpg", "icon_gray": "win_bw.jpg",
         "hidden": False, "player_percent_unlocked": "0.4"},
        {"internal_name": "ACH_COUNT", "localized_name": "Centurion",
         "localized_desc": "Win 100.", "icon": "c.jpg", "hidden": True,
         "player_percent_unlocked": "31.5", "max_progress_int": 100},
    ]}
}


def test_steams_answer_is_turned_into_definitions(ach):
    found = ach.schema.parse("480", STEAM_ANSWER)
    assert len(found) == 2
    win = found.get("ACH_WIN")
    assert win.name == "Winner" and win.description == "Win a game."
    assert win.percent == pytest.approx(0.4)
    assert found.get("ACH_COUNT").target == 100 and found.get("ACH_COUNT").hidden


def test_rarity_is_a_word_for_the_number(ach):
    make = lambda pct: ach.schema.Definition(key="x", percent=pct)
    assert make(0.4).rarity == "ultra rare"
    assert make(3.0).rarity == "very rare"
    assert make(12.0).rarity == "rare"
    assert make(30.0).rarity == "uncommon"
    assert make(80.0).rarity == "common"
    # Steam not saying is not the same as common.
    assert make(None).rarity == ""


def test_an_achievement_steam_does_not_list_still_gets_shown(ach):
    """Dropping it would silently lose an achievement the player has."""
    found = ach.schema.parse("480", STEAM_ANSWER)
    stand_in = found.get("ACH_MYSTERY")
    assert stand_in.key == "ACH_MYSTERY" and stand_in.label == "ACH_MYSTERY"


def test_a_game_with_no_achievements_is_an_error_not_an_empty_schema(ach):
    with pytest.raises(ach.schema.SchemaError):
        ach.schema.parse("480", {"response": {}})


def test_a_schema_survives_being_written_and_read_back(ach, tmp_path):
    found = ach.schema.parse("480", STEAM_ANSWER)
    ach.schema.save_cached(tmp_path, found)
    again = ach.schema.load_cached(tmp_path, "480")
    assert again is not None and len(again) == 2
    assert again.get("ACH_WIN").name == "Winner"
    assert again.get("ACH_COUNT").hidden


def test_an_old_cache_is_still_used_and_says_it_is_old(ach, tmp_path):
    """Last week's rarity beats an empty column while the page waits for Steam."""
    found = ach.schema.parse("480", STEAM_ANSWER)
    found.fetched_at = 1.0
    ach.schema.save_cached(tmp_path, found)
    again = ach.schema.load_cached(tmp_path, "480")
    assert again is not None and again.get("ACH_WIN").percent == pytest.approx(0.4)
    assert again.stale
    fresh = ach.schema.parse("480", STEAM_ANSWER)
    ach.schema.save_cached(tmp_path, fresh)
    assert not ach.schema.load_cached(tmp_path, "480").stale


def test_a_game_steam_knows_nothing_about_is_not_asked_again_at_once(ach, tmp_path):
    assert not ach.schema.recently_missed(tmp_path, "480")
    ach.schema.remember_miss(tmp_path, "480")
    assert ach.schema.recently_missed(tmp_path, "480")
    # And a successful fetch clears it.
    ach.schema.save_cached(tmp_path, ach.schema.parse("480", STEAM_ANSWER))
    assert not ach.schema.recently_missed(tmp_path, "480")


def test_the_icon_url_points_at_steams_cdn(ach):
    definition = ach.schema.Definition(key="x", icon="win.jpg", icon_locked="win_bw.jpg")
    assert definition.icon_url("480").endswith("/apps/480/win.jpg")
    assert definition.icon_url("480", locked=True).endswith("/apps/480/win_bw.jpg")


# ── how it presents itself ───────────────────────────────────────────────────
def test_it_offers_a_tab_and_an_overlay(ach, manager):
    tabs = [e.value for e in manager.registry.get("game_tabs") if e.owner == "achievements"]
    assert [t.title for t in tabs] == ["Achievements"]
    # The pop-up has to be an overlay: it must appear over whatever screen the
    # user is on, not only on the game's page.
    overlays = [e.value for e in manager.registry.get("overlays") if e.owner == "achievements"]
    assert len(overlays) == 1


def test_a_non_steam_game_is_found_by_its_prefix_not_by_an_app_id(ach, manager, tmp_path,
                                                                 monkeypatch):
    """The whole point, and what was broken.

    A game that is not on Steam has no app id anywhere in the library. The
    emulator still names its save folder after whatever id the game was
    patched to use, so the link has to be the prefix — not an id the library
    does not have.
    """
    prefix = tmp_path / "My Game" / "pfx"
    save = prefix / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "GSE Saves" / "501300"
    save.mkdir(parents=True)
    (save / "achievements.json").write_text(json.dumps({
        "AllStories": {"earned": True, "earned_time": 1780934178},
        "EfficientOwl": {"earned": False},
    }))

    extension = _instance()
    game = _game("My Game")
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: prefix)
    extension.forget()

    # No app id in the library at all...
    assert extension.api.metadata.steam_appid(game) == ""
    # ...but the save folder names one, and that is the one used.
    assert extension.appid_of(game) == "501300"
    assert extension.handles(game) is True

    schema, states, where = extension.state_for(game)
    assert where == "Goldberg / GSE"
    assert states["AllStories"].earned and not states["EfficientOwl"].earned


def test_a_game_with_no_prefix_and_no_app_id_gets_no_tab(ach, manager, monkeypatch):
    extension = _instance()
    game = _game("Bare")
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: None)
    monkeypatch.setattr(extension.api.library, "prefixes", list)
    extension.forget()
    assert extension.handles(game) is False


def test_the_app_id_from_the_folder_beats_the_one_in_the_library(ach, manager, tmp_path,
                                                                monkeypatch):
    """An emulator writes whatever id the game was patched to use.

    Steam's achievement list has to be looked up by *that* id, or the names
    do not match the keys in the file.
    """
    prefix = tmp_path / "Patched" / "pfx"
    save = prefix / "drive_c" / "users" / "Public" / "Documents" / "Steam" / "RUNE" / "1229490"
    save.mkdir(parents=True)
    (save / "achievements.ini").write_text("[SteamAchievements]\nCount=0\n")

    extension = _instance()
    game = _game("Patched", appid="999", steam=True)
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: prefix)
    extension.forget()
    # Playrax would say 999; the folder says what the game was patched to use.
    assert extension.api.metadata.steam_appid(game) == "999"
    assert extension.appid_of(game) == "1229490"


@pytest.fixture
def steam_game(ach, manager, monkeypatch, tmp_path):
    """The extension and a Steam game nothing is known about, with nobody to ask."""
    extension = _instance()
    game = _game("Spacewar", appid="480", steam=True)
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: None)
    monkeypatch.setattr(extension.api.library, "prefixes", list)
    monkeypatch.setattr(extension, "steam_stats", lambda: (None, ""))
    monkeypatch.setattr(type(extension.api.storage), "dir", property(lambda self: tmp_path))
    monkeypatch.setattr(extension, "run_async", lambda *a, **k: None)
    monkeypatch.setattr(ach.schema, "fetch", lambda appid: (_ for _ in ()).throw(ach.schema.SchemaError("no network")))
    for held in (extension._schemas, extension._asked, extension._icon_failed, extension._told_steam):
        held.clear()
    extension._fetching.clear()
    extension.forget()
    yield extension, game
    extension._schemas.clear()
    extension.forget()


def test_a_steam_game_has_a_tab_once_it_is_known_to_have_achievements(ach, steam_game, monkeypatch):
    """Every Steam game had the button, whether or not there was anything behind it."""
    extension, game = steam_game
    assert extension.handles(game) is False, "nobody knows of any yet"
    changed = []
    monkeypatch.setattr(extension.api.ui, "tabs_changed", lambda: changed.append(1), raising=False)
    monkeypatch.setattr(ach.schema, "fetch", lambda appid: ach.schema.parse(appid, STEAM_ANSWER))
    (tmp := extension.api.storage.dir / "schema-480.miss").unlink(missing_ok=True)
    assert not tmp.exists()
    extension._fetching.clear()             # the question run_async was never put to
    extension._looked(game, extension._look(game))
    assert extension.handles(game) is True and changed == [1]
    schema, states, where = extension.state_for(game)
    assert len(schema) == 2 and states == {} and where == "Steam", "all of it still to do"


def test_a_game_steam_says_has_none_gets_no_tab(ach, steam_game, monkeypatch):
    extension, game = steam_game

    def none(appid):
        raise ach.schema.NoAchievements("none")
    monkeypatch.setattr(ach.schema, "fetch", none)
    extension._looked(game, extension._look(game))
    assert extension._index[game.id]["total"] == 0 and extension.handles(game) is False
    assert ach.schema.recently_missed(extension.api.storage.dir, "480")


def test_not_being_able_to_ask_is_not_the_same_as_there_being_none(ach, steam_game):
    extension, game = steam_game
    extension._looked(game, extension._look(game))
    assert extension._index[game.id]["total"] is None, "it is asked about again"
    miss = extension.api.storage.dir / "schema-480.miss"
    import os
    import time
    then = time.time() - ach.schema.RETRY_AGE - 5
    os.utime(miss, (then, then))
    assert not ach.schema.recently_missed(extension.api.storage.dir, "480")
    ach.schema.remember_miss(extension.api.storage.dir, "480")
    os.utime(miss, (then, then))
    assert ach.schema.recently_missed(extension.api.storage.dir, "480")


def test_what_was_read_is_kept_until_a_file_behind_it_changes(ach, manager, tmp_path, monkeypatch):
    prefix = tmp_path / "Kept" / "pfx"
    save = prefix / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "GSE Saves" / "501301"
    save.mkdir(parents=True)
    file = save / "achievements.json"
    file.write_text(json.dumps({"One": {"earned": True, "earned_time": 1780934178}}))
    extension = _instance()
    game = _game("Kept Game")
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: prefix)
    monkeypatch.setattr(extension, "run_async", lambda *a, **k: None)
    extension.forget()
    first = extension.state_for(game)
    assert extension.state_for(game) is first
    stamp = extension.stamp(game)
    file.write_text(json.dumps({"One": {"earned": True}, "Two": {"earned": True}}))
    assert extension.stamp(game) != stamp
    again = extension.state_for(game)
    assert again is not first and set(again[1]) == {"One", "Two"}


def test_a_picture_that_could_not_be_fetched_is_tried_again(ach, steam_game, monkeypatch):
    """One bad moment and it stayed blank until Playrax was restarted."""
    extension, _game_ = steam_game
    monkeypatch.setattr(extension, "_icon_timer", type("T", (), {"isActive": lambda s: True})())
    monkeypatch.setattr(ach.schema, "cached_icon", lambda *a, **k: None)
    key = ("480", "win.jpg")
    for attempt in range(extension.TRIES):
        extension._want_icon(*key)
        assert extension._icon_queue == [key], attempt
        extension._icon_queue.clear()
        extension._fetch_icons([key])
    extension._want_icon(*key)
    assert extension._icon_queue == [], "enough for now"
    extension._appids[_game_.id] = "480"
    extension.opened(_game_)
    extension._want_icon(*key)
    assert extension._icon_queue == [key], "opening the page is another chance"
    extension._icon_queue.clear()
    extension._icon_wanted.clear()


def test_steam_taking_its_time_does_not_put_the_switch_back(ach, steam_game):
    import time
    extension, game = steam_game
    extension._schemas["480"] = ach.schema.parse("480", STEAM_ANSWER)
    extension._schemas["480"].fetched_at = time.time()
    extension._told_steam[game.id, "ACH_WIN"] = (True, time.monotonic() + 20)
    assert extension.state_for(game)[1]["ACH_WIN"].earned
    extension._told_steam[game.id, "ACH_WIN"] = (True, time.monotonic() - 1)
    assert "ACH_WIN" not in extension.state_for(game)[1], "after that its own file is what counts"


# ── achievements in sets ─────────────────────────────────────────────────────
DIVIDED = {"response": {
    "groups": [{"groupid": 0, "localized_name": "", "dlcappid": 0, "ispublic": True},
               {"groupid": 2, "localized_name": "Second Pack", "dlcappid": 902, "order": 2, "ispublic": True},
               {"groupid": 1, "localized_name": "First Pack", "dlcappid": 901, "order": 1, "ispublic": True},
               {"groupid": 3, "localized_name": "Unfinished", "dlcappid": 903, "order": 0, "ispublic": True,
                "developeronly": True},
               {"groupid": 4, "localized_name": "Last Summer", "order": 0, "ispublic": True, "archived": True}],
    "achievements": [
        {"internal_name": key, "localized_name": key.title(), "groupid": group, "player_percent_unlocked": "10"}
        for key, group in (("base_a", 0), ("base_b", 0), ("second", 2), ("first", 1), ("early", 3), ("summer", 4))]}}


def test_achievements_come_in_the_sets_steam_puts_them_in(ach, tmp_path):
    schema = ach.schema.parse("1", DIVIDED)
    ach.schema.save_cached(tmp_path, schema)
    for found in (schema, ach.schema.load_cached(tmp_path, "1")):
        assert [(group.name, sorted(keys)) for group, keys in found.sets()] == [
            ("", ["base_a", "base_b", "early"]), ("First Pack", ["first"]), ("Second Pack", ["second"]),
            ("Last Summer", ["summer"])]
        assert found.groups[1].dlc == "901"
    assert schema.same_as(ach.schema.load_cached(tmp_path, "1"))


def test_a_list_kept_from_before_there_were_sets_is_asked_for_again(ach, tmp_path):
    ach.schema.save_cached(tmp_path, ach.schema.parse("480", STEAM_ANSWER))
    path = tmp_path / "schema-480.json"
    old = json.loads(path.read_text())
    del old["format"], old["groups"]
    path.write_text(json.dumps(old))
    found = ach.schema.load_cached(tmp_path, "480")
    assert len(found) == 2 and found.stale


def test_every_set_is_a_section_with_its_own_count(ach):
    schema = ach.schema.parse("1", DIVIDED)
    keys = sorted(schema.entries) + ["unlisted"]
    states = {k: ach.sources.Unlocked(key=k, earned=True) for k in ("base_b", "first")}
    found = ach.page.sections_for("progress", schema, states, keys, ["base_b", "first"])
    assert [(s.title, s.done, len(s.keys)) for s in found] == [
        ("Base game", 1, 4), ("First Pack", 1, 1), ("Second Pack", 0, 1), ("Last Summer", 0, 1)]
    assert found[0].keys[-1] == "base_b", "what is left to do still comes first"
    plain = ach.schema.parse("480", STEAM_ANSWER)
    assert [s.title for s in ach.page.sections_for("progress", plain, {}, list(plain.entries), [])] == [
        "locked", "unlocked"], "a game with one set looks as it did"


def test_steams_own_file_says_which_set_and_when(ach, tmp_path):
    def text(value):
        return value.encode() + b"\0"

    def string(key, value):
        return b"\x01" + text(key) + text(value)

    def number(key, value):
        import struct
        return b"\x02" + text(key) + struct.pack("<i", value)

    def block(key, *inside):
        return b"\x00" + text(key) + b"".join(inside) + b"\x08"

    schema = block("77", block("stats", block("1", string("type", "ACHIEVEMENTS"), block(
        "bits", block("0", string("name", "BASE")), block("1", string("name", "MORE"), number("groupid", 1))))),
        block("groups", block("1", block("name", string("english", "A Pack")), number("dlcappid", 88),
                              number("order", 3)))) + b"\x08"
    stats = block("cache", number("crc", 1), block("1", number("data", 2), block(
        "AchievementTimes", number("1", 1767590466)))) + b"\x08"
    (tmp_path / "UserGameStatsSchema_77.bin").write_bytes(schema)
    (tmp_path / "UserGameStats_5_77.bin").write_bytes(stats)
    base, more = ach.steamlocal.read(tmp_path, "77", "5")
    assert (base.group, base.unlocked, base.unlocked_at) == (0, False, 0)
    assert (more.group, more.unlocked, more.unlocked_at) == (1, True, 1767590466)
    group = ach.steamlocal.read_groups(tmp_path, "77")[1]
    assert (group.name, group.dlc, group.order) == ("A Pack", "88", 3)


def _game(name, *, appid="", steam=False):
    """A real Game: the metadata lookup needs more than a stub provides."""
    from playrax.core.games import Game
    return Game(id=("steam_" + appid) if steam else ("playrax_" + name.lower().replace(" ", "_")),
                name=name, source="steam" if steam else "playrax",
                appid=appid or None, exe="/tmp/x.exe", platform="windows")


def _instance():
    from playrax.ext import manager as ext_manager
    return ext_manager.current().extensions["achievements"].instance


# ── TENOKE, which keeps everything in the game folder ────────────────────────
#
# The emulator that made this extension look broken: nothing it writes is in
# the prefix, so looking only there found a game with no achievements at all.

TENOKE_INI = '''
[TENOKE]
id = 2533600 # Bloodthief
user = "SOMEBODY"

[ACHIEVEMENTS.BEAT_LEVEL_1]
icon = "a.jpg"
icon_gray = "a_gray.jpg"
hidden = "1"

[ACHIEVEMENTS.FIRST_MEDAL]
icon = "b.jpg"
icon_gray = "b_gray.jpg"
hidden = "0"

[ACHIEVEMENTS.BEAT_LEVEL_1.name]
english = "A journey begins..."

[ACHIEVEMENTS.BEAT_LEVEL_1.desc]
english = "Escape Varu Underbelly"

[ACHIEVEMENTS.FIRST_MEDAL.name]
english = "Better than dung"

[ACHIEVEMENTS.FIRST_MEDAL.desc]
english = "Get a medal other than Dung"
'''.lstrip()

TENOKE_STATE = '''
[ACHIEVEMENTS]
"beat_level_1" = {unlocked = true, time = 1781022610}
'''.lstrip()


@pytest.fixture
def tenoke_game(tmp_path):
    folder = tmp_path / "Bloodthief"
    (folder / "SteamData").mkdir(parents=True)
    (folder / "bloodthief.exe").write_bytes(b"MZ")
    (folder / "tenoke.ini").write_text(TENOKE_INI)
    (folder / "SteamData" / "user_stats.ini").write_text(TENOKE_STATE)
    return folder


def test_a_game_folder_emulator_is_found(ach, tenoke_game):
    found = ach.sources.find_in_game_folder(tenoke_game)
    assert len(found) == 1
    assert found[0].emulator == "TENOKE"
    # The app id comes out of the emulator's own config, trailing comment and all.
    assert found[0].appid == "2533600"
    assert found[0].schema_path is not None


def test_tenoke_ships_its_own_descriptions(ach, tenoke_game):
    """Which means such a game needs nothing from Steam to show a full list."""
    schema = ach.sources.read_tenoke_schema(tenoke_game / "tenoke.ini")
    assert len(schema) == 2
    first = schema["beat_level_1"]
    assert first["name"] == "A journey begins..."
    assert first["description"] == "Escape Varu Underbelly"
    assert first["hidden"] is True and first["icon"] == "a.jpg"


def test_tenoke_state_records_only_what_is_unlocked(ach, tenoke_game):
    state = ach.sources.read_tenoke_state(tenoke_game / "SteamData" / "user_stats.ini")
    assert set(state) == {"beat_level_1"}
    assert state["beat_level_1"].earned
    assert state["beat_level_1"].earned_at == 1781022610


def test_the_schema_and_the_state_agree_on_case(ach, tenoke_game):
    """The config spells them in capitals and the state file does not."""
    schema = ach.sources.read_tenoke_schema(tenoke_game / "tenoke.ini")
    state = ach.sources.read_tenoke_state(tenoke_game / "SteamData" / "user_stats.ini")
    assert set(state) <= set(schema), "a state key with no matching description"


# ── Steam's own files, which need no network and no Steam running ────────────
def test_steams_binary_keyvalues_round_trip(ach, tmp_path):
    """The format Steam writes its stats cache in."""
    import struct
    blob = (b"\x00" + b"root\x00"
            + b"\x01" + b"name\x00" + b"Thing\x00"
            + b"\x02" + b"count\x00" + struct.pack("<i", 7)
            + b"\x07" + b"big\x00" + struct.pack("<Q", 2**40)
            + b"\x08" + b"\x08")
    path = tmp_path / "x.bin"
    path.write_bytes(blob)
    out = ach.binvdf.load(path)
    assert out == {"root": {"name": "Thing", "count": 7, "big": 2**40}}


def test_a_truncated_steam_file_is_not_a_crash(ach, tmp_path):
    """Steam rewrites these while it runs, so half a file is ordinary."""
    path = tmp_path / "x.bin"
    path.write_bytes(b"\x00root\x00\x01name\x00Thing")
    assert ach.binvdf.load_quietly(path) is None


def test_unlock_state_is_decoded_from_the_bit_masks(ach, tmp_path):
    """Steam stores achievements as bits in a mask per stat group."""
    import struct

    def kv(pairs):
        out = b""
        for key, value in pairs:
            if isinstance(value, bytes):
                out += b"\x00" + key.encode() + b"\x00" + value + b"\x08"
            elif isinstance(value, int):
                out += b"\x02" + key.encode() + b"\x00" + struct.pack("<i", value)
            else:
                out += b"\x01" + key.encode() + b"\x00" + value.encode() + b"\x00"
        return out

    schema = kv([("440", kv([("stats", kv([("1", kv([
        ("type", "ACHIEVEMENTS"),
        ("bits", kv([
            ("0", kv([("name", "FIRST"), ("display", kv([("name", kv([("english", "The First")]))]))])),
            ("1", kv([("name", "SECOND"), ("display", kv([("name", kv([("english", "The Second")]))]))])),
            ("2", kv([("name", "THIRD"), ("display", kv([("name", kv([("english", "The Third")]))]))])),
        ])),
    ]))]))]))])
    # Bits 0 and 2 set: the first and third are unlocked.
    user = kv([("cache", kv([("crc", 1), ("1", kv([("data", 0b101)]))]))])
    (tmp_path / "UserGameStatsSchema_440.bin").write_bytes(schema)
    (tmp_path / "UserGameStats_99_440.bin").write_bytes(user)

    got = ach.steamlocal.read(tmp_path, "440", "99")
    assert {a.key: a.unlocked for a in got} == {"FIRST": True, "SECOND": False, "THIRD": True}
    assert next(a for a in got if a.key == "FIRST").name == "The First"


def test_the_account_with_the_most_games_is_picked(ach, tmp_path):
    """A shared machine has several, and guessing beats asking."""
    for appid in ("1", "2", "3"):
        (tmp_path / f"UserGameStats_100_{appid}.bin").write_bytes(b"\x08")
    (tmp_path / "UserGameStats_200_1.bin").write_bytes(b"\x08")
    assert ach.steamlocal.account_ids(tmp_path)[0] == "100"


# ── unlocking one, which is a different matter from reading it ───────────────
def test_the_switches_are_off_unless_cheat_mode_is_on(ach, manager, monkeypatch):
    extension = _instance()
    game = _game("Spacewar", appid="480", steam=True)
    extension.config.set("cheat_mode", False)
    # Off is off, whatever else is true — not even a look at the Steam install.
    assert extension.can_cheat(game) is False


def test_they_are_never_offered_for_an_emulated_game(ach, manager, monkeypatch):
    """An emulator's file is the game's own, and editing it behind its back
    breaks it as often as not."""
    extension = _instance()
    game = _game("Something")                      # not a Steam game
    extension.config.set("cheat_mode", True)
    try:
        assert extension.can_cheat(game) is False
    finally:
        extension.config.set("cheat_mode", False)


def test_steams_own_library_is_what_is_looked_for(ach, tmp_path):
    """Games bundle their own, built against whatever SDK they shipped with.
    Steam's is the one that matches the client that is running."""
    assert ach.steamworks.library(None) is None
    assert ach.steamworks.library(tmp_path) is None
    runtime = tmp_path / "steamrt64"
    runtime.mkdir()
    (runtime / "libsteam_api.so").write_bytes(b"\x7fELF")
    assert ach.steamworks.library(tmp_path) == runtime / "libsteam_api.so"
    assert ach.steamworks.available(tmp_path) is True


def test_asking_for_no_change_does_not_start_steam(ach, tmp_path):
    """Nothing to do is not worth binding a process to an app id for."""
    runtime = tmp_path / "steamrt64"
    runtime.mkdir()
    (runtime / "libsteam_api.so").write_bytes(b"\x7fELF")
    result = ach.steamworks.apply(tmp_path, "480", [], [])
    assert result.ok and result.changed == ()


def test_a_missing_library_is_reported_rather_than_raised(ach, tmp_path):
    result = ach.steamworks.apply(tmp_path, "480", ["ACH"], [])
    assert not result.ok and "libsteam_api" in result.error


def test_the_helper_runs_in_a_process_of_its_own(ach):
    """SteamAPI_Init binds a process to one app for as long as it lives.

    Playrax must not become "in game: Terraria" because somebody opened an
    achievement list, so the connection has to live in a child that exits.
    """
    import ast
    source = pathlib.Path(ach.__file__).parent / "steamworks.py"
    text = source.read_text()
    assert "subprocess.run" in text
    # And the child must be valid Python, since it is passed as source.
    ast.parse(ach.steamworks._CHILD)


# ── where an achievement's picture is ────────────────────────────────────────
#
# Nothing here goes to the network. What is worth testing is the addressing,
# which is where this went wrong: every icon was looked for under
# ``steamcommunity/public/images/apps``, which Steam has stopped filling for
# games released since the move, so a game from this year had no pictures at
# all while an old one was fine.
def test_a_bare_icon_name_is_looked_for_everywhere_steam_keeps_them(ach):
    found = ach.schema.icon_addresses("3516590", "115af600a1.jpg")
    assert len(found) >= 2, "only one address was tried"
    assert all(a.endswith("/3516590/115af600a1.jpg") for a in found)
    assert "community_assets" in found[0], "the path that has every game is not tried first"
    assert any("steamcommunity/public" in a for a in found), "the old path is no longer tried"


def test_an_icon_that_is_already_an_address_is_taken_as_it_is(ach):
    """The community page gives whole URLs, on a host of its own."""
    url = "https://shared.fastly.steamstatic.com/community_assets/images/apps/1/a.jpg"
    assert ach.schema.icon_addresses("322170", url) == [url]


def test_an_icon_an_emulator_shipped_beside_the_game_is_used_from_disk(ach, tmp_path):
    picture = tmp_path / "ach.png"
    picture.write_bytes(b"\x89PNG")
    assert ach.schema.icon_addresses("480", str(picture)) == [str(picture)]
    assert ach.schema.cached_icon(tmp_path / "cache", "480", str(picture)) == picture


def test_an_icon_with_no_name_asks_for_nothing(ach):
    assert ach.schema.icon_addresses("480", "") == []
    assert ach.schema.cached_icon("/nowhere", "480", "") is None


def test_the_same_picture_is_kept_once_whichever_address_named_it(ach, tmp_path):
    """A schema from the API and one from the community page name one file."""
    bare = ach.schema.icon_cache_path(tmp_path, "322170", "2b00242a.jpg")
    whole = ach.schema.icon_cache_path(
        tmp_path, "322170",
        "https://shared.fastly.steamstatic.com/community_assets/images/apps/322170/2b00242a.jpg")
    assert bare == whole


def test_a_picture_already_on_disk_is_not_fetched_again(ach, tmp_path):
    path = ach.schema.icon_cache_path(tmp_path, "480", "a.jpg")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"a picture")
    asked = []
    found = ach.schema.cached_icon(tmp_path, "480", "a.jpg",
                                   fetch=lambda *a, **k: asked.append(a))
    assert found == path and asked == []


def test_every_address_is_tried_before_giving_up(ach, tmp_path):
    tried = []

    def fetch(url, dest, **kwargs):
        tried.append(url)
        return None

    assert ach.schema.cached_icon(tmp_path, "3516590", "a.jpg", fetch=fetch) is None
    assert len(tried) == len(ach.schema.ICON_HOSTS)


def test_with_no_way_to_fetch_it_answers_from_disk_alone(ach, tmp_path):
    assert ach.schema.cached_icon(tmp_path, "480", "a.jpg") is None


# ── reading the community page ───────────────────────────────────────────────
def test_the_community_page_is_read_for_the_games_the_api_will_not_describe(ach):
    """Sentinel's fallback, and what gets a game pictures when the API shrugs."""
    page = """
      <div class="achieveRow">
        <div class="achieveImgHolder"><img src="https://x/a.jpg"></div>
        <div class="achieveTxt"><h3>Stereo Madness!</h3><h5>Complete it in Normal mode</h5></div>
      </div>
      <div class="achieveRow">
        <div class="achieveImgHolder"><img src="https://x/b.jpg"></div>
        <div class="achieveTxt"><h3>Caf&eacute; owner</h3><h5></h5></div>
      </div>
    """
    found = list(ach.schema._ROW.finditer(page))
    assert len(found) == 2
    assert ach.schema._plain(found[0].group("name")) == "Stereo Madness!"
    assert ach.schema._plain(found[0].group("desc")) == "Complete it in Normal mode"
    assert found[0].group("icon") == "https://x/a.jpg"
    # Entities come back as the characters they stand for.
    assert ach.schema._plain(found[1].group("name")) == "Café owner"
    # No description on the page means Steam is hiding it.
    assert ach.schema._plain(found[1].group("desc")) == ""


# ── the order the list is in ─────────────────────────────────────────────────
def _schema(ach, **percents):
    """A schema of ``key -> percent``; a percent of ``None`` means unknown."""
    entries = {key: ach.schema.Definition(key=key, name=key, percent=percent)
               for key, percent in percents.items()}
    return ach.schema.Schema(appid="480", entries=entries)


def _states(ach, **earned_at):
    return {key: ach.sources.Unlocked(key=key, earned=True, earned_at=when)
            for key, when in earned_at.items()}


def test_what_is_left_to_do_comes_before_what_is_done(ach):
    """The page opened on things already earned, which is the wrong way round."""
    schema = _schema(ach, DONE=90.0, EASY=80.0, HARD=2.0)
    states = _states(ach, DONE=1700000000)
    groups = ach.page.groups_for("progress", schema, states, list(schema.entries), ["DONE"])
    assert [heading for heading, _ in groups] == ["locked", "unlocked"]
    assert groups[0][1] == ["EASY", "HARD"]
    assert groups[1][1] == ["DONE"]


def test_locked_ones_are_commonest_first(ach):
    """The ones most people manage are probably the ones you will manage next."""
    schema = _schema(ach, RARE=1.2, COMMON=88.0, MIDDLING=40.0)
    groups = ach.page.groups_for("progress", schema, {}, list(schema.entries), [])
    assert groups[0][1] == ["COMMON", "MIDDLING", "RARE"]


def test_the_newest_unlock_is_at_the_top_of_the_unlocked(ach):
    schema = _schema(ach, FIRST=50.0, LAST=50.0, MIDDLE=50.0)
    states = _states(ach, FIRST=1000, MIDDLE=2000, LAST=3000)
    groups = ach.page.groups_for("progress", schema, states, list(schema.entries),
                                 ["FIRST", "MIDDLE", "LAST"])
    assert groups[1][1] == ["LAST", "MIDDLE", "FIRST"]


def test_global_is_one_flat_list_by_how_many_players_have_each(ach):
    """What the second screenshot shows: 92.0%, 47.4%, 46.5%, … in one run."""
    schema = _schema(ach, RARE=1.2, COMMON=92.0, DONE=47.4)
    states = _states(ach, DONE=1700000000)
    groups = ach.page.groups_for("global", schema, states, list(schema.entries), ["DONE"])
    assert len(groups) == 1 and groups[0][0] == "", "global should not be split into groups"
    assert groups[0][1] == ["COMMON", "DONE", "RARE"]


def test_an_achievement_nobody_has_a_figure_for_sorts_last_not_first(ach):
    """``None`` is "we do not know", which must not read as "0% have it"."""
    schema = _schema(ach, KNOWN=30.0, UNKNOWN=None)
    groups = ach.page.groups_for("global", schema, {}, list(schema.entries), [])
    assert groups[0][1] == ["KNOWN", "UNKNOWN"]


def test_by_name_is_one_flat_list_in_alphabetical_order(ach):
    schema = _schema(ach, Zebra=1.0, apple=2.0, Mango=3.0)
    groups = ach.page.groups_for("name", schema, {}, list(schema.entries), [])
    assert len(groups) == 1 and groups[0][1] == ["apple", "Mango", "Zebra"]


def test_the_order_is_remembered(ach, monkeypatch):
    kept = {}
    monkeypatch.setattr(ach.Achievements, "config",
                        property(lambda self: type("C", (), {
                            "get": lambda _s, key, default=None: kept.get(key, default),
                            "set": lambda _s, key, value: kept.__setitem__(key, value)})()))
    extension = ach.Achievements.__new__(ach.Achievements)
    assert extension.sort_order() == "progress"
    extension.set_sort_order("global")
    assert kept["sort"] == "global" and extension.sort_order() == "global"
    # Something that is not an order at all falls back rather than breaking.
    kept["sort"] = "sideways"
    assert extension.sort_order() == "progress"


# ── a hidden achievement gives nothing away until it is asked ────────────────
#
# It used to print the name and say "Hidden until you earn it", which hides
# the one part nobody minds seeing and shows the part the game was hiding.
def _row(ach, qapp, **definition):
    from playrax.ui import theme as th
    th.apply(qapp)
    state = definition.pop("state", None)
    return ach.page.AchievementRow(ach.schema.Definition(**definition), state, None)


def test_a_hidden_one_shows_nothing_but_the_word_hidden(ach, qapp):
    row = _row(ach, qapp, key="ACH_SECRET", name="Killed the final boss",
               description="Finish the game.", hidden=True)
    assert row.concealed
    assert row._name.text() == "Hidden"
    assert "Killed the final boss" not in row._name.text()
    assert "Finish the game." not in row._description.text()
    assert row.picture._concealed, "the picture would have given it away"


def test_clicking_a_hidden_one_shows_all_of_it(ach, qapp):
    row = _row(ach, qapp, key="ACH_SECRET", name="Killed the final boss",
               description="Finish the game.", hidden=True, percent=4.2)
    row.reveal()
    assert not row.concealed
    assert row._name.text() == "Killed the final boss"
    assert row._description.text() == "Finish the game."
    assert not row.picture._concealed
    assert row._percent.text() == "4.2%"


def test_searching_cannot_find_what_the_page_will_not_show(ach, qapp):
    """A search box that matches a concealed one is a spoiler with extra steps."""
    row = _row(ach, qapp, key="ACH_SECRET", name="Killed the final boss",
               description="Finish the game.", hidden=True)
    assert row.haystack == ""
    row.reveal()
    assert "killed the final boss" in row.haystack
    assert "finish the game." in row.haystack


def test_a_hidden_one_already_earned_has_nothing_left_to_hide(ach, qapp):
    state = ach.sources.Unlocked(key="ACH_SECRET", earned=True, earned_at=1700000000)
    row = _row(ach, qapp, key="ACH_SECRET", name="Killed the final boss",
               description="Finish the game.", hidden=True, state=state)
    assert not row.concealed
    assert row._name.text() == "Killed the final boss"


def test_an_ordinary_locked_one_is_not_concealed(ach, qapp):
    row = _row(ach, qapp, key="ACH_PLAIN", name="Jump", description="Jump once.")
    assert not row.concealed
    assert row._name.text() == "Jump"


def test_a_click_anywhere_on_a_hidden_row_shows_it(ach, qapp):
    """The whole row is the target, not a small link in it."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QMouseEvent
    row = _row(ach, qapp, key="ACH_SECRET", name="Killed the final boss",
               description="Finish the game.", hidden=True)
    row.resize(400, 60)
    for child in (row, row.picture, row._name):
        if row.concealed:
            where = child.rect().center()
            press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, where, where,
                                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
            qapp.sendEvent(child, press)
    assert not row.concealed, "clicking the row did not show it"
    assert row._name.text() == "Killed the final boss"


def test_the_one_you_have_is_ticked_on_its_picture(ach, qapp):
    """On the picture, not in a column: a column indented every row away from
    its own heading, including the locked ones with no tick to show."""
    state = ach.sources.Unlocked(key="ACH", earned=True, earned_at=1700000000)
    earned = _row(ach, qapp, key="ACH", name="Done", state=state)
    locked = _row(ach, qapp, key="ACH2", name="Not done")
    assert earned.picture._earned and not locked.picture._earned
    # Both rows start their content at the same place.
    assert earned.layout().itemAt(0).widget() is earned.picture
    assert locked.layout().itemAt(0).widget() is locked.picture


# ── how rare it is, as a shape rather than a sentence ────────────────────────
def test_how_rare_it_is_is_a_figure_and_a_bar_not_a_sentence(ach, qapp):
    row = _row(ach, qapp, key="ACH", name="Done", description="Do it.", percent=73.0)
    assert row._percent.text() == "73.0%"
    # The words that used to be read forty times down a page.
    assert "of players" not in row._footer.text()
    assert "common" not in row._footer.text()
    # …still there for anyone who wants them.
    assert "73.0% of players have this" in row._percent.toolTip()
    assert "common" in row._percent.toolTip()


def test_a_row_nobody_has_a_figure_for_says_nothing_rather_than_zero(ach, qapp):
    row = _row(ach, qapp, key="ACH", name="Done", percent=None)
    assert row._percent.text() == ""


def test_the_date_it_was_unlocked_is_still_said(ach, qapp):
    state = ach.sources.Unlocked(key="ACH", earned=True, earned_at=1700000000)
    row = _row(ach, qapp, key="ACH", name="Done", percent=73.0, state=state)
    assert row._footer.text().startswith("Unlocked ")
    assert row._percent.text() == "73.0%"


def test_a_concealed_one_still_says_how_many_players_have_it(ach, qapp):
    """As Steam does. A blank among figures reads as missing, not as a secret."""
    row = _row(ach, qapp, key="ACH", name="Secret", description="Shh.",
               hidden=True, percent=0.4)
    assert row.concealed and row._percent.text() == "0.4%"
    assert row._name.text() == "Hidden" and "Secret" not in row._percent.toolTip()
    row.reveal()
    assert row._percent.text() == "0.4%"


def test_rarity_arriving_later_goes_into_the_row_already_there(ach, qapp):
    row = _row(ach, qapp, key="ACH", name="Done", description="Do it.", percent=None)
    assert row._percent.text() == ""
    later = ach.schema.Definition(key="ACH", name="Done", description="Do it.", percent=12.5)
    assert row.matches(later, None), "only the rarity moved; the row should be kept"
    row.set_definition(later)
    assert row._percent.text() == "12.5%"


def test_a_row_is_rebuilt_when_what_it_says_changed(ach, qapp):
    row = _row(ach, qapp, key="ACH", name="Done")
    earned = ach.sources.Unlocked(key="ACH", earned=True, earned_at=5)
    assert not row.matches(ach.schema.Definition(key="ACH", name="Done"), earned)
    assert not row.matches(ach.schema.Definition(key="ACH", name="Renamed"), None)


# ── Sentinel's places, and the ones it does not look ─────────────────────────
def _drive_c(tmp_path, name="pfx"):
    root = tmp_path / name
    (root / "drive_c" / "users" / "Public").mkdir(parents=True)
    return root


def test_plain_wine_saves_under_your_own_name_not_steamuser(ach, tmp_path):
    """Proton calls the user steamuser; Wine uses the login name."""
    root = _drive_c(tmp_path)
    save = root / "drive_c/users/swight/AppData/Roaming/GSE Saves/501300"
    save.mkdir(parents=True)
    (save / "achievements.json").write_text('{"A": {"earned": true}}')
    found = ach.sources.find_in_prefix(root, "501300")
    assert [f.path for f in found] == [save / "achievements.json"]


def test_uplay_folders_are_named_by_ubisoft_and_mapped_to_steam(ach, tmp_path):
    root = _drive_c(tmp_path)
    base = root / "drive_c/users/steamuser/AppData/Roaming/Goldberg UplayEmu Saves"
    (base / "5").mkdir(parents=True)
    (base / "5" / "achievements.json").write_text("{}")
    # An id with no Steam counterpart is skipped rather than guessed.
    (base / "999999").mkdir()
    (base / "999999" / "achievements.json").write_text("{}")
    found = ach.sources.find_in_prefix(root)
    assert [(f.appid, f.emulator) for f in found] == [("1099490", "Goldberg Uplay R2")]
    assert ach.sources.find_in_prefix(root, "1099490")


def test_online_fix_keeps_its_stats_in_a_folder_of_their_own(ach, tmp_path):
    root = _drive_c(tmp_path)
    stats = root / "drive_c/users/Public/Documents/OnlineFix/648800/Stats"
    stats.mkdir(parents=True)
    (stats / "Achievements.ini").write_text(
        "[ACH_RAFT]\nachieved=true\ntimestamp=1700000000\n\n[ACH_OTHER]\nachieved=false\n")
    found = ach.sources.find_in_prefix(root, "648800")
    assert found and found[0].emulator == "Online-Fix"
    state = ach.sources.read_state(found[0])
    assert state["ACH_RAFT"].earned and state["ACH_RAFT"].earned_at == 1700000000
    assert not state["ACH_OTHER"].earned


def test_codex_in_appdata_is_looked_for_as_well(ach, tmp_path):
    root = _drive_c(tmp_path)
    save = root / "drive_c/users/steamuser/AppData/Roaming/Steam/CODEX/690830"
    save.mkdir(parents=True)
    (save / "achievements.ini").write_text("[A]\nAchieved=1\n")
    assert [f.emulator for f in ach.sources.find_in_prefix(root, "690830")] == ["CODEX (older)"]


def test_a_native_game_saves_under_xdg_data_home(ach, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    save = tmp_path / "share" / "GSE Saves" / "1243850"
    save.mkdir(parents=True)
    (save / "achievements.json").write_text('{"A": {"earned": 1}}')
    found = ach.sources.find_native("1243850")
    assert found and found[0].emulator == "Goldberg / GSE (Linux)"
    assert not ach.sources.find_native("480")


def test_times_written_in_milliseconds_are_read_as_seconds(ach, tmp_path):
    path = tmp_path / "achievements.json"
    path.write_text('{"A": {"earned": true, "earned_time": 1700000000123}}')
    assert ach.sources.read(path)["A"].earned_at == 1700000000


def test_a_file_that_was_not_there_announces_everything_in_its_first_version(ach):
    """The emulator writes it at the first unlock, so that unlock is new."""
    now = {"A": ach.sources.Unlocked("A", earned=True, earned_at=5)}
    assert [e.key for e in ach.sources.compare(ach.sources.Baseline(), now).unlocked] == ["A"]
    # Whereas never having looked still announces nothing.
    assert not ach.sources.compare(None, now).any
    assert not ach.sources.compare({}, now).any


# ── the game's own folder ────────────────────────────────────────────────────
def test_tenoke_is_found_in_a_unity_games_plugins_folder(ach, tmp_path):
    """Fabledom: tenoke.ini beside the Steam library, the state at the top."""
    game = tmp_path / "Fabledom"
    plugins = game / "Fabledom_Data" / "Plugins" / "x86_64"
    plugins.mkdir(parents=True)
    (plugins / "tenoke.ini").write_text(TENOKE_INI)
    (game / "SteamData").mkdir()
    (game / "SteamData" / "user_stats.ini").write_text(TENOKE_STATE)
    (game / "Fabledom.exe").write_bytes(b"MZ")
    found = ach.sources.find_in_game_folder(game)
    assert len(found) == 1 and found[0].exists
    assert found[0].path == game / "SteamData" / "user_stats.ini"
    assert found[0].appid == "2533600"


def test_the_game_folder_names_the_app_id_whichever_emulator_it_is(ach, tmp_path):
    game = tmp_path / "Game"
    plugins = game / "Game_Data" / "Plugins" / "x86_64"
    plugins.mkdir(parents=True)
    (plugins / "steam_emu.ini").write_text(
        "### Game data is stored at %SystemDrive%\\Users\\Public\\Documents\\Steam\\RUNE\\690830\n"
        "[Settings]\nAppId=690830\n")
    info = ach.gamefolder.scan(game)
    assert info.appids == ["690830"] and info.codex[0][1] == "RUNE"


def test_online_fix_gives_the_real_app_id_not_spacewar(ach, tmp_path):
    game = tmp_path / "Raft"
    game.mkdir()
    (game / "OnlineFix.ini").write_text("[Main]\nRealAppId=648800\nFakeAppId=480\n")
    assert ach.gamefolder.scan(game).appids == ["648800"]
    (game / "OnlineFix.ini").write_text(
        "[Main]\nRealAppId=480\n\n[OnlineFix Linux]\nRealAppId=648800\n")
    assert ach.gamefolder.scan(game).appids == ["648800"]


def test_goldbergs_settings_folder_gives_its_list_and_where_it_saves(ach, tmp_path):
    game = tmp_path / "This Bed We Made"
    settings = game / "steam_settings"
    (settings / "achievement_images").mkdir(parents=True)
    (settings / "steam_appid.txt").write_text("1243850\n")
    (settings / "achievement_images" / "a.jpg").write_bytes(b"x")
    (settings / "achievements.json").write_text(json.dumps([
        {"name": "SlippinAndrew", "displayName": "Slippin' Andrew",
         "description": "You did not clean the puddle.", "hidden": "0",
         "icon": "achievement_images/a.jpg", "icongray": "achievement_images/a_gray.jpg"},
        {"name": "Secret", "displayName": {"english": "Hush"}, "description": "",
         "hidden": "1", "icon": "b.jpg"}]))
    (settings / "configs.user.ini").write_text(
        "[user::saves]\nlocal_save_path=./saves\nsaves_folder_name=My Saves\n")
    info = ach.gamefolder.scan(game)
    gbe = info.gbe[0]
    assert info.appids == ["1243850"] and gbe.saves_name == "My Saves"
    assert gbe.local_save == game / "saves"
    own = ach.gamefolder.read_gbe_schema(gbe.schema)
    assert own["SlippinAndrew"]["name"] == "Slippin' Andrew"
    assert own["SlippinAndrew"]["icon"] == str(settings / "achievement_images" / "a.jpg")
    assert own["Secret"]["name"] == "Hush" and own["Secret"]["hidden"]


def test_a_game_loose_in_a_shared_folder_is_not_walked(ach, tmp_path):
    assert ach.gamefolder.broad(pathlib.Path.home())
    assert ach.gamefolder.broad(pathlib.Path.home() / "Downloads")
    assert ach.gamefolder.broad(pathlib.Path("/tmp"))
    assert not ach.gamefolder.broad(pathlib.Path.home() / "Games" / "Raft")


def test_the_game_folder_is_the_one_under_the_games_folder(ach, tmp_path):
    games = tmp_path / "Games"
    exe = games / "Hollow" / "Binaries" / "Win64" / "Hollow.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    assert ach.gamefolder.game_root(exe, games) == games / "Hollow"
    # Elsewhere, out of the binaries folders and up to the one with Engine in it.
    other = tmp_path / "Elsewhere" / "Hollow" / "Hollow" / "Binaries" / "Win64" / "H.exe"
    other.parent.mkdir(parents=True)
    (tmp_path / "Elsewhere" / "Hollow" / "Engine").mkdir()
    assert ach.gamefolder.game_root(other, games) == tmp_path / "Elsewhere" / "Hollow"


# ── earning and taking back, in the emulator's own file ──────────────────────
def test_goldberg_json_is_changed_and_nothing_else_in_it(ach, tmp_path):
    path = tmp_path / "GSE Saves" / "480" / "achievements.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"KEEP": {"earned": True, "earned_time": 5},
                                "COUNT": {"earned": False, "progress": 3, "max_progress": 10}}))
    save = ach.sources.SaveFile(path, "480", "Goldberg / GSE")
    ach.sources.write(save, "NEW", True, when=99)
    ach.sources.write(save, "KEEP", False)
    data = json.loads(path.read_text())
    assert data["NEW"] == {"earned": True, "earned_time": 99}
    assert data["KEEP"] == {"earned": False, "earned_time": 0}
    assert data["COUNT"]["progress"] == 3 and data["COUNT"]["max_progress"] == 10


def test_a_goldberg_file_is_made_when_there_is_none(ach, tmp_path):
    path = tmp_path / "GSE Saves" / "480" / "achievements.json"
    save = ach.sources.SaveFile(path, "480", "Goldberg / GSE")
    ach.sources.write(save, "FIRST", True, when=7)
    assert ach.sources.read(path)["FIRST"].earned_at == 7


def test_codex_gets_a_new_section_and_its_index_entry(ach, tmp_path):
    path = tmp_path / "achievements.ini"
    path.write_text("[SteamAchievements]\n00000=ACH_ONE\nCount=1\n\n"
                    "[ACH_ONE]\nAchieved=1\nCurProgress=0\nMaxProgress=0\nUnlockTime=5\n")
    save = ach.sources.SaveFile(path, "690830", "RUNE")
    ach.sources.write(save, "ACH_TWO", True, when=9)
    ach.sources.write(save, "ACH_ONE", False)
    text = path.read_text()
    assert "00001=ACH_TWO" in text and "Count=2" in text
    state = ach.sources.read(path)
    assert state["ACH_TWO"].earned and state["ACH_TWO"].earned_at == 9
    assert not state["ACH_ONE"].earned and state["ACH_ONE"].earned_at == 0
    assert set(state) == {"ACH_ONE", "ACH_TWO"}


def test_an_empty_codex_file_is_started_the_way_codex_starts_one(ach, tmp_path):
    path = tmp_path / "achievements.ini"
    path.write_text("[SteamAchievements]\nCount=0\n\n")
    save = ach.sources.SaveFile(path, "1229490", "RUNE")
    ach.sources.write(save, "13", True, when=3)
    assert "00000=13" in path.read_text() and "Count=1" in path.read_text()
    assert ach.sources.read(path)["13"].earned


def test_online_fix_keeps_its_own_spelling(ach, tmp_path):
    path = tmp_path / "Achievements.ini"
    path.write_text("[A]\nachieved=false\ntimestamp=0\n")
    save = ach.sources.SaveFile(path, "648800", "Online-Fix")
    ach.sources.write(save, "A", True, when=4)
    ach.sources.write(save, "B", True, when=6)
    text = path.read_text()
    assert "achieved=true\ntimestamp=4" in text and "[B]\nachieved=true\ntimestamp=6" in text
    assert "SteamAchievements" not in text


def test_tenoke_gets_a_line_for_an_unlock_and_loses_it_for_a_relock(ach, tenoke_game):
    path = tenoke_game / "SteamData" / "user_stats.ini"
    save = ach.sources.SaveFile(path, "2533600", "TENOKE",
                                schema_path=tenoke_game / "tenoke.ini")
    ach.sources.write(save, "FIRST_MEDAL", True, when=11)
    ach.sources.write(save, "beat_level_1", False)
    state = ach.sources.read_tenoke_state(path)
    assert set(state) == {"first_medal"} and state["first_medal"].earned_at == 11


def test_the_switches_for_an_emulated_game_need_their_own_setting(ach, manager, tmp_path,
                                                                  monkeypatch):
    extension = _instance()
    prefix = tmp_path / "Emu" / "pfx"
    save = prefix / "drive_c/users/steamuser/AppData/Roaming/GSE Saves/480"
    save.mkdir(parents=True)
    (save / "achievements.json").write_text('{"A": {"earned": false}}')
    game = _game("Emu")
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: prefix)
    extension.forget()
    extension.config.set("cheat_emulated", False)
    assert not extension.can_cheat(game)
    extension.config.set("cheat_emulated", True)
    try:
        assert extension.can_cheat(game)
        monkeypatch.setattr(extension.api.process, "is_running", lambda g: False)
        done = []
        extension.set_unlocked(game, "A", True, on_done=done.append)
        assert done == [True]
        assert ach.sources.read(save / "achievements.json")["A"].earned
        # Not while it runs: the emulator would write its own copy back over it.
        monkeypatch.setattr(extension.api.process, "is_running", lambda g: True)
        monkeypatch.setattr(extension.api.ui, "alert", lambda *a, **k: None)
        extension.set_unlocked(game, "A", False, on_done=done.append)
        assert done == [True, False]
        assert ach.sources.read(save / "achievements.json")["A"].earned
    finally:
        extension.config.set("cheat_emulated", False)


def test_a_native_game_with_goldberg_is_watched_where_linux_goldberg_saves(
        ach, manager, tmp_path, monkeypatch):
    """What "native games are not supported" came down to."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    folder = tmp_path / "Games" / "Native"
    (folder / "steam_settings").mkdir(parents=True)
    (folder / "steam_settings" / "steam_appid.txt").write_text("1243850")
    exe = folder / "game.x86_64"
    exe.write_bytes(b"\x7fELF")
    from playrax.core.games import Game
    game = Game(id="playrax_native", name="Native", source="playrax", exe=str(exe),
                platform="linux")
    extension = _instance()
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: None)
    monkeypatch.setattr(extension.api.library, "prefixes", list)
    extension.forget()
    expected = extension.expected_save(game)
    assert expected.path == tmp_path / "share/GSE Saves/1243850/achievements.json"
    monkeypatch.setattr(extension, "run_async", lambda *a, **k: None)
    assert not extension.handles(game), "nobody has said what there is to earn"
    monkeypatch.setitem(extension._schemas, "1243850", ach.schema.parse("1243850", STEAM_ANSWER))
    extension.forget()
    assert extension.handles(game), "an installed emulator is a game with achievements"
    expected.path.parent.mkdir(parents=True)
    expected.path.write_text('{"A": {"earned": true, "earned_time": 1}}')
    extension.forget()
    schema, states, where = extension.state_for(game)
    assert where == "Goldberg / GSE (Linux)" and states["A"].earned


def test_state_keys_take_the_schemas_spelling(ach):
    schema = ach.schema.Schema(appid="1", entries={
        "ACH_WIN": ach.schema.Definition(key="ACH_WIN")})
    states = {"ach_win": ach.sources.Unlocked("ach_win", earned=True)}
    matched = ach._match_keys(states, schema)
    assert list(matched) == ["ACH_WIN"] and matched["ACH_WIN"].key == "ACH_WIN"


def test_steamhunters_is_keyed_by_the_internal_name(ach, monkeypatch):
    """The community page has only display names, which nothing joins on."""
    import io
    answers = {
        "steamhunters": json.dumps([{"apiName": "ACH_WIN", "name": "Winner",
                                     "description": "Win.", "steamPercentage": 12.5}]),
        "steamcommunity": '<div class="achieveRow"><div class="achieveImgHolder">'
                          '<img src="https://x/win.jpg"></div><div class="achieveTxt">'
                          '<h3>Winner</h3><h5></h5></div></div>',
    }

    def fake(request, timeout=0):
        url = request.full_url
        if "api.steampowered" in url:
            raise ach.schema.urllib.error.URLError("no")
        body = next(v for k, v in answers.items() if k in url)
        return io.BytesIO(body.encode())

    class Opened(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(ach.schema.urllib.request, "urlopen",
                        lambda request, timeout=0: Opened(fake(request).read()))
    found = ach.schema.fetch("480")
    win = found.get("ACH_WIN")
    assert win.name == "Winner" and win.percent == pytest.approx(12.5)
    assert win.icon == "https://x/win.jpg" and win.hidden


# ── the page ─────────────────────────────────────────────────────────────────
def _stub_ext(answer):
    from PySide6.QtCore import QObject, Signal

    class Ext(QObject):
        icons_ready, schema_ready, state_changed = Signal(), Signal(str), Signal(str)
        order, cheats, here, now, times = "name", False, None, 1, 0
        folds: dict = {}
        icon_for = staticmethod(lambda *a: None)
        appid_of = staticmethod(lambda game: "1")
        opened = staticmethod(lambda game: None)

        def state_for(self, game):
            self.times += 1
            return tuple(answer) if answer else None

        def sort_order(self):
            return self.order

        def stamp(self, game):
            return self.now

        def can_cheat(self, game):
            return self.cheats

        def installed_dlc(self, game):
            return self.here

        def folded(self, appid):
            return dict(self.folds)

        def set_folded(self, appid, number, folded):
            self.folds = {**self.folds, str(number): folded}
    return Ext()


def _laid(page, qapp):
    for _ in range(50):
        qapp.processEvents()
        if page._laying is None:
            break
    return [row.key for row in page._rows]


def test_a_dlc_that_is_not_here_is_folded_away_and_can_be_opened(ach, qapp):
    schema = ach.schema.parse("1", DIVIDED)
    ext = _stub_ext([schema, {}, "Steam"])
    ext.here = {"901"}
    page = ach.page.AchievementsPage(ext, object())
    assert "first" in _laid(page, qapp) and "second" not in _laid(page, qapp)
    assert "summer" not in _laid(page, qapp), "nobody can earn that one any more"
    assert page.summary.text().startswith("0 of 5"), "which is not to say it does not count"
    page.search.setText("second")
    assert "second" in _laid(page, qapp), "a search looks everywhere"
    visible = [heading.title for heading, rows in page._sections if not heading.isHidden()]
    assert visible == ["Second Pack"]
    page.search.setText("")
    assert "second" not in _laid(page, qapp)
    page._fold(2)
    assert "second" in _laid(page, qapp) and ext.folds == {"2": False}


def test_an_open_page_notices_what_changed_behind_it(ach, qapp):
    schema = ach.schema.parse("480", STEAM_ANSWER)
    answer = []
    ext = _stub_ext(answer)
    page = ach.page.AchievementsPage(ext, object())
    assert page.scroll.isHidden() and not page.empty.isHidden()
    answer += [schema, {}, "Steam"]
    ext.schema_ready.emit("1")
    assert not page.scroll.isHidden(), "Steam's list came after the page had been opened"
    drawn = ext.times
    page._look()
    assert ext.times == drawn, "nothing has changed"
    ext.now = 2
    page._look()
    assert ext.times == drawn + 1


# ── a long list ──────────────────────────────────────────────────────────────
def test_five_hundred_achievements_do_not_stop_the_window(ach, qapp):
    """They were all laid out before the window got a turn, for the best part of half a second."""
    schema = ach.schema.Schema(appid="1", entries={
        f"A{i}": ach.schema.Definition(key=f"A{i}", name=f"Name {i:03}", hidden=i == 7) for i in range(250)})
    answer = [schema, {"A1": ach.sources.Unlocked(key="A1", earned=True)}, "Steam"]

    ext = _stub_ext(answer)
    page = ach.page.AchievementsPage(ext, object())

    def finish():
        _laid(page, qapp)
    assert len(page._rows) == page.AT_ONCE
    page.reload()                                       # and again before it had finished
    finish()
    holder = page.list.parentWidget()
    assert [r.key for r in page._rows] == [f"A{i}" for i in range(250)]
    assert len(holder.findChildren(ach.page.AchievementRow)) == 250, "a row was left behind"
    first = page._rows[0]
    page._rows[7].reveal()
    page.reload()
    assert page._laying is None and page._rows[0] is first, "nothing changed, so nothing is made again"
    ext.cheats = True
    page.reload()
    finish()
    assert all(r.switch is not None for r in page._rows) and len(page._rows) == 250
    assert page._rows[7].asked, "what somebody asked to see stays shown"


# ── on the home menu ─────────────────────────────────────────────────────────
def test_the_home_menu_has_how_far_somebody_is(manager, monkeypatch):
    import sys
    ext = manager.extensions["achievements"].instance
    package = type(ext).__module__
    schema_mod, sources = sys.modules[package + ".schema"], sys.modules[package + ".sources"]
    made = schema_mod.Schema(appid="7", entries={
        "a": schema_mod.Definition("a", "First", "Begin", percent=80.0), "b": schema_mod.Definition("b", "Second", "Go on", percent=40.0, target=10),
        "c": schema_mod.Definition("c", "Hidden one", "The butler did it", percent=2.0, hidden=True), "d": schema_mod.Definition("d", "Gone", archived=True)})
    states = {"a": sources.Unlocked("a", True, 100), "b": sources.Unlocked("b", False, 0, 4, 10)}
    game = SimpleNamespace(id="x:1", name="Seven")
    monkeypatch.setattr(ext, "handles", lambda _g: True)
    monkeypatch.setattr(ext, "state_for", lambda _g: (made, states, ""))
    monkeypatch.setattr(ext, "icon_path", lambda *_a: "")
    card = ext.home_card(game)
    assert (card.title, card.note, card.value) == ("Achievements", "Latest: First", "1 / 3"), "one nobody can earn any more does not count"
    page = card.page()
    assert (page.value, page.note, [words for words, _rows in page.tabs]) == ("1 / 3", "33 % done", ["Unlocked · 1", "Still locked · 2"])
    have, left = (rows() for _words, rows in page.tabs)
    assert [r.words for r in have] == ["First"] and [r.words for r in left] == ["Second", "Hidden one"] and {r.look for r in have + left} == {"badge"}
    assert left[0].share == 0.4 and left[0].dim and not have[0].dim and "butler" not in left[1].hint
    assert ext.home_card(None) is None
    monkeypatch.setattr(ext, "state_for", lambda _g: None)
    assert ext.home_card(game) is None and ext.home_page(game) is None


def test_console_mode_has_them_for_one_game_and_for_all(manager, monkeypatch):
    import sys
    ext = manager.extensions["achievements"].instance
    package = type(ext).__module__
    schema_mod, sources = sys.modules[package + ".schema"], sys.modules[package + ".sources"]
    made = schema_mod.Schema(appid="7", entries={
        "a": schema_mod.Definition("a", "First", "Begin", percent=80.0), "b": schema_mod.Definition("b", "Second", "Go on", percent=40.0),
        "c": schema_mod.Definition("c", "Hidden one", "The butler did it", percent=2.0, hidden=True)})
    states = {"a": sources.Unlocked("a", True, int(time.time()) - 3 * 86400)}
    games = {f"x:{i}": SimpleNamespace(id=f"x:{i}", name=name) for i, name in enumerate(("Seven", "Eight", "None at all"))}
    looked = []
    monkeypatch.setattr(ext, "look_at", lambda game, first=False: looked.append(game.id))
    monkeypatch.setattr(ext, "icon_path", lambda *_a: "")
    monkeypatch.setattr(ext, "state_for", lambda game: (made, states if game.id == "x:0" else {}, "") if game.id != "x:2" else None)
    monkeypatch.setattr(ext, "_index", {"x:0": {"total": 3}, "x:1": {"total": 0}})
    monkeypatch.setattr(ext, "_snapshots", {key: SimpleNamespace(data=ext.state_for(game)) for key, game in games.items()})
    library = type(ext.api.library)
    monkeypatch.setattr(library, "get", lambda _s, key: games.get(key))
    monkeypatch.setattr(library, "last_played", lambda _s, game: 5 if game.id == "x:1" else 0)
    monkeypatch.setattr(type(ext.api.artwork), "path", lambda *_a: "")

    page = ext.console_game(games["x:0"])
    assert (page.title, page.note, round(page.share, 2)) == ("Seven", "1 of 3 unlocked  ·  33 %", 0.33)
    parts = {heading: rows() for heading, rows in page.tabs}
    assert list(parts) == ["Unlocked · 1", "Still locked · 2"]
    assert parts["Unlocked · 1"][0].value == "3 days ago  ·  80 %" and "butler" not in parts["Still locked · 2"][1].hint
    assert ext.console_game(None) is None and ext.console_game(games["x:2"]) is None

    whole = ext.console_games()
    assert [(r.words, r.value) for r in whole.rows] == [("Eight", "0 / 3"), ("Seven", "1 / 3")] and whole.cards and whole.note == "1 unlocked in 2 games"
    assert whole.rows[1].page().title == "Seven"

    assert ext.console_count(games["x:0"]) == "1 / 3" and ext.console_count(games["x:2"]) == ""
    assert [ext.known_to_have(g) for g in games.values()] == [True, False, False] and looked == ["x:2"], "one nobody knows about is looked at beside everything else"


# ── in the statistics ────────────────────────────────────────────────────────
def test_when_they_were_unlocked_is_in_the_statistics(ach, tmp_path):
    """Nothing is counted for it: the files say when each of them was."""
    import sys

    from playrax.core.stats.ask import Ask
    from playrax.core.stats.log import PlayLog, Played
    from playrax.core.stats.period import Period
    page = sys.modules["playrax_ext_achievements.stats"].page
    now = time.time() - 5 * 86400
    names = {g: SimpleNamespace(id=g, name=f"Game {g}") for g in "abc"}

    def state_for(game):
        if game.id == "b":
            raise ValueError("something odd in its files")
        if game.id == "c":
            return None
        some = {f"k{n}": ach.schema.Definition(key=f"k{n}", name=f"No {n}", percent=float(n + 1)) for n in range(4)}
        states = {f"k{n}": ach.sources.Unlocked(f"k{n}", earned=n < 3, earned_at=int(now + n * 60) if n else 0) for n in range(4)}
        return ach.schema.Schema(appid="1", entries=some), states, "Steam"
    book = PlayLog(tmp_path / "s.db")
    book.open()
    assert book.there.wait(5)
    book.add(*(Played(g, f"Game {g}", now - 60, now + 7140, 7200) for g in "abc"))
    extension = SimpleNamespace(state_for=state_for)
    some = page(extension, Ask(book, Period.of("all"), games=names))
    figures = {f.words: (f.value, f.note) for f in some[0].items}
    assert figures["Unlocked"][0] == "2", "one of the three has no date"
    assert figures["Of all there are"] == ("75 %", "3 of 4") and figures["Rarest"] == ("2.0 %", "No 1") and figures["Complete"][0] == "0"
    assert [b.items[0].game for b in some if getattr(b, "title", "") in ("By game", "Nearly complete")] == ["a", "a"]
    alone = page(extension, Ask(book, Period.of("all"), names["a"], games=names))
    assert alone[0].items[0].value == "2" and page(extension, Ask(book, Period.of("all"), names["c"], games=names)) == []
    quiet = page(extension, Ask(book, Period.of("day"), games=names))
    assert len(quiet) == 1 and quiet[0].items[0].value == "0"
    book.close()
