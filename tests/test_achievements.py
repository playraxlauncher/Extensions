"""Achievements: reading the emulator's files, and deciding what is new.

Both save formats are checked against files laid out the way the emulators lay
them out, inside a prefix structured the way a prefix is. The comparison gets
the most attention: announcing somebody's entire back catalogue the first time
the extension runs is the obvious way to get this wrong.
"""

from __future__ import annotations

import json
import time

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


def test_a_stale_cache_is_not_used(ach, tmp_path):
    import os
    found = ach.schema.parse("480", STEAM_ANSWER)
    ach.schema.save_cached(tmp_path, found)
    path = tmp_path / "schema-480.json"
    os.utime(path, (1, 1))
    assert ach.schema.load_cached(tmp_path, "480") is None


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

    class _Game:
        id, name, appid, entry = "playrax_mine", "My Game", "", {}
        is_steam = False

    game = _Game()
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: prefix)

    # No app id in the library at all...
    assert extension.declared_appid(game) == ""
    # ...but the save folder names one, and that is the one used.
    assert extension.appid_of(game) == "501300"
    assert extension.handles(game) is True

    schema, states, where = extension.state_for(game)
    assert where == "Goldberg / GSE"
    assert states["AllStories"].earned and not states["EfficientOwl"].earned


def test_a_game_with_no_prefix_and_no_app_id_gets_no_tab(ach, manager, monkeypatch):
    extension = _instance()

    class _Game:
        id, name, appid, entry = "playrax_bare", "Bare", "", {}
        is_steam = False

    game = _Game()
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

    class _Game:
        id, name, appid, entry = "steam_999", "Patched", "999", {}
        is_steam = True

    game = _Game()
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: prefix)
    extension.forget()
    assert extension.declared_appid(game) == "999"
    assert extension.appid_of(game) == "1229490"


def test_it_offers_a_tab_for_a_steam_game_with_an_app_id(ach, manager, monkeypatch):
    extension = _instance()

    class _Game:
        id, name, appid, entry = "steam_480", "Spacewar", "480", {}
        is_steam = True

    game = _Game()
    monkeypatch.setattr(extension.api.library, "prefix", lambda g: None)
    monkeypatch.setattr(extension.api.library, "prefixes", list)
    extension.forget()
    assert extension.handles(game) is True


def _instance():
    from playrax.ext import manager as ext_manager
    return ext_manager.current().extensions["achievements"].instance
