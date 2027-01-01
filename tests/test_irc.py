"""IRC without a network: what comes over the wire is made up, and what would be sent is written down."""

import importlib
import json
import socket
import threading


import pytest


@pytest.fixture(scope="module")
def irc(qapp, manager):
    manager.require("irc")
    return importlib.import_module("playrax_ext_irc")


@pytest.fixture
def net(irc):
    """A network somebody called ann is on, with one channel. ``net.hear_`` takes a raw line."""
    network, wire = importlib.import_module("playrax_ext_irc.network"), importlib.import_module("playrax_ext_irc.wire")
    out, told = [], []
    one = network.Network({"id": "n", "name": "Net", "host": "irc.example.org", "port": 6697, "nick": "ann", "channels": ["#play"]}, out.append, lambda what, about: told.append((what, about)))
    one.sent, one.said, one.hear_ = out, told, lambda raw: one.hear(wire.read(raw))
    one.begin()
    for raw in (":x CAP * LS :message-tags server-time echo-message batch draft/chathistory", ":x CAP ann ACK :message-tags server-time echo-message batch draft/chathistory", ":x 001 ann :Welcome", ":x 005 ann PREFIX=(qaohv)~&@%+ CASEMAPPING=rfc1459 ELIST=MU :are supported", ":ann!a@h JOIN #play",
                ":x 353 ann = #play :ann @mika +tobi", ":x 366 ann #play :End"):
        one.hear_(raw)
    return one


def test_a_line_is_read_and_written(irc):
    wire = importlib.import_module("playrax_ext_irc.wire")
    line = wire.read("@time=2026-12-25T10:00:00.000Z;x=a\\sb\\:c :mika!m@h PRIVMSG #a :hey: there")
    assert (line.command, line.nick, line.words, line.tags["x"]) == ("PRIVMSG", "mika", ["#a", "hey: there"], "a b;c")
    assert wire.read("") is None and wire.read("@a=b") is None and line[7] == ""


def test_nothing_somebody_types_becomes_a_command(irc, net):
    wire = importlib.import_module("playrax_ext_irc.wire")
    assert "\n" not in wire.write("PRIVMSG", "#a", "one\r\nQUIT :x")
    with pytest.raises(ValueError):
        wire.write("PRIVMSG", "#a b", "x")
    net.sent.clear()
    net.say("#play", "one\nQUIT :now")
    assert net.sent == ["PRIVMSG #play one", "PRIVMSG #play :QUIT :now"]


def test_long_words_are_cut_where_they_fit(irc):
    wire = importlib.import_module("playrax_ext_irc.wire")
    assert wire.cut("aaaa bbbb cccc", 9) == ["aaaa bbbb", "cccc"]
    some = wire.cut("ä" * 900, 400)
    assert "".join(some) == "ä" * 900 and all(len(s.encode()) <= 400 for s in some)


def test_getting_in(net):
    assert net.sent[0] == "CAP LS 302" and "NICK ann" in net.sent and "CAP END" in net.sent and "JOIN #play" in net.sent and net.ready
    assert any(s.startswith("CHATHISTORY LATEST #play") for s in net.sent)
    assert net.channels["#play"].people == {"ann": 0, "mika": 50, "tobi": 10}


def test_a_name_that_is_taken_is_changed_a_little(irc):
    network, wire = importlib.import_module("playrax_ext_irc.network"), importlib.import_module("playrax_ext_irc.wire")
    out = []
    one = network.Network({"id": "n", "name": "N", "host": "h", "port": 1, "nick": "ann"}, out.append, lambda *_: None)
    one.begin()
    one.hear(wire.read(":x 433 * ann :in use"))
    assert out[-1] == "NICK ann_"


def test_the_password_is_only_given_to_a_network_that_asks_the_right_way(irc):
    network, wire = importlib.import_module("playrax_ext_irc.network"), importlib.import_module("playrax_ext_irc.wire")
    out = []
    one = network.Network({"id": "n", "name": "N", "host": "h", "port": 1, "nick": "ann", "user": "ann", "password": "secret"}, out.append, lambda *_: None)
    one.begin()
    assert not any("secret" in s for s in out)
    for raw in (":x CAP * LS :sasl=PLAIN,EXTERNAL", ":x CAP ann ACK :sasl", "AUTHENTICATE +"):
        one.hear(wire.read(raw))
    assert out[-2:] == ["AUTHENTICATE PLAIN", "AUTHENTICATE YW5uAGFubgBzZWNyZXQ="]


def test_what_is_said(net):
    net.hear_("@msgid=1 :mika!m@h PRIVMSG #play :hey ann, \x02now\x02 <b>")
    m = net.channels["#play"].messages[-1]
    assert m["text"] == "hey ann, now <b>" and m["html"] == "hey ann, <b>now</b> &lt;b&gt;" and net.channels["#play"].mentions == 1
    net.hear_("@msgid=2 :mika!m@h PRIVMSG #play :annika is here")
    assert net.channels["#play"].mentions == 1 and net.channels["#play"].unread == 2
    net.hear_("@msgid=3;+draft/reply=1 :tobi!m@h PRIVMSG #play :\x01ACTION waves\x01")
    m = net.channels["#play"].messages[-1]
    assert m["kind"] == "emote" and m["text"] == "waves" and m["answers"]["name"] == "mika"
    net.hear_("@msgid=3 :tobi!m@h PRIVMSG #play :again")
    assert len(net.channels["#play"].messages) == 3
    net.hear_(":mika!m@h PRIVMSG ann :psst")
    assert net.channels["mika"].private and net.channels["mika"].unread == 1


def test_what_was_sent_is_there_once_when_it_comes_back(net):
    net.say("#play", "hello")
    assert net.channels["#play"].messages[-1]["status"] == "sending"
    net.hear_("@msgid=9 :ann!a@h PRIVMSG #play :hello")
    some = net.channels["#play"].messages
    assert len(some) == 1 and some[0]["id"] == "9" and some[0]["status"] == ""


def test_what_was_written_before_is_no_news(net):
    for raw in (":x BATCH +1 chathistory #play", "@batch=1;msgid=a;time=2026-12-24T10:00:00.000Z :mika!m@h PRIVMSG #play :ann was here", ":x BATCH -1"):
        net.hear_(raw)
    one = net.channels["#play"]
    assert one.messages[0]["text"] == "ann was here" and one.unread == 0 and not any(w == "message" and about[2] for w, about in net.said)
    assert net.earlier(one) and "BEFORE #play timestamp=2026-12-24T10:00:00.000Z" in net.sent[-1]


def test_people_come_go_and_change_their_names(net):
    net.hear_(":lee!l@h JOIN #play")
    net.hear_(":mika!m@h NICK :mia")
    net.hear_(":tobi!m@h QUIT :bye")
    assert set(net.channels["#play"].people) == {"ann", "lee", "mia"}
    net.hear_(":mia!m@h KICK #play ann :out")
    assert not net.channels["#play"].there and net.channels["#play"].messages[-1]["about"]["what"] == "removed"


def test_nonsense_does_no_harm(net):
    for raw in (":x 353", ":x 366", "PRIVMSG", ":x PRIVMSG #play", ":x TOPIC", ":x KICK", ":x MODE", ":x BATCH", ":x BATCH -9", ":x CAP", ":x 005", ":x 322 a", ":x TAGMSG", "@time=never :m!m@h PRIVMSG #play :x", ":x 433", ":x NICK", ":x REDACT #play", ":x CLEARCHAT"):
        net.hear_(raw)
    assert net.channels["#play"].messages


def test_a_server_that_is_really_there(irc, qapp, manager, tmp_path):
    """The account against a socket that says the least a server has to."""
    account = manager.extensions["irc"].instance.account
    got, ends = [], []
    server = socket.create_server(("127.0.0.1", 0))

    def serve():
        for _ in range(3):
            wire, _a = server.accept()
            ends.append(wire)
            file = wire.makefile("rb")
            for raw in file:
                line = raw.decode().strip()
                got.append(line)
                say = lambda s: wire.sendall(s.encode() + b"\r\n")       # noqa: E731, B023
                if line.startswith("CAP LS"):
                    say(":x CAP * LS :")
                elif line == "CAP END":
                    say(":x 001 ann :hi")
                elif line.startswith("JOIN"):
                    say(f":ann!a@h {line}")
                elif line.startswith("QUIT"):
                    break
    threading.Thread(target=serve, daemon=True).start()
    until = importlib.import_module("test_chats").until
    signin = importlib.import_module("playrax_ext_irc.signin")
    importlib.import_module("playrax_ext_irc.account").AGAIN = (0, 0, 0)
    id = account.add(signin.made("Here", "127.0.0.1", server.getsockname()[1], False, "ann", "pw secret", "#one two"))
    try:
        assert until(qapp, lambda: f"{id}/#two" in account.chats and account.chats[f"{id}/#two"].writes, 5), got
        kept = account.api.data_dir / "networks.json"
        assert kept.stat().st_mode & 0o777 == 0o600 and json.loads(kept.read_text())[0]["channels"] == ["#one", "#two"]
        account.do("write", {"room": f"{id}/#one", "text": "hello"})
        assert until(qapp, lambda: "PRIVMSG #one hello" in got, 3)
        first = got.count("CAP END")
        ends[0].shutdown(socket.SHUT_RDWR)
        assert until(qapp, lambda: got.count("CAP END") > first and account.how == "on", 5)
        first, some = got.count("CAP END"), set(account.chats)
        account.refresh()
        assert until(qapp, lambda: got.count("CAP END") > first and account.how == "on", 5) and set(account.chats) == some
    finally:
        account.drop(id)
    assert account.how == "none" and not account.chats and json.loads(kept.read_text()) == []
    until(qapp, lambda: any(line.startswith("QUIT") for line in got), 2)
    server.close()


def test_the_name_to_begin_with_says_nothing_about_anybody(irc):
    import getpass
    assert getpass.getuser() not in importlib.import_module("playrax_ext_irc.signin").usual()


@pytest.mark.parametrize("typed, means", [("irc.a.org", ("irc.a.org", 6697, True)), ("irc.a.org:6667", ("irc.a.org", 6667, False)), ("ircs://irc.a.org:7000/", ("irc.a.org", 7000, True)), ("irc.a.org:+6697", ("irc.a.org", 6697, True))])
def test_addresses(irc, typed, means):
    assert importlib.import_module("playrax_ext_irc.signin").split(typed) == means


def test_twitch_is_read_without_an_account(irc):
    signin = importlib.import_module("playrax_ext_irc.signin")
    account = importlib.import_module("playrax_ext_irc.account")
    assert signin.made("Twitch", account.TWITCH, 6697, True, "Ann", "abc", "SomeBody") | {} == {"name": "Twitch", "host": account.TWITCH, "port": 6697, "tls": True, "nick": "Ann", "user": "", "password": "oauth:abc", "channels": ["#somebody"]}




def test_what_is_written_is_kept_as_long_as_it_is_wanted(irc, tmp_path):
    history = importlib.import_module("playrax_ext_irc.history").History(tmp_path / "said.db")
    now = __import__("time").time() * 1000
    for i in range(30):
        history.add("n", "#a", {"id": f"a{i}", "time": now - (29 - i) * 1000, "text": f"Word {i}"})
    history.add("n", "#b", {"id": "old", "time": now - 40 * 86_400_000, "text": "long ago"})
    assert [m["id"] for m in history.last("n", "#a", 3)] == ["a27", "a28", "a29"]
    assert history.older("n", "#a", now - 2000) and [m["id"] for m in history.since("n", "#a", "a28")] == ["a28", "a29"]
    assert [m["id"] for m in history.search("n", "#a", "word 2", 3)] == ["a29", "a28", "a27"]
    history.trim(days=30, each=10)
    assert history.count() == 10 and not history.last("n", "#b", 5)
    assert (tmp_path / "said.db").stat().st_mode & 0o777 == 0o600
    for i in range(3000):
        history.add("n", "#big", {"id": f"b{i}", "time": now + i, "text": "x" * 200})
    history.trim(size=200_000)
    assert history.used() <= 200_000 and history.last("n", "#big", 1)[0]["id"] == "b2999"
    history.forget("n")
    assert history.count() == 0
    history.close()


def test_a_channel_comes_back_with_what_was_in_it(irc):
    network, wire = importlib.import_module("playrax_ext_irc.network"), importlib.import_module("playrax_ext_irc.wire")
    was = [{"id": "a", "who": "mika", "name": "mika", "time": 1000.0, "kind": "text", "text": "before", "mine": False, "likes": []}]
    out = []
    net = network.Network({"id": "n", "name": "Net", "host": "h", "nick": "ann", "channels": ["#play"]}, out.append, lambda *_: None, recall=lambda name: list(was))
    one = net.channels["#play"]
    assert [m["text"] for m in one.messages] == ["before"] and one.time == 1000.0 and one.unread == 0
    net.hear(wire.read("@time=1970-01-01T00:00:01.200Z :mika!m@h PRIVMSG #play :before"))      # said again by a network that remembers
    net._on_privmsg(wire.read("@time=1970-01-01T00:00:01.200Z :mika!m@h PRIVMSG #play :before"), old=True)
    assert len(one.messages) == 2                                                              # the first of these two was new


def test_who_comes_and_goes_is_said_where_wanted(irc, net):
    net.hear_(":sam!s@h JOIN #play")
    assert not [m for m in net.channels["#play"].messages if m["kind"] == "event"]
    net.comings = lambda: True
    net.hear_(":kim!k@h JOIN #play")
    net.hear_(":kim!k@h PART #play")
    net.hear_(":sam!s@h QUIT :bye")
    assert [(m["about"]["what"], m["about"]["name"]) for m in net.channels["#play"].messages if m["kind"] == "event"] == [("joined", "kim"), ("left", "kim"), ("left", "sam")]
    assert net.channels["#play"].unread == 0


def test_words_of_ones_own_name_somebody_too(irc, net):
    assert not net.names_me("who plays chess")
    net.also = lambda: ["chess"]
    assert net.names_me("who plays chess") and not net.names_me("chessboard") and net.names_me("ann?")


def test_what_is_typed_for_the_network(irc, net):
    typed = importlib.import_module("playrax_ext_irc.network").typed
    assert typed("/msg NickServ identify pass word") == "PRIVMSG NickServ :identify pass word"
    assert typed("MODE ann +x\r\nQUIT") == "MODE ann +x  QUIT"
    net.about["perform"] = ["/msg NickServ identify x"]
    net.sent.clear()
    net.hear_(":x 001 ann :again")
    assert net.sent[:2] == ["PRIVMSG NickServ :identify x", "JOIN #play"]


def test_the_channels_of_a_network_are_listed_and_narrowed_down(irc, qapp, manager):
    account = manager.extensions["irc"].instance.account
    network = importlib.import_module("playrax_ext_irc.network")
    sent, got = [], []
    net = account.networks["n"] = network.Network({"id": "n", "name": "Net", "host": "h", "nick": "ann"}, sent.append, lambda what, about: account._told("n", what, about))
    try:
        net.ready, net.can["ELIST"], net._many = True, "CTU", 9000
        assert account.places() == [("n", "Net")]
        account.do("directory", {"words": "", "server": "n"}, got.append)
        account.do("directory", {"words": "lin", "server": "n"}, got.append)
        assert sent == ["LIST >5"]                                     # asked once, however often somebody types
        for raw in (":x 322 ann #rust 40 :The language", ":x 322 ann #linux 900 :Penguins", ":x 322 ann * 3 :hidden", ":x 323 ann :End"):
            net.hear(importlib.import_module("playrax_ext_irc.wire").read(raw))
        assert [r["id"] for r in got[0]["rooms"]] == ["n/#linux", "n/#rust"] and [r["id"] for r in got[1]["rooms"]] == ["n/#linux"]
        account.do("directory", {"words": "nothing", "server": "n"}, got.append)
        assert sent == ["LIST >5"] and not got[2]["rooms"] and "#nothing" in got[2]["note"]
        pages = manager.extensions["chats"].instance.pages            # and the same on a television
        pages._rooms_at(account, "n", "Net")
        assert [r.words for r in pages._rooms_at(account, "n", "Net").rows if r.words.startswith("#")] == ["#linux", "#rust"]
    finally:
        account.networks.pop("n", None)
        account._lists.clear()
        account.chats.pop("n", None)


def test_a_name_in_front_is_shown_as_a_reply(manager):
    manager.require("irc")
    from playrax_ext_irc.network import addressed
    say = lambda i, who, text, at, **more: {"id": i, "who": who, "name": who, "text": text, "time": at, "kind": "text", "answers": None, "html": "", **more}
    some = [say("1", "amigo", "sources?", 1000), say("2", "tofu", "amigo: https://example.org", 2000), say("3", "amigo", "tofu https://example.org/more", 3000),
            say("4", "mega", "note: not a person", 4000), say("5", "mega", "ghost, are you there", 5000)]
    out = addressed(some, {"ghost"}, str.lower)
    assert (out[1]["text"], out[1]["answers"]["text"], out[1]["to"]) == ("https://example.org", "sources?", "amigo")
    assert out[2]["answers"]["id"] == "2", "what they last said, as it was said"
    assert out[3]["text"] == "note: not a person" and "to" not in out[3]
    assert out[4]["to"] == "ghost" and out[4]["answers"] is None, "there, but has said nothing to answer"
    assert some[1]["text"] == "amigo: https://example.org", "what is kept is not changed"
    assert addressed(some, set(), str.lower, "plain") is some
    assert addressed(some, set(), str.lower, "name")[1]["text"] == "amigo: https://example.org"
