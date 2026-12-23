"""Checking who signed something: Ed25519, and the minisign files built on it.

Horizon signs its builds, and the authors of some of its mods sign those. Only
checking is done here, which holds no secret and needs no speed – so it is
written out rather than asking everybody to have a library for it. The
arithmetic is RFC 8032's.
"""

from __future__ import annotations

import base64
import binascii
import hashlib

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_ROOT = pow(2, (_P - 1) // 4, _P)


def _x(y: int, odd: int) -> int | None:
    """The x that goes with a y on the curve, or ``None`` when there is none."""
    if y >= _P:
        return None
    square = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if square == 0:
        return None if odd else 0
    x = pow(square, (_P + 3) // 8, _P)
    if (x * x - square) % _P:
        x = x * _ROOT % _P
    if (x * x - square) % _P:
        return None
    return _P - x if x & 1 != odd else x


def _point(raw: bytes) -> tuple[int, int, int, int] | None:
    if len(raw) != 32:
        return None
    number = int.from_bytes(raw, "little")
    y = number & ((1 << 255) - 1)
    x = _x(y, number >> 255)
    return None if x is None else (x, y, 1, x * y % _P)


def _add(p, q):
    a, b = (p[1] - p[0]) * (q[1] - q[0]) % _P, (p[1] + p[0]) * (q[1] + q[0]) % _P
    c, d = 2 * p[3] * q[3] * _D % _P, 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _times(n: int, p):
    out = (0, 1, 1, 0)
    while n:
        if n & 1:
            out = _add(out, p)
        p = _add(p, p)
        n >>= 1
    return out


_BASE_Y = 4 * pow(5, _P - 2, _P) % _P
_BASE_X = _x(_BASE_Y, 0) or 0
_BASE = (_BASE_X, _BASE_Y, 1, _BASE_X * _BASE_Y % _P)


def verify(key: bytes, message: bytes, signature: bytes) -> bool:
    """Whether ``signature`` is ``key``'s, over ``message``."""
    owner = _point(key)
    if owner is None or len(signature) != 64:
        return False
    r = _point(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if r is None or s >= _L:
        return False
    k = int.from_bytes(hashlib.sha512(signature[:32] + key + message).digest(), "little") % _L
    one, other = _times(s, _BASE), _add(r, _times(k, owner))
    return (one[0] * other[2] - other[0] * one[2]) % _P == 0 and (one[1] * other[2] - other[1] * one[2]) % _P == 0


def _decoded(text: str) -> bytes:
    try:
        return base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError):
        return b""


def verify_text(keys, message: bytes, signature: str) -> bool:
    """Whether any of ``keys`` – base64, as is the signature – made it."""
    raw = _decoded(signature)
    return any(verify(_decoded(key), message, raw) for key in keys)


def verify_minisign(key: str, message: bytes, signature: str) -> bool:
    """Whether a ``.minisig`` is by the holder of ``key`` – and its trusted comment as well.

    Both kinds there are: over the file itself, and over its hash.
    """
    owner = _decoded(key.strip().splitlines()[-1] if key.strip() else "")
    lines = signature.strip().splitlines()
    if len(owner) != 42 or owner[:2] != b"Ed" or len(lines) < 4:
        return False
    made = _decoded(lines[1])
    if len(made) != 74 or made[2:10] != owner[2:10] or made[:2] not in (b"Ed", b"ED"):
        return False
    if made[:2] == b"ED":
        message = hashlib.blake2b(message).digest()
    comment = lines[2].removeprefix("trusted comment: ").encode("utf-8")
    return verify(owner[10:], message, made[10:]) and verify(owner[10:], made[10:] + comment, _decoded(lines[3]))
