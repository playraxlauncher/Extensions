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
