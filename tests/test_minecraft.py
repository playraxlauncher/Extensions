import json

import pytest

from conftest import load_extension

mc = load_extension("minecraft_java")
V = __import__("playrax_ext_minecraft_java.versions", fromlist=["x"])
I = __import__("playrax_ext_minecraft_java.install", fromlist=["x"])
L = __import__("playrax_ext_minecraft_java.launch", fromlist=["x"])
IM = __import__("playrax_ext_minecraft_java.instances", fromlist=["x"])
LF = __import__("playrax_ext_minecraft_java.logfilter", fromlist=["x"])
NBT = __import__("playrax_ext_minecraft_java.nbt", fromlist=["x"])
LD = __import__("playrax_ext_minecraft_java.loaders", fromlist=["x"])


def _write_version(vid, data):
    p = V.version_json_path(vid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data))


def test_offline_uuid_matches_vanilla():
    # The well-known offline UUID of "Notch" (UUID v3 of "OfflinePlayer:Notch").
    assert L.offline_uuid("Notch") == "b50ad385-829d-3141-a216-7e7d7539ba7f"


def test_rules():
    assert V.allowed({"rules": [{"action": "allow"}, {"action": "disallow", "os": {"name": "osx"}}]})
    assert not V.allowed({"rules": [{"action": "allow", "os": {"name": "windows"}}]})
    feat = {"rules": [{"action": "allow", "features": {"has_custom_resolution": True}}]}
    assert not V.allowed(feat, {})
    assert V.allowed(feat, {"has_custom_resolution": True})


def test_maven_path():
    assert I.maven_path("net.fabricmc:fabric-loader:0.16.5") == \
        "net/fabricmc/fabric-loader/0.16.5/fabric-loader-0.16.5.jar"
    assert I.maven_path("org.lwjgl:lwjgl:3.3.3:natives-linux") == \
        "org/lwjgl/lwjgl/3.3.3/lwjgl-3.3.3-natives-linux.jar"
    assert I.maven_path("a.b:c:1@zip") == "a/b/c/1/c-1.zip"


def test_inheritance_merge_prefers_child_libraries():
    _write_version("1.0-test", {
        "id": "1.0-test", "mainClass": "vanilla.Main", "assetIndex": {"id": "1"},
        "arguments": {"game": ["--a"], "jvm": ["-cp", "${classpath}"]},
        "libraries": [{"name": "org.ow2.asm:asm:9.1"}, {"name": "com.google:guava:31"},
                      {"name": "x:natives:1", "rules": [{"action": "allow", "os": {"name": "osx"}}]},
                      {"name": "x:natives:1b"}]})
    _write_version("loader-1.0-test", {
        "id": "loader-1.0-test", "inheritsFrom": "1.0-test", "mainClass": "loader.Main",
        "arguments": {"game": ["--b"]}, "libraries": [{"name": "org.ow2.asm:asm:9.6"}]})
    merged = V.resolve("loader-1.0-test")
    names = [lib["name"] for lib in merged["libraries"]]
    assert names[0] == "org.ow2.asm:asm:9.6"             # child first
    assert "org.ow2.asm:asm:9.1" not in names             # overridden, no duplicate ASM
    assert "x:natives:1" in names and "x:natives:1b" in names  # same-file variants both kept
    assert merged["mainClass"] == "loader.Main"
    assert merged["arguments"]["game"] == ["--a", "--b"]
    assert merged["_root"] == "1.0-test"
    assert V.base_version("loader-1.0-test") == "1.0-test"


def test_loader_detection():
    assert V.loader_of("fabric-loader-0.19.3-26.2") == ("fabric", "0.19.3")
    assert V.loader_of("neoforge-21.1.233") == ("neoforge", "21.1.233")
    assert V.loader_of("1.20.1-forge-47.4.20") == ("forge", "47.4.20")
    assert V.loader_of("quilt-loader-0.24.0-1.20.1") == ("quilt", "0.24.0")


def test_neoforge_version_prefixes():
    assert LD._neoforge_prefix("1.21.1") == ("neoforge", "21.1.")
    assert LD._neoforge_prefix("1.21") == ("neoforge", "21.0.")
    assert LD._neoforge_prefix("26.2") == ("neoforge", "26.2.0.")
    assert LD._neoforge_prefix("26.1.2") == ("neoforge", "26.1.2.")
    assert LD._neoforge_prefix("1.20.1") == ("forge", "1.20.1-")


def test_instance_migration_from_1x(tmp_path):
    folder = V.INSTANCES_DIR / "old"
    folder.mkdir(parents=True)
    (folder / "instance.json").write_text(json.dumps({
        "version": "1.12.2", "username": "Player", "memory": "6G",
        "javaExecutable": "/usr/lib/jvm/java-8-openjdk/bin/java"}))
    inst = IM.Instance(folder)
    assert inst.config["overrideJava"] is True
    assert inst.config["overrideMemory"] is True and inst.config["maxMemory"] == 6144
    assert "memory" not in json.loads((folder / "instance.json").read_text())
    assert inst.setting("maxMemory", {"maxMemory": 2048}) == 6144
    assert inst.setting("jvmArgs", {"jvmArgs": "-Dglobal"}) == "-Dglobal"    # group not overridden
    assert inst.username({"username": "Steve"}) == "Steve"                   # 1.x default name


def test_log4j_xml_filter():
    f = LF.Log4jXmlFilter()
    lines = []
    for raw in ['<log4j:Event logger="net.minecraft.Main" timestamp="0" level="INFO" thread="main">',
                '  <log4j:Message><![CDATA[Hello',
                'world]]></log4j:Message>',
                '</log4j:Event>', 'plain line']:
        lines += f(raw)
    assert lines[0].endswith("[main/INFO] (Main) Hello")
    assert lines[1:] == ["world", "plain line"]


def test_nbt_roundtrip_and_servers(tmp_path):
    path = tmp_path / "servers.dat"
    NBT.write_servers(path, [{"name": "A", "ip": "a.example"}, {"name": "B", "ip": "b.example"}])
    servers = NBT.read_servers(path)
    assert [(s["name"], s["ip"]) for s in servers] == [("A", "a.example"), ("B", "b.example")]
    name, root, gz = NBT.load(path)
    NBT.save(path, name, root, gz)
    assert NBT.read_servers(path)[1]["ip"] == "b.example"


def test_world_rename_keeps_other_data(tmp_path):
    world = tmp_path / "w"
    world.mkdir()
    root = {"Data": (NBT.COMPOUND, {"LevelName": (NBT.STRING, "Old"), "RandomSeed": (NBT.LONG, 42),
                                    "GameType": (NBT.INT, 1)})}
    NBT.save(world / "level.dat", "", root, gz=True)
    NBT.rename_world(world, "New")
    info = NBT.world_info(world)
    assert info["name"] == "New" and info["seed"] == 42 and info["mode"] == "Creative"


# ── 3.2: stability, loaders, layout, queue, logs ─────────────────────────────
TASKS = __import__("playrax_ext_minecraft_java.tasks", fromlist=["x"])
NET = __import__("playrax_ext_minecraft_java.net", fromlist=["x"])
MR = __import__("playrax_ext_minecraft_java.modrinth", fromlist=["x"])
C = __import__("playrax_ext_minecraft_java.content", fromlist=["x"])
CRASH = __import__("playrax_ext_minecraft_java.crash", fromlist=["x"])
LOGS = __import__("playrax_ext_minecraft_java.ui_logs", fromlist=["x"])
BTA = __import__("playrax_ext_minecraft_java.bta", fromlist=["x"])


def _pump(qapp, until, seconds=10.0):
    import time
    end = time.time() + seconds
    while time.time() < end and not until():
        qapp.processEvents()
        time.sleep(0.005)
    return until()


def test_background_jobs_never_free_widgets_off_the_gui_thread(qapp):
    """The crash: a dialog closed while its job ran, and the worker freed it."""
    import threading
    import time

    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QWidget

    destroyed_on: list[str] = []
    calls: list[int] = []

    class Owner(QWidget):
        def __del__(self):
            destroyed_on.append(threading.current_thread().name)

    for i in range(30):
        owner = Owner()

        def job(w=owner, n=i):                   # holds the widget, as the old code's lambdas did
            time.sleep(0.005)
            return n

        TASKS.run(owner, job, on_done=lambda r, w=owner: calls.append(r))
        del owner, job                           # the dialog is gone; only the job holds it
    assert _pump(qapp, lambda: len(destroyed_on) >= 30)
    assert set(destroyed_on) == {threading.main_thread().name}
    assert sorted(calls) == list(range(30))

    # An owner Qt has already destroyed gets no answer at all.
    late: list[int] = []
    owner = QWidget()
    TASKS.run(owner, time.sleep, 0.05, on_done=late.append)
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _pump(qapp, lambda: False, 0.3)
    assert late == []


def test_background_job_progress_and_cancel(qapp):
    from PySide6.QtWidgets import QWidget
    owner = QWidget()
    seen, errors = [], []

    def job(progress):
        progress.stage("Counting", 1000)
        for _ in range(1000):
            progress.check()
            progress.step()
            import time
            time.sleep(0.001)
        return "finished"

    token = TASKS.run(owner, job, progress=True, heavy=True, on_progress=seen.append, on_error=errors.append)
    assert _pump(qapp, lambda: len(seen) > 2)
    TASKS.cancel(token)
    assert _pump(qapp, lambda: bool(errors))
    assert isinstance(errors[0], NET.Cancelled)
    text, done, total, _b, _bt = seen[-1]
    assert text == "Counting" and total == 1000 and 0 < done < 1000


def test_progress_describes_exact_numbers():
    assert NET.describe(("Libraries", 12, 40, 3 * 1024 * 1024, 10 * 1024 * 1024)) == \
        "Libraries  ·  12 / 40  ·  3.0 MB / 10.0 MB"
    assert NET.describe(("Sodium", 0, 1, 512, 2048)) == "Sodium  ·  512 B / 2.0 KB"


def test_sdl_versions_run_natively_on_wayland():
    env = {"WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":1"}
    # 26.x draws with SDL 3, whose mouse look breaks through XWayland.
    assert L.display_env("auto", True, env) == {"SDL_VIDEO_DRIVER": "wayland"}
    # GLFW-era versions still go through XWayland unless told otherwise.
    assert L.display_env("auto", False, env) == {"WAYLAND_DISPLAY": None}
    assert L.display_env("wayland", False, env) == {}
    assert L.display_env("x11", True, env) == {"WAYLAND_DISPLAY": None, "SDL_VIDEO_DRIVER": "x11"}
    assert L.display_env("auto", True, {"DISPLAY": ":0"}) == {"SDL_VIDEO_DRIVER": "x11"}
    # A WAYLAND_DISPLAY with no compositor behind it is an X11 desktop.
    stale = {"WAYLAND_DISPLAY": "wayland-9", "XDG_RUNTIME_DIR": "/nonexistent", "DISPLAY": ":0"}
    assert L.display_env("auto", True, stale) == {"SDL_VIDEO_DRIVER": "x11"}
    assert L.uses_sdl({"libraries": [{"name": "org.lwjgl:lwjgl-sdl:3.4.3"}]})
    assert not L.uses_sdl({"libraries": [{"name": "org.lwjgl:lwjgl-glfw:3.3.3"}]})


def test_old_xwayland_switch_migrates():
    folder = V.INSTANCES_DIR / "wl"
    folder.mkdir(parents=True)
    (folder / "instance.json").write_text(json.dumps({"version": "26.3", "waylandX11Compat": False}))
    inst = IM.Instance(folder)
    assert inst.config.get("displayServer") == "wayland" and "waylandX11Compat" not in inst.config
    assert L.display_mode(inst, {"displayServer": "auto"}) == "wayland"


def test_babric_launches_without_launchwrapper_and_duplicate_arguments():
    _write_version("b9.9.9", {
        "id": "b9.9.9", "mainClass": "net.minecraft.launchwrapper.Launch",
        "minecraftArguments": "${auth_player_name} ${auth_session} --gameDir ${game_directory}",
        "libraries": [{"name": "net.minecraft:launchwrapper:1.5"}, {"name": "org.ow2.asm:asm-all:4.1"},
                      {"name": "net.java.jinput:jinput:2.0.5"}]})
    _write_version("babric-loader-0.19.5-b9.9.9", {
        "id": "babric-loader-0.19.5-b9.9.9", "inheritsFrom": "b9.9.9",
        "mainClass": "net.fabricmc.loader.impl.launch.knot.KnotClient",
        "arguments": {"game": ["${auth_player_name}", "${auth_session}", "--gameDir", "${game_directory}"],
                      "jvm": ["-cp", "${classpath}"]},
        "libraries": [{"name": "org.ow2.asm:asm:9.10.1"}, {"name": "net.fabricmc:fabric-loader:0.19.5"}]})
    merged = V.resolve("babric-loader-0.19.5-b9.9.9")
    names = [lib["name"] for lib in merged["libraries"]]
    assert "org.ow2.asm:asm-all:4.1" not in names and "net.minecraft:launchwrapper:1.5" not in names
    assert "net.java.jinput:jinput:2.0.5" in names
    game = L.game_arguments(merged, {"has_custom_resolution": False})
    assert game.count("${auth_player_name}") == 1 and game.count("--gameDir") == 1
    # Legacy Forge: only the string, which the child replaced.
    assert L.game_arguments({"minecraftArguments": "--a ${x}"}, {}) == ["--a", "${x}"]


def test_declared_loader_beats_the_name():
    _write_version("ornithe-loader-0.19.5-1.12.9", {
        "id": "ornithe-loader-0.19.5-1.12.9", "inheritsFrom": "1.12.9-ornithe-gen2",
        "playraxLoader": {"loader": "ornithe", "version": "0.19.5"}, "libraries": []})
    _write_version("1.12.9-ornithe-gen2", {"id": "1.12.9-ornithe-gen2", "playraxGameVersion": "1.12.9",
                                           "libraries": []})
    assert V.loader_of("ornithe-loader-0.19.5-1.12.9") == ("ornithe", "0.19.5")
    assert V.base_version("ornithe-loader-0.19.5-1.12.9") == "1.12.9"


def _fake_version(pid, vid, deps=(), filename=None, size=10):
    return {"id": vid, "project_id": pid, "version_number": "1.0", "version_type": "release",
            "date_published": "2026-01-01T00:00:00Z", "dependencies": list(deps), "loaders": ["fabric"],
            "files": [{"primary": True, "filename": filename or f"{pid}.jar", "url": f"https://x/{pid}.jar",
                       "size": size, "hashes": {"sha1": ""}}]}


def test_install_plan_resolves_dependencies(monkeypatch):
    folder = V.INSTANCES_DIR / "planned"
    (folder / "mods").mkdir(parents=True)
    (folder / "instance.json").write_text(json.dumps({"version": "26.3"}))
    inst = IM.Instance(folder)
    inst.config["_mc"], inst.config["_mc_for"] = "26.3", "26.3"
    # "lib" is already installed; "api" is needed by both picks; "bad" conflicts with "lib".
    (folder / "mods" / "lib.jar").write_bytes(b"x")
    C.write_index(folder / "mods", "lib.jar", name="Lib", version="1", project_id="lib", version_id="lib1")
    versions = {
        "a": _fake_version("a", "a1", [{"project_id": "api", "dependency_type": "required"},
                                       {"project_id": "lib", "dependency_type": "required"}]),
        "b": _fake_version("b", "b1", [{"version_id": "api7", "dependency_type": "required"}]),
        "api": _fake_version("api", "api7", [{"project_id": "deep", "dependency_type": "required"}]),
        "deep": _fake_version("deep", "deep1"),
        "bad": _fake_version("bad", "bad1", [{"project_id": "lib", "dependency_type": "incompatible"}]),
    }
    monkeypatch.setattr(MR, "project_versions", lambda pid, **kw: [versions[pid]] if pid in versions else [])
    monkeypatch.setattr(MR, "versions_by_id",
                        lambda ids: {v["id"]: v for v in versions.values() if v["id"] in ids})
    monkeypatch.setattr(MR, "projects", lambda ids: {i: {"id": i, "title": i.upper(), "project_type": "mod"}
                                                     for i in ids})
    kind = C.KINDS["mod"]
    plan = MR.plan(inst, [(kind, {"id": "a", "title": "A"}, None), (kind, {"id": "b", "title": "B"}, None),
                          (kind, {"id": "bad", "title": "Bad"}, None)])
    ids = [i.project_id for i in plan.items]
    assert ids.count("api") == 1 and "deep" in ids and "lib" not in ids
    assert {i.project_id for i in plan.picked()} == {"a", "b", "bad"}
    assert next(i for i in plan.items if i.project_id == "api").reason == "A"
    assert plan.already == ["LIB"]
    assert any("Bad" in p and "LIB" in p for p in plan.problems)
    assert plan.total_bytes == 10 * len(plan.items)


def test_crash_reports_name_the_mod(tmp_path):
    reports = tmp_path / "crash-reports"
    reports.mkdir()
    (reports / "crash-2026-10-10_14.42.42-client.txt").write_text(
        "---- Minecraft Crash Report ----\nDescription: Initializing game\n\n"
        "Caused by: org.spongepowered.asm.mixin.throwables.MixinApplyError: Mixin "
        "[sodium-neoforge.mixins.json:platform.neoforge.LevelExtractorMixin from mod sodium] from phase "
        "[DEFAULT] in config [sodium-neoforge.mixins.json] FAILED during APPLY\n")
    found = CRASH.diagnose(tmp_path, 0)
    assert found is not None and "sodium" in found.title
    assert CRASH.diagnose(tmp_path, 4_000_000_000) is None       # older than the session


def test_log_levels():
    assert LOGS.line_level("[14:42:42] [Render thread/FATAL] (NeoForgeMod) Preparing crash report") == "ERROR"
    assert LOGS.line_level("[10Oct2026 14:40:05.992] [main/WARN] [mixin/]: Reference map") == "WARN"
    assert LOGS.line_level("[14:18:33] [Render thread/INFO] (SdlDebug) SDL") == "INFO"
    assert LOGS.line_level("\tat net.minecraft.client.Minecraft.run(Minecraft.java:1)") == "ERROR"
    assert LOGS.line_level("plain") == ""


def test_bta_version_order():
    assert BTA.version_tuple("v8.0.1") > BTA.version_tuple("v7.3_04") > BTA.version_tuple("v7.3")
    assert BTA.is_legacy("release", "v1.7.7.0_02") and not BTA.is_legacy("release", "v7.1")
    assert not BTA.is_legacy("nightly", "2024-04-05")


class _FakeApi:
    """Just enough of ``api`` for the controller's bookkeeping."""

    def __init__(self):
        import tempfile
        from pathlib import Path
        self.store: dict = {}
        self.updated: list = []
        self.data_dir = Path(tempfile.mkdtemp())
        outer = self

        class _Games:
            def find(self, key):
                return "main-game"

            def updated(self, game):
                outer.updated.append(game)

        class _Ui:
            def notice(self, *a, **k):
                pass

            def withdraw(self, *a, **k):
                pass

        self.games, self.ui = _Games(), _Ui()

    def load_json(self, name, default=None):
        return json.loads(json.dumps(self.store.get(name, default)))

    def save_json(self, name, data):
        self.store[name] = json.loads(json.dumps(data))

    def refresh_library(self):
        pass


def test_sections_and_manual_order(qapp):
    """What is done with them is Playrax's, and tested there. That it is kept, and starts out right, is ours."""
    for name in ("Alpha", "Beta", "Gamma", "Delta"):
        IM.create(name, "1.0")
    ctl = mc.Controller(_FakeApi())
    first = ctl.sections.all()
    assert [s["id"] for s in first] == ["default"]
    ids = [i for i in first[0]["items"] if i in ("Alpha", "Beta", "Gamma", "Delta")]
    assert ids == ["Alpha", "Beta", "Gamma", "Delta"]           # newest last, not by last played

    moved = []
    ctl.layout_changed.connect(lambda: moved.append(1))
    old = ctl.sections.add("Old versions")
    ctl.move_instance("Gamma", old, 0)
    ctl.move_instance("Delta", "default", 0)
    assert len(moved) == 3 and ctl.sections.of("Gamma") == old

    # The order survives a restart, and selecting refreshes the status line at once.
    again = mc.Controller(ctl.api)
    assert again.sections.all() == ctl.sections.all()
    again.select(IM.get("Beta"))
    assert ctl.api.updated == ["main-game"]


def _mrpack(path, version_id, files: dict, overrides: dict):
    import hashlib
    import zipfile
    index = {"formatVersion": 1, "game": "minecraft", "versionId": version_id, "name": "Pack",
             "dependencies": {"minecraft": "1.0"},
             "files": [{"path": rel, "hashes": {"sha1": hashlib.sha1(data).hexdigest()},
                        "downloads": [f"https://cdn/{rel}"], "fileSize": len(data)} for rel, data in files.items()]}
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("modrinth.index.json", json.dumps(index))
        for rel, data in overrides.items():
            zf.writestr(f"overrides/{rel}", data)
    return {f"https://cdn/{rel}": data for rel, data in files.items()}


def test_modpack_update_keeps_what_the_player_did(tmp_path, monkeypatch):
    PK = __import__("playrax_ext_minecraft_java.modpacks", fromlist=["x"])
    # Through the module's own references: another test may have reloaded the extension.
    NET, MR, IM, C = PK.net, PK.MR, PK.IM, PK.C
    blobs: dict = {}

    def fake_download_many(jobs, progress, text, **kw):
        for job in jobs:
            job.dest.parent.mkdir(parents=True, exist_ok=True)
            job.dest.write_bytes(blobs[job.url])
    monkeypatch.setattr(NET, "download_many", fake_download_many)

    v1 = tmp_path / "v1.mrpack"
    blobs.update(_mrpack(v1, "1", {"mods/a.jar": b"a1", "mods/gone.jar": b"g", "mods/off.jar": b"o"},
                         {"config/a.cfg": b"pack-1", "config/b.cfg": b"pack-1"}))
    inst = IM.create("packed", "1.0")
    record = MR.install_mrpack_files(v1, inst, NET.Progress())
    PK._remember(inst, MR.read_mrpack(v1), record, {"project_id": "p", "version_id": "v1"})
    mods = inst.game_dir / "mods"
    (mods / "mine.jar").write_bytes(b"player's own")                 # added by the player
    C.set_enabled(mods / "off.jar", False)                            # disabled by the player
    (inst.game_dir / "config" / "b.cfg").write_bytes(b"player edit")  # changed by the player

    v2 = tmp_path / "v2.mrpack"
    blobs.update(_mrpack(v2, "2", {"mods/a.jar": b"a2", "mods/off.jar": b"o", "mods/new.jar": b"n"},
                         {"config/a.cfg": b"pack-2", "config/b.cfg": b"pack-2"}))
    monkeypatch.setattr(NET, "get_json", lambda url, **kw: {"id": "v2", "version_number": "2",
                                                            "date_published": "2026-10-01T00:00:00Z"})
    monkeypatch.setattr(PK, "_download_pack", lambda version, progress: v2)
    monkeypatch.setattr(PK.I, "install_version", lambda *a, **k: None)
    inst.config["_mc"], inst.config["_mc_for"] = "1.0", "1.0"
    monkeypatch.setattr(PK.MR, "mrpack_loader", lambda index: ("1.0", "none", ""))
    monkeypatch.setattr(IM.Instance, "mc_version", property(lambda self: "1.0"))
    assert PK.update(NET.Progress(), inst.id, "v2", {}) == "2"

    assert (mods / "a.jar").read_bytes() == b"a2"
    assert not (mods / "gone.jar").exists()                           # dropped by the pack
    assert (mods / "new.jar").exists()
    assert (mods / "mine.jar").read_bytes() == b"player's own"
    assert (mods / "off.jar.disabled").exists() and not (mods / "off.jar").exists()
    assert (inst.game_dir / "config" / "a.cfg").read_bytes() == b"pack-2"
    assert (inst.game_dir / "config" / "b.cfg").read_bytes() == b"player edit"
    assert IM.get(inst.id).modpack["version_id"] == "v2"


def test_a_modpack_update_that_breaks_off_changes_nothing(tmp_path, monkeypatch):
    """The old version was taken out first, so a lost connection left neither."""
    PK = __import__("playrax_ext_minecraft_java.modpacks", fromlist=["x"])
    NET, MR, IM = PK.net, PK.MR, PK.IM
    v1, v2 = tmp_path / "v1.mrpack", tmp_path / "v2.mrpack"
    blobs = _mrpack(v1, "1", {"mods/a.jar": b"a1", "mods/gone.jar": b"g"}, {})
    _mrpack(v2, "2", {"mods/a.jar": b"a2", "mods/new.jar": b"n"}, {})

    def arrives(jobs, progress, text, **kw):
        for job in jobs:
            job.dest.parent.mkdir(parents=True, exist_ok=True)
            job.dest.write_bytes(blobs[job.url])
    monkeypatch.setattr(NET, "download_many", arrives)
    inst = IM.create("breaks", "1.0")
    record = MR.install_mrpack_files(v1, inst, NET.Progress())
    PK._remember(inst, MR.read_mrpack(v1), record, {"project_id": "p", "version_id": "v1"})

    def breaks_off(jobs, progress, text, **kw):
        jobs[0].dest.parent.mkdir(parents=True, exist_ok=True)
        jobs[0].dest.write_bytes(b"a2")
        raise NET.DownloadError("the connection went")
    monkeypatch.setattr(NET, "download_many", breaks_off)
    monkeypatch.setattr(NET, "get_json", lambda url, **kw: {"id": "v2", "version_number": "2"})
    monkeypatch.setattr(PK, "_download_pack", lambda version, progress: v2)
    monkeypatch.setattr(PK, "_loader_for", lambda *a: "2.0")
    with pytest.raises(NET.DownloadError):
        PK.update(NET.Progress(), inst.id, "v2", {})
    mods = inst.game_dir / "mods"
    assert {p.name: p.read_bytes() for p in mods.iterdir()} == {"a.jar": b"a1", "gone.jar": b"g"}
    after = IM.get(inst.id)
    assert after.version == "1.0" and after.modpack["version_id"] == "v1"


def test_half_a_modpack_is_not_left_as_an_instance(tmp_path, monkeypatch):
    PK = __import__("playrax_ext_minecraft_java.modpacks", fromlist=["x"])
    pack = tmp_path / "p.mrpack"
    _mrpack(pack, "1", {"mods/a.jar": b"a"}, {})

    def breaks_off(*_a, **_k):
        raise PK.net.DownloadError("the connection went")
    monkeypatch.setattr(PK.net, "download_many", breaks_off)
    monkeypatch.setattr(PK, "_loader_for", lambda *a: "1.0")
    with pytest.raises(PK.net.DownloadError):
        PK.create_from_file(PK.net.Progress(), "Half", pack, {})
    assert PK.IM.get("Half") is None and not (PK.V.INSTANCES_DIR / "Half").exists()


@pytest.mark.parametrize("version, game", [
    ("1.21.1", "1.21.1"), ("24w14a", "24w14a"), ("b1.7.3", "b1.7.3"), ("1.14 Pre-Release 1", "1.14 Pre-Release 1"),
    ("fabric-loader-0.16.5-1.21.1", "1.21.1"), ("fabric-loader-0.16.5-24w14a", "24w14a"),
    ("quilt-loader-0.29.0-beta.1-1.20.4", "1.20.4"), ("babric-loader-0.15.6-b1.7.3", "b1.7.3"),
    ("1.20.1-forge-47.2.0", "1.20.1"), ("neoforge-21.1.258", "1.21.1"), ("neoforge-26.1.2.7", "26.1.2"),
    ("liteloader-1.12.2-SNAPSHOT-1.12.2", "1.12.2"), ("1.8.9-ornithe-gen2", "1.8.9")])
def test_which_game_an_instance_is_for_is_known_without_a_network(monkeypatch, version, game):
    """Asked for every tile as it is drawn, and it went to Mojang for the answer."""
    monkeypatch.setattr(V, "is_installed", lambda vid: False)
    monkeypatch.setattr(V.net, "get_json", lambda *a, **k: pytest.fail("went to the network"))
    assert V.base_version(version) == game


def test_a_service_that_is_down_does_not_stop_somebody_playing(tmp_path, monkeypatch):
    A = __import__("playrax_ext_minecraft_java.accounts", fromlist=["x"])
    monkeypatch.setattr(A, "STORE", tmp_path / "accounts.json")
    A._put({"id": "a" * 32, "name": "Steve", "refresh": "r", "token": "old", "expires": 0})
    monkeypatch.setattr(A, "_post", lambda url, **kw: (503, {}))
    assert A.for_launch("a" * 32)["token"] == "old"
    monkeypatch.setattr(A, "_post", lambda url, **kw: (400, {"error": "invalid_grant"}))
    with pytest.raises(A.NeedsSignIn):
        A.for_launch("a" * 32)


def test_a_file_that_is_not_there_is_not_asked_for_again(tmp_path, monkeypatch):
    NET = V.net
    asked = []

    class Missing:
        status_code = 404

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def raise_for_status(self):
            raise NET.requests.HTTPError("404", response=self)
    monkeypatch.setattr(NET, "session", lambda: type("S", (), {
        "get": lambda self, url, **kw: asked.append(url) or Missing()})())
    with pytest.raises(NET.DownloadError):
        NET.download(NET.Job("https://x/a.jar", tmp_path / "a.jar"))
    assert len(asked) == 1


def test_a_mod_that_describes_itself_oddly_does_not_empty_the_list(tmp_path):
    import zipfile
    C = __import__("playrax_ext_minecraft_java.content", fromlist=["x"])
    mods = tmp_path / "mods"
    mods.mkdir()
    for name, text in (("odd.jar", "[1, 2]"), ("odder.jar", '{"name": "X", "authors": 5}')):
        with zipfile.ZipFile(mods / name, "w") as zf:
            zf.writestr("fabric.mod.json", text)
    assert [C.describe(mods, p).name for p in sorted(mods.iterdir())] == ["odd", "odder"]


def test_log_viewer_search_and_filters(qapp):
    inst = IM.create("logged", "1.0")
    logs = inst.game_dir / "logs"
    logs.mkdir(parents=True)
    (logs / "latest.log").write_text("\n".join([
        "[10:00:00] [main/INFO]: Loading Sodium 0.9",
        "[10:00:01] [main/WARN]: sodium config is old",
        "[10:00:02] [main/ERROR]: Something broke",
        "java.lang.IllegalStateException: boom",
        "\tat net.minecraft.Foo.bar(Foo.java:1)",
        "[10:00:03] [main/INFO]: Done",
    ]))
    page = LOGS.LogsPage(inst)
    assert _pump(qapp, lambda: page.text.blockCount() >= 6)
    page.search.setText("sodium")
    page._search_changed()
    assert page.match_label.text().endswith("2")            # "1 of 2" after jumping to the first
    page.case.setChecked(True)
    assert "1" in page.match_label.text()                   # only "sodium", not "Sodium"
    page.case.setChecked(False)
    page.only.setChecked(True)
    assert page.text.toPlainText().splitlines() == ["[10:00:00] [main/INFO]: Loading Sodium 0.9",
                                                    "[10:00:01] [main/WARN]: sodium config is old"]
    assert page.text.original_numbers == [1, 2]
    page.only.setChecked(False)
    page.search.setText("")
    page._search_changed()
    page.level_boxes["INFO"].setChecked(False)
    shown = page.text.toPlainText().splitlines()
    assert "[10:00:03] [main/INFO]: Done" not in shown and "\tat net.minecraft.Foo.bar(Foo.java:1)" in shown
    page.regex.setChecked(True)
    page.search.setText(r"Some\w+ broke")
    page._search_changed()
    assert page.match_label.text().endswith("1")
    page.deleteLater()


def _jar(path, names: list[str]):
    import zipfile
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("x/Mixin.class", ("\x00".join(names)).encode())
        zf.writestr("fabric.mod.json", "{}")
    return path


def test_ornithe_generation_is_read_from_the_jar(tmp_path):
    gen1 = _jar(tmp_path / "old.jar", ["net/minecraft/unmapped/C_0199874", "m_3472163"])
    gen2 = _jar(tmp_path / "new.jar", ["net/minecraft/unmapped/C_62513004", "m_62513004"])
    plain = _jar(tmp_path / "plain.jar", ["com/example/Thing"])
    assert C.mapping_generation(gen1) == 1 and C.mapping_generation(gen2) == 2
    assert C.mapping_generation(plain) is None
    nested = tmp_path / "nested.jar"
    import zipfile
    with zipfile.ZipFile(nested, "w") as zf:
        zf.write(gen2, "META-INF/jars/inner.jar")
    assert C.mapping_generation(nested) == 2


def test_ornithe_match_finds_the_newest_build_of_the_wanted_generation(tmp_path, monkeypatch):
    MRx = __import__("playrax_ext_minecraft_java.modrinth", fromlist=["x"])
    downloads: list[str] = []
    # Newest first: five generation-2 builds, then generation-1 ones.
    gens = [2, 2, 2, 2, 2, 1, 1, 1]
    versions = [{"id": f"v{i}", "date_published": f"2026-01-{30 - i:02d}T00:00:00Z",
                 "files": [{"primary": True, "filename": f"m{i}.jar", "url": f"u{i}", "size": 0, "hashes": {}}]}
                for i in range(len(gens))]

    def fake_download(job, cancel=None, retries=3, on_bytes=None):
        i = int(job.url[1:])
        downloads.append(job.url)
        names = ["net/minecraft/unmapped/C_0199874"] if gens[i] == 1 else ["net/minecraft/unmapped/C_62513004"]
        job.dest.parent.mkdir(parents=True, exist_ok=True)
        _jar(job.dest, names)

    monkeypatch.setattr(MRx.net, "download", fake_download)

    class Inst:
        game_dir = tmp_path / "inst"
        ornithe_generation = 1

    assert MRx._ornithe_match(Inst, versions, None)["id"] == "v5"
    assert len(downloads) <= 5                       # halving, not every build
    Inst.ornithe_generation = 2
    assert MRx._ornithe_match(Inst, versions, None)["id"] == "v0"
    gens[:] = [1] * len(gens)
    Inst.game_dir = tmp_path / "again"
    assert MRx._ornithe_match(Inst, versions, None) is None


# ── 3.3: more loaders, loader-aware versions, BTA builds, drops anywhere ─────
def test_neoforge_versions_map_back_to_minecraft():
    assert LD._neoforge_minecraft("21.1.258") == "1.21.1"
    assert LD._neoforge_minecraft("21.0.3-beta") == "1.21"
    assert LD._neoforge_minecraft("20.2.86") == "1.20.2"
    assert LD._neoforge_minecraft("26.3.0.67-beta") == "26.3"
    assert LD._neoforge_minecraft("26.1.2.7") == "26.1.2"
    assert LD._neoforge_minecraft("0.25w14craftmine.3-beta") == ""


def test_bta_builds_are_read_from_mod_names():
    named = MR.bta_build_named
    assert named("Minimap 1.6.0 for BTA 7.3_04", own_version="1.6.0") == (7, 3)
    assert named("lighty-1.1.0+8.0.jar", own_version="1.1.0+8.0") == (8, 0)
    assert named("modmenu-bta-5.0.2.jar", own_version="5.0.2") is None      # Mod Menu's own version
    assert named("sodium-fabric-0.9.2+mc26.3.jar") is None
    folder = V.INSTANCES_DIR / "bta-test"
    folder.mkdir(parents=True)
    (folder / "instance.json").write_text(json.dumps({"version": "bta-v8.0.1", "type": "bta",
                                                      "bta": {"version": "v8.0.1", "channel": "release"}}))
    inst = IM.Instance(folder)
    old = {"name": "Minimap 1.6.0 for BTA 7.3_04", "version_number": "1.6.0",
           "files": [{"filename": "Minimap-v1.6.0-BTA7.3_04.jar"}]}
    new = {"name": "HalpLibe 6.2.0+8.0.1", "version_number": "6.2.0+8.0.1", "files": [{"filename": "h.jar"}]}
    unknown = {"name": "Thing 2.0", "version_number": "2.0", "files": [{"filename": "thing-2.0.jar"}]}
    assert MR.bta_mismatch(old, inst) == "7.3"
    assert MR.bta_mismatch(new, inst) == "" and MR.bta_mismatch(unknown, inst) == ""


def test_liteloader_versions_and_no_nilloader(monkeypatch):
    XL = __import__("playrax_ext_minecraft_java.extra_loaders", fromlist=["x"])
    XL._cache.clear()
    index = {"1.12.2": {"repo": {"url": "http://repo.mumfrey.com/content/repositories/snapshots/"},
                        "snapshots": {"libraries": [{"name": "net.minecraft:launchwrapper:1.12"}],
                                      "com.mumfrey:liteloader": {
                                          "latest": {"version": "1.12.2-SNAPSHOT", "timestamp": "2"}}}},
             "1.7.10": {"artefacts": {"com.mumfrey:liteloader": {
                 "a": {"version": "1.7.10_03", "timestamp": "1"}, "b": {"version": "1.7.10_04", "timestamp": "2"},
                 "latest": {"version": "1.7.10_04", "timestamp": "2"}}}}}
    monkeypatch.setattr(XL.net, "get_json", lambda url, **kw: {"versions": index})
    assert XL.liteloader_versions("1.7.10") == ["1.7.10_04", "1.7.10_03"]
    assert XL.liteloader_versions("1.12.2") == ["1.12.2-SNAPSHOT"]
    assert XL.supported_versions("liteloader") == {"1.12.2", "1.7.10"}
    assert XL.rift_versions("1.12.2") == []
    assert "nilloader" not in LD.LOADERS and "nilloader" not in XL.EXTRA_LOADERS
    assert "nilloader" not in V.LOADER_NAMES


def test_liteloader_snapshots_use_the_jar_the_index_names(tmp_path, monkeypatch):
    """The plain snapshot jar is built for MCP names and cannot run; the -release one can."""
    import hashlib
    XL = __import__("playrax_ext_minecraft_java.extra_loaders", fromlist=["x"])
    dev, release = b"PK dev build", b"PK release build"
    folder = XL.LITELOADER_SNAPSHOTS + "com/mumfrey/liteloader/1.12.2-SNAPSHOT/"
    files = {folder + "liteloader-1.12.2-20171128.144431-4.jar": dev,
             folder + "liteloader-1.12.2-20171128.144431-4-release.jar": release}
    listing = "".join(f'<a href="{u}">x</a>' for u in files)

    def get_text(url, **kw):
        if url == folder:
            return listing
        return hashlib.md5(files[url[:-4]]).hexdigest()

    def download(job, *a, **k):
        job.dest.parent.mkdir(parents=True, exist_ok=True)
        job.dest.write_bytes(files[job.url])

    monkeypatch.setattr(XL.net, "get_text", get_text)
    monkeypatch.setattr(XL.net, "download", download)
    build = {"version": "1.12.2-SNAPSHOT", "_snapshot": True, "md5": hashlib.md5(release).hexdigest()}
    lib = XL._liteloader_jar("1.12.2", build)
    assert lib["downloads"]["artifact"]["url"].endswith("-release.jar")
    assert (V.LIBRARIES_DIR / lib["downloads"]["artifact"]["path"]).read_bytes() == release


def test_rift_offers_the_build_that_runs_each_version(monkeypatch):
    XL = __import__("playrax_ext_minecraft_java.extra_loaders", fromlist=["x"])
    monkeypatch.setattr(XL, "_rift_releases", lambda: ["1.0.4-106", "1.0.4-105", "1.0.4-87"])
    assert XL.rift_versions("1.13.2") == [XL.RIFT_1132]
    assert XL.rift_versions("1.13") == ["1.0.4-105", "1.0.4-87"]
    assert XL._rift_jar("1.13.2", XL.RIFT_1132)["downloads"]["artifact"]["sha1"] == XL.RIFT_1132_SHA1


def test_mods_of_old_loaders_are_listed(tmp_path):
    C = __import__("playrax_ext_minecraft_java.content", fromlist=["x"])
    for name in ("a.jar", "b.litemod", "c.zip", "d.litemod.disabled", "notes.txt"):
        (tmp_path / name).write_bytes(b"x")
    names = lambda loader: [p.name for p in C.list_files(tmp_path, C.kind_for(loader, "mod"))]  # noqa: E731
    assert names("fabric") == ["a.jar"]
    assert names("liteloader") == ["a.jar", "b.litemod", "d.litemod.disabled"]
    assert names("modloader") == ["a.jar", "c.zip"]


def test_nilloader_instances_move_off_it(tmp_path):
    inst = IM.create("Nil", "nilloader-1.4.1-1.20.1", {"nilloader": "1.4.1"})
    inst.reload()
    assert inst.version == "1.20.1" and "nilloader" not in inst.config


def test_the_instances_tab_says_what_each_instance_is(qapp):
    UI = __import__("playrax_ext_minecraft_java.ui_instances", fromlist=["x"])
    for name in ("Tab A", "Tab B"):
        IM.create(name, "1.0")
    api = _FakeApi()

    class _Events:
        def on(self, *a, **k):
            pass
    api.events = _Events()
    ctl = mc.Controller(api)
    ctl.update_for = lambda inst: {"version_number": "2"} if inst.id == "Tab B" else None
    tab = UI.InstancesTab(ctl, None)
    cards = {card.id: card for card in tab._cards()}
    assert "1.0" in cards["Tab A"].detail and "Never played" in cards["Tab A"].stats
    assert cards["Tab B"].waiting and not cards["Tab A"].waiting
    assert "1 update" in tab._in_words(list(cards.values()))
    IM.create("Tab C", "1.0")
    ctl.changed()
    _pump(qapp, lambda: "Tab C" in tab.board._tiles, 2)
    assert "Tab C" in tab.board._tiles


def test_quiet_crashes_are_found_in_the_log(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "latest.log").write_text(
        "[17:07:12] [FabricLoader/Mixin/ERROR]: Mixin apply for mod minimap failed minimap.mixins.json:X from mod "
        "minimap -> net.minecraft.client.option.GameSettings\n"
        "[17:07:12] [LogUtils/ERROR]:                   Better than Adventure has crashed!\n")
    found = CRASH.diagnose(tmp_path, 0)
    assert found is not None and "minimap" in found.title


def _fake_microsoft(monkeypatch, A, *, owns=True, xerr=None, refresh_error=None):
    """Stand in for Microsoft, Xbox Live and Minecraft's services, recording what was asked."""
    calls = []

    def post(url, *, json_body=None, form=None, headers=None, timeout=30):
        calls.append(url)
        if url == A.TOKEN_URL:
            if form.get("grant_type") == "refresh_token" and refresh_error:
                return 400, {"error": refresh_error}
            return 200, {"access_token": "ms-access", "refresh_token": "ms-refresh-" + str(len(calls))}
        if url == A.XBL_URL:
            assert json_body["Properties"]["RpsTicket"] == "ms-access"
            return 200, {"Token": "xbl", "DisplayClaims": {"xui": [{"uhs": "hash"}]}}
        if url == A.XSTS_URL:
            if xerr:
                return 401, {"XErr": xerr}
            return 200, {"Token": "xsts", "DisplayClaims": {"xui": [{"uhs": "hash", "xid": "2535"}]}}
        if url == A.MC_LOGIN_URL:
            assert json_body["identityToken"] == "XBL3.0 x=hash;xsts"
            return 200, {"access_token": "mc-token", "expires_in": 86400}
        raise AssertionError(url)

    def get(url, token, timeout=30):
        assert token == "mc-token"
        if url == A.MC_PROFILE_URL:
            return (200, {"id": "0123456789abcdef0123456789abcdef", "name": "Steve"}) if owns else (404, {})
        if url == A.MC_ENTITLEMENTS_URL:
            return 200, {"items": []}
        raise AssertionError(url)

    monkeypatch.setattr(A, "_post", post)
    monkeypatch.setattr(A, "_get", get)
    return calls


def test_microsoft_sign_in_reaches_a_minecraft_profile(tmp_path, monkeypatch):
    A = __import__("playrax_ext_minecraft_java.accounts", fromlist=["x"])
    monkeypatch.setattr(A, "STORE", tmp_path / "accounts.json")
    _fake_microsoft(monkeypatch, A)
    account = A.redeem_code("one-time-code")
    assert account["name"] == "Steve" and account["xuid"] == "2535"
    assert A.public(account) == {"id": "0123456789abcdef0123456789abcdef", "name": "Steve"}
    assert oct((tmp_path / "accounts.json").stat().st_mode & 0o777) == "0o600"
    # An instance set to that account launches as it; offline stays available.
    inst = IM.create("Signed in", "1.0", {"account": account["id"]})
    auth = L.sign_in(inst, {"account": "offline", "username": "Alex"})
    assert (auth["name"], auth["uuid"], auth["token"], auth["type"]) == \
        ("Steve", "0123456789abcdef0123456789abcdef", "mc-token", "msa")
    assert auth["session"] == "token:mc-token:0123456789abcdef0123456789abcdef"
    inst.set("account", "offline")
    offline = L.sign_in(inst, {"account": account["id"], "username": "Alex"})
    assert offline["name"] == "Alex" and offline["type"] == "legacy" and offline["token"] == "0"


def test_microsoft_tokens_are_renewed_and_failures_explained(tmp_path, monkeypatch):
    import time
    A = __import__("playrax_ext_minecraft_java.accounts", fromlist=["x"])
    monkeypatch.setattr(A, "STORE", tmp_path / "accounts.json")
    calls = _fake_microsoft(monkeypatch, A)
    account = A.redeem_code("code")
    calls.clear()
    assert A.for_launch(account["id"])["token"] == "mc-token" and calls == []      # still fresh
    A._put({**A.get(account["id"]), "expires": time.time() + 60})
    A.for_launch(account["id"])
    assert calls[0] == A.TOKEN_URL                                                  # renewed
    _fake_microsoft(monkeypatch, A, refresh_error="invalid_grant")
    A._put({**A.get(account["id"]), "expires": 0})
    try:
        A.for_launch(account["id"])
        raise AssertionError("a withdrawn sign-in must not launch")
    except A.NeedsSignIn:
        pass

    def unreachable(*a, **k):
        raise A.net.DownloadError("no network")
    monkeypatch.setattr(A, "_post", unreachable)
    assert A.for_launch(account["id"])["name"] == "Steve"                           # offline, same player
    _fake_microsoft(monkeypatch, A, owns=False)
    try:
        A.redeem_code("code")
        raise AssertionError("an account without the game must be refused")
    except A.AuthError as exc:
        assert "does not own" in str(exc)
    _fake_microsoft(monkeypatch, A, xerr=2148916233)
    try:
        A.redeem_code("code")
        raise AssertionError("an account without an Xbox profile must be refused")
    except A.AuthError as exc:
        assert "Xbox profile" in str(exc)


def test_signed_out_accounts_fall_back_to_offline(tmp_path, monkeypatch):
    A = __import__("playrax_ext_minecraft_java.accounts", fromlist=["x"])
    monkeypatch.setattr(A, "STORE", tmp_path / "accounts.json")
    assert A.choice({"account": "gone"}, {}) == A.OFFLINE
    assert A.choice({}, {"account": "gone"}) == A.OFFLINE


def test_xrandr_stand_in_for_lwjgl2(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(V, "CACHE_DIR", tmp_path)
    assert L.xrandr_path((2560, 1440), {"PATH": "/usr/bin:/bin"}) is None or \
        not __import__("shutil").which("xrandr", path="/usr/bin:/bin")
    folder = L.xrandr_path((2560, 1440), {"PATH": str(tmp_path / "nothing")})
    out = subprocess.run([folder + "/xrandr", "-q"], capture_output=True, text=True).stdout
    assert "current 2560 x 1440" in out and "2560x1440+0+0" in out and "60.00*" in out
    assert subprocess.run([folder + "/xrandr", "--output", "default", "--mode", "800x600"]).returncode == 0
    assert L.uses_lwjgl2({"libraries": [{"name": "org.lwjgl.lwjgl:lwjgl:2.9.4-nightly-20150209"}]})
    assert not L.uses_lwjgl2({"libraries": [{"name": "org.lwjgl:lwjgl:3.3.3"}]})


def test_play_time_shows_seconds():
    UC = __import__("playrax_ext_minecraft_java.ui_common", fromlist=["x"])
    assert UC.format_played(3) == "3 sec"
    assert UC.format_played(0) == "—"
    assert "sec" not in UC.format_played(5 * 60)


def test_sound_fix_rides_along_with_paulscode():
    assert L.uses_paulscode_openal({"libraries": [{"name": "com.paulscode:librarylwjglopenal:20100824"}]})
    assert not L.uses_paulscode_openal({"libraries": [{"name": "org.lwjgl:lwjgl-openal:3.3.3"}]})
    import zipfile
    XL = __import__("playrax_ext_minecraft_java.extra_loaders", fromlist=["x"])
    with zipfile.ZipFile(XL.LEGACY_JAR) as jar:
        assert "Premain-Class: org.playrax.legacy.Agent" in jar.read("META-INF/MANIFEST.MF").decode()
        assert {"org/playrax/legacy/SoundFix.class", "org/playrax/legacy/LegacySkins.class"} <= set(jar.namelist())


def test_mixin_clashes_name_the_mod(tmp_path):
    import time
    CR = __import__("playrax_ext_minecraft_java.crash", fromlist=["x"])
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "latest.log").write_text(
        "[main/FATAL]: Mixin prepare failed preparing MixinGuiScreen in mixins.malilib.json: "
        "MixinTargetAlreadyLoadedException Critical problem: mixins.malilib.json:MixinGuiScreen target ckd was "
        "already transformed.\nCaused by: org.spongepowered.asm.mixin.throwables.MixinApplyError: x\n")
    found = CR.diagnose(tmp_path, time.time() - 5)
    assert found.title.startswith("Two mods clash") and "“malilib”" in found.text


def test_the_game_has_its_own_properties_with_accounts(qapp):
    api = _FakeApi()
    ctl = mc.Controller(api)
    spec = next(s for s in ctl.games() if s["key"] == mc.MAIN_KEY)
    (title, factory), = spec["properties"]
    page = factory(None, None)
    UA = __import__("playrax_ext_minecraft_java.ui_accounts", fromlist=["x"])
    assert title == "Minecraft" and page.findChildren(UA.AccountPicker)


# ── skins ────────────────────────────────────────────────────────────────────
def _skin_image(slim: bool = False, height: int = 64):
    """A made-up skin: each part its own colour, so conversions can be checked by colour."""
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtCore import Qt
    image = QImage(64, height, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.fillRect(QRect(0, 0, 32, 16), QColor(200, 150, 120))           # head
    p.fillRect(QRect(16, 16, 24, 16), QColor(255, 0, 200))           # body
    p.fillRect(QRect(0, 16, 16, 16), QColor(40, 220, 60))            # right leg
    p.fillRect(QRect(40, 16, 14 if slim else 16, 16), QColor(0, 120, 255))   # right arm
    if height == 64:
        p.fillRect(QRect(16, 48, 16, 16), QColor(40, 220, 60))       # left leg
        p.fillRect(QRect(32, 48, 14 if slim else 16, 16), QColor(0, 120, 255))
    p.end()
    return image


@pytest.fixture
def skin_store(tmp_path, monkeypatch):
    import shutil
    SK = __import__("playrax_ext_minecraft_java.skins", fromlist=["x"])
    monkeypatch.setattr(SK, "DATA", tmp_path)
    shutil.rmtree(SK.folder(), ignore_errors=True)
    yield SK
    SK.stop_server()
    shutil.rmtree(SK.folder(), ignore_errors=True)


def _add_skin(SK, qapp, slim=False, name="Mine"):
    US = __import__("playrax_ext_minecraft_java.ui_skins", fromlist=["x"])
    return SK.add(US.png_bytes(_skin_image(slim)), name, "slim" if slim else "classic")


def test_skin_library_and_offline_names(skin_store, qapp):
    SK = skin_store
    US = __import__("playrax_ext_minecraft_java.ui_skins", fromlist=["x"])
    entry = _add_skin(SK, qapp)
    assert entry["id"] == "Mine.png" and (SK.folder() / "Mine.png").is_file()
    again = _add_skin(SK, qapp, name="Other")
    assert again["id"] == entry["id"] and [s["name"] for s in SK.library()] == ["Mine"]   # no second copy
    # A skin dropped into the folder by hand is in the library, its arms read from the picture.
    (SK.folder() / "Dropped In.png").write_bytes(US.png_bytes(_skin_image(slim=True)))
    assert SK.get("Dropped In.png") == {"id": "Dropped In.png", "name": "Dropped In", "variant": "slim"}
    SK.set_offline_skin("Alex", entry["id"])
    assert SK.offline_skin("Alex")["id"] == entry["id"] and SK.offline_skin("alex") is None
    renamed = SK.update(entry["id"], name="Party")
    assert renamed == "Party.png" and (SK.folder() / "Party.png").is_file() and SK.offline_skin("Alex")["id"] == renamed
    legacy = SK.png_path(renamed, legacy=True)
    assert US.load(legacy.read_bytes()).height() == 32
    SK.remove(renamed)
    assert not (SK.folder() / "Party.png").exists() and SK.offline_skin("Alex") is None


def test_skin_server_answers_like_yggdrasil(skin_store, qapp):
    import base64
    import requests
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    SK = skin_store
    entry = _add_skin(SK, qapp, slim=True)
    SK.set_offline_skin("Alex", entry["id"])
    root = SK.server_root()
    meta = requests.get(root, timeout=10).json()
    assert "127.0.0.1" in meta["skinDomains"]
    key = serialization.load_pem_public_key(meta["signaturePublickey"].encode())
    uid = SK.offline_uuid("Alex")
    assert uid == L.offline_uuid("Alex").replace("-", "")
    profile = requests.get(f"{root}sessionserver/session/minecraft/profile/{uid}?unsigned=false", timeout=10).json()
    prop = profile["properties"][0]
    key.verify(base64.b64decode(prop["signature"]), prop["value"].encode(), padding.PKCS1v15(), hashes.SHA1())
    textures = json.loads(base64.b64decode(prop["value"]))["textures"]
    assert textures["SKIN"]["metadata"] == {"model": "slim"}
    png = requests.get(textures["SKIN"]["url"], timeout=10).content
    assert png == SK.png_path(entry["id"]).read_bytes()
    legacy = requests.get(f"{root}legacy/skins/Alex.png", timeout=10)
    assert legacy.status_code == 200 and legacy.content == SK.png_path(entry["id"], legacy=True).read_bytes()
    assert requests.get(f"{root}legacy/skins/Nobody.png", timeout=10).status_code == 404
    assert requests.get(f"{root}sessionserver/session/minecraft/profile/{'0' * 32}", timeout=10).status_code == 204
    found = requests.post(f"{root}api/profiles/minecraft", json=["alex", "nobody"], timeout=10).json()
    assert found == [{"id": uid, "name": "Alex"}]


def test_offline_skins_only_change_launches_that_have_one(skin_store, qapp, monkeypatch, tmp_path):
    SK = skin_store
    assert SK.launch_arguments("Alex") == []
    entry = _add_skin(SK, qapp)
    SK.set_offline_skin("Alex", entry["id"])
    monkeypatch.setattr(SK, "ensure_injector", lambda progress=None: tmp_path / "authlib-injector.jar")
    args = SK.launch_arguments("Alex")
    assert args[0].endswith("playrax-legacy-launch.jar=skins=" + SK.server_root() + "legacy/")
    assert args[1] == f"-javaagent:{tmp_path / 'authlib-injector.jar'}={SK.server_root()}"


def test_microsoft_skin_and_cape_calls(skin_store, qapp, monkeypatch, tmp_path):
    import time
    SK = skin_store
    A = __import__("playrax_ext_minecraft_java.accounts", fromlist=["x"])
    monkeypatch.setattr(A, "STORE", tmp_path / "accounts.json")
    A._put({"id": "0123456789abcdef0123456789abcdef", "name": "Steve", "token": "mc-token",
            "expires": time.time() + 9999})
    calls = []

    class _Resp:
        status_code = 200
        content = b"{}"

        def json(self):
            return {"skins": [{"state": "ACTIVE", "url": "http://textures.minecraft.net/texture/x",
                               "variant": "SLIM"}],
                    "capes": [{"id": "c1", "alias": "Migrator", "state": "INACTIVE", "url": "u"}]}

    class _Session:
        def request(self, method, url, **kw):
            calls.append((method, url, kw))
            return _Resp()

    monkeypatch.setattr(SK.net, "session", lambda: _Session())
    state = SK.ms_upload("0123456789abcdef0123456789abcdef", b"\x89PNGdata", "slim")
    method, url, kw = calls[-1]
    assert (method, url) == ("POST", SK.MC_SKINS_URL) and kw["data"] == {"variant": "slim"}
    assert kw["files"]["file"][1] == b"\x89PNGdata" and kw["headers"]["Authorization"] == "Bearer mc-token"
    assert state["skin"]["variant"] == "slim" and state["capes"][0]["name"] == "Migrator"
    SK.ms_set_cape("0123456789abcdef0123456789abcdef", "c1")
    assert calls[-1][:2] == ("PUT", SK.MC_ACTIVE_CAPE_URL) and calls[-1][2]["json"] == {"capeId": "c1"}
    SK.ms_set_cape("0123456789abcdef0123456789abcdef", None)
    assert calls[-1][:2] == ("DELETE", SK.MC_ACTIVE_CAPE_URL)
    SK.ms_reset("0123456789abcdef0123456789abcdef")
    assert calls[-1][:2] == ("DELETE", SK.MC_ACTIVE_SKIN_URL)


def test_old_skins_are_converted_like_the_game_does(qapp):
    US = __import__("playrax_ext_minecraft_java.ui_skins", fromlist=["x"])
    old = _skin_image(height=32)
    modern = US.to_modern(old)
    assert (modern.width(), modern.height()) == (64, 64)
    # The left arm's front is the right arm's front, mirrored.
    assert modern.pixelColor(36, 52) == old.pixelColor(47, 20)
    assert modern.pixelColor(20, 52).name() == "#28dc3c"           # left leg from the right leg
    assert US.looks_slim(_skin_image(slim=True)) and not US.looks_slim(_skin_image())
    assert US.valid_skin(_skin_image()) == "" and "64×64" in US.valid_skin(_skin_image().scaled(32, 32))
    pix = US.render(_skin_image(), False, __import__("PySide6.QtCore", fromlist=["QSize"]).QSize(80, 110))
    assert not pix.toImage().isNull()


def test_old_skin_store_moves_into_the_folder(skin_store, qapp):
    US = __import__("playrax_ext_minecraft_java.ui_skins", fromlist=["x"])
    SK = skin_store
    old = SK.DATA / "skins"
    old.mkdir()
    (old / "abc.png").write_bytes(US.png_bytes(_skin_image()))
    (old / "skins.json").write_text(json.dumps({"skins": [{"id": "abc", "name": "Kept", "variant": "classic"}],
                                                "offline": {"Alex": "abc"}}))
    SK.migrate()
    assert (SK.folder() / "Kept.png").is_file() and SK.offline_skin("Alex")["id"] == "Kept.png"
    assert not old.exists()


def test_skins_window_puts_a_skin_on_an_offline_name(skin_store, qapp):
    US = __import__("playrax_ext_minecraft_java.ui_skins", fromlist=["x"])
    SK = skin_store
    entry = _add_skin(SK, qapp)
    api = _FakeApi()
    api.data_dir = SK.DATA
    ctl = mc.Controller(api)
    ctl.settings["username"] = "Alex"
    dialog = US.SkinsDialog(ctl, None, player="Alex")
    assert entry["id"] in dialog.tiles and dialog.worn_id == US.DEFAULT_ID
    dialog._select(entry["id"])
    dialog._wear()
    assert SK.offline_skin("Alex")["id"] == entry["id"] and dialog.worn_id == entry["id"]
    dialog._select(US.DEFAULT_ID)
    dialog._wear()
    assert SK.offline_skin("Alex") is None
    dialog.deleteLater()


def test_alpha_builds_that_ignore_the_name_get_it_through_the_applet(tmp_path):
    import zipfile
    jar = tmp_path / "a.jar"
    with zipfile.ZipFile(jar, "w") as z:
        z.writestr("net/minecraft/client/Minecraft.class", b"\xca\xfe...Player524...")
        z.writestr("net/minecraft/client/MinecraftApplet.class", b"")
    assert L.ignores_player_name(jar)
    other = tmp_path / "b.jar"
    with zipfile.ZipFile(other, "w") as z:
        z.writestr("net/minecraft/client/Minecraft.class", b"\xca\xfe...Player...")
        z.writestr("net/minecraft/client/MinecraftApplet.class", b"")
    assert not L.ignores_player_name(other)


def test_what_a_microsoft_account_wears_shows_up_in_the_library(skin_store, qapp, monkeypatch, tmp_path):
    import time
    US = __import__("playrax_ext_minecraft_java.ui_skins", fromlist=["x"])
    A = __import__("playrax_ext_minecraft_java.accounts", fromlist=["x"])
    SK = skin_store
    monkeypatch.setattr(A, "STORE", tmp_path / "accounts.json")
    A._put({"id": "0123456789abcdef0123456789abcdef", "name": "SwightUnkown", "token": "t",
            "expires": time.time() + 9999})
    worn = US.png_bytes(_skin_image(slim=True))
    monkeypatch.setattr(US, "_ms_state", lambda account_id: {"capes": [], "variant": "slim", "skin_png": worn})
    api = _FakeApi()
    api.data_dir = SK.DATA
    ctl = mc.Controller(api)
    dialog = US.SkinsDialog(ctl, None, player="0123456789abcdef0123456789abcdef")
    _pump(qapp, lambda: dialog.worn_id not in (None, US.DEFAULT_ID), 5)
    assert dialog.worn_id == "SwightUnkown.png" and dialog.worn_id in dialog.tiles
    assert dialog.tiles[dialog.worn_id].worn and SK.get("SwightUnkown.png")["variant"] == "slim"
    dialog.deleteLater()


def test_a_players_skin_is_named_after_the_player(skin_store, qapp, monkeypatch):
    US = __import__("playrax_ext_minecraft_java.ui_skins", fromlist=["x"])
    SK = skin_store
    png = US.png_bytes(_skin_image(slim=True))
    monkeypatch.setattr(SK, "by_player_name", lambda name: (png, "slim", "Dream"))
    monkeypatch.setattr(US, "ask_text", lambda *a, **k: "dream")
    api = _FakeApi()
    api.data_dir = SK.DATA
    dialog = US.SkinsDialog(mc.Controller(api), None, player="Player")
    dialog._add_player()
    _pump(qapp, lambda: SK.get("Dream.png") is not None, 5)
    assert SK.get("Dream.png")["variant"] == "slim" and not (SK.folder() / "slim.png").exists()
    dialog.deleteLater()


def test_first_install_gives_half_the_memory_and_keeps_a_choice(monkeypatch):
    monkeypatch.setattr(IM, "total_ram_mib", lambda: 32000)
    api = _FakeApi()
    assert mc.Controller(api).settings["maxMemory"] == 16000
    api.store["settings.json"]["maxMemory"] = 6144
    assert mc.Controller(api).settings["maxMemory"] == 6144           # not a first install any more
    existing = _FakeApi()
    existing.store["settings.json"] = {"selected": "x"}
    assert mc.Controller(existing).settings["maxMemory"] == IM.GLOBAL_DEFAULTS["maxMemory"]


def test_a_crash_is_kept_on_the_instance_not_announced(tmp_path, monkeypatch):
    import time
    api = _FakeApi()
    told = []
    api.ui.notify = lambda *a, **k: told.append(a)
    ctl = mc.Controller(api)
    inst = IM.create("Crashy", "1.0")
    (inst.game_dir / "crash-reports").mkdir(parents=True)
    (inst.game_dir / "crash-reports" / "crash-1.txt").write_text(
        "---- Minecraft Crash Report ----\nDescription: Initializing game\n\njava.lang.RuntimeException: boom\n")

    class _Game:
        id = "g"
    ctl._sessions["g"] = (inst.id, L.LaunchSpec([], {}, str(inst.dir), None, "1.0"), time.time() - 5)
    ctl.on_game_stopped(_Game(), 1, 3)
    crashed = IM.get(inst.id).config["lastCrash"]
    assert told == [] and "Initializing game" in crashed["title"] and crashed["file"].endswith("crash-1.txt")
    ctl._sessions["g"] = (inst.id, L.LaunchSpec([], {}, str(inst.dir), None, "1.0"), time.time())
    ctl.on_game_stopped(_Game(), 0, 600)
    assert "lastCrash" not in IM.get(inst.id).config                   # a good session clears it


def test_the_java_line_answers_before_the_loader_has_been_downloaded(monkeypatch):
    """It said "fabric-loader-… does not exist in Mojang's version list"."""
    E = __import__("playrax_ext_minecraft_java.ui_editor", fromlist=["x"])

    def resolve(version):
        if version != "1.21.1":
            raise E.net.DownloadError("does not exist in Mojang's version list")
        return {"javaVersion": {"majorVersion": 21}}
    monkeypatch.setattr(E.V, "resolve", resolve)
    monkeypatch.setattr(E.J, "pick", lambda major, exact_only: None)
    assert E._java_text("fabric-loader-0.16.5-1.21.1", "", True)[0] == 21


def test_a_row_with_a_note_is_drawn_with_its_icon_and_both_halves(qapp):
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QIcon, QPixmap
    from PySide6.QtWidgets import QListWidget, QListWidgetItem
    U = __import__("playrax_ext_minecraft_java.ui_common", fromlist=["x"])
    red = QPixmap(28, 28)
    red.fill(QColor("#ff0000"))

    def drawn(text, icon=None):
        view = QListWidget()
        view.resize(300, 60)
        view.setItemDelegate(U.NoteDelegate(view))
        item = QListWidgetItem(icon, text) if icon else QListWidgetItem(text)
        item.setSizeHint(QSize(100, 46))
        view.addItem(item)
        return view.grab().toImage()
    with_icon = drawn("Fabric\nLightweight", QIcon(red))
    assert any(with_icon.pixelColor(x, 24) == QColor("#ff0000") for x in range(60)), "the icon went"
    assert drawn("Fabric\nLightweight") != drawn("Fabric\nHeavy") != drawn("Fabric")
    assert drawn("1.21\t2024-06-13") != drawn("1.21\t2025-06-13")


# ── browsing Modrinth ────────────────────────────────────────────────────────
@pytest.fixture
def shelf(tmp_path, monkeypatch):
    """The catalogue for a Fabric 1.21.1 instance, with Modrinth played by a dictionary."""
    from types import SimpleNamespace
    cat = __import__("playrax_ext_minecraft_java.catalogue", fromlist=["x"])
    inst = SimpleNamespace(mc_version="1.21.1", loader=("fabric", "0.16"), modrinth_loaders=["fabric"], is_bta=False,
                           game_dir=tmp_path, describe=lambda: "1.21.1 · Fabric")
    (tmp_path / "mods").mkdir()
    return cat, cat.ContentCatalogue(inst, cat.C.KINDS["mod"]), tmp_path / "mods"


def _version(number, *, games=("1.21.1",), loaders=("fabric",), date="2026-01-01T00:00:00Z", kind="release"):
    return {"id": f"v{number}", "version_number": str(number), "game_versions": list(games), "loaders": list(loaders),
            "version_type": kind, "date_published": date, "files": [{"filename": f"m-{number}.jar", "url": "https://x",
                                                                     "primary": True}]}


def test_the_version_that_fits_the_instance_comes_first(shelf, monkeypatch):
    from playrax.api.browser import Entry, Query
    cat, shelf, _mods = shelf
    versions = [_version(3, games=["1.21.4"], date="2026-03-01T00:00:00Z"),
                _version(2, loaders=["forge"], date="2026-02-01T00:00:00Z"), _version(1)]
    monkeypatch.setattr(cat.MR, "project", lambda pid: {"body": "# Hi", "source_url": "https://s", "gallery": [
        {"url": "b"}, {"url": "a", "featured": True}]})
    monkeypatch.setattr(cat.MR, "project_versions", lambda pid, **kw: list(versions))
    page = shelf.open(Entry("p", "P"), Query(filters={"mc": "", "loader": ""}))
    assert [(r.name, r.fits) for r in page.releases] == [("1", True), ("3", False), ("2", False)]
    assert page.pictures == ["a", "b"] and page.links[0][1] == "https://s" and not page.warning
    assert shelf.question(Entry("p", "P"), page.releases[0]) == ""
    assert "1.21.4" in shelf.question(Entry("p", "P"), page.releases[1])
    del versions[2]
    assert shelf.open(Entry("p", "P"), Query(filters={"mc": "", "loader": ""})).warning


def test_a_mod_put_there_by_hand_counts_as_installed(shelf, monkeypatch):
    cat, shelf, mods = shelf
    (mods / "known.jar").write_bytes(b"1")
    (mods / "own.jar").write_bytes(b"2")
    cat.C.write_index(mods, "indexed.jar", name="I", version="1", project_id="pi", version_id="vi")
    (mods / "indexed.jar").write_bytes(b"3")
    asked = []

    def identify(paths):
        asked.append(sorted(p.name for p in paths))
        return {p: {"project_id": "pk", "id": "vk"} for p in paths if p.name == "known.jar"}
    monkeypatch.setattr(cat.MR, "identify", identify)
    assert shelf.installed() == {"pi": "vi", "pk": "vk"}
    assert shelf.installed() == {"pi": "vi", "pk": "vk"} and asked == [["known.jar", "own.jar"]]    # asked once


def test_installing_over_a_mod_put_there_by_hand_replaces_it(shelf, monkeypatch):
    from playrax.api.browser import Entry
    from playrax.api.run import Progress
    cat, shelf, mods = shelf
    (mods / "m-old.jar").write_bytes(b"1")
    monkeypatch.setattr(cat.MR, "identify", lambda paths: {p: {"project_id": "p", "id": "v0"} for p in paths})
    monkeypatch.setattr(cat.MR, "compatible_versions", lambda *a: [_version(1)])
    monkeypatch.setattr(cat.net, "download", lambda job, *a, **k: job.dest.write_bytes(b"new"))
    plan = shelf.plan([(Entry("p", "P"), None)], Progress())
    assert plan.items[0].replaces and sorted(p.name for p in mods.glob("*.jar")) == ["m-old.jar"], "not yet"
    shelf.install_all(plan.items, Progress())
    assert sorted(p.name for p in mods.iterdir() if p.suffix == ".jar") == ["m-1.jar"]
    assert shelf.installed() == {"p": "v1"}
    shelf.remove(Entry("p", "P"))
    assert shelf.installed() == {}


def test_calling_an_install_off_is_heard_as_that(shelf, monkeypatch):
    from playrax.api.browser import Entry
    from playrax.api.run import Cancelled, Progress
    cat, shelf, _mods = shelf
    monkeypatch.setattr(cat.MR, "compatible_versions", lambda *a: [_version(1)])
    progress = Progress()
    progress.cancel.set()
    with pytest.raises(Cancelled):
        shelf.plan([(Entry("p", "P"), None)], progress)


@pytest.fixture
def modrinth(shelf, monkeypatch):
    """What Modrinth knows: ``{project: version}``, and what its projects need of each other."""
    cat, shelf, mods = shelf
    known = {}

    def add(pid, *deps, **kw):
        version = {**_version(1, **kw), "id": f"{pid}1", "project_id": pid, "dependencies": [
            {"project_id": other, "dependency_type": kind} for kind, other in deps]}
        version["files"] = [{"filename": f"{pid}.jar", "url": f"https://x/{pid}", "primary": True, "size": 100}]
        known[pid] = version
        return version
    monkeypatch.setattr(cat.MR, "project_versions", lambda pid, **kw: [known[pid]] if pid in known else [])
    monkeypatch.setattr(cat.MR, "versions_by_id", lambda ids: {v["id"]: v for v in known.values() if v["id"] in ids})
    monkeypatch.setattr(cat.MR, "projects", lambda ids: {i: {"id": i, "title": i.title(), "project_type": "mod"}
                                                         for i in ids})
    monkeypatch.setattr(cat.MR, "identify", lambda paths: {
        p: known[p.name.split(".")[0].removeprefix("own-")] for p in paths if p.name.startswith("own-")})
    fetched = []

    def download(job, *a, **k):
        fetched.append(job.url)
        job.dest.parent.mkdir(parents=True, exist_ok=True)
        job.dest.write_bytes(b"x" * 100)
    monkeypatch.setattr(cat.net, "download", download)
    return cat, shelf, mods, add, fetched


def _plan(shelf, *ids):
    from playrax.api.browser import Entry
    from playrax.api.run import Progress
    return shelf.plan([(Entry(i, i.title()), None) for i in ids], Progress())


def test_a_queue_is_worked_out_as_one(modrinth):
    from playrax.api.run import Progress
    _cat, shelf, mods, add, fetched = modrinth
    add("api")
    add("one", ("required", "api"))
    add("two", ("required", "api"), ("required", "three"), ("optional", "nothing"))
    add("three", ("required", "api"))
    plan = _plan(shelf, "one", "two")
    assert [(i.entry.id, i.needed_by) for i in plan.items] == [
        ("one", []), ("two", []), ("api", ["one", "two", "three"]), ("three", ["two"])]
    assert fetched == [] and not plan.problems
    shelf.install_all([i for i in plan.items if i.entry.id != "two" and i.entry.id != "three"], Progress())
    assert sorted(p.name for p in mods.glob("*.jar")) == ["api.jar", "one.jar"]


def test_what_was_put_in_by_hand_does_not_come_twice(modrinth):
    """Two copies of Fabric API and the game does not start."""
    _cat, shelf, mods, add, _f = modrinth
    add("api")
    add("one", ("required", "api"))
    (mods / "own-api.jar").write_bytes(b"1")
    plan = _plan(shelf, "one")
    assert [i.entry.id for i in plan.items] == ["one"] and plan.already == ["Api"]


def test_a_needed_mod_that_is_switched_off_is_switched_on(modrinth):
    from playrax.api.run import Progress
    _cat, shelf, mods, add, _f = modrinth
    add("api")
    add("one", ("required", "api"))
    add("other")
    (mods / "own-api.jar.disabled").write_bytes(b"1")
    plan = _plan(shelf, "one", "other")
    assert len(plan.already) == 1 and "Api" in plan.already[0]
    shelf.install_all([i for i in plan.items if i.entry.id == "other"], Progress())
    assert (mods / "own-api.jar.disabled").exists(), "nothing that came needs it"
    shelf.install_all([i for i in _plan(shelf, "one").items], Progress())
    assert (mods / "own-api.jar").exists() and not (mods / "own-api.jar.disabled").exists()


def test_two_that_do_not_go_together_are_said_whichever_says_so(modrinth):
    cat, shelf, mods, add, _f = modrinth
    add("one")
    add("two", ("incompatible", "one"))
    assert _plan(shelf, "one", "two").problems == _plan(shelf, "two", "one").problems == [
        "One does not work together with Two"]
    (mods / "two.jar").write_bytes(b"1")
    cat.C.write_index(mods, "two.jar", name="Two", version="1", project_id="two", version_id="two1")
    assert _plan(shelf, "one").problems == ["One does not work together with Two"], "the one that is there says so"
    assert not _plan(shelf, "two").problems


def test_a_download_that_fails_leaves_the_folder_alone(modrinth, monkeypatch):
    from playrax.api.run import Progress
    cat, shelf, mods, add, _f = modrinth
    add("api")
    add("one", ("required", "api"))
    real = cat.net.download

    def broken(job, *a, **k):
        if "api" in job.url:
            raise cat.net.DownloadError("gone")
        real(job, *a, **k)
    monkeypatch.setattr(cat.net, "download", broken)
    with pytest.raises(cat.net.DownloadError):
        shelf.install_all(_plan(shelf, "one").items, Progress())
    assert list(mods.glob("*.jar")) == []


def test_quilt_gets_its_own_fabric_api_when_there_is_one(modrinth):
    _cat, shelf, _mods, add, _f = modrinth
    shelf.inst.loader, shelf.inst.modrinth_loaders = ("quilt", "1"), ["quilt", "fabric"]
    add("P7dR8mSH")
    add("one", ("required", "P7dR8mSH"))
    assert [i.entry.id for i in _plan(shelf, "one").items] == ["one", "P7dR8mSH"]
    add("qvIfYCYJ", loaders=("quilt",))
    assert [i.entry.id for i in _plan(shelf, "one").items] == ["one", "qvIfYCYJ"]


def test_a_modpack_is_picked_from_the_add_window(qapp, monkeypatch, shelf):
    import time
    from types import SimpleNamespace
    cat, *_ = shelf
    add = __import__("playrax_ext_minecraft_java.ui_add", fromlist=["x"])
    hit = {"project_id": "pp", "title": "Big Pack", "slug": "big", "project_type": "modpack"}
    monkeypatch.setattr(cat.MR, "search", lambda *a, **k: {"hits": [hit], "total_hits": 1})
    monkeypatch.setattr(cat.MR, "categories", lambda kind: [])
    monkeypatch.setattr(cat.MR, "game_versions", lambda **k: ["1.21.1"])
    monkeypatch.setattr(cat.MR, "project", lambda pid: {"body": "A pack"})
    monkeypatch.setattr(cat.MR, "project_versions", lambda pid, **k: [_version(7)])
    monkeypatch.setattr(add.V, "list_versions", lambda kinds: [])
    dialog = add.AddInstanceDialog(SimpleNamespace(settings={}, sections=SimpleNamespace(all=lambda: [{"id": "default", "name": ""}])))
    dialog.mode.set_value("modrinth")
    dialog._mode_changed("modrinth")
    assert not dialog.create_btn.isEnabled()
    end = time.time() + 5
    while not dialog.create_btn.isEnabled() and time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert dialog.name.text() == "Big Pack" and dialog.packs.choice()[1].data["id"] == "v7"


def test_switching_one_mod_off_leaves_the_rest_of_the_list_alone(qapp, shelf, monkeypatch):
    import time
    from types import SimpleNamespace
    from PySide6.QtCore import Qt
    cat, shelf, mods = shelf
    content = __import__("playrax_ext_minecraft_java.ui_content", fromlist=["x"])
    for n in range(4):
        (mods / f"mod{n}.jar").write_bytes(b"")
    page = content.ContentPage(SimpleNamespace(settings={}), shelf.inst if hasattr(shelf.inst, "ornithe_generation")
                               else SimpleNamespace(**vars(shelf.inst), ornithe_generation=0), cat.C.KINDS["mod"])
    end = time.time() + 5
    while page.tree.topLevelItemCount() < 4 and time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)
    monkeypatch.setattr(page, "refresh", lambda: pytest.fail("the whole folder was read again"))
    first, second = page.tree.topLevelItem(0), page.tree.topLevelItem(1)
    second.setSelected(True)
    first.setCheckState(0, Qt.CheckState.Unchecked)
    assert (mods / "mod0.jar.disabled").exists() and "3 enabled" in page.count.text() and second.isSelected()
    first.setCheckState(0, Qt.CheckState.Checked)
    assert (mods / "mod0.jar").exists() and "4 enabled" in page.count.text()
    page._set_selected(False)
    assert (mods / "mod1.jar.disabled").exists()


def test_the_screen_playrax_is_on_is_the_first_one(tmp_path, monkeypatch):
    """No screen is the first on Wayland, and LWJGL 2 then goes fullscreen on the largest."""
    import subprocess
    monkeypatch.setattr(V, "CACHE_DIR", tmp_path / "cache")
    real = tmp_path / "bin"
    real.mkdir()
    (real / "xrandr").write_text("#!/bin/sh\ncat <<E\nDP-3 connected primary 2560x1440+0+0 (normal) 5mm\n   2560x1440     59.96*+\nHDMI-A-1 connected 1920x1080+2560+0 (normal)\nE\n")
    (real / "xrandr").chmod(0o755)
    monkeypatch.setattr(L, "wayland_reachable", lambda environ: bool(environ.get("WAYLAND_DISPLAY")))
    path = {"PATH": f"{real}:/usr/bin:/bin"}
    assert L.xrandr_path((1920, 1080, "HDMI-A-1"), path) is None                      # X11, where one is first already
    folder = L.xrandr_path((1920, 1080, "HDMI-A-1"), {**path, "WAYLAND_DISPLAY": "wayland-1"})
    said = subprocess.run([folder + "/xrandr", "-q"], capture_output=True, text=True).stdout.splitlines()
    assert said == ["DP-3 connected 2560x1440+0+0 (normal) 5mm", "   2560x1440     59.96*+", "HDMI-A-1 connected primary 1920x1080+2560+0 (normal)"]


def test_the_agent_is_loaded_once_and_told_everything():
    from playrax_ext_minecraft_java import extra_loaders as XL
    agent = f"-javaagent:{XL.LEGACY_JAR}"
    jvm = ["-Xms1M", "-Xmx2M", "-cp", "x"]
    L.with_agent(jvm)
    assert jvm == ["-Xms1M", "-Xmx2M", agent, "-cp", "x"]
    L.with_agent(jvm, "fullscreen")
    assert jvm[2] == agent + "=fullscreen" and len(jvm) == 5
    jvm = ["-Xms1M", "-Xmx2M", agent + "=skins=http://localhost:1/legacy/", "-cp"]
    L.with_agent(jvm, "fullscreen")
    assert jvm[2] == agent + "=skins=http://localhost:1/legacy/,fullscreen"


def test_the_agent_can_be_loaded_by_the_oldest_java():
    """What is in the jar is what the sources say, for Java 8 and no newer."""
    import struct
    import zipfile
    from playrax_ext_minecraft_java import extra_loaders as XL
    with zipfile.ZipFile(XL.LEGACY_JAR) as jar:
        classes = [n for n in jar.namelist() if n.endswith(".class")]
        assert {"FullscreenFix", "SoundFix", "Redirect", "LegacySkins", "LegacyLaunch", "Agent"} <= {n.rpartition("/")[2][:-6] for n in classes}
        assert all(struct.unpack(">I", jar.read(n)[4:8])[0] <= 52 for n in classes)
        assert b"Premain-Class: org.playrax.legacy.Agent" in jar.read("META-INF/MANIFEST.MF")


def test_a_list_is_there_when_its_server_is_not(tmp_path, monkeypatch):
    import time
    NET = V.net
    monkeypatch.setattr(NET, "KEPT", tmp_path)
    monkeypatch.setattr(NET, "FRESH", 0.0)
    monkeypatch.setattr(NET, "PATIENCE", 0.2)
    asked = []

    def away(url, **_k):
        asked.append(url)
        raise NET.DownloadError("no network")
    monkeypatch.setattr(NET, "get_json", away)
    with pytest.raises(NET.DownloadError):
        NET.get_list("https://x/a")
    monkeypatch.setattr(NET, "get_json", lambda url, **_k: ["1", "2"])
    assert NET.get_list("https://x/a") == ["1", "2"]
    monkeypatch.setattr(NET, "get_json", away)
    assert NET.get_list("https://x/a") == ["1", "2"] and len(asked) == 2

    def slow(url, **_k):
        time.sleep(1.0)
        return ["1", "2", "3"]
    monkeypatch.setattr(NET, "get_json", slow)
    began = time.monotonic()
    assert NET.get_list("https://x/a") == ["1", "2"] and time.monotonic() - began < 0.8
    monkeypatch.setattr(NET, "FRESH", 60.0)
    time.sleep(1.2)
    assert NET.get_list("https://x/a") == ["1", "2", "3"]                             # the question went on by itself
