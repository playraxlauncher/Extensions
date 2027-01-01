"""Matrix without a server: what it is made of, how its page and Playrax talk, what is made of what it says, and that nothing gets out.

``PLAYRAX_MATRIX=http://127.0.0.1:8008`` tries it for real as well, on a homeserver where anybody can register: see :file:`matrix_real.py`.
"""

import hashlib
import importlib
import json
import os
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QLabel

HERE = Path(__file__).parent


def until(qapp, what, seconds=10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        if what():
            return True
        time.sleep(0.005)
    return bool(what())


@pytest.fixture(scope="module")
def matrix(qapp, manager):
    manager.require("matrix")
    return importlib.import_module("playrax_ext_matrix")


@pytest.fixture
def account(matrix, manager):
    """The account as Playrax has it, with a page that only writes down what it is asked for."""
    one = manager.extensions["matrix"].instance.account
    one.asked, one.answers = [], {}

    def ask(what, about=None, *, done=None, failed=None):
        one.asked.append((what, about or {}))
        answer = one.answers.get(what)
        if isinstance(answer, Exception):
            failed(answer)
        elif answer is not None and done is not None:
            done(answer)
    was, one.engine.ask, one.engine.ready = one.engine.ask, ask, True
    one._said({"what": "how", "how": "on"})
    one._said({"what": "me", "me": {"id": "@swift:x", "name": "Swift", "picture": "", "calls": True}})
    yield one
    one.engine.ready = False
    one._out("")
    one.engine.ask = was
    one.api.config.reset()


# ── what it is made of ───────────────────────────────────────────────────────
def test_every_part_is_from_its_publisher_and_has_a_sum(matrix):
    parts = importlib.import_module("playrax_ext_matrix.parts")
    assert len({p.name for p in parts.PARTS}) == len(parts.PARTS)
    for p in parts.PARTS:
        assert p.address.startswith("https://registry.npmjs.org/") and len(p.sha256) == 64 and int(p.sha256, 16) and p.size > 0
    names = {p.name for p in parts.PARTS}
    for file in [*parts.MODULES.values(), *(f for f, _n in parts.FOR_NODE.values())]:
        assert any(file.startswith(n + "/") for n in names), file


def test_a_part_is_there_whole_or_not_at_all_and_nothing_else_is_given_out(matrix, tmp_path):
    parts = importlib.import_module("playrax_ext_matrix.parts")
    (tmp_path / "secret").write_text("x")
    one = next(p for p in parts.PARTS if p.name == "events")
    inside = tmp_path / "package"
    inside.mkdir()
    (inside / "package.json").write_text("{}")
    (inside / "events.js").write_text("1")
    with tarfile.open(tmp_path / "a.tgz", "w:gz") as tar:
        tar.add(inside, "package")
    kept = parts.Parts(tmp_path / "parts")
    assert one in kept.missing and not kept.there
    kept.folder.mkdir()
    kept.unpack(tmp_path / "a.tgz", one)
    assert one not in kept.missing and kept.file("events/events.js") and kept.file("events/events")
    assert kept.file("events/../../secret") is None and kept.file("nothing/of/ours.js") is None


def test_only_whoever_has_the_key_is_answered(matrix, tmp_path):
    server_ = importlib.import_module("playrax_ext_matrix.server")
    parts = importlib.import_module("playrax_ext_matrix.parts")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "a.js").write_text("export {}")
    (tmp_path / "private").write_text("no")
    heard = []
    server = server_.Server(parts.Parts(tmp_path / "parts"), tmp_path / "web", heard.append, tmp_path / "room")
    server.start()
    try:
        def code(url, data=None):
            try:
                return urllib.request.urlopen(urllib.request.Request(url, data), timeout=5).status
            except urllib.error.HTTPError as exc:
                return exc.code
        root = server.address.rsplit("/", 1)[0]
        assert server.address.startswith("http://127.0.0.1:") and code(f"{server.address}/web/a.js") == 200
        assert code(f"{root}/wrong/web/a.js") == 404 and code(f"{root}/web/a.js") == 404 and code(f"{server.address}/web/../private") == 404 and code(f"{server.address}/web/%2e%2e/private") == 404
        assert code(f"{server.address}/said", b'{"what": "ready"}') == 200 and heard == [{"what": "ready"}]
        assert code(f"{root}/wrong/said", b"{}") == 404 and len(heard) == 1
        assert code(f"{server.address}/file/abc.png", b"data") == 200 and (tmp_path / "room/abc.png").read_bytes() == b"data"
        assert code(f"{server.address}/file/..%2fout", b"data") == 500 and not (tmp_path / "out").exists()
        offered = server.offer(tmp_path / "private")
        assert code(offered) == 200 and code(offered) == 404          # once
    finally:
        server.stop()


# ── what is kept ─────────────────────────────────────────────────────────────
def test_the_sign_in_is_for_nobody_else_to_read_and_goes_with_signing_out(matrix, tmp_path):
    engine = importlib.import_module("playrax_ext_matrix.engine")
    one = engine.Engine(tmp_path, tmp_path / "cache", importlib.import_module("playrax_ext_matrix.parts").Parts(tmp_path / "parts"))
    try:
        came = []
        one.said.connect(came.append)
        one._heard({"what": "session", "session": {"access": "secret", "user": "@a:x"}})
        file = tmp_path / engine.SESSION
        assert file.stat().st_mode & 0o777 == 0o600 and one.session["user"] == "@a:x"
        one._heard({"what": "session", "session": None})
        assert not file.exists() and one.session is None
        assert one.room.stat().st_mode & 0o777 == 0o700
    finally:
        one.close()
    assert not one.room.exists()


def test_what_was_decrypted_is_not_kept_on_the_disk_and_faces_are(account, tmp_path, chats=None):
    model = importlib.import_module("playrax_ext_chats")
    secret = model.Message("$1", file={"name": "a.png", "size": 5})
    chat = model.Chat("!r:x", account=account)
    account.answers["file"] = True
    (account.engine.room / account._name(secret, False)).write_bytes(b"12345")
    account.file(chat, secret)
    assert account.file(chat, secret).startswith(str(account.engine.room))
    name = "f" + hashlib.sha1(b"mxc://x/1").hexdigest()
    (account.engine.room / name).write_bytes(b"face")
    account.answers["picture"] = True
    account.picture("mxc://x/1")
    assert account.picture("mxc://x/1") == str(account.faces / name)
    assert account.picture("https://elsewhere.example/a.png") == ""     # whoever has that would see who looks at it


# ── what the page says ───────────────────────────────────────────────────────
def test_rooms_come_change_and_go(account):
    account._said({"what": "rooms", "whole": True, "changed": [{"id": "!a:x", "name": "A", "kind": "person", "with": "@m:x", "nonsense": 1}], "gone": []})
    assert account.chats["!a:x"].with_ == "@m:x" and account.chats["!a:x"].account is account
    account._said({"what": "rooms", "changed": [{"id": "!b:x", "name": "B"}], "gone": ["!a:x"]})
    assert list(account.chats) == ["!b:x"]


def test_being_signed_out_from_elsewhere_leaves_nothing(account):
    account._said({"what": "rooms", "whole": True, "changed": [{"id": "!a:x"}], "gone": []})
    account._said({"what": "how", "how": "none", "why": "out"})
    assert account.how == "none" and not account.chats and account.why == "out" and not account.me.id


@pytest.mark.parametrize("trust, compare, first", [({"how": "new"}, "", "new"), ({"how": "prove"}, "", "prove"), ({"how": "good", "recovery": False}, "", "rekey"), ({"how": "good", "recovery": True}, "", None), ({"how": "good", "recovery": True}, "asked", "asked"), ({"how": "prove"}, "compare", "compare")])
def test_what_somebody_has_to_do_comes_one_after_the_other(account, trust, compare, first):
    account._said({"what": "trust", "trust": trust})
    account._said({"what": "compare", "how": compare, "signs": [["🎁", "Gift"]] * 7, "numbers": [], "name": "Mika", "self": False, "device": "D"})
    some = account.asks()
    assert [a.id for a in some] == ([first] if first else [])
    if some and some[0].rows is not None:
        assert some[0].rows()                            # and there is a way to do it with a controller


def test_a_new_key_is_shown_and_the_dialog_stays_until_it_was_kept(account, qapp):
    security = importlib.import_module("playrax_ext_matrix.security")
    key = "EsTd EREb Nipx VSda u1Tn VP3U qUHs ZEZY 3S3V bywt 11d8 GMq3"
    account.answers["trust.begin"] = {"key": key}
    sheet = security.Begin(account)
    sheet._go()
    assert any(one.text() == key for one in sheet.findChildren(QLabel))
    done = [b for b in sheet.findChildren(type(sheet.go)) if not b.isHidden() and b is not sheet.go][-1]
    assert not done.isEnabled()
    sheet.deleteLater()


def test_a_password_is_asked_for_when_the_server_wants_it(account):
    security, engine = importlib.import_module("playrax_ext_matrix.security"), importlib.import_module("playrax_ext_matrix.engine")
    account.answers["trust.begin"] = engine.Wrong("password")
    sheet = security.Begin(account)
    sheet._go()
    assert not sheet.asks.isHidden() and sheet.go.isEnabled()
    sheet.deleteLater()


def test_who_is_speaking_is_known_by_whose_sound_it_is(account):
    people = [{"id": "@swift:x", "name": "Swift", "heard": ["s1"]}, {"id": "@mika:x", "name": "Mika", "heard": ["m1", "@mika:x:PHONE"]}, {"id": "@tobi:x", "name": "Tobi", "heard": ["t1"]}]
    account._said({"what": "call", "call": {"room": "!r:x", "there": True, "mic": True, "people": people}})
    account._said({"what": "speaking", "who": ["", "@mika:x:PHONE"]})
    assert account.speaking == {"Swift", "Mika"}
    account.call.mic = False
    account._said({"what": "speaking", "who": ["", "?"]})
    assert account.speaking == set()                     # a microphone that is off, and somebody nobody knows
    account._said({"what": "call", "call": {"room": "!r:x", "there": True, "mic": True, "people": people[:2]}})
    account._said({"what": "speaking", "who": ["?"]})
    assert account.speaking == {"Mika"}                  # there is nobody else it could be
    account._said({"what": "call", "call": {"room": ""}})
    assert not account.speaking and not account.call.room


def test_links_lead_where_they_say(account):
    link = account.link("#games:example.org", "$abc")
    assert account.target(link) == "#games:example.org" and account.target("matrix:u/mika:x") == "@mika:x" and account.target("https://example.org/#/x") == ""


# ── the page itself, in the browser ──────────────────────────────────────────
@pytest.fixture(scope="module")
def run(qapp, matrix, tmp_path_factory):
    """Runs a line of script with parts of the page that need nothing fetched, and has its answer."""
    pytest.importorskip("PySide6.QtWebEngineCore")
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    server_ = importlib.import_module("playrax_ext_matrix.server")
    parts = importlib.import_module("playrax_ext_matrix.parts")
    said = []
    server = server_.Server(parts.Parts(tmp_path_factory.mktemp("parts")), Path(matrix.__file__).parent / "web", said.append, tmp_path_factory.mktemp("room"))
    server.start()
    profile = QWebEngineProfile()
    page = QWebEnginePage(profile)
    loaded = []
    page.loadFinished.connect(loaded.append)
    page.setHtml("<!doctype html><title>x</title>", QUrl(server_.ORIGIN + "/"))
    assert until(qapp, lambda: loaded)

    def ask(module: str, line: str):
        said.clear()
        page.runJavaScript(f"import('{server.address}/web/{module}').then(async (m) => ({line})).then((v) => ({{ v }}), (e) => ({{ e: String(e) }})).then((a) => fetch('{server.address}/said', {{ method: 'POST', body: JSON.stringify(a) }}))")
        assert until(qapp, lambda: said), "no answer"
        assert "e" not in said[0], said[0]
        return said[0].get("v")
    yield ask
    page.deleteLater()
    until(qapp, lambda: False, 0.05)
    server.stop()


BAD = {
    "<script>x()</script>fine": "fine", "<b onclick=x()>bold</b>": "<b>bold</b>", '<a href="javascript:x()">a</a>': "a", '<a href="file:///etc/passwd">a</a>': "a", '<img src="https://spy.example/1.png" alt="cat">': "cat", "<style>*{}</style><i>i</i>": "<i>i</i>",
    "<mx-reply>quote</mx-reply>answer": "answer", '<span style="font-size:900px">big</span>': "big", "<svg><script>x</script></svg>ok": "ok", "a &lt;b&gt; c": "a &lt;b&gt; c", '<a href="https://a.example/?q=&quot;x">l</a>': '<a href="https://a.example/?q=%22x">l</a>', "see https://a.example/b.": 'see <a href="https://a.example/b">https://a.example/b</a>.',
}


def test_what_others_write_is_made_harmless(run):
    assert run("words.js", f"{json.dumps(list(BAD))}.map(m.html)") == list(BAD.values())
    assert len(run("words.js", "m.html('<div>'.repeat(5000) + 'x')")) < 5000


def test_what_was_sent_wrong_is_no_message(run):
    odd = [["m.room.message", {}], ["m.room.message", {"msgtype": 7}], ["m.room.message", {"msgtype": "m.text", "body": {"a": 1}}], ["m.room.message", {"msgtype": "m.image", "body": "a", "info": {"w": "x", "size": -1}}], ["org.matrix.msc3381.poll.start", {}], ["m.room.topic", {}]]
    got = run("words.js", f"{json.dumps(odd)}.map(([t, c]) => m.written(t, c, null))")
    assert got[0] is got[1] is got[4] is got[5] is None and got[2]["text"] == "" and got[3]["file"]["wide"] == got[3]["file"]["size"] == 0


def test_files_are_encrypted_and_a_changed_one_is_not_opened(run):
    line = "(await (async () => { const data = new TextEncoder().encode('secret'); const { hidden, file } = await m.encrypt(data); const open = new TextDecoder().decode(await m.decrypt(hidden, file)); const other = new Uint8Array(hidden.slice(0)); other[0] ^= 1; let kept = false; try { await m.decrypt(other.buffer, file); } catch (e) { kept = e.kind; } return { open, kept, same: new TextDecoder().decode(hidden) === 'secret', v: file.v, alg: file.key.alg, iv: file.iv.length }; })())"
    assert run("media.js", line) == {"open": "secret", "kept": "changed", "same": False, "v": "v2", "alg": "A256CTR", "iv": 22}


@pytest.mark.skipif(not os.environ.get("PLAYRAX_MATRIX"), reason="needs a homeserver")
@pytest.mark.parametrize("what", ["talk", "rooms", "again", "call"])
def test_for_real(what):
    done = subprocess.run([sys.executable, str(HERE / "matrix_real.py"), what], capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0 and "WRONG" not in done.stdout and "FAILED" not in done.stdout, done.stdout[-3000:]


def test_a_face_arrives_although_the_cache_was_emptied(manager, qapp, monkeypatch):
    """The folder had gone, no face could be written any more, and none was shown until Playrax was restarted."""
    import shutil
    manager.require("matrix")
    account = next(a for a in manager.extensions["chats"].instance.hub.accounts if a.id == "matrix")
    asked = []
    monkeypatch.setattr(account.engine, "ready", True, raising=False)
    monkeypatch.setattr(account.engine, "ask", lambda what, about=None, done=None, failed=None: asked.append((about["name"], done)))
    account.engine.room.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(account.faces, ignore_errors=True)
    assert account.picture("mxc://x/one") == ""
    name, done = asked[0]
    (account.engine.room / name).write_bytes(b"face")
    done(None)
    file = account.picture("mxc://x/one")
    assert file and open(file, "rb").read() == b"face"
    account._none.add("fzz")
    manager.events.emit("cache_cleared")
    assert not account._there.get(name) and "fzz" not in account._none


# ── signing in ───────────────────────────────────────────────────────────────
def test_nothing_is_tried_before_both_boxes_are_filled(account, qapp, monkeypatch):
    """"Next" went on with nothing typed in, and looked as if somebody was being signed in."""
    import importlib
    signin = importlib.import_module("playrax_ext_matrix.signin")
    monkeypatch.setattr(signin, "browser", lambda: True)
    asked = []
    monkeypatch.setattr(account, "have", lambda good, _bad: good())
    monkeypatch.setattr(account, "ask", lambda what, about=None, *_a: asked.append((what, about)))
    page = signin.SignIn(account)
    assert page.server.text() == "matrix.org" and not page.user.text() and not page._go.isEnabled()
    page._go.click()
    page.user.returnPressed.emit()
    page.server.returnPressed.emit()
    assert not asked and page.way.step == "server"
    page.user.setText("ann")
    assert page._go.isEnabled()
    page.server.clear()
    assert not page._go.isEnabled()
    page.server.setText("example.org")
    page._go.click()
    assert asked == [("look", {"server": "example.org"})] and page.way.step == "looks", "the server is asked how it does it, and nobody is signed in by that"
    page.way.found = {"name": "example.org", "at": "x", "password": True, "web": False, "makes": False}
    page.way.to("enter")
    assert not page._go.isEnabled()
    page.password.setText("secret")
    page._go.click()
    assert asked[-1][0] == "enter" and asked[-1][1]["user"] == "ann" and asked[-1][1]["password"] == "secret"
    page.deleteLater()


def test_a_whole_address_goes_into_both_boxes(account, monkeypatch):
    import importlib
    signin = importlib.import_module("playrax_ext_matrix.signin")
    assert signin.apart("@ann:example.org") == ("ann", "example.org") and signin.apart("ann:example.org:8448") == ("ann", "example.org:8448")
    assert signin.apart("ann") is None and signin.apart("https://example.org") is None and signin.apart("@ann") is None
    monkeypatch.setattr(signin, "browser", lambda: True)
    page = signin.SignIn(account)
    page.user.setText("@ann:example.org")
    page.user.editingFinished.emit()
    assert (page.user.text(), page.server.text()) == ("ann", "example.org")
    page.deleteLater()


def test_the_sign_in_stays_while_what_it_needs_is_fetched(account, manager, monkeypatch):
    """The first time, the page was made anew in the middle of it: whoever had pressed "Next" was back where they had begun."""
    import importlib
    chats, signin = importlib.import_module("playrax_ext_chats"), importlib.import_module("playrax_ext_matrix.signin")
    monkeypatch.setattr(signin, "browser", lambda: True)
    monkeypatch.setattr(account, "how", "none")
    page = chats.Accounts(manager.extensions["chats"].instance)
    page._to(account.id)
    form = page.findChild(signin.SignIn)
    form.user.setText("ann")
    for how in ("getting", "none"):
        monkeypatch.setattr(account, "how", how)
        page.refresh()
        assert page.rows.itemAt(1).widget() is form and form.user.text() == "ann", how
    page.deleteLater()

