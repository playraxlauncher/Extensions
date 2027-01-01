"""XMPP without a server: what comes in is made up, and what would be sent is written down."""

import base64
import importlib
import json

import pytest

ME, MIKA, ROOM = "ann@example.org", "mika@example.org", "trail@rooms.example.org"


@pytest.fixture(scope="module")
def xmpp(qapp, manager):
    manager.require("xmpp")
    return importlib.import_module("playrax_ext_xmpp")


@pytest.fixture
def stream(xmpp):
    return importlib.import_module("playrax_ext_xmpp.stream")


@pytest.fixture
def client(xmpp, stream):
    """Somebody who is signed in and knows Mika. ``client.hear_`` takes what would come in, ``client.sent`` has what went out."""
    sent, told = [], []
    one = importlib.import_module("playrax_ext_xmpp.client").Client(ME, lambda e: sent.append(stream.words_of(e)), lambda what, about: told.append((what, about)))
    reader = stream.Reader(lambda _a: None, one.hear)
    reader.feed(b"<stream:stream xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams'>")
    one.sent, one.said, one.hear_ = sent, told, lambda raw: reader.feed(raw.encode())
    one.begin(f"{ME}/pc")
    one.hear_(f"<iq type='set' id='r1' from='{ME}'><query xmlns='jabber:iq:roster'><item jid='{MIKA}' name='Mika' subscription='both'/></query></iq>")
    return one


def write(client, text, who=f"{MIKA}/phone", id="a1", more="", kind="chat", to=ME):
    client.hear_(f"<message from='{who}' to='{to}' type='{kind}' id='{id}'><body>{text}</body>{more}</message>")


def said(client, who=MIKA):
    return [(m["name"], m["kind"], m["text"]) for m in client.talks[who].messages]


# ── the stream ───────────────────────────────────────────────────────────────
def test_elements_are_written_the_way_every_server_reads_them(stream):
    one = stream.el("message", stream.CLIENT, None, stream.el("body", stream.CLIENT, "a <b> & \x01c"), stream.el("active", "urn:x"), to='q"\'<', for_="x")
    assert stream.words_of(one) == """<message to='q"&apos;&lt;' for="x"><body>a &lt;b&gt; &amp; c</body><active xmlns="urn:x"/></message>""" or "xmlns=\"urn:x\"" in stream.words_of(one) and "ns0" not in stream.words_of(one)
    heard = []
    reader = stream.Reader(lambda _a: None, heard.append)
    reader.feed(b"<s xmlns='jabber:client'>")
    reader.feed(stream.words_of(one).encode())
    assert heard[0].get("to") == 'q"\'<' and heard[0].findtext(f"{{{stream.CLIENT}}}body") == "a <b> & c"


@pytest.mark.parametrize("raw", [b"<!DOCTYPE x [<!ENTITY a 'b'>]><s>", b"<s><?php x?>", b"<s><a></b>", b"<s>" + b"<a>" * 200, b"</s>"])
def test_what_has_no_place_in_a_stream_ends_it(stream, raw):
    with pytest.raises(stream.Refused):
        stream.Reader(lambda _a: None, lambda _e: None).feed(raw)


def test_the_password_is_proven_and_never_said(stream, monkeypatch):
    """The example of RFC 7677, with the server proving itself as well."""
    monkeypatch.setattr(stream.secrets, "token_urlsafe", lambda _n: "rOprNGfwEbeRWgbNEkqO")
    one = stream.Scram("user", "pencil", "SHA-256")
    assert one.first() == b"n,,n=user,r=rOprNGfwEbeRWgbNEkqO"
    answer = one.second(b"r=rOprNGfwEbeRWgbNEkqO%hvYDpWUa2RaTCAfuxFIlj)hNlF$k0,s=W22ZaJ0SNY7soEsUEjb6gQ==,i=4096")
    assert answer.endswith(b"p=dHzbZapWIk4jUhN+Ute9ytag9zjfMHgsqmmiz7AndVQ=")
    assert one.last(b"v=6rriTRBi23WpRR/wtup+mMhUZUn/dB5nLTJRsjl95G4=") and not one.last(b"v=" + base64.b64encode(bytes(32)))



def test_a_server_cannot_take_somebody_elses_words_or_weaken_the_proof(stream):
    for bad in (b"r=other,s=AAAA,i=4096", b"r=%s,s=AAAA,i=1", b"r=%s,s=AAAA,i=99999999"):
        one = stream.Scram("user", "pencil")
        with pytest.raises(stream.Refused):
            one.second(bad.replace(b"%s", one._nonce.encode() + b"x"))


def test_nothing_is_said_where_there_is_no_encryption(stream):
    one = stream.Stream.__new__(stream.Stream)
    one._safe, one._in = False, False
    with pytest.raises(stream.Refused, match="open"):
        one._features(stream.el("features", stream.STREAMS, None, stream.el("mechanisms", stream.SASL, None, stream.el("mechanism", stream.SASL, "PLAIN"))))


# ── who is there, and what they write ────────────────────────────────────────
def test_who_is_there(client):
    client.hear_(f"<presence from='{MIKA}/phone'><status>Portal 2</status></presence>")
    client.hear_(f"<presence from='{MIKA}/pc'><show>away</show></presence>")
    assert client.talks[MIKA].state == "online" and client.talks[MIKA].note == "Portal 2"
    client.hear_(f"<presence from='{MIKA}/phone' type='unavailable'/>")
    assert client.talks[MIKA].state == "unavailable"


def test_only_ones_own_server_changes_who_somebody_knows(client):
    client.hear_(f"<iq type='set' id='x' from='evil@elsewhere.example'><query xmlns='jabber:iq:roster'><item jid='{MIKA}' subscription='remove'/></query></iq>")
    assert client.talks[MIKA].known


def test_a_message_is_there_once(client):
    write(client, "hey &lt;b&gt;")
    write(client, "hey &lt;b&gt;")
    assert said(client) == [("Mika", "text", "hey <b>")] and client.talks[MIKA].unread == 1
    client.seen(client.talks[MIKA], say=True)
    assert client.talks[MIKA].unread == 0 and "displayed" in client.sent[-1]


def test_what_another_device_sent_is_believed_from_ones_own_server_only(client):
    inside = f"<sent xmlns='urn:xmpp:carbons:2'><forwarded xmlns='urn:xmpp:forward:0'><message xmlns='jabber:client' from='{ME}/phone' to='{MIKA}' type='chat' id='z1'><body>from the phone</body></message></forwarded></sent>"
    client.hear_(f"<message from='evil@elsewhere.example' to='{ME}'>{inside}</message>")
    assert not client.talks[MIKA].messages
    client.hear_(f"<message from='{ME}' to='{ME}'>{inside}</message>")
    assert said(client) == [("ann", "text", "from the phone")] and client.talks[MIKA].messages[0]["mine"] and client.talks[MIKA].unread == 0


def test_nobody_changes_or_deletes_what_somebody_else_wrote(client):
    write(client, "mine", id="m1")
    for more in ("<replace xmlns='urn:xmpp:message-correct:0' id='m1'/>", "<retract xmlns='urn:xmpp:message-retract:1' id='m1'/>"):
        write(client, "changed", who="evil@elsewhere.example/x", id="e1", more=more)
    assert said(client) == [("Mika", "text", "mine")]
    write(client, "better", id="m2", more="<replace xmlns='urn:xmpp:message-correct:0' id='m1'/>")
    assert said(client) == [("Mika", "text", "better")] and client.talks[MIKA].messages[0]["edited"]


def test_an_answer_does_not_say_again_what_it_answers(client):
    write(client, "first", id="m1")
    write(client, "&gt; first\nyes", id="m2", more="<reply xmlns='urn:xmpp:reply:0' id='m1'/><fallback xmlns='urn:xmpp:fallback:0' for='urn:xmpp:reply:0'><body start='0' end='8'/></fallback>")
    m = client.talks[MIKA].messages[-1]
    assert m["text"] == "yes" and m["answers"]["text"] == "first"
    client.say(client.talks[MIKA], "no", answers=m["id"])
    assert "&gt; yes\nno" in client.sent[-1] and 'end="6"' in client.sent[-1]


def test_signs_are_the_ones_somebody_has_now(client):
    write(client, "x", id="m1")
    for signs in ("👍❤", "👍"):
        client.hear_(f"<message from='{MIKA}/phone' type='chat' id='l'><reactions xmlns='urn:xmpp:reactions:0' id='m1'>{''.join(f'<reaction>{s}</reaction>' for s in signs)}</reactions></message>")
    assert [(like["key"], like["count"]) for like in client.talks[MIKA].messages[0]["likes"]] == [("👍", 1)]


def test_what_is_encrypted_another_way_is_said_to_be(client):
    write(client, "I sent you an OMEMO encrypted message", more="<encrypted xmlns='eu.siacs.conversations.axolotl'/>")
    m = client.talks[MIKA].messages[0]
    assert m["kind"] == "locked" and m["why"] == "omemo" and not m["text"]


@pytest.mark.parametrize("url, kind, away", [("https://upload.example.org/a/cat.png", "image", False), ("https://spy.example/cat.png", "image", True), ("https://example.org.evil.example/v.mp4", "video", True), ("https://upload.example.org/x.zip", "file", False)])
def test_files_from_elsewhere_are_not_fetched_by_themselves(client, url, kind, away):
    write(client, url, more=f"<x xmlns='jabber:x:oob'><url>{url}</url></x>")
    m = client.talks[MIKA].messages[0]
    assert (m["kind"], m["file"]["away"]) == (kind, away)


def test_history_is_only_taken_from_whom_it_was_asked(client):
    client.remembers = True
    client.earlier(client.talks[MIKA])
    query = client.sent[-1].split('queryid="')[1].split('"')[0]
    result = f"<result xmlns='urn:xmpp:mam:2' queryid='{query}' id='s1'><forwarded xmlns='urn:xmpp:forward:0'><delay xmlns='urn:xmpp:delay' stamp='2026-12-24T10:00:00Z'/><message xmlns='jabber:client' from='{MIKA}/x' to='{ME}' type='chat' id='o1'><body>old</body></message></forwarded></result>"
    client.hear_(f"<message from='evil@elsewhere.example'>{result}</message>")
    assert not client.talks[MIKA].messages
    client.hear_(f"<message from='{ME}'>{result}</message>")
    assert said(client) == [("Mika", "text", "old")] and client.talks[MIKA].unread == 0


# ── rooms ────────────────────────────────────────────────────────────────────
def enter(client, *others):
    client.enter(ROOM, "ann")
    for nick in others:
        client.hear_(f"<presence from='{ROOM}/{nick}'><x xmlns='http://jabber.org/protocol/muc#user'><item affiliation='member' role='participant'/></x></presence>")
    client.hear_(f"<presence from='{ROOM}/ann'><x xmlns='http://jabber.org/protocol/muc#user'><item affiliation='owner' role='moderator'/><status code='110'/></x></presence>")
    return client.talks[ROOM]


def test_a_room(client):
    room = enter(client, "mika")
    assert room.there and room.people["ann"]["level"] == 100 and set(room.people) == {"ann", "mika"}
    client.hear_(f"<presence from='{ROOM}'><x xmlns='vcard-temp:x:update'><photo>abc</photo></x></presence>")
    assert room.face == "abc" and len(room.people) == 2
    write(client, "ann, up for it?", who=f"{ROOM}/mika", kind="groupchat", id="g1")
    write(client, "annika is here", who=f"{ROOM}/mika", kind="groupchat", id="g2")
    assert (room.unread, room.mentions) == (2, 1)
    client.say(room, "always")
    own = room.messages[-1]
    assert own["status"] == "sending"
    write(client, "always", who=f"{ROOM}/ann", kind="groupchat", id=own["own"], more=f"<stanza-id xmlns='urn:xmpp:sid:0' by='{ROOM}' id='srv1'/>")
    assert [m["text"] for m in room.messages].count("always") == 1 and own["status"] == "" and own["id"] == "srv1"


def test_a_name_that_is_taken_in_a_room_is_changed_a_little(client):
    client.enter(ROOM, "ann")
    client.hear_(f"<presence from='{ROOM}/ann' type='error'><error type='cancel'><conflict xmlns='urn:ietf:params:xml:ns:xmpp-stanzas'/></error></presence>")
    assert f'to="{ROOM}/ann_"' in client.sent[-1]


def test_an_invitation_is_asked_about_and_not_followed(client):
    client.hear_(f"<message from='{MIKA}/x' to='{ME}'><x xmlns='jabber:x:conference' jid='{ROOM}'/></message>")
    assert client.talks[ROOM].asked_by == MIKA and not any(f'to="{ROOM}' in s and s.startswith("<presence") for s in client.sent)


# ── the account ──────────────────────────────────────────────────────────────
def test_the_account_is_kept_only_once_it_has_worked(xmpp, manager, monkeypatch):
    account = manager.extensions["xmpp"].instance.account
    monkeypatch.setattr(account, "_connect", lambda _about: None)
    account.enter("not an address", "x")
    assert account.wrong and not account.kept
    account.enter("Ann@Example.org", "pw")
    assert not account.kept
    account._stream = stream = object()
    client = importlib.import_module("playrax_ext_xmpp.client").Client(ME, lambda _e: None, account._told)
    account.client = client
    account._is_in(stream, f"{ME}/x")
    file = account.api.data_dir / "account.json"
    assert file.stat().st_mode & 0o777 == 0o600 and json.loads(file.read_text())["address"] == ME and account.how == "on"
    account._stream = None
    seen = []
    monkeypatch.setattr(account, "_connect", lambda about: (seen.append(about["address"]), account.is_("offline" if account._tries and not account._new else "starting")))
    account.refresh()
    assert seen == [ME] and account.on, "the chats are to stay where they are while it asks again"
    account.sign_out()
    assert not file.exists() and account.how == "none"


# ── rooms there are ──────────────────────────────────────────────────────────
def _answer(client, inside: str, who: str, kind: str = "result") -> None:
    """Answer the question that was asked last."""
    import re
    id = re.findall(r'id="(q[^"]+)"', client.sent[-1])[-1]
    client.hear_(f"<iq type='{kind}' id='{id}' from='{who}'>{inside}</iq>")


def test_the_rooms_of_another_server_are_found(client):
    got = []
    client.browse("other.example", got.append, got.append)
    _answer(client, "<query xmlns='http://jabber.org/protocol/disco#items'><item jid='upload.other.example'/><item jid='muc.other.example'/></query>", "other.example")
    _answer(client, "<query xmlns='http://jabber.org/protocol/disco#info'><identity category='store' type='file'/></query>", "upload.other.example")
    _answer(client, "<query xmlns='http://jabber.org/protocol/disco#info'><identity category='conference' type='text'/></query>", "muc.other.example")
    _answer(client, "<query xmlns='http://jabber.org/protocol/disco#items'><item jid='cats@muc.other.example' name='Cats'/></query>", "muc.other.example")
    assert got == [[("cats@muc.other.example", "Cats")]]


def test_all_public_rooms_are_searched(client):
    got = []
    client.search("linux", got.append, got.append)
    assert 'to="api@search.jabber.network"' in client.sent[-1] and ">linux<" in client.sent[-1]
    _answer(client, "<result xmlns='urn:xmpp:channel-search:0:search'><item address='linux@muc.a.org'><name>Linux</name><nusers>42</nusers><description>Help</description></item></result>", "api@search.jabber.network")
    assert got == [[{"address": "linux@muc.a.org", "name": "Linux", "people": 42, "topic": "Help"}]]


def test_each_room_is_asked_how_many_are_in_it(client):
    got = []
    finish = client.look_round([("a@muc.a.org", "A"), ("b@muc.a.org", ""), ("c@muc.a.org", "C")], got.append, at_once=1)
    _answer(client, "<query xmlns='http://jabber.org/protocol/disco#info'><feature var='muc_persistent'/><x xmlns='jabber:x:data' type='result'>"
                    "<field var='muc#roominfo_occupants'><value>7</value></field></x></query>", "a@muc.a.org")
    _answer(client, "<error type='cancel'/>", "b@muc.a.org", "error")
    assert not got                                          # one has not answered yet
    finish()
    finish()
    assert len(got) == 1
    assert [(r["address"], r["people"]) for r in got[0]] == [("a@muc.a.org", 7), ("b@muc.a.org", None), ("c@muc.a.org", None)]
    assert got[0][0]["kinds"] == {"muc_persistent"}


# ── making an account ────────────────────────────────────────────────────────
def test_what_a_server_asks_for_is_read_and_answered(xmpp, stream):
    signup = importlib.import_module("playrax_ext_xmpp.signup")
    plain = signup.read(stream.el("query", "jabber:iq:register", None, stream.el("instructions", "jabber:iq:register", "Pick"), stream.el("username", "jabber:iq:register"), stream.el("password", "jabber:iq:register")))
    assert plain["can"] and not plain["data"] and [f["var"] for f in plain["fields"]] == ["username", "password"]
    assert "<username>ann</username><password>pw</password>" in stream.words_of(signup.filled(plain, {"username": "ann", "password": "pw"}))
    heard = []
    reader = stream.Reader(lambda _a: None, heard.append)
    reader.feed(b"<s xmlns='jabber:client'>")
    reader.feed(b"<query xmlns='jabber:iq:register'><data xmlns='urn:xmpp:bob' cid='sha1+x@bob.xmpp.org' type='image/png'>aGVsbG8=</data><x xmlns='jabber:x:data' type='form'><field var='FORM_TYPE' type='hidden'><value>urn:xmpp:captcha</value></field>"
                b"<field var='username' type='text-single'><required/></field><field var='password' type='text-private'><required/></field>"
                b"<field var='ocr' label='Read this'><media xmlns='urn:xmpp:media-element'><uri type='image/png'>cid:sha1+x@bob.xmpp.org</uri></media><required/></field></x></query>")
    form = signup.read(heard[0])
    assert form["can"] and form["fields"][-1]["picture"] == b"hello"
    sent = stream.words_of(signup.filled(form, {"username": "ann", "password": "pw", "ocr": "1234"}))
    assert 'type="submit"' in sent and "urn:xmpp:captcha" in sent and "<value>1234</value>" in sent
    listed = signup.servers([{"jid": "b.org", "category": "B", "registrationWebPage": {"en": "https://b.org/new"}}, {"jid": "a.org", "category": "A", "inBandRegistration": True}, {"jid": "a.org", "category": "A", "inBandRegistration": True}, {"jid": "no.org", "category": "B"},
                             {"jid": "bad.org", "category": "B", "registrationWebPage": {"en": "file:///etc/passwd"}}])
    assert [(s["at"], s["page"]) for s in listed] == [("a.org", ""), ("b.org", "https://b.org/new")]


def test_an_account_is_made_over_an_encrypted_connection(xmpp, stream, tmp_path):
    """Against a socket that says the least a server has to, with a certificate of its own for localhost."""
    import shutil
    import socket
    import ssl
    import subprocess
    import threading
    if shutil.which("openssl") is None:
        pytest.skip("no openssl to make a certificate with")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost", "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    server = socket.create_server(("127.0.0.1", 0))
    got = []

    def serve():
        wire, _a = server.accept()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert, key)
        wire = context.wrap_socket(wire, server_side=True)
        heard = b""

        def wait(for_: bytes):
            nonlocal heard
            while for_ not in heard:
                some = wire.recv(4096)
                assert some
                heard += some
            got.append(heard)
            heard = b""
        wait(b"<stream:stream")
        wire.sendall(b"<stream:stream xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams'><stream:features><register xmlns='http://jabber.org/features/iq-register'/></stream:features>")
        wait(b"</iq>")
        wire.sendall(b"<iq type='result' id='reg'><query xmlns='jabber:iq:register'><username/><password/></query></iq>")
        wait(b"</iq>")
        wire.sendall(b"<iq type='result' id='reg-set'/>")
        wire.recv(4096)
    threading.Thread(target=serve, daemon=True).start()
    said, happened = [], threading.Event()

    def told(what, more):
        said.append(what)
        happened.set()
    one = stream.Stream("", "localhost", "", [("127.0.0.1", server.getsockname()[1], True)], ready=lambda _f: None, heard=lambda _e: None, ended=lambda why: None, trust=str(cert), signs_up=told)
    try:
        assert happened.wait(5) and said == ["form"]
        happened.clear()
        one.answer(stream.el("query", "jabber:iq:register", None, stream.el("username", "jabber:iq:register", "ann"), stream.el("password", "jabber:iq:register", "pw secret")))
        assert happened.wait(5) and said == ["form", "made"]
        assert b"<username>ann</username>" in got[-1] and not any(b"<auth" in g for g in got)
    finally:
        one.close()
        server.close()


def test_whoever_is_only_on_their_way_in_has_no_account_yet(xmpp, manager, monkeypatch):
    """While the password was being checked the page went over to the chats, as if it had worked, and came back."""
    account = next(a for a in manager.extensions["chats"].instance.hub.accounts if a.id == "xmpp")
    hub = manager.extensions["chats"].instance.hub
    monkeypatch.setattr(account, "how", "starting")
    monkeypatch.setattr(type(account), "kept", property(lambda _s: {}))
    assert account.nobody and account not in hub.services
    monkeypatch.setattr(type(account), "kept", property(lambda _s: {"address": "ann@example.org"}))
    assert not account.nobody and account in hub.services, "somebody who is signed in is there from the beginning"

