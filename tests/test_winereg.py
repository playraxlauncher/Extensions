"""A Wine prefix's registry, edited as the files it is kept in."""

from pathlib import Path

import pytest


@pytest.fixture
def winereg(migoto_mods):
    return migoto_mods.winereg

# Wine's own shape: doubled backslashes in the key, a timestamp after it, and a
# blank line between sections.
USER_REG = """WINE REGISTRY Version 2
;; All keys relative to \\\\User\\\\S-1-5-21

#arch=win64

[Software\\\\Wine\\\\DllOverrides] 1780461346
#time=1dcf31271f7323a
"d3d11"="native"
"dxgi"="native"
"msvcp140"="native,builtin"

[Software\\\\Wine\\\\Explorer] 1780461300
#time=1dcf31271f7323b
"Desktop"="Default"
"""


def _prefix(tmp_path: Path, text: str = USER_REG) -> Path:
    (tmp_path / "user.reg").write_text(text)
    return tmp_path


def test_the_overrides_that_are_there_are_read_back(winereg, tmp_path):
    prefix = _prefix(tmp_path)
    assert winereg.dll_overrides(prefix) == {"d3d11": "native", "dxgi": "native",
                                             "msvcp140": "native,builtin"}


def test_an_override_that_is_already_right_is_not_rewritten(winereg, tmp_path):
    prefix = _prefix(tmp_path)
    assert winereg.set_dll_overrides(prefix, {"dxgi": "native"}) == []
    assert (prefix / "user.reg").read_text() == USER_REG      # byte for byte


def test_an_override_is_changed_in_place(winereg, tmp_path):
    prefix = _prefix(tmp_path)
    assert winereg.set_dll_overrides(prefix, {"d3d11": "native,builtin"}) == ["d3d11"]
    written = (prefix / "user.reg").read_text()
    assert '"d3d11"="native,builtin"' in written
    assert winereg.dll_overrides(prefix)["d3d11"] == "native,builtin"
    # Nothing else moved.
    assert '"msvcp140"="native,builtin"' in written
    assert "[Software\\\\Wine\\\\Explorer] 1780461300" in written
    assert written.count("[Software\\\\Wine\\\\DllOverrides]") == 1


def test_a_missing_override_is_added_inside_its_own_section(winereg, tmp_path):
    prefix = _prefix(tmp_path)
    assert winereg.set_dll_overrides(prefix, {"d3dcompiler_47": "native,builtin"}) \
        == ["d3dcompiler_47"]
    written = (prefix / "user.reg").read_text()
    overrides = written.index("[Software\\\\Wine\\\\DllOverrides]")
    explorer = written.index("[Software\\\\Wine\\\\Explorer]")
    assert overrides < written.index('"d3dcompiler_47"') < explorer
    assert winereg.dll_overrides(prefix)["d3dcompiler_47"] == "native,builtin"
    assert winereg.dll_overrides(prefix)["msvcp140"] == "native,builtin"


def test_several_at_once_and_only_what_changed_is_reported(winereg, tmp_path):
    prefix = _prefix(tmp_path)
    changed = winereg.set_dll_overrides(prefix, {"d3d11": "native,builtin",
                                                 "d3dcompiler_47": "native,builtin",
                                                 "dxgi": "native"})
    assert sorted(changed) == ["d3d11", "d3dcompiler_47"]
    assert winereg.dll_overrides(prefix) == {"d3d11": "native,builtin", "dxgi": "native",
                                             "msvcp140": "native,builtin",
                                             "d3dcompiler_47": "native,builtin"}


def test_a_key_that_is_not_there_yet_is_created(winereg, tmp_path):
    """A new key is appended — under the control set the prefix really has.

    ``CurrentControlSet`` is a registry link, so a section by that literal name
    resolves to nothing and wineserver drops it on its next write. What has to
    appear is ``ControlSet001``.
    """
    prefix = _prefix(tmp_path)
    assert winereg.set_dword(prefix, "System\\CurrentControlSet\\GraphicsDrivers",
                             "TdrDelay", 60, registry="user.reg") == ["TdrDelay"]
    written = (prefix / "user.reg").read_text()
    assert "[System\\\\ControlSet001\\\\GraphicsDrivers]" in written
    assert "CurrentControlSet" not in written
    assert '"TdrDelay"=dword:0000003c' in written
    # Asked for by the name the caller used, and by the name on disk.
    assert winereg.values(prefix, "System\\CurrentControlSet\\GraphicsDrivers") == \
        {"TdrDelay": "dword:0000003c"}
    assert winereg.values(prefix, "System\\ControlSet001\\GraphicsDrivers") == \
        {"TdrDelay": "dword:0000003c"}
    # The file it was appended to is otherwise untouched.
    assert written.startswith(USER_REG.rstrip("\n"))


#: A prefix as Wine really lays one out: the control set is numbered, and
#: ``System\Select`` is what says which number is live.
SYSTEM_REG = """WINE REGISTRY Version 2

#arch=win64

[System\\\\ControlSet001\\\\Control\\\\Session Manager] 1789931275
"CriticalSectionTimeout"=dword:00278d00
"GlobalFlag"=dword:00000000

[System\\\\Select] 1789931275
"Current"=dword:00000001
"Default"=dword:00000001
"""


def test_the_live_control_set_is_the_one_select_names(winereg, tmp_path):
    (tmp_path / "system.reg").write_text(SYSTEM_REG)
    assert winereg.control_set(tmp_path) == "ControlSet001"
    assert winereg.resolve(tmp_path, "System\\CurrentControlSet\\Control\\X") == \
        "System\\ControlSet001\\Control\\X"
    # Anything not under it is handed back exactly as it came in.
    assert winereg.resolve(tmp_path, "Software\\Wine\\DllOverrides") == \
        "Software\\Wine\\DllOverrides"


def test_a_second_control_set_is_followed(winereg, tmp_path):
    (tmp_path / "system.reg").write_text(
        SYSTEM_REG.replace('"Current"=dword:00000001', '"Current"=dword:00000002'))
    assert winereg.control_set(tmp_path) == "ControlSet002"


def test_the_dll_search_order_lands_in_the_key_wine_reads(winereg, tmp_path):
    """The whole point: ``SafeDllSearchMode`` has to join the *existing* section.

    Appending a section of its own left the real ``Session Manager`` without
    the value, which is how 3dmigoto came to be staged, enabled, and never
    loaded — ``system32``'s d3d11 kept winning the search.
    """
    (tmp_path / "system.reg").write_text(SYSTEM_REG)
    assert winereg.set_dword(tmp_path, "System\\CurrentControlSet\\Control\\Session Manager",
                             "SafeDllSearchMode", 0) == ["SafeDllSearchMode"]
    written = (tmp_path / "system.reg").read_text()
    # One Session Manager, with the value inside it.
    assert written.count("Session Manager]") == 1
    section = written.index("Session Manager]")
    assert section < written.index('"SafeDllSearchMode"=dword:00000000')
    assert written.index('"SafeDllSearchMode"') < written.index("[System\\\\Select]")
    assert winereg.values(tmp_path, "System\\CurrentControlSet\\Control\\Session Manager",
                          registry="system.reg")["SafeDllSearchMode"] == "dword:00000000"


def test_a_dword_is_written_the_way_wine_writes_one(winereg, tmp_path):
    prefix = _prefix(tmp_path)
    winereg.set_dword(prefix, "System\\CurrentControlSet\\Services\\HoYoKProtect",
                      "Start", 4, registry="user.reg")
    assert '"Start"=dword:00000004' in (prefix / "user.reg").read_text()


def test_writing_the_same_thing_twice_changes_nothing_the_second_time(winereg, tmp_path):
    prefix = _prefix(tmp_path)
    winereg.set_dword(prefix, "System\\Test", "Value", 7, registry="user.reg")
    once = (prefix / "user.reg").read_text()
    assert winereg.set_dword(prefix, "System\\Test", "Value", 7, registry="user.reg") == []
    assert (prefix / "user.reg").read_text() == once


def test_a_prefix_with_no_registry_is_a_prefix_with_nothing_to_say(winereg, tmp_path):
    assert winereg.dll_overrides(tmp_path / "nowhere") == {}
    assert winereg.set_dll_overrides(tmp_path / "nowhere", {"d3d11": "native"}) == []
    assert winereg.values(tmp_path / "nowhere", "System\\Test") == {}


def test_the_last_section_in_the_file_can_still_be_added_to(winereg, tmp_path):
    prefix = _prefix(tmp_path, "WINE REGISTRY Version 2\n\n[Software\\\\Wine\\\\DllOverrides] 1\n")
    assert winereg.set_dll_overrides(prefix, {"d3d11": "native,builtin"}) == ["d3d11"]
    assert winereg.dll_overrides(prefix) == {"d3d11": "native,builtin"}
