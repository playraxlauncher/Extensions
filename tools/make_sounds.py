#!/usr/bin/env python3
"""Make the sounds that extensions ship. They are worked out here and not recorded, so they are nobody's.

    python3 tools/make_sounds.py
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RATE = 22050


def bell(at: float, pitch: float, long: float) -> float:
    """A soft note: how loud it is ``at`` seconds after it was struck."""
    if not 0 <= at < long:
        return 0.0
    return min(1.0, at / 0.012) * math.exp(-at * 5.2) * (math.sin(math.tau * pitch * at) + 0.35 * math.sin(math.tau * pitch * 2 * at) * math.exp(-at * 4) + 0.12 * math.sin(math.tau * pitch * 3 * at) * math.exp(-at * 9))


def ring(path: Path) -> None:
    """Somebody calls: two times three notes, and then nothing for a while. It is played again and again."""
    notes = [(0.0, 659.3), (0.16, 830.6), (0.32, 987.8), (0.80, 659.3), (0.96, 830.6), (1.12, 987.8)]
    some = [sum(bell(i / RATE - start, pitch, 0.9) for start, pitch in notes) for i in range(round(RATE * 3.0))]
    most = max(map(abs, some))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(b"".join(struct.pack("<h", round(s / most * 20000)) for s in some))


if __name__ == "__main__":
    ring(REPO / "extensions" / "chats" / "assets" / "ring.wav")
