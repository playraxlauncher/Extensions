"""How the page out of sight and Playrax talk to each other: a server on this computer alone, behind an address nobody can guess.

The page fetches what it is made of from it, says there what has changed, and
puts down there what it has fetched and decrypted. What Playrax wants of the
page it says to the page itself.
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .parts import CALL, FOR_NODE, MODULES, Parts

log = logging.getLogger("playrax.ext.matrix")

#: Where the page thinks it is. There is no such place, and there never can be: names that end like this are kept free. The keys
#: are kept by a browser for the place they were made at, so it has to be the same one every time, whatever the server's address is.
ORIGIN = "https://matrix.playrax.invalid"
KINDS = {".js": "text/javascript", ".mjs": "text/javascript", ".cjs": "text/javascript", ".wasm": "application/wasm", ".html": "text/html", ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml",
         ".png": "image/png", ".jpg": "image/jpeg", ".woff2": "font/woff2", ".woff": "font/woff", ".ogg": "audio/ogg", ".mp3": "audio/mpeg", ".tflite": "application/octet-stream"}
#: The most one message of the page may be, and one file.
SAID, FILE = 64 << 20, 512 << 20


class Server:
    """``heard(message)`` and ``came(name, file)`` are called on threads of the server's own."""

    def __init__(self, parts: Parts, web: Path, heard: Callable[[dict], None], room: Path):
        self.parts, self.web, self.heard, self.room = parts, web, heard, room
        self.key = secrets.token_urlsafe(32)
        self._out: dict[str, Path] = {}                  # what may be fetched to be sent, by a name of its own
        self._http: ThreadingHTTPServer | None = None

    @property
    def address(self) -> str:
        return f"http://127.0.0.1:{self._http.server_port}/{self.key}" if self._http is not None else ""

    def start(self) -> None:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):                            # noqa: N802
                server._get(self)

            def do_POST(self):                           # noqa: N802
                server._post(self)

            def do_OPTIONS(self):                        # noqa: N802
                server._answer(self, 204, b"")

            def log_message(self, *_):
                pass
        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        threading.Thread(target=self._http.serve_forever, name="matrix-server", daemon=True).start()

    def stop(self) -> None:
        http, self._http = self._http, None
        if http is not None:
            http.shutdown()
            http.server_close()

    def offer(self, file: Path) -> str:
        """An address the page can fetch a file from that somebody wants to send. Once."""
        name = secrets.token_urlsafe(12)
        self._out[name] = file
        return f"{self.address}/out/{name}"

    def names(self) -> dict[str, str]:
        """What the page asks for by name, and where that is."""
        return {**{name: f"{self.address}/part/{file}" for name, file in MODULES.items()}, **{name: f"{self.address}/node/{name}.js" for name in FOR_NODE}}

    # ── answering ──
    def _answer(self, to: BaseHTTPRequestHandler, code: int, body: bytes, kind: str = "text/plain") -> None:
        try:
            to.send_response(code)
            to.send_header("Content-Type", f"{kind}; charset=utf-8" if kind.startswith("text/") or kind.endswith("json") else kind)
            to.send_header("Content-Length", str(len(body)))
            to.send_header("Access-Control-Allow-Origin", ORIGIN)
            to.send_header("Access-Control-Allow-Headers", "*")
            to.send_header("Cache-Control", "no-store")
            to.send_header("X-Content-Type-Options", "nosniff")
            to.send_header("Referrer-Policy", "no-referrer")
            to.end_headers()
            to.wfile.write(body)
        except OSError:                                  # the page has gone in the meantime
            pass

    def _path(self, to: BaseHTTPRequestHandler) -> str | None:
        """What is asked for, from whoever knows the key."""
        key, _, path = unquote(urlsplit(to.path).path).lstrip("/").partition("/")
        return path if secrets.compare_digest(key.encode(), self.key.encode()) else None

    def _get(self, to: BaseHTTPRequestHandler) -> None:
        path = self._path(to)
        if path is None:
            return self._answer(to, 404, b"")
        what, _, rest = path.partition("/")
        file = None
        if what == "node":
            return self._node(to, rest.removesuffix(".js"))
        if what == "part":
            file = self.parts.file(rest)
        elif what == "call":
            file = self.parts.file(f"{CALL}/dist/{rest or 'index.html'}")
        elif what == "web":
            found = (self.web / rest).resolve()
            file = found if found.is_relative_to(self.web.resolve()) and found.is_file() else None
        elif what == "out":
            file = self._out.pop(rest, None)
        try:
            body = file.read_bytes() if file is not None else None
        except OSError:
            body = None
        if body is None:
            return self._answer(to, 404, b"")
        self._answer(to, 200, body, KINDS.get(file.suffix.lower(), "application/octet-stream") if what != "out" else "application/octet-stream")

    def _node(self, to: BaseHTTPRequestHandler, name: str) -> None:
        """One that is written for node, as the others want it."""
        if name not in FOR_NODE:
            return self._answer(to, 404, b"")
        file, names = FOR_NODE[name]
        lines = [f'import {{ read }} from "{self.address}/web/node.js";', f"const it = await read({json.dumps(file)});", "export default it;", *(f"export const {n} = it.{n};" for n in names)]
        self._answer(to, 200, "\n".join(lines).encode(), "text/javascript")

    def _post(self, to: BaseHTTPRequestHandler) -> None:
        path = self._path(to)
        size = int(to.headers.get("Content-Length") or 0)
        what, _, name = (path or "").partition("/")
        if path is None or size < 0 or size > (FILE if what == "file" else SAID) or what not in ("said", "file"):
            to.close_connection = True
            return self._answer(to, 404, b"")
        try:
            if what == "said":
                self.heard(json.loads(to.rfile.read(size)))
            else:
                self._keep(to, name, size)
        except (ValueError, OSError) as exc:
            log.info("what the page said could not be used: %s", type(exc).__name__)
            to.close_connection = True
            return self._answer(to, 500, b"")
        self._answer(to, 200, b"ok")

    def _keep(self, to: BaseHTTPRequestHandler, name: str, size: int) -> None:
        """A file the page has fetched. Its name is one Playrax has given it."""
        if not name or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_." for c in name) or name.startswith("."):
            raise ValueError("not a name")
        self.room.mkdir(parents=True, exist_ok=True)
        half = self.room / f".{name}.{secrets.token_hex(4)}"
        with open(half, "wb") as out:
            left = size
            while left > 0:
                some = to.rfile.read(min(left, 1 << 20))
                if not some:
                    raise OSError("cut off")
                out.write(some)
                left -= len(some)
        half.replace(self.room / name)


__all__ = ["ORIGIN", "Server"]
