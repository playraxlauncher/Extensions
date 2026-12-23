"""3dmigoto, the way the migoto_mods extension installs and sets it up.

The extension is loaded through the extension manager, so these run against
exactly what Playrax loads at start-up – no imports that only work in a test.
"""

import io
import zipfile
from pathlib import Path

import pytest

from playrax.api.run import Progress, StepError

# A stand-in for the importer's own d3dx.ini: the sections Playrax writes into,
# the comments around them, and the CRLF endings 3dmigoto ships.
TEMPLATE_INI = "\r\n".join([
    "; 3DMigoto settings",
    "[Loader]",
    "; Target process to load into:",
    ";target = SomeGame.exe",
    "loader = XXMI Launcher.exe",
    "require_admin = true",
    "",
    "[Hunting]",
    "hunting = 0",
    "marking_actions = clipboard",
    "",
    "[System]",
    "load_library_redirect = 2",
    "",
    "[Rendering]",
    "shader_hash = 3dmigoto",
    "texture_hash = 1",
    "track_texture_updates = 1",
    "track_region_hashes = 1",
    "allow_buffer_resize = 0",
    "",
    "[Logging]",
    "calls = 1",
    "debug = 1",
    "unbuffered = 1",
    "show_warnings = 1",
    "",
]) + "\r\n"


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _sections(text: str) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    section = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            out.setdefault(section, {})
        elif line and not line.startswith(";") and "=" in line:
            name, _, value = line.partition("=")
            out.setdefault(section, {})[name.strip()] = value.strip()
    return out


@pytest.fixture
def migoto(migoto_mods):
    return migoto_mods.migoto


@pytest.fixture
def winereg(migoto_mods):
    return migoto_mods.winereg


@pytest.fixture
def loader(tmp_path, monkeypatch, migoto):
    """A GIMI loader whose packages come from memory instead of GitHub."""
    game = tmp_path / "game"
    game.mkdir()
    (game / "GenshinImpact.exe").write_bytes(b"MZ the game")
    mods = migoto.ModLoader("GIMI", tmp_path / "migoto", game)

    payloads = {
        "XXMI": _zip({"d3d11.dll": b"MZ migoto", "d3dcompiler_47.dll": b"MZ compiler",
                      "3dmloader.dll": b"MZ loader"}),
        "GIMI": _zip({"d3dx.ini": TEMPLATE_INI.encode(), "Core/GIMI/main.ini": b"; main",
                      "ShaderFixes/fix.txt": b"; fix"}),
    }
    versions = {"XXMI": "1.1.7", "GIMI": "8.9.1"}
    manifests = {"XXMI": {"version": "1.1.7", "signatures": {"d3d11.dll": ""}}}

    def fake_release(pkg, **_kw):
        return migoto.Release(versions[pkg.name], f"memory://{pkg.name}",
                              pkg.asset % versions[pkg.name], "",
                              f"memory://{pkg.name}/Manifest.json" if pkg.name in manifests else "")

    class _Answer:
        def __init__(self, payload):
            self._payload = payload

        def json(self):
            return self._payload

    monkeypatch.setattr(migoto.requests, "get",
                        lambda url, **kw: _Answer(manifests[url.split("/")[-2]]))
    monkeypatch.setattr(migoto, "latest_release", fake_release)
    monkeypatch.setattr(migoto.ModLoader, "_download",
                        staticmethod(lambda url, progress, text: payloads[url.removeprefix("memory://")]))
    # Neither of these may ask for a password in a test run.
    flagged: set[Path] = set()
    monkeypatch.setattr(migoto, "is_immutable", lambda path: Path(path) in flagged)
    monkeypatch.setattr(migoto, "set_immutable",
                        lambda path, on: (flagged.add(Path(path)) if on else
                                          flagged.discard(Path(path))) or True)
    monkeypatch.setattr(migoto, "screen_size", lambda: (2560, 1440))
    return mods, versions, flagged


# ── installing ───────────────────────────────────────────────────────────────
def test_install_lays_out_the_libraries_and_the_importer(migoto, loader):
    mods, versions, _ = loader
    mods.install(Progress())
    for name in migoto.LIB_FILES:
        assert (mods.libs_dir / name).exists()
    assert mods.template_ini().exists()
    assert (mods.importer_dir / "Core" / "GIMI" / "main.ini").exists()
    assert mods.ready()
    assert [p.name for p in mods.packages()] == ["XXMI", "GIMI"]
    for pkg in mods.packages():
        assert mods.installed_version(pkg) == versions[pkg.name]
    assert mods.version() == "8.9.1"


def test_a_second_install_only_fetches_what_changed(migoto, loader, monkeypatch):
    mods, _, _ = loader
    mods.install(Progress())
    fetched = []
    monkeypatch.setattr(migoto.ModLoader, "_download",
                        staticmethod(lambda url, p, t: fetched.append(url)))
    mods.install(Progress())
    assert fetched == []


def test_installing_puts_it_beside_the_game_straight_away(loader):
    mods, _, _ = loader
    mods.install(Progress())
    assert mods.in_game_folder()
    assert (mods.game_dir / "d3dx.ini").is_file()


def test_an_unsigned_download_is_refused(migoto, loader, monkeypatch):
    mods, _, _ = loader
    monkeypatch.setattr(migoto, "latest_release",
                        lambda pkg, **kw: migoto.Release("1.1.7", "memory://XXMI",
                                                         pkg.asset % "1.1.7", "bm90IGEgc2ln"))
    monkeypatch.setattr(migoto, "verify", lambda pkg, data, signature: False)
    with pytest.raises(StepError, match="signature"):
        mods.install(Progress())


# ── getting it in place ──────────────────────────────────────────────────────
def test_deploy_puts_the_whole_loader_beside_the_game(loader):
    mods, _, _ = loader
    mods.install(Progress())
    game = mods.game_dir
    assert (game / "d3d11.dll").read_bytes() == b"MZ migoto"
    assert (game / "d3dcompiler_47.dll").read_bytes() == b"MZ compiler"
    assert (game / "Core" / "GIMI" / "main.ini").read_text() == "; main"
    assert (game / "ShaderFixes" / "fix.txt").read_text() == "; fix"
    assert mods.mods_dir() == game / "Mods" and mods.mods_dir().is_dir()


def test_the_libraries_are_also_kept_out_of_the_games_reach(loader):
    """So one the anti-cheat deleted can be put back without a download."""
    mods, _, _ = loader
    mods.install(Progress())
    assert (mods.libs_dir / "d3d11.dll").exists()
    assert mods.libs_dir not in mods.game_dir.parents


def test_a_library_the_game_deleted_is_put_back(loader):
    mods, _, _ = loader
    mods.install(Progress())
    (mods.game_dir / "d3d11.dll").unlink()
    mods.deploy("GenshinImpact.exe")
    assert (mods.game_dir / "d3d11.dll").read_bytes() == b"MZ migoto"


def test_the_loader_is_made_immutable_so_the_game_cannot_take_it(loader):
    mods, _, flagged = loader
    mods.install(Progress())
    assert mods.game_dir / "d3d11.dll" in flagged


def test_it_says_so_when_it_cannot_protect_the_loader(migoto, loader, monkeypatch):
    mods, _, _ = loader
    monkeypatch.setattr(migoto, "set_immutable", lambda path, on: False)
    lines = []
    mods.install(Progress(log_line=lines.append))
    assert any("anti-cheat may delete it" in line for line in lines)
    assert mods.in_game_folder()                    # and it still deployed


def test_deploy_says_what_is_missing_rather_than_half_doing_it(loader):
    mods, _, _ = loader
    mods.install(Progress())
    (mods.libs_dir / "d3d11.dll").unlink()
    with pytest.raises(StepError, match="d3d11.dll"):
        mods.deploy("GenshinImpact.exe")


def test_deploy_needs_a_game_to_load_into(loader):
    mods, _, _ = loader
    mods.install(Progress())
    (mods.game_dir / "GenshinImpact.exe").unlink()
    with pytest.raises(StepError, match="GenshinImpact.exe"):
        mods.deploy("GenshinImpact.exe")


# ── d3dx.ini ─────────────────────────────────────────────────────────────────
def test_the_ini_names_the_game_as_the_target(loader):
    """Without it 3dmigoto decides it is in the wrong process and turns off."""
    mods, _, _ = loader
    mods.install(Progress())
    written = (mods.game_dir / "d3dx.ini").read_bytes().decode()
    assert _sections(written)["Loader"] == {"target": "GenshinImpact.exe"}
    # The injector's own settings are commented out, not deleted.
    assert ";loader = XXMI Launcher.exe" in written
    assert ";require_admin = true" in written


def test_the_ini_enforces_the_rendering_settings_the_mods_assume(loader):
    mods, _, _ = loader
    mods.install(Progress())
    rendering = _sections((mods.game_dir / "d3dx.ini").read_text())["Rendering"]
    assert rendering["texture_hash"] == "0"
    assert rendering["track_texture_updates"] == "0"
    assert rendering["track_region_hashes"] == "0"
    assert rendering["allow_buffer_resize"] == "1"
    assert rendering["shader_hash"] == "3dmigoto"           # nothing else is touched


def test_the_ini_is_quiet_by_default_and_keeps_a_crash_handler(loader):
    mods, _, _ = loader
    mods.install(Progress())
    logging = _sections((mods.game_dir / "d3dx.ini").read_text())["Logging"]
    assert logging["calls"] == "0" and logging["debug"] == "0"
    assert logging["unbuffered"] == "0"
    assert logging["show_warnings"] == "0"                  # muted by default
    assert logging["crash"] == "1"


def test_loader_options_reach_the_ini(migoto, loader):
    mods, _, _ = loader
    mods.install(Progress())
    mods.set_options(migoto.Options(enable_hunting=True, dump_shaders=True, debug_logging=True,
                                    mute_warnings=False, enforce_rendering=False))
    mods.deploy("GenshinImpact.exe")
    ini = _sections((mods.game_dir / "d3dx.ini").read_text())
    assert ini["Hunting"]["hunting"] == "2"
    assert ini["Hunting"]["marking_actions"] == "clipboard hlsl asm regex"
    assert ini["Logging"]["debug"] == "1"
    assert ini["Logging"]["show_warnings"] == "1"
    assert ini["Rendering"]["texture_hash"] == "1"          # enforcement off
    assert mods.options().enable_hunting


def test_the_importers_own_ini_is_only_ever_read(loader):
    mods, _, _ = loader
    mods.install(Progress())
    assert mods.template_ini().read_bytes() == TEMPLATE_INI.encode()


def test_the_ini_keeps_its_comments_and_its_line_endings(loader):
    """A mod maker reads that file to find out what every setting does."""
    mods, _, _ = loader
    mods.install(Progress())
    written = (mods.game_dir / "d3dx.ini").read_bytes().decode()
    assert "; Target process to load into:" in written
    assert "\n" not in written.replace("\r\n", "")
    system = written.split("[System]")[1].split("[Rendering]")[0]
    assert "screen_width = 2560" in system and "screen_height = 1440" in system


def test_a_commented_out_setting_is_not_mistaken_for_the_real_one(migoto):
    ini = migoto.IniText("[Logging]\n;debug = 1\ndebug = 0\n")
    ini.set("Logging", "debug", 1)
    assert ini.text() == "[Logging]\n;debug = 1\ndebug = 1\n"


def test_commenting_out_a_setting_leaves_it_where_it_was(migoto):
    ini = migoto.IniText("[Loader]\ntarget = x\nloader = y\n\n[Other]\nloader = keep\n")
    ini.comment_out("Loader", "loader")
    assert ini.text() == "[Loader]\ntarget = x\n;loader = y\n\n[Other]\nloader = keep\n"


# ── the prefix ───────────────────────────────────────────────────────────────
def test_the_prefix_is_told_to_prefer_the_loader(migoto, winereg, loader, tmp_path):
    mods, _, _ = loader
    mods.install(Progress())
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    (prefix / "user.reg").write_text("WINE REGISTRY Version 2\n\n"
                                     "[Software\\\\Wine\\\\DllOverrides] 1\n"
                                     '"d3d11"="native"\n')
    (prefix / "system.reg").write_text("WINE REGISTRY Version 2\n")
    mods.deploy("GenshinImpact.exe", prefix=prefix)

    overrides = winereg.dll_overrides(prefix)
    assert overrides["d3d11"] == "native,builtin"
    assert overrides["d3dcompiler_47"] == "native,builtin"
    # Compiling a mod's shaders must not look like a hung GPU.
    assert winereg.values(prefix, migoto.GRAPHICS_DRIVERS, registry="system.reg") == \
        {"TdrDelay": f"dword:{migoto.TDR_DELAY_SECONDS:08x}"}
    # And the anti-cheat's drivers, which cannot load under Wine anyway.
    for service in migoto.ANTICHEAT_SERVICES:
        assert winereg.values(prefix, f"System\\CurrentControlSet\\Services\\{service}",
                              registry="system.reg") == {"Start": "dword:00000004"}


def test_dxvks_own_libraries_are_left_alone(migoto, loader, tmp_path):
    """3dmigoto chain-loads DXVK; taking its DXGI away would break both."""
    assert "dxgi" not in migoto.WINE_OVERRIDES
    assert "d3d10core" not in migoto.WINE_OVERRIDES


# ── keeping it out of the game's folder (the XXMI placement) ─────────────────
@pytest.fixture
def outside(tmp_path, monkeypatch, migoto, loader):
    """The same loader, set up the way a game with an anti-cheat needs it."""
    mods, versions, flagged = loader
    away = migoto.ModLoader("GIMI", mods.root, mods.game_dir, outside=True)
    return away, versions, flagged


def test_staging_puts_the_whole_loader_outside_the_game_folder(outside):
    mods, _, _ = outside
    mods.install(Progress())
    folder = mods.stage("GenshinImpact.exe")

    assert folder == mods.loader_dir
    assert folder != mods.game_dir
    for name in ("d3d11.dll", "d3dcompiler_47.dll", "3dmloader.dll", "d3dx.ini"):
        assert (folder / name).is_file(), name
    assert (folder / "Core" / "GIMI" / "main.ini").is_file()
    assert (folder / "ShaderFixes" / "fix.txt").is_file()
    assert (folder / "Mods").is_dir()


def test_the_game_folder_is_left_exactly_as_the_installer_left_it(outside):
    """The whole point: an anti-cheat auditing its own folder finds nothing."""
    mods, _, _ = outside
    mods.install(Progress())
    mods.stage("GenshinImpact.exe")
    assert sorted(p.name for p in mods.game_dir.iterdir()) == ["GenshinImpact.exe"]


def test_an_older_playrax_deployment_is_cleared_out_of_the_game_folder(outside, loader):
    """Upgrading from the placement that got the game killed has to undo it."""
    beside, _, _ = loader
    beside.install(Progress())
    beside.deploy("GenshinImpact.exe")
    assert (beside.game_dir / "d3d11.dll").is_file()

    mods, _, _ = outside
    mods.stage("GenshinImpact.exe")
    assert sorted(p.name for p in mods.game_dir.iterdir()) == ["GenshinImpact.exe"]
    assert (mods.loader_dir / "d3d11.dll").is_file()


def test_mods_from_the_old_placement_are_carried_over(outside, loader):
    beside, _, _ = loader
    beside.install(Progress())
    beside.deploy("GenshinImpact.exe")
    (beside.mods_dir() / "Amber Redress").mkdir(parents=True)
    (beside.mods_dir() / "Amber Redress" / "mod.ini").write_text("; a mod")

    mods, _, _ = outside
    mods.stage("GenshinImpact.exe")
    assert (mods.mods_dir() / "Amber Redress" / "mod.ini").read_text() == "; a mod"
    assert not (mods.game_dir / "Mods").exists()


def test_a_carried_over_mod_never_overwrites_a_newer_one(outside, loader):
    beside, _, _ = loader
    beside.install(Progress())
    (beside.game_dir / "Mods" / "Shared").mkdir(parents=True)
    (beside.game_dir / "Mods" / "Shared" / "mod.ini").write_text("; old")
    mods, _, _ = outside
    (mods.mods_dir() / "Shared").mkdir(parents=True)
    (mods.mods_dir() / "Shared" / "mod.ini").write_text("; new")

    mods.adopt_mods()
    assert (mods.mods_dir() / "Shared" / "mod.ini").read_text() == "; new"


def test_the_loader_folder_stands_in_for_the_game_folder(outside):
    """The working directory moves, so relative paths have to keep resolving."""
    mods, _, _ = outside
    (mods.game_dir / "config.ini").write_text("[game]\n")
    (mods.game_dir / "GenshinImpact_Data").mkdir()
    (mods.game_dir / "GenshinImpact_Data" / "app.info").write_text("Genshin")
    mods.install(Progress())
    folder = mods.stage("GenshinImpact.exe")

    assert (folder / "config.ini").read_text() == "[game]\n"
    assert (folder / "GenshinImpact_Data" / "app.info").read_text() == "Genshin"
    assert (folder / "config.ini").is_symlink()
    # and writing through one lands where the game expects it
    (folder / "config.ini").write_text("[game]\nchanged\n")
    assert (mods.game_dir / "config.ini").read_text() == "[game]\nchanged\n"


def test_the_links_follow_a_game_update(outside):
    mods, _, _ = outside
    (mods.game_dir / "old.pak").write_bytes(b"old")
    mods.install(Progress())
    mods.stage("GenshinImpact.exe")
    assert (mods.loader_dir / "old.pak").is_symlink()

    (mods.game_dir / "old.pak").unlink()
    (mods.game_dir / "new.pak").write_bytes(b"new")
    mods.stage("GenshinImpact.exe")
    assert not (mods.loader_dir / "old.pak").exists()
    assert not (mods.loader_dir / "old.pak").is_symlink()
    assert (mods.loader_dir / "new.pak").is_symlink()


def test_the_loaders_own_files_are_never_linked_over(outside):
    """A game shipping its own d3d11.dll must not shadow 3dmigoto's."""
    mods, _, _ = outside
    (mods.game_dir / "d3d11.dll").write_bytes(b"the game's own")
    mods.install(Progress())
    folder = mods.stage("GenshinImpact.exe")
    assert not (folder / "d3d11.dll").is_symlink()
    assert (folder / "d3d11.dll").read_bytes() == (mods.libs_dir / "d3d11.dll").read_bytes()


def test_a_library_the_game_brought_itself_is_not_taken_away(outside):
    """Clearing out our own deployment must not clear out the game's files."""
    mods, _, _ = outside
    mods.install(Progress())
    (mods.game_dir / "d3dcompiler_47.dll").write_bytes(b"MZ the game's own compiler")
    mods.stage("GenshinImpact.exe")
    assert (mods.game_dir / "d3dcompiler_47.dll").read_bytes() == b"MZ the game's own compiler"


def test_our_own_deployment_is_still_cleared_away(outside, loader):
    beside, _, _ = loader
    beside.install(Progress())
    beside.deploy("GenshinImpact.exe")
    mods, _, _ = outside
    mods.stage("GenshinImpact.exe")
    for name in mods.libs_dir.iterdir():
        assert not (mods.game_dir / name.name).exists(), name.name


def test_the_ini_beside_the_loader_still_names_the_game(outside):
    """It is the only thing that tells 3dmigoto it is in the right process.

    Loaded from outside the game's folder, ``verify_intended_target`` reads the
    ``d3dx.ini`` next to itself and matches ``[Loader] target`` against the
    executable – so this line is what switches the loader on at all.
    """
    mods, _, _ = outside
    mods.install(Progress())
    folder = mods.stage("GenshinImpact.exe")
    ini = _sections((folder / "d3dx.ini").read_text())
    assert ini["Loader"]["target"] == "GenshinImpact.exe"
    assert not (mods.game_dir / "d3dx.ini").exists()


def test_the_prefix_is_told_to_search_the_working_directory_first(migoto, winereg,
                                                                 outside, tmp_path):
    """Without this the game finds DXVK's d3d11 in system32 and never ours."""
    mods, _, _ = outside
    mods.install(Progress())
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    (prefix / "user.reg").write_text("WINE REGISTRY Version 2\n")
    (prefix / "system.reg").write_text("WINE REGISTRY Version 2\n")
    mods.stage("GenshinImpact.exe", prefix=prefix)

    assert winereg.values(prefix, migoto.SESSION_MANAGER, registry="system.reg") == \
        {migoto.SAFE_DLL_SEARCH: "dword:00000000"}


def test_the_search_order_is_left_alone_for_a_game_that_does_not_need_it(migoto, winereg,
                                                                        loader, tmp_path):
    mods, _, _ = loader
    mods.install(Progress())
    prefix = tmp_path / "prefix"
    prefix.mkdir()
    (prefix / "user.reg").write_text("WINE REGISTRY Version 2\n")
    (prefix / "system.reg").write_text("WINE REGISTRY Version 2\n")
    mods.deploy("GenshinImpact.exe", prefix=prefix)
    assert winereg.values(prefix, migoto.SESSION_MANAGER, registry="system.reg") == {}


def test_staging_never_asks_for_a_password(outside, migoto, monkeypatch):
    """The immutable flag was the old answer and it needed root. Not any more."""
    mods, _, _ = outside
    mods.install(Progress())

    def refuse(*_a, **_kw):
        raise AssertionError("staging must not touch the immutable flag")

    monkeypatch.setattr(migoto, "set_immutable", refuse)
    mods.stage("GenshinImpact.exe")


def test_staging_says_what_is_missing_rather_than_half_doing_it(outside):
    mods, _, _ = outside
    with pytest.raises(StepError):
        mods.stage("GenshinImpact.exe")


# ── taking it back out ───────────────────────────────────────────────────────
def test_removing_it_leaves_the_game_folder_as_it_was(loader):
    mods, _, flagged = loader
    mods.install(Progress())
    mods.remove_from_game()
    assert sorted(p.name for p in mods.game_dir.iterdir()) == ["GenshinImpact.exe"]
    assert not mods.in_game_folder()
    assert mods.game_dir / "d3d11.dll" not in flagged      # the flag came off first


def test_mods_somebody_installed_are_never_thrown_away(loader):
    mods, _, _ = loader
    mods.install(Progress())
    (mods.mods_dir() / "Skin").mkdir()
    (mods.mods_dir() / "Skin" / "mod.ini").write_text("keep me")
    mods.remove_from_game()
    assert (mods.mods_dir() / "Skin" / "mod.ini").read_text() == "keep me"
    mods.remove()
    assert not mods.root.exists()
    assert (mods.mods_dir() / "Skin" / "mod.ini").read_text() == "keep me"


def test_the_old_injector_entry_point_still_puts_it_in_place(loader):
    """The extensions that have not been regenerated call this one."""
    mods, _, _ = loader
    mods.install(Progress())
    mods.remove_from_game()
    assert mods.injector_command("GenshinImpact.exe") == "%command%"
    assert mods.in_game_folder()


# ── the mods themselves ──────────────────────────────────────────────────────
def test_mods_are_switched_by_renaming(loader):
    mods, _, _ = loader
    mods.install(Progress())
    (mods.mods_dir() / "Skin").mkdir()
    (mods.mods_dir() / "Skin" / "mod.ini").write_text("x")
    found = mods.mods()
    assert [m["name"] for m in found] == ["Skin"]
    assert found[0]["enabled"]
    mods.set_enabled(found[0], False)
    off = mods.mods()[0]
    assert off["name"] == "Skin" and not off["enabled"]
    assert off["path"].name == "DISABLED_Skin"
    mods.set_enabled(off, True)
    assert mods.mods()[0]["enabled"]


def test_mods_and_hand_dumped_shader_fixes_survive_an_update(loader):
    mods, _, _ = loader
    mods.install(Progress())
    (mods.mods_dir() / "Skin").mkdir()
    (mods.mods_dir() / "Skin" / "mod.ini").write_text("keep me")
    (mods.game_dir / "ShaderFixes" / "mine.txt").write_text("also keep me")
    mods.forget_update_check()
    mods.install(Progress())
    assert (mods.mods_dir() / "Skin" / "mod.ini").read_text() == "keep me"
    assert (mods.game_dir / "ShaderFixes" / "mine.txt").read_text() == "also keep me"
    assert (mods.game_dir / "ShaderFixes" / "fix.txt").read_text() == "; fix"


def test_adding_a_mod_zip_strips_its_wrapping_folder(loader, tmp_path):
    mods, _, _ = loader
    mods.install(Progress())
    archive = tmp_path / "Cool Mod.zip"
    archive.write_bytes(_zip({"Cool Mod/mod.ini": b"x", "Cool Mod/tex.dds": b"y"}))
    assert mods.add(archive) == "Cool Mod"
    assert (mods.mods_dir() / "Cool Mod" / "mod.ini").exists()


def test_a_mod_zip_cannot_escape_the_mods_folder(loader, tmp_path):
    mods, _, _ = loader
    mods.install(Progress())
    archive = tmp_path / "evil.zip"
    archive.write_bytes(_zip({"../../escaped.txt": b"x", "ok.ini": b"y"}))
    mods.add(archive)
    assert not (tmp_path / "escaped.txt").exists()
    assert (mods.mods_dir() / "evil" / "ok.ini").exists()


@pytest.mark.parametrize("folder, name", [("DISABLED_Skin", "Skin"), ("DISABLED Skin", "Skin"),
                                          ("disabledSkin", "Skin"), ("DISABLED_My_Skin", "My_Skin")])
def test_a_mod_another_manager_switched_off_can_be_switched_back_on(loader, folder, name):
    mods, _, _ = loader
    mods.install(Progress())
    (mods.mods_dir() / folder).mkdir()
    [mod] = mods.mods()
    assert mod["name"] == name and not mod["enabled"]
    mods.set_enabled(mod, True)
    assert (mods.mods_dir() / name).is_dir()


def test_a_newer_copy_of_a_mod_that_is_off_replaces_it_and_leaves_it_off(loader, tmp_path):
    mods, _, _ = loader
    mods.install(Progress())
    (mods.mods_dir() / "DISABLED_Skin").mkdir()
    archive = tmp_path / "Skin.zip"
    archive.write_bytes(_zip({"Skin/mod.ini": b"new"}))
    mods.add(archive)
    [mod] = mods.mods()
    assert not mod["enabled"] and (mod["path"] / "mod.ini").read_text() == "new"


def test_a_broken_archive_leaves_nothing_behind(loader, tmp_path):
    mods, _, _ = loader
    mods.install(Progress())
    (tmp_path / "Bad.zip").write_bytes(b"not a zip at all")
    with pytest.raises(Exception):
        mods.add(tmp_path / "Bad.zip")
    assert mods.mods() == [] and list(mods.mods_dir().iterdir()) == []


def test_removing_the_loader_leaves_the_mods_even_when_it_holds_them(outside):
    """The dialog says they stay. They were inside what it deleted."""
    mods, *_ = outside
    mods.install(Progress())
    mods.stage("GenshinImpact.exe")
    (mods.mods_dir() / "Skin").mkdir()
    (mods.mods_dir() / "Skin" / "mod.ini").write_text("mine")
    mods.remove()
    assert (mods.mods_dir() / "Skin" / "mod.ini").read_text() == "mine"
    assert not mods.ready() and list(mods.loader_dir.iterdir()) == [mods.mods_dir()]


def test_a_version_with_two_digits_is_read_whole(migoto, monkeypatch):
    class Answer:
        def json(self):
            return {"tag_name": "v10.1.2", "body": "", "assets": [
                {"name": "XXMI-PACKAGE-v10.1.2.zip", "browser_download_url": "https://x"}]}
    monkeypatch.setattr(migoto.requests, "get", lambda *a, **k: Answer())
    assert migoto.latest_release(migoto.LIBS).version == "10.1.2"


def test_windows_path_is_on_the_z_drive(migoto):
    assert migoto.windows_path(Path("/home/x/games/GI")) == "Z:\\home\\x\\games\\GI"


def test_every_importer_is_a_known_one(migoto):
    for key, model in migoto.IMPORTERS.items():
        assert model.package.name == key
        assert "%s" in model.package.asset and "/" in model.package.repo
        assert model.exe.endswith(".exe") and model.rendering
    with pytest.raises(KeyError):
        migoto.ModLoader("NOPE", Path("/tmp/x"), Path("/tmp/y"))


# ── the Mods page ────────────────────────────────────────────────────────────
class _Ctl:
    """The little a Mods page asks of a game's controller."""

    def __init__(self, loader, installed):
        from playrax.api.run import GameSpec
        self._loader, self._installed = loader, installed
        self.spec = GameSpec(key="demo", name="Demo")
        self.enabled = True
        self.installs = 0

    def mod_loader(self):
        return self._loader

    def installed(self):
        return self._installed

    def busy(self):
        return False

    def install_mods(self):
        self.installs += 1
        return True

    def mods_enabled(self):
        return self.enabled

    def set_mods_enabled(self, on):
        self.enabled = on


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_mods_cannot_be_set_up_before_the_game_is(qapp, loader, migoto_mods):
    """The loader goes into the game's folder – there is nothing to install into."""
    mods, _, _ = loader
    ctl = _Ctl(mods, installed=False)
    page = migoto_mods.ModsPage(ctl)
    assert not page.install_btn.isEnabled()
    assert not page.use_mods.isEnabled()
    assert page.blocked.isVisible() or page.blocked.text()
    page._install()                                  # even called directly, it does nothing
    assert ctl.installs == 0


def test_the_mods_page_opens_up_once_the_game_is_there(qapp, loader, migoto_mods):
    mods, _, _ = loader
    mods.install(Progress())
    ctl = _Ctl(mods, installed=True)
    page = migoto_mods.ModsPage(ctl)
    assert page.install_btn.isEnabled()
    assert page.use_mods.isEnabled() and page.use_mods.isChecked()
    assert not page.blocked.text()
    page._install()
    assert ctl.installs == 1
    page._set_option("enable_hunting", True)
    assert mods.options().enable_hunting
