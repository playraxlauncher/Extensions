"""RecompLauncher's screens, served to Playrax's own web view.

Two servers on this computer only. The first has their ``ui`` folder as it
is, with ``shim.js`` in front of it: a ``window.__TAURI__`` that sends every
call to the hidden launcher and brings the answers back. Its address carries
a key made for this run, so nothing else on the computer can use it. The
second has the pages of their plugins and nothing else, on an address of its
own, so that a plugin's page cannot reach the first.
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

HERE = Path(__file__).resolve().parent
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json", ".svg": "image/svg+xml", ".webm": "video/webm",
         ".woff2": "font/woff2", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".wav": "audio/wav"}
PLUGIN_ADDRESS = "rlplug://localhost/"


class Mailbox:
    """What there is for the page to hear, numbered, so that a page that was away a moment misses nothing."""

    def __init__(self):
        self._kept: deque = deque(maxlen=4000)
        self._last = 0
        self._news = threading.Condition()

    @property
    def last(self) -> int:
        return self._last

    def post(self, message: dict) -> None:
        with self._news:
            self._last += 1
            self._kept.append((self._last, message))
            self._news.notify_all()

    def take(self, since: int, wait: float) -> tuple[int, list]:
        with self._news:
            if self._last <= since:
                self._news.wait(wait)
            return self._last, [m for n, m in self._kept if n > since][:200]


def under(path: Path, roots) -> Path | None:
    """``path`` if it is a file inside one of ``roots``, links followed."""
    try:
        real = path.resolve(strict=True)
    except OSError:
        return None
    if not real.is_file() or not any(real.is_relative_to(Path(r).resolve()) for r in roots):
        return None
    return real


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "Playrax", ""

    def log_message(self, *args):
        pass

    def send(self, body: bytes, kind: str, headers: dict | None = None, status: int = 200) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        except OSError:                                     # the page went while it waited
            self.close_connection = True

    def no(self) -> None:
        self.close_connection = True
        self.send(b"", "text/plain", status=404)

    def asked_here(self) -> bool:
        """A name that merely points at this computer is not this server: a web page could use one."""
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"


class _Front(_Handler):
    def do_GET(self):                                       # noqa: N802 – http.server
        site: Site = self.server.site
        at = urlsplit(self.path)
        head = f"/{site.key}/"
        if not self.asked_here() or not at.path.startswith(head):
            return self.no()
        name = unquote(at.path[len(head):]) or "index.html"
        query = parse_qs(at.query)
        if name == "_px/events":
            last, messages = site.mail.take(int(query.get("since", ["0"])[0] or 0), 20.0)
            return self.send(json.dumps({"last": last, "m": messages}).encode(), "application/json")
        if name == "_px/file":
            found = under(Path(query.get("p", [""])[0]), site.pictures)
            if found is None:
                return self.no()
            return self.send(found.read_bytes(), mimetypes.guess_type(found.name)[0] or "application/octet-stream")
        if name in ("_px/shim.js", "_px/playrax.css"):
            found = HERE / name[4:]
        else:
            found = under(site.screens / name, [site.screens])
        if found is None:
            return self.no()
        body = found.read_bytes()
        headers = {}
        if name == "index.html":
            body = site.page(body)
            headers["Content-Security-Policy"] = site.policy()
        elif name.endswith(".js"):
            body = body.replace(PLUGIN_ADDRESS.encode(), f"{site.plugins_origin}/".encode())
        self.send(body, TYPES.get(found.suffix.lower()) or mimetypes.guess_type(found.name)[0] or "application/octet-stream", headers)

    def do_POST(self):                                      # noqa: N802 – http.server
        site: Site = self.server.site
        head = f"/{site.key}/_px/"
        if not self.asked_here() or not self.path.startswith(head):
            return self.no()
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > 1 << 20:
                return self.no()
            said = json.loads(self.rfile.read(size) or b"{}")
            answer = site.asked(self.path[len(head):], said)
        except Exception as exc:                            # noqa: BLE001 – the page is told, not left waiting
            return self.send(json.dumps({"error": str(exc)}).encode(), "application/json", status=500)
        self.send(json.dumps({"v": answer}).encode(), "application/json")


class _Plugins(_Handler):
    def do_GET(self):                                       # noqa: N802 – http.server
        site: Site = self.server.site
        name = unquote(urlsplit(self.path).path).lstrip("/")
        if not self.asked_here():
            return self.no()
        if name == "_sdk/rl.js":
            found = under(site.screens / "_plugin_sdk.js", [site.screens])
        else:
            plugin, _, rest = name.partition("/")
            root = site.data / "plugins"
            found = under(root / plugin / rest, [root / plugin]) if rest and plugin_is_on(site.data, plugin) else None
        if found is None:
            return self.no()
        body = found.read_bytes()
        if found.suffix.lower() in (".html", ".htm", ".js", ".mjs", ".css"):
            body = body.replace(PLUGIN_ADDRESS.encode(), f"{site.plugins_origin}/".encode())
        try:
            policy = (site.screens / "_plugin_policy.txt").read_text(encoding="utf-8")
        except OSError:
            policy = "default-src 'none'"
        policy = policy.replace("rlplug: http://rlplug.localhost", site.plugins_origin)
        self.send(body, TYPES.get(found.suffix.lower()) or mimetypes.guess_type(found.name)[0] or "application/octet-stream",
                  {"Content-Security-Policy": policy, "Access-Control-Allow-Origin": "*"})


def plugin_is_on(data: Path, plugin: str) -> bool:
    if not plugin or plugin.startswith((".", "_")) or "\\" in plugin:
        return False
    try:
        said = json.loads((data / "plugins.json").read_text(encoding="utf-8"))
        return not said.get("all_off") and bool(said["plugins"][plugin]["enabled"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


class Site:
    def __init__(self, screens: Path, data: Path, pictures, asked, port: int = 0):
        """``asked(what, said)`` answers what the page sends. ``port`` is kept from run to run where it
        is free, since what a page remembers is remembered for its address."""
        self.screens, self.data = Path(screens), Path(data)
        self.pictures = [Path(p) for p in pictures]
        self.asked = asked
        self.key = secrets.token_urlsafe(24)
        self.mail = Mailbox()
        try:
            self._front = ThreadingHTTPServer(("127.0.0.1", port), _Front)
        except OSError:
            self._front = ThreadingHTTPServer(("127.0.0.1", 0), _Front)
        self._plugins = ThreadingHTTPServer(("127.0.0.1", 0), _Plugins)
        for server in (self._front, self._plugins):
            server.site, server.daemon_threads = self, True
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="recomp-screens", daemon=True).start()

    @property
    def port(self) -> int:
        return self._front.server_port

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def plugins_origin(self) -> str:
        return f"http://127.0.0.1:{self._plugins.server_port}"

    @property
    def address(self) -> str:
        return f"{self.origin}/{self.key}/index.html"

    def policy(self) -> str:
        """The rules their own window has, with their plugin pages at the second address."""
        return ("default-src 'self'; img-src 'self' https: http: data: blob:; frame-src " + self.plugins_origin +
                "; style-src 'self' 'unsafe-inline'; font-src 'self'; media-src 'self'; script-src 'self'; connect-src 'self'")

    def page(self, body: bytes) -> bytes:
        """Their page with the stand-in before every script of theirs, and Playrax's few changes to the looks after theirs."""
        first = body.find(b"<script")
        if first < 0 or b"</head>" not in body:
            raise ValueError("their page is not as it was; this extension needs an update")
        shim = f'<script src="_px/shim.js" data-since="{self.mail.last}"></script>\n'.encode()
        body = body[:first] + shim + body[first:]
        return body.replace(b"</head>", b'<link rel="stylesheet" href="_px/playrax.css">\n</head>', 1)

    def close(self) -> None:
        for server in (self._front, self._plugins):
            server.shutdown()
            server.server_close()
