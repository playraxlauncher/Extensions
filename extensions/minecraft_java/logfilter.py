"""Turns Minecraft's log4j XML console output into plain log lines.

With Mojang's logging config (which we keep – it closes Log4Shell on old
versions) the game prints every event as XML for the official launcher to
parse. This streaming parser turns that back into readable text.
"""

from __future__ import annotations

import html
import re
import time
from playrax.api import clock as clocks

_EVENT_START = re.compile(r'<log4j:Event\b([^>]*)>')
_ATTR = re.compile(r'(\w+)="([^"]*)"')


class Log4jXmlFilter:
    def __init__(self) -> None:
        self._event: dict | None = None
        self._field: str | None = None     # "message" | "throwable" while inside CDATA
        self._buf: list[str] = []

    def __call__(self, line: str) -> list[str]:
        if self._event is None:
            m = _EVENT_START.search(line)
            if not m:
                return [line]
            self._event = dict(_ATTR.findall(m.group(1)))
            self._event.setdefault("message", "")
            self._event.setdefault("throwable", "")
            rest = line[m.end():]
            return self._feed(rest) if rest.strip() else []
        return self._feed(line)

    def _feed(self, text: str) -> list[str]:
        out: list[str] = []
        while text is not None:
            if self._field is not None:
                end = text.find("]]>")
                if end < 0:
                    self._buf.append(text)
                    return out
                self._buf.append(text[:end])
                self._event[self._field] = "\n".join(self._buf)
                self._field, self._buf = None, []
                text = text[end + 3:]
                continue
            starts = [(text.find(tag), name) for tag, name in (("<log4j:Message><![CDATA[", "message"),
                                                               ("<log4j:Throwable><![CDATA[", "throwable"))]
            starts = [(i, n) for i, n in starts if i >= 0]
            end_i = text.find("</log4j:Event>")
            if starts and (end_i < 0 or min(starts)[0] < end_i):
                i, name = min(starts)
                tag_len = len("<log4j:Message><![CDATA[") if name == "message" else len("<log4j:Throwable><![CDATA[")
                self._field, self._buf = name, []
                text = text[i + tag_len:]
                continue
            if end_i >= 0:
                out.extend(self._render())
                self._event = None
                rest = text[end_i + len("</log4j:Event>"):]
                if rest.strip():
                    out.extend(self(rest))
                return out
            m = re.search(r"<log4j:Message>(.*?)</log4j:Message>", text)     # non-CDATA message
            if m:
                self._event["message"] = html.unescape(m.group(1))
            return out
        return out

    def _render(self) -> list[str]:
        ev = self._event or {}
        try:
            ts = clocks.text(int(ev.get("timestamp", "0")) / 1000, "%H:%M:%S")
        except ValueError:
            ts = "--:--:--"
        logger = ev.get("logger", "")
        short = logger.rsplit(".", 1)[-1] if logger else ""
        head = f"[{ts}] [{ev.get('thread', '?')}/{ev.get('level', 'INFO')}]" + (f" ({short})" if short else "")
        lines = (ev.get("message") or "").split("\n")
        out = [f"{head} {lines[0]}"] + lines[1:]
        if ev.get("throwable"):
            out += ev["throwable"].rstrip("\n").split("\n")
        return out
