"""Making an account: the servers there are to make one on, and what a server wants to know.

The list is the one of the XMPP Providers project (providers.xmpp.net, CC BY-SA
4.0). Where a server lets a program make the account (XEP-0077), that is done
here, over the same encrypted connection as everything else; where it wants it
done on its website, that is opened.
"""

from __future__ import annotations

import base64
import binascii
import time
from xml.etree.ElementTree import Element

import requests
from PySide6.QtCore import QLocale, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QVBoxLayout, QWidget

from playrax.api import require, tr
from playrax.api.ui import ScrollArea, SearchField, Spinner, button, discard, field, label

from .stream import REGISTER, Stream, el

chats = require("chats")

LIST = "https://data.xmpp.net/providers/v2/providers-{}.json"
KEPT_IN, GOOD_FOR = "servers.json", 7 * 86400
FORM, BOB, MEDIA, OOB = "jabber:x:data", "urn:xmpp:bob", "urn:xmpp:media-element", "jabber:x:oob"
#: What a server may ask for that somebody can be asked for in turn.
TYPES = ("text-single", "text-private", "boolean", "list-single", "hidden", "fixed", "")


def in_words(said: dict | None) -> str:
    """Of one thing said in several languages, the one for this computer."""
    said = said or {}
    return said.get(QLocale().name().split("_")[0]) or said.get("en") or next(iter(said.values()), "")


def servers(found: list) -> list[dict]:
    """What the lists say, as what is shown: those an account can be made on, the easiest first."""
    out = []
    once = {f["jid"]: f for f in found if isinstance(f, dict) and f.get("jid")}       # one list has what the other has
    for one in sorted(once.values(), key=lambda f: (f.get("category") != "A", f["jid"])):
        page = in_words(one.get("registrationWebPage"))
        page = page if page.startswith("https://") else ""
        if page or one.get("inBandRegistration"):
            out.append({"at": one["jid"], "where": [c for c in one.get("serverLocations") or [] if isinstance(c, str)], "free": bool(one.get("freeOfCharge")), "page": page})
    return out


def fetch() -> list[dict]:
    found = []
    for category in "AB":
        answer = requests.get(LIST.format(category), timeout=20)
        answer.raise_for_status()
        found += answer.json()
    return servers(found)


def country(code: str) -> str:
    territory = QLocale.codeToTerritory(code.upper())
    return QLocale.territoryToString(territory) if territory != QLocale.Country.AnyTerritory else code.upper()


def read(query: Element) -> dict:
    """What a server wants to know: its fields, what it says about them, and where to go instead."""
    pictures = {}
    for data in query.iter(f"{{{BOB}}}data"):
        try:
            pictures[f"cid:{data.get('cid')}"] = base64.b64decode(data.text or "")
        except (binascii.Error, ValueError):
            continue
    out = {"data": False, "fields": [], "text": query.findtext(f"{{{REGISTER}}}instructions") or "", "url": query.findtext(f"{{{OOB}}}x/{{{OOB}}}url") or "", "can": True}
    form = query.find(f"{{{FORM}}}x")
    if form is not None:
        out["data"], out["text"] = True, form.findtext(f"{{{FORM}}}instructions") or out["text"]
        for one in form.iterfind(f"{{{FORM}}}field"):
            kind, required = one.get("type") or "", one.find(f"{{{FORM}}}required") is not None
            picture = next((pictures.get((uri.text or "").strip()) for uri in one.iter(f"{{{MEDIA}}}uri") if (uri.text or "").strip() in pictures), None)
            out["fields"].append({"var": one.get("var") or "", "type": kind, "label": one.get("label") or one.get("var") or "", "values": [v.text or "" for v in one.iterfind(f"{{{FORM}}}value")], "required": required, "picture": picture,
                                  "options": [(o.get("label") or o.findtext(f"{{{FORM}}}value") or "", o.findtext(f"{{{FORM}}}value") or "") for o in one.iterfind(f"{{{FORM}}}option")]})
            if required and kind not in TYPES:
                out["can"] = False
    else:
        for one in query:
            name = one.tag.split("}")[1]
            if one.tag.startswith(f"{{{REGISTER}}}") and name not in ("instructions", "registered", "key"):
                out["fields"].append({"var": name, "type": "text-private" if name == "password" else "text-single", "label": name, "values": [], "required": True, "picture": None, "options": []})
            elif name == "key":
                out["fields"].append({"var": "key", "type": "hidden", "label": "", "values": [one.text or ""], "required": False, "picture": None, "options": []})
    if not any(f["var"] == "username" for f in out["fields"]) or not any(f["var"] == "password" for f in out["fields"]):
        out["can"] = False
    return out


def filled(form: dict, values: dict) -> Element:
    """What goes back: ``values`` is what somebody typed, by field."""
    said = {f["var"]: [values[f["var"]]] if f["var"] in values else f["values"] for f in form["fields"] if f["var"] and f["type"] != "fixed"}
    if not form["data"]:
        return el("query", REGISTER, None, *(el(var, REGISTER, some[0] if some else "") for var, some in said.items()))
    return el("query", REGISTER, None, el("x", FORM, None, *(el("field", FORM, None, *(el("value", FORM, v) for v in some), var=var) for var, some in said.items()), type="submit"))


class SignUp(QWidget):
    """The servers, then what the one picked wants to know. ``made(address, password)`` is called once there is an account."""

    _heard = Signal(object, str, object)

    def __init__(self, account, made, back, parent=None):
        super().__init__(parent)
        self.account, self.made, self.back = account, made, back
        self.domain, self.form, self._stream, self._inputs = "", None, None, {}
        self._heard.connect(self._says)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(8)
        self.destroyed.connect(lambda *_, at=self.__dict__: at.get("_stream") and at["_stream"].close())
        self._list()

    def _clear(self) -> None:
        while self.lay.count():
            item = self.lay.takeAt(0)
            if item.widget() is not None:
                discard(item.widget())

    def _leave(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def _head(self, title: str, back) -> None:
        self.lay.addWidget(button(tr("xmpp_back"), "ghost", compact=True, icon_name="chevron_left", on_click=back), 0, Qt.AlignmentFlag.AlignLeft)
        self.lay.addWidget(label(title, size=20, bold=True))

    # ── which server ──
    def _list(self) -> None:
        self._leave()
        self._clear()
        self._head(tr("xmpp_servers"), self.back)
        self.lay.addWidget(label(tr("xmpp_servers_text"), "muted", wrap=True))
        self.search = SearchField(tr("xmpp_servers_ask"))
        self.lay.addWidget(self.search)
        area, inside = ScrollArea(), QWidget()
        area.setWidgetResizable(True)
        area.setFrameShape(ScrollArea.Shape.NoFrame)
        area.setWidget(inside)
        area.setMinimumHeight(240)
        self.rows = QVBoxLayout(inside)
        self.rows.setContentsMargins(0, 0, 8, 0)
        self.rows.setSpacing(0)
        self.picks = []
        self.lay.addWidget(area, 1)
        self.lay.addWidget(label(tr("xmpp_servers_from"), "muted", size=8.8, wrap=True))
        self.search.textChanged.connect(self._narrow)
        self.search.returnPressed.connect(self._typed)
        kept = self.account.api.storage.load(KEPT_IN, {})
        kept = kept if isinstance(kept, dict) else {}
        if kept.get("servers"):
            self._show(kept["servers"])
        else:
            self.rows.addWidget(label(tr("chats_looking"), "muted"))
            self.rows.addStretch()
        if time.time() - (kept.get("at") or 0) > GOOD_FOR:
            def came(some: list) -> None:
                self.account.api.storage.save(KEPT_IN, {"at": time.time(), "servers": some})
                if self.form is None and not self.domain:
                    self._show(some)
            self.account.api.jobs.run_async(fetch, on_done=came, on_error=lambda _exc: None if kept.get("servers") else self._show([]))

    def _show(self, some: list[dict]) -> None:
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                discard(item.widget())
        self.picks = []
        if not some:
            self.rows.addWidget(label(tr("xmpp_servers_none"), "muted", wrap=True))
        for one in some:
            pick = chats.Option(one["at"], "  ·  ".join(filter(None, [", ".join(map(country, one["where"])), tr("xmpp_free") if one["free"] else ""])), tr("xmpp_on_website") if one["page"] else "")
            pick.clicked.connect(lambda one=one: self._picked(one))
            self.rows.addWidget(pick)
            self.picks.append(pick)
        self.rows.addStretch()
        self._narrow(self.search.text())

    def _narrow(self, words: str) -> None:
        for pick in self.picks:
            pick.setVisible(words.strip().casefold() in pick.words)

    def _typed(self) -> None:
        words = self.search.text().strip().lower()
        if "." in words and " " not in words and "@" not in words:
            self._picked({"at": words, "page": ""})

    def _picked(self, one: dict) -> None:
        if one["page"]:
            self.account.api.ui.open_url(one["page"])
            self.back(one["at"])
        else:
            self._connect(one["at"])

    # ── and what it wants to know ──
    def _connect(self, domain: str) -> None:
        self._leave()
        self.domain, self.form = domain, None
        self._clear()
        self._head(domain, self._again)
        busy = Spinner(22)
        self.lay.addWidget(busy, 0, Qt.AlignmentFlag.AlignLeft)
        self.wrong = label("", "error", wrap=True)
        self.lay.addWidget(self.wrong)
        self.lay.addStretch()
        self.account.places_of(domain, self._reach)

    def _reach(self, domain: str, places: list) -> None:
        if domain != self.domain or self.form is not None or self._stream is not None:
            return
        holder: list = []
        said = self._heard
        holder.append(Stream("", domain, "", places, ready=lambda _f: None, heard=lambda _e: None, ended=lambda why: said.emit(holder, "ended", why), signs_up=lambda what, more: said.emit(holder, what, more)))
        self._stream = holder[0]

    def _again(self) -> None:
        self.domain, self.form = "", None
        self._list()

    def _says(self, holder: list, what: str, more) -> None:
        if not holder or holder[0] is not self._stream:
            return
        if what == "form" and more is not None:
            self.form = read(more)
            self._ask()
        elif what == "made":
            values = self._values()
            self._leave()
            self.made(f"{values.get('username', '').strip().lower()}@{self.domain}", values.get("password", ""))
        elif what == "wrong" and self.form is not None:
            self.wrong.setText(self._why(more))
            self.go.setEnabled(True)
            if more in ("not-acceptable", "not-allowed", "bad-request"):
                self._stream.ask_form()                     # a new picture to read, where there was one
        elif what == "wrong":
            self._stop(self._why(more))
        elif what == "ended" and self.form is None:
            self._stop(tr(f"xmpp_wrong_{more or 'dropped'}"))
        elif what == "ended":
            self.wrong.setText(tr("xmpp_wrong_dropped"))
            self.go.setEnabled(False)

    @staticmethod
    def _why(condition: str) -> str:
        words = tr(f"xmpp_signup_{condition.replace('-', '_')}")
        return words if words != f"xmpp_signup_{condition.replace('-', '_')}" else tr("xmpp_signup_refused")

    def _stop(self, why: str) -> None:
        """Nothing is to be had of this server this way."""
        self._leave()
        domain = self.domain
        self._clear()
        self._head(domain, self._again)
        self.lay.addWidget(label(why, "error", wrap=True))
        self.lay.addWidget(button(tr("xmpp_website"), on_click=lambda: self.account.api.ui.open_url(f"https://{domain}")), 0, Qt.AlignmentFlag.AlignLeft)
        self.lay.addStretch()

    def _ask(self) -> None:
        form, typed = self.form, self._values()
        if not form["can"]:
            url = form["url"]
            self._stop(tr("xmpp_signup_elsewhere"))
            if url.startswith("https://"):
                self.lay.insertWidget(self.lay.count() - 1, button(tr("xmpp_signup_page"), "primary", on_click=lambda: self.account.api.ui.open_url(url)), 0, Qt.AlignmentFlag.AlignLeft)
            return
        was = self.wrong.text()
        self._clear()
        self._inputs = {}
        self._head(tr("xmpp_signup_at", server=self.domain), self._again)
        if form["text"]:
            self.lay.addWidget(label(form["text"], "muted", wrap=True, size=9.4))
        for one in form["fields"]:
            var, kind = one["var"], one["type"]
            if kind == "hidden" or not var and kind != "fixed":
                continue
            if kind == "fixed":
                self.lay.addWidget(label(" ".join(one["values"]), "muted", wrap=True, size=9.4))
                continue
            if one["picture"]:
                shown, picture = label(""), QPixmap()
                if picture.loadFromData(one["picture"]):
                    shown.setPixmap(picture)
                    self.lay.addWidget(shown, 0, Qt.AlignmentFlag.AlignLeft)
            if kind == "boolean":
                box = QCheckBox(one["label"])
                box.setChecked((one["values"] or ["0"])[0] in ("1", "true"))
                self._inputs[var] = box
                self.lay.addWidget(box)
                continue
            if kind == "list-single":
                box = QComboBox()
                for words, value in one["options"]:
                    box.addItem(words, value)
            else:
                box = QLineEdit(typed.get(var, "") if not one["picture"] else "")
                if kind == "text-private" or var == "password":
                    box.setEchoMode(QLineEdit.EchoMode.Password)
                box.returnPressed.connect(self._go)
            self._inputs[var] = box
            named = tr(f"xmpp_field_{var}")
            self.lay.addWidget(field(named if named != f"xmpp_field_{var}" else one["label"], box))
        self.wrong = label(was, "error", wrap=True)
        self.lay.addWidget(self.wrong)
        self.go = button(tr("xmpp_signup_do"), "primary", on_click=self._go)
        self.lay.addWidget(self.go, 0, Qt.AlignmentFlag.AlignLeft)
        self.lay.addStretch()

    def _values(self) -> dict:
        out = {}
        for var, box in self._inputs.items():
            out[var] = ("1" if box.isChecked() else "0") if isinstance(box, QCheckBox) else box.currentData() if isinstance(box, QComboBox) else box.text()
        return out

    def _go(self) -> None:
        values = self._values()
        if self._stream is None or not self.go.isEnabled():
            return
        if not values.get("username", "").strip() or not values.get("password"):
            self.wrong.setText(tr("xmpp_signup_missing"))
            return
        values["username"] = values["username"].strip().lower()
        self.wrong.setText("")
        self.go.setEnabled(False)
        self._stream.answer(filled(self.form, values))


__all__ = ["SignUp", "country", "fetch", "filled", "read", "servers"]
