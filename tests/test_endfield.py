"""Arknights: Endfield downloads – the part that used to look like a hang.

The game is ~43 packages of a gibibyte each. What made a working download
indistinguishable from a stuck one was counting whole packages instead of
bytes, re-reading gigabytes of already-downloaded data in silence, and
starting a part again from zero every time anything went wrong. These cover
the three.
"""

from __future__ import annotations

import hashlib
import http.server
import threading
from pathlib import Path

import pytest

from conftest import load_extension


@pytest.fixture(scope="module")
def endfield():
    return load_extension("arknights_endfield").game


# ── a server that can be told to misbehave ───────────────────────────────────
class _Serve(http.server.BaseHTTPRequestHandler):
    body = b""
    cut_after: int | None = None       # close the connection mid-transfer
    allow_range = True
    ranges_seen: list[str] = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        start = 0
        header = self.headers.get("Range")
        if header:
            type(self).ranges_seen.append(header)
        if header and self.allow_range:
            start = int(header.split("=")[1].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range",
                             f"bytes {start}-{len(self.body) - 1}/{len(self.body)}")
        else:
            self.send_response(200)
        payload = self.body[start:]
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.cut_after is not None:
            # Promise the whole body, send part of it, hang up – which is
            # exactly what hg-cdn does, and what requests reports as an
            # IncompleteRead.
            self.wfile.write(payload[:self.cut_after])
            self.close_connection = True
            return
        self.wfile.write(payload)


@pytest.fixture
def server():
    _Serve.ranges_seen = []
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Serve)
    thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield httpd
    httpd.shutdown()


def _pack(server, body: bytes, name: str = "part.zip.001") -> dict:
    _Serve.body = body
    _Serve.cut_after = None
    _Serve.allow_range = True
    port = server.server_address[1]
    return {"url": f"http://127.0.0.1:{port}/{name}",
            "md5": hashlib.md5(body).hexdigest(),
            "package_size": str(len(body))}


def _tally(endfield, progress, total):
    return endfield.Tally(progress, total, "test")


# ── what the size actually is ────────────────────────────────────────────────
def test_the_size_is_read_from_the_field_the_api_actually_sends(endfield):
    """Gryphline sends `package_size`, as a string. Reading `size` gave 0.0 GB."""
    assert endfield.pack_size({"package_size": "1073741824"}) == 1073741824
    assert endfield.pack_size({"size": 500}) == 500
    assert endfield.pack_size({"package_size": ""}) == 0
    assert endfield.pack_size({}) == 0


# ── downloading ──────────────────────────────────────────────────────────────
def test_a_package_downloads_and_is_checked(endfield, server, tmp_path):
    from playrax.api.run import Progress
    body = b"endfield" * 4096
    pack = _pack(server, body)
    progress = Progress()
    tally = _tally(endfield, progress, len(body))
    out = endfield.download_pack(pack, tmp_path, progress, tally)
    assert out.read_bytes() == body
    assert tally.done == len(body)


def test_progress_is_counted_in_bytes_not_in_packages(endfield, server, tmp_path):
    """The bar has to move during a one-gibibyte file, not after it."""
    from playrax.api.run import Progress
    seen = []
    progress = Progress(report=lambda text, done, total: seen.append(done))
    body = b"x" * (3 << 20)
    tally = _tally(endfield, progress, len(body))
    endfield.download_pack(_pack(server, body), tmp_path, progress, tally)
    assert seen, "nothing reported progress at all"
    assert max(seen) <= len(body)


def test_a_package_already_here_and_correct_is_kept(endfield, server, tmp_path):
    from playrax.api.run import Progress
    body = b"already" * 2048
    pack = _pack(server, body)
    (tmp_path / "part.zip.001").write_bytes(body)
    progress = Progress()
    endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert _Serve.ranges_seen == []          # it never asked the server for anything


def test_checking_what_is_already_here_reports_progress(endfield, server, tmp_path):
    """43 GiB of silent MD5 is exactly what 'stuck forever' looked like."""
    from playrax.api.run import Progress
    body = b"y" * (9 << 20)
    pack = _pack(server, body)
    (tmp_path / "part.zip.001").write_bytes(body)
    seen = []
    progress = Progress(report=lambda text, done, total: seen.append(done))
    endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert seen, "checking an existing package said nothing while it read"


def test_half_a_package_is_resumed_rather_than_fetched_again(endfield, server, tmp_path):
    from playrax.api.run import Progress
    body = b"z" * (2 << 20)
    pack = _pack(server, body)
    half = len(body) // 2
    (tmp_path / "part.zip.001").write_bytes(body[:half])
    progress = Progress()
    out = endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert out.read_bytes() == body
    assert _Serve.ranges_seen == [f"bytes={half}-"]


def test_a_server_that_will_not_resume_starts_the_package_again(endfield, server, tmp_path):
    from playrax.api.run import Progress
    body = b"w" * (1 << 20)
    pack = _pack(server, body)
    _Serve.allow_range = False
    (tmp_path / "part.zip.001").write_bytes(body[: len(body) // 2])
    progress = Progress()
    out = endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert out.read_bytes() == body


def test_a_package_that_does_not_match_its_checksum_is_not_kept(endfield, server, tmp_path):
    from playrax.api.run import Progress, StepError
    body = b"good" * 1024
    pack = _pack(server, body)
    pack["md5"] = "0" * 32
    progress = Progress()
    with pytest.raises(StepError, match="checksum"):
        endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert not (tmp_path / "part.zip.001").exists()


def test_a_wrong_file_already_here_is_replaced(endfield, server, tmp_path):
    from playrax.api.run import Progress
    body = b"right" * 2048
    pack = _pack(server, body)
    (tmp_path / "part.zip.001").write_bytes(b"wrong" * 2048)
    progress = Progress()
    out = endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert out.read_bytes() == body


def test_cancelling_stops_the_download(endfield, server, tmp_path):
    import threading as _threading
    from playrax.api.run import Cancelled, Progress
    body = b"c" * (4 << 20)
    pack = _pack(server, body)
    cancel = _threading.Event()
    cancel.set()
    progress = Progress(cancel=cancel)
    with pytest.raises(Cancelled):
        endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))


# ── a connection that drops, which on a 53 GiB download is normal ────────────
def test_a_dropped_connection_is_picked_up_where_it_left_off(endfield, server, tmp_path,
                                                             monkeypatch):
    """hg-cdn cuts a connection every few hundred megabytes. That is not an
    error, it is the weather."""
    from playrax.api.run import Progress
    body = b"q" * (4 << 20)
    pack = _pack(server, body)
    _Serve.cut_after = 1 << 20            # every response stops after a megabyte
    monkeypatch.setattr(endfield, "RETRY_PAUSE", 0.0)
    progress = Progress()
    out = endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert out.read_bytes() == body
    # each attempt asked for the rest, not the whole thing again
    assert len(_Serve.ranges_seen) >= 3
    assert _Serve.ranges_seen[0] != _Serve.ranges_seen[-1]


def test_it_gives_up_eventually_rather_than_retrying_for_ever(endfield, server, tmp_path,
                                                              monkeypatch):
    from playrax.api.run import Progress, StepError
    body = b"r" * (2 << 20)
    pack = _pack(server, body)
    _Serve.cut_after = 0                  # never sends anything at all
    monkeypatch.setattr(endfield, "RETRY_PAUSE", 0.0)
    monkeypatch.setattr(endfield, "MAX_ATTEMPTS", 3)
    progress = Progress()
    with pytest.raises(StepError, match="after 3 attempts"):
        endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))


def test_giving_up_keeps_what_was_downloaded(endfield, server, tmp_path, monkeypatch):
    """"Press Install again" has to mean carrying on, not starting over."""
    from playrax.api.run import Progress, StepError
    body = b"s" * (4 << 20)
    pack = _pack(server, body)
    _Serve.cut_after = 1 << 20
    monkeypatch.setattr(endfield, "RETRY_PAUSE", 0.0)
    monkeypatch.setattr(endfield, "MAX_ATTEMPTS", 2)
    progress = Progress()
    with pytest.raises(StepError):
        endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    kept = (tmp_path / "part.zip.001").stat().st_size
    assert kept > 0, "everything downloaded was thrown away"


def test_a_checksum_failure_is_not_retried(endfield, server, tmp_path, monkeypatch):
    """Asking again for a file the server sent correctly changes nothing."""
    from playrax.api.run import Progress, StepError
    body = b"t" * 4096
    pack = _pack(server, body)
    pack["md5"] = "0" * 32
    monkeypatch.setattr(endfield, "RETRY_PAUSE", 0.0)
    progress = Progress()
    with pytest.raises(StepError, match="checksum"):
        endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert len(_Serve.ranges_seen) == 0


def test_a_file_bigger_than_the_package_is_started_again(endfield, server, tmp_path):
    from playrax.api.run import Progress
    body = b"u" * (1 << 20)
    pack = _pack(server, body)
    (tmp_path / "part.zip.001").write_bytes(body + b"extra" * 4096)
    progress = Progress()
    out = endfield.download_pack(pack, tmp_path, progress, _tally(endfield, progress, len(body)))
    assert out.read_bytes() == body


# ── what it says while it works ──────────────────────────────────────────────
def test_the_tally_says_how_fast_and_how_long(endfield):
    from playrax.api.run import Progress
    said = []
    progress = Progress(report=lambda text, done, total: said.append(text))
    tally = endfield.Tally(progress, 1000, "Endfield 1.5.3")
    tally._last = 0.0
    tally.add(100, "part.001")
    assert said and "Endfield 1.5.3" in said[0] and "part.001" in said[0]


# ── mods, and the anti-cheat that used to end the session ────────────────────
# Endfield ships Anti-Cheat Expert, and ACE audits the folder its executable is
# in. A loader left there is found and the session ends part-way through, which
# is what "works, then crashes" was. XXMI does not put it there either – its
# Endfield package runs in Inject mode – so neither does Playrax.
@pytest.fixture
def installed(endfield, tmp_path, monkeypatch):
    """Endfield, a dwProton and a mod loader, all in a throwaway folder."""
    base = tmp_path / "endfield"
    game = base / "game"
    game.mkdir(parents=True)
    (game / endfield.GAME_EXE).write_bytes(b"MZ the game")
    (game / "Endfield_Data").mkdir()
    proton = base / "proton" / "dwproton-x"
    proton.mkdir(parents=True)
    (proton / "proton").write_text("#!/bin/sh\n")
    prefix = tmp_path / "prefix"
    (prefix / "pfx").mkdir(parents=True)
    for name in ("user.reg", "system.reg"):
        (prefix / "pfx" / name).write_text("WINE REGISTRY Version 2\n")
    for name, value in (("BASE", base), ("GAME_DIR", game), ("MIGOTO_DIR", base / "migoto"),
                        ("PROTON_DIR", base / "proton"), ("PREFIX", prefix),
                        ("SETTINGS_FILE", base / "settings.json")):
        monkeypatch.setattr(endfield, name, value)
    monkeypatch.setattr(endfield, "is_installed", lambda: True)
    monkeypatch.setattr(endfield, "installed_proton", lambda: proton)

    # A mod loader that is "ready", without going anywhere near GitHub.
    # ``endfield.migoto`` is the library extension; its own modules are where
    # the pieces a test pokes at live.
    lib = endfield.migoto.migoto
    mods = endfield.loader()
    mods.libs_dir.mkdir(parents=True, exist_ok=True)
    for name in lib.LIB_FILES:
        (mods.libs_dir / name).write_bytes(b"MZ " + name.encode())
    mods.importer_dir.mkdir(parents=True, exist_ok=True)
    (mods.importer_dir / "d3dx.ini").write_text(
        "[Loader]\n;target = x\nloader = XXMI Launcher.exe\nrequire_admin = true\n"
        "\n[Rendering]\ntexture_hash = 1\n\n[Logging]\ncalls = 1\n")
    (mods.importer_dir / "Core").mkdir(exist_ok=True)
    (mods.importer_dir / "Core" / "main.ini").write_text("; core")
    (mods.importer_dir / "ShaderFixes").mkdir(exist_ok=True)
    monkeypatch.setattr(lib, "screen_size", lambda: (2560, 1440))
    # Nothing here is locked, so nothing may reach for chattr – that is a
    # password prompt in the middle of pressing Play.
    monkeypatch.setattr(lib, "is_immutable", lambda _p: False)
    monkeypatch.setattr(lib, "set_immutable",
                        lambda *a, **k: pytest.fail("Endfield must never ask for root"))
    return endfield, game, mods


def _left_in(game) -> list[str]:
    """What is in the game's folder – which must only ever be its own files."""
    return sorted(p.name for p in game.iterdir())


def test_the_mod_loader_is_kept_out_of_endfields_own_folder(installed):
    """ACE audits the game's folder, so nothing of ours may be in it."""
    ext, game, mods = installed
    ext.save_settings({**ext.settings(), "use_xxmi": True})
    cmd, env, cwd = ext.launch_command()

    assert _left_in(game) == sorted(["Endfield_Data", ext.GAME_EXE])
    assert Path(cwd) == mods.loader_dir
    assert (mods.loader_dir / "d3d11.dll").is_file()


def test_the_game_still_starts_from_its_own_executable(installed):
    """Only the working directory moves; Unity finds its data beside the exe."""
    ext, game, mods = installed
    ext.save_settings({**ext.settings(), "use_xxmi": True})
    cmd, _env, cwd = ext.launch_command()

    assert cmd[-2:] == [str(game / ext.GAME_EXE), "-force-d3d11"]
    assert Path(cwd) != game


def test_the_ini_beside_the_loader_names_endfield_as_the_target(installed):
    ext, _game, mods = installed
    ext.save_settings({**ext.settings(), "use_xxmi": True})
    ext.launch_command()
    ini = (mods.loader_dir / "d3dx.ini").read_text()
    assert f"target = {ext.GAME_EXE}" in ini
    assert ";require_admin" in ini


def test_the_prefix_is_told_to_look_in_the_working_directory_first(installed):
    """Otherwise the game loads DXVK's d3d11 out of system32 and never ours."""
    ext, _game, mods = installed
    ext.save_settings({**ext.settings(), "use_xxmi": True})
    ext.launch_command()
    lib = ext.migoto.migoto
    values = ext.migoto.winereg.values(ext.PREFIX / "pfx", lib.SESSION_MANAGER,
                                       registry="system.reg")
    assert values == {lib.SAFE_DLL_SEARCH: "dword:00000000"}


def test_turning_mods_off_runs_from_the_game_folder_and_leaves_it_clean(installed):
    ext, game, _mods = installed
    ext.save_settings({**ext.settings(), "use_xxmi": False})
    _cmd, _env, cwd = ext.launch_command()
    assert Path(cwd) == game
    assert _left_in(game) == sorted(["Endfield_Data", ext.GAME_EXE])


def test_a_loader_an_older_playrax_left_beside_the_game_is_cleared_away(installed):
    """The placement that got the game killed has to be undone, not added to."""
    ext, game, mods = installed
    lib = ext.migoto.migoto
    for name in lib.LIB_FILES:                      # what an older Playrax deployed
        (game / name).write_bytes((mods.libs_dir / name).read_bytes())
    for name in ("d3dx.ini", "d3d11_log.txt"):      # and what 3dmigoto wrote there
        (game / name).write_text("; left over")
    (game / "Core").mkdir()
    ext.save_settings({**ext.settings(), "use_xxmi": True})
    ext.launch_command()
    assert _left_in(game) == sorted(["Endfield_Data", ext.GAME_EXE])


# ── dwProton, shared and kept current ────────────────────────────────────────
def _build(folder, name):
    (folder / name).mkdir(parents=True)
    (folder / name / "proton").write_text("#!/bin/sh\n")
    return folder / name


def test_the_tenth_build_is_newer_than_the_ninth(endfield, monkeypatch, tmp_path):
    monkeypatch.setattr(endfield, "PROTON_DIR", tmp_path)
    monkeypatch.setattr(endfield.gamekit, "installed_build", lambda family: None)
    _build(tmp_path, "dwproton-11.0-9-x86_64")
    newest = _build(tmp_path, "dwproton-11.0-14-x86_64")
    assert endfield.installed_proton() == newest


def test_gamemode_is_a_program_and_not_a_variable(endfield, monkeypatch, tmp_path):
    """As ``GAMEMODERUN=1`` in the environment it was read by nothing at all."""
    monkeypatch.setattr(endfield, "installed_proton", lambda: tmp_path)
    monkeypatch.setattr(endfield, "is_installed", lambda: True)
    monkeypatch.setattr(endfield, "PREFIX", tmp_path / "prefix")
    monkeypatch.setattr(endfield, "settings", lambda: {**endfield.DEFAULTS, "use_gamemode": True})
    monkeypatch.setattr(endfield.shutil, "which", lambda name: f"/usr/bin/{name}")
    cmd, env, _cwd = endfield.launch_command()
    assert cmd[0] == "gamemoderun" and "GAMEMODERUN" not in env
