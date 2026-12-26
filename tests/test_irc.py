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


