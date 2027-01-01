"""Chats on a television and over a game: the same pages for both, painted by Playrax in whatever theme it has."""

from __future__ import annotations

from PySide6.QtCore import QTimer

from playrax.api import tr
from playrax.api.types import ConsoleMessage, ConsolePage, ConsoleRow, HomeCard

from .lines import QUIET, SERIOUS, TOGETHER
from .model import Account, Chat, Message, Ring, View
from .pictures import lettered
from .signs import QUICK
from .words import SIGNS, day, folded, happened, line, locked, long, many, moment, shield, size, when

STATES = {"online": "online", "unavailable": "away"}
#: How long a chat stays open after nobody has looked at it, in milliseconds. A page is asked for again about once a second.
LINGERS = 6000


def waits(words: str = "") -> ConsoleRow:
    return ConsoleRow(words or tr("chats_opening"), dim=True, icon="clock")


class Pages:
    def __init__(self, extension):
        self.ext, self.hub = extension, extension.hub
        self._views: dict[tuple, View] = {}
        self._used: dict[tuple, QTimer] = {}
        self._found: dict[tuple, object] = {}             # what was asked of an account, by what that was

    def face(self, account: Account, address: str, name: str) -> str:
        """The file with somebody's picture, or with the letters of their name; none where a service has no pictures."""
        if not account.faces:
            return ""
        return account.picture(address) if address and account.picture(address) else lettered(self.ext.api.storage.cache_dir / "letters", name)

    # ── the first page ──
    def page(self, _game=None) -> ConsolePage:
        some = self.hub.on
        if not some:
            return self.front()
        tabs = [(tr("chats_tab_new"), self.new), (tr("chats_part_people"), lambda: self.rows("people")), (tr("chats_part_rooms"), lambda: self.rows("rooms"))]
        if self.hub.in_call is not None:
            tabs.insert(0, (tr("chats_tab_call"), self.call))
        if self.hub.spaces():
            tabs.append((tr("chats_spaces"), self.spaces))
        tabs.append((tr("chats_tab_more"), self.more))
        # With one service it says who somebody is there. With several, which they are: the names are often the same on all.
        note = some[0].me.name or some[0].name if len(some) == 1 else "  ·  ".join(dict.fromkeys(a.name for a in some))
        return ConsolePage(tr("chats_title"), note=note, tabs=tabs)

    def front(self) -> ConsolePage:
        """Nobody is signed in yet."""
        rows: list = []
        for account in self.hub.accounts:
            if account.how == "none":
                rows.append(ConsoleRow(tr("chats_sign_in_to", name=account.name), hint=account.about, icon=self.ext.api.ui.mark(account.letter, account.colour), page=lambda a=account: ConsolePage(a.name, rows=a.front_rows())))
            else:
                rows.append(waits(f"{account.name}: {tr(f'chats_how_{account.how}')}"))
        for service in self.ext.offers():
            rows.append(ConsoleRow(tr("chats_add_service", name=service.name), hint=service.about, icon=self.ext.api.ui.mark(service.letter, service.colour), run=lambda s=service: self.ext.fetch(s)))
        return ConsolePage(tr("chats_title"), note=tr("chats_welcome_text"), rows=rows)

    def _rung(self) -> list[ConsoleRow]:
        out = []
        for r in self.hub.ringing:
            out += [ConsoleRow(tr("chats_calls", who=r.who), head=True), ConsoleRow(tr("chats_answer"), run=lambda r=r: self.hub.answer(r, video=False), look="pill", icon="phone", strong=True, id=f"answer {r.id}"), *([ConsoleRow(tr("chats_answer_video"), run=lambda r=r: self.hub.answer(r, video=True), look="pill", icon="video", id=f"see {r.id}")] if "video" in r.account.can else []),
                    ConsoleRow(tr("chats_decline"), run=lambda r=r: self.hub.decline(r), look="pill", icon="phone_off", danger=True, id=f"no {r.id}")]
        return out

    def _asks(self) -> list[ConsoleRow]:
        """What an account needs somebody for."""
        return [ConsoleRow(a.title, hint=a.text, icon=a.icon, id=f"ask {a.id}", lines=3, page=lambda a=a: ConsolePage(a.title, note=a.text, rows=a.rows() if hasattr(a, "rows") else [ConsoleRow(words, run=run, look="pill", strong=not i) for i, (words, run) in enumerate(a.ways)])) for a in self.hub.asks()]

    def new(self) -> list[ConsoleRow]:
        """What is new, and what was written in last."""
        some = sorted((c for c in self.hub.chats() if c.there == "join" and not c.low), key=lambda c: (not c.calling, not (c.new and c.loud != "none"), -c.time))
        invites = [c for c in self.hub.chats() if c.there == "invite"]
        out = [*self._rung(), *self._asks()]
        if invites:
            out += [ConsoleRow(tr("chats_part_invites"), head=True), *(self.row(c) for c in invites)]
        if out and some:
            out.append(ConsoleRow(tr("chats_title"), head=True))
        return [*out, *(self.row(c) for c in some[:40])] or [ConsoleRow(tr("chats_none_yet"), dim=True), *self.more()]

    def rows(self, which: str) -> list[ConsoleRow]:
        some = [c for c in self.hub.chats() if c.there == "join" and (c.kind == "person") == (which == "people")]
        first, rest = [c for c in some if c.first], [c for c in some if not c.first]
        out = [ConsoleRow(tr("chats_part_first"), head=True), *(self.row(c) for c in sorted(first, key=lambda c: -c.time)), ConsoleRow(tr("chats_all"), head=True)] if first and rest else [self.row(c) for c in first]
        return [*out, *(self.row(c) for c in sorted(rest, key=lambda c: (c.low, -c.time)))] or [ConsoleRow(tr("chats_none_yet"), dim=True)]

    def row(self, chat: Chat) -> ConsoleRow:
        said = many("chats_in_call", len(chat.calling)) if chat.calling else tr("chats_invited_by", name=chat.byName or "?") if chat.there == "invite" else line(chat.last, named=chat.kind != "person") if chat.last else chat.topic
        said = f"{chat.account.name}  ·  {said}" if len(self.hub.services) > 1 else said       # there is no room for a sign on the face here
        loud = chat.new and chat.loud != "none"
        return ConsoleRow(chat.name, hint=said, value=tr("chats_count_new", count=chat.mentions or chat.unread) if loud and (chat.mentions or chat.unread) else tr("chats_marked") if loud else when(chat.time) if chat.last else "", icon="user" if chat.kind == "person" else "users", picture=self.face(chat.account, chat.picture, chat.name),
                          round=chat.kind == "person", state="playing" if chat.calling else STATES.get(chat.state, ""), id=chat.key, lines=1, dim=chat.loud == "none" and not chat.calling, page=lambda: self.chat(chat.key), more=lambda: self.about_chat(chat.key))

    def spaces(self) -> list[ConsoleRow]:
        return [ConsoleRow(s.name, hint=s.topic, icon="folder", look="cover", picture=self.face(s.account, s.picture, s.name), id=s.key, page=lambda s=s: ConsolePage(s.name, note=s.topic, rows=[self.row(c) for _n, some in self.hub.sorted(space=s) for c in some] or [ConsoleRow(tr("chats_none_yet"), dim=True)])) for s in self.hub.spaces()]

    def more(self) -> list[ConsoleRow]:
        """Starting something, and what there is to an account. With several, each is a row that opens its own."""
        if len(self.hub.on) > 1:
            out = [ConsoleRow(a.name, hint=a.me.name, icon=self.ext.api.ui.mark(a.letter, a.colour), id=f"{a.id} more", page=lambda a=a: ConsolePage(a.name, note=a.me.name, rows=self.about_account(a))) for a in self.hub.on]
        else:
            out = [row for a in self.hub.on for row in self.about_account(a)]
        if self.hub.on:
            out.append(ConsoleRow(tr("chats_refresh"), icon="refresh", id="refresh", run=self._renew))
        for a in self.hub.accounts:
            if a.how == "none":
                out.append(ConsoleRow(tr("chats_sign_in_to", name=a.name), icon=self.ext.api.ui.mark(a.letter, a.colour), id=f"{a.id} in", page=lambda a=a: ConsolePage(a.name, note=a.about, rows=a.front_rows())))
        return [*out, *(ConsoleRow(tr("chats_add_service", name=s.name), hint=s.about, icon=self.ext.api.ui.mark(s.letter, s.colour), id=f"add {s.ext_id}", run=lambda s=s: self.ext.fetch(s)) for s in self.ext.offers())]

    def about_account(self, a: Account) -> list[ConsoleRow]:
        out = []
        if "chat" in a.can:
            out.append(ConsoleRow(tr("chats_find_people"), icon="search", id=f"{a.id} people", write=lambda words: self._ask((a.id, "people"), a, "people", {"words": words}) if "people" in a.can else self._go(a, "chat", {"who": words})))
            found = self._found.get((a.id, "people"))
            if found is None and (a.id, "people") in self._found:
                out.append(waits())
            for p in found or []:
                out.append(ConsoleRow(p["name"], hint=p["id"], icon="user", picture=self.face(a, p.get("picture") or "", p["name"]), round=True, id=f"found {p['id']}", run=lambda p=p: self._go(a, "chat", {"who": p["id"]})))
        for place, name in a.places() if "directory" in a.can else []:
            out.append(ConsoleRow(tr("chats_find_rooms_on", name=name), icon="search", id=f"{a.id} rooms {place}", page=lambda a=a, place=place, name=name: self._rooms_at(a, place, name)))
        if "join" in a.can:
            out.append(ConsoleRow(tr("chats_join_by"), hint=tr("chats_find_hint"), icon="link", id=f"{a.id} join", write=lambda words: self._go(a, "join", {"room": words.strip()})))
        if "make" in a.can:
            out.append(ConsoleRow(tr("chats_way_make"), hint=tr("chats_make_console"), icon="plus", id=f"{a.id} make", write=lambda words: self._go(a, "make", {"name": words.strip(), "hidden": "encrypt" in a.can})))
        return out + (a.console_rows() if hasattr(a, "console_rows") else [])

    def _rooms_at(self, a: Account, place: str, name: str) -> ConsolePage:
        """The rooms at one place, narrowed down by what is typed."""
        words = str(self._found.get((a.id, place, "words")) or "")
        key = (a.id, place, "rooms", words)
        if key not in self._found:
            self._ask(key, a, "directory", {"words": words, "server": place})
        found = self._found.get(key)

        def narrow(typed: str) -> None:
            self._found[(a.id, place, "words")] = typed.strip()
            self.ext.api.ui.home_changed()
        out = [ConsoleRow(tr("chats_find_ask"), value=words, icon="search", text=words, write=narrow)]
        if found is None:
            return ConsolePage(tr("chats_find_rooms_on", name=name), rows=[*out, waits()])
        some, note = (found.get("rooms") or [], found.get("note") or "") if isinstance(found, dict) else ([], "")
        if note or not some:
            out.append(ConsoleRow(note or tr("chats_none_found"), dim=True, lines=3))
        out += [ConsoleRow(r["name"], hint=" ".join((r.get("topic") or "").split()), value=many("chats_people", r["people"]) if r.get("people") else "", icon="users", id=f"room {r['id']}", lines=1,
                           run=lambda r=r: self._go(a, "join", {"room": r["id"], "server": place})) for r in some[:100]]
        return ConsolePage(tr("chats_find_rooms_on", name=name), rows=out)

    def _renew(self) -> None:
        self.hub.refresh()
        self.ext.say(tr("chats_refreshing"))

    def _go(self, account: Account, what: str, about: dict) -> None:
        def there(_room) -> None:
            self.ext.say(tr("chats_is_there"))
            self.ext.api.ui.home_changed()
        self._found.pop((account.id, "people"), None)
        account.do(what, about, there)

    def _ask(self, key: tuple, account: Account, what: str, about: dict) -> None:
        """Ask once, and have the page made again when there is an answer."""
        self._found[key] = None

        def answered(value) -> None:
            self._found[key] = value
            self.ext.api.ui.home_changed()
        account.do(what, about, answered, lambda wrong: (answered([]), account.trouble.emit(str(getattr(wrong, "words", "") or wrong))))

    # ── one chat ──
    def _view(self, chat: Chat, thread: str = "") -> View:
        """It is open for as long as its page is asked for."""
        key = (chat.key, thread)
        if key in self._views and chat.account.views.get(self._views[key].name) is not self._views[key]:
            self._shut(key)                              # somebody has signed out in the meantime, and in again
        if key not in self._views:
            self._views[key] = chat.account.open(chat, thread)
            timer = self._used[key] = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: self._shut(key))
        self._used[key].start(LINGERS)
        view = self._views[key]
        view.chat = chat
        return view

    def _shut(self, key: tuple) -> None:
        view, timer = self._views.pop(key, None), self._used.pop(key, None)
        if timer is not None:
            timer.stop()
        if view is not None:
            view.chat.account.shut(view)

    def close(self) -> None:
        for key in list(self._views):
            self._shut(key)

    def chat(self, key: str, thread: str = "") -> ConsolePage:
        chat = self.hub.chat(key)
        if chat is None:
            return ConsolePage(tr("chats_title"), rows=[ConsoleRow(tr("chats_gone"), dim=True)])
        face = self.face(chat.account, chat.picture, chat.name)
        if chat.there != "join":
            do = chat.account.do
            return ConsolePage(chat.name, note=tr("chats_invited_by", name=chat.byName) if chat.byName else "", picture=face, rows=[ConsoleRow(tr("chats_accept"), run=lambda: do("join", {"room": chat.id}), look="pill", icon="check", strong=True), ConsoleRow(tr("chats_refuse"), run=lambda: do("leave", {"room": chat.id}), look="pill", icon="close", danger=True)] if chat.there == "invite" else [ConsoleRow(tr("chats_knocked"), dim=True)])
        view = self._view(chat, thread)
        rows = self.messages(view)
        if view.there and not rows:
            rows = [ConsoleRow(tr("chats_nothing_written"), dim=True)]
        if view.more:
            rows.insert(0, ConsoleRow(tr("chats_earlier"), run=lambda: self._earlier(view), icon="chevron_up", id="earlier"))
        if view.typing:
            rows.append(ConsoleRow(tr("chats_types", name=view.typing[0]) if len(view.typing) == 1 else many("chats_type", len(view.typing)), head=True, id="typing"))
        if view.there and view.live and chat.new and "seen" in chat.account.can:
            self._read(view)
        note = "  ·  ".join(filter(None, [tr("chats_hidden_short") if chat.hidden else "", many("chats_in_call", len(chat.calling)) if chat.calling else chat.note or (many("chats_people", chat.people) if chat.kind != "person" and chat.people else "")]))
        return ConsolePage(tr("chats_side_thread") if thread else chat.name, note=note, rows=rows if view.there else [waits()], picture=face, round=chat.kind == "person", state=STATES.get(chat.state, "away" if chat.kind == "person" else ""), ends=view.there, write=(lambda words: self._say(view, words)) if chat.writes else None,
                           ask=tr("chats_write_to_in", name=chat.name), menu=lambda: self.about_chat(key, here=True))

    def _read(self, view: View) -> None:
        last = (view.order[-1] if view.order else "", view.chat.unread, view.chat.mentions, view.chat.marked)
        if getattr(view, "told", None) != last:
            view.told = last
            self.ext.read(view.chat.id)
            view.chat.account.do("seen", {"room": view.chat.id, "thread": view.thread, "quietly": not self.ext.config.get("receipts")}, None, lambda _w: None)

    def _earlier(self, view: View) -> None:
        if not view.busy:
            view.busy = True

            def over(*_) -> None:
                view.busy = False
            view.chat.account.do("earlier", {"view": view.name}, over, over)

    def _say(self, view: View, words: str, **about) -> None:
        if words.strip():
            view.chat.account.do("write", {"room": view.chat.id, "thread": view.thread, "text": words.strip(), "formatted": "", "kind": "text", "answers": "", "edits": "", "people": [], "everybody": False, **about})

    def messages(self, view: View) -> list[ConsoleRow]:
        account, out, before = view.chat.account, [], None
        for m in folded(view.messages[-60:]):
            if m.kind in QUIET:
                said = happened(m)
                if said:
                    out.append(ConsoleRow(said, value=when(m.time), icon="phone", id=m.id) if m.kind == "call" else ConsoleRow(said, head=True, id=m.id))
                    before = m
                continue
            if before is not None and moment(before.time).date() != moment(m.time).date():
                out.append(ConsoleRow(day(m.time), head=True, id=f"day {m.id}"))
                before = None
            words, image = self._words(m), ""
            if m.kind in ("image", "sticker") or m.kind == "video" and (m.file or {}).get("thumb"):
                image = account.file(view.chat, m, thumb=bool((m.file or {}).get("thumb")), wanted=not (m.file or {}).get("away"))
            answers = f"↪ {line(m.answers, named=True)}" if m.answers and m.answers.get("name") else ""
            under = "   ".join(filter(None, [*(f"{like['key']} {like['count']}" for like in m.likes), many("chats_answers", m.thread["count"]) if m.thread else "", tr("chats_edited") if m.edited else "", tr("chats_failed") if m.status == "failed" else "", shield(m)[1] if m.shield.split(":")[-1] in SERIOUS else ""]))
            joined = before is not None and before.who == m.who and m.time - before.time < TOGETHER and not answers and before.kind not in QUIET
            row = ConsoleMessage(m.name, hint=words, value=when(m.time), picture=self.face(account, m.picture, m.name), image=image, small=answers, under=under, joined=joined, strong=m.mine, dim=m.status == "sending", id=m.id, more=lambda m=m: self.about_message(view, m))
            if m.thread and "thread" in account.can:
                row.page = lambda m=m: self.chat(view.chat.key, m.id)
            elif m.kind == "poll":
                row.page = lambda m=m: self.poll(view, m.id)
            elif m.file and m.kind == "audio":
                row.run = lambda m=m: self.ext.hear(view.chat, m)
            out.append(row)
            before = m
        return out

    def _words(self, m: Message) -> str:
        if m.kind == "deleted":
            return tr("chats_deleted")
        if m.kind == "locked":
            return locked(m)
        if m.kind == "poll":
            return f"{SIGNS['poll']} {m.text}\n{tr('chats_votes', count=m.poll['voted'])}"
        f = m.file or {}
        named = f"{SIGNS[m.kind]} {tr('chats_voice') if f.get('voice') else f.get('name')}  ·  {long(f['long']) if f.get('long') else size(f.get('size') or 0)}" if m.kind in ("audio", "video", "file") else ""
        return "\n".join(filter(None, [m.text if m.kind != "emote" else f"{m.name} {m.text}", named]))

    def about_message(self, view: View, m: Message) -> list[ConsoleRow]:
        account, about = view.chat.account, {"room": view.chat.id, "thread": view.thread, "id": m.id}
        can, do = account.can, account.do
        if m.status == "failed":
            return [ConsoleRow(tr("chats_again"), run=lambda: do("again", about), icon="refresh"), ConsoleRow(tr("chats_drop"), run=lambda: do("drop", about), icon="trash", danger=True)]
        if m.kind in ("deleted", "locked") or m.status:
            return []
        out = []
        if "reply" in can:
            out.append(ConsoleRow(tr("chats_reply"), icon="reply", write=lambda words: self._say(view, words, answers=m.id)))
        if "like" in can:
            mine = {like["key"]: like.get("mine") or "" for like in m.likes}
            out += [ConsoleRow(f"{sign}  {tr('chats_react_off') if mine.get(sign) else tr('chats_react')}", icon="smile", run=lambda sign=sign: do("like", {**about, "key": sign, "mine": mine.get(sign, "")})) for sign in QUICK]
        if "thread" in can and not view.thread:
            out.append(ConsoleRow(tr("chats_thread"), icon="thread", write=lambda words: do("write", {"room": view.chat.id, "thread": m.id, "text": words, "formatted": "", "kind": "text", "answers": "", "edits": "", "people": [], "everybody": False})))
        if "edit" in can and m.mine and m.kind in ("text", "emote", "notice"):
            out.append(ConsoleRow(tr("chats_edit"), icon="pencil", text=m.text, write=lambda words: self._say(view, words, edits=m.id)))
        if "pin" in can:
            out.append(ConsoleRow(tr("chats_unpin" if m.pinned else "chats_pin"), icon="pin", run=lambda: do("pin", {**about, "on": not m.pinned})))
        if m.deletes and "remove" in can:
            out.append(ConsoleRow(tr("chats_delete"), icon="trash", danger=True, run=lambda: do("remove", about)))
        return out

    def poll(self, view: View, id: str) -> ConsolePage:
        m = view.known.get(id)
        if m is None or not m.poll:
            return ConsolePage(tr("chats_poll"), rows=[ConsoleRow(tr("chats_gone"), dim=True)])
        poll, mine = m.poll, m.poll.get("mine") or []

        def vote(answer: str) -> None:
            now = [answer] if poll["most"] == 1 else [i for i in mine if i != answer] + ([answer] if answer not in mine else [])
            view.chat.account.do("vote", {"room": view.chat.id, "id": id, "answers": now})
        shows = poll.get("over") or poll.get("open") and mine
        return ConsolePage(poll["asks"], note="  ·  ".join(filter(None, [many("chats_votes", poll["voted"]), tr("chats_poll_over") if poll.get("over") else ""])), rows=[ConsoleRow(a["words"], value=str(a["count"]) if shows else "", on=a["id"] in mine, run=None if poll.get("over") else lambda a=a: vote(a["id"]), id=a["id"]) for a in poll["answers"]])

    def about_chat(self, key: str, *, here: bool = False) -> list[ConsoleRow]:
        chat = self.hub.chat(key)
        if chat is None:
            return []
        can, about, do = chat.account.can, {"room": chat.id}, chat.account.do
        if chat.there != "join":
            return [ConsoleRow(tr("chats_refuse"), icon="close", danger=True, run=lambda: do("leave", about))]
        out = []
        if "call" in can and chat.account.call.room != chat.id:
            out.append(ConsoleRow(tr("chats_join_call" if chat.calling else "chats_call"), icon="phone", run=lambda: self.hub.join(chat)))
            if "video" in can:
                out.append(ConsoleRow(tr("chats_video_call"), icon="video", run=lambda: self.hub.join(chat, video=True)))
        if chat.new and "seen" in can:
            out.append(ConsoleRow(tr("chats_mark_read"), icon="check", run=lambda: do("seen", {**about, "quietly": not self.ext.config.get("receipts")})))
        if "tag" in can:
            out.append(ConsoleRow(tr("chats_unfavourite" if chat.first else "chats_favourite"), icon="star", run=lambda: do("tag", {**about, "first": not chat.first})))
        if "loud" in can:
            out += [ConsoleRow(tr(f"chats_loud_{how or 'usual'}"), icon="bell", on=chat.loud == how, run=lambda how=how: do("loud", {**about, "how": how})) for how in ("", "all", "mentions", "none")]
        if "leave" in can:
            out.append(ConsoleRow(tr("chats_leave"), icon="close", danger=True, run=lambda: do("leave", about)))
        return out

    # ── the call ──
    def call(self) -> list[ConsoleRow]:
        account = self.hub.in_call
        if account is None:
            return [ConsoleRow(tr("chats_no_call"), dim=True)]
        call, out = account.call, [*self._rung()]
        if call.there:
            out.append(ConsoleRow(tr("chats_unmute" if not call.mic else "chats_mute"), run=self.hub.mute, look="pill", icon="mic" if call.mic else "mic_off", strong=not call.mic, id="mute"))
            if "video" in account.can:
                out.append(ConsoleRow(tr("chats_camera_off" if call.camera else "chats_camera_on"), run=lambda: self.hub.set(camera=not call.camera), look="pill", icon="video" if call.camera else "video_off", id="camera"))
            if "deaf" in account.can:
                deaf = getattr(account, "deaf", False)
                out.append(ConsoleRow(tr("chats_undeaf" if deaf else "chats_deaf"), run=lambda: account.do("deaf", {"on": not deaf}), look="pill", icon="headphones_off" if deaf else "headphones", strong=deaf, id="deaf"))
        out.append(ConsoleRow(tr("chats_hang_up"), run=self.hub.leave, look="pill", icon="phone_off", danger=True, id="leave"))
        if not call.there:
            out.append(waits(tr("chats_call_begins")))
        some = self.hub.people_in_call()
        if some:
            out.append(ConsoleRow(f"{call.name}  ·  {tr('chats_hidden_short')}" if call.hidden else call.name, head=True))
        out += [ConsoleRow(p["name"], hint=tr("chats_speaks") if p["speaking"] else "", icon="user", picture=p["file"] or lettered(self.ext.api.storage.cache_dir / "letters", p["name"]), round=True, state="playing" if p["speaking"] else "online", id=f"person {p['id']}", lines=1) for p in some]
        out.append(ConsoleRow(tr("chats_see_call"), hint=tr("chats_see_call_where"), icon="fullscreen", dim=True, id="see"))
        return out

    # ── over a game ──
    def card(self, _game=None) -> HomeCard | None:
        if not self.hub.on:
            return None
        news, account = self.hub.unread, self.hub.in_call
        ring: Ring | None = self.hub.ringing[0] if self.hub.ringing else None
        # The number is there already: the words say who it is from.
        who = list(dict.fromkeys(c.name for c in sorted((c for c in self.hub.chats() if c.there == "invite" or c.new and c.loud != "none"), key=lambda c: -c.time)))
        note = tr("chats_calls", who=ring.who) if ring is not None else account.call.name if account is not None else "  ·  ".join(who[:3]) if news else ""
        return HomeCard(tr("chats_title"), note=note, value=str(news) if news else "", icon=self.ext.sign, page=self.page, name=tr("chats_title"), playing=account is not None or ring is not None)


__all__ = ["Pages"]
