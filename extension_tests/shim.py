"""The bits of ``playrax.api`` the extracted launchers lean on, for a terminal.

These launchers exist so that Minecraft Bedrock and Arknights: Endfield can be
driven and debugged without Playrax, its Qt window, its job queue or its
extension loader anywhere in the picture. That only pays off if the launchers
do not import Playrax either — a failure that comes back through
``playrax.core.gamekit`` is a failure you then have to rule *out* of the thing
you are debugging.

So this is a standalone re-implementation of what the two extensions actually
use, kept deliberately faithful to the real thing:

* :class:`Progress` has the same ``text``/``line``/``check``/``cancel`` surface,
  but draws on a terminal instead of a job panel. Ctrl-C sets ``cancel``, so
  the cancel paths in the extracted code are exercised rather than bypassed.
* :func:`download`, :func:`run`, :func:`get_json`, :func:`seven_zip`,
  :func:`read_json` and :func:`write_json` behave as ``playrax.api`` makes them
  behave, down to the ``.part`` file, the checksum refusal and splitting command
  output on ``\\r`` as well as ``\\n``.
* :data:`paths` resolves the same ``PLAYRAX_HOME`` layout, so a launcher looks
  at the same folders the real extension would — or at a throwaway one, if you
  point ``PLAYRAX_HOME`` somewhere else for a test.

Only ``requests`` is needed beyond the standard library.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import requests

UA = {"User-Agent": "Playrax"}

#: How long :func:`run` waits on a quiet pipe before looking at the cancel flag.
_READ_TIMEOUT = 0.2


class Cancelled(Exception):
    """The user stopped the job — here, with Ctrl-C."""


class StepError(Exception):
    """Something went wrong in a way worth showing as it is."""


# ── where everything lives ───────────────────────────────────────────────────
def _xdg(variable: str, fallback: Path) -> Path:
    told = os.environ.get(variable, "").strip()
    return Path(told).expanduser() if told.startswith("/") else fallback


def _paths() -> SimpleNamespace:
    """Playrax's folder layout, resolved the way Playrax resolves it.

    The XDG layout Playrax moved to: what you chose under ``~/.config``, what
    it installed under ``~/.local/share``, logs under ``~/.local/state``.
    ``PLAYRAX_HOME`` still puts everything back under one folder, which is what
    a throwaway run wants, and ``PLAYRAX_GAMES_DIR`` moves just the games.

    Read at call time rather than at import so those variables are honoured.
    """
    home = Path.home()
    single = os.environ.get("PLAYRAX_HOME", "").strip()
    if single:
        root = Path(single).expanduser()
        config = data = state = root
    else:
        config = _xdg("XDG_CONFIG_HOME", home / ".config") / "playrax"
        data = _xdg("XDG_DATA_HOME", home / ".local" / "share") / "playrax"
        state = _xdg("XDG_STATE_HOME", home / ".local" / "state") / "playrax"
    games = os.environ.get("PLAYRAX_GAMES_DIR", "").strip()
    return SimpleNamespace(
        HOME=home, BASE=data, CONFIG_DIR=config, DATA_HOME=data, STATE_DIR=state,
        DATA_DIR=config / "library",
        KEYS_DIR=config / "keys",
        LOGS_DIR=state / "logs",
        RUNNERS_DIR=data / "runners",
        PROTON_DIR=data / "runners",          # the old name, same folder
        PREFIXES_DIR=data / "prefixes",
        INSTALLED_GAMES_DIR=Path(games).expanduser() if games else data / "games",
        TOOLS_DIR=data / "tools",
        EXTENSION_DATA_DIR=data / "extension-data",
        EXTENSIONS_DIR=data / "extensions",
    )


paths = _paths()


# ── JSON on disk ─────────────────────────────────────────────────────────────
def read_json(path, default=None):
    """The parsed file, or a deep copy of ``default`` if it is missing or broken."""
    try:
        with open(Path(path), "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        say(f"! could not read {path} ({exc}); using defaults")
    return copy.deepcopy(default)


def write_json(path, data, *, indent: int | None = 2) -> None:
    """Replace ``path`` with ``data`` as JSON, atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── saying things ────────────────────────────────────────────────────────────
#: Everything these launchers print goes to stderr, so that a subcommand whose
#: answer is data (``status --json``, ``launch-command``) can put that on
#: stdout and be piped into something else.
def say(text: str = "") -> None:
    sys.stderr.write(text.rstrip() + "\n")
    sys.stderr.flush()


def answer(payload) -> None:
    """The subcommand's actual answer, on stdout."""
    if isinstance(payload, str):
        sys.stdout.write(payload.rstrip() + "\n")
    else:
        sys.stdout.write(json.dumps(payload, indent=2, default=str) + "\n")
    sys.stdout.flush()


def format_size(count: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(count) < 1024 or unit == "TiB":
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1024
    return f"{count:.1f} TiB"


# ── progress ─────────────────────────────────────────────────────────────────
class Progress:
    """What every step is handed: say what is happening, and check for a cancel.

    The same surface Playrax passes in, drawn on a terminal. A status line is
    rewritten in place when stderr is a terminal and printed once per change
    when it is not, so the output of a redirected run stays readable.
    """

    #: Don't redraw faster than this; a byte-counting tally calls ``text`` on
    #: every chunk.
    INTERVAL = 0.1

    def __init__(self, *, quiet: bool = False, cancel: threading.Event | None = None):
        self.cancel = cancel or threading.Event()
        self.quiet = quiet
        self._tty = sys.stderr.isatty()
        self._last_drawn = ""
        self._last_at = 0.0
        self._width = 0

    # the contract
    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def text(self, text: str, done: int = 0, total: int = 0) -> None:
        self.check()
        if self.quiet:
            return
        import time
        now = time.monotonic()
        line = text
        if total > 0:
            share = min(1.0, max(0.0, done / total))
            line = (f"[{'=' * int(share * 24):<24}] {share * 100:5.1f}%  "
                    f"{format_size(done)} / {format_size(total)}  {text}")
        if line == self._last_drawn:
            return
        if self._tty and now - self._last_at < self.INTERVAL and total > 0:
            return
        self._last_at = now
        self._last_drawn = line
        self._draw(line)

    def line(self, text: str) -> None:
        """A line of log: command output, or a note from a step."""
        self.check()
        if self.quiet:
            return
        self._clear()
        say("  " + text.rstrip())

    # drawing
    def _draw(self, line: str) -> None:
        if not self._tty:
            say("  " + line)
            return
        pad = " " * max(0, self._width - len(line))
        self._width = len(line)
        sys.stderr.write("\r" + line + pad)
        sys.stderr.flush()

    def _clear(self) -> None:
        if self._tty and self._width:
            sys.stderr.write("\r" + " " * self._width + "\r")
            sys.stderr.flush()
            self._width = 0
            self._last_drawn = ""

    def done(self) -> None:
        """Finish the status line, so the next thing printed starts clean."""
        if self._tty and self._width:
            sys.stderr.write("\n")
            sys.stderr.flush()
            self._width = 0
            self._last_drawn = ""


class Step:
    """One named piece of work, run in order by :func:`run_steps`."""

    def __init__(self, title: str, run, skip_if=None):
        self.title = title
        self.run = run
        self.skip_if = skip_if


def run_steps(title: str, steps, progress: Progress) -> int:
    """Run steps in order, announcing each. ``0`` if they all finished."""
    say(f"\n== {title}")
    for index, step in enumerate(steps, 1):
        if step.skip_if is not None and step.skip_if():
            say(f"-- [{index}/{len(steps)}] {step.title} — skipped")
            continue
        say(f"-- [{index}/{len(steps)}] {step.title}")
        try:
            step.run(progress)
        except Cancelled:
            progress.done()
            say("** stopped")
            return 130
        except StepError as exc:
            progress.done()
            say(f"** {exc}")
            return 1
        except Exception as exc:                     # noqa: BLE001 – this is the debugger
            progress.done()
            say(f"** {type(exc).__name__}: {exc}")
            import traceback
            traceback.print_exc()
            return 1
        progress.done()
    say(f"== {title}: done")
    return 0


def on_interrupt(progress: Progress) -> None:
    """Make Ctrl-C set ``progress.cancel`` instead of unwinding mid-write.

    The extracted code has real cancel handling — a resumable download, a
    probe that has to take Microsoft's sign-in window down with it — and a
    bare ``KeyboardInterrupt`` would skip all of it. A second Ctrl-C gets the
    default behaviour, for when something is not listening.
    """
    def called_off(*_):
        if progress.cancel.is_set():
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            say("\n** stopping now")
            return
        progress.cancel.set()
        say("\n** stopping — press Ctrl-C again to give up waiting")

    for name in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(name, called_off)
        except (OSError, ValueError):
            pass


# ── getting things ───────────────────────────────────────────────────────────
def get_json(url: str, timeout: float = 30.0):
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.json()


def download(url: str, dest: Path, progress: Progress, text: str = "", *,
             sha256: str = "", timeout: float = 60.0) -> Path:
    """Download to a ``.part`` first, and refuse a body that does not match."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256() if sha256 else None
    with requests.get(url, headers=UA, stream=True, timeout=(15, timeout)) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 18):
                progress.check()
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if digest is not None:
                    digest.update(chunk)
                progress.text(text or f"Downloading {dest.name}", done, total)
    if digest is not None and digest.hexdigest() != sha256.lower():
        tmp.unlink(missing_ok=True)
        raise StepError(f"{dest.name} does not match the published checksum.")
    tmp.replace(dest)
    return dest


def seven_zip() -> str | None:
    for name in ("7z", "7zz", "7za"):
        found = shutil.which(name)
        if found:
            return found
    return None


def unpack(archive: Path, dest: Path, progress: Progress) -> None:
    """Unpack a tar or zip, reporting as it goes.

    The same shapes ``playrax.api.run.unpack`` handles, which is what the
    extracted code calls: a Proton build arrives as ``.tar.gz``, ``.tar.xz``
    or ``.tar.zst``, and zstd needs an external tool because the standard
    library has no reader for it.
    """
    archive, dest = Path(archive), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    name = archive.name.lower()
    progress.text(f"Unpacking {archive.name}")
    if name.endswith(".zip"):
        import zipfile
        with zipfile.ZipFile(archive) as zf:
            members = zf.namelist()
            for index, member in enumerate(members, 1):
                progress.check()
                zf.extract(member, dest)
                progress.text(f"Unpacking {archive.name}", index, len(members))
        return
    if name.endswith(".tar.zst"):
        tool = shutil.which("zstd") or shutil.which("unzstd")
        if tool is None:
            raise StepError(f"{archive.name} needs zstd to unpack (package “zstd”).")
        # Written out and read back rather than piped: a pipe would need a
        # shell, and the tar is wanted on disk for the next step anyway.
        plain = archive.with_suffix("")
        run([tool, "-d", "-f", "-o", str(plain), str(archive)], progress,
            text=f"Decompressing {archive.name}")
        archive = plain
    import tarfile
    with tarfile.open(archive) as tf:
        members = tf.getmembers()
        for index, member in enumerate(members, 1):
            progress.check()
            tf.extract(member, dest, filter="data")
            if index % 50 == 0 or index == len(members):
                progress.text(f"Unpacking {archive.name}", index, len(members))


def _end(proc: subprocess.Popen) -> None:
    """Stop a command and the children it started."""
    try:
        group = os.getpgid(proc.pid)
    except OSError:
        group = None
    for number in (signal.SIGTERM, signal.SIGKILL):
        if proc.poll() is not None:
            return
        try:
            if group is not None and group != os.getpgid(0):
                os.killpg(group, number)
            else:
                proc.send_signal(number)
        except OSError:
            return
        try:
            proc.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            continue


def run(cmd: list[str], progress: Progress, *, cwd: Path | None = None,
        env: dict | None = None, text: str = "") -> int:
    """Run a command with its output on the log. Raises on a non-zero exit.

    Read by the chunk and split on ``\\r`` as well as ``\\n``, because a
    progress bar redraws with a carriage return and iterating the pipe by
    lines holds a whole download's worth of output back until it ends.
    """
    progress.text(text or Path(cmd[0]).name)
    progress.line("$ " + " ".join(cmd))
    proc = subprocess.Popen(cmd, cwd=str(cwd) if cwd else None, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, errors="replace", start_new_session=True)
    pending = ""
    try:
        assert proc.stdout is not None
        stream = proc.stdout
        while True:
            if progress.cancel.is_set():
                _end(proc)
                raise Cancelled()
            ready, _, _ = select.select([stream], [], [], _READ_TIMEOUT)
            if not ready:
                if proc.poll() is not None:
                    break
                continue
            chunk = stream.read(4096)
            if not chunk:
                break
            pending += chunk
            parts = re.split(r"[\r\n]", pending)
            pending = parts.pop()
            for line in parts:
                if line.strip():
                    progress.line(line)
        if pending.strip():
            progress.line(pending)
    finally:
        code = proc.wait()
    if code != 0:
        raise StepError(f"{Path(cmd[0]).name} stopped with exit code {code} – see above.")
    return code


def play(cmd: list[str], env: dict, cwd: str) -> int:
    """Hand the terminal to the game, and report what it exited with.

    Deliberately not :func:`run`: a launch being debugged wants the game's own
    stdout and stderr arriving unmangled and unbuffered, in order, with
    nothing of ours interleaved.
    """
    say(f"\n$ cd {cwd}")
    say("$ " + " ".join(cmd))
    interesting = sorted(k for k in env
                         if k.startswith(("PROTON", "WINE", "DXVK", "STEAM_COMPAT",
                                          "BOL_", "MANGOHUD", "GAMEMODE", "VK_", "SDL_")))
    if interesting:
        say("-- environment set for this launch:")
        for key in interesting:
            say(f"     {key}={env[key]}")
    say("")
    proc = subprocess.Popen(cmd, cwd=cwd, env=env)
    try:
        code = proc.wait()
    except KeyboardInterrupt:
        say("\n** stopping the game")
        _end(proc)
        code = 130
    say(f"\n== exited with {code}")
    return code


# ── the menu ─────────────────────────────────────────────────────────────────
# Running a launcher with no arguments should not print a usage message and
# stop. Everything these two can do is a line in a list, so it is a list you
# move through with the arrow keys and pick with Return — and the subcommands
# stay exactly where they were, for a script or for a second run of the one
# thing you are trying to fix.
class Arg:
    """One thing a menu entry asks for before it runs.

    ``flag`` makes it an option rather than a positional, and an option left
    blank is left off the command line, so the launcher's own default applies
    rather than a blank string pretending to be one.
    """

    def __init__(self, prompt: str, *, flag: str = "", default: str = "",
                 required: bool = False, yes_no: bool = False, hint: str = ""):
        self.prompt = prompt
        self.flag = flag
        self.default = default
        self.required = required
        self.yes_no = yes_no
        self.hint = hint

    def collect(self) -> list[str] | None:
        """Ask, and return what it adds to the command line. ``None`` to give up."""
        label = self.prompt
        if self.hint:
            label += f" ({self.hint})"
        elif self.yes_no:
            label += " [y/N]"
        elif self.default:
            label += f" [{self.default}]"
        elif not self.required:
            label += " [blank for the default]"
        try:
            given = input(f"  {label}: ").strip()
        except (EOFError, KeyboardInterrupt):
            say("")
            return None
        if self.yes_no:
            return [self.flag] if given[:1].lower() == "y" else []
        if not given:
            given = self.default
        if not given:
            if self.required:
                say("  ! that one is needed")
                return None
            return []
        return [self.flag, given] if self.flag else [given]


class Choice:
    """One line of the menu, and the command line it stands for."""

    def __init__(self, label: str, argv: list[str], *args: Arg, note: str = ""):
        self.label = label
        self.argv = list(argv)
        self.args = args
        self.note = note

    def build(self) -> list[str] | None:
        """The full command line, asking for anything missing. ``None`` to give up."""
        argv = list(self.argv)
        for arg in self.args:
            added = arg.collect()
            if added is None:
                return None
            argv += added
        return argv


#: A heading in the menu: a line you cannot pick.
class Heading:
    def __init__(self, text: str):
        self.text = text


# ── reading one keypress ─────────────────────────────────────────────────────
#: The last byte of an escape sequence, and what it means.
_FINAL = {"A": "up", "B": "down", "H": "home", "F": "end"}
#: ``\x1b[<n>~`` instead, which is what some terminals send for Home and End.
_TILDE = {"1": "home", "7": "home", "4": "end", "8": "end"}


def _key(fd: int) -> str:
    """One keypress, by name, from a descriptor already in raw mode.

    Read with :func:`os.read` rather than through ``sys.stdin``, which is the
    whole point: a text stream buffers, so the ``[B`` of a Down arrow lands in
    *Python's* buffer and :func:`select.select` on the descriptor then says
    there is nothing there. That is how every arrow key came out as Esc.

    Returns ``up``, ``down``, ``enter``, ``quit``, ``home``, ``end``, a single
    character, or ``""`` for anything not worth a name.
    """
    try:
        first = os.read(fd, 1)
    except OSError:
        return "quit"
    if not first:
        return "quit"
    if first == b"\x1b":
        # An escape on its own is Esc; a sequence after it is a key. Nothing
        # is buffered above the descriptor, so this select is the truth.
        if not select.select([fd], [], [], 0.05)[0]:
            return "quit"
        try:
            rest = os.read(fd, 16).decode("ascii", "replace")
        except OSError:
            return "quit"
        if not rest.startswith(("[", "O")):
            return ""
        if rest.endswith("~"):
            return _TILDE.get(rest[1:-1], "")
        return _FINAL.get(rest[-1], "")
    if first in (b"\r", b"\n"):
        return "enter"
    if first in (b"\x03", b"\x04"):                 # Ctrl-C, Ctrl-D
        return "quit"
    return first.decode("utf-8", "replace")


def _can_read_keys() -> bool:
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        return False
    try:
        import termios                              # noqa: F401 – probing for it
        import tty                                  # noqa: F401
        return True
    except ImportError:
        return False


def pick(title: str, rows: list, *, status: str = "") -> Choice | None:
    """Show ``rows`` and let one :class:`Choice` be picked. ``None`` to leave.

    Arrow keys where the terminal allows it, a number where it does not —
    piped into something, or on a terminal without ``termios``, the same menu
    still works, which is what keeps these usable over a serial console or in
    a CI log.
    """
    choices = [row for row in rows if isinstance(row, Choice)]
    if not choices:
        return None
    if not _can_read_keys():
        return _numbered(title, rows, choices, status=status)

    import termios
    import tty
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    at = rows.index(choices[0])
    drawn = 0
    #: Digits typed so far, waiting for Return or another digit.
    typed = ""
    # Raw for the whole loop, not per keypress: between two frames the
    # terminal would otherwise be echoing, so a key pressed while the list was
    # being drawn appeared on screen as ``^[[B``.
    try:
        tty.setraw(fd)
        # Anything typed before the menu came up is not an answer to it.
        termios.tcflush(fd, termios.TCIFLUSH)
        while True:
            if drawn:
                sys.stderr.write(f"\x1b[{drawn}A")
            drawn = 0
            footer = ("↑↓ move · Return run · number jump · q quit" if not typed
                      else f"{typed} · Return to run it · another digit · Backspace")
            for text in _frame(title, rows, at, status=status, footer=footer):
                # Raw mode means no newline translation, so every line has to
                # carry the carriage return itself or the list walks right.
                sys.stderr.write("\x1b[2K" + text + "\r\n")
                drawn += 1
            sys.stderr.flush()

            key = _key(fd)
            if key in ("quit", "q"):
                return None
            if key in ("up", "k", "down", "j"):
                typed, step = "", -1 if key in ("up", "k") else 1
                at = _step(rows, at, step)
            elif key == "home":
                typed, at = "", rows.index(choices[0])
            elif key == "end":
                typed, at = "", rows.index(choices[-1])
            elif key.isdigit():
                # Digits accumulate rather than firing on the first one:
                # with twenty-odd entries, a menu where only 1 to 9 can be
                # typed is a menu where the numbers are decoration.
                candidate = typed + key
                if int(candidate) <= len(choices):
                    typed = candidate
                elif int(key) <= len(choices):
                    typed = key                     # start again from this digit
                if typed:
                    at = rows.index(choices[int(typed) - 1])
            elif key in ("\x7f", "\x08"):           # Backspace
                typed = typed[:-1]
                if typed:
                    at = rows.index(choices[int(typed) - 1])
            elif key == "enter":
                sys.stderr.write("\r\n")
                return choices[int(typed) - 1] if typed else rows[at]
            else:
                typed = ""
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def _step(rows: list, at: int, step: int) -> int:
    """The next pickable row in that direction, stopping at the ends."""
    index = at + step
    while 0 <= index < len(rows):
        if isinstance(rows[index], Choice):
            return index
        index += step
    return at


def _frame(title: str, rows: list, at: int, *, status: str = "", footer: str = "") -> list[str]:
    lines = ["", f"  {title}"]
    if status:
        lines += ["", *(f"  {line}" for line in status.splitlines())]
    number = 0
    for index, row in enumerate(rows):
        if isinstance(row, Heading):
            lines += ["", f"  {row.text}"]
            continue
        number += 1
        mark = ">" if index == at else " "
        line = f"{mark} {number:>2}  {row.label}"
        if row.note:
            line += f"   {row.note}"
        lines.append(f" {line}")
    if footer:
        lines += ["", f"  {footer}"]
    return lines


def _numbered(title: str, rows: list, choices: list, *, status: str = "") -> Choice | None:
    """The same menu, typed rather than arrowed."""
    for text in _frame(title, rows, -1, status=status,
                       footer="number to run · q to quit"):
        say(text)
    try:
        given = input("  > ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        say("")
        return None
    if given in ("q", "quit", "exit", ""):
        return None
    if given.isdigit() and 1 <= int(given) <= len(choices):
        return choices[int(given) - 1]
    # The subcommand's own name, for anyone who already knows it.
    named = [c for c in choices if c.argv and c.argv[0] == given]
    if named:
        return named[0]
    say(f"  ! {given!r} is not on the list")
    return None


def menu(title: str, rows_for, runner, *, status_for=None) -> int:
    """Show the menu until it is left, running what is picked. The last exit code.

    ``rows_for`` and ``status_for`` are called again on every pass, so the
    list and the summary above it reflect what the last thing picked actually
    did rather than what was true when the launcher started.
    """
    code = 0
    while True:
        try:
            status = status_for() if status_for is not None else ""
        except Exception as exc:                     # noqa: BLE001 – a summary, not the job
            status = f"! the summary could not be read: {type(exc).__name__}: {exc}"
        picked = pick(title, rows_for(), status=status)
        if picked is None:
            say("")
            return code
        argv = picked.build()
        if argv is None:
            continue
        say(f"\n$ {Path(sys.argv[0]).name} {' '.join(argv)}")
        try:
            code = runner(argv)
        except SystemExit as exc:                    # argparse, on a bad answer
            code = int(exc.code or 0)
        except KeyboardInterrupt:
            say("\n** stopped")
            code = 130
        say(f"\n-- exit {code}")
        try:
            input("  Return for the menu, Ctrl-C to leave: ")
        except (EOFError, KeyboardInterrupt):
            say("")
            return code
