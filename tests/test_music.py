"""Music: what files say, the player, what happens when a game starts, and Spotify, Navidrome and Jellyfin against stand-ins for each."""

import hashlib
import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlparse

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtWebSockets import QWebSocket


def until(qapp, what, seconds=6.0):
    end = time.monotonic() + seconds
    while not (found := what()) and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.005)
    return found


@pytest.fixture(scope="module")
def music(qapp, manager):
    return manager.require("music")


@pytest.fixture
def hub(music):
    """The one that runs, with nothing of an earlier test in it."""
    it = music._running
    hub = it.hub
    for key in ("in_games", "folders", *(k for k in it.config.all() if k.startswith("over_"))):
        if it.config.get(key) is not None:
            it.config.set(key, None)
    hub.engine.stop()
    hub.engine.source, hub.engine.queue, hub.engine.order, hub.engine.at = None, [], [], -1
    hub.engine.shuffle, hub.engine.repeat = False, "off"
    hub.current = hub._held = hub._hushed = None
    for source in hub._sources.values():
        source.now = music.Now()
    hub._games.clear()
    hub._was.clear()
    hub._answers.clear()
    hub._kept.clear()
    yield hub
    hub.engine.stop()


def tone(path, seconds=0.4):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(8000)
        f.writeframes(b"\0\0" * int(8000 * seconds))
    return path


# ── what files say ───────────────────────────────────────────────────────────
PNG = b"\x89PNG\r\n\x1a\n" + b"picture"


def id3(frames: dict, version=3) -> bytes:
    body = b""
    for name, data in frames.items():
        size = len(data)
        body += name.encode() + (bytes((size >> s) & 0x7F for s in (21, 14, 7, 0)) if version == 4 else struct.pack(">I", size)) + b"\0\0" + data
    return b"ID3" + bytes((version, 0, 0)) + bytes((len(body) >> s) & 0x7F for s in (21, 14, 7, 0)) + body


@pytest.mark.parametrize("version", [3, 4])
def test_an_mp3_says_what_it_is_and_how_long(music, tmp_path, version):
    from playrax_ext_music import tags
    words = {"TIT2": "Tïtle 日本", "TPE1": "One", "TALB": "Album", "TPE2": "Many", "TRCK": "3/12", "TYER": "2019"}
    frames = {k: b"\x01" + v.encode("utf-16") for k, v in words.items()} | {"APIC": b"\0image/png\0\x03\0" + PNG}
    path = tmp_path / "a.mp3"
    path.write_bytes(id3(frames, version) + (b"\xff\xfb\x90\x00" + b"\0" * 413) * 100)          # a hundred frames of 128 kbit/s at 44.1 kHz
    said = tags.read(path)
    assert (said.title, said.artist, said.album, said.albumartist, said.track, said.year) == ("Tïtle 日本", "One", "Album", "Many", 3, "2019")
    assert said.pictured and tags.picture(path) == PNG
    assert abs(said.seconds - 100 * 1152 / 44100) < 0.05


def test_flac_says_the_same_and_a_nameless_file_goes_by_its_name(music, tmp_path):
    from playrax_ext_music import tags
    comments = [b"TITLE=Song", b"ARTIST=One", b"ARTIST=Two", b"ALBUM=Album", b"TRACKNUMBER=7", b"DATE=1999-01-02"]
    body = struct.pack("<I", 0) + struct.pack("<I", len(comments)) + b"".join(struct.pack("<I", len(c)) + c for c in comments)
    info = bytes(10) + ((44100 << 44) | (1 << 41) | (15 << 36) | (44100 * 5)).to_bytes(8, "big") + bytes(16)
    picture = struct.pack(">I", 3) + struct.pack(">I", 9) + b"image/png" + struct.pack(">I", 0) + bytes(16) + struct.pack(">I", len(PNG)) + PNG
    path = tmp_path / "a.flac"
    path.write_bytes(b"fLaC" + b"\0" + len(info).to_bytes(3, "big") + info + b"\x04" + len(body).to_bytes(3, "big") + body + b"\x86" + len(picture).to_bytes(3, "big") + picture)
    said = tags.read(path)
    assert (said.title, said.artist, said.album, said.track, said.year, said.seconds) == ("Song", "One, Two", "Album", 7, "1999", 5.0) and tags.picture(path) == PNG
    said = tags.read(tone(tmp_path / "04 - Some One - A Song.wav"))
    assert (said.track, said.artist, said.title, said.seconds) == (4, "Some One", "A Song", 0.4)
    (tmp_path / "broken.mp3").write_bytes(b"ID3\x04\0\0\x7f\x7f\x7f\x7fTIT2")
    assert tags.read(tmp_path / "broken.mp3").title == "broken"


# ── the music on this computer ───────────────────────────────────────────────
@pytest.fixture
def shelf(hub, tmp_path):
    for name in ("Album One/01 First.wav", "Album One/02 Second.wav", "Album One/10 Tenth.wav", "loose.wav", "Album Two/01 Other.wav"):
        tone(tmp_path / name)
    (tmp_path / "Album One/cover.jpg").write_bytes(b"x")
    (tmp_path / "mix.m3u").write_text("#EXTM3U\nAlbum One/02 Second.wav\nnot there.wav\nhttp://radio.example/stream\nloose.wav\n")
    local = hub.source("local")
    local.set_folders([tmp_path])
    local._files = {}
    yield local
    local._likes.clear()


def test_folders_become_albums_and_lists(shelf, tmp_path):
    found = {s.title: s.things for s in shelf.home()}
    albums = found["Albums"]
    assert [a.title for a in albums] == ["Album One", "Album Two"] and albums[0].cover.endswith("cover.jpg")
    assert [t.title for t in shelf.open(albums[0])[0].things] == ["First", "Second", "Tenth"]
    mix = found["Playlists"][0]
    assert [(t.kind, t.title) for t in shelf.open(mix)[0].things] == [("track", "Second"), ("station", "radio.example"), ("track", "loose")]
    assert [t.title for t in shelf.search("tenth")[0].things] == ["Tenth"] and not shelf.search("nothing like it")
    song = shelf.open(albums[0])[0].things[1]
    shelf.like(song, True)
    assert shelf.home()[0].things[0].title == "Second" and shelf.liked(song)
    (tmp_path / "Album One/02 Second.wav").unlink()
    shelf.look_again()
    assert "Second" not in [t.title for s in shelf.home() for t in s.things]


# ── the player ───────────────────────────────────────────────────────────────
def test_songs_follow_each_other_and_the_controls_do_what_they_say(qapp, hub, shelf):
    songs = [t for t in shelf.open(SimpleNamespace(id="all:songs", kind="folder"))[0].things]
    heard = []
    shelf.heard = lambda thing, seconds, *, ended: heard.append((thing.title, ended))
    try:
        hub.play(songs, 1)
        assert hub.current is shelf and hub.now.playing and hub.now.track.title == songs[1].title
        assert until(qapp, lambda: hub.now.track.title == songs[2].title), "the next one by itself"
        assert (songs[1].title, True) in heard
        assert until(qapp, lambda: not hub.now.playing), "and quiet at the end of all of it"
        assert hub.now.track.title == songs[0].title
        hub.play(songs, 0)
        hub.next()
        assert hub.now.track.title == songs[1].title
        hub.previous()
        assert hub.now.track.title == songs[0].title
        hub.toggle()
        assert not hub.now.playing
        hub.enqueue(songs[3])
        assert [t.title for t in shelf.upcoming()][:2] == [songs[3].title, songs[1].title]
        hub.shuffle()
        assert hub.now.shuffle and len(shelf.upcoming()) == len(songs) and hub.now.track.title == songs[0].title
        hub.shuffle()
        assert hub.now.track.title == songs[0].title and [t.title for t in shelf.upcoming()][:2] == [songs[1].title, songs[2].title]
        hub.repeat(), hub.repeat()
        assert hub.now.repeat == "one"
        hub.toggle()
        time.sleep(0.05)
        assert until(qapp, lambda: heard.count((songs[0].title, True)) >= 2) and hub.now.track.title == songs[0].title
    finally:
        del shelf.heard


def test_a_file_that_cannot_be_played_is_passed_over(qapp, hub, shelf, tmp_path, music):
    bad = [music.Thing(str(tmp_path / f"no{i}.mp3"), "track", f"No {i}", source="local") for i in range(2)]
    good = shelf.open(SimpleNamespace(id="all:songs", kind="folder"))[0].things[0]
    said = []
    hub.said.connect(said.append)
    hub.play([*bad, good], 0)
    assert until(qapp, lambda: hub.now.track.title == good.title) and not said
    hub.play(bad, 0)
    assert until(qapp, lambda: said) and not hub.now.playing
    hub.said.disconnect(said.append)


def test_what_was_playing_is_there_the_next_time(qapp, hub, shelf, music):
    from playrax_ext_music.engine import Engine
    songs = shelf.open(SimpleNamespace(id="all:songs", kind="folder"))[0].things
    hub.play(songs, 2)
    hub.toggle()
    hub.engine.save()
    again = Engine(hub.api, lambda key: shelf if key == "local" else None)
    assert again.restore() and again.track.title == songs[2].title and not again._playing and len(again.queue) == len(songs)
    kept = (hub.api.storage.dir / "queue.json").read_text()
    assert "token" not in kept


def test_going_to_a_place_before_the_file_is_open(qapp, hub, shelf, tmp_path, music):
    long = music.Thing(str(tone(tmp_path / "long.wav", 60)), "track", "Long", seconds=60, source="local")
    hub.play([long])
    hub.seek(30)
    assert 29.9 < hub.now.position < 31
    assert until(qapp, lambda: hub.engine._players[hub.engine._turn][0].position() > 30_050) and hub.now.position < 33
    hub.toggle()
    hub.seek(10)
    assert 9.9 < hub.now.position < 10.5


# ── one thing at a time ──────────────────────────────────────────────────────
class Fake:
    def __new__(cls, music, hub, source_id):
        class It(music.Source):
            id = name = source_id

            def play(self, things, at=0, of=None, *, shuffle=False):
                self.now = music.Now(things[at], True, volume=0.8)
                self.changed.emit()

            def pause(self):
                self.now = self.now.but(playing=False)
                self.changed.emit()

            def resume(self):
                self.now = self.now.but(playing=True)
                self.changed.emit()

            def set_volume(self, loud):
                self.now = self.now.but(volume=loud)
                self.changed.emit()
        it = It(hub)
        hub.add(it)
        return it


@pytest.fixture
def two(music, hub):
    one, other = Fake(music, hub, "one"), Fake(music, hub, "other")
    yield one, other, lambda source: hub.play([music.Thing("a", "track", "A", source=source.id)])
    hub.remove("one"), hub.remove("other")


def test_one_pauses_for_the_other(hub, two):
    one, other, play = two
    play(one)
    play(other)
    assert hub.current is other and other.now.playing and not one.now.playing
    one.resume()                                         # in its own window
    assert hub.current is one and not other.now.playing
    hub.remove("one")
    assert hub.current is None


@pytest.mark.parametrize("how, during", [("keep", (True, 0.8)), ("pause", (False, 0.8)), ("quiet", (True, 0.4))])
def test_a_game_starts_and_ends(music, hub, two, how, during):
    one, _other, play = two
    hub.api.config.set("in_games", how)
    play(one)
    game = SimpleNamespace(id="g")
    hub.game_started(game)
    assert (one.now.playing, one.now.volume) == during
    hub.game_stopped(game)
    assert (one.now.playing, one.now.volume) == (True, 0.8)


def test_what_somebody_paused_during_a_game_stays_so(hub, two):
    one, _other, play = two
    hub.api.config.set("in_games", "pause")
    play(one)
    hub.game_started(SimpleNamespace(id="g"))
    hub.toggle(), hub.toggle()
    hub.game_stopped(SimpleNamespace(id="g"))
    assert not one.now.playing


# ── other programs ───────────────────────────────────────────────────────────
def test_other_players_are_seen_once_they_play(music, hub):
    from playrax_ext_music.mpris import PREFIX
    bus, others = hub.bus, hub.others
    said = {"PlaybackStatus": "Paused", "Metadata": {"xesam:title": ("s", "A video"), "mpris:length": ("x", 60_000_000), "xesam:artist": ("as", ["Someone"])}, "Position": 5_000_000, "CanSeek": True}
    bus._take("met", PREFIX + "firefox.instance_1", {"owner": ":1.5", "root": {"Identity": "Firefox"}, "said": said})
    assert not others.ready, "a tab that is only open is not music"
    bus._take("props", ":1.5", {"PlaybackStatus": "Playing"})
    assert hub.current is others and hub.now.track.title == "A video" and hub.now.track.by == "Someone" and 4.9 < hub.now.position < 6 and hub.now.of == "Firefox"
    told = []
    bus.tell, was = (lambda player, member, sig=None, body=(): told.append((member, body))), bus.tell
    try:
        hub.toggle(), hub.next(), hub.seek(30)
        assert [t[0] for t in told] == ["Pause", "Next", "Seek"] and 24e6 < told[2][1][0] < 25.2e6
    finally:
        bus.tell = was
    bus._take("met", PREFIX + "spotify", {"owner": ":1.6", "root": {}, "said": {**said, "PlaybackStatus": "Playing"}})
    assert others.player.key == "firefox", "Spotify has a source of its own"
    bus._take("gone", PREFIX + "firefox.instance_1", None)
    bus._take("gone", PREFIX + "spotify", None)
    assert not others.ready and hub.now.track is None


def test_only_the_programs_somebody_wants_are_looked_at(music, hub):
    others = hub.others
    assert others.mode == "all" and others.allowed("Firefox")
    others.choose("except")
    others.tick("firefox", True)
    assert not others.allowed("Firefox") and others.allowed("VLC media player")
    others.choose("only")
    assert others.allowed("FireFox") and not others.allowed("VLC media player")
    assert "firefox" in {n.casefold() for n in others.seen()}
    from playrax_ext_music.settings import General
    page = General(music._running)                 # and it can be chosen on Music's page in Settings
    page.deleteLater()
    others.choose("all")


# ── on the console ───────────────────────────────────────────────────────────
def test_the_console_has_a_player_shelves_and_a_search(qapp, music, hub, shelf):
    console = music._running.console
    assert console.card().title == "Music" and console.card().page is not None
    page = console.page()
    assert [t[0] for t in page.tabs] == ["Listen", "Your music", "History", "Search", "Services", "Over a game"] and [t[0] for t in console.over().tabs] == ["Listen", "Your music", "Search"]
    assert until(qapp, lambda: hub.library("albums")[0])
    console.part = "albums"
    rows = console.library()
    pills = [r.words for r in rows if getattr(r, "look", "") == "pill"]
    assert pills[0] == "Everywhere" and {"This computer", "Radio"} < set(pills) and [p for p in pills if p in ("Playlists", "Albums", "Songs")] == ["Playlists", "Albums", "Songs"] and next(r for r in rows if r.words == "Albums").strong, "where it is from first, and then what it is"
    next(r for r in rows if r.words == "Radio").run()
    assert not any(r.words == "Album One" for r in console.library()) and console.only == "radio"
    console.only = ""
    album = next(r for r in rows if r.words == "Album One")
    assert album.look == "cover"
    assert until(qapp, lambda: len(album.page().rows) == 5), "play, shuffle and three songs"
    inside = album.page()
    assert [r.look for r in inside.rows] == ["pill", "pill", "line", "line", "line"] and inside.title == "Album One"
    inside.rows[3].run()
    player = console.listen()[0]
    assert player.words == "Second" and player.small == "This computer" and not next(c for c in player.controls if c.main).busy and [c.main for c in player.controls].count(True) == 1 and player.under == "Album One"
    assert album.page().rows[3].value == "Playing"
    assert [t.title for t in hub.recent()][:1] == ["Album One"], "what it was from is gone back to, and not the song"
    assert any(r.head and r.words == "Jump back in" for r in console.listen())
    card = console.card()
    assert card.title == "Second" and card.name == "Music" and card.playing and card.share >= 0
    names = [r.words for r in console.listen()]
    assert names[1:3] == ["Music volume", "Up next"] and console.coming().rows[0].words == hub.current.upcoming()[0].title
    next(c for c in player.controls if c.icon == "heart").run()
    assert hub.now.liked
    search = console.searching()[0]
    search.write("tenth")
    assert until(qapp, lambda: any(r.words == "Tenth" for r in console.searching()))
    search.write("")
    services = {r.words: r for r in console.services()}
    assert services["This computer"].on and services["This computer"].run is None
    assert services["Tidal"].value == "Not signed in" and services["Tidal"].run is not None


def test_what_has_no_cover_gets_one_that_is_always_the_same(qapp, music, hub, tmp_path):
    from playrax_ext_music.covers import drawn, initials
    assert [initials(w) for w in ("Tiny Red Spots", "179", "cube", "(???)", "2 Many")] == ["TS", "179", "C", "♪", "2M"]
    assert drawn("One", 60) == drawn("one", 60) != drawn("Two", 60)
    none, gone = music.Thing("1", "album", "No cover", source="local"), music.Thing("2", "album", "Gone", cover="own:nobody:x", source="local")
    for thing in (none, gone):
        assert until(qapp, lambda thing=thing: hub.covers.of(thing).endswith(".jpg")), "also when its own cannot be had"
    assert hub.covers.of(none) != hub.covers.of(gone) and hub.covers.of(None) == ""


# ── services with a player on their website ──────────────────────────────────
@pytest.fixture
def service(hub, manager, monkeypatch):
    """One of them with a page that only says what a test has it say."""
    manager.require("youtube_music")
    source, heard = hub.source("youtube"), []

    class Page:
        def runJavaScript(self, words, _world):                  # noqa: N802
            heard.append(json.loads(words.partition(".hear(")[2][:-1]))

        def deleteLater(self):                                   # noqa: N802
            pass

    pages = []

    def open_():
        if source.page is None:
            source.page = Page()
            pages.append(source.page)
    monkeypatch.setattr(source, "_open", open_)
    source._closed = True                                        # whoever still waits for the page in an earlier test gives up
    time.sleep(0.25)
    source._closed = False
    yield SimpleNamespace(source=source, heard=heard, say=source._said, pages=pages)
    source.shut()
    source._is(None)
    source._song, source._before, source._again, source._refused = None, "", [], ""


SONG = {"id": "v1", "kind": "track", "title": "One", "by": "Somebody", "seconds": 100, "data": {"list": "L"}}


def test_every_service_is_an_extension_of_its_own(hub, manager, music):
    from playrax_ext_music.services import SERVICES
    for service in SERVICES:
        manager.require(service.ext_id)
        source = hub.source(service.id)
        assert source is not None and source.name == service.name and source.mark == service.letter and source.own.id == service.ext_id, service.ext_id
        assert source.has_settings and source.about and service.about and source in hub.settled()
        if isinstance(source, music.Web) and service.id != "spotify":
            assert source.page is None and source.site.startswith("https://") and source.script.is_file() and "px.now" in source.words()
    assert not music._running.offers(), "and one that is there is not on offer any more"
    assert "30 seconds" in hub.source("deezer").about and hub.source("deezer").needs == "paid"
    before = hub.source("tidal")
    manager.unload("tidal")
    assert hub.source("tidal") is None and before._closed and [s.id for s in music._running.offers()] == ["tidal"]
    assert music._running.console.services()[-1].words == "Tidal" and music._running.console.services()[-1].value == "Add"
    manager.require("tidal")
    manager.enable("tidal")


def test_a_service_is_asked_and_told_once_its_page_is_there(qapp, hub, service, music):
    source, heard, say = service.source, service.heard, service.say
    found = hub.look(source)
    assert found.busy and not heard
    say({"hello": 1})
    assert until(qapp, lambda: heard) and heard[0]["ask"] == "home"
    say({"id": heard[0]["id"], "found": [{"title": "For you", "things": [SONG, {"id": "", "title": "nothing"}]}, {"title": "songs", "things": [SONG]}, {"title": "Empty", "things": []}]})
    assert until(qapp, lambda: not found.busy) and [(s.title, len(s.things)) for s in found.shelves] == [("For you", 1), ("Songs", 1)]
    hub.play(found.things, 0)
    assert heard[-1]["tell"] == "play" and heard[-1]["with"]["things"][0]["data"] == {"list": "L"} and hub.now.track.title == "One" and hub.now.loading and hub.now.position == 0
    say({"now": None})
    assert hub.now.track is not None, "it is on its way to it"
    say({"now": {"track": SONG, "playing": True, "at": 10, "length": 100, "volume": 0.5, "repeat": "off", "up": [{**SONG, "id": "v2", "title": "Two"}], "advert": False, "of": ""}})
    assert hub.current is source and hub.now.playing and not hub.now.loading and 9.9 < hub.now.position < 11 and [t.title for t in source.upcoming()] == ["Two"]
    assert hub._voice() is source.now, "and the desktop's own controls are told about it"
    hub._commanded("Pause", None)
    assert heard[-1]["tell"] == "pause" and not hub.now.playing
    say({"now": {"track": {**SONG, "title": "Something to buy"}, "playing": True, "at": 1, "length": 15, "advert": True, "next": False, "seeks": False}})
    assert hub.now.advert and music._running.console.card().title == "Advert" and not hub.now.skips
    assert source.library() == [] and not source.can_like(found.things[0]), "nobody is signed in"
    say({"who": "Me"})
    assert source.state == ("Signed in as Me", True) and source.can_like(found.things[0]) and source.own.storage.load("account.json") == {"who": "Me"}


def test_what_was_asked_survives_a_page_that_is_loaded_anew(qapp, service):
    source, heard, say = service.source, service.heard, service.say
    source.tell("play", things=[], at=0)
    assert not heard
    say({"hello": 1})
    assert [h["tell"] for h in heard] == ["play"]
    say({"hello": 1})
    assert [h["tell"] for h in heard] == ["play", "play"]
    say({"did": heard[0]["n"]})
    say({"hello": 1})
    assert len(heard) == 2, "and is not done again once it is done"


def test_nobody_waits_for_a_page_that_is_not_coming(qapp, service):
    """Playrax waits for its workers when it closes, and one of them waited for a page for as long as pages may take."""
    source, said = service.source, []

    def work():
        try:
            source.search("something")
        except Exception as exc:                                 # noqa: BLE001
            said.append(str(exc))
    worker = threading.Thread(target=work)
    worker.start()
    assert until(qapp, lambda: source.page is not None) and not said
    began = time.monotonic()
    source._closed = True
    try:
        worker.join(3)
    finally:
        source._closed = False
    assert said == ["YouTube Music could not be reached."] and time.monotonic() - began < 1


# ── a song that gets stuck ───────────────────────────────────────────────────
@pytest.fixture
def playing(hub, service, music, monkeypatch):
    """A song from a service in its fourteenth second, and a clock that only goes on when a test says so."""
    from playrax_ext_music import web
    clock = SimpleNamespace(now=1000.0)
    real = time.monotonic
    monkeypatch.setattr(web.time, "monotonic", lambda: clock.now if threading.current_thread() is threading.main_thread() else real())
    source, things = service.source, [music.Thing.unpack({**SONG, "id": f"v{i}", "title": f"Song {i}", "source": "youtube"}) for i in range(3)]
    service.say({"hello": 1})
    hub.play(things, 1)
    source._watch.stop()                                         # the test looks after it by hand

    def goes(at, i=1, **more):
        service.say({"now": {"track": {**SONG, "id": f"v{i}", "title": f"Song {i}"}, "playing": True, "at": at, "length": 100, **more}})

    def later(seconds):
        for _n in range(round(seconds)):
            clock.now += 1
            source._look_after()
    goes(14)
    return SimpleNamespace(source=source, goes=goes, later=later, heard=service.heard, say=service.say, pages=service.pages, hub=hub, told=lambda: [h["tell"] for h in service.heard if "tell" in h])


def test_a_song_that_stands_still_is_seen_to_and_got_going_again(playing):
    """YouTube Music stopped in the middle of songs, and the button went on showing that it played."""
    p = playing
    for second in range(15, 20):
        p.later(1)
        p.say({"beat": second})
    assert p.hub.now.playing and not p.hub.now.loading
    p.later(4)
    assert p.hub.now.loading and p.hub.now.playing and p.hub.now.position < 20, "it is said to be loading, and the clock stands still with it"
    p.later(4)
    assert p.told()[-1] == "resume"
    p.later(7)
    assert p.told()[-1] == "play" and p.heard[-1]["with"]["things"][p.heard[-1]["with"]["at"]]["id"] == "v1", "the same song"
    p.later(10)
    assert len(p.pages) == 2, "and then a new page for it"
    p.say({"hello": 1})
    assert p.told()[-1] == "play"
    p.goes(0.4)
    assert p.told()[-1] == "seek" and 10 < p.heard[-1]["with"]["to"] < 21, "from where it was"
    assert p.hub.now.playing and not p.hub.now.loading and p.source._step == 0


def test_one_that_does_not_come_back_is_given_up(playing):
    p, said = playing, []
    p.hub.said.connect(said.append)
    p.later(70)
    p.hub.said.disconnect(said.append)
    assert not p.hub.now.playing and not p.hub.now.loading and p.hub.now.track is not None
    assert len(said) == 1 and "YouTube Music" in said[0] and "Song 1" in said[0]


def test_a_page_that_refuses_is_believed_the_second_time(playing):
    p = playing
    p.say({"now": {"broken": "Something went wrong"}})
    assert len(p.pages) == 2 and p.hub.now.loading
    p.say({"hello": 1})
    p.goes(20)
    p.source._step = 0
    p.say({"now": {"broken": "Something went wrong"}})
    assert len(p.pages) == 2 and not p.hub.now.playing


def test_a_page_that_falls_over_comes_back_with_the_song(playing):
    p = playing
    p.source._fell_over("crashed", 11)
    assert len(p.pages) == 2 and p.hub.now.track.title == "Song 1" and p.hub.now.loading
    p.hub.toggle()
    p.source._fell_over("crashed", 11)
    assert p.source.page is None and p.hub.now.track.title == "Song 1", "nobody was listening: it is there when it is wanted"
    p.hub.toggle()
    assert len(p.pages) == 3 and p.hub.now.loading


def test_a_page_left_alone_is_closed_and_the_song_stays(playing):
    p = playing
    p.hub.toggle()
    from playrax_ext_music import web
    p.later(web.IDLE * 60 + 5)
    p.source._rest()
    assert p.source.page is None and p.hub.now.track.title == "Song 1" and not p.hub.now.playing
    p.hub.toggle()
    p.say({"hello": 1})
    p.goes(0.2)
    assert p.told()[-1] == "seek" and p.heard[-1]["with"]["to"] >= 14


def test_what_somebody_does_on_the_page_counts(playing):
    p = playing
    p.goes(20, playing=False)
    assert not p.hub.now.playing and not p.source._wants, "it was paused there, and is not started again"
    p.goes(20)
    assert p.hub.now.playing and p.source._wants
    p.goes(99, playing=False)
    assert not p.source._wants
    p.goes(20, playing=True, loading=True)
    assert p.hub.now.loading and p.hub.now.playing


def test_the_end_of_all_of_it_is_no_trouble(playing):
    p = playing
    p.goes(99)
    p.later(9)
    assert not p.hub.now.playing and "resume" not in p.told()


def test_the_song_before_does_not_come_back_for_a_moment(playing):
    p = playing
    p.hub.play([p.hub.now.track.__class__.unpack({**SONG, "id": "v9", "title": "Nine", "source": "youtube"})])
    p.goes(15)
    assert p.hub.now.track.title == "Nine" and p.hub.now.loading
    p.say({"now": {"track": {**SONG, "id": "v9", "title": "Nine"}, "playing": True, "at": 0.5, "length": 80}})
    assert p.hub.now.track.title == "Nine" and not p.hub.now.loading


def test_where_nothing_plays_without_an_account_one_is_asked_to_sign_in(hub, manager, music, monkeypatch):
    manager.require("soundcloud")
    source, said, shown = hub.source("soundcloud"), [], []
    monkeypatch.setattr(source, "show", lambda: shown.append(1))
    monkeypatch.setattr(source, "_open", lambda: None)
    hub.said.connect(said.append)
    hub.play([music.Thing("/a/b", "track", "One", source="soundcloud")])
    hub.said.disconnect(said.append)
    assert shown and said == ["Sign in to SoundCloud to play from it."] and not hub.now.playing


def test_whoever_was_signed_in_before_it_was_an_extension_of_its_own_still_is(hub, service, tmp_path):
    source = service.source
    old = source.api.storage.path("web", "youtube", "Cookies")
    old.write_text("kept")
    source._take_over()
    try:
        assert (source.folder / "Cookies").read_text() == "kept" and not old.parent.exists()
        (source.folder / "Cookies").write_text("newer")
        old.parent.mkdir()
        old.write_text("old")
        source._take_over()
        assert (source.folder / "Cookies").read_text() == "newer", "and nothing newer is lost to it"
    finally:
        for path in (source.folder / "Cookies", old):
            path.unlink(missing_ok=True)


def test_whoever_had_a_service_is_offered_it_back(music, manager, monkeypatch):
    it, notices, fetched = music._running, [], []
    monkeypatch.setattr(type(it.api.ui), "notice", lambda _ui, *said, **more: notices.append((said, more)))
    monkeypatch.setattr(type(it.api.extensions), "installed", lambda _e, ext_id: ext_id != "deezer")
    monkeypatch.setattr(type(it.api.extensions), "fetch", lambda _e, ext_id: fetched.append(ext_id) or True)
    it.config.update({"web_deezer": True, "web_youtube": True})
    try:
        it._moved_out()
        assert len(notices) == 1 and "Deezer" in notices[0][0][1] and "YouTube" not in notices[0][0][1] and it.config.get("web_youtube") is None
        notices[0][1]["action"][1]()
        assert fetched == ["deezer"]
    finally:
        it.config.update({"web_deezer": None, "web_youtube": None})


def test_the_part_for_protected_music_is_looked_for_and_the_newest_is_taken(tmp_path, monkeypatch):
    from playrax_ext_music import web
    for version in ("4.10.99.0", "4.10.3112.0", "4.9.5000.1"):
        (tmp_path / version).mkdir()
        (tmp_path / version / "libwidevinecdm.so").write_text("")
    monkeypatch.setattr(web, "WIDEVINE", (str(tmp_path / "*" / "libwidevinecdm.so"),))
    monkeypatch.setenv("QTWEBENGINE_CHROMIUM_FLAGS", "--mute-audio")
    web.prepare()
    import os
    assert os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] == f"--mute-audio --widevine-path={tmp_path}/4.10.3112.0/libwidevinecdm.so"
    web.prepare()
    assert os.environ["QTWEBENGINE_CHROMIUM_FLAGS"].count("--widevine-path") == 1
    monkeypatch.setattr(web, "WIDEVINE", ())
    assert web.widevine() == ""


# ── Spotify ──────────────────────────────────────────────────────────────────
@pytest.fixture
def spotify(qapp, hub, manager):
    """The way through its program."""
    manager.require("spotify")
    ext = hub.source("spotify").ext
    ext.go_through("program")
    assert ext.bridge.port, "it listens"
    yield ext
    ext.bridge._lost()


@pytest.fixture
def player(hub, manager, monkeypatch):
    """The way through its web player, with a page that only says what a test has it say."""
    manager.require("spotify")
    ext = hub.source("spotify").ext
    ext.go_through("web")
    source, heard = hub.source("spotify"), []
    page = SimpleNamespace(runJavaScript=lambda words, _world: heard.append(json.loads(words.partition(".hear(")[2][:-1])), deleteLater=lambda: None)
    monkeypatch.setattr(source, "_open", lambda: setattr(source, "page", source.page or page))
    yield SimpleNamespace(ext=ext, source=source, heard=heard, say=source._said)
    source.shut()
    source._is(None)


def test_spotify_plays_in_playrax_itself_and_needs_no_program(qapp, hub, player, music):
    source, heard, say = player.source, player.heard, player.say
    assert isinstance(source, music.Web) and not source.ready and source.ways()[0][0] == "Set up…" and "Premium" in source.about, "there is nothing to be had without an account"
    source._there.set()
    say({"who": "Me"})
    say({"plan": "premium"})
    assert source.ready and source.state == ("Signed in as Me", True) and "without the Spotify program" in source.about
    say({"plan": "free"})
    assert "adverts" in source.about
    found = hub.look(source, "library")
    assert until(qapp, lambda: heard) and heard[-1]["ask"] == "library"
    say({"id": heard[-1]["id"], "found": {"liked": 3, "things": [{"id": "spotify:playlist:1", "kind": "playlist", "title": "Mine"}, {"id": "spotify:album:1", "kind": "album", "title": "An album"}]}})
    assert until(qapp, lambda: not found.busy) and [[t.title for t in s.things] for s in found.shelves] == [["Songs you like", "Mine"], ["An album"]]
    song = music.Thing("spotify:track:1", "track", "One", source="spotify", data={"uid": "u1"})
    hub.play([song], 0, found.shelves[0].things[1])
    assert heard[-1]["tell"] == "play" and heard[-1]["with"] == {"uri": "spotify:track:1", "of": "spotify:playlist:1", "uid": "u1"} and hub.now.loading
    say({"now": {"track": {"id": "spotify:track:1", "kind": "track", "title": "One"}, "playing": True, "at": 1, "length": 200, "liked": True}})
    assert hub.now.playing and not hub.now.loading and source.liked(song) and source.can_like(song)
    source.like(song, False)
    assert heard[-1]["with"] == {"uri": "spotify:track:1", "on": False}


def test_every_kind_of_spotify_is_found(tmp_path, monkeypatch, spotify):
    """A snap was not seen at all, or taken for a program whose files can be changed."""
    from playrax_ext_spotify import setup
    home, snaps = tmp_path / "home", tmp_path / "snap"
    bins = tmp_path / "bin"
    bins.mkdir()
    monkeypatch.setattr(setup.Path, "home", classmethod(lambda _c: home))
    monkeypatch.setattr(setup, "SNAPS", (snaps,))
    monkeypatch.setattr(setup, "_flatpak_folder", lambda: None)
    monkeypatch.setattr(setup.shutil, "which", lambda name: str(bins / name) if (bins / name).exists() else str(snaps / "bin" / name) if (snaps / "bin" / name).exists() else None)
    assert setup.every_spotify() == [] and spotify.setup.needs()[0].how == "missing"
    (snaps / "spotify/current").mkdir(parents=True)
    (snaps / "bin").mkdir()
    (snaps / "bin/spotify").write_text("")
    only = setup.find_spotify()
    assert only.kind == "snap" and only.fixed and only.cmd == (str(snaps / "bin/spotify"),)
    assert [n.how for n in spotify.setup.needs()][0] == "missing" and "Snap" in spotify.setup.needs()[0].words
    flat = tmp_path / "flat"
    (flat / "Apps").mkdir(parents=True)
    monkeypatch.setattr(setup, "_flatpak_folder", lambda: flat)
    (bins / "flatpak").write_text("")
    assert [p.kind for p in setup.every_spotify()] == ["flatpak", "snap"], "the one that can be changed is the one that is taken"
    assert setup.find_spotify().folder == flat
    (bins / "spotify-launcher").write_text("")
    assert setup.find_spotify().kind == "launcher"


def test_what_the_program_needs_is_said_with_what_is_there(tmp_path, monkeypatch, spotify):
    from playrax_ext_spotify import setup
    folder = tmp_path / "spotify"
    (folder / "Apps").mkdir(parents=True)
    monkeypatch.setattr(setup, "every_spotify", lambda: [setup.Program(("spotify",), folder, "flatpak")])
    it = spotify.setup
    monkeypatch.setattr(type(it), "folder", lambda _s: folder)
    monkeypatch.setattr(type(it), "prefs", staticmethod(lambda: None))
    monkeypatch.setattr(type(it), "spicetify", lambda _s: "")
    monkeypatch.setattr(type(it), "loaded", lambda _s: False)
    assert [n.how for n in it.needs()] == ["there", "missing", "comes", "comes"] and "Flatpak" in it.needs()[0].words
    monkeypatch.setattr(type(it), "prefs", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(type(it), "spicetify", lambda _s: "/usr/bin/spicetify")
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "config-xpui.ini").write_text("[Setting]\ncurrent_theme = Dribbblish\n[AdditionalOptions]\nextensions = shuffle+.js|playrax.js|lyrics.js\n")
    monkeypatch.setattr(type(it), "config_folder", staticmethod(lambda: conf))
    assert it.extras() == (["shuffle+", "lyrics"], "Dribbblish"), "its own is not somebody's"
    said = it.needs()
    assert [n.how for n in said] == ["there", "there", "there", "comes"] and "shuffle+" in said[2].words and "Dribbblish" in said[2].words
    (folder / "Apps").chmod(0o555)
    try:
        assert any("sudo chmod" in n.words and n.how == "missing" for n in it.needs())
    finally:
        (folder / "Apps").chmod(0o755)


def test_both_ways_know_the_same_things_of_spotify(player, spotify):
    """The same script is in both, so that what is mended in one is mended in the other."""
    core = (pathlib.Path(__import__("playrax_ext_spotify").__file__).parent / "core.js").read_text()
    assert core in spotify.setup.script() and "/*CORE*/" not in spotify.setup.script()
    from playrax_ext_spotify import SpotifyWeb
    words = SpotifyWeb.words(player.source)
    assert core in words and "/*CORE*/" not in words


#: Spotify as far as it has a library, each way of asking for it switched on by itself.
LIBRARY = """
globalThis.DOMParser = class { parseFromString(w) { return { body: { textContent: w } }; } };
const how = HOW, mine = [
  { type: "playlist", uri: "spotify:playlist:1", name: "Evenings", images: [{ url: "https://i/1" }], owner: { name: "Ann" } },
  { type: "folder", uri: "spotify:user:ann:folder:9", name: "Older" },
  { type: "collection", uri: "spotify:collection:tracks", name: "Liked" },
  { type: "album", uri: "spotify:album:1", name: "Harbour", artists: [{ name: "Lights" }], images: [{ url: "https://i/2" }] },
  ...Array.from({ length: 60 }, (_, n) => ({ type: "artist", uri: "spotify:artist:" + n, name: "Artist " + n })),
];
let asked = 0;
const P = {
  LibraryAPI: {
    getTracks: async () => ({ unfilteredTotalLength: 7 }),
    getContents: async ({ limit, offset, folderUri, filters }) => {
      asked++;
      if (how.broken) throw new Error("order only available");
      if (folderUri) return { items: offset ? [] : [{ type: "playlist", uri: "spotify:playlist:2", name: "From 2019" }] };
      if (how.late && asked < how.late || how.rootlist || how.graph || how.filters && !filters) return { items: [] };
      const some = filters ? mine.filter((i) => i.type === filters[0]) : mine;
      return { items: some.slice(offset, offset + limit) };
    },
    getContentsPrimaryFilterId: (what) => (how.filters ? what : null),
  },
  RootlistAPI: { getContents: async () => ({ items: how.rootlist ? [{ type: "folder", uri: "x", items: [{ type: "playlist", uri: "spotify:playlist:2", name: "From 2019" }] }, mine[0]] : [] }) },
};
const ask = async (name) => {
  if (!how.graph) throw new Error("Spotify has no " + name + " any more");
  return { me: { libraryV3: { items: [{ item: { _uri: "spotify:playlist:1", data: { uri: "spotify:playlist:1", name: "Evenings" } } }] } } };
};
spotify(P, ask, () => 0, "").asked.library().then((l) => console.log(JSON.stringify({ liked: l.liked, things: l.things.map((t) => t.title), from: l.from })));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize("how, first, many, way", [
    ({}, ["Evenings", "From 2019", "Harbour"], 63, "contents"), ({"late": 4}, ["Evenings", "From 2019", "Harbour"], 63, "contents"), ({"rootlist": 1}, ["From 2019", "Evenings"], 2, "rootlist"),
    ({"filters": 1}, ["Evenings", "Harbour"], 62, "filters"), ({"broken": 1, "rootlist": 1}, ["From 2019", "Evenings"], 2, "rootlist"), ({"graph": 1}, ["Evenings"], 1, "graph")])
def test_the_library_is_found_whichever_way_spotify_has_it(tmp_path, spotify, how, first, many, way):
    """Only what somebody liked was there, and none of their playlists and albums."""
    core = (pathlib.Path(__import__("playrax_ext_spotify").__file__).parent / "core.js").read_text().replace("PAUSE = 1500", "PAUSE = 5")
    (tmp_path / "x.js").write_text(core + LIBRARY.replace("HOW", json.dumps(how), 1))
    found = json.loads(subprocess.run(["node", str(tmp_path / "x.js")], capture_output=True, text=True, timeout=20, check=True).stdout)
    assert found["liked"] == 7 and found["things"][:len(first)] == first and len(found["things"]) == many and way in found["from"]


def test_one_saved_album_is_seen_without_looking_for_it(qapp, hub, spotify, music, monkeypatch):
    """It came from Spotify and was behind a button of the library, while the songs somebody liked were on every page."""
    from playrax_ext_music.console import Console
    ext, source = music._running, hub.source("spotify")
    monkeypatch.setattr(type(source), "ready", property(lambda _s: True))
    monkeypatch.setattr(source, "_ask", lambda what, **_k: {"liked": 7, "things": [{"id": "spotify:album:1", "kind": "album", "title": "U", "by": "underscores"}]} if what == "library" else [])
    page, sofa = ext._page(None), Console(ext)
    try:
        page.only = sofa.only = "spotify"
        for place in ("listen", "library"):
            page.to(place)
            assert until(qapp, lambda: any(t.title == "U" for _key, (_sign, widget) in page._made.items() for t in getattr(widget, "things", []) or [])), place
            words = {r.words for r in getattr(sofa, place)()}
            assert {"U", "Songs you like"} <= words, (place, words)
        page.part = sofa.part = "albums"
        assert "Songs you like" not in {r.words for r in sofa.library()}, "one part by itself can still be had"
    finally:
        page.deleteLater()


def test_an_empty_library_is_asked_for_again_and_not_for_ever(qapp, hub, spotify, monkeypatch):
    source, said = hub.source("spotify"), []
    monkeypatch.setattr(type(source), "EMPTY", (0.02, 0.02))
    monkeypatch.setattr(type(source), "ready", property(lambda _s: True))
    monkeypatch.setattr(source, "_empty", 0)
    monkeypatch.setattr(source, "_ask", lambda *_a, **_k: {"liked": 7, "things": []})
    source.stocked.connect(lambda: said.append(source.library()) if len(said) < 9 else None)
    assert [t.title for s in source.library() for t in s.things] == ["Songs you like"]
    assert not until(qapp, lambda: len(said) > 2, 0.5) and len(said) == 2


def test_somebody_with_the_program_connected_keeps_it_until_they_choose(hub, manager, monkeypatch):
    manager.require("spotify")
    ext = hub.source("spotify").ext
    ext.config.set("through", None)
    assert ext.through == "web"
    monkeypatch.setattr(type(ext.setup), "was_put", property(lambda _s: True))
    assert ext.through == "program"
    said = []
    monkeypatch.setattr(type(ext.api.ui), "notice", lambda _ui, *words, **_more: said.append(words))
    ext._began()
    assert said and said[0][0] == "ways"
    ext.config.set("through", "web")
    ext._began()
    assert ext.through == "web" and len(said) == 1


def test_spotify_starts_with_playrax(qapp, hub, spotify, monkeypatch):
    """It used to ask whether Spotify was connected before anybody had looked, and so it never started."""
    home, began, runs = __import__(type(spotify).__module__, fromlist=["x"]), [], {}
    monkeypatch.setattr(home, "running", lambda: runs)
    monkeypatch.setattr(home, "launching", lambda: False)
    monkeypatch.setattr(type(spotify.source), "start", lambda _self: began.append(True))
    monkeypatch.setattr(spotify.setup, "loaded", lambda: True)
    spotify.put = False
    spotify.config.set("with_playrax", False)
    spotify._began()
    assert not until(qapp, lambda: began, 0.3)
    spotify.config.set("with_playrax", True)
    spotify._began()
    assert until(qapp, lambda: began == [True]) and spotify.put
    runs[4242] = "77"
    spotify._began()
    assert not until(qapp, lambda: len(began) > 1, 0.4), "one that is open already will do"
    runs.clear()                                           # the Playrax before this one was only just closing it
    spotify._start_with_playrax(1)
    assert until(qapp, lambda: len(began) == 2), "so it is looked again, and started after all"
    spotify._left_alone = True
    spotify._start_with_playrax(2)
    assert not until(qapp, lambda: len(began) > 2, 0.4), "but not after somebody has closed it"
    spotify._left_alone = False
    put = []
    monkeypatch.setattr(spotify.setup, "loaded", lambda: False)
    monkeypatch.setattr(type(spotify.setup), "was_put", property(lambda _s: True))
    monkeypatch.setattr(spotify.setup, "put_in", lambda _p: put.append(1))
    spotify._start_with_playrax(len(home.AGAIN))
    assert until(qapp, lambda: put == [1] and len(began) == 3) and spotify.put, "an update of Spotify had taken the connection out"
    spotify.config.set("with_playrax", None)


def test_leaving_the_program_closes_the_one_playrax_started(hub, spotify, monkeypatch):
    home, ended = __import__(type(spotify).__module__, fromlist=["x"]), []
    monkeypatch.setattr(home, "running", lambda: {4242: "77"})
    monkeypatch.setattr(home, "end", lambda pids, *_: ended.append(list(pids)))
    spotify.began_it = True
    spotify.go_through("web")
    assert ended == [[4242]] and not spotify.began_it and hub.source("spotify").__class__.__name__ == "SpotifyWeb"
    spotify.go_through("program")
    assert hub.source("spotify").__class__.__name__ == "Spotify" and len(ended) == 1


class Page:
    """What runs inside Spotify, as far as Playrax can tell."""

    def __init__(self, qapp, ext, *, origin="https://xpui.app.spotify.com", key=None):
        self.said, self.answers = [], {}
        self.socket = QWebSocket(origin)
        self.socket.textMessageReceived.connect(self._heard)
        request = QNetworkRequest(QUrl(f"ws://127.0.0.1:{ext.bridge.port}/{ext.setup.mine if key is None else key}"))
        self.closed = []
        self.socket.disconnected.connect(lambda: self.closed.append(1))
        self.socket.open(request)
        self.ext, self.qapp = ext, qapp

    def _heard(self, words):
        said = json.loads(words)
        self.said.append(said)
        if "key" in said:
            self.known = said["key"] == self.ext.setup.theirs
            self.send(hello=self.ext.api.version)
        elif "ask" in said:
            found = self.answers.get(said["ask"])
            self.send(id=said["id"], **({"found": found} if found is not None else {"failed": "it does not know"}))

    def send(self, **what):
        self.socket.sendTextMessage(json.dumps(what))

    def told(self):
        return [(s["tell"], s["with"]) for s in self.said if "tell" in s]


def test_the_spotify_playrax_started_goes_with_it(qapp, spotify, monkeypatch):
    """Its window is out of sight, so nobody could stop the music. That is not asked for through Music, which may be gone by then."""
    home, ended = __import__(type(spotify).__module__, fromlist=["x"]), []
    monkeypatch.setattr(home, "running", lambda: {4242: "77"})
    monkeypatch.setattr(home, "end", lambda pids, *_: ended.append(list(pids)))
    spotify.mine(True)
    spotify.note()
    assert spotify.api.storage.load("started.json") == {"pid": 4242, "since": "77"}, "for the next Playrax, when this one does not get to it"
    monkeypatch.setattr(spotify.source.hub.bus, "quit", lambda _player: pytest.fail("Music may be gone by then"))
    try:
        spotify.deactivate()
        assert ended == [[4242]] and not spotify.api.storage.load("started.json")
        spotify.activate()
        assert not spotify.began_it
        spotify.deactivate()
        assert len(ended) == 1, "one that somebody has open is left alone"
    finally:
        spotify.activate()


def test_only_the_program_itself_is_ended(tmp_path, spotify):
    """Its helpers come back when they are ended, so ending those did nothing."""
    import shutil
    import subprocess
    setup = __import__(f"{type(spotify).__module__}.setup", fromlist=["x"])
    program = tmp_path / "spotify"
    shutil.copy(shutil.which("sleep"), program)
    main = subprocess.Popen([str(program), "60"])
    helper = subprocess.Popen(["bash", "-c", f"exec -a 'spotify --type=renderer' {program} 60"])
    try:
        import time
        time.sleep(0.4)
        there = setup.running()
        assert main.pid in there and helper.pid not in there
        setup.end([main.pid], 2)
        assert main.wait(5) == -15 and helper.poll() is None
        assert main.pid not in setup.running()
    finally:
        for one in (main, helper):
            one.kill()
            one.wait()


def test_only_spotify_with_the_key_gets_in(qapp, spotify):
    for page in (Page(qapp, spotify, origin="https://evil.example"), Page(qapp, spotify, key="guess"), Page(qapp, spotify, key="")):
        assert until(qapp, lambda: page.closed or page.socket.error() and page.socket.state().value == 0)
        assert not page.said and not spotify.bridge.connected, "and hears nothing"


def test_what_is_in_spotify_and_what_it_is_told(qapp, hub, spotify, music):
    source = spotify.source
    page = Page(qapp, spotify)
    song = {"id": "spotify:track:1", "kind": "track", "title": "One", "by": "Somebody", "seconds": 100, "data": {"uid": "u1"}}
    page.answers = {"library": {"liked": 2, "things": [{"id": "spotify:playlist:p", "kind": "playlist", "title": "Mine", "by": "Me"}]}, "home": [{"title": "For you", "things": [{"id": "spotify:album:a", "kind": "album", "title": "New"}]}],
                    "open": [{"title": "", "things": [song, {**song, "id": "spotify:track:2", "title": "Two", "data": {"uid": "u2"}}]}], "liked": [True, False]}
    assert until(qapp, lambda: source.ready) and page.known
    found, own = hub.look(source), hub.look(source, "library")
    assert until(qapp, lambda: found.shelves and own.shelves)
    assert [[(s.title, [t.title for t in s.things]) for s in f.shelves] for f in (found, own)] == [[("For you", ["New"])], [("Playlists", ["Songs you like", "Mine"])]]
    assert [t.title for t in hub.library("playlists", "spotify")[0]] == ["Songs you like", "Mine"]
    mine = own.shelves[0].things[1]
    inside = hub.look(source, "open", mine)
    assert until(qapp, lambda: inside.shelves) and source.liked(inside.things[0]) and source.liked(inside.things[1]) is False
    hub.play(inside.things, 1, mine)
    assert until(qapp, lambda: page.told()) and page.told()[-1] == ("play", {"uri": "spotify:track:2", "of": "spotify:playlist:p", "uid": "u2"})
    page.send(now={"track": song, "playing": True, "at": 10, "length": 100, "volume": 0.5, "shuffle": False, "repeat": "off", "liked": True, "of": "Mine", "up": [song], "next": False, "advert": False})
    assert until(qapp, lambda: hub.now.playing)
    assert hub.current is source and hub.now.track.title == "One" and not hub.now.skips and [t.title for t in source.upcoming()] == ["One"]
    hub.toggle(), hub.like(), hub.seek(50), hub.repeat()
    assert until(qapp, lambda: len(page.told()) >= 5)
    assert page.told()[1:] == [("pause", {}), ("like", {"uri": "spotify:track:1", "on": False}), ("seek", {"to": 50}), ("repeat", {"how": "all"})] and 49 < hub.now.position < 52
    failed = hub.look(source, "search", "xyz")
    assert until(qapp, lambda: failed.trouble) and failed.trouble == "Spotify did not answer."
    page.socket.close()
    assert until(qapp, lambda: not source.ready) and hub.now.track is None


FAKE = """#!{python}
import sys, os, pathlib, configparser
conf = pathlib.Path(os.environ["SPICETIFY_CONFIG"]) / "config-xpui.ini"
c = configparser.ConfigParser(interpolation=None); c.read(conf)
a = [x for x in sys.argv[1:] if x != "-n"]
log = conf.parent / "log"; log.write_text((log.read_text() if log.exists() else "") + " ".join(sys.argv[1:]) + "\\n")
apps = pathlib.Path(c["Setting"]["spotify_path"]) / "Apps"
if a[0] == "config" and len(a) == 3:
    section = "Setting" if c.has_option("Setting", a[1]) else "AdditionalOptions"
    some = [e for e in c[section].get(a[1], "").split("|") if e]
    if a[1] == "extensions":
        c[section][a[1]] = "|".join([e for e in some if e != a[2][:-1]] if a[2].endswith("-") else [*some, a[2]])
    else:
        c[section][a[1]] = a[2]
    c.write(conf.open("w"))
if "apply" in a:
    if (apps / "xpui.spa").exists():
        if "backup" not in a: print("error You haven't backed up"); sys.exit(1)
        (apps / "xpui.spa").unlink()
    (apps / "xpui/extensions").mkdir(parents=True, exist_ok=True)
    some = [e for e in c["AdditionalOptions"]["extensions"].split("|") if e]
    for e in some: (apps / "xpui/extensions" / e).write_text((conf.parent / "Extensions" / e).read_text())
    (apps / "xpui/index.html").write_text(" ".join(f"<script src='extensions/{{e}}'>" for e in some))
"""


def test_the_add_on_goes_in_and_out_and_comes_back_after_an_update(spotify, tmp_path, monkeypatch):
    from playrax.api.run import Progress, StepError
    setup, conf, files = spotify.setup, tmp_path / "conf", tmp_path / "spotify"
    (conf / "Extensions").mkdir(parents=True), (files / "Apps").mkdir(parents=True)
    (conf / "Extensions/mine.js").write_text("// somebody's own")
    (conf / "config-xpui.ini").write_text(f"[Setting]\nspotify_path = {files}\nprefs_path = /x\n[AdditionalOptions]\nextensions = mine.js\n")
    (files / "Apps/xpui.spa").write_text("as it comes")
    tool = tmp_path / "spicetify"
    tool.write_text(FAKE.format(python=sys.executable))
    tool.chmod(0o755)
    monkeypatch.setenv("SPICETIFY_CONFIG", str(conf))
    monkeypatch.setattr(setup, "spicetify", lambda: str(tool))
    assert not setup.loaded()
    setup.put_in(Progress())
    assert setup.loaded() and setup.was_put
    put = (files / "Apps/xpui/extensions/playrax.js").read_text()
    assert setup.mine in put and setup.theirs in put and "/*" not in put.split("\n", 6)[4] and "38917, 38918, 38919" in put
    assert (conf / "Extensions/playrax.js").stat().st_mode & 0o077 == 0
    # An update of Spotify puts its files back.
    (files / "Apps/xpui.spa").write_text("newer")
    (files / "Apps/xpui/index.html").unlink()
    assert not setup.loaded()
    setup.put_in(Progress())
    assert setup.loaded() and (conf / "config-xpui.ini").read_text().count("playrax.js") == 1
    setup.take_out(Progress())
    assert not setup.loaded() and not setup.was_put and "mine.js" in (files / "Apps/xpui/index.html").read_text() and not (conf / "Extensions/playrax.js").exists()
    (files / "Apps").chmod(0o555)
    try:
        if os.getuid():
            with pytest.raises(StepError, match="sudo chmod"):
                setup.put_in(Progress())
    finally:
        (files / "Apps").chmod(0o755)


# ── somebody's own server ────────────────────────────────────────────────────
@pytest.fixture
def serve():
    servers = []

    def start(answer):
        asked = []

        class Handler(BaseHTTPRequestHandler):
            def _do(self):
                url = urlparse(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                asked.append((self.command, url.path, dict(parse_qsl(url.query)), json.loads(body) if body else None, dict(self.headers)))
                status, kind, data = answer(*asked[-1])
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_DELETE = _do

            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"127.0.0.1:{server.server_port}", asked
    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def said(what, status=200):
    return status, "application/json", json.dumps(what).encode()


def sign_in(qapp, source, *with_):
    came = []
    source.enter(*with_, came.append)
    assert until(qapp, lambda: came)
    return came[0]


def test_navidrome(qapp, hub, manager, serve, tmp_path):
    manager.require("navidrome")
    source = hub.source("navidrome")
    song = {"id": "s1", "title": "Song", "artist": "By", "album": "Al", "coverArt": "c1", "duration": 200, "starred": "2024-01-01"}
    parts = {"ping": {"type": "navidrome"}, "getStarred2": {"starred2": {"song": [song]}}, "getPlaylists": {"playlists": {"playlist": [{"id": "p1", "name": "List", "songCount": 1}]}},
             "getAlbumList2": {"albumList2": {"album": [{"id": "a1", "name": "Al", "artist": "By", "year": 2001}]}}, "getArtists": {"artists": {"index": [{"name": "B", "artist": [{"id": "r1", "name": "By", "albumCount": 2}]}]}},
             "getAlbum": {"album": {"song": [song]}}, "search3": {"searchResult3": {"song": [song]}}, "getPlaylist": {"playlist": {"entry": [song]}}, "scrobble": {}, "star": {}, "unstar": {}}

    def answer(_method, path, query, _body, _head):
        what = path.removeprefix("/rest/").removesuffix(".view")
        if query["t"] != hashlib.md5(("right" + query["s"]).encode()).hexdigest():
            return said({"subsonic-response": {"status": "failed", "error": {"code": 40, "message": "no"}}})
        if what == "getCoverArt":
            return 200, "image/png", PNG
        if what not in parts:
            return said({"subsonic-response": {"status": "failed", "error": {"code": 0, "message": "no such thing"}}})
        return said({"subsonic-response": {"status": "ok", **parts[what]}})
    address, asked = serve(answer)
    assert not source.ready and source.ways()
    assert sign_in(qapp, source, address, "me", "wrong") == "The user name or the password is not right."
    assert sign_in(qapp, source, address, "me", "right") == "" and source.ready
    kept = source.own.storage.path("account.json")
    assert kept.stat().st_mode & 0o077 == 0 and "right" not in kept.read_text()
    assert all(q["f"] == "json" and q["c"] == "Playrax" and "p" not in q for _m, _p, q, _b, _h in asked)
    home = {s.title: [t.title for t in s.things] for s in source.home()}
    assert home["Playlists"] == ["Songs you like", "List"] and home["New"] == ["Al"] and home["Artists"] == ["By"]
    album = next(t for s in source.home() for t in s.things if t.kind == "album")
    song_ = source.open(album)[0].things[0]
    assert (song_.title, song_.by, song_.seconds, song_.cover) == ("Song", "By", 200.0, "own:navidrome:c1") and source.liked(song_) and source.cover("c1") == PNG
    assert source.address(song_).startswith(f"http://{address}/rest/stream.view?") and "id=s1" in source.address(song_)
    source.heard(song_, 0.0, ended=False), source.heard(song_, 20, ended=False), source.heard(song_, 110, ended=False)
    source.like(song_, False)
    assert until(qapp, lambda: any(a[1].endswith("unstar.view") for a in asked)) and until(qapp, lambda: sum(a[1].endswith("scrobble.view") for a in asked) == 2)
    assert sorted(a[2]["submission"] for a in asked if a[1].endswith("scrobble.view")) == ["false", "true"]
    source.leave()
    assert not source.ready and "token" not in kept.read_text()


def test_jellyfin(qapp, hub, manager, serve, music):
    manager.require("jellyfin")
    source = hub.source("jellyfin")
    song = {"Id": "s1", "Type": "Audio", "Name": "Song", "Artists": ["By"], "Album": "Al", "AlbumId": "a1", "AlbumPrimaryImageTag": "t", "RunTimeTicks": 2_000_000_000, "UserData": {"IsFavorite": False}}
    album = {"Id": "a1", "Type": "MusicAlbum", "Name": "Al", "AlbumArtist": "By", "ImageTags": {"Primary": "t"}, "ProductionYear": 2001}
    user, code = {"User": {"Name": "me", "Id": "u1"}, "AccessToken": "TOKEN"}, {"n": 0}

    def answer(method, path, query, body, head):
        key = head.get("Authorization", "")
        assert key.startswith('MediaBrowser Client="Playrax"') and 'DeviceId="' in key
        if path == "/Users/AuthenticateByName":
            return said(user) if body == {"Username": "me", "Pw": "right"} else said({}, 401)
        if path == "/QuickConnect/Initiate":
            return said({"Code": "123456", "Secret": "S"})
        if path == "/QuickConnect/Connect":
            code["n"] += 1
            return said({"Authenticated": query["secret"] == "S" and code["n"] > 1})
        if path == "/Users/AuthenticateWithQuickConnect":
            return said(user) if body == {"Secret": "S"} else said({}, 401)
        if 'Token="TOKEN"' not in key:
            return said({}, 401)
        if path in ("/Items", "/Artists/AlbumArtists", "/Playlists/p1/Items"):
            assert query["userId"] == "u1"
            kind = query.get("includeItemTypes", "")
            some = {"Audio": [song], "MusicAlbum": [album], "Playlist": [{"Id": "p1", "Type": "Playlist", "Name": "List", "MediaType": "Audio"}, {"Id": "v", "Type": "Playlist", "Name": "Films", "MediaType": "Video"}]}.get(kind, [])
            return said({"Items": [] if query.get("filters") else some})
        return 204, "text/plain", b""
    address, asked = serve(answer)
    assert "password" in sign_in(qapp, source, address, "me", "wrong")
    assert sign_in(qapp, source, address, "me", "right") == ""
    kept = source.own.storage.path("account.json")
    assert "right" not in kept.read_text() and kept.stat().st_mode & 0o077 == 0
    home = {s.title: [t.title for t in s.things] for s in source.home()}
    assert home["Playlists"] == ["List"] and home["New"] == ["Al"]
    song_ = source.open(music.Thing("a1", "album", "Al"))[0].things[0]
    assert (song_.title, song_.by, song_.seconds, song_.cover) == ("Song", "By", 200.0, "own:jellyfin:a1")
    assert "/Audio/s1/stream?static=true&ApiKey=TOKEN" in source.address(song_)
    source.like(song_, True), source.heard(song_, 0.0, ended=False), source.heard(song_, 200.0, ended=True)
    assert until(qapp, lambda: {("POST", "/UserFavoriteItems/s1"), ("POST", "/Sessions/Playing"), ("POST", "/Sessions/Playing/Stopped")} <= {a[:2] for a in asked})
    source.leave()
    assert until(qapp, lambda: any(a[1] == "/Sessions/Logout" for a in asked)) and not source.ready
    where, shown, secret = source.code(address)
    assert shown == "123456" and source.wait_for_code(where, secret, lambda: True)["token"] == "TOKEN"


def test_a_password_only_goes_out_encrypted(music):
    assert music.addresses("music.example.com") == ["https://music.example.com"]
    assert music.addresses("192.168.1.4:4533/")[0] == "http://192.168.1.4:4533" and music.addresses("nas.local")[0] == "http://nas.local"
    assert music.addresses("http://music.example.com") == ["http://music.example.com"] and not music.addresses("  ")


def test_a_server_that_is_not_there_is_not_written_down_with_its_key(hub, manager, caplog):
    manager.require("navidrome")
    source = hub.source("navidrome")
    source.account = {"address": "http://127.0.0.1:9", "user": "me", "salt": "SALT", "token": "SECRET"}
    try:
        with pytest.raises(Exception) as failed:
            source.home()
        assert "SECRET" not in str(failed.value) + caplog.text and "Navidrome" in str(failed.value)
    finally:
        source.account = {}


# ── in the window ────────────────────────────────────────────────────────────
def test_the_page_and_the_bar_are_painted_in_every_state(qapp, hub, shelf, music):
    ext = music._running
    page, bar = ext._page(None), ext._bar(None)
    page.resize(1100, 700), bar.resize(1100, 74)
    page.to("library")
    page.grab(), bar.grab()
    assert until(qapp, lambda: hub.library("albums")[0]) and not bar.isVisibleTo(bar.parentWidget())
    page.part = "albums"
    page.refresh()
    kept = page._made["library albums"][1]
    page.refresh()
    assert page._made["library albums"][1] is kept, "what says the same is not made anew"
    page.grab()
    album = next(t for t in hub.library("albums")[0] if t.title == "Album One")
    page.open(album, [album])
    assert until(qapp, lambda: hub.look(shelf, "open", album).shelves)
    page.refresh()
    page.refresh()
    assert "3 songs" in page._made["head of it"][1].note.fullText() and page.back.isVisibleTo(page)
    page.grab()
    hub.play(hub.look(shelf, "open", album).things, 0, album)
    page.show_now()
    page.grab(), bar.grab()
    assert bar.title.fullText() == "First" and page.back.isVisibleTo(page)
    page.search.setText("second")
    page._look_for()
    assert until(qapp, lambda: hub.look(shelf, "search", "second").shelves)
    page.refresh()
    assert page._made["found list"][1].things[0].title == "Second"
    page.grab()
    page.go_back(), page.go_back()
    assert page.here.what == "open"
    page.to("listen")
    page.refresh()
    assert not page.trail and page._made["recent"][1].things[0].title == "Album One"
    page.to("services")
    assert {"service local", "service youtube", "service radio"} <= set(page._made)
    for wide in (420, 800, 1600):
        for what in ("services", "listen", "library", "now"):
            page.to(what)
            bar.resize(wide, 74), page.resize(wide, 500)
            page.grab(), bar.grab()
    page.deleteLater(), bar.deleteLater()


def test_a_shelf_goes_on_to_the_side(qapp, hub, music):
    from playrax_ext_music.widgets import Row, Songs
    ext = music._running
    things = [music.Thing(str(n), "album", f"Album {n}", source="local") for n in range(30)]
    row = Row(things, ext.pictures, hub)
    row.resize(900, row.height())
    row.fit()
    assert row._arrow(-1) is None and row._arrow(1) is not None
    row.go(1)
    for _ in range(200):
        row.pass_time(0.02)
    assert row.shift == row._to > row.width() * 0.5 and abs(row.box(row.found(row.box(5).center())).left() - row.box(5).left()) < 1
    for _ in range(20):
        row.go(1)
    assert row._to == row.most and row._arrow(1) is None
    row.put(things[:3])
    assert row.shift == 0 and row.most == 0
    chosen, songs = [], Songs([music.Thing("a", "track", "A", source="local")], ext.pictures, hub)
    songs.asked.connect(lambda t, _pos: chosen.append(t.title))
    songs.resize(700, songs.height())
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    where = songs.more_at(0)
    songs.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(where), QPointF(where), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert chosen == ["A"]
    row.deleteLater(), songs.deleteLater()


def test_the_settings(qapp, hub, music, manager):
    from playrax_ext_music.settings import General, OverSettings
    ext = music._running
    page = ext._settings(None)
    assert isinstance(page, General)
    page.how.setCurrentIndex(2)
    assert ext.config.get("in_games") == "pause"
    page.resize(700, 900)
    page.grab()
    other = ext._over_settings(None)
    assert isinstance(other, OverSettings)
    other.resize(700, 900)
    other.grab()
    other._usual()
    other._fill()
    other.deleteLater()
    ext.config.set("radio", False)
    assert hub.source("radio") is None
    ext.config.set("radio", True)
    assert hub.source("radio") is not None
    page.deleteLater()
    for name in ("navidrome", "jellyfin"):
        manager.require(name)
        page = hub.source(name).settings()
        page._enter()
        assert page.trouble.text()
        page.deleteLater()


def test_every_service_has_a_page_of_its_own_in_settings_and_the_gear_goes_there(hub, manager, music, monkeypatch):
    from playrax_ext_music.services import SERVICES
    ext, opened = music._running, []
    pages = {f"ext:{e.owner}:{e.value.id}": e.value for e in manager.registry.get("settings_pages")}
    monkeypatch.setattr(type(ext.api.ui), "open_settings", lambda _ui, page=None: opened.append(page))
    page = ext._settings(None)
    ext.open_settings("over")
    assert opened == ["ext:music:over"] and opened[0] in pages, "what is shown over a game has a page of its own"
    page.deleteLater()
    for service in SERVICES:
        manager.require(service.ext_id)
        ext.open_settings(service.id)
        assert opened[-1] in pages, service.id
        widget = pages[opened[-1]].factory(None)
        widget.resize(700, 500)
        widget.grab()
        widget.deleteLater()


# ── what is shown over a game ────────────────────────────────────────────────
@pytest.fixture
def over(music, hub, monkeypatch):
    """The overlay, with a layer that only writes down what it is told."""
    it, told = music._running.over, []
    monkeypatch.setattr(it, "layer", SimpleNamespace(available=True, running=True, tell=lambda **said: told.append(said) or True, close=lambda: None))
    it._last, it._song, it._since, it.trying, it._until, it._menu, it._peek_until, it._owed, it._paused = {}, "", -1e9, False, 0.0, False, 0.0, False, False
    return SimpleNamespace(it=it, told=told, set=lambda **values: it.config.update({f"over_{k}": v for k, v in values.items()}))


def test_the_overlay_is_only_there_when_it_is_wanted(hub, music, two, over):
    one, _other, play = two
    play(one)
    over.it.refresh()
    assert not over.told[-1]["show"], "it is off until somebody turns it on"
    over.set(on=True)
    over.it.refresh()
    assert over.told[-1]["show"] and over.told[-1]["anywhere"], "switched on, it is shown for a moment wherever one is"
    over.it._peek_until = 0.0
    over.it.refresh()
    assert not over.told[-1]["show"], "and there is no game"
    hub.game_started(SimpleNamespace(id="g"))
    over.it.refresh()
    said = over.told[-1]
    assert said["show"] and said["title"] and said["at"] == "top-right" and said["playing"] and said["parts"] == ["cover", "by", "bar", "times"]
    assert said["stay"], "a game waits when something over it is taken away"
    over.it._menu_is(True)
    over.it.refresh()
    assert not over.told[-1]["show"], "the menu over the game has the music in it already"
    over.it._menu_is(False)
    hub.toggle()
    over.it.refresh()
    assert over.told[-1]["show"] and not over.told[-1]["playing"]
    over.set(paused="hide")
    over.it.refresh()
    assert not over.told[-1]["show"]
    hub.game_stopped(SimpleNamespace(id="g"))
    over.set(paused="show", where="everywhere")
    over.it.refresh()
    assert over.told[-1]["show"] and not over.told[-1]["stay"]


def test_switching_the_overlay_is_seen_to_do_something(hub, music, two, over, monkeypatch):
    from playrax_ext_music import over as module
    clock = SimpleNamespace(now=900.0)
    monkeypatch.setattr(module.time, "monotonic", lambda: clock.now)
    assert over.it.status() and not over.it.on
    over.it._menu_is(True)                                       # switched on in the menu over a game: shown once that has gone
    over.set(on=True, when="songs", seconds=5)
    over.it.refresh()
    assert not over.told or not over.told[-1]["show"]
    clock.now += 30
    over.it._menu_is(False)
    over.it.refresh()
    said = over.told[-1]
    assert said["show"] and said["anywhere"] and said["title"] == module.SAMPLE["title"], "with nothing playing it shows what it will look like"
    off = over.it.status()
    clock.now += module.PEEK + 1
    over.it.refresh()
    assert not over.told[-1]["show"]
    one, _other, play = two
    play(one)
    hub.game_started(SimpleNamespace(id="g"))
    over.it.refresh()
    assert over.told[-1]["show"] and over.it.status() != off
    clock.now += 6
    hub.toggle()
    over.it.refresh()
    assert not over.told[-1]["show"]
    hub.toggle()
    over.it.refresh()
    assert over.told[-1]["show"], "pressing play shows it again"
    over.it.try_it(True)
    over.set(on=False)
    over.it.refresh()
    assert not over.told[-1]["show"] and not over.it.trying, "off is off at once"
    hub.game_stopped(SimpleNamespace(id="g"))


def test_the_overlay_paints_nothing_while_nobody_can_see_it(qapp, music, monkeypatch):
    from playrax_ext_music.overlay import NowPlaying
    layer, painted = NowPlaying(), []
    monkeypatch.setattr(layer, "isVisible", lambda: True)
    monkeypatch.setattr(layer, "update", lambda *_a: painted.append(1))
    layer.said = {"song": "a", "show": False, "playing": True, "length": 100, "at_": 1, "when": time.time() - 5}
    layer._tick()
    assert not painted
    layer.said["show"] = True
    layer._tick()
    layer._tick()
    assert len(painted) == 1, "and once for every second or pixel where they can"
    layer.deleteLater()


def test_the_overlay_can_come_for_a_new_song_only(hub, music, two, over, monkeypatch):
    from playrax_ext_music import over as module
    one, _other, play = two
    clock = SimpleNamespace(now=500.0)
    monkeypatch.setattr(module.time, "monotonic", lambda: clock.now)
    over.set(on=True, when="songs", where="everywhere", seconds=5)
    over.it._peek_until = 0.0
    play(one)
    over.it.refresh()
    assert over.told[-1]["show"] and over.told[-1]["anew"]
    clock.now += 6
    over.it.refresh()
    assert not over.told[-1]["show"]
    count = len(over.told)
    over.it.refresh()
    assert len(over.told) == count, "it is not told the same thing twice"
    over.it.try_it()
    assert over.told[-1]["show"], "somebody wants to see how it looks"


def test_the_notice_for_a_new_song_became_the_overlay(music, monkeypatch):
    from playrax_ext_music.over import Over
    ext = music._running
    ext.config.update({"say_songs": True, "over_on": None, "over_when": None})
    try:
        other = Over(ext)
        assert other.on and other.get("over_when") == "songs"
        other.close()
    finally:
        ext.config.update({"say_songs": None, "over_on": None, "over_when": None})


def test_every_look_of_the_overlay_can_be_painted(qapp, tmp_path):
    from PySide6.QtGui import QColor, QImage, QPainter

    from playrax_ext_music.overlay import LOOKS, PARTS, NowPlaying
    cover = tmp_path / "c.png"
    art = QImage(300, 300, QImage.Format.Format_RGB32)
    art.fill(QColor("#aa3355"))
    art.save(str(cover))
    song = {"song": "a", "title": "A title that is a good deal longer than there is room for in any of them", "by": "Somebody", "album": "Something", "source": "Spotify", "cover_": str(cover), "tint": "#aa3355", "playing": True, "length": 200, "at_": 50, "when": time.time(), "next": "Other"}
    for look in LOOKS:
        for at in ("top-left", "right", "bottom"):
            for parts in (list(PARTS), ["by"], []):
                for colours in ("cover", "theme", "dark", "light"):
                    layer = NowPlaying()
                    layer.said = {**song, "look": look, "at": at, "parts": parts, "colours_of": colours, "size": 100, "show": True}
                    wide, tall = layer.wanted()
                    assert 0 < wide < 700 and 0 < tall < 400
                    picture = QImage(wide + 40, tall + 40, QImage.Format.Format_ARGB32_Premultiplied)
                    picture.fill(0)
                    p = QPainter(picture)
                    p.translate(20, 20)
                    layer.paint(p)
                    p.end()
                    outside = [(x, y) for x in range(0, wide + 40, 3) for y in (2, 8, tall + 30, tall + 37) if QColor.fromRgba(picture.pixel(x, y)).alpha()]
                    assert not outside, (look, at, parts, "it paints over its own edges")
                    layer.deleteLater()


def test_a_preview_shows_a_song_where_nothing_plays(qapp, hub, music):
    from playrax_ext_music.settings import PlacePicker, Preview
    preview = Preview(music._running.over)
    preview.resize(560, 315)
    assert not preview.grab().isNull()
    preview.deleteLater()
    picker, chosen = PlacePicker("top"), []
    picker.chosen.connect(chosen.append)
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    for key in (Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Up):
        picker.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
    assert chosen == ["bottom", "bottom-left", "left"], "there is nothing in the middle, and it is passed over"


# ── whose something is ───────────────────────────────────────────────────────
def test_things_say_whose_they_are_once_there_is_more_than_one_place(hub, music, monkeypatch):
    thing = music.Thing("1", "track", "One", by="Somebody", source="local")
    monkeypatch.setattr(hub, "ready", lambda: [hub.source("local")])
    assert hub.marked(thing) is None and hub.tag(thing) == "Somebody"
    monkeypatch.setattr(hub, "ready", lambda: [hub.source("local"), hub.source("radio")])
    assert hub.marked(thing) is hub.source("local") and hub.tag(thing) == "Somebody  ·  This computer"


def test_what_a_website_had_to_offer_is_there_the_next_time_without_opening_it(qapp, hub, service, music):
    from playrax_ext_music.hub import Hub
    source, say = service.source, service.say
    say({"hello": 1})
    found = hub.look(source)
    assert until(qapp, lambda: service.heard)
    say({"id": service.heard[-1]["id"], "found": [{"title": "For you", "things": [SONG]}]})
    assert until(qapp, lambda: not found.busy)
    hub._keep_answers()
    kept = hub.api.storage.load("answers.json")
    assert kept["youtube home"]["shelves"][0]["things"][0]["title"] == "One"
    source._put_away()
    again = SimpleNamespace(_kept=kept)
    later = Hub._from_last_time(again, source, "home")
    assert [t.title for t in later.things] == ["One"] and later.asked and time.monotonic() - later.when < 60
    assert not Hub._from_last_time(again, hub.source("local"), "home").shelves, "what is quick to ask is asked"


def test_the_overlay_can_be_looked_at_for_as_long_as_somebody_likes(qapp, hub, music, over, monkeypatch):
    """It went by itself after a few seconds, pressing the button again did nothing, and it stayed when the page was left."""
    from playrax_ext_music import over as module
    from playrax_ext_music.settings import OverSettings
    clock = SimpleNamespace(now=time.monotonic())
    page = OverSettings(music._running)
    page.show()
    assert hub.current is None
    page.test.click()
    assert over.told[-1]["show"] and over.told[-1]["title"] == "Midnight Drive", "also while nothing plays"
    assert page.test.text() == "Hide it again"
    monkeypatch.setattr(module.time, "monotonic", lambda: clock.now)
    clock.now += 500
    over.set(size=140, look="card")
    over.it.refresh()
    assert over.told[-1]["show"] and over.told[-1]["size"] == 140, "however long somebody tries things out"
    page.test.click()
    assert not over.told[-1]["show"] and page.test.text() == "Show it now"
    page.test.click()
    page.hide()
    assert not over.told[-1]["show"] and not over.it.trying, "and it goes with the page"
    over.set(size=None)
    page.deleteLater()


def test_all_of_the_overlay_can_be_set_in_console_mode(hub, music, over, monkeypatch):
    from playrax_ext_music import over as module
    clock = SimpleNamespace(now=700.0)
    monkeypatch.setattr(module.time, "monotonic", lambda: clock.now)
    console = music._running.console
    assert "Over a game" in [title for title, _rows in console.page().tabs]

    def rows():
        return {row.id: row for row in console.overlay() if getattr(row, "id", "")}
    before = over.it.on
    rows()["on"].run()
    assert over.it.on is not before
    rows()["over_size"].turn(1)
    assert over.it.get("over_size") == 110
    rows()["over_at"].turn(1)
    assert over.it.get("over_at") == "left"
    rows()["part album"].run()
    assert "album" in over.it.get("over_parts")
    rows()["try"].run()
    assert over.it.trying
    clock.now += 2
    rows()
    clock.now += 2
    over.it.refresh()
    assert over.it.trying, "the page is still open"
    clock.now += 5
    over.it.refresh()
    assert not over.it.trying, "and now it is not"
    over.set(on=None, size=None, at=None, parts=None)


# ── closing it ───────────────────────────────────────────────────────────────
def test_what_plays_can_be_closed(hub, music, two):
    one, _other, play = two
    ext, bar = music._running, None
    from playrax_ext_music.bar import Bar
    holder = __import__("PySide6.QtWidgets", fromlist=["QWidget"]).QWidget()
    bar = Bar(hub, ext.pictures, lambda _what: None, holder)
    play(one)
    assert not bar.isHidden()
    bar.away.click()
    assert hub.now.track is None and not one.now.playing and bar.isHidden(), "it is stopped, and the bar is gone"
    one.changed.emit()
    assert hub.now.track is None, "it has its song still, and that brings nothing back"
    assert "close" in [c.icon for c in ext.console.controls()]
    play(one)
    assert hub.now.track is not None and not bar.isHidden() and not hub._closed
    hub.put_away()
    one.now = one.now.but(playing=True, at=0.0)
    one.changed.emit()
    assert hub.current is None and bar.isHidden() and hub._later.isActive(), "it only says that it plays"
    one.now = one.now.but(at=4.0)
    one.changed.emit()
    assert hub.current is one and not bar.isHidden(), "somebody pressed play somewhere else, and it is heard"
    holder.deleteLater()


def test_what_is_broken_stays_closed(hub, two, monkeypatch):
    """A song that cannot be played goes on trying, says that it plays each time, and may not even let itself be stopped."""
    one, other, play = two
    play(other)
    other.now = other.now.but(playing=False)
    other.changed.emit()
    play(one)
    monkeypatch.setattr(type(one), "dismiss", lambda _s: 1 / 0)
    hub.put_away()
    assert hub.now.track is None and hub.current is None, "and the other one, which is paused, does not take its place"
    other.changed.emit()
    assert hub.now.track is None
    for _ in range(3):
        for playing, loading in ((True, True), (False, False), (True, False)):
            one.now = one.now.but(playing=playing, loading=loading, at=0.0)
            one.changed.emit()
            assert hub.now.track is None
    hub.play([one.now.track])
    assert hub.current is one, "but it is there when somebody wants it"


# ── a station is joined, and never paused ────────────────────────────────────
@pytest.fixture
def station(hub, music, monkeypatch):
    from PySide6.QtCore import QUrl
    engine, radio = hub.engine, hub.source("radio")

    class Player:
        def __init__(self):
            self.at, self.url, self.did = 0, QUrl(), []
        position = lambda self: self.at                                                   # noqa: E731
        source = lambda self: self.url                                                    # noqa: E731
        mediaStatus = duration = lambda _s: 0                                             # noqa: E731
        def setSource(self, url): self.url, self.at = url, 0                              # noqa: E704, N802
        def __getattr__(self, name): return lambda *a: self.did.append((name, *a))        # noqa: E704
    players = [(Player(), None), (Player(), None)]
    monkeypatch.setattr(engine, "_players", players)
    monkeypatch.setattr(radio, "heard", lambda *a, **k: None)
    clock = [1000.0]
    module = sys.modules["playrax_ext_music.engine"]
    monkeypatch.setattr(module, "time", type("T", (), {"monotonic": staticmethod(lambda: clock[0]), "time": staticmethod(time.time)}))
    yield engine, radio, players[0][0], clock, [music.Thing(k, "station", k, source="radio", data={"url": f"http://127.0.0.1:9/{k}"}) for k in ("a", "b")]
    engine.clear()


def test_a_station_goes_on_where_it_is_by_now(hub, station):
    engine, _radio, player, _clock, two_ = station
    hub.play(two_)
    assert player.did[-1] == ("play",) and not player.url.isEmpty() and hub.now.loading
    player.at = 60_000
    hub.toggle()
    assert ("pause",) not in player.did and player.url.isEmpty(), "what was still to be heard of it is let go of"
    player.did.clear()
    hub.toggle()
    assert ("play",) in player.did and hub.now.playing and engine.at == 0
    engine.save()
    assert hub.api.storage.load("queue.json")["seconds"] == 0
    hub.api.storage.save("queue.json", {**hub.api.storage.load("queue.json"), "seconds": 187})
    again = type(engine)(hub.api, lambda _key: hub.source("radio"))
    assert again.restore() and again._start_at == 0, "nobody can go to a place in what is sent now"


def test_a_station_that_goes_quiet_is_joined_again(hub, station):
    engine, _radio, player, clock, two_ = station
    module = sys.modules["playrax_ext_music.engine"]
    hub.play(two_)
    for _ in range(40):
        clock[0] += 1
        player.at += 1000
        engine._look_after()
    assert engine._tries == 0 and engine.late < 1.5 and not hub.now.loading
    player.at = 300                                        # some stations begin their clock anew with every song
    clock[0] += 1
    engine._look_after()
    assert engine.late < 2.5 and engine._tries == 0
    for _ in range(round(module.QUIET) + 1):
        clock[0] += 1
        engine._look_after()
    assert engine._again.isActive() and engine._tries == 1 and hub.now.playing and hub.now.loading and engine.track.id == "a", "and it is not the next station"
    engine._join()
    engine._again.stop()
    player.at, clock[0] = 1000, clock[0] + 90              # the network held it up for that long
    player.did.clear()
    engine._look_after()
    assert ("play",) in player.did and engine.late < 1, "so it is joined where it is by now"
    said = []
    engine.trouble.connect(said.append)
    for _ in range(len(module.TRIES) + 1):
        engine._again.stop()
        engine._lost("no")
    assert said == ["a"] and not hub.now.playing and not engine._watch.isActive(), "and in the end it is given up"


def test_what_was_closed_is_not_back_the_next_time(hub, music):
    from playrax_ext_music.engine import Engine
    local = hub.source("local")
    engine = hub.engine
    engine.source, engine.queue, engine.order, engine.at = local, [music.Thing("a", "track", "A", source="local")], [0], 0
    engine._tell()
    engine.save()
    assert hub.api.storage.load("queue.json")
    hub.current = local
    hub.put_away()
    assert not hub.api.storage.load("queue.json") and hub.now.track is None
    again = Engine(hub.api, lambda _key: local)
    assert not again.restore()


# ── the page about what is playing ───────────────────────────────────────────
class Queue:
    def __new__(cls, music, hub, many=30):
        class It(music.Streamed):
            id = name = "queue"
        it = It(hub)
        hub.add(it)
        it.songs = [music.Thing(f"q{i}", "track", f"Song {i}", "Somebody", "Album", seconds=120, source="queue") for i in range(many)]
        hub.engine.source, hub.engine.queue, hub.engine.order, hub.engine.at = it, list(it.songs), list(range(many)), 0
        hub.current = it
        hub.engine._tell()
        return it


@pytest.mark.parametrize("size", [(1500, 900), (1000, 700), (720, 560), (480, 420)])
def test_everything_on_the_stage_has_its_place(qapp, hub, music, size):
    from playrax_ext_music.page import MusicPage
    source = Queue(music, hub)
    page = MusicPage(music._running)
    try:
        page.resize(*size)
        page.show()
        page.to("now")
        stage = page.stage
        assert page.area.currentWidget() is stage and hub.on_stage, "the bar has nothing to add to it"
        stage.arrange()
        some = [w for w in (stage.source, stage.title, stage.by, stage.play, stage.before, stage.after, stage.away, stage.line) if w.isVisible()]
        assert len(some) >= 7
        for one in some:
            assert stage.rect().adjusted(-8, 0, 8, 40).contains(one.geometry()), (one, one.geometry())
        for a in (stage.title, stage.by, stage.line, stage.play, stage.queue):
            for b in (stage.title, stage.by, stage.line, stage.play, stage.queue):
                assert a is b or not a.isVisible() or not b.isVisible() or not a.geometry().adjusted(0, 2, 0, -2).intersects(b.geometry().adjusted(0, 2, 0, -2)), (a, b)
        page.grab()
        source.drop(0)
        assert [t.id for t in source.upcoming()][:2] == ["q2", "q3"] and len(hub.engine.queue) == 29
        source.jump(0)
        assert hub.engine.track.id == "q2"
        hub.put_away()
        page.refresh()
        assert page.area.currentWidget() is page.scroll and not hub.on_stage
    finally:
        page.hide()
        page.deleteLater()
        hub.remove("queue")


# ── LISTEN.moe ───────────────────────────────────────────────────────────────
SAID = {"op": 1, "t": "TRACK_UPDATE", "d": {"song": {"id": 26401, "title": "魂の部屋", "titleRomaji": "Tamashii no Heya", "artists": [{"name": "佐々木", "nameRomaji": "Eri Sasaki", "image": "a.jpg"}], "albums": [{"name": "Colon", "nameRomaji": None, "image": "Colon image.jpg"}], "duration": 241},
                                            "startTime": "", "listeners": 98, "event": None, "lastPlayed": []}}


@pytest.fixture
def moe(hub, manager, monkeypatch):
    manager.require("listen_moe")
    module = sys.modules["playrax_ext_listen_moe"]
    monkeypatch.setattr(module.Gateway, "_open", lambda self: setattr(self, "opened", getattr(self, "opened", 0) + 1))
    monkeypatch.setattr(hub.engine, "_start", lambda at: (setattr(hub.engine, "at", at), setattr(hub.engine, "_playing", True), hub.engine._tell()))
    source = hub.source("listen_moe")
    source._looked.stop()                                  # another test has had its page open
    source._follow()
    yield source
    source.engine.clear() if source.mine else None
    source._looked.stop()
    source._follow()


def test_a_station_says_what_is_on(hub, moe, music):
    from datetime import UTC, datetime
    said = json.loads(json.dumps(SAID))
    said["d"]["startTime"] = datetime.fromtimestamp(time.time() - 60 + 241, UTC).isoformat().replace("+00:00", "Z")         # which is when it ends
    assert [t.id for t in moe.home()[0].things] == ["jpop", "kpop"] and moe.cover("jpop") and moe.cover("../manifest") is None
    hub.play([moe.stations()[0]])
    assert hub.now.track.title == "LISTEN.moe J-pop" and moe.lines["jpop"].wanted and not moe.lines["kpop"].wanted, "only the line of what plays is open"
    first = music._running.over.about()["song"]
    moe.lines["jpop"]._heard(json.dumps({"op": 0, "d": {"heartbeat": 35000}}))
    assert moe.lines["jpop"]._beat.isActive()
    moe.lines["jpop"]._heard(json.dumps(said))
    now = hub.now
    assert (now.track.title, now.track.by, now.track.album) == ("魂の部屋", "Eri Sasaki", "Colon") and now.track.cover == "https://cdn.listen.moe/covers/Colon%20image.jpg"
    assert now.length == 241 and 58 < now.position < 63 and not now.seeks and now.shuffle is None
    for _ in range(3):                                     # the player says something: the song does not begin anew
        hub.engine._tell()
    assert 58 < hub.now.position < 63
    assert music._running.over.about()["song"] != first, "it is another song, and what is shown over a game knows"
    moe.write_so(True)
    assert hub.now.track.title == "Tamashii no Heya"
    moe.write_so(False)
    hub.next()
    assert hub.engine.track.id == "kpop" and moe.lines["kpop"].wanted and not moe.lines["jpop"].wanted
    assert moe.address(hub.engine.track) == "https://listen.moe/kpop/fallback"
    hub.put_away()
    assert not any(line.wanted for line in moe.lines.values()), "and nobody listens any more"


def test_the_song_that_is_shown_is_the_one_that_is_heard(hub, moe, monkeypatch):
    from datetime import UTC, datetime
    def say(title, began, lasts=200):
        said = json.loads(json.dumps(SAID))
        said["d"]["song"] |= {"title": title, "id": len(title), "duration": lasts}
        said["d"]["startTime"] = datetime.fromtimestamp(began + lasts, UTC).isoformat().replace("+00:00", "Z")
        moe.lines["jpop"]._heard(json.dumps(said))
    late = [0.0]
    monkeypatch.setattr(type(hub.engine), "late", property(lambda _s: late[0]))
    hub.play([moe.stations()[0]])
    now = time.time()
    say("Before", now - 200)
    late[0] = 8.0
    say("After it", now - 1)
    assert hub.now.track.title == "Before" and 190 < hub.now.position < 194 and moe._later.isActive(), "the next one is announced before it is heard"
    late[0] = 0.5
    moe._other_song("")
    assert hub.now.track.title == "After it" and hub.now.position < 2


def test_a_dead_line_is_noticed(moe, monkeypatch):
    line = moe.lines["jpop"]
    hung = []
    monkeypatch.setattr(line, "_socket", type("S", (), {"abort": lambda _s: hung.append(1), "sendTextMessage": lambda _s, w: None, "close": lambda _s: None})())
    line.want(True)
    line._heard(json.dumps({"op": 0, "d": {"heartbeat": 35000}}))
    line._heard('{"op": 10}')
    line._pulse()
    assert not hung
    line._heard_at -= 100
    line._pulse()
    assert hung == [1]
    said = json.loads(json.dumps(SAID))
    line._heard(json.dumps(said))
    assert line._due.isActive(), "and a song that is over with none after it has it ask again"
    line.want(False)
    assert not line._due.isActive()


def test_a_cover_from_elsewhere(moe, monkeypatch):
    module = sys.modules["playrax_ext_listen_moe"]
    some = [{"trackName": "Another", "artistName": "Koeda", "artworkUrl100": "https://x/no/100x100bb.jpg"}, {"trackName": "Happy☆Day (TV Size)", "artistName": "KOEDA feat. X", "artworkUrl100": "https://x/yes/100x100bb.jpg"}]
    monkeypatch.setattr(module.requests, "get", lambda *a, **k: type("A", (), {"raise_for_status": lambda _s: None, "json": lambda _s: {"results": some}})())
    assert module.look_up("Happy ☆ Day", "", ["Koeda"])[0] == "https://x/yes/600x600bb.jpg"
    assert not any(module.look_up("Happy ☆ Day", "", ["Somebody"])) and not any(module.look_up("Other", "", ["Koeda"]))


def test_a_line_that_was_cut_is_picked_up_again(moe):
    line = moe.lines["jpop"]
    line.want(True)
    line._cut()
    assert line._again.isActive() and line._again.interval() == 3000
    line._cut()
    assert line._again.interval() == 8000
    for words in ("no", "[]", '{"op": 1, "t": "TRACK_UPDATE", "d": {}}', '{"op": 0}'):
        line._heard(words)
    line.want(False)
    assert not line._again.isActive()


def test_when_a_song_on_the_station_has_begun(moe):
    """What they call the time it starts is when it ends. Should they put that right one day, it is still right here."""
    from datetime import UTC, datetime
    began = sys.modules["playrax_ext_listen_moe"].began_at
    said = lambda at: datetime.fromtimestamp(at, UTC).isoformat().replace("+00:00", "Z")          # noqa: E731
    now = 1_800_000_000.0
    for gone in (0, 1, 100, 199, 200, 230):
        assert abs(now - began(said(now - gone + 200), 200, now) - gone) < 0.01, "as it is"
    assert abs(now - began(said(now - 120), 200, now) - 120) < 0.01, "as it would be if the name were true"
    assert began("nonsense", 200, now) == now and began(said(now + 900), 200, now) == now


def test_the_clock_of_a_station_does_not_go_back(hub, music, monkeypatch):
    """Some stations begin anew with every song, and with them the clock of the player."""
    radio, place = hub.source("radio"), [0]
    monkeypatch.setattr(hub.engine, "_start", lambda at: (setattr(hub.engine, "at", at), setattr(hub.engine, "_playing", True), setattr(hub.engine, "_new", True), hub.engine._tell(), setattr(hub.engine, "_new", False)))
    player = type("P", (), {"position": lambda _s: place[0], "mediaStatus": lambda _s: None, "source": lambda _s: type("U", (), {"isLocalFile": lambda _s: True})(), "stop": lambda _s: None, "pause": lambda _s: None, "setSource": lambda _s, _u: None})()
    monkeypatch.setattr(hub.engine, "_players", [(player, None), (player, None)])
    hub.play([music.Thing("x", "station", "One", source="radio", data={"url": "http://127.0.0.1:9/x"})])
    radio.now = radio.now.but(at=83.0)
    for at in (90_000, 0, 1_000):
        place[0] = at
        hub.engine._tell()
        assert 83 <= hub.now.position < 85
    hub.play([music.Thing("y", "station", "Two", source="radio", data={"url": "http://127.0.0.1:9/y"})])
    assert hub.now.position < 1
    hub.engine.clear()


# ── an account at LISTEN.moe ─────────────────────────────────────────────────
class Theirs:
    """What LISTEN.moe would answer. ``mfa`` has it ask for a code, ``over`` has it know nobody."""

    def __init__(self):
        self.asked, self.hearts, self.mfa, self.over, self.wrong = [], {False: [26401], True: []}, False, False, ""

    def post(self, _address, json, headers, timeout):
        what, about, token = json["query"], json["variables"], headers.get("Authorization", "")
        self.asked.append((what.split("(")[0] if "mutation" not in what else what.split("{ ")[1].split("(")[0], about, token))
        song = lambda i: {"song": {"id": i, "title": f"Song {i}", "titleRomaji": None, "duration": 100, "artists": [{"name": "A"}], "albums": []}}      # noqa: E731
        nobody = {"errors": [{"message": "Not logged in.", "extensions": {"code": "UNAUTHENTICATED"}}], "data": None}
        if "login(" in what:
            said = {"data": {"login": {"mfa": self.mfa, "token": "temp" if self.mfa else "t1"}}} if about["password"] == "right" else {"errors": [{"message": "Invalid username or password."}], "data": {"login": None}}
        elif "loginMFA" in what:
            said = {"data": {"loginMFA": {"token": "t1"}}} if (about["code"], token) == ("123456", "Bearer temp") else {"errors": [{"message": "Invalid code."}], "data": None}
        elif self.over or token != "Bearer t1":
            said = nobody if "mutation" in what else {"data": {"user": None}}
        elif "username displayName" in what:
            said = {"data": {"user": {"username": "swift", "displayName": "Swift"}}}
        elif "favorites(" in what:
            said = {"data": {"user": {"favorites": {"favorites": [song(i) for i in self.hearts[about["kpop"]]]}}}}
        elif "favoriteSong" in what:
            some = self.hearts[False]
            some.remove(about["id"]) if about["id"] in some else some.append(about["id"])
            said = {"data": {"favoriteSong": {"id": about["id"]}}}
        else:
            said = {"errors": [{"message": self.wrong}], "data": {"requestSong": None}} if self.wrong else {"data": {"requestSong": {"id": about["id"]}}}
        return type("A", (), {"json": lambda _s: said})()


@pytest.fixture
def theirs(moe, monkeypatch):
    one = Theirs()
    monkeypatch.setattr(moe.account, "_web", one)
    monkeypatch.setattr(moe.own.jobs, "run_async", at_once)
    monkeypatch.setattr(moe.api.jobs, "run_async", at_once)
    yield one
    moe.leave()


def at_once(fn, *args, on_done=None, on_error=None, **kwargs):
    try:
        found = fn(*args, **kwargs)
    except Exception as exc:                                       # noqa: BLE001
        on_error(exc) if on_error else None
    else:
        on_done(found) if on_done else None


def test_signing_in_to_the_station(moe, theirs):
    said = []
    moe.enter("swift", "wrong", lambda *a: said.append(a))
    assert said[-1][0] == "wrong" and not moe.account and not moe.can_like(moe.stations()[0])
    theirs.mfa = True
    moe.enter("swift", "right", lambda *a: said.append(a))
    assert said[-1] == ("code", "temp") and not moe.account
    moe.enter("swift", "right", lambda *a: said.append(a), waits="temp", code="000000")
    assert said[-1][0] == "wrong"
    moe.enter("swift", "right", lambda *a: said.append(a), waits="temp", code="123456")
    assert said[-1] == ("in", "") and moe.account.name == "Swift"
    file = moe.own.data_dir / "account.json"
    assert file.stat().st_mode & 0o777 == 0o600 and "right" not in file.read_text() and json.loads(file.read_text())["token"] == "t1"
    moe.leave()
    assert not moe.account and "t1" not in file.read_text()


def test_a_heart_for_what_is_on(hub, moe, theirs, music):
    said = json.loads(json.dumps(SAID))
    hub.play([moe.stations()[0]])
    moe.lines["jpop"]._heard(json.dumps(said))
    assert hub.now.liked is None, "nobody is signed in"
    moe.enter("swift", "right", lambda *_: None)
    assert hub.now.liked is True
    hub.like()
    assert theirs.hearts[False] == [] and hub.now.liked is False
    hub.like()
    assert theirs.hearts[False] == [26401] and hub.now.liked is True
    assert sum(a[0] == "favoriteSong" for a in theirs.asked) == 2
    moe.like(moe.live(moe.stations()[0]), True)
    assert sum(a[0] == "favoriteSong" for a in theirs.asked) == 2, "there is one switch for both, so it is not pressed for what is so already"


def test_a_favourite_is_asked_for(hub, moe, theirs):
    moe.enter("swift", "right", lambda *_: None)
    hearts = next(s for s in moe.library() if s.things and s.things[0].kind == "track")
    words = []
    hub.said.connect(words.append)
    hub.play([hearts.things[0]])
    assert theirs.asked[-1][:2] == ("requestSong", {"id": 26401, "kpop": False}) and "Song 26401" in words[-1]
    assert hub.engine.track.id == "jpop", "and its station is on"
    theirs.wrong = "All requests used for today."
    hub.play([hearts.things[0]])
    assert words[-1] == "All requests used for today."


def test_a_service_that_needs_somebody_again_says_so_once(hub, moe, theirs, music, monkeypatch):
    told, taken = [], []
    monkeypatch.setattr(hub.api.ui, "notify", lambda title, text="", **k: told.append((title, k["key"], k["action"][0] if k["action"] else "")))
    monkeypatch.setattr(hub.api.ui, "withdraw", taken.append)
    hub.check()
    assert not told, "nobody was signed in"
    moe.enter("swift", "right", lambda *_: None)
    hub.check()
    assert not told
    theirs.over = True
    hub.check()
    hub.check()
    assert told == [("LISTEN.moe needs you again", "lost.listen_moe", "Sign in")] or len(told) == 1 and told[0][1] == "lost.listen_moe", told
    theirs.over = False
    moe.enter("swift", "right", lambda *_: None)
    assert taken == ["lost.listen_moe"]
    hub.api.config.set("tell_lost", False)
    theirs.over = True
    hub.check()
    hub.api.config.set("tell_lost", None)
    assert len(told) == 1


# ── what was listened to ─────────────────────────────────────────────────────
@pytest.fixture
def listening(hub, music, monkeypatch):
    """Playrax's statistics with what Music says to them written down, and a clock that is moved by hand."""
    module = sys.modules["playrax_ext_music.listening"]
    one, clock, said = music._running.listening, [1000.0], []
    one.say()
    one._song = ()
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(one.stats, "count", lambda what, amount=1, **k: said.append((what, round(amount), k.get("label"), k.get("part"))))
    one._at = one._said = clock[0]

    def go(seconds):
        for _ in range(int(seconds / 5)):
            clock[0] += 5
            one.look()
    yield one, go, said
    one._song = ()
    one._timer.stop()


def test_what_is_heard_is_counted(hub, music, listening, monkeypatch):
    one, go, said = listening
    source = hub.source("radio")
    song = music.Thing("x", "station", "One", "Ann", source="radio")
    source.now = music.Now(song, True)
    hub.current = source
    one.look()
    go(20)
    source.now = music.Now(music.Thing("y", "station", "Two", source="radio"), True)
    go(5)
    assert ("listened", 25, "One – Ann", source.name) in said and ("artists", 25, "Ann", source.name) in said and not any(s[0] == "songs" for s in said), "it was only looked into"
    said.clear()
    go(65)
    source.now = music.Now(source.now.track, False)
    go(30)
    assert sum(s[1] for s in said if s[0] == "listened") == 70 and [s[2] for s in said if s[0] == "songs"] == ["Two"]
    assert not one._timer.isActive(), "nothing plays, and nobody looks"
    source.now = music.Now(source.now.track, True, advert=True)
    said.clear()
    go(60)
    one.say()
    assert not said, "an advert is no song"


def test_the_page_about_listening(music, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from playrax.core.stats.ask import Ask
    from playrax.core.stats.log import PlayLog, Played
    from playrax.core.stats.period import Period
    page = sys.modules["playrax_ext_music.listening"].page
    book, now = PlayLog(tmp_path / "s.db"), time.time() - 3 * 86400
    book.open()
    assert book.there.wait(5)
    names = {g: SimpleNamespace(id=g, name=f"Game {g}") for g in "abc"}
    book.add(Played("a", "Game a", now, now + 7200, 7200), Played("b", "Game b", now - 86400, now - 86400 + 20000, 20000))
    for i in range(12):
        for what, label in (("listened", f"Song {i % 2} – Ann"), ("artists", "Ann")):
            book.count("music", what, 300, game="a", label=label, part="Spotify" if i % 3 else "Tidal", at=now + i * 300)
        book.count("music", "songs", 1, game="a", label=f"Song {i % 2} – Ann", part="Spotify", at=now)
    book.settle()
    some = page(Ask(book, Period.of("all"), owner="music", games=names))
    figures = {f.words: f.value for f in some[0].items}
    assert figures["Listened"] == "1 h" and figures["Most used"] == "Spotify" and figures["Most heard"] == "Ann"
    games = next(b for b in some if getattr(b, "title", "") == "Games with the most music")
    assert [(o.game, o.note) for o in games.items] == [("a", "50 % of it")]
    words = " ".join(w for b in some if type(b).__name__ == "Facts" for _i, w in b.lines)
    assert "Ann is what you put on for Game a." in words and "You play Game b without any music." in words
    alone = page(Ask(book, Period.of("all"), names["a"], owner="music", games=names))
    assert any(f.words == "With music" and f.value == "50 %" for f in alone[0].items)
    assert page(Ask(book, Period.of("day"), owner="music", games=names)) == []
    book.close()


# ── what was heard ───────────────────────────────────────────────────────────
@pytest.fixture
def heard(hub, music):
    ext = music._running
    ext.history.forget()
    hub.current = hub.source("radio")

    def play(title, by="Ann", liked=False, kind="track", source="radio"):
        hub.source("radio").now = music.Now(music.Thing(title.lower(), kind, title, by, album="Best of", source=source), True, liked=liked)
        ext.history.heard()
    yield ext.history, play
    ext.history.forget()


def test_songs_are_remembered_and_found_again(hub, music, heard):
    history, play = heard
    play("One", liked=True)
    hub._games = {"g": "Hades"}
    play("Two", "Bob")
    play("Two", "Bob")                                   # paused and gone on with
    hub._games = {}
    play("Three")
    assert [h.thing.title for h in history.find()] == ["Three", "Two", "One"]
    assert [h.thing.title for h in history.find(liked=True)] == ["One"] and [h.game for h in history.find(games=True)] == ["Hades"]
    assert [h.thing.title for h in history.find(words="bob two")] == ["Two"] and not history.find(service="Elsewhere")
    source = hub.source("radio")
    source.now = source.now.but(liked=True)
    hub.changed.emit()
    assert [h.thing.title for h in history.find(liked=True)] == ["Three", "One"], "liked while it was on"
    history.liked(history.find(words="one")[0].thing, False)
    history._flush()
    again = type(history)(hub)
    assert [(h.thing.title, h.liked, h.game) for h in again.find()] == [("Three", True, ""), ("Two", False, "Hades"), ("One", False, "")]


def test_a_history_that_was_cut_off_is_still_read(hub, heard):
    history, play = heard
    play("One")
    history._flush()
    with history.path.open("a") as file:
        file.write('{"id": "x", "when": 12')
    assert len(type(history)(hub).some) == 1


def test_nothing_is_remembered_where_nobody_wants_that(hub, music, heard):
    history, play = heard
    music._running.config.set("history", False)
    try:
        play("One")
        assert not history.some
    finally:
        music._running.config.set("history", None)


def test_the_page_shows_what_was_heard(hub, music, heard, qapp, monkeypatch):
    from playrax.api import tr
    history, play = heard
    play("One", liked=True)
    play("Two")
    history.some[0].when -= 86400
    page = music._running._page(None)
    page.to("history")
    lists = [w for n, (_s, w) in page._made.items() if n.startswith("heard ")]
    assert [[t.title for t in w.things] for w in lists] == [["Two"], ["One"]] and "♥" in lists[1].things[0].album and ":" in lists[0].things[0].by
    played = []
    monkeypatch.setattr(hub, "play", lambda things, *a, **k: played.append(things[0]))
    hub.source("radio").now = music.Now()
    page._again(lists[1].real[id(lists[1].things[0])])
    assert played[0].album == "Best of" and played[0].by == "Ann", "what is played is the song itself"
    page.which = "liked"
    page.refresh()
    assert sum(n.startswith("heard ") for n in page._made) == 1
    rows = music._running.console.heard()
    assert [r.words for r in rows if getattr(r, "id", "").startswith("heard")] == ["Two", "One"] and rows[0].words == tr("music_history_all")
    page._again(music.Thing("z", "track", "Gone", "Eve", source="others"))
    assert page.here.what == "search" and page.here.about == "Gone Eve"
    page.deleteLater()


def test_covers_come_again_after_the_cache_was_emptied(hub, tmp_path):
    import shutil
    covers = hub.covers
    assert covers._fetch("drawn:One", covers.folder / "a.jpg")
    shutil.rmtree(covers.folder)
    covers.emptied()
    assert not covers._files and covers._fetch("drawn:One", covers.folder / "a.jpg") and (covers.folder / "a.jpg").is_file()


def test_services_with_an_account_can_be_signed_in_to_in_the_first_start(hub, manager, music):
    """Only shops asked there. Somebody who chose a service was left to find out where one signs in to it."""
    some = {e.id: e.value for e in manager.registry.get("sign_ins") if e.id.startswith("music.")}
    with_one = {s.id for s in hub.sources() if s.accounts}
    assert {"spotify", "listen_moe"} <= with_one and {f"music.{i}" for i in with_one} == set(some)
    assert all(one.who() == hub.source(one.id.split(".")[1]).who_is and one.text for one in some.values())
    assert not any(hub.source(i) is not None and hub.source(i).accounts for i in ("radio", "local"))
    source = hub.source("listen_moe")
    hub.remove("listen_moe")
    assert "music.listen_moe" not in {e.id for e in manager.registry.get("sign_ins")}, "it goes with the service"
    hub.add(source)
    assert "music.listen_moe" in {e.id for e in manager.registry.get("sign_ins")}


def test_a_station_shows_its_time_also_without_an_end(hub, music, qapp):
    """LISTEN.moe does not know how long one in thirteen of its songs is, and the whole bar was gone with that."""
    from playrax_ext_music.bar import Bar
    from playrax_ext_music.model import Now, Thing
    bar = Bar(hub, music._running.pictures, lambda *_a: None)
    bar.resize(1000, 74)
    source = hub.source("listen_moe")
    hub.current = source
    station = Thing("jpop", "station", "Song", source="listen_moe")
    for length, last in ((0.0, "Live"), (236.0, "3:56")):
        source.now = Now(station, True, 61.0, length=length)
        bar.refresh()
        assert not bar.line.isHidden() and bar.gone.text() == "1:01" and bar.left.text() == last and bar.line.endless is (not length)
    source.now = Now(Thing("x", "track", "Song", source="listen_moe"), True, 61.0)
    bar.refresh()
    assert bar.line.isHidden(), "a song that has not said how long it is will in a moment"
    bar.deleteLater()


def test_the_choice_can_be_made_as_soon_as_it_is_known_what_is_there(spotify, qapp, monkeypatch):
    from playrax_ext_spotify import choose, setup
    here = []
    monkeypatch.setattr(type(spotify.setup), "needs", lambda _s: [setup.Need("there" if here else "missing", "The program")])
    one = choose.Choose(spotify)
    assert until(qapp, lambda: one.needs.all is not None) and not one.connect_.isEnabled() and not one.get.isHidden()
    here.append(1)                                       # it was installed while this was open
    one._look()
    assert until(qapp, lambda: one.connect_.isEnabled(), 1.0) and one.get.isHidden()
    one.reject()
    one.deleteLater()


def test_a_song_listen_moe_has_no_length_of_gets_one_from_elsewhere(hub, monkeypatch):
    source = hub.source("listen_moe")
    on = {"song": "77", "title": "It is so fine", "names": ["Somebody"], "lasts": 0.0, "began": time.time() - 30, "cover": "", "by": "Somebody", "album": "", "roman": ""}
    monkeypatch.setattr(source.lines["jpop"], "on", on)
    monkeypatch.setattr(source.lines["jpop"], "songs", [on])
    monkeypatch.setattr(source, "_found", {})
    asked = []
    monkeypatch.setattr(source.own.jobs, "run_async", lambda fn, *a, on_done=None, **_k: asked.append(a) or on_done(("https://x/c.jpg", 241.0)))
    station = next(s for s in source.stations() if s.id == "jpop")
    source.live(station)
    now = source.live(station)
    assert now.data["lasts"] == 241.0 and now.data["began"] == on["began"] and now.cover == "https://x/c.jpg" and len(asked) == 1, "asked for once"
    monkeypatch.setattr(source, "_found", {})
    monkeypatch.setattr(source.own.config, "get", lambda key, default=None: False if key == "covers" else default)
    assert source.live(station).data["lasts"] == 0.0 and len(asked) == 1, "and not at all by somebody who wants nothing asked elsewhere"


# ── music trackers ───────────────────────────────────────────────────────────
class Answers:
    """What a tracker would answer, and what it was asked."""

    def __init__(self):
        self.asked, self.say, self.status = [], {}, 200

    def __call__(self, method, address, **more):
        import requests
        self.asked.append((method, address, more))
        if self.status == 0:
            raise requests.ConnectionError("http://secret.example/key")
        said = self.say(more) if callable(self.say) else self.say
        return type("A", (), {"status_code": self.status, "json": lambda _s: said})()


@pytest.fixture
def tracked(hub, music, monkeypatch, qapp):
    module, theirs = sys.modules["playrax_ext_music.trackers"], Answers()
    monkeypatch.setattr(module.requests, "request", theirs)
    trackers = music._running.trackers
    clock = [5000.0]
    monkeypatch.setattr(module, "time", type("T", (), {"monotonic": staticmethod(lambda: clock[0]), "time": staticmethod(time.time)}))
    trackers._at = clock[0]
    yield trackers, theirs, clock, module
    for tracker in trackers.all.values():
        trackers.disconnect_from(tracker.id)
        tracker.account = {}
    trackers._keep()


def listen(trackers, clock, seconds):
    for _ in range(int(seconds // 5)):
        clock[0] += 5
        trackers.look()


def test_a_song_is_told_once_half_of_it_was_heard(qapp, hub, music, two, tracked):
    trackers, theirs, clock, module = tracked
    one, _other, play = two
    play(one)
    listen(trackers, clock, 60)
    assert not theirs.asked, "nothing goes anywhere before somebody has connected something"
    hub.put_away()
    trackers.connect_to("listenbrainz", {"token": "t", "user": "me"})
    assert (hub.api.storage.path(module.KEPT).stat().st_mode & 0o777) == 0o600
    hub.play([one.now.track or music.Thing("x", "track", "X", source=one.id)])
    one.now = music.Now(music.Thing("s1", "track", "Song", "Somebody", "Album", source=one.id), True, 0.0, length=200.0)
    one.changed.emit()
    assert until(qapp, lambda: any(m["json"]["listen_type"] == "playing_now" for _a, _b, m in theirs.asked))
    singles = lambda: [m["json"] for _a, _b, m in theirs.asked if m.get("json", {}).get("listen_type") == "single"]          # noqa: E731
    listen(trackers, clock, 90)
    assert not singles()
    listen(trackers, clock, 15)
    assert until(qapp, lambda: len(singles()) == 1)
    said = singles()[0]["payload"][0]
    assert said["track_metadata"]["track_name"] == "Song" and said["track_metadata"]["release_name"] == "Album" and abs(said["listened_at"] - time.time()) < 5
    listen(trackers, clock, 200)
    assert len(singles()) == 1 and until(qapp, lambda: not trackers.waiting("listenbrainz"))


def test_what_is_no_song_is_not_told(hub, music, two, tracked):
    trackers, _theirs, _clock, _module = tracked
    one, _other, play = two
    trackers.connect_to("listenbrainz", {"token": "t"})
    play(one)
    for track, more in ((music.Thing("a", "track", "No artist"), {}), (music.Thing("a", "station", "Radio Somewhere", "DE"), {}), (music.Thing("a", "episode", "Talk", "Host"), {}), (music.Thing("a", "track", "Buy", "This"), {"advert": True})):
        one.now = music.Now(track, True, 0.0, length=100.0, **more)
        assert trackers._heard_now() == ((), None), track
    one.now = music.Now(music.Thing("jpop", "station", "Song", "Somebody", data={"song": "3"}), True, 0.0, length=100.0)
    assert trackers._heard_now()[1].title == "Song", "a station that says what is on is another matter"
    trackers.set_counts(one.id, False)
    assert trackers._heard_now() == ((), None) and not trackers.counts("others")
    trackers.set_counts(one.id, True)
    assert trackers.counts(one.id)


def test_what_could_not_be_told_is_told_later(qapp, hub, tracked):
    trackers, theirs, _clock, module = tracked
    trackers.connect_to("own", {"address": "https://music.home/apis/listenbrainz/1/", "token": "t", "user": "me"})
    theirs.status = 0
    trackers._song, trackers._long, trackers._told = module.Listen("Song", "Somebody", "", 100, int(time.time()), "X"), 60, False
    trackers._count()
    assert until(qapp, lambda: trackers.all["own"].trouble) and trackers.waiting("own") == 1 and trackers._later.isActive()
    again = module.Trackers(hub)
    assert again.waiting("own") == 1, "also by the next Playrax"
    again.close()
    theirs.status = 200
    trackers.flush()
    assert until(qapp, lambda: trackers.waiting("own") == 0) and theirs.asked[-1][1] == "https://music.home/apis/listenbrainz/1/submit-listens"
    theirs.status = 401
    trackers._told = False
    trackers._count()
    assert until(qapp, lambda: not trackers.all["own"].on) and trackers.waiting("own") == 1, "the token is no good any more, and what was heard stays"
    trackers._later.stop()


def play_one(trackers, module, title="Song"):
    trackers._song, trackers._long, trackers._told = module.Listen(title, "Somebody", "", 100, int(time.time()), "X"), 60, False
    trackers._count()


def test_a_key_last_fm_does_not_take_is_said_once_and_loses_nothing(qapp, hub, tracked, monkeypatch):
    """Playrax's key is everybody's. When Last.fm stops it nobody is signed out, the songs wait, and somebody is asked for a key of their own."""
    trackers, theirs, _clock, module = tracked
    said, gone = [], []
    monkeypatch.setattr(trackers.api.ui, "notify", lambda title, text="", **more: said.append((title, text, more)))
    monkeypatch.setattr(trackers.api.ui, "withdraw", gone.append)
    fm = trackers.all["lastfm"]
    monkeypatch.setattr(fm, "ours", {"key": "K", "secret": "S"})
    trackers.connect_to("lastfm", {"token": "SK", "user": "me"})
    theirs.say = {"error": 26, "message": "Suspended API key"}
    play_one(trackers, module)
    assert until(qapp, lambda: said) and fm.on and fm.shared and trackers.waiting("lastfm") == 1 and trackers._later.isActive()
    assert said[0][2]["key"] == "key.lastfm" and said[0][2]["action"][0] == module.tr("music_track_key_use")
    asked = len(theirs.asked)
    play_one(trackers, module, "Another")
    qapp.processEvents()
    assert len(theirs.asked) == asked and len(said) == 1 and trackers.waiting("lastfm") == 2, "it is left alone for a while, and nobody is told twice"
    theirs.say = {"ok": 1}
    trackers.connect_to("lastfm", {"token": "SK2", "user": "me", "key": "MINE", "secret": "MY"})
    assert until(qapp, lambda: trackers.waiting("lastfm") == 0) and not fm.shared and "key.lastfm" in gone
    assert theirs.asked[-1][2]["data"]["api_key"] == "MINE"
    theirs.say = {"error": 10, "message": "Invalid API key"}
    play_one(trackers, module, "A third")
    assert until(qapp, lambda: len(said) == 2) and said[1][2]["action"][0] == module.tr("music_track_key_change") and fm.on
    trackers._later.stop()


def test_a_signer_that_is_gone_is_said_after_a_while(tracked, monkeypatch):
    trackers, _theirs, _clock, module = tracked
    said = []
    monkeypatch.setattr(trackers.api.ui, "notify", lambda title, text="", **more: said.append(title))
    fm = trackers.all["lastfm"]
    monkeypatch.setattr(fm, "ours", {})
    fm.account = {"token": "SK", "user": "me"}

    def ask(method, address, **_more):
        if address == module.SIGNER or not here:
            raise module.Away("ConnectionError")
    monkeypatch.setattr(fm, "_ask", ask)
    for here, key in ((True, True), (False, False)):
        with pytest.raises(module.Away) as caught:
            fm._signed({"method": "track.scrobble"})
        assert caught.value.key is key, "no internet at all is not the key's fault"
    for n in range(module.PATIENCE + 2):
        trackers._failed(fm, module.Away("HTTP 429", key=True))
        assert len(said) == (n + 1 >= module.PATIENCE)
    assert fm.on
    trackers._later.stop()


def test_the_page_offers_both_keys(qapp, hub, tracked, monkeypatch):
    trackers, _theirs, _clock, _module = tracked
    page = sys.modules["playrax_ext_music.track_page"] if "playrax_ext_music.track_page" in sys.modules else __import__("importlib").import_module("playrax_ext_music.track_page")
    monkeypatch.setattr(trackers.api.ui, "open_settings", lambda *_a: None)
    one = page.One(trackers, trackers.all["lastfm"])
    one._unfold()
    assert one.keys.isHidden() and not one.other.isHidden(), "Playrax's key needs nothing typed in"
    one.other.click()
    assert not one.keys.isHidden() and not one.where.isHidden()
    one._go()
    assert one.trouble.text(), "an empty key is not tried"
    trackers.connect_to("lastfm", {"token": "SK", "user": "me"})
    one.form.hide()
    one.refresh()
    assert not one.mine.isHidden() and one.open.isHidden()
    trackers.want_key("lastfm")
    assert not one.keys.isHidden() and not one.form.isHidden() and not trackers.wants_key, "the notice leads to the fields"
    one.deleteLater()


def test_last_fm_is_connected_on_its_own_page(tracked):
    import hashlib
    _trackers, theirs, _clock, module = tracked
    fm = module.LastFm({"key": "K", "secret": "S"})
    theirs.say = {"token": "T"}
    token, page = fm.ask()
    assert token == "T" and page == "https://www.last.fm/api/auth/?api_key=K&token=T"
    sent = theirs.asked[-1][2]["data"]
    assert sent["api_sig"] == hashlib.md5(b"api_keyKmethodauth.getTokenS").hexdigest() and "S" not in sent.values()
    theirs.say = {"error": 14, "message": "Unauthorized Token - This token has not been authorized"}
    assert fm.settled("T") is None, "they have not said yes yet"
    theirs.say = {"session": {"name": "me", "key": "SK"}}
    account = fm.settled("T")
    assert account["token"] == "SK" and account["user"] == "me"
    fm = module.LastFm(account)
    fm.send([module.Listen("A", "B", "", 200, 1), module.Listen("C", "D", "E", 0, 2)])
    sent = theirs.asked[-1][2]["data"]
    assert sent["track[1]"] == "C" and sent["timestamp[0]"] == "1" and sent["sk"] == "SK" and "album[0]" not in sent
    theirs.say = {"error": 9, "message": "Invalid session key"}
    with pytest.raises(module.Refused) as wrong:
        fm.now(module.Listen("A", "B"))
    assert wrong.value.out


def test_the_key_of_Playrax_is_read_from_outside_the_code(tracked, monkeypatch):
    import hashlib
    _trackers, theirs, _clock, module = tracked
    assert module.SIGNER == "" or module.SIGNER.startswith("https://")
    monkeypatch.setattr(module, "SIGNER", "")
    assert not module.LastFm({}).keyed and module.LibreFm({}).keyed
    with pytest.raises(module.Refused):
        module.LastFm({}).ask()                                               # nothing to sign with
    mine = module.LastFm({}, {"key": "OURS", "secret": "S"})
    theirs.say = {"token": "T"}
    assert mine.keyed and mine.ask()[1].endswith("?api_key=OURS&token=T")
    assert module.LastFm({"key": "K", "secret": "S2"}, {"key": "OURS", "secret": "S"}).key == "K", "their own comes first"

    # with no key on the computer a signer signs, and keeps the secret
    monkeypatch.setattr(module, "SIGNER", "https://signer.example")
    theirs.say = {"api_key": "OURS", "api_sig": "signed", "token": "T2"}
    other = module.LastFm({})
    assert other.keyed and other.ask() == ("T2", "https://www.last.fm/api/auth/?api_key=OURS&token=T2")
    signer, last = theirs.asked[-2], theirs.asked[-1]
    assert signer[1] == "https://signer.example" and signer[2]["data"] == {"method": "auth.getToken"}
    assert last[2]["data"] == {"method": "auth.getToken", "api_key": "OURS", "api_sig": "signed", "format": "json"}


def test_an_extension_gets_only_Playrax_s_own_keys(music):
    import json
    from playrax.core import paths
    folder = paths.KEYS_DIR / "app"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "made-up.json").write_text("{}")
    (folder / "madeup.json").write_text(json.dumps({"key": "k"}))
    (paths.KEYS_DIR / "private.json").write_text(json.dumps({"key": "no"}))
    api = music._running.api
    assert api.storage.app_key("madeup") == {"key": "k"} and api.storage.app_key("nothing") == {}
    assert api.storage.app_key("../private") == {} == api.storage.app_key("made-up")


def test_the_page_of_the_trackers(qapp, hub, music, tracked):
    from playrax_ext_music.track_page import TrackerSettings
    trackers, theirs, _clock, _module = tracked
    page = TrackerSettings(music._running)
    one = next(c for c in page.findChildren(__import__("playrax_ext_music.track_page", fromlist=["One"]).One) if c.tracker.id == "listenbrainz")
    one._unfold()
    one._go()
    assert one.trouble.text(), "nothing was entered"
    theirs.say = {"valid": False}
    one.fields["token"].setText("no")
    one._go()
    assert until(qapp, lambda: one.go.isEnabled()) and one.trouble.text() and not trackers.all["listenbrainz"].on
    theirs.say = {"valid": True, "user_name": "me"}
    one._go()
    assert until(qapp, lambda: trackers.all["listenbrainz"].on) and "me" in one.state.text() and not one.fields["token"].text() and not one.form.isVisible()
    page.deleteLater()
