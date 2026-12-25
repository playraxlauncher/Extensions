"""Chats, with an account of a service that is only made up. What it is asked for is written down, and nothing leaves the machine."""

import importlib
import json
import re
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent

EXTENSIONS = Path(__file__).resolve().parents[1] / "extensions"
NOW = time.time() * 1000


def until(qapp, what, seconds=6.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        if what():
            return True
        time.sleep(0.005)
    return bool(what())


@pytest.fixture(scope="module")
def chats(qapp, manager):
    manager.require("chats")
    return importlib.import_module("playrax_ext_chats")


def wrote(ext) -> dict:
    """What was sent last. That nobody types any more is said after it."""
    return [about for what, about in ext.account.did if what == "write"][-1]


def message(id, who="@mika:x", name="Mika", text="hey", ago=0, **more):
    return {"id": id, "who": who, "name": name, "time": NOW - ago * 60000, "text": text, "kind": "text", **more}


@pytest.fixture
def ext(chats, manager):
    """The extension as Playrax runs it, with one account that is signed in."""
    one = manager.extensions["chats"].instance
    others, one.hub.accounts = one.hub.accounts, []

    class Mine(chats.Account):
        id, name, letter, colour = "mine", "Mine", "M", "#336699"
        can = frozenset({"write", "like", "reply", "edit", "thread", "html", "seen", "typing", "leave", "join", "chat", "make", "people", "tag", "loud", "call", "video", "members", "may", "details", "poll", "vote", "remove", "pin", "forward", "change", "encrypt", "everybody", "invite", "attach", "voice", "decline_call"})

        def __init__(self, api):
            super().__init__(api)
            self.did, self.answers, self.said = [], {}, {}

        def start(self):
            self.me = chats.Person("@swift:x", "Swift")
            for c in (dict(id="dm", name="Mika", kind="person", with_="@mika:x", state="online", unread=2, last=message("1"), time=NOW), dict(id="room", name="Trail Crew", hidden=True, people=3, last=message("2"), time=NOW - 1000), dict(id="old", name="Archive", low=True, time=1), dict(id="ask", name="Speedrun", there="invite", byName="Ayla", time=2), dict(id="space", name="Club", kind="space", inside=["room"])):
                self.chats[c["id"]] = chats.of(chats.Chat, c, account=self)
            self.is_("on")

        def do(self, what, about=None, done=None, failed=None):
            self.did.append((what, about or {}))
            if what in self.answers and done is not None:
                done(self.answers[what])

        def read(self, view, at=""):
            self.take(view.name, self.said.get(view.chat.id) or {"changed": [message("1", ago=9), message("2", ago=8, text="still there?")], "order": ["1", "2"], "live": True})

        def link(self, who, message=""):
            return f"https://example.org/{who}"
    account = Mine(one.api)
    one.hub.add(account)
    one.account = account
    yield one
    one.hub.remove(account)
    one.hub.ringing = []
    one.hub.accounts = others
    one._game = False


@pytest.fixture
def page(ext, qapp):
    made = importlib.import_module("playrax_ext_chats.page").ChatsPage(ext)
    made.resize(1200, 800)
    made.show()
    yield made
    made.hide()
    made.deleteLater()


# ── the chats ────────────────────────────────────────────────────────────────
def test_chats_are_in_their_parts_and_the_newest_is_first(ext):
    parts = {name: [c.id for c in some] for name, some in ext.hub.sorted()}
    assert parts == {"invites": ["ask"], "people": ["dm"], "rooms": ["room"], "low": ["old"]}
    assert [c.id for _n, some in ext.hub.sorted(words="trail") for c in some] == ["room"]
    assert [c.id for _n, some in ext.hub.sorted(only="new") for c in some] == ["dm"]


def test_a_space_only_has_what_is_in_it(ext):
    space = ext.hub.spaces()[0]
    assert [c.id for _n, some in ext.hub.sorted(space=space) for c in some] == ["room"]


def test_spaces_that_are_in_each_other_come_to_an_end(ext, chats):
    a = ext.account
    a.chats["s2"] = chats.Chat("s2", "Inner", a, "space", inside=["space", "old"])
    a.chats["space"].inside = ["s2", "room"]
    assert {c.id for _n, some in ext.hub.sorted(space=a.chats["space"]) for c in some} == {"room", "old"}


def test_what_counts_as_new(ext):
    assert ext.hub.unread == 3                    # two from a person, and an invitation
    ext.account.chats["dm"].loud = "none"
    assert ext.hub.unread == 1
    ext.account.chats["room"].unread, ext.account.chats["room"].mentions = 7, 2
    assert ext.hub.unread == 3                    # in a room only what is meant for them


# ── the page ─────────────────────────────────────────────────────────────────
def test_writing_says_what_was_typed_and_how(page, ext, qapp):
    page.open(ext.account.chats["room"])
    composer = page.talk.composer
    composer.people = [importlib.import_module("playrax_ext_chats.model").Person("@mika:x", "Mika")]
    composer._named = {"Mika": "@mika:x"}
    composer.set_words("@Mika **now** or never")
    composer._send()
    about = wrote(ext)
    assert about["room"] == "room" and about["text"] == "@Mika **now** or never" and about["people"] == ["@mika:x"]
    assert "<strong>now</strong>" in about["formatted"] and 'href="https://example.org/@mika:x"' in about["formatted"]
    assert composer.words() == ""


def test_plain_words_are_sent_plain(page, ext):
    page.open(ext.account.chats["room"])
    page.talk.composer.set_words("just this <b> & that")
    page.talk.composer._send()
    assert "<b>" not in wrote(ext)["formatted"] and wrote(ext)["text"] == "just this <b> & that"


def test_an_answer_and_a_change_say_what_they_are_about(page, ext):
    page.open(ext.account.chats["dm"])
    first = page.view.messages[0]
    page.talk.composer.reply(first)
    page.talk.composer.set_words("yes")
    page.talk.composer._send()
    assert wrote(ext)["answers"] == first.id
    page.talk.composer.edit(first)
    assert page.talk.composer.words() == first.text
    page.talk.composer._send()
    assert wrote(ext)["edits"] == first.id


@pytest.mark.parametrize("typed, what, about", [("/invite @a:x", "invite", {"who": "@a:x"}), ("/topic Bikes", "change", {"topic": "Bikes"}), ("/join #a:x", "join", {"room": "#a:x"}), ("/me waves", "write", {"kind": "emote", "text": "waves"}), ("//not a command", "write", {"text": "/not a command"}), ("/unknown x", "write", {"text": "/unknown x"})])
def test_commands(page, ext, typed, what, about):
    page.open(ext.account.chats["room"])
    page.talk.composer.set_words(typed)
    page.talk.composer._send()
    done = [d for d in ext.account.did if d[0] == what][-1][1]
    assert {k: done.get(k) for k in about} == about


def test_what_was_begun_is_still_there_when_coming_back(page, ext):
    page.open(ext.account.chats["room"])
    page.talk.composer.set_words("half a thou")
    page.open(ext.account.chats["dm"])
    assert page.talk.composer.words() == ""
    page.open(ext.account.chats["room"])
    assert page.talk.composer.words() == "half a thou"


def test_many_changes_in_a_row_are_one_line_until_it_is_pressed(page, ext, qapp):
    some = [message(f"e{i}", kind="event", text="", about={"what": "joined", "name": f"P{i}"}) for i in range(6)] + [message("m")]
    ext.account.said["room"] = {"changed": some, "order": [m["id"] for m in some], "live": True}
    page.open(ext.account.chats["room"])
    lines = page.talk.lines
    assert [line.message.kind for line in lines.lines] == ["event", "text"]
    line = lines.lines[0]
    spot = next(box for box, what, _a in line.spots if what == "unfold")
    at = QPointF(spot.center().x(), line.top + spot.center().y() - lines.verticalScrollBar().value())
    lines.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, at, at, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert len(lines.lines) == 7


def test_somebody_who_reads_further_up_stays_there(page, ext, qapp):
    some = [message(f"m{i}", text=f"line {i}\n" * 3, ago=200 - i) for i in range(60)]
    ext.account.said["room"] = {"changed": some, "order": [m["id"] for m in some], "live": True}
    page.open(ext.account.chats["room"])
    until(qapp, lambda: page.talk.lines.verticalScrollBar().maximum() > 0)
    lines, bar = page.talk.lines, page.talk.lines.verticalScrollBar()
    assert lines.at_end
    bar.setValue(bar.maximum() // 2)
    first = next(line for line in lines.lines if line.top + line.tall > bar.value())
    away = first.top - bar.value()
    older = [message(f"o{i}", text="older", ago=900 - i) for i in range(20)]
    ext.account.take(page.view.name, {"changed": older, "order": [m["id"] for m in older + some], "live": True, "more": True})
    assert abs((first.top - bar.value()) - away) <= 1


def test_an_invitation_is_answered_and_not_read(page, ext):
    page.open(ext.account.chats["ask"])
    assert page.asked.isVisibleTo(page) and not page.sheet.isVisibleTo(page)


def test_the_page_says_it_was_read_only_when_it_is_looked_at(page, ext, monkeypatch):
    page.open(ext.account.chats["dm"])
    ext.account.did.clear()
    monkeypatch.setattr(type(page.window()), "isActiveWindow", lambda _s: False)
    page._seen()
    assert not ext.account.did
    monkeypatch.setattr(type(page.window()), "isActiveWindow", lambda _s: True)
    page._seen()
    page._seen()
    assert [d[0] for d in ext.account.did] == ["seen"]


# ── what is written ──────────────────────────────────────────────────────────
def test_words_become_html_and_html_stays_words(chats):
    words = importlib.import_module("playrax_ext_chats.words")
    assert words.formatted("plain") == ""
    assert words.formatted("**a** <script>x</script>") == "<strong>a</strong> &lt;script&gt;x&lt;/script&gt;"
    assert "data-mx-spoiler" in words.formatted("||it was him||")
    assert words.linked("see https://a.example/b, and <i>") == 'see <a href="https://a.example/b">https://a.example/b</a>, and &lt;i&gt;'
    assert words.signs_only("🎉🎉") and words.signs_only("❤️") and not words.signs_only("🎉 yes") and not words.signs_only("12")


def test_what_cannot_be_read_says_why(chats):
    words = importlib.import_module("playrax_ext_chats.words")
    said = {words.locked(chats.Message("1", why=why)) for why in ("HISTORICAL_MESSAGE_BACKUP_UNCONFIGURED", "MEGOLM_KEY_WITHHELD", "SENDER_IDENTITY_PREVIOUSLY_VERIFIED", "UNKNOWN_ERROR", "soon")}
    assert len(said) == 5 and not any(s.startswith("chats_") for s in said)


# ── console mode ─────────────────────────────────────────────────────────────
def test_the_same_in_console_mode(ext):
    first = ext.pages.page()
    rows = {row.words: row for _t, make in first.tabs for row in make()}
    assert {"Mika", "Trail Crew", "Speedrun"} <= set(rows)
    chat = rows["Mika"].page()
    assert [r.hint for r in chat.rows if r.id in ("1", "2")] == ["hey", "still there?"] and chat.ends
    chat.write("on my way")
    assert wrote(ext)["text"] == "on my way"
    more = next(r for r in chat.rows if r.id == "1").more()
    next(r for r in more if r.icon == "smile").run()
    assert ext.account.did[-1] == ("like", {"room": "dm", "thread": "", "id": "1", "key": "👍", "mine": ""})


def test_a_chat_in_console_mode_is_closed_when_nobody_looks(ext, qapp, monkeypatch):
    monkeypatch.setattr(importlib.import_module("playrax_ext_chats.console"), "LINGERS", 60)
    ext.pages.chat("mine:dm")
    assert len(ext.account.views) == 1
    assert until(qapp, lambda: not ext.account.views, 2)


def test_a_page_that_is_open_goes_on_after_signing_out_and_in(ext):
    ext.pages.chat("mine:dm")
    ext.account.views.clear()
    ext.pages.chat("mine:dm")
    assert len(ext.account.views) == 1


def test_console_mode_without_an_account_shows_the_way_in(ext):
    ext.account.how = "none"
    assert any(r.page is not None for r in ext.pages.page().rows)


# ── over a game ──────────────────────────────────────────────────────────────
@pytest.fixture
def notices(ext, monkeypatch):
    said = []
    monkeypatch.setattr(ext.api.ui, "screen_notice", lambda title, text="", **k: said.append(("game", title, text)) or True)
    monkeypatch.setattr(ext.api.ui, "notify", lambda title, text="", **k: said.append(("desk", title, text)))
    return said


NEWS = {"room": "dm", "name": "Mika", "who": "Mika", "text": "the code is 4711 <b>", "kind": "text", "direct": True}


def test_over_a_game_only_who_wrote_is_shown_unless_somebody_wants_more(ext, notices):
    ext._game = True
    ext.account.news.emit(NEWS)
    assert notices[0][:2] == ("game", "Mika") and "4711" not in notices[0][2]
    ext.config.set("over", "words")
    ext.account.news.emit(NEWS)
    assert "4711" in notices[1][2]
    ext.config.set("over", "none")
    ext.account.news.emit(NEWS)
    assert len(notices) == 2
    ext.config.reset()


def test_what_somebody_writes_is_no_markup_in_a_notice(ext, notices):
    ext.account.news.emit(NEWS)
    assert notices[0][0] == "desk" and "&lt;b&gt;" in notices[0][2]


def test_a_call_rings_is_answered_and_stops(ext, chats, notices, qapp):
    ext._game = True
    ext.account.rang.emit(chats.Ring(ext.account, "dm", "r1", "Mika", until=time.time() * 1000 + 30000))
    assert notices and ext.hub.ringing
    assert ext.pages.card().playing
    ext.hub.answer(ext.hub.ringing[0])
    assert not ext.hub.ringing and ext.account.did[-1] == ("join_call", {"room": "dm", "video": False})
    ext.account.rang.emit(chats.Ring(ext.account, "dm", "r2", "Mika", until=time.time() * 1000 + 30000))
    ext.hub.decline(ext.hub.ringing[0])
    assert not ext.hub.ringing and ext.account.did[-1][0] == "decline_call"
    ext.account.rang.emit(chats.Ring(ext.account, "dm", "r3", "Mika", until=time.time() * 1000 - 1))
    ext.hub._rung_out()
    assert not ext.hub.ringing


def test_who_speaks_is_shown_over_a_game_and_not_without_one(ext, chats, monkeypatch):
    told = []
    monkeypatch.setattr(ext.layer, "tell", lambda **k: told.append(k))
    ext._told = ()
    ext.account.call = chats.Call(room="dm", name="Mika", there=True, people=[{"id": "@mika:x", "name": "Mika", "picture": ""}])
    ext.account.speaking = {"Mika"}
    ext._over()
    assert not told
    ext._game = True
    ext._over()
    assert told[-1]["show"] and told[-1]["people"][0]["speaking"]
    ext._menu_is(True)
    assert told[-1]["show"] is False
    ext._menu_is(False)
    ext.account.call = chats.Call()


def test_there_is_one_call_at_a_time(ext, chats):
    ext.account.call = chats.Call(room="room")
    assert ext.hub.in_call is ext.account
    ext.hub.mute()
    assert ext.account.did[-1] == ("set_call", {"mic": False})
    ext.account.call = chats.Call()


# ── the texts ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["chats", "matrix", "xmpp", "irc"])
def test_every_text_is_there_in_every_language(name):
    folder = EXTENSIONS / name
    if not (folder / "manifest.json").is_file():
        pytest.skip("not here")
    langs = {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in (folder / "locales").glob("*.json")}
    assert set(langs) >= {"en", "es"} and all(set(one) == set(langs["en"]) for one in langs.values())
    for key, words in langs["en"].items():
        assert all(set(re.findall(r"{\w+}", one[key])) == set(re.findall(r"{\w+}", words)) for one in langs.values()), key
    known = {**json.loads((EXTENSIONS / "chats/locales/en.json").read_text(encoding="utf-8")), **langs["en"]}
    used = {k for f in folder.glob("*.py") for k in re.findall(rf'["\']((?:{name}|chats)_[a-z0-9_]*[a-z0-9])["\']', f.read_text(encoding="utf-8"))}
    assert not used - set(known) - {f"{name}_", "chats_wrong"}
