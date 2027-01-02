"""RecompLauncher's code in Playrax: getting it, building the engine out of it, and doing everything through that.

Nothing here is their real code, a real download or a real build. GitHub is a
stand-in, the source is a few lines shaped like theirs, and the engine is a
small script that answers in the same way the built one does.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import re
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from playrax.api.run import Cancelled, Progress, StepError

FOLDER = Path(__file__).resolve().parents[1] / "extensions" / "recomp"


@pytest.fixture(scope="session")
def ext(manager):
    record = manager.extensions["recomp"]
    assert not record.error, record.error
    record.instance._timer.stop()                              # nothing is looked for by itself while tests run
    return record.instance


@pytest.fixture(scope="session")
def part(ext):
    return lambda name: importlib.import_module(f"{type(ext).__module__}.{name}")


def game(game_id="zelda", **more) -> dict:
    return {"id": game_id, "name": game_id.title(), "origin": "n64", "systems": ["linux"], "downloads": 5,
            "cover": "https://example.invalid/c.png", **more}


def listing(*apps) -> dict:
    return {"origins": [{"id": "n64", "name": "Nintendo 64"}], "apps": list(apps)}


# ── their releases ───────────────────────────────────────────────────────────
def release(version: str, source: bytes = b"zip", **more) -> dict:
    asset = {"name": f"RecompLauncher-{version}-source.zip", "browser_download_url": f"https://example.invalid/{version}",
             "digest": "sha256:" + hashlib.sha256(source).hexdigest()}
    return {"tag_name": f"v{version}", "prerelease": True, "assets": [asset], **more}


def test_the_newest_release_with_its_source_is_the_one(part):
    pick = part("engine.build").pick
    listed = [release("3", draft=True), {"tag_name": "v2.5", "assets": []}, release("2-beta.1"), release("1")]
    assert pick(listed)["version"] == "2-beta.1"                  # a pre-release counts, a draft does not
    assert pick([]) == {}


def test_a_download_that_is_not_what_github_says_is_thrown_away(part, tmp_path):
    build = part("engine.build")
    got = tmp_path / "file"
    got.write_bytes(b"changed on the way")
    with pytest.raises(StepError):
        build.check_sum(got, release("1", b"what it should be")["assets"][0])
    assert not got.exists()
    got.write_bytes(b"x")
    with pytest.raises(StepError):
        build.check_sum(got, {"name": "file"})                    # no sum to check against


def test_their_source_is_unpacked_without_anything_that_would_climb_out(part, tmp_path):
    build = part("engine.build")
    archive = tmp_path / "s.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("Theirs-1/src-tauri/Cargo.toml", "[package]")
        zipped.writestr("Theirs-1/../../escape.txt", "no")
    found = build.unpack_source(archive, tmp_path / "out" / "work")
    assert found.name == "Theirs-1" and not list(tmp_path.rglob("escape.txt"))


# ── turning their source into the engine's ───────────────────────────────────
def their_source(root: Path, commands=("get_state", "get_catalog", "install", "play", "game_setup")) -> Path:
    src = root / "src-tauri" / "src"
    src.mkdir(parents=True)
    handlers = "".join(f"#[tauri::command]\nasync fn {name}(app: AppHandle, game_id: String) -> Res<()> {{ Ok(()) }}\n" for name in commands)
    (src / "lib.rs").write_text(handlers + '''
pub(crate) fn build_overlay(app: &AppHandle) -> tauri::Result<tauri::WebviewWindow> { todo!() }
fn run() {
    app.manage(App { dir: dir.clone(), note: ")".into() });
    let _ = app.emit("install", ());
    builder.invoke_handler(tauri::generate_handler![''' + ", ".join(commands) + "]);\n}\n", encoding="utf-8")
    (src / "start_wait.rs").write_text("pub fn open(app: &AppHandle, id: &str) -> Option<tauri::WebviewWindow> {\n    None\n}\n", encoding="utf-8")
    (src / "ach.rs").write_text("fn build_toast(app: &AppHandle) -> tauri::Result<W> { x() }\npub fn toast(app: &AppHandle, mut card: Value) { y() }\n",
                                encoding="utf-8")
    (src / "ingame.rs").write_text("pub fn set_hotkeys(app: &AppHandle, on: bool) { z() }\npub fn notify(app: &AppHandle, title: &str, body: &str) { w() }\n",
                                   encoding="utf-8")
    (root / "src-tauri" / "tauri.conf.json").write_text(json.dumps({"version": "1.0", "app": {"windows": [{"label": "main"}]}}), encoding="utf-8")
    return root


def test_the_engine_is_their_code_with_no_window_and_no_launcher(part, tmp_path):
    generate = part("engine.generate")
    root = their_source(tmp_path)
    lacking = generate.prepare(root)
    src = root / "src-tauri" / "src"
    driver = (src / "playrax_driver.rs").read_text()
    assert '"install" => {' in driver and 'arg(&mut args, "gameId")' in driver and "app.manage(App {" in driver
    assert "uninstall" in lacking and "install" not in lacking    # what a release has not is said, not fatal
    assert "playrax_headless()" in (src / "main.rs").read_text()
    assert json.loads((root / "src-tauri" / "tauri.conf.json").read_text())["app"]["windows"] == []
    assert "{\n    return None;" in (src / "start_wait.rs").read_text()
    assert "return Err(tauri::Error::WindowNotFound);" in (src / "lib.rs").read_text()
    assert "return;" in (src / "ingame.rs").read_text() and "playrax-achievement" in (src / "ach.rs").read_text()


def test_a_release_without_what_is_needed_is_refused(part, tmp_path):
    generate = part("engine.generate")
    with pytest.raises(generate.Unfit):
        generate.prepare(their_source(tmp_path, commands=("get_state",)))


def test_a_release_that_will_not_build_is_not_tried_again_and_the_old_engine_stays(part, tmp_path, monkeypatch):
    build = part("engine.build")
    monkeypatch.setattr(build, "missing", lambda: [])
    monkeypatch.setattr(build.generate, "prepare", lambda _source: [])
    source = tmp_path / "s.zip"
    with zipfile.ZipFile(source, "w") as zipped:
        zipped.writestr("T/src-tauri/Cargo.toml", "[package]")
    data = source.read_bytes()
    builder = build.Builder(tmp_path / "engine", None, lambda _url, to, *_a, **_k: Path(to).write_bytes(data))
    builder.folder.mkdir()
    builder.binary.write_bytes(b"the old one")
    (builder.folder / "built.json").write_text(json.dumps({"version": "1", "ours": build.ours()}))

    def broken(*_a):
        raise StepError("error[E0425]")

    monkeypatch.setattr(builder, "_compile", broken)
    new = build.pick([release("2", data)])
    assert builder.wanted(new)
    with pytest.raises(StepError):
        builder.build(new, Progress(), "Building")
    assert builder.binary.read_bytes() == b"the old one" and builder.ready() and not builder.wanted(new)


def test_a_dropped_connection_is_not_held_against_a_release(part, tmp_path, monkeypatch):
    build = part("engine.build")
    monkeypatch.setattr(build, "missing", lambda: [])

    def lost(*_a, **_k):
        raise StepError("the connection was lost")

    builder = build.Builder(tmp_path / "engine", None, lost)
    with pytest.raises(StepError):
        builder.build(build.pick([release("2")]), Progress(), "Building")
    assert not (builder.folder / "failed.json").exists()


def test_what_is_missing_to_build_is_said_with_how_to_get_it(part, tmp_path, monkeypatch):
    build = part("engine.build")
    monkeypatch.setattr(build, "missing", lambda: ["cargo"])
    monkeypatch.setattr(build, "family", lambda: "arch")
    with pytest.raises(StepError, match="pacman"):
        build.Builder(tmp_path, None, None).build({}, Progress(), "")


# ── speaking with it ─────────────────────────────────────────────────────────
ENGINE = '''#!{python}
import json, sys
def say(what): print(json.dumps(what), flush=True)
say({{"ready": "1.0", "commands": ["install", "install_jobs", "fail", "cancel", "pause"]}})
for line in sys.stdin:
    asked = json.loads(line)
    cmd, args, n = asked["cmd"], asked["args"], asked["id"]
    if cmd == "playrax_busy":
        say({{"id": n, "ok": True, "v": False}})
    elif cmd == "fail":
        say({{"id": n, "ok": False, "v": "NEED_COPY|the disc"}})
    elif cmd == "install":
        say({{"id": n, "ok": True, "v": None}})
        if args["id"] == "two-builds" and not args["system"]:
            say({{"e": "install", "p": {{"id": args["id"], "phase": "error", "msg": "PICK_BUILD|v2|a.zip|b.zip"}}}})
            continue
        say({{"e": "install", "p": {{"id": args["id"], "phase": "download", "done": 1, "total": 2}}}})
        if args["id"] == "broken":
            say({{"e": "install", "p": {{"id": args["id"], "phase": "error", "msg": "no space left"}}}})
        elif args["id"] != "slow":
            say({{"e": "install", "p": {{"id": args["id"], "phase": "done"}}}})
    else:
        say({{"id": n, "ok": True, "v": []}})
'''


@pytest.fixture
def service(ext, part, tmp_path, qapp, monkeypatch):
    """A :class:`Service` whose engine is the script above, with nobody's own launcher open."""
    monkeypatch.setattr(part("service"), "launchers", lambda: [])
    made = part("service").Service(ext.api, part("records").Records(tmp_path / "theirs"))
    program = tmp_path / "engine.py"
    program.write_text(ENGINE.format(python=sys.executable))
    program.chmod(0o755)
    made.builder.binary = program
    made.builder.built = lambda: {"version": "1.0"}
    yield made
    made.close()


def test_calls_answers_and_what_went_wrong(service):
    assert service.call("install_jobs") == [] and service.version_now() == "1.0"
    with pytest.raises(StepError, match="NEED_COPY"):
        service.call("fail")
    with pytest.raises(StepError, match="has no 'uninstall'"):
        service.call("uninstall")


def test_their_own_launcher_being_open_is_said_and_nothing_is_started(service, part, monkeypatch):
    monkeypatch.setattr(part("service"), "launchers", lambda: [1234])
    with pytest.raises(StepError):
        service.ensure()
    assert not service.running()


def test_only_their_launcher_counts_and_not_a_games_shortcut(part, tmp_path):
    launchers = part("engine.client").launchers
    for pid, comm, words in ((1, "recomplauncher", b"recomplauncher"), (2, "recomplauncher", b"recomplauncher\0--play\0x"),
                             (3, "bash", b"bash"), (4, "recomp-engine", b"recomp-engine")):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "comm").write_text(comm + "\n")
        (tmp_path / str(pid) / "cmdline").write_bytes(words)
    assert launchers(tmp_path) == [1]


def test_an_install_is_waited_for_and_shown(service, part):
    seen = []
    part("work").install(service, "zelda", Progress(report=lambda *a: seen.append(a)))
    assert seen[-1][1:] == (1, 2)
    with pytest.raises(StepError, match="no space left"):
        part("work").install(service, "broken", Progress())


@pytest.mark.parametrize("quitting, told", [(True, "pause"), (False, "cancel")])
def test_closing_playrax_keeps_what_was_downloaded_and_stop_does_not(service, part, monkeypatch, quitting, told):
    asked, progress = [], Progress()
    real = service.call

    def call(cmd, args=None, **kwargs):
        asked.append(cmd)
        return real(cmd, args, **kwargs)
    monkeypatch.setattr(service, "call", call)

    def stop():
        if quitting:
            progress.quitting.set()
        progress.cancel.set()
    threading.Timer(0.5, stop).start()
    with pytest.raises(Cancelled):
        part("work").install(service, "slow", progress)
    assert told in asked and {"pause": "cancel", "cancel": "pause"}[told] not in asked


def test_a_paused_download_is_paused_where_it_is_done(service, part, monkeypatch):
    asked, progress = [], Progress()
    real = service.call

    def call(cmd, args=None, **kwargs):
        asked.append(cmd)
        return real(cmd, args, **kwargs)
    monkeypatch.setattr(service, "call", call)
    progress.pause.set()                                   # before the first thing it reports
    threading.Timer(0.8, progress.pause.clear).start()
    threading.Timer(1.6, progress.cancel.set).start()
    with pytest.raises(Cancelled):
        part("work").install(service, "slow", progress)
    assert asked[:4] == ["install", "pause", "install_jobs", "install"]


@pytest.mark.parametrize("answer, system", [(0, "linux"), (1, "windows"), (None, None)])
def test_which_build_is_asked_when_their_code_asks(service, part, monkeypatch, answer, system):
    monkeypatch.setattr(service, "on_gui", lambda fn: fn())
    monkeypatch.setattr(service.api.ui, "ask_choice", lambda _t, _s, options, current=0: None if answer is None else options[answer])
    asked = []
    real = service.call
    monkeypatch.setattr(service, "call", lambda cmd, args=None, **k: (asked.append((cmd, dict(args or {}))), real(cmd, args, **k))[1])
    if system is None:
        with pytest.raises(Cancelled):
            part("work").install(service, "two-builds", Progress())
    else:
        part("work").install(service, "two-builds", Progress())
        assert asked[-1][1]["system"] == system and asked[-1][1]["tag"] == "v2"


# ── what is installed ────────────────────────────────────────────────────────
def test_a_release_with_several_games_is_several_games_here(part):
    games, catalogue = part("games"), part("catalogue")
    entries, _ = catalogue.read(listing(game("pack", games=[{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]), game("one")))
    installed = {"pack": {"name": "Pack"}, "one": {"name": "One"}, "unknown": {}}
    assert sorted(games.items(installed, {}, entries, {})) == ["one", "pack--a", "pack--b", "unknown"]
    sets = {"pack": {"games": [{"id": "a", "name": "A"}, {"id": "a2", "name": "A again", "edition_of": "a"}, {"id": "b", "name": "B"}],
                     "editions": {"a": "a2"}}}
    found = games.items(installed, sets, entries, {"ui": {"names": {"one": "Mine"}}})
    assert sorted(found) == ["one", "pack--a2", "pack--b", "unknown"] and found["one"].name == "Mine"
    assert found["pack--a2"].recomp == "pack" and found["pack--a2"].name == "A again"


def test_their_library_is_read_and_half_a_file_changes_nothing(part, tmp_path):
    records = part("records").Records(tmp_path)
    assert records.installed() == {} and records.settings() == {}
    (tmp_path / "library.json").write_text(json.dumps({"installed": {"z": {"path": str(tmp_path)}}, "settings": {"proton": False}}))
    assert records.there("z") and not records.there("y") and records.settings()["proton"] is False
    (tmp_path / "library.json").write_text("{half")
    assert records.there("z")


def test_launch_options_are_written_the_way_their_code_reads_them(ext, part, monkeypatch):
    games = part("games")
    ctl = ext.shelf.controller(games.Item("opts", "opts", "Options"))
    monkeypatch.setattr(ctl, "_with_launch_options",
                        lambda cmd, env: (["gamemoderun", *cmd, "--name", 'two "quoted" words'], {"A": "b c", "RECOMPLAUNCHER_X": "1"}))
    assert ctl.launch_options_text() == '"A=b c" gamemoderun %command% --name "two quoted words"'


@pytest.mark.parametrize("answer, said", [(0, {"deleteFiles": True, "keepSaves": True}), (1, {"deleteFiles": True, "keepSaves": False}),
                                          (2, {"deleteFiles": False, "keepSaves": True}), (None, None)])
def test_removing_asks_the_ways_their_window_does(ext, part, monkeypatch, answer, said):
    games = part("games")
    ctl = ext.shelf.controller(games.Item("gone", "gone", "Gone"))
    calls = []
    monkeypatch.setattr(ext.api.ui, "ask_choice", lambda _t, _s, options, current=0: None if answer is None else options[answer])
    monkeypatch.setattr(ext.shelf.service, "call", lambda cmd, args=None, **_: calls.append((cmd, args)) or {})
    monkeypatch.setattr(ctl, "start", lambda _title, steps, on_success=None: steps[0].run(Progress()) or True)
    ctl._ask_how(True)
    assert calls == ([] if said is None else [("uninstall", {"id": "gone", **said})])


# ── setting up ───────────────────────────────────────────────────────────────
def test_their_answer_about_a_setup_is_read(part):
    setup = part("setup")
    assert setup.read(None).ready, "nothing to set up"
    said = setup.read({"status": {"ready": False, "reason": "copy"}, "needs": "Your disc", "kind": "iso", "copy_extensions": ["iso"],
                       "inputs": [{"id": "dlc", "label": "DLC", "optional": True, "folder": True}, {"id": "gone", "runtime": True}],
                       "settings": [{"id": "pad", "label": "Buttons",
                                     "bindings": {"max": 1, "actions": [{"key": "j", "label": "Jump", "keys": ["A"], "pad": True}]}},
                                    {"id": "scale", "label": "Scale", "slider": {"min": 1, "max": 4, "step": 1, "value": "2x"}}],
                       "actions": [{"id": "wipe", "label": "Clear", "kind": "clear"}]})
    assert [f.id for f in said.files] == ["", "dlc"] and not said.can_run and setup.why_not(said)
    assert said.choices[0].bindings == (("j", "Jump", ("A",), True),) and said.choices[1].slider == (1.0, 4.0, 1.0, "2x")
    assert said.actions[0][3] == "clear"
    said.files[0] = setup.File("", "Your disc", "/a.iso")
    assert said.can_run


def test_keys_go_by_their_names(part):
    from PySide6.QtCore import Qt
    name_of = part("keys").name_of
    assert [name_of(Qt.Key.Key_A), name_of(Qt.Key.Key_F5), name_of(Qt.Key.Key_PageUp), name_of(Qt.Key.Key_Shift)] == ["A", "F5", "Page Up", "Shift"]


# ── the store ────────────────────────────────────────────────────────────────
def test_every_game_that_runs_here_is_in_the_store(ext, part, tmp_path, qapp, monkeypatch):
    monkeypatch.setattr(ext.service, "setup", lambda: None)          # as once their code is built
    catalogue, shop = part("catalogue"), part("shop")
    apps = [game("native"), game("windows", systems=["windows"]), game("mac", systems=["macos"]), game("later", systems=[], soon=True),
            game("robot", ai=True)]
    data = json.dumps(listing(*apps)).encode()
    store = shop.Store(ext.shelf)
    store.catalogue = catalogue.Catalogue(tmp_path / "theirs", tmp_path / "ours", lambda _url, to, *_: Path(to).write_bytes(data))
    assert sorted(e.id for e in store.all()) == ["later", "native", "robot", "windows"]
    console = shop.Catalogue(store)
    assert {o.key for s in console.shelves() for o in s.offers} == {"native", "windows", "later", "robot"}
    found = console.find("nati")
    assert [o.key for o in found] == ["native"] and console.details(found[0]).title == "Native"
    assert console.acts(found[0]), "there is something to do with it in console mode"


def test_a_list_without_games_is_not_kept(part, tmp_path):
    catalogue = part("catalogue")
    made = catalogue.Catalogue(tmp_path / "t", tmp_path / "o", lambda _url, to, *_: Path(to).write_text("{}"))
    with pytest.raises(ValueError):
        made.fetch()
    assert made.entries() == {} and made.stale()


# ── being in Playrax ─────────────────────────────────────────────────────────
def test_it_is_a_store_section_and_console_pages_and_nothing_of_their_screens(ext, manager):
    ids = lambda name: {e.value.id for e in manager.registry.get(name) if e.owner == "recomp"}
    assert "recomp" in ids("store_sections") and {"setup", "settings", "saves", "options"} <= ids("console_pages")
    assert not list(FOLDER.glob("*.js")) and not (FOLDER / "server.py").exists()


def test_words_are_there_in_every_language():
    en, es = (json.loads((FOLDER / "locales" / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "es"))
    assert set(en) == set(es)
    used = set()
    for path in FOLDER.glob("*.py"):
        used |= set(re.findall(r'\btr\("(recomp_[a-z0-9_]+)"', path.read_text(encoding="utf-8")))
    assert used <= set(en), used - set(en)


def test_a_game_goes_by_the_name_of_the_game_itself(part):
    """Pictures and descriptions are looked for under the name, and nobody has any for a project's."""
    games, catalogue = part("games"), part("catalogue")
    entries, _ = catalogue.read(listing(game("wind", name="Wind Recomp", game="The Legend"), game("ship", name="Ship", game="Mask"),
                                        game("two", name="Two Ship", game="Mask")))
    installed = {"wind": {"name": "Wind Recomp"}, "ship": {"name": "Ship"}, "two": {"name": "Two Ship"}}
    assert games.items({"wind": installed["wind"]}, {}, entries, {})["wind"].name == "The Legend"
    assert [games.items(installed, {}, entries, {})[k].name for k in ("ship", "two")] == ["Mask (Ship)", "Mask (Two Ship)"]
    assert games.items(installed, {}, {}, {}, {"wind": "The Legend"})["wind"].name == "The Legend", "before the catalogue is read"
    assert games.items(installed, {}, entries, {"ui": {"game_names": False}})["wind"].name == "Wind Recomp"
    assert games.items(installed, {}, entries, {"ui": {"names": {"wind": "Mine"}}})["wind"].name == "Mine"


def test_the_store_says_how_far_the_building_is_instead_of_showing_games(ext, part, monkeypatch):
    service, shop = ext.service, part("shop")
    console = shop.Catalogue(ext.store)
    builder = service.builder
    monkeypatch.setattr(builder, "built", lambda: {})
    monkeypatch.setattr(builder, "ready", lambda: False)
    asked = []
    monkeypatch.setattr(ext, "prepare_engine", lambda again=False: asked.append(again))
    assert service.setup().state == "starting" and console.shelves() == [] and console.find("x") == []
    needed = []
    monkeypatch.setattr(service, "on_gui", needed.append)
    with pytest.raises(StepError, match="still being set up"):
        service.ensure()                                        # no page builds it by the way
    assert needed == [service.needed]
    monkeypatch.setattr(builder, "phase", "compile")
    monkeypatch.setattr(builder, "began", part("engine.build").time.monotonic() - builder.expected() / 2)
    monkeypatch.setattr(builder, "done", 100)
    monkeypatch.setattr(builder, "total", 484)
    setup, waiting = service.setup(), console.waiting()
    assert setup.state == "building" and 0.4 < setup.share < 0.6 and "100" in setup.text and setup.time
    assert waiting.share == pytest.approx(setup.share, abs=0.01) and setup.time in waiting.text and not waiting.button and asked == [False]
    monkeypatch.setattr(builder, "done", 483)
    assert "100" not in service.setup().text and "483" not in service.setup().text, "their own program, which takes longest"
    monkeypatch.setattr(builder, "began", part("engine.build").time.monotonic() - builder.expected() * 9)        # not 0: that is when the computer was started
    assert builder.going()[0] <= 0.97 and builder.going()[1] == 0, "late is said, and not a time below nothing"
    monkeypatch.setattr(builder, "phase", "")
    monkeypatch.setattr(service, "lacking", ["cmake"])
    waiting = console.waiting()
    assert "cmake" in waiting.text and waiting.button
    waiting.run()
    assert asked[-1] is True
    monkeypatch.setattr(service, "lacking", [])
    monkeypatch.setattr(service, "error", "it broke")
    assert service.setup().state == "failed" and "it broke" in console.waiting().text


def test_playrax_is_told_which_program_the_game_is(ext, part, monkeypatch):
    """The command Playrax starts only waits: the game's window is another program's, and the menu has to know it."""
    shelf, said = ext.shelf, []
    ctl = shelf.controller(part("games").Item("seen", "seen", "Seen"))
    monkeypatch.setattr(shelf, "sync", lambda *a, **k: None)
    monkeypatch.setattr(shelf, "wanted", {"seen": part("games").Item("seen", "seen", "Seen")})
    monkeypatch.setattr(shelf.api.games, "find", lambda _key: ctl)
    monkeypatch.setattr(shelf.api.process, "is_running", lambda _g: False)
    monkeypatch.setattr(shelf.api.process, "preparing", lambda *a: None)
    monkeypatch.setattr(shelf.api.process, "launch", lambda _g, cmd: said.append("launched"))
    monkeypatch.setattr(shelf.api.process, "follow", lambda _g, pid: said.append(pid))
    shelf.game_said({"id": "seen", "state": "running", "pid": 4321})
    assert said == ["launched", 4321]
    shelf.engine_stopped()


def test_a_game_wears_its_own_icon_and_their_logo_only_when_it_has_none(ext, part, monkeypatch):
    from playrax.core import artwork, gamekit

    shelf, games = ext.shelf, part("games")
    item = games.Item("wind", "wind", "The Legend")
    given = gamekit.images(games.RecompGame(shelf, item).assets_dir())
    assert not given.get("icon"), "one given with the game always wins, and nothing is then looked for"
    entries, _ = part("catalogue").read(listing(game("wind", icon="https://example.invalid/wind.png"),
                                             game("bare", developer_avatar="https://example.invalid/face.png")))
    monkeypatch.setattr(shelf.catalogue, "entries", lambda: entries)
    monkeypatch.setattr(shelf.records, "entry", lambda _id: {})
    assert shelf.art("wind", "icon") == entries["wind"].icon
    assert shelf.art("bare", "icon") == "" and Path(shelf.logo()).is_file()
    entry = type("Game", (), {"extension_id": ext.id, "entry": {"key": "bare"}, "name": "Bare", "is_extension": True})()
    assert artwork.from_extensions(entry, "icon") == "" and artwork.from_extensions(entry, "icon", last=True) == shelf.logo()


def test_a_port_that_keeps_the_game_elsewhere_counts_it(part, tmp_path, monkeypatch):
    games = part("games")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    (tmp_path / "recomplauncher.json").write_text('{"saves": ["{install}/save", "{local}/savagewind/save"], "folders": {"logs": [{"path": "{local}/savagewind"}, {"path": "{local}/.."}]}}')
    assert games.outside(str(tmp_path)) == [tmp_path / "data" / "savagewind"]
    assert games.outside(str(tmp_path / "nothing here")) == []


def test_the_building_says_what_it_is_and_what_it_does_to_the_computer(ext, part, monkeypatch):
    """A computer that is suddenly busy, for nothing anybody has asked for, looks as if something bad was going on."""
    import importlib
    main = importlib.import_module("playrax_ext_recomp")
    said, gone, jobs = [], [], []
    monkeypatch.setattr(ext.api.ui, "notice", lambda key, title, text="", **more: said.append((key, title, text, more)))
    monkeypatch.setattr(ext.api.ui, "withdraw", gone.append)
    monkeypatch.setattr(type(ext.service.builder), "ready", lambda _s: False)
    monkeypatch.setattr(ext.api.jobs, "state", lambda _k: None)
    monkeypatch.setattr(ext.api.jobs, "run_async", lambda fn, *a, on_done=None, **_k: on_done([]))

    def start_task(key, title, steps, *, on_success=None, on_error=None, about=""):
        jobs.append((key, about))
        return True
    monkeypatch.setattr(ext.api.jobs, "start_task", start_task)
    ext.service.error, ext.service.lacking = "", []
    monkeypatch.setattr(ext, "_asking", False)
    ext.really_prepare()
    assert jobs == [(main.ENGINE_JOB, ext.tr("recomp_why_busy"))] and "processor" in jobs[0][1]
    assert said[0][0] == "building" and said[0][3]["standing"]
    ext._job_finished()
    assert gone == ["building"]
    monkeypatch.setattr(ext.api.jobs, "start_task", lambda key, title, steps, *, on_success=None, on_error=None: jobs.append(key) or True)
    ext._asking = False
    ext.really_prepare()
    assert jobs[-1] == main.ENGINE_JOB, "and with a Playrax that has no place for the words yet"


def test_what_is_there_and_what_playrax_has_itself_is_marked(ext, part, monkeypatch):
    entry = part("catalogue").Entry
    store = ext.store
    there, mine, other, shooter = entry("a", "A", "A", origin="snes", systems=("linux",)), entry("luanti", "Luanti", "Luanti", origin="pc", systems=("linux",)), entry("b", "B", "B", origin="n64", systems=("linux",)), entry("x", "Luanti", "Luanti", origin="x360", systems=("linux",))
    monkeypatch.setattr(ext.shelf.records, "there", lambda i: i == "a")
    monkeypatch.setattr(ext.shelf, "installing", lambda i: False)
    assert store.mark(there) == (ext.tr("recomp_installed"), "success") and store.mark(other) == ("", "")
    assert store.own(mine) == "luanti" and store.mark(mine)[0] == ext.tr("recomp_mark_own") and not store.own(shooter), "a console's game of that name is another one"
    monkeypatch.setattr(ext.api.extensions, "installed", lambda _i: False)
    first = store.acts(mine)
    assert first[0][0] == ext.tr("recomp_own_get") and any(a[0] == ext.tr("recomp_install") for a in first), "the other one can still be had"
    monkeypatch.setattr(ext.api.extensions, "installed", lambda _i: True)
    assert store.acts(mine)[0][0] == ext.tr("recomp_install") and "already" in store.own_text(mine)



# ── which Proton a Windows game runs with ────────────────────────────────────
def test_a_windows_game_runs_with_the_proton_that_was_chosen(ext, part, monkeypatch, tmp_path):
    """Their launcher takes the newest one it finds for all of them, and there was nothing to change that with."""
    import subprocess
    games = part("games")
    ctl = ext.shelf.controller(games.Item("win", "win", "Windows One"))
    record = {"path": str(tmp_path), "exe": "a.exe", "proton": True}
    monkeypatch.setattr(ctl, "record", lambda: record)
    monkeypatch.setattr(ext.shelf, "sync", lambda *_a, **_k: None)
    for name in ("GE-Proton11-20", "theirs"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "proton").write_text(f'#!/bin/sh\necho {name} "$@"\n')
        (tmp_path / name / "proton").chmod(0o755)
    from types import SimpleNamespace
    asked = []
    monkeypatch.setattr(games, "resolve", lambda rid: asked.append(rid) or SimpleNamespace(name="GE-Proton11-20", path=tmp_path / "GE-Proton11-20", is_proton=True))
    ctl.use_proton("newest:proton-ge")
    assert ctl.proton() == "newest:proton-ge"
    monkeypatch.setattr(ctl, "_with_launch_options", lambda cmd, env: (["gamemoderun", *cmd], {}))
    text = ctl.launch_options_text()
    script = str(ext.api.storage.path("with-proton"))
    assert asked[-1] == "newest:proton-ge" and text == f"gamemoderun {script} {tmp_path / 'GE-Proton11-20'} %command%", "right before the game, whatever else is in front"
    said = subprocess.run([script, str(tmp_path / "GE-Proton11-20"), str(tmp_path / "theirs/proton"), "run", "a b.exe"], capture_output=True, text=True).stdout
    assert said.split() == ["GE-Proton11-20", "run", "a", "b.exe"]
    said = subprocess.run([script, str(tmp_path / "gone"), str(tmp_path / "theirs/proton"), "run"], capture_output=True, text=True).stdout
    assert said.split() == ["theirs", "run"], "one that was removed keeps nobody from playing"
    record["proton"] = False
    assert script not in ctl.launch_options_text()
    ctl.use_proton("")
    assert ctl.proton() == ""


def test_what_was_typed_into_their_launcher_stays(ext, part, monkeypatch, tmp_path):
    games = part("games")
    ctl = ext.shelf.controller(games.Item("typed", "typed", "Typed"))
    monkeypatch.setattr(ctl, "record", lambda: {"path": "/x", "proton": True, "args": "A=1 %command% --fast"})
    monkeypatch.setattr(ext.shelf, "proton_words", lambda _ctl: ["/with proton", "/p"])
    calls = []
    monkeypatch.setattr(ext.shelf.service, "call", lambda cmd, args=None, **_: calls.append(args))
    ext.shelf.push_options(ctl, '"/with proton" /p %command%')
    assert calls[0]["args"] == 'A=1 "/with proton" /p %command% --fast'
