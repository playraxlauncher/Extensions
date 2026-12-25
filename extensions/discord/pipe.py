"""The way into Discord's own app: a pipe that only Playrax has the other end of.

Discord's app is a browser with one page in it, and every such browser can be
asked about its page by whoever started it. That is what is used here, and
nothing is changed in the app for it. No port is opened, so no other program
can get in. What is asked is what is on the page and where to press. What the
app keeps, says to Discord, or has stored is never asked for.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable

#: The app wants its two ends to be numbers 3 and 4, and then to be itself.
_BECOME = "import os,sys; r,w=int(sys.argv[1]),int(sys.argv[2]); a=os.dup(r); b=os.dup(w); a=os.dup2(a,60); b=os.dup2(b,61); os.dup2(a,3); os.dup2(b,4); [os.close(n) for n in {r,w,60,61}-{3,4}]; os.execvp(sys.argv[3],sys.argv[3:])"


class Gone(Exception):
    """The app was closed, or does not answer."""


class Pipe:
    def __init__(self, command: list[str], heard: Callable[[str, dict], None], ended: Callable[[], None], env: dict | None = None):
        to_read, to = os.pipe()
        back, from_ = os.pipe()
        try:
            self.process = subprocess.Popen([sys.executable, "-I", "-c", _BECOME, str(to_read), str(from_), *command, "--remote-debugging-pipe"], pass_fds=(to_read, from_), stdin=subprocess.DEVNULL,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        except OSError:
            os.close(to)
            os.close(back)
            raise
        finally:
            os.close(to_read)
            os.close(from_)
        self._to, self._back, self._heard, self._ended = to, back, heard, ended
        self._lock, self._next = threading.Lock(), 0
        self._waiting: dict[int, tuple[threading.Event, list]] = {}
        self.open = True
        threading.Thread(target=self._listen, name="discord", daemon=True).start()

    def _listen(self) -> None:
        rest = b""
        while True:
            try:
                more = os.read(self._back, 1 << 20)
            except OSError:
                more = b""
            if not more:
                break
            *whole, rest = (rest + more).split(b"\0")
            for one in whole:
                try:
                    said = json.loads(one)
                except ValueError:
                    continue
                if "id" in said:
                    found = self._waiting.pop(said["id"], None)
                    if found is not None:
                        found[1].append(said)
                        found[0].set()
                else:
                    self._heard(str(said.get("method")), {**(said.get("params") or {}), "session": said.get("sessionId")})
        self.open = False
        for event, _answer in list(self._waiting.values()):
            event.set()
        os.close(self._back)
        self._ended()

    def _send(self, method: str, session: str, about: dict, waits: tuple | None) -> int:
        with self._lock:
            self._next += 1
            number = self._next
            if waits is not None:
                self._waiting[number] = waits
            said = json.dumps({"id": number, "method": method, "params": about, **({"sessionId": session} if session else {})}).encode() + b"\0"
            try:
                while said:
                    said = said[os.write(self._to, said):]
            except OSError as exc:
                self._waiting.pop(number, None)
                raise Gone(str(exc)) from exc
            return number

    def tell(self, method: str, session: str = "", **about) -> None:
        self._send(method, session, about, None)

    def ask(self, method: str, session: str = "", seconds: float = 8.0, **about) -> dict:
        """Not on the interface thread, nor on the one that listens."""
        event, answer = threading.Event(), []
        number = self._send(method, session, about, (event, answer))
        if not event.wait(seconds) or not answer:
            self._waiting.pop(number, None)
            raise Gone("no answer")
        if "error" in answer[0]:
            raise Gone(str(answer[0]["error"].get("message")))
        return answer[0].get("result") or {}

    def close(self) -> None:
        """Let go of it. The app closes with its pipe, as it would with its window."""
        self.open = False
        try:
            os.close(self._to)
        except OSError:
            pass


__all__ = ["Gone", "Pipe"]
