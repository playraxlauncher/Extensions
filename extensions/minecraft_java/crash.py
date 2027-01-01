"""Saying why a game that just closed crashed, in a sentence.

Minecraft writes a crash report; the JVM writes ``hs_err_pid*.log`` when it
dies underneath the game. Both are long. This picks out what somebody can
act on – usually which mod broke – and leaves the rest to the log viewer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from playrax.api import tr

_MIXIN_MOD = re.compile(r"Mixin \[[^\n]*?from mod (?P<mod>[\w.\-]+)")
_MOD_FAILED = re.compile(r"(?:mod|Mod) (?:file )?['\"“]?(?P<mod>[\w.\-]+)['\"”]? (?:failed|has failed|crashed)")
_REQUIRES = re.compile(r"Mod ['\"“]?(?P<mod>[^'\"”]+)['\"”]? \((?P<id>[\w\-]+)\) [\d.\w+\-]* ?requires (?P<what>.+)")
_ALREADY_LOADED = re.compile(r"(?P<config>[\w.\-]+\.json):\w+ target \S+ was already transformed")
_FABRIC_REQ = re.compile(r"- Mod '(?P<mod>[^']+)' \((?P<id>[^)]+)\) [^ ]+ requires (?P<what>.+)")


_CRASH_MARKERS = ("has crashed!", "Game crashed", "MixinApplyError", "Critical injection failure",
                  "Exception in thread \"main\"", "---- Minecraft Crash Report ----")


@dataclass
class Diagnosis:
    title: str
    text: str
    file: Path | None = None


def newest(game_dir: Path, since: float) -> Path | None:
    """The crash report or JVM error log written after ``since``, if any."""
    found: list[Path] = []
    for pattern in ("crash-reports/crash-*.txt", "hs_err_pid*.log"):
        for p in game_dir.glob(pattern):
            try:
                if p.stat().st_mtime >= since - 2:
                    found.append(p)
            except OSError:
                pass
    return max(found, key=lambda p: p.stat().st_mtime, default=None)


def diagnose(game_dir: Path, since: float, log_lines: list[str] | None = None) -> Diagnosis | None:
    report = newest(game_dir, since)
    text = ""
    if report is None:
        # Some games (Better than Adventure!) only say so in their log, and exit normally.
        latest = game_dir / "logs" / "latest.log"
        try:
            if latest.stat().st_mtime >= since - 2:
                body = latest.read_text(encoding="utf-8", errors="replace")[-400_000:]
                if any(m in body for m in _CRASH_MARKERS):
                    text = body
                    report = latest
        except OSError:
            pass
    if report is not None and not text:
        try:
            text = report.read_text(encoding="utf-8", errors="replace")[:200_000]
        except OSError:
            text = ""
    if not text and log_lines:
        text = "\n".join(log_lines[-400:])
    if not text:
        return None
    if report is not None and report.name.startswith("hs_err_pid"):
        problem = re.search(r"^# Problematic frame:\n#\s*(.+)$", text, re.M)
        return Diagnosis(tr("mc_c_java"),
                         tr("mc_c_runtime") + (f" in {problem.group(1).strip()}" if problem else "")
                         + tr("mc_c_java_why"), report)
    missing = _FABRIC_REQ.findall(text) or _REQUIRES.findall(text)
    if missing:
        mod, _mid, what = missing[0]
        return Diagnosis(tr("mc_c_missing"),
                         f"{mod} requires {what.strip().rstrip('.')}.", report)
    m = _ALREADY_LOADED.search(text)
    if m:
        config = m.group("config")
        mod = re.sub(r"(^mixins?\.|\.mixins?\.json$|\.json$|\.client|\.common)", "", config) or config
        return Diagnosis(tr("mc_c_clash"),
                         tr("mc_c_clash_why", mod=mod, config=config), report)
    m = _MIXIN_MOD.search(text)
    if m:
        return Diagnosis(tr("mc_c_broke", mod=m.group('mod')),
                         tr("mc_c_broke_why", mod=m.group('mod')), report)
    m = _MOD_FAILED.search(text)
    if m:
        return Diagnosis(tr("mc_c_failed", mod=m.group('mod')), tr("mc_c_failed_why"), report)
    desc = re.search(r"^Description: (.+)$", text, re.M)
    exc = re.search(r"^((?:[\w$]+\.)+[\w$]*(?:Exception|Error)[^\n]*)$", text, re.M)
    if desc or exc:
        detail = (exc.group(1).strip() if exc else "")[:300]
        return Diagnosis(f"Minecraft crashed: {desc.group(1).strip()}" if desc else tr("mc_c_crashed"),
                         detail or tr("mc_c_report"), report)
    return None
