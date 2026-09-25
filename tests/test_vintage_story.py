import json

from conftest import load_extension

load_extension("vintage_story")
C = __import__("playrax_ext_vintage_story.core", fromlist=["x"])


def test_custom_data_folder(tmp_path):
    f = C.folders({"dataFolder": str(tmp_path)})
    assert f.versions == tmp_path / "versions" and f.instances == tmp_path / "instances"


def test_required_dotnet(tmp_path):
    (tmp_path / "Vintagestory.runtimeconfig.json").write_text(json.dumps(
        {"runtimeOptions": {"framework": {"name": "Microsoft.NETCore.App", "version": "10.0.0"}}}))
    assert C.required_dotnet(tmp_path) == 10
    assert C.required_dotnet(tmp_path / "missing") == 0


def test_instances_and_compatible_release(tmp_path):
    f = C.folders({"dataFolder": str(tmp_path)})
    inst = C.create_instance(f, "My/World", "1.22.3")
    assert inst.dir.name == "My_World" and inst.mods_dir.is_dir()
    assert [i.name for i in C.list_instances(f)] == ["My/World"]
    mod = {"releases": [{"modversion": "2", "tags": ["1.22.5"]}, {"modversion": "1", "tags": ["1.22.3"]}]}
    assert C.compatible_release(mod, "1.22.3")["modversion"] == "1"
    assert C.compatible_release(mod, "1.22.4")["modversion"] == "2"      # same minor series
    assert C.compatible_release(mod, "1.19.8") is None
