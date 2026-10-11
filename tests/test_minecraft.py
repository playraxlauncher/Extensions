import json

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
        self.store: dict = {}
        self.updated: list = []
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
    for name in ("Alpha", "Beta", "Gamma", "Delta"):
        IM.create(name, "1.0")
    ctl = mc.Controller(_FakeApi())
    first = ctl.layout()
    assert [s["id"] for s in first] == ["default"]
    ids = [i for i in first[0]["items"] if i in ("Alpha", "Beta", "Gamma", "Delta")]
    assert ids == ["Alpha", "Beta", "Gamma", "Delta"]           # newest last, not by last played

    old = ctl.add_section("Old versions")
    ctl.move_instance("Gamma", old, 0)
    ctl.move_instance("Alpha", old, 0)
    ctl.move_instance("Delta", "default", 0)
    lay = {s["id"]: s for s in ctl.layout()}
    assert lay[old]["items"] == ["Alpha", "Gamma"]
    assert [i for i in lay["default"]["items"] if i in ids] == ["Delta", "Beta"]

    # Moving within a section accounts for the gap it leaves.
    ctl.move_instance("Alpha", old, 2)
    assert {s["id"]: s for s in ctl.layout()}[old]["items"] == ["Gamma", "Alpha"]

    # A section can be moved, collapsed, renamed and removed; its instances survive.
    ctl.move_section(old, 0)
    assert ctl.layout()[0]["id"] == old
    ctl.set_collapsed(old, True)
    ctl.rename_section(old, "Retro")
    s = ctl.layout()[0]
    assert s["collapsed"] and s["name"] == "Retro"
    ctl.delete_section(old)
    assert [s["id"] for s in ctl.layout()] == ["default"]
    assert {"Alpha", "Gamma"} <= set(ctl.layout()[0]["items"])

    # The order survives a restart, and selecting refreshes the status line at once.
    again = mc.Controller(ctl.api)
    assert again.layout()[0]["items"] == ctl.layout()[0]["items"]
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


def test_liteloader_and_nilloader_versions(monkeypatch):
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
    monkeypatch.setattr(XL.net, "get_text", lambda url, **kw:
                        "<metadata><versioning><versions><version>1.3.6</version><version>1.4.1</version>"
                        "<version>1.10</version></versions></versioning></metadata>")
    assert XL.nilloader_versions()[:2] == ["1.10", "1.4.1"]
    assert XL.supported_versions("nilloader") is None


def test_drops_anywhere_on_the_tab_reach_the_nearest_section(qapp):
    UI = __import__("playrax_ext_minecraft_java.ui_instances", fromlist=["x"])
    from PySide6.QtCore import QByteArray, QMimeData, QPoint, QPointF, Qt
    from PySide6.QtGui import QDropEvent
    for name in ("Drop A", "Drop B", "Drop C"):
        IM.create(name, "1.0")
    api = _FakeApi()

    class _Events:
        def on(self, *a, **k):
            pass
    api.events = _Events()
    ctl = mc.Controller(api)
    tab = UI.InstancesTab(ctl, None)
    tab.resize(1000, 600)
    tab.show()
    _pump(qapp, lambda: False, 0.3)
    view = tab.sections.views[0]
    ids = [t.inst_id for t in view.tiles]
    first, last = view.tiles[0], view.tiles[-1]
    y = first.parentWidget().mapTo(tab, first.geometry().center()).y()
    mime = QMimeData()
    mime.setData(UI.MIME_INSTANCE, QByteArray(last.inst_id.encode()))
    # In the tab's left margin, beside the first tile: nothing there but the tab itself.
    event = QDropEvent(QPointF(4, y), Qt.DropAction.MoveAction, mime, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)
    tab.dropEvent(event)
    _pump(qapp, lambda: False, 0.3)
    order = next(s for s in ctl.layout() if s["id"] == view.section_id)["items"]
    assert order[0] == last.inst_id and order.index(ids[0]) == 1


def test_quiet_crashes_are_found_in_the_log(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "latest.log").write_text(
        "[17:07:12] [FabricLoader/Mixin/ERROR]: Mixin apply for mod minimap failed minimap.mixins.json:X from mod "
        "minimap -> net.minecraft.client.option.GameSettings\n"
        "[17:07:12] [LogUtils/ERROR]:                   Better than Adventure has crashed!\n")
    found = CRASH.diagnose(tmp_path, 0)
    assert found is not None and "minimap" in found.title
