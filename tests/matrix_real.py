"""Two people and a homeserver: the page Matrix runs in, tried against a real server and, for calls, a real LiveKit.

Never against anybody's own account. It wants a homeserver of one's own where anybody can register without being asked for more::

    PLAYRAX_MATRIX=http://127.0.0.1:8008 python3 tests/matrix_real.py talk past still rooms again call

``call`` needs Synapse with ``matrix_rtc`` and lk-jwt-service set up, and looks at LiveKit itself when it is told the way:
``LIVEKIT=http://127.0.0.1:7880 LIVEKIT_KEY=… LIVEKIT_SECRET=…``. ``PLAYRAX_MATRIX_PARTS`` is a folder to keep the parts in.
Microphone and camera are made up by the browser.
"""

import atexit
import base64
import hashlib
import hmac
import json
import math
import os
import secrets
import shutil
import struct
import sys
import tempfile
import time
import types
import urllib.request
import wave
from pathlib import Path

HOME = tempfile.mkdtemp(prefix="playrax-matrix-real-")
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
os.environ.update(PLAYRAX_HOME=HOME, XDG_CACHE_HOME=f"{HOME}/.cache", PLAYRAX_SILENT="1", QT_QPA_PLATFORM="offscreen", DBUS_SESSION_BUS_ADDRESS=f"unix:path={HOME}/none",
                  QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --mute-audio --use-fake-device-for-media-stream --use-fake-ui-for-media-stream")
with wave.open(f"{HOME}/talk.wav", "wb") as _talk:                          # what everybody says: in syllables and with pauses, or it is taken for a noise and left out
    _talk.setparams((1, 2, 48000, 0, "NONE", ""))
    _talk.writeframes(b"".join(struct.pack("<h", round(8000 * (i < 96000) * (0.55 + 0.45 * math.sin(math.tau * i / 12000)) * sum(math.sin(math.tau * 150 * k * i / 48000) / k for k in (1, 2, 3, 5)))) for i in range(144000)))
os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] += f" --use-file-for-fake-audio-capture={HOME}/talk.wav"
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, os.environ.get("PLAYRAX_SRC") or str(REPO.parent / "Playrax" / "src"))

from PySide6.QtCore import QEventLoop, QTimer                               # noqa: E402
from PySide6.QtGui import QImage                                            # noqa: E402
from PySide6.QtWidgets import QApplication                                  # noqa: E402

SERVER, PASSWORD = os.environ.get("PLAYRAX_MATRIX", ""), "correct horse battery"
app = QApplication([])
_package = types.ModuleType("matrix_real_ext")
_package.__path__ = [str(REPO / "extensions" / "matrix")]
sys.modules["matrix_real_ext"] = _package
from matrix_real_ext.engine import Engine                                   # noqa: E402
from matrix_real_ext.parts import Parts                                     # noqa: E402

PARTS = Parts(Path(os.environ.get("PLAYRAX_MATRIX_PARTS") or f"{HOME}/parts"))


def leave(code: int) -> None:
    sys.stdout.flush()
    shutil.rmtree(HOME, ignore_errors=True)
    os._exit(code)                                                          # Qt's browser takes its time otherwise


def wait(what, seconds: float, name: str):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := what():
            return got
        loop = QEventLoop()
        QTimer.singleShot(25, loop.quit)
        loop.exec()
    print("FAILED waiting for", name)
    leave(1)


def right(name: str, good) -> None:
    print("right" if good else "WRONG", name, flush=True)


def fetch(url: str, data=None, **headers):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, json.dumps(data).encode() if data is not None else None, {"Content-Type": "application/json", **headers}), timeout=10))


class One:
    """Somebody, with a page of their own."""

    def __init__(self, name: str, folder: str = "", new: bool = True):
        self.name = name
        self.id = fetch(f"{SERVER}/_matrix/client/v3/register", {"auth": {"type": "m.login.dummy"}, "username": name, "password": PASSWORD, "inhibit_login": True})["user_id"] if new else ""
        self.engine = Engine(Path(HOME) / (folder or name), Path(HOME) / f"{folder or name}-cache", PARTS)
        self.rooms, self.views, self.how, self.why, self.trust, self.compare, self.news, self.me, self.call, self.rings, self.loud = {}, {}, "", "", {}, {}, [], {}, {}, [], set()
        self.engine.said.connect(self._heard)
        self.engine.open()
        wait(lambda: self.engine.ready, 12, "the page")
        at = self.ask("look", server=SERVER)
        self.ask("enter", at=at["at"], user=name, password=PASSWORD, device="Test")
        self.until(lambda: self.how == "on" and self.me and self.trust, "being online")

    def _heard(self, m: dict) -> None:
        what = m["what"]
        if what == "rooms":
            self.rooms = {**({} if m["whole"] else self.rooms), **{r["id"]: r for r in m["changed"]}}
            for id in m["gone"]:
                self.rooms.pop(id, None)
        elif what == "view":
            view = self.views.setdefault(m["view"], {"by": {}})
            view["by"].update({x["id"]: x for x in m["changed"]})
            view.update({**m, "list": [view["by"][i] for i in m["order"]]})
        elif what == "how":
            self.how, self.why = m["how"], m.get("why", "")
        elif what in ("trust", "me", "call"):
            setattr(self, what, m[what])
        elif what == "compare":
            self.compare = m
        elif what == "speaking":
            self.loud = set(m["who"])
        elif what in ("news", "ring"):
            (self.news if what == "news" else self.rings).append(m)

    def ask(self, what: str, seconds: float = 20, **about):
        out = []
        self.engine.ask(what, about, done=lambda v: out.append((True, v)), failed=lambda x: out.append((False, x)))
        wait(lambda: out, seconds, f"{self.name}: {what}")
        if not out[0][0]:
            raise RuntimeError(f"{what}: {out[0][1].kind} {out[0][1].words}")
        return out[0][1]

    def refused(self, what: str, **about) -> str:
        try:
            self.ask(what, **about)
        except RuntimeError as exc:
            return str(exc)
        return ""

    def until(self, what, name: str, seconds: float = 10):
        return wait(what, seconds, f"{self.name}: {name}")

    def list(self, view: str = "v") -> list[dict]:
        return self.views.get(view, {}).get("list", [])

    def token(self) -> str:
        return json.loads((self.engine.folder / "session.json").read_text())["access"]


def together(name: str, **about) -> tuple[One, One, str]:
    tag = secrets.token_hex(3)
    a, b = One(f"ann{tag}"), One(f"bob{tag}")
    room = a.ask("people.make", name=name, hidden=True, people=[b.id], **about)
    b.until(lambda: room in b.rooms, "the invitation")
    b.ask("people.join", room=room)
    for one in (a, b):
        one.ask("room.open", view="v", room=room)
        one.until(lambda one=one: one.rooms.get(room, {}).get("people") == 2, "both being in")
    return a, b, room


def talk() -> None:
    a, b, room = together("Talk")
    key = a.ask("trust.begin", password=PASSWORD)["key"]
    b.ask("trust.begin", password=PASSWORD)
    a.ask("room.write", room=room, text="hello **bob**", formatted="hello <b>bob</b><script>x</script>", people=[b.id])
    find = lambda one, words: next((m for m in one.list() if m["text"] == words), None)             # noqa: E731
    b.until(lambda: find(b, "hello **bob**"), "the message")
    m = find(b, "hello **bob**")
    right("it can be read, and is harmless", m["html"] == "hello <b>bob</b>")
    right("and it names them", b.news and b.news[-1]["loud"])
    b.ask("room.like", room=room, id=m["id"], key="👍")
    b.ask("room.write", room=room, text="hi ann", answers=m["id"])
    a.until(lambda: any(x.get("likes") for x in a.list()) and any(x.get("answers", {}).get("text") == "hello **bob**" for x in a.list()), "a sign and an answer")
    a.ask("room.write", room=room, text="hello robert", edits=m["id"])
    b.until(lambda: any(x["text"] == "hello robert" and x.get("edited") for x in b.list()), "the change")
    raw = fetch(f"{SERVER}/_matrix/client/v3/rooms/{room}/messages?dir=b&limit=30", Authorization=f"Bearer {b.token()}")["chunk"]
    right("the server cannot read it", "hello" not in json.dumps(raw) and any(e["type"] == "m.room.encrypted" for e in raw) and not any(e["type"] == "m.room.message" for e in raw))
    png = Path(HOME) / "picture.png"
    img = QImage(1600, 900, QImage.Format.Format_RGB32)
    img.fill(0x336699)
    img.save(str(png))
    a.ask("room.attach", room=room, address=a.engine.server.offer(png), name=png.name, type="image/png", words="look")
    b.until(lambda: any(x["kind"] == "image" for x in b.list()), "the picture")
    sent = next(x for x in b.list() if x["kind"] == "image")
    b.ask("file", room=room, id=sent["id"], name="whole")
    b.ask("file", room=room, id=sent["id"], name="thumb", thumb=True)
    right("a file arrives as it was", (b.engine.room / "whole").read_bytes() == png.read_bytes() and QImage(str(b.engine.room / "thumb")).width() == 800)
    chat = a.ask("people.chat", who=b.id)
    b.until(lambda: chat in b.rooms, "a chat")
    b.ask("people.join", room=chat)
    a.until(lambda: a.rooms[chat]["people"] == 2, "both in the chat")
    a.ask("trust.compare", who=b.id)
    b.until(lambda: b.compare.get("how") == "asked", "being asked to compare")
    b.ask("trust.accept")
    for one in (a, b):
        one.until(lambda one=one: one.compare.get("how") == "compare", "the signs")
    right("both see the same signs", a.compare["signs"] == b.compare["signs"] and len(a.compare["signs"]) == 7)
    a.ask("trust.same")
    b.ask("trust.same")
    for one in (a, b):
        one.until(lambda one=one: one.compare.get("how") == "done", "being done")
    for one, other in ((a, b), (b, a)):                                     # what they have signed goes to the server and comes back
        one.until(lambda one=one, other=other: one.ask("trust.about", who=other.id)["good"], "knowing the other")
    right("and know each other", True)
    c = One(a.name, "second", new=False)
    c.ask("room.open", view="v", room=room)
    c.until(lambda: any(x["kind"] == "locked" for x in c.list()), "what is locked")
    right("a new device cannot read what is old", c.trust["how"] == "prove" and not find(c, "hello robert"))
    right("nor with a wrong key", "wrongkey" in c.refused("trust.recover", words="EsTc wrong"))
    c.ask("trust.recover", words=key)
    c.until(lambda: c.trust["how"] == "good" and find(c, "hello robert"), "reading it")
    right("and it can with the right one", True)
    words = a.ask("trust.export_keys", 60, password="pw")
    right("keys as a file", words.startswith("-----BEGIN MEGOLM SESSION DATA-----") and "wrongkey" in c.refused("trust.import_keys", words=words, password="no") and c.ask("trust.import_keys", 60, words=words, password="pw") > 0)
    other = next(d["id"] for d in a.ask("trust.devices") if not d["here"])
    a.ask("trust.drop_devices", ids=[other], password=PASSWORD)
    c.until(lambda: c.how == "none", "being signed out")
    right("signed out from afar, and nothing is left", c.why == "out" and not (c.engine.folder / "session.json").exists())


def past() -> None:
    """A long past in many keys, looked at from a new device. How long it takes is said, for it once took minutes."""
    a = One(f"ann{secrets.token_hex(3)}")
    key = a.ask("trust.begin", password=PASSWORD)["key"]
    secret = {"type": "m.room.encryption", "state_key": "", "content": {"algorithm": "m.megolm.v1.aes-sha2", "rotation_period_msgs": 5}}
    room = fetch(f"{SERVER}/_matrix/client/v3/createRoom", {"name": "Past", "preset": "private_chat", "initial_state": [secret]}, Authorization=f"Bearer {a.token()}")["room_id"]
    a.until(lambda: room in a.rooms, "the room")
    a.ask("room.open", view="v", room=room)
    many = int(os.environ.get("MANY", "300"))
    for i in range(many):
        a.ask("room.write", room=room, text=f"old {i}")
    raw = lambda: fetch(f"{SERVER}/_matrix/client/v3/room_keys/version", Authorization=f"Bearer {a.token()}")["count"]             # noqa: E731
    a.until(lambda: raw() >= many // 5, "the keys being put away", 30)
    c = One(a.name, "second", new=False)
    c.ask("trust.recover", words=key)
    began = time.monotonic()
    c.ask("room.open", view="v", room=room)
    here = lambda: [m for m in c.list() if m["kind"] in ("text", "locked")]             # noqa: E731
    c.until(here, "something to look at")
    print(f"      the first {len(here())} after {time.monotonic() - began:.1f} s")
    while len(here()) < many and time.monotonic() - began < 40:
        c.ask("room.earlier", view="v")
    print(f"      all {len(here())} after {time.monotonic() - began:.1f} s, {sum(m['kind'] == 'locked' for m in here())} of them locked")
    c.until(lambda: len(here()) == many and all(m["kind"] == "text" for m in here()), "all of them being read", 60)
    print(f"      all can be read after {time.monotonic() - began:.1f} s")
    right("and in their order", [m["text"] for m in here()] == [f"old {i}" for i in range(many)])


def again() -> None:
    """Playrax is closed and started once more."""
    a, b, room = together("Again")
    b.ask("room.write", room=room, text="before")
    a.until(lambda: any(m["text"] == "before" for m in a.list()), "the message")
    session, device = a.engine.session, a.me["device"]
    a.ask("stop")
    a.engine.shut()
    b.ask("room.write", room=room, text="meanwhile")
    a.how, a.rooms, a.views, a.me = "", {}, {}, {}
    a.engine.open()
    a.until(lambda: a.engine.ready, "the page")
    a.ask("start", session=session, strict=False)
    a.until(lambda: a.how == "on" and room in a.rooms and a.me, "being back")
    a.ask("room.open", view="v", room=room)
    a.until(lambda: {"before", "meanwhile"} <= {m["text"] for m in a.list()}, "what was written before and meanwhile")
    right("all of it is there again, on the same device", a.me["device"] == device)


def still() -> None:
    """The chats are all there: after Playrax was closed, and whenever all of them are told again. And what is seen while somebody types and reads."""
    a, b, room = together("Still")
    more = [a.ask("people.make", name=f"Room {i}", hidden=False, people=[]) for i in range(3)]
    a.until(lambda: all(r in a.rooms for r in more), "four rooms")
    a.ask("people.leave", room=more.pop())                                   # so that there is one that has gone as well
    a.until(lambda: len(a.rooms) == 3, "one of them being gone")
    b.ask("room.typing", room=room, on=True)
    a.until(lambda: a.views["v"]["typing"], "somebody typing")
    right("whoever types is named", len(a.views["v"]["typing"]) == 1)
    b.ask("room.write", room=room, text="are you there?")
    a.until(lambda: any(m["text"] == "are you there?" for m in a.list()) and not a.views["v"]["typing"], "what was typed, and the end of the typing")
    a.until(lambda: a.rooms[room]["unread"] > 0, "it being new")
    a.ask("room.seen", room=room)
    a.until(lambda: a.rooms[room]["unread"] == 0, "it being read")
    b.until(lambda: any(a.id in [x["id"] for x in some] for some in b.views["v"]["seen"].values()), "the other one knowing that")
    session, folder = a.engine.session, a.engine.folder
    a.engine.close()
    wait(lambda: not Path(a.engine.room).exists(), 5, "the first one being closed")
    a.engine = Engine(folder, Path(HOME) / "again-cache", PARTS)
    a.engine.said.connect(a._heard)
    a.rooms, a.how, told = {}, "", []
    a.engine.said.connect(lambda m: told.append((m["whole"], len(m["changed"]), len(a.rooms))) if m["what"] == "rooms" else None)
    a.ask("start", session=session, strict=False)
    a.until(lambda: a.how == "on" and a.rooms, "being online again")
    fetch_until = time.monotonic() + 4
    wait(lambda: time.monotonic() > fetch_until, 6, "whatever else is told")
    right(f"all of them are there after a new start: {told}", len(a.rooms) == 3)
    a.ask("people.ignore", who=b.id, on=True)
    fetch_until = time.monotonic() + 3
    wait(lambda: time.monotonic() > fetch_until, 6, "what is told of that")
    right(f"and after all of them were told again: {told}", len(a.rooms) >= 2 and all(r in a.rooms for r in more))
    if "refresh" in (Path(__file__).resolve().parents[1] / "extensions/matrix/web/engine.js").read_text():
        a.ask("people.ignore", who=b.id, on=False)
        a.rooms = {}
        a.ask("refresh")
        a.until(lambda: len(a.rooms) == 3, "all of them after asking for them")


def rooms() -> None:
    a, b, room = together("Games", topic="talk")
    p = lambda one: next((m for m in one.list() if m["kind"] == "poll"), None)                       # noqa: E731
    a.ask("room.ask", room=room, asks="When?", answers=["Now", "Later"], most=1)
    b.until(lambda: p(b), "the poll")
    b.ask("room.vote", room=room, id=p(b)["id"], answers=[p(b)["poll"]["answers"][1]["id"]])
    a.until(lambda: p(a)["poll"]["answers"][1]["count"] == 1, "the vote")
    a.ask("room.write", room=room, text="root")
    b.until(lambda: any(m["text"] == "root" for m in b.list()), "the root")
    root = next(m["id"] for m in b.list() if m["text"] == "root")
    b.ask("room.write", room=room, thread=root, text="beside it")
    a.until(lambda: any(m.get("thread", {}).get("count") == 1 for m in a.list()), "the thread")
    a.ask("room.open", view="t", room=room, thread=root)
    a.until(lambda: any(m["text"] == "beside it" for m in a.list("t")), "what is in it")
    right("a thread is beside the room", not any(m["text"] == "beside it" for m in a.list()) and len(a.ask("room.threads", room=room)) == 1)
    a.ask("room.pin", room=room, id=root, on=True)
    b.until(lambda: root in b.views["v"]["pinned"], "the pin")
    right("pins, and a search in what is encrypted", [m["text"] for m in b.ask("room.pins", room=room)] == ["root"] == [m["text"] for m in b.ask("room.search", room=room, words="ROO")])
    b.ask("room.typing", room=room, on=True)
    a.until(lambda: a.views["v"]["typing"], "typing")
    b.ask("room.write", room=room, text="new")
    a.until(lambda: a.rooms[room]["unread"] > 0, "something new")
    a.ask("room.seen", room=room)
    a.until(lambda: a.rooms[room]["unread"] == 0, "nothing new")
    b.until(lambda: any(a.id in [w["id"] for w in some] for some in b.views["v"]["seen"].values()), "that it was read")
    for how in ("none", "mentions", "all", ""):
        a.ask("people.loud", room=room, how=how)
        a.until(lambda how=how: a.rooms[room]["loud"] == how, f"how loud: {how}")
    space = a.ask("people.make", name="Club", space=True)
    hall = a.ask("people.make", name="Hall", open=True, alias=f"hall{secrets.token_hex(3)}", inside=space)
    a.until(lambda: hall in a.rooms.get(space, {}).get("inside", []), "a room in a space")
    a.until(lambda: a.rooms[hall]["alias"], "its address")
    right("a room is joined by its address", b.ask("people.join", room=a.rooms[hall]["alias"]) == hall)
    a.ask("people.change", room=hall, name="Big hall", levels={"invite": 50})
    b.until(lambda: b.rooms.get(hall, {}).get("name") == "Big hall", "another name")
    right("who may do what", a.ask("people.details", room=hall)["levels"]["invite"] == 50 and not b.ask("people.may", room=hall)["remove"])
    a.ask("people.change", room=hall, hidden=True)
    b.until(lambda: b.rooms[hall]["hidden"], "encryption")
    a.ask("people.remove", room=hall, who=b.id)
    b.until(lambda: hall not in b.rooms, "being removed")
    a.ask("people.myself", name="Ann")
    a.until(lambda: a.me["name"] == "Ann", "another name of one's own")
    a.ask("out")
    a.until(lambda: a.how == "none", "being signed out")
    right("signed out, and nothing is left", not (a.engine.folder / "session.json").exists())


def _livekit(what: str, body: dict, **grant):
    url = lambda x: base64.urlsafe_b64encode(x).rstrip(b"=").decode()                                # noqa: E731
    head = f"{url(b'{\"alg\":\"HS256\",\"typ\":\"JWT\"}')}.{url(json.dumps({'iss': os.environ['LIVEKIT_KEY'], 'exp': int(time.time()) + 60, 'video': {'roomList': True, 'roomAdmin': True, **grant}}).encode())}"
    signed = f"{head}.{url(hmac.new(os.environ['LIVEKIT_SECRET'].encode(), head.encode(), hashlib.sha256).digest())}"
    return fetch(f"{os.environ['LIVEKIT']}/twirp/livekit.RoomService/{what}", body, Authorization=f"Bearer {signed}")


def _tracks() -> list[dict]:
    """What LiveKit has of a call: it says itself whether that is encrypted."""
    return [t for r in _livekit("ListRooms", {}).get("rooms", []) for p in _livekit("ListParticipants", {"room": r["name"]}, room=r["name"]).get("participants", []) for t in p.get("tracks", [])]


def call() -> None:
    a, b, _room = together("Call")
    room = a.ask("people.chat", who=b.id)
    b.until(lambda: room in b.rooms, "a chat")
    b.ask("people.join", room=room)
    a.until(lambda: a.rooms[room]["people"] == 2, "both in it")
    a.ask("call.join", room=room, video=True)
    a.until(lambda: a.call.get("there"), "being in the call", 25)
    b.until(lambda: b.rings, "the ring")
    right("it rings", b.rings[0]["rings"] and b.rings[0]["room"] == room)
    b.ask("call.join", room=room, video=True)
    b.until(lambda: b.call.get("there"), "the other in it", 25)
    for one in (a, b):
        one.until(lambda one=one: len(one.call["people"]) == 2, "two people")
    right("it is a call in an encrypted room", a.call["hidden"])
    if os.environ.get("LIVEKIT"):
        a.until(lambda: len(_tracks()) >= 4, "sound and picture of both", 15)
        right("LiveKit says that everything in it is encrypted", all(t.get("encryption") == "GCM" for t in _tracks()))
    for one, other in ((a, b), (b, a)):
        one.until(lambda one=one, other=other: any(one.loud & set(p["heard"]) for p in one.call["people"] if p["id"] == other.id), "hearing the other", 12)
    right("both hear each other, and know who it is", True)
    a.ask("call.set", mic=False)
    right("muted", a.call["mic"] is False)
    a.ask("call.leave")
    a.until(lambda: not a.call["room"], "having left")
    b.until(lambda: len(b.rooms[room]["calling"]) < 2, "the other seeing it", 15)
    b.ask("call.leave")


if __name__ == "__main__":
    if not SERVER:
        sys.exit(__doc__)
    if not PARTS.there:
        from playrax.api.run import download
        PARTS.fetch(lambda url, to, _progress, sha256: download(url, to, sha256=sha256))
    for name in sys.argv[1:] or ("talk", "past", "still", "rooms", "again", "call"):
        print(name, flush=True)
        {"talk": talk, "past": past, "still": still, "rooms": rooms, "again": again, "call": call}[name]()
    leave(0)
