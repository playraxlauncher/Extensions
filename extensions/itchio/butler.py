"""butler's daemon: itch.io's own program, asked over a line to it.

It says on its first lines where it listens and with what password. After that
it is JSON, one message to a line: questions with a number, answers with the
same one, and news in between. https://docs.itch.ovh/butlerd/master/
"""

from __future__ import annotations

import json
import os
import queue
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from playrax.api.run import Cancelled, StepError


class Butler:
    """One running daemon. :meth:`call` may be used from any thread."""

    def __init__(self, command: list[str], database: Path, log):
        self.log = log
        self._write = threading.Lock()
        self._number = 0
        self._waiting: dict[int, queue.Queue] = {}
        self._listeners: dict[str, list[Callable[[dict], None]]] = {}
        self.answers: dict[str, Callable[[dict], dict]] = {}       # for what it asks back
        database.parent.mkdir(parents=True, exist_ok=True)
        self._process = subprocess.Popen(
            [*command, "daemon", "--json", "--transport", "tcp", "--keep-alive", "--dbpath", str(database),
             "--destiny-pid", str(os.getpid()), "--user-agent", "Playrax"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            errors="replace", start_new_session=True)
        where = self._handshake()
        host, port = where["tcp"]["address"].rsplit(":", 1)
        self._line = socket.create_connection((host, int(port)), timeout=15)
        self._line.settimeout(None)
        # What it says on its output from here on nobody reads, and a full pipe would stop it.
        threading.Thread(target=self._drain, name="butler-output", daemon=True).start()
        threading.Thread(target=self._listen, name="butler", daemon=True).start()
        self.call("Meta.Authenticate", secret=where["secret"])

    def _handshake(self) -> dict:
        end = threading.Timer(30, self._process.kill)
        end.start()
        try:
            for line in self._process.stdout:
                try:
                    found = json.loads(line)
                except ValueError:
                    continue
                if found.get("type") == "butlerd/listen-notification":
                    return found
        finally:
            end.cancel()
        raise StepError("butler could not be started.")

    def _drain(self) -> None:
        for _line in self._process.stdout:
            pass

    @property
    def alive(self) -> bool:
        return self._process.poll() is None and self._line.fileno() != -1

    # ── listening ────────────────────────────────────────────────────────
    def _listen(self) -> None:
        try:
            with self._line.makefile("r", encoding="utf-8", errors="replace") as lines:
                for line in lines:
                    try:
                        self._heard(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            pass
        finally:
            for waiting in list(self._waiting.values()):
                waiting.put({"error": {"message": "gone"}, "gone": True})
            try:
                self._line.close()
            except OSError:
                pass

    def _heard(self, message: dict) -> None:
        method, number = message.get("method"), message.get("id")
        if method and number is not None:                          # it wants to know something
            ask = self.answers.get(method)
            try:
                reply = {"result": ask(message.get("params") or {})} if ask else {"error": {"code": -32601, "message": "not known here"}}
            except Exception as exc:                               # noqa: BLE001 – it must have an answer
                reply = {"error": {"code": -32000, "message": str(exc)}}
            self._send({"jsonrpc": "2.0", "id": number, **reply})
        elif method:
            for listener in list(self._listeners.get(method, ())):
                listener(message.get("params") or {})
        else:
            waiting = self._waiting.pop(number, None)
            if waiting is not None:
                waiting.put(message)

    def _send(self, message: dict) -> None:
        with self._write:
            self._line.sendall((json.dumps(message) + "\n").encode())

    # ── asking ───────────────────────────────────────────────────────────
    def call(self, method: str, *, timeout: float = 120.0, progress=None, **params) -> dict:
        """Ask, and wait. With ``progress`` it takes as long as it takes, and stops when that is told to."""
        reply: queue.Queue = queue.Queue()
        with self._write:
            self._number += 1
            number = self._number
        self._waiting[number] = reply
        try:
            self._send({"jsonrpc": "2.0", "id": number, "method": method, "params": params})
        except OSError:
            self._waiting.pop(number, None)
            raise StepError("butler has stopped. Try again.") from None
        end = time.monotonic() + timeout
        while True:
            try:
                message = reply.get(timeout=0.25)
                break
            except queue.Empty:
                if progress is not None:
                    progress.check()
                elif time.monotonic() > end:
                    self._waiting.pop(number, None)
                    raise StepError("itch.io did not answer.") from None
        if message.get("error"):
            if message.get("gone"):
                raise StepError("butler has stopped. Try again.")
            text = str(message["error"].get("message") or "itch.io said no.")
            if "cancel" in text.lower():
                raise Cancelled()
            raise StepError(text[:1].upper() + text[1:])
        return message.get("result") or {}

    def pages(self, method: str, **params) -> list:
        """Everything of a list that comes in pages. The first one is asked of itch.io, not of what butler remembers."""
        out, cursor = [], None
        for page in range(60):
            found = self.call(method, **params, **({"cursor": cursor} if cursor else {}), fresh=page == 0)
            out += found.get("items") or []
            cursor = found.get("nextCursor")
            if not cursor:
                break
        return out

    def listen(self, method: str, listener: Callable[[dict], None]) -> Callable[[], None]:
        self._listeners.setdefault(method, []).append(listener)
        return lambda: self._listeners.get(method, []).remove(listener)

    def stop(self) -> None:
        try:
            self._line.close()
        except OSError:
            pass
        if self._process.poll() is None:
            self._process.terminate()
