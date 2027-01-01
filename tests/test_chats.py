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


def test_with_two_services_each_is_told_apart(ext):
    """Their names are often the same everywhere, and what can be started with one is kept together."""
    one = ext.account
    other = type("Other", (type(one),), {"id": "other", "name": "Other"})(ext.api)
    assert [r.id for r in ext.pages.more()][0] == "mine people"          # alone, it is all there at once
    assert ext.pages.page().note == "Swift"
    ext.hub.add(other)
    try:
        assert ext.pages.page().note == "Mine  ·  Other"
        rows = ext.pages.more()
        assert [r.id for r in rows][:2] == ["mine more", "other more"]
        assert [r.id for r in rows[1].page().rows][0] == "other people"
        assert ext.pages.card().note == "Mika  ·  Speedrun"          # by name, the newest first, each once
        assert ext.pages.card().value == str(ext.hub.unread)
    finally:
        ext.hub.remove(other)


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


def test_what_somebody_writes_is_in_a_notice_as_they_wrote_it(ext, notices):
    """Playrax sees to it that it is no markup, so it is not to be done here as well: "I'm" was "I&#x27;m" on the screen."""
    ext.account.news.emit({**NEWS, "text": "I'm <b> & you"})
    assert notices[0][0] == "desk" and "I'm <b> & you" in notices[0][2]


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


def test_a_call_answered_elsewhere_or_given_up_stops_ringing(ext, chats, qapp):
    def ring():
        ext.account.rang.emit(chats.Ring(ext.account, "dm", "r1", "Mika", until=time.time() * 1000 + 90000))
        assert ext.hub.ringing
    chat, me = ext.account.chats["dm"], ext.account.me.id
    ring()                                        # answered on another device of theirs
    chat.calling = ["@mika:x", me]
    ext.account.changed.emit()
    assert not ext.hub.ringing
    chat.calling = ["@mika:x"]                    # and whoever called gives up, with most of its time left
    ring()
    ext.hub._rung_out()
    chat.calling = []
    ext.account.changed.emit()
    assert not ext.hub.ringing
    ring()                                        # the account says so itself
    ext.account.hushed.emit("dm")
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


# ── bubbles, spaces and the start ────────────────────────────────────────────
@pytest.fixture
def spoken(page, ext, qapp):
    """A room with something of everybody's in it, and one's own."""
    some = [message("a", ago=30), message("b", ago=29, text="and another", likes=[{"key": "x", "count": 2, "who": ["Ayla"], "mine": ""}]),
            message("c", "@swift:x", "Swift", "mine, and long enough to go on for a while so that it takes more than a single line of the page it is written on, and then some more of it", ago=20, mine=True, answers={"id": "a", "name": "Mika", "text": "hey"}),
            message("d", "@swift:x", "Swift", "https://example.org", ago=19, mine=True), message("e", kind="file", text="", ago=5, file={"name": "map.pdf", "size": 10})]
    ext.account.said = {"room": {"changed": some, "order": [m["id"] for m in some], "live": True}}
    page.open(ext.account.chats["room"])
    lines = page.talk.lines
    assert until(qapp, lambda: len(lines.lines) == 5 and lines.lines[0].bubble.width() > 0)
    page.grab()
    return lines


def test_ones_own_are_on_the_right_and_nothing_leaves_the_page(spoken):
    by = {line.message.id: line for line in spoken.lines}
    width = spoken.viewport().width() - 2 * spoken._off
    assert by["c"].own and by["c"].bubble.right() == by["d"].bubble.right() == width - 22 and by["a"].bubble.left() < 80
    for line in spoken.lines:
        for box in (line.bubble, line.body, line.media, line.tail, line.answer, *(b for b, *_ in line.spots)):
            assert box.isEmpty() or -0.5 <= box.left() and box.right() <= width + 0.5 and box.bottom() <= line.tall + 0.5, line.message.id
    inside = by["c"].bubble
    assert inside.contains(by["c"].body) and inside.contains(by["c"].answer) and inside.contains(by["c"].tail)
    assert by["a"].followed and by["b"].joined and by["a"].face.isEmpty() and not by["b"].face.isEmpty(), "one face for what somebody says in one go"
    assert not by["a"].name.isEmpty() and by["b"].name.isEmpty() and by["c"].name.isEmpty()


def test_what_is_in_a_bubble_can_be_pressed(spoken, ext, qapp):
    def press(line, box):
        at = QPointF(box.center().x() + spoken._off, line.top + box.center().y() - spoken.verticalScrollBar().value())
        spoken.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, at, at, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    by, said = {line.message.id: line for line in spoken.lines}, []
    spoken.does.connect(lambda what, m, _about: said.append((what, m.id)))
    press(by["b"], by["b"].likes[0][0])
    press(by["c"], by["c"].answer)
    press(by["b"], by["b"].face)
    press(by["e"], by["e"].media)
    assert said == [("like", "b"), ("goto", "c"), ("who", "b"), ("file", "e")]


def test_whoever_likes_lines_better_has_lines(page, ext, spoken):
    assert spoken.speaks and page.talk.composer.widest
    ext.config.set("look", "lines")
    try:
        assert not spoken.speaks and spoken._off == 0 and all(line.bubble.isEmpty() for line in spoken.lines) and not page.talk.composer.widest
        page.grab()
    finally:
        ext.config.set("look", "")
    assert spoken.speaks
    ext.account.look = "lines"
    assert not spoken.speaks, "a service may have them that way from the beginning, as IRC does"


def test_several_services_are_kept_apart(page, ext, qapp):
    """All of them in one list was one that nobody could find anything in."""
    first = ext.account
    second = type(first)(first.api)
    second.id, second.name, second.letter, second.colour = "other", "Other", "O", "#884422"
    page.refresh()
    assert not page.rail.services and len(page._feet()) == 1, "with one there is nothing to choose"
    ext.hub.add(second)
    try:
        page.refresh()
        shown = lambda: {c.account.id for _t, _h, c in page.column.rows if not isinstance(c, tuple)}          # noqa: E731
        assert shown() == {"mine", "other"} and [a.id for a in page.rail.services] == ["mine", "other"] and not page.rail.spaces
        heads = [what[0] for _t, _h, what in page.column.rows if isinstance(what, tuple)]
        assert "service:mine" in heads and "service:other" in heads and not page.column.marks, "each service under its own name"
        assert [a.id for a in page.start._accounts()] == ["mine", "other"]
        ext.config.set("group", "kind")
        page.refresh()
        assert page.column.marks and not any(w[0].startswith("service:") for _t, _h, w in page.column.rows if isinstance(w, tuple))
        ext.config.set("group", "")
        page.refresh()
        assert [f.account for f in page._feet()] == [None]
        page._to_space(second)
        assert [a.id for a in page.start._accounts()] == ["other"], "nothing of the other service on its page"
        assert shown() == {"other"} and not page.column.marks and page.name.fullText() == "Other" and [s.account.id for s in page.rail.spaces] == ["other"] and page._feet()[0].account is second
        page._to_space(page.rail.spaces[0])
        assert page.space.account is second and page.who is second and shown() == {"other"}
        page.open(second.chats["room"])
        assert "Other" in page.under.fullText() and "Other" in page.talk.composer.paper.placeholderText()
        assert ext.hub.new_at(second) == 2, "a message to them alone and an invitation"
        page.grab()
        page._to_space(None)
        assert shown() == {"mine", "other"} and page.who is None
        page._to_space(second)
    finally:
        ext.hub.remove(second)
    page.refresh()
    assert page.who is None and shown() == {"mine"} and not page.rail.services, "it is gone, and nobody is left looking at it"


def test_the_spaces_are_beside_the_chats(page, ext, qapp):
    rail = page.rail
    page.refresh()
    assert [s.id for s in rail.spaces] == ["space"] and not page.of_space.isVisibleTo(page) and not rail.new
    ext.account.chats["room"].unread = 3
    page.refresh()
    assert rail.new == {"mine:space"}, "there is something in it"

    def press(i):
        at = rail._box(i).center()
        rail.mouseReleaseEvent(QMouseEvent(QEvent.Type.MouseButtonRelease, at, at, Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    press(1)
    assert page.space.id == "space" and page.name.fullText() == "Club" and page.of_space.isVisibleTo(page)
    assert [c.id for _t, _h, c in page.column.rows if not isinstance(c, tuple)] == ["room"]
    page.grab()
    press(0)
    assert page.space is None and page.name.fullText() != "Club"


def test_it_starts_with_the_chats_one_was_in_last(page, ext):
    assert page.stack.currentWidget() is page.start
    from playrax_ext_chats.start import Row
    rows = [r for r in page.start.widget().findChildren(Row) if not r.isHidden()]
    assert [r.chat.id for r in rows] == ["dm", "room"], "no invitation, and nothing that was put away"
    page.start.grab()
    rows[1].opened.emit(rows[1].chat)
    assert page.view.chat.id == "room"


def test_what_can_be_set_is_on_the_page_about_the_accounts(ext, chats):
    """It was declared and nowhere to be found: an extension with a page of its own gets none made for it."""
    from playrax.api.ui import ToggleRow
    page = chats.Accounts(ext)
    titles = {row.title.text() for row in page.findChildren(ToggleRow)}
    assert "Ring when somebody calls" in titles and "Show others what I have read" in titles
    page.deleteLater()


def test_every_service_has_an_icon_of_its_own(manager):
    for name in ("matrix", "xmpp", "irc"):
        manager.require(name)
    pages = {e.value.title: e.value.icon for e in manager.registry.get("settings_pages") if e.owner in ("chats", "matrix", "xmpp", "irc")}
    shown = {e.owner: e.value.icon for e in manager.registry.get("sidebar") if e.owner == "chats"}
    assert len(set(pages.values())) == len(pages) >= 4 and len(shown) == 1
    from playrax.ui import icons
    for icon in (*pages.values(), *shown.values()):
        assert icons.drawn(icon) and icons.ink(icon, 16).width() > 8, icon
