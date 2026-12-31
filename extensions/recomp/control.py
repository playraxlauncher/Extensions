"""The real RecompLauncher, running with its window out of sight and doing what it is asked.

It has a way in for programs: started with a password of our own in
``RECOMPLAUNCHER_TEST_CONTROL``, it listens on this computer only and runs
its own commands for whoever knows the password (their docs/TEST-CONTROL.md).
Playrax starts it that way, and everything that happens to a game is done by
their code.

:class:`Session` is one such run. Calls go in with :meth:`Session.invoke`,
and what it has to say, answers and events alike, comes back in order to
:attr:`Session.heard`.
"""

from __future__ import annotations

import itertools
import json
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path


class ControlError(Exception):
    pass


class AlreadyOpen(ControlError):
    """A RecompLauncher that Playrax did not start is running, and a second one would only hand over to it."""


# What runs in their window. It keeps what there is to tell until Playrax asks for it.
RELAY = """
if (!window.__px) {
  const x = window.__px = { q: [], wake: null, push(m) {
    this.q.push(m); if (this.q.length > 4000) this.q.shift();
    if (this.wake) { this.wake(); this.wake = null; }
  } };
  for (const n of args.events) window.__TAURI__.event.listen(n, (e) => x.push({ e: n, p: e.payload })).catch(() => {});
}
return { v: true };
"""
CALL = """
const x = window.__px;
if (!x) return { v: false };
window.__TAURI__.core.invoke(args.cmd, args.args).then(
  (v) => x.push({ r: args.id, ok: true, v: v === undefined ? null : v }),
  (e) => x.push({ r: args.id, ok: false, v: e && e.message ? e.message : e }));
return { v: true };
"""
TAKE = """
const x = window.__px;
if (!x) return { v: null };
if (!x.q.length) await new Promise((r) => { x.wake = r; setTimeout(r, args.ms); });
return { v: x.q.splice(0, 100) };
"""


def others(mine: int = 0, proc: Path = Path("/proc")) -> list[int]:
    """Every RecompLauncher running that is not ``mine`` or started by it. A game's waiting shortcut does not count."""
    found = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text().strip() != "recomplauncher":
                continue
            words = (entry / "cmdline").read_bytes().split(b"\0")
            if b"--play" in words or b"--quit" in words:
                continue
            if mine and os.getpgid(int(entry.name)) == mine:
                continue
        except OSError:
            continue
        found.append(int(entry.name))
    return found


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Session:
    def __init__(self, program: Path, log: Path, events=(), heard=None, died=None, env: dict | None = None):
        self.program, self.log = Path(program), Path(log)
        self.env = dict(os.environ) if env is None else dict(env)
        self.events = sorted(events)
        #: Called with each thing it says, on the session's own thread.
        self.heard = heard or (lambda message: None)
        self.died = died or (lambda: None)
        self.process: subprocess.Popen | None = None
        self.version = ""
        self._port, self._token = 0, ""
        self._ids = itertools.count(1)
        self._ending = False
        self._pump: threading.Thread | None = None

    # ── talking to it ──
    def tool(self, name: str, arguments: dict | None = None, timeout: float = 30.0) -> dict:
        body = {"jsonrpc": "2.0", "id": next(self._ids), "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}
        request = urllib.request.Request(f"http://127.0.0.1:{self._port}/mcp", data=json.dumps(body).encode(),
                                         headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=timeout) as answer:
                said = json.load(answer)
        except urllib.error.HTTPError as exc:
            raise ControlError(f"RecompLauncher refused the request ({exc.code})") from exc
        except (OSError, ValueError) as exc:
            raise ControlError(f"RecompLauncher does not answer: {exc}") from exc
        result = said.get("result") or {}
        if said.get("error") or result.get("isError"):
            text = (said.get("error") or {}).get("message") or "".join(c.get("text", "") for c in result.get("content") or [])
            raise ControlError(text or "RecompLauncher could not do that")
        return result.get("structuredContent") or {}

    def run(self, code: str, args: dict | None = None, timeout: float = 30.0):
        """Run JavaScript in its window and get what it returns (as ``{v: …}``)."""
        said = self.tool("ui_eval", {"code": code, "args": args or {}, "timeout_ms": int(timeout * 1000)}, timeout + 10)
        return said.get("v")

    def invoke(self, cmd: str, args: dict | None = None, key: str = "") -> str:
        """Start one of its commands. The answer comes to :attr:`heard` as ``{"r": key, "ok": …, "v": …}``."""
        key = key or f"p{next(self._ids)}"
        if not self.run(CALL, {"cmd": cmd, "args": args or {}, "id": key}):
            self.run(RELAY, {"events": self.events})
            if not self.run(CALL, {"cmd": cmd, "args": args or {}, "id": key}):
                raise ControlError("RecompLauncher's window is not ready")
        return key

    # ── starting and stopping ──
    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, wait: float = 60.0) -> None:
        if others():
            raise AlreadyOpen("RecompLauncher is already open")
        self._port, self._token, self._ending = free_port(), secrets.token_hex(24), False
        env = {**self.env, "RECOMPLAUNCHER_TEST_CONTROL": self._token, "RECOMPLAUNCHER_TEST_CONTROL_PORT": str(self._port)}
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "wb") as out:
            self.process = subprocess.Popen([str(self.program), "--background"], env=env, stdin=subprocess.DEVNULL,
                                            stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        until = time.monotonic() + wait
        while True:
            try:
                status = self.tool("launcher_status", timeout=5)
                self.run("if (document.readyState !== 'complete') await new Promise((r) => addEventListener('load', r)); return { v: true };")
                break
            except ControlError:
                if not self.alive() or time.monotonic() > until:
                    said = self._tail()
                    self.stop()
                    raise ControlError(f"RecompLauncher did not start.\n{said}") from None
                time.sleep(0.4)
        self.version = str(status.get("version") or "")

    def _tail(self) -> str:
        try:
            return "\n".join(self.log.read_text(errors="replace").splitlines()[-8:])
        except OSError:
            return ""

    def status(self) -> dict:
        return self.tool("launcher_status")

    def take_over(self) -> None:
        """Playrax shows the screens now: their own, in the hidden window, step aside, and the relay goes in."""
        self.run("setTimeout(() => location.replace('looks.json'), 50); return { v: true };")
        until = time.monotonic() + 15
        while True:
            time.sleep(0.3)
            try:
                if self.run("return { v: location.pathname.endsWith('looks.json') && !!window.__TAURI__ };"):
                    break
            except ControlError:
                pass
            if time.monotonic() > until:
                raise ControlError("RecompLauncher's window could not be put aside")
        self.listen()

    def listen(self) -> None:
        """Start passing on what it says."""
        self.run(RELAY, {"events": self.events})
        if self._pump is None or not self._pump.is_alive():
            self._pump = threading.Thread(target=self._pumping, name="recomp-relay", daemon=True)
            self._pump.start()

    def hide(self) -> None:
        """Their window came up by itself (their tray icon, a question of a game's): put it away again."""
        self.run("await window.__TAURI__.window.getCurrentWindow().hide(); return { v: true };")

    def _pumping(self) -> None:
        missed = 0
        while not self._ending:
            try:
                said = self.run(TAKE, {"ms": 15000}, 25)
                if said is None:                            # their window was drawn again: the relay went with it
                    self.run(RELAY, {"events": self.events})
                    said = []
                missed = 0
            except ControlError:
                missed += 1
                if not self.alive() or missed > 5:
                    break
                time.sleep(1)
                continue
            for message in said:
                try:
                    self.heard(message)
                except Exception:                           # noqa: BLE001 – one bad message must not end the rest
                    pass
        if not self._ending:
            self.died()

    def stop(self) -> None:
        """Close it the way its own menu does, and end it if it will not."""
        self._ending = True
        process, self.process = self.process, None
        if process is None or process.poll() is not None:
            return
        try:
            subprocess.run([str(self.program), "--quit"], env=self.env, timeout=15, capture_output=True)
            process.wait(timeout=8)
        except (OSError, subprocess.TimeoutExpired):
            process.terminate()                             # ours: the group is left alone, a game may be in it
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
