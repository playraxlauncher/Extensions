"""The Discord extension, against a page built the way Discord's is. Nobody's account is used, and nothing leaves the machine."""

import http.server
import importlib
import json
import os
import shutil
import stat
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent

HERE = Path(__file__).parent


@pytest.fixture(scope="module")
def discord(qapp, manager):
    manager.require("discord")
    return importlib.import_module("playrax_ext_discord")


class Settings(dict):
    def on_change(self, _heard):
        pass


def until(qapp, what, seconds=8.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        if what():
            return True
        time.sleep(0.01)
    return bool(what())


STATE = {"there": True, "login": False, "path": "/channels/@me/1", "title": "Mika", "writes": True, "ask": "", "ringing": False, "typing": "", "call": None,
         "guilds": [{"id": "900", "name": "Trail Crew", "folder": False, "open": False, "picture": "", "mentions": 2, "unread": True, "on": False}, {"id": "1", "name": "Mika", "folder": False, "open": False, "picture": "", "mentions": 1, "unread": True, "on": False}],
         "dms": [{"id": "1", "key": "private-channels-uid_1___1", "name": "Mika", "picture": "", "state": "online", "many": False, "note": "Portal 2", "unread": 1, "on": True}, {"id": "2", "key": "private-channels-uid_1___2", "name": "Ayla", "picture": "", "state": "idle", "many": False, "note": "", "unread": 0, "on": False}],
         "channels": [], "voice": {"in": False, "mute": False, "deaf": False, "me": "Swift"},
         "messages": [{"id": "10", "who": "Mika", "picture": "", "joined": False, "time": "2026-12-25T10:00:00.000Z", "words": "hey", "files": [], "image": "", "answers": "", "answered": "", "liked": [["👍", 2]], "mention": False, "failed": False},
                      {"id": "11", "who": "Mika", "picture": "", "joined": True, "time": "2026-12-25T10:01:00.000Z", "words": "still there?", "files": ["map.zip"], "image": "", "answers": "", "answered": "", "liked": [], "mention": False, "failed": False}]}


@pytest.fixture
def ext(discord, manager):
    """The extension as Playrax runs it, with an app of Discord's that only writes down what is pressed in it."""
    one = manager.extensions["discord"].instance
    did = []
    one.app.do = lambda *what, **_: did.append(what)
    one.app.keep_looking(False)

    def show(**other):
        one.app.how = "on"
        one.app.state = {**json.loads(json.dumps(STATE)), **other}
        one.app.changed.emit()
    one.did, one.show_ = did, show
    yield one
    one.app.how, one.app.state = "off", dict(one.app.state, there=False)


# ── what is on the pages ─────────────────────────────────────────────────────
def rows(page, tab=0):
    return page.tabs[tab][1]() if page.tabs else page.rows


def test_until_discord_is_there_the_page_says_what_to_do(ext):
    for how, first in (("off", "Start"), ("elsewhere", "Restart"), ("login", "Show")):
        ext.app.how = how
        some = rows(ext.pages.page())
        assert some[0].words.startswith(first) and some[0].run is not None and "_" not in some[1].hint
    ext.app.how = "none"
    assert ext.pages.card() is None and "not installed" in rows(ext.pages.page())[0].words


def test_a_chat_is_opened_once_and_then_read(ext):
    ext.show_()
    chats = rows(ext.pages.page())
    assert [c.words for c in chats[:2]] == ["Mika", "Ayla"] and chats[0].value == "1 new" and chats[0].state == "online" and chats[1].state == "away"
    page = chats[0].page()
    assert not ext.did, "Discord is there already"
    said = [r for r in page.rows if r.look == "message"]
    assert [m.hint for m in said] == ["hey", "still there?\n📎 map.zip"] and said[1].joined and said[0].under == "👍 2" and page.ends
    page.write("  on my way ")
    assert ext.did == [("say", "on my way")]
    other = chats[1].page
    assert other().write is None and other().rows[0].words == "Opening…"
    assert ext.did[1:] == [("go", "private-channels-uid_1___2")], "asked for once, however often the page is"


def test_a_server_has_channels_to_write_and_to_speak_in(ext):
    ext.show_(path="/channels/900/901", dms=[], channels=[{"id": "990", "name": "Text", "head": True, "open": True, "voice": False, "people": [], "mentions": 0, "unread": False, "on": False},
              {"id": "901", "name": "general", "head": False, "open": True, "voice": False, "people": [], "mentions": 3, "unread": True, "on": True},
              {"id": "902", "name": "Lounge", "head": False, "open": True, "voice": True, "people": [{"name": "Tobias", "picture": "", "speaking": True, "live": False, "quiet": False}], "mentions": 0, "unread": False, "on": False}])
    server = next(r for r in rows(ext.pages.page(), 1) if r.words == "Trail Crew")
    some = server.page().rows
    assert some[0].head and some[1].value == "3" and some[2].hint == "Tobias" and some[2].value == "1"
    some[2].run()
    assert ext.did == [("go", "channels___902")]
    ext.show_(path="/channels/900/901", channels=ext.app.state["channels"], voice={"in": True, "where": "Lounge / Trail Crew", "at": "/channels/900/902", "mute": True, "deaf": False, "me": "Swift"})
    page = ext.pages.page()
    call = rows(page)
    assert page.tabs[0][0] == "Call" and call[0].words == "Unmute" and next(r for r in call if r.words == "Tobias").state == "playing"
    call[2].run()
    assert ext.did[-1] == ("leave",) and ext.pages.card().playing and ext.pages.card().note == "Lounge / Trail Crew"


def test_over_a_game_it_says_who_wrote_and_who_speaks(ext, monkeypatch):
    seen, told = [], []
    monkeypatch.setattr(ext.api.ui, "screen_notice", lambda title, text="", **_: seen.append((title, text)))
    monkeypatch.setattr(ext.layer, "tell", lambda **what: told.append(what))
    ext._news, ext._told = None, ()
    ext.show_()
    ext._changed()
    ext._in_game(True)
    assert not seen, "what was unread before is no news"
    ext.show_(dms=[{**STATE["dms"][0], "unread": 2}, STATE["dms"][1]])
    ext._changed()
    assert seen == [("Mika", "wrote to you")], "and not what: somebody may be watching"
    people = [{"name": "Tobias", "picture": "", "speaking": True, "live": False, "quiet": False}, {"name": "Swift", "picture": "", "speaking": False, "live": False, "quiet": False}]
    ext.show_(voice={"in": True, "where": "Lounge", "at": "/channels/900/902", "mute": False, "deaf": False, "me": "Swift"},
              channels=[{"id": "902", "name": "Lounge", "head": False, "open": True, "voice": True, "people": people, "mentions": 0, "unread": False, "on": False}])
    ext._changed()
    assert told[-1]["show"] and [(p["name"], p["speaking"]) for p in told[-1]["people"]] == [("Tobias", True), ("Swift", False)]
    ext._menu_is(True)
    assert not told[-1]["show"] and told[-1]["stay"], "the menu has it, and a game would stand still if it was taken away"
    ext._menu_is(False)
    assert told[-1]["show"]
    ext._in_game(False)
    assert not told[-1]["show"]


def test_the_page_in_the_window(ext, qapp):
    from playrax_ext_discord.page import DiscordPage
    page = DiscordPage(ext)
    ext.app.how = "off"
    page.refresh()
    assert page.stack.currentIndex() == 0
    ext.show_()
    assert page.stack.currentIndex() == 1 and page.channels.item(0).text().startswith("Mika") and "still there?" in page.text.toPlainText()
    page._pressed(page.channels.item(1))
    page.line.setText("hello <b>")
    page._send()
    assert ext.did == [("go", "private-channels-uid_1___2"), ("say", "hello <b>")]
    ext.show_(messages=[{**STATE["messages"][0], "words": "<img src=x>"}])
    assert "<img src=x>" in page.text.toPlainText(), "what somebody wrote is never taken for a page"
    page.deleteLater()


def test_only_the_stream_is_cut_out_of_the_page(discord):
    from playrax_ext_discord.film import part_of
    part = part_of((1280, 720), {"deviceWidth": 1600, "deviceHeight": 900, "film": [400, 100, 800, 450]})
    assert part.getRect() == (320.0, 80.0, 640.0, 360.0) and part_of((1280, 720), {}).getRect() == (0, 0, 1280, 720)


def test_pictures_are_only_fetched_from_discord(ext, monkeypatch):
    asked = []
    monkeypatch.setattr(ext.api.jobs, "run_async", lambda _fn, address, *_a, **_k: asked.append(address))
    ext.pictures._on_the_way.clear()
    assert ext.pictures.of("https://example.com/me.png") == "" and ext.pictures.of("https://cdn.discordapp.com/avatars/1/a.png") == "" and ext.pictures.of("") == ""
    assert asked == ["https://cdn.discordapp.com/avatars/1/a.png"]


def test_the_overlay_can_be_painted(discord, qapp):
    from PySide6.QtGui import QImage, QPainter
    from playrax_ext_discord.overlay import InCall
    layer = InCall()
    layer.said = {"people": [{"name": "Tobias", "speaking": True, "picture": ""}, {"name": "Swift", "speaking": False, "picture": ""}], "at": "top-left"}
    wide, tall = layer.wanted()
    img = QImage(wide, tall, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    layer.paint(p)
    p.end()
    assert any(img.pixelColor(x, 20).green() > 120 and img.pixelColor(x, 20).red() < 110 for x in range(10)), "a green ring round who speaks"
    layer.deleteLater()


# ── the whole way, in a real browser ─────────────────────────────────────────
@pytest.mark.skipif(not shutil.which("electron") or not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")) or not os.environ.get("PLAYRAX_REAL_BROWSER"), reason="opens a window: PLAYRAX_REAL_BROWSER=1, with electron")
def test_the_whole_way(discord, qapp, tmp_path, monkeypatch):
    from playrax_ext_discord import app as module

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                                # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write((HERE / "discord_page.html").read_bytes())

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{server.server_port}/"
    (tmp_path / "package.json").write_text('{"name":"discord","main":"main.js"}')
    (tmp_path / "main.js").write_text(f"const {{app,BrowserWindow}}=require('electron');app.whenReady().then(()=>{{const w=new BrowserWindow({{width:1500,height:900}});w.loadURL('{site}')}});app.on('window-all-closed',()=>app.quit())")
    command = tmp_path / "discord-stand-in"
    command.write_text(f"#!/bin/sh\nexec electron --no-sandbox '{tmp_path}' \"$@\"\n")
    command.chmod(command.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(module, "APPS", ((str(command), "discord", "Discord"),))
    monkeypatch.setattr(module, "SITE", (site,))
    monkeypatch.setattr(module, "running", lambda _c: [])
    app = module.App(Settings())
    failed, films = [], []
    app.failed.connect(failed.append)
    app.film.connect(lambda data, about: films.append((data, about)))
    messages = lambda: [(m["who"], m["words"], m["joined"]) for m in app.state["messages"]]         # noqa: E731
    js = lambda words: app._pipe.ask("Runtime.evaluate", app._session, expression=words)           # noqa: E731 – as the page itself, which only a test does
    try:
        app.start()
        assert until(qapp, lambda: app.on, 20), app.how
        assert [(d["name"], d["state"], d["unread"]) for d in app.state["dms"]] == [("Mika", "online", 1), ("Ayla", "idle", 0)]
        assert [(g["name"], g["mentions"]) for g in app.state["guilds"]] == [("Trail Crew", 2)] and app.state["voice"]["me"] == "Swift"
        app.do("go", app.state["dms"][0]["key"])
        assert until(qapp, lambda: len(messages()) == 3 and app.state["title"] == "Mika")
        assert messages()[:2] == [("Mika", "hey, are you on tonight?", False), ("Mika", "we need one more", True)]
        app.do("say", "auf dem Weg 👍 <b>")
        assert until(qapp, lambda: messages()[-1] == ("Swift", "auf dem Weg 👍 <b>", True)), messages()
        js("test.mika('great')")
        assert until(qapp, lambda: messages()[-1][1] == "great"), "what comes is there by itself"
        js("test.begun('half a sentence')")
        app.do("say", "not on top of that")
        assert until(qapp, lambda: failed == ["write"]) and messages()[-1][1] == "great"
        js("test.begun('')")
        app.do("go", "guildsnav___900")
        assert until(qapp, lambda: len(app.state["channels"]) == 3), app.state["channels"]
        assert [(c["name"], c["head"], c["voice"], [p["name"] for p in c["people"]]) for c in app.state["channels"]] == [("Text", True, False, []), ("general", False, False, []), ("Lounge", False, True, ["Tobias"])]
        app.do("go", "channels___902")
        assert until(qapp, lambda: app.state["voice"]["in"] and app.state["voice"]["where"] == "Lounge / Trail Crew")
        js("test.speaks(true)")
        assert until(qapp, lambda: [p["speaking"] for p in app.state["channels"][2]["people"]] == [True, False])
        app.do("mute")
        assert until(qapp, lambda: app.state["voice"]["mute"] and not app.state["voice"]["deaf"])
        js("test.film()")
        assert until(qapp, lambda: (app.state["call"] or {}).get("film"))
        assert app.state["call"]["people"] == [{"name": "Tobias", "speaking": False, "live": True}]
        app.see("test", True)
        assert until(qapp, lambda: len(films) > 10), len(films)
        from PySide6.QtGui import QImage
        from playrax_ext_discord.film import part_of
        image = QImage.fromData(films[-1][0])
        middle = part_of((image.width(), image.height()), films[-1][1]).center().toPoint()
        assert image.pixelColor(middle).green() > 150 and image.pixelColor(middle).red() < 90, "the stream, and not the page around it"
        app.see("test", False)
        app.do("leave")
        assert until(qapp, lambda: not app.state["voice"]["in"])
        assert js("typeof playrax")["result"]["value"] == "undefined", "the page itself does not see the reader"
    finally:
        process = app._pipe.process if app._pipe else None
        app.close()
        server.shutdown()
        if process is not None:
            try:
                assert process.wait(8) is not None, "it closes with Playrax"
            finally:
                if process.poll() is None:
                    process.kill()
