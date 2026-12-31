"""RecompLauncher in Playrax: getting their release, showing their screens, and passing on what is asked.

Nothing here is their real launcher or a real download. GitHub is a stand-in,
their screens are three small files, and the launcher is a little server that
answers as theirs does.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import threading
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def ext(manager):
    record = manager.extensions["recomp"]
    assert not record.error, record.error
    return record.instance


@pytest.fixture(scope="session")
def part(ext):
    return lambda name: importlib.import_module(f"{type(ext).__module__}.{name}")


def source_zip(path: Path, *, sdk: str = "window.rl = 1;") -> Path:
    plugins = ('pub const SDK: &str = r#"' + sdk + '"#;\n'
               'pub const PAGE_POLICY: &str = "default-src \'none\'; script-src rlplug: http://rlplug.localhost";\n')
    with zipfile.ZipFile(path, "w") as zipped:
        zipped.writestr("Launcher-1/ui/index.html", "<html><head></head><body><script src='app.js'></script></body></html>")
        zipped.writestr("Launcher-1/ui/app.js", "T.event.listen('install', f); ownListen('pad', g); T.event.listen('tauri://drag-drop', h);\n"
                                                "const plug = 'rlplug://localhost/';")
        zipped.writestr("Launcher-1/ui/img/mark.svg", "<svg/>")
        zipped.writestr("Launcher-1/src-tauri/src/plugins.rs", plugins)
        zipped.writestr("Launcher-1/docs/ui/notes.txt", "not the screens")
        zipped.writestr("Launcher-1/ui/../../escape.txt", "no")
    return path


def asset(name: str, data: bytes) -> dict:
    return {"name": name, "browser_download_url": f"https://example.invalid/{name}", "digest": "sha256:" + hashlib.sha256(data).hexdigest()}


def release(version: str, files: dict, **more) -> dict:
    return {"tag_name": f"v{version}", "prerelease": True, "assets": [asset(n, d) for n, d in files.items()], **more}


def appimage(version: str) -> bytes:
    """Stands in for their AppImage: all it can do is unpack itself."""
    return f"#!/bin/sh\n# {version}\nmkdir -p squashfs-root && echo {version} > squashfs-root/AppRun\n".encode()


def upstream(part, tmp_path, version="1.2.0"):
    """An :class:`Upstream` whose GitHub has one release, made here."""
    made = source_zip(tmp_path / "src.zip").read_bytes()
    files = {f"RecompLauncher_{version}_amd64.AppImage": appimage(version), f"RecompLauncher-{version}-source.zip": made}

    def download(url, to, progress=None, **_):
        Path(to).write_bytes(files[url.rsplit("/", 1)[1]])

    said = release(version, files)
    return part("upstream").Upstream(tmp_path / "launcher", lambda url: said if "/tags/" in url else [said], download)


def test_the_newest_build_for_this_machine_is_the_one(part):
    pick = part("upstream").pick
    both = {"RecompLauncher_2_amd64.AppImage": b"a", "RecompLauncher-2-source.zip": b"s", "RecompLauncher_2_aarch64.AppImage": b"b"}
    listed = [release("3", both, draft=True), release("2-beta.1", both), release("1", both)]
    assert pick(listed, "amd64")["version"] == "2-beta.1"                     # a pre-release counts, a draft does not
    assert pick(listed, "aarch64")["app"]["name"].endswith("aarch64.AppImage")
    assert pick([release("4", {"notes.txt": b""})], "amd64") == {} == pick([], "amd64")


def test_a_download_that_is_not_what_github_says_is_thrown_away(part, tmp_path):
    u = part("upstream")
    got = tmp_path / "file"
    got.write_bytes(b"changed on the way")
    with pytest.raises(u.UpstreamError):
        u.check_sum(got, asset("file", b"what it should be"))
    assert not got.exists()
    got.write_bytes(b"x")
    with pytest.raises(u.UpstreamError):
        u.check_sum(got, {"name": "file"})                                    # no sum to check against


def test_their_program_and_the_screens_of_the_same_version(part, tmp_path):
    there = upstream(part, tmp_path)
    assert not there.have() and there.version == ""
    there.install(there.newest())
    assert there.have() and there.version == "1.2.0" and there.program.read_bytes() == appimage("1.2.0")
    assert there.unpacked() and there.run.read_text() == "1.2.0\n" and there.environment()["APPIMAGE"] == str(there.program)
    assert there.program.stat().st_mode & 0o100
    assert (there.screens / "index.html").is_file() and (there.screens / "img" / "mark.svg").is_file()
    assert (there.screens / "_plugin_sdk.js").read_text() == "window.rl = 1;"
    assert "rlplug" in (there.screens / "_plugin_policy.txt").read_text()
    assert not list(tmp_path.rglob("escape.txt")) and not (there.screens / "notes.txt").exists()
    assert not there.follow("1.2.0")                                          # nothing to do
    there.program.write_bytes(appimage("1.3.0"))                              # as when their program updates itself
    assert not there.unpacked()
    there.unpack()
    assert there.run.read_text() == "1.3.0\n"


def test_events_are_read_from_their_own_scripts(part, ext, tmp_path):
    there = upstream(part, tmp_path)
    there.install(there.newest())
    events = importlib.import_module(type(ext).__module__).events_of(there.screens)
    assert events == {"game", "install", "pad"}                               # their window's drag events are made here


def ask(url: str, body=None, host: str | None = None):
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode())
    if host:
        request.add_header("Host", host)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
            return answer.status, dict(answer.headers), answer.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), b""


@pytest.fixture
def site(part, tmp_path):
    there = upstream(part, tmp_path)
    there.install(there.newest())
    data, pictures = tmp_path / "data", tmp_path / "pictures"
    (data / "plugins" / "mine").mkdir(parents=True)
    (data / "plugins" / "mine" / "index.html").write_text("<script src='rlplug://localhost/_sdk/rl.js'></script>")
    pictures.mkdir()
    (pictures / "shot.png").write_bytes(b"png")
    (tmp_path / "secret.txt").write_text("secret")
    asked = []
    made = part("server").Site(there.screens, data, [pictures], lambda what, said: asked.append((what, said)) or "done")
    made.asked_for, made.here = asked, tmp_path
    yield made
    made.close()


def test_their_page_is_served_with_the_stand_in_before_their_scripts(site):
    status, headers, body = ask(site.address)
    assert status == 200 and body.index(b"_px/shim.js") < body.index(b"app.js") and b"_px/playrax.css" in body
    assert "script-src 'self'" in headers["Content-Security-Policy"]
    base = site.address.rsplit("/", 1)[0]
    assert ask(f"{base}/_px/shim.js")[0] == 200
    assert site.plugins_origin.encode() in ask(f"{base}/app.js")[2]           # their plugin pages' address is ours


def test_nothing_else_on_the_computer_can_use_it(site):
    base = site.address.rsplit("/", 1)[0]
    assert ask(f"{site.origin}/index.html")[0] == 404                         # without the key
    assert ask(site.address, host="evil.example")[0] == 404                   # a name that only points here
    assert ask(f"{base}/../secret.txt")[0] == 404
    assert ask(f"{base}/%2e%2e%2f%2e%2e%2fsecret.txt")[0] == 404
    assert ask(f"{base}/_px/file?p={site.here / 'secret.txt'}")[0] == 404      # not one of their picture folders
    assert ask(f"{base}/_px/file?p={site.here / 'pictures' / 'shot.png'}")[2] == b"png"
    assert ask(f"{site.origin}/wrong/_px/invoke", {"cmd": "x"})[0] == 404 and not site.asked_for


def test_what_their_page_asks_comes_here_and_what_is_said_goes_back(site):
    base = site.address.rsplit("/", 1)[0]
    status, _, body = ask(f"{base}/_px/invoke", {"id": "a-1", "cmd": "get_state", "args": {}})
    assert status == 200 and json.loads(body) == {"v": "done"}
    assert site.asked_for == [("invoke", {"id": "a-1", "cmd": "get_state", "args": {}})]
    since = site.mail.last
    site.mail.post({"e": "toast", "p": "hello"})
    said = json.loads(ask(f"{base}/_px/events?since={since}")[2])
    assert said == {"last": since + 1, "m": [{"e": "toast", "p": "hello"}]}


def test_a_plugin_page_has_an_address_of_its_own_and_only_while_it_is_on(site):
    page = f"{site.plugins_origin}/mine/index.html"
    assert ask(page)[0] == 404
    (site.data / "plugins.json").write_text(json.dumps({"plugins": {"mine": {"enabled": True}}}))
    status, headers, body = ask(page)
    assert status == 200 and f"{site.plugins_origin}/_sdk/rl.js".encode() in body
    assert headers["Content-Security-Policy"] == f"default-src 'none'; script-src {site.plugins_origin}"
    assert ask(f"{site.plugins_origin}/_sdk/rl.js")[2] == b"window.rl = 1;"
    assert ask(f"{site.plugins_origin}/{site.key}/index.html")[0] == 404       # none of their screens are there
    (site.data / "plugins.json").write_text(json.dumps({"all_off": True, "plugins": {"mine": {"enabled": True}}}))
    assert ask(page)[0] == 404


class Theirs(BaseHTTPRequestHandler):
    """Answers as their control server does."""

    def log_message(self, *args):
        pass

    def do_POST(self):                                                          # noqa: N802
        said = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        name, args = said["params"]["name"], said["params"]["arguments"]
        if self.headers["Authorization"] != "Bearer password":
            self.send_response(401)
            self.end_headers()
            return
        self.server.heard.append((name, args))
        if name == "launcher_status":
            result = {"structuredContent": {"version": "1.2.0"}}
        elif args["code"].startswith("\nconst x = window.__px;\nif (!x) return { v: false };"):
            ready = self.server.relay
            result = {"structuredContent": {"v": ready}}
        elif "window.__px = " in args["code"]:
            self.server.relay = True
            result = {"structuredContent": {"v": True}}
        else:
            result = {"isError": True, "content": [{"type": "text", "text": "it went wrong"}]}
        body = json.dumps({"jsonrpc": "2.0", "id": said["id"], "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_talking_to_the_hidden_launcher(part, tmp_path):
    control = part("control")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Theirs)
    server.heard, server.relay = [], False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        session = control.Session(tmp_path / "program", tmp_path / "log", events=["game"])
        session._port, session._token = server.server_port, "password"
        assert session.status() == {"version": "1.2.0"}
        assert session.invoke("play", {"id": "x"}, "k1") == "k1"              # the relay goes in first where it is missing
        calls = [a for n, a in server.heard if n == "ui_eval"]
        assert [c["args"].get("cmd") for c in calls] == ["play", None, "play"] and calls[1]["args"] == {"events": ["game"]}
        with pytest.raises(control.ControlError, match="it went wrong"):
            session.run("return 1")
        session._token = "other"
        with pytest.raises(control.ControlError, match="401"):
            session.status()
    finally:
        server.shutdown()
        server.server_close()


def test_somebody_elses_launcher_is_noticed_and_a_waiting_shortcut_is_not(part, tmp_path):
    control = part("control")
    for pid, comm, words in ((10, "recomplauncher", b"/opt/rl\0"), (11, "recomplauncher", b"/opt/rl\0--play\0x\0"), (12, "bash", b"bash\0")):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "comm").write_text(comm + "\n")
        (tmp_path / str(pid) / "cmdline").write_bytes(words)
    (tmp_path / "self").mkdir()
    assert control.others(proc=tmp_path) == [10]


@pytest.fixture
def library(ext, part, tmp_path, monkeypatch):
    """The extension with records of its own, one game installed there."""
    folder, game = tmp_path / "rl", tmp_path / "Games" / "zelda"
    (folder / "cache").mkdir(parents=True)
    game.mkdir(parents=True)
    (folder / "library.json").write_text(json.dumps({"installed": {
        "zelda": {"id": "zelda", "name": "A Port", "path": str(game), "version": "2.0", "size": 1234},
        "gone": {"id": "gone", "name": "Gone", "path": str(tmp_path / "nowhere")}}, "settings": {"check_updates": True}}))
    (folder / "cache" / "pc-catalog.json").write_text(json.dumps({"apps": [
        {"id": "zelda", "blurb": "Short", "author": "Them", "cover": "https://example.invalid/c.jpg", "logo": "javascript:no",
         "about": {"summary": "Long words", "genres": ["Adventure"], "publisher": "Someone", "released": "2000-04-27"}}]}))
    monkeypatch.setattr(ext, "records", part("records").Records(folder))
    monkeypatch.setattr(ext, "controllers", {})
    monkeypatch.setattr(ext, "_there", set())
    changed = []
    monkeypatch.setattr(ext.api.games, "changed", lambda: changed.append(1))
    ext.changed_count = changed
    return ext


def test_what_the_launcher_installed_is_in_the_library(library):
    library.sync()
    assert list(library.controllers) == ["zelda"] and library.changed_count == [1]
    library.sync()
    assert library.changed_count == [1]                                        # nothing changed, nothing said
    one = library.controllers["zelda"]
    said = one._games()[0]
    assert said["name"] == "A Port" and said["install_size"] == 1234 and said["movable"] is False
    assert one.installed() and one.version() == "2.0" and one.spec.description == "Long words" and one.spec.release_year == 2000
    assert library.records.picture("zelda", "cover").endswith("c.jpg") and library.records.picture("zelda", "logo") == ""
    assert library.records.settings() == {"check_updates": True}


def test_at_start_no_refresh_is_asked_for(library):
    library.sync(tell=False)                                                   # there may be no window yet
    assert list(library.controllers) == ["zelda"] and library.changed_count == []


def test_what_their_screens_ask_that_is_Playrax_s_to_do(library, monkeypatch):
    ext = library
    opened, asked, posted, fills = [], [], [], []

    class Page:
        def fullscreen(self, on):
            fills.append(on)

        def zoom(self, factor):
            fills.append(factor)

    monkeypatch.setattr(ext, "page", Page())
    monkeypatch.setattr(ext, "site", type("S", (), {"mail": type("M", (), {"post": staticmethod(posted.append)})()})())
    monkeypatch.setattr(ext, "_gui", type("G", (), {"do": type("D", (), {"emit": staticmethod(lambda fn: fn())})()})())
    monkeypatch.setattr(ext.api.ui, "open_link", opened.append)

    class Session:
        def invoke(self, cmd, args, key):
            asked.append((cmd, args, key))

    monkeypatch.setattr(ext, "ensure", lambda progress=None: Session())
    for cmd, args in (("open_url", {"url": "https://example.invalid/x"}), ("set_ui_scale", {"scale": 9}), ("prepare_tv_mode", {}),
                      ("leave_tv_mode", {}), ("get_catalog", {"force": False})):
        ext.asked("invoke", {"cmd": cmd, "args": args, "id": cmd})
    assert opened == ["https://example.invalid/x"] and fills == [2.0, True, False]
    assert asked == [("get_catalog", {"force": False}, "get_catalog")]          # only this one was for their launcher
    assert [m["r"] for m in posted] == ["open_url", "set_ui_scale", "prepare_tv_mode", "leave_tv_mode"]
    ext.asked("invoke", {"cmd": "open_url", "args": {"url": "file:///etc/passwd"}, "id": "f"})
    assert opened == ["https://example.invalid/x"] and asked[-1][0] == "open_url"   # theirs refuses that one


def test_a_game_running_there_runs_in_Playrax_and_stop_reaches_it(library, monkeypatch):
    ext = library
    ext.sync()
    launched, calls, running = [], [], []
    game = type("Game", (), {"id": "recomp:zelda", "extension_id": ext.id, "entry": {"key": "zelda"}})()
    monkeypatch.setattr(ext.api.games, "find", lambda key: game if key == "zelda" else None)
    monkeypatch.setattr(ext.api.process, "is_running", lambda g: bool(running))
    monkeypatch.setattr(ext.api.process, "preparing", lambda *a: None)
    monkeypatch.setattr(ext.api.process, "launch", lambda g, cmd, *a, **k: launched.append(cmd) or running.append(1))
    monkeypatch.setattr(ext.api.jobs, "run_async", lambda fn, *a, **k: calls.append(a))
    ext.game_said({"id": "zelda", "state": "running"})
    flag = Path(launched[0][-1])
    assert flag.is_file() and launched[0][:2] == ["sh", "-c"]
    ext.game_said({"id": "zelda", "state": "stopped"})                          # it ended by itself
    assert not flag.exists()
    ext._stopped(game)
    assert calls == []                                                          # nothing to stop there
    running.clear()
    ext.game_said({"id": "zelda", "state": "running"})
    ext._stopped(game)                                                          # Stop pressed here
    assert calls == [("stop", {"id": "zelda"})] and not Path(launched[1][-1]).exists()


def test_nothing_is_downloaded_until_somebody_opens_it(ext):
    assert ext.session is None and not ext.upstream.program.exists()
