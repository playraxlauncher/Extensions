"""One run of the engine: calls go in, answers and news come back, a line of JSON each.

No Qt here. :meth:`Engine.call` blocks and belongs on a worker thread; what the
engine says of its own accord is handed to ``heard`` on the reading thread.
"""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as Late
from pathlib import Path


class EngineError(Exception):
    """What their code said was wrong. ``said`` is all of it, where it is more than a sentence."""

    def __init__(self, said):
        self.said = said if isinstance(said, dict) else {}
        super().__init__(str(self.said.get("message") or self.said.get("text") or said) if isinstance(said, dict) else str(said))


class Busy(EngineError):
    """Another engine still holds the library: a game from before is running."""


def launchers(proc: Path = Path("/proc")) -> list[int]:
    """Every RecompLauncher the person has running themselves. A game's waiting shortcut does not count.

    Theirs and the engine write the same library, so only one of them may at a time.
    """
    found = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if (entry / "comm").read_text().strip() != "recomplauncher":
                continue
            words = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"--play" not in words and b"--quit" not in words:
            found.append(int(entry.name))
    return found


class Engine:
    def __init__(self, program: Path, log: Path, *, heard=None, died=None, env: dict | None = None):
        self.program, self.log = Path(program), Path(log)
        self.env = env
        self.heard = heard or (lambda name, payload: None)
        self.died = died or (lambda engine: None)
        self.version = ""
        self.commands: frozenset = frozenset()
        self.process: subprocess.Popen | None = None
        self._waiting: dict[int, Future] = {}
        self._numbers = itertools.count(1)
        self._sending = threading.Lock()
        self._ready: Future = Future()
        self._ending = False

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, wait: float = 45.0) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        environment = dict(os.environ if self.env is None else self.env)
        try:
            with open(self.log, "ab") as out:
                out.write(f"\n── started {time.strftime('%F %T')} ──\n".encode())
                out.flush()
                self.process = subprocess.Popen([str(self.program)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=out,
                                                env=environment, start_new_session=True)
        except OSError as exc:
            raise EngineError(f"the engine could not be started: {exc}") from exc
        threading.Thread(target=self._read, args=(self.process,), name="recomp-engine", daemon=True).start()
        try:
            said = self._ready.result(wait)
        except Late:
            self.stop()
            raise EngineError("the engine did not answer") from None
        if "fatal" in said:
            self.stop()
            if "another engine" in str(said["fatal"]):
                raise Busy(str(said["fatal"]))
            raise EngineError(str(said["fatal"]))
        self.version = str(said.get("ready") or "")
        self.commands = frozenset(said.get("commands") or ())

    def _read(self, process: subprocess.Popen) -> None:
        for line in process.stdout:
            try:
                said = json.loads(line)
            except ValueError:
                continue
            if "id" in said:
                answer = self._waiting.pop(said["id"], None)
                if answer is not None:
                    if said.get("ok"):
                        answer.set_result(said.get("v"))
                    else:
                        answer.set_exception(EngineError(said.get("v")))
            elif "e" in said:
                try:
                    self.heard(said["e"], said.get("p"))
                except Exception:                           # noqa: BLE001 – one bad message must not end the rest
                    pass
            elif ("ready" in said or "fatal" in said) and not self._ready.done():
                self._ready.set_result(said)
        process.wait()
        if not self._ready.done():
            self._ready.set_result({"fatal": f"it ended while starting ({process.returncode}), see {self.log}"})
        for answer in list(self._waiting.values()):
            if not answer.done():
                answer.set_exception(EngineError("the engine stopped"))
        self._waiting.clear()
        if not self._ending:
            self.died(self)

    def send(self, cmd: str, args: dict | None = None) -> Future:
        """Ask for one of their commands. The future has the answer."""
        number, answer = next(self._numbers), Future()
        if not self.alive():
            answer.set_exception(EngineError("the engine is not running"))
            return answer
        self._waiting[number] = answer
        line = json.dumps({"id": number, "cmd": cmd, "args": args or {}}) + "\n"
        try:
            with self._sending:
                self.process.stdin.write(line.encode())
                self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            self._waiting.pop(number, None)
            answer.set_exception(EngineError(f"the engine does not listen: {exc}"))
        return answer

    def call(self, cmd: str, args: dict | None = None, timeout: float = 120.0):
        if self.commands and cmd not in self.commands and not cmd.startswith("playrax_"):
            raise EngineError(f"this release of RecompLauncher has no '{cmd}'")
        try:
            return self.send(cmd, args).result(timeout)
        except Late:
            raise EngineError(f"'{cmd}' is taking too long") from None

    def busy(self) -> bool:
        """A game, a download or a setup is under way in it."""
        if not self.alive():
            return False
        try:
            return bool(self.call("playrax_busy", timeout=10))
        except EngineError:
            return False

    def stop(self) -> None:
        """Let go of it. It ends by itself, after any game it is looking after."""
        self._ending = True
        process = self.process
        if process is None or process.poll() is not None:
            return
        try:
            process.stdin.close()
        except OSError:
            pass
        def end() -> None:
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                pass                                        # a game is running: it is left to finish
        threading.Thread(target=end, name="recomp-engine-end", daemon=True).start()
