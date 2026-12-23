#!/usr/bin/env python3
"""Draw Luanti's logo, hero and cover, in the manner of its own icon.

Luanti has an icon and nothing else: no key art and no lettering. So the rest
is made to go with it – blocks seen from the same corner, in the same colours,
with a dark line of its own colour round every surface. The worlds are built
out of blocks and then looked at, which is why there is a renderer in here.

    python3 tools/draw_luanti.py                 # all of them
    python3 tools/draw_luanti.py logo            # just that one
"""

from __future__ import annotations

import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ASSETS = Path(__file__).resolve().parents[1] / "extensions" / "luanti" / "assets"
FINER = 2                           # drawn this much larger, and then made smaller

#: name: (the surface, the line round it). The icon's own colours, and what else a world needs in the same key.
BLOCKS = {
    "grass": ("#73d216", "#325b09"), "dirt": ("#e9b96e", "#573a0d"), "stone": ("#9a9c96", "#454b4d"),
    "sand": ("#fce94f", "#625802"), "water": ("#729fcf", "#19314b"), "leaves": ("#4e9a06", "#264a03"),
    "trunk": ("#c17d11", "#6b4201"), "cave": ("#2e3436", "#16191a"), "snow": ("#f4f8fb", "#5b7287"),
    "sandstone": ("#e6c35a", "#5e4a06"), "fall": ("#729fcf", "#19314b"), "plank": ("#d99a3d", "#5f3b05"),
    "roof": ("#cc4b3a", "#5a1710"), "window": ("#ffe9a0", "#6b4201"), "bloom": ("#ef5da8", "#7d1d4d"),
    "blossom": ("#f3a6c8", "#8a3a62"), "cactus": ("#4e9a06", "#264a03"), "cloud": ("#ffffff", "#dbeaf5"),
    "letter": ("#fbf7ea", "#4a3a1c"), "turf": ("#73d216", "#325b09"), "path": ("#d8a55a", "#573a0d"),
}
#: What some look like from the side, where the icon has them so.
SIDES = {"grass": "dirt", "sand": "sandstone"}
NAMES = ["air", *BLOCKS]
NUMBER = {name: i for i, name in enumerate(NAMES)}


def rgb(text: str) -> np.ndarray:
    return np.array([int(text[i:i + 2], 16) for i in (1, 3, 5)], float)


SURFACE = np.array([[0, 0, 0], *(rgb(a) for a, _b in BLOCKS.values())])
LINE = np.array([[0, 0, 0], *(rgb(b) for _a, b in BLOCKS.values())])


class View:
    """Where a block ends up in the picture: how far one step of x, y and z goes, and what is seen of it."""

    def __init__(self, x: tuple[float, float], y: tuple[float, float], z: tuple[float, float],
                 light: tuple[float, float, float]):
        self.axes = np.array([x, y, z], float)
        self.light = light                       # of the top, of the side towards x, of the side towards y

    def at(self, x: float, y: float, z: float, size: float) -> tuple[float, float]:
        ax = self.axes
        return (size * (x * ax[0][0] + y * ax[1][0] + z * ax[2][0]), size * (x * ax[0][1] + y * ax[1][1] + z * ax[2][1]))


C30 = math.cos(math.radians(30))
CORNER = View((C30, 0.5), (-C30, 0.5), (0.0, -1.0), (1.0, 0.80, 0.92))          # the icon's
FRONT = View((1.0, 0.0), (0.0, 0.34), (0.0, -1.0), (1.0, 0.7, 1.0))             # from ahead and a little above
SUN = np.array([-0.55, 0.28, 1.0])                                              # which way to it from a block


# ── looking at blocks ────────────────────────────────────────────────────────
def render(world: np.ndarray, size: float, view: View = CORNER, line: float = 0.10, *, shade: float = 0.72,
           shadows: bool = True, grain: float = 0.022) -> tuple[Image.Image, tuple[float, float]]:
    """``world[x, y, z]`` as a picture, ``size`` pixels to a block, and where its first corner is in that."""
    s = size * FINER
    nx, ny, nz = world.shape
    padded = np.pad(world, 1)
    solid = padded > 0
    inner = padded[1:-1, 1:-1, 1:-1]
    faces = []                                   # depth, x, y, z, side, block
    for side, step in enumerate(((0, 0, 1), (1, 0, 0), (0, 1, 0))):
        if side == 1 and not view.axes[1][0]:    # edge on: there is nothing of it to be seen
            continue
        near = padded[1 + step[0]:nx + 1 + step[0], 1 + step[1]:ny + 1 + step[1], 1 + step[2]:nz + 1 + step[2]]
        for x, y, z in np.argwhere((inner > 0) & (near == 0)):
            block = inner[x, y, z]
            if side and NAMES[block] in SIDES:
                block = NUMBER[SIDES[NAMES[block]]]
            faces.append((x + y + z, x, y, z, side, block))
    faces.sort(key=lambda f: (f[0], f[4]))
    f = np.array(faces, dtype=np.int64)
    corners = np.array([view.at(x, y, z, s) for x in (0, nx) for y in (0, ny) for z in (0, nz)])
    low = corners.min(0) - 4 * FINER
    w, h = (int(v) for v in np.ceil(corners.max(0) + 4 * FINER - low))
    seen = Image.new("I", (w, h), 0)
    pen = ImageDraw.Draw(seen)
    shapes = (((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)),
              ((0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1)))
    for number, (_d, x, y, z, side, _b) in enumerate(faces, start=1):
        points = [view.at(x + a, y + b, z + c, s) for a, b, c in shapes[side]]
        pen.polygon([(px - low[0], py - low[1]) for px, py in points], fill=number)
    seen = np.asarray(seen)
    f = np.vstack([np.zeros((1, 6), np.int64), f])
    side, block = f[:, 4], f[:, 5]
    level = np.where(side == 0, f[:, 3], np.where(side == 1, f[:, 1], f[:, 2]))
    falls = block == NUMBER["fall"]
    thing = np.where(falls, NUMBER["water"], block)                                          # a fall is the pond it comes from
    surface = np.where(np.arange(len(f)) > 0, 1 + side + 3 * (level + 512 * thing), 0)       # one flat piece of one thing

    light = np.array(view.light)[side]
    rng = np.random.default_rng(7)
    light = light * (1 + rng.normal(0, grain, len(f)))
    # Falling water is as bright as the pond, and uneven from side to side instead of from block to block.
    streaks = 1 + np.random.default_rng(3).normal(0, grain, (nx, ny))
    light = np.where(falls & (side > 0), np.where(side == 1, 0.9, 1.0) * streaks[f[:, 1], f[:, 2]], light)
    colour = SURFACE[block] * light[:, None]
    picture = colour[seen]
    where, turned = _places(f, seen, low, view, s)
    if shadows:
        picture *= np.where(falls[seen] & (turned > 0), 1.0, _shadow(solid, seen, where, turned, s, shade))[..., None]

    # The line belongs to whichever surface is nearer, and lies inside it.
    # Where two of them meet neither is, and then it is the upper one's.
    piece, close = surface[seen], where.sum(2)
    first = np.where(seen > 0, 3 - turned, 0)
    edge = np.zeros(seen.shape, bool)
    r = max(1.0, line * s)
    for radius in (r, r * 0.55):
        for k in range(20 if radius == r else 10):
            a = 2 * math.pi * k / (20 if radius == r else 10)
            dx, dy = round(radius * math.cos(a)), round(radius * math.sin(a))
            other, ahead = _moved(piece, dx, dy), close - _moved(close, dx, dy)
            meets = np.abs(ahead) < 0.75
            mine = first * 100000 + piece > _moved(first, dx, dy) * 100000 + other
            edge |= (other != piece) & ((other == 0) | np.where(meets, mine, ahead > 0))
    edge &= piece > 0
    picture[edge] = (LINE[block] * (0.6 + 0.4 * light[:, None]))[seen][edge]

    out = np.dstack([np.clip(picture, 0, 255), np.where(seen > 0, 255, 0)]).astype(np.uint8)
    image = Image.fromarray(out, "RGBA")
    image = image.resize((max(1, w // FINER), max(1, h // FINER)), Image.Resampling.BOX)
    box = image.getbbox()
    return image.crop(box), (-low[0] / FINER - box[0], -low[1] / FINER - box[1])


def _moved(a: np.ndarray, dx: int, dy: int) -> np.ndarray:
    out = np.zeros_like(a)
    h, w = a.shape
    out[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)] = \
        a[max(0, dy):h - max(0, -dy), max(0, dx):w - max(0, -dx)]
    return out


def _places(f, seen, low, view, s) -> tuple[np.ndarray, np.ndarray]:
    """Which spot of the world each dot of the picture shows, and which way the surface there faces."""
    py, px = np.nonzero(seen)
    n = seen[py, px]
    qx, qy = (px + low[0]) / s, (py + low[1]) / s
    side = f[n, 4]
    # On a surface one of the three is known, and the picture says the other two.
    known = np.where(side == 0, f[n, 3] + 1, np.where(side == 1, f[n, 1] + 1, f[n, 2] + 1)).astype(float)
    pos = np.zeros((len(n), 3))
    for which, (i, j, k) in enumerate(((0, 1, 2), (1, 2, 0), (0, 2, 1))):
        m = side == which
        u, v, fixed = view.axes[i], view.axes[j], view.axes[k]
        rx, ry = qx[m] - known[m] * fixed[0], qy[m] - known[m] * fixed[1]
        det = u[0] * v[1] - u[1] * v[0]
        pos[m, i], pos[m, j], pos[m, k] = (rx * v[1] - ry * v[0]) / det, (u[0] * ry - u[1] * rx) / det, known[m]
    where, turned = np.full((*seen.shape, 3), -1e6, np.float32), np.zeros(seen.shape, np.int64)
    where[py, px], turned[py, px] = pos, side
    return where, turned


def _shadow(solid, seen, where, turned, s, shade) -> np.ndarray:
    """How much sun each dot gets: it walks from there towards it, and stops at the first block in the way."""
    small = seen[::2, ::2]                       # shadows need not be as fine as lines
    py, px = np.nonzero(small)
    normal = np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0]], float)[turned[::2, ::2][py, px]]
    lit = np.ones(len(py), bool)
    at = where[::2, ::2][py, px] + normal * 0.02 + 1                # the grid has an empty block all round it
    stride = SUN / np.abs(SUN).max() * 0.24
    limit = np.array(solid.shape) - 1
    for _ in range(int((solid.shape[2] - at[:, 2].min()) / 0.24) + 2):
        at += stride
        cell = np.clip(at.astype(int), 0, limit)
        lit &= ~solid[cell[:, 0], cell[:, 1], cell[:, 2]]
    out = np.ones(small.shape)
    out[py, px] = np.where(lit, 1.0, shade)
    big = Image.fromarray((out * 255).astype(np.uint8)).resize((seen.shape[1], seen.shape[0]), Image.Resampling.BILINEAR)
    return np.asarray(big.filter(ImageFilter.GaussianBlur(0.05 * s))) / 255.0


# ── building worlds ──────────────────────────────────────────────────────────
def noise(n: int, cell: float, rng) -> np.ndarray:
    """Hills: soft, between nought and one."""
    m = int(n / cell) + 3
    grid = rng.random((m, m))
    t = np.arange(n) / cell
    i, u = t.astype(int), t % 1
    u = u * u * (3 - 2 * u)
    rows = grid[i] * (1 - u)[:, None] + grid[i + 1] * u[:, None]
    return rows[:, i] * (1 - u) + rows[:, i + 1] * u


class Island:
    """A piece of a world, hanging in the air. ``ground`` is the first empty block above every place on it."""

    def __init__(self, n: int, seed: int, *, top: str, deep: int, hills: int = 3, high: int = 26, squash: float = 1.0):
        rng = self.rng = np.random.default_rng(seed)
        self.n, self.floor = n, deep + 2
        self.world = np.zeros((n, n, deep + high), np.int64)
        g = np.arange(n) - (n - 1) / 2
        far = np.hypot(g[:, None], g[None, :] * squash) / (n / 2)
        far = far + (noise(n, n / 5, rng) - 0.5) * 0.34
        self.inside = far < 0.9
        for _ in range(3):                       # single blocks sticking out are only untidy
            p = np.pad(self.inside, 1).astype(int)
            beside = p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]
            self.inside = np.where(beside >= 3, True, np.where(beside <= 1, False, self.inside))
        rise = np.floor(noise(n, n / 3.2, rng) * (hills + 0.99)).astype(int)
        hang = deep * np.clip(1 - far / 0.95, 0, 1) ** 0.62 * (0.62 + 0.5 * noise(n, 4.6, rng))
        hang = np.maximum(2, (hang / 2).round() * 2).astype(int)                 # in steps of two, for the same reason
        self.ground = np.where(self.inside, self.floor + rise, 0)
        for x, y in np.argwhere(self.inside):
            t, b = self.ground[x, y], max(0, self.floor - hang[x, y])
            self.world[x, y, b:t] = NUMBER["stone"]
            self.world[x, y, max(b, t - 3 - (x * 7 + y * 3) % 2):t] = NUMBER["dirt"]
            self.world[x, y, t - 1] = NUMBER[top]

    def put(self, x: int, y: int, z: int, name: str) -> None:
        if 0 <= x < self.n and 0 <= y < self.n and 0 <= z < self.world.shape[2]:
            self.world[x, y, z] = NUMBER[name]

    def box(self, x, y, z, w, d, h, name: str) -> None:
        self.world[max(0, x):x + w, max(0, y):y + d, max(0, z):z + h] = NUMBER[name]

    def level(self, x0: int, y0: int, x1: int, y1: int, to: int, top: str) -> None:
        """Make a piece of it flat, for something to stand on."""
        for x in range(x0, x1):
            for y in range(y0, y1):
                if 0 <= x < self.n and 0 <= y < self.n and self.inside[x, y]:
                    self.world[x, y, to:] = 0
                    self.world[x, y, self.floor - 1:to] = NUMBER["dirt"]
                    self.world[x, y, to - 1] = NUMBER[top]
                    self.ground[x, y] = to

    def tree(self, x: int, y: int, tall: int = 3, wide: int = 3, leaves: str = "leaves") -> None:
        if not (0 <= x < self.n and 0 <= y < self.n and self.inside[x, y]):
            return
        z, r = self.ground[x, y], wide // 2
        self.box(x, y, z, 1, 1, tall, "trunk")
        self.box(x - r, y - r, z + tall, wide, wide, wide, leaves)
        if wide > 3:
            self.box(x - r + 1, y - r + 1, z + tall + wide, wide - 2, wide - 2, 1, leaves)

    def cactus(self, x: int, y: int, tall: int = 3) -> None:
        if 0 <= x < self.n and 0 <= y < self.n and self.inside[x, y]:
            self.box(x, y, self.ground[x, y], 1, 1, tall, "cactus")

    def fill(self, to: int, x0: int = 0, y0: int = 0, x1: int = 99, y1: int = 99) -> None:
        """Bring what lies lower than ``to`` up to it, so that a pond has no pit beside it."""
        for x, y in np.argwhere(self.inside & (self.ground < to)):
            if x0 <= x < x1 and y0 <= y < y1:
                self.level(x, y, x + 1, y + 1, to, "grass")

    def pond(self, x0: int, y0: int, x1: int, y1: int, at: int, shape=None) -> None:
        for x in range(x0, x1):
            for y in range(y0, y1):
                if 0 <= x < self.n and 0 <= y < self.n and self.inside[x, y] and (shape is None or shape(x, y)):
                    self.world[x, y, at:] = 0
                    self.world[x, y, at - 1] = NUMBER["water"]
                    self.ground[x, y] = 0

    def fall(self, x0: int, x1: int, below: int) -> None:
        """Lead a pond to the edge and let it run over, down to ``below`` blocks under the island."""
        self.world = np.pad(self.world, ((0, 0), (0, 0), (below, 0)))
        self.ground[self.ground > 0] += below
        self.floor += below
        wet = np.argwhere(self.world == NUMBER["water"])
        level = int(wet[:, 2].max())
        edge = min(int(wet[:, 1].max()) + 2, self.n - 1)
        for x in range(x0 - 1, x1 + 1):          # with a bank on either side
            channel = x0 <= x < x1
            for y in range(int(wet[:, 1].min()), edge):
                if self.world[x, y, level] == NUMBER["water"] or (y < wet[:, 1].max() - 1 and self.inside[x, y]):
                    continue
                self.world[x, y, level - 2:level] = NUMBER["dirt"]
                self.world[x, y, level:] = 0
                self.world[x, y, level] = NUMBER["water" if channel else "grass"]
                self.ground[x, y] = 0 if channel else level + 1
        for x in range(x0 - 1, self.n):          # nothing stands in front of it
            self.world[x, edge + max(0, x - x1):, :] = 0
        self.world[x0:x1, edge, :level + 1] = NUMBER["fall"]

    def cave(self, x: int, y: int, z: int) -> tuple[float, float, float]:
        """A way into the rock, as on the icon: dark, stepped at the top, and not empty. Where the eyes are."""
        self.box(x - 2, y - 3, z, 9, 4, 5, "stone")
        self.box(x - 1, y - 3, z + 5, 7, 4, 1, "stone")
        self.box(x, y, z, 5, 1, 3, "cave")
        self.box(x + 1, y, z + 3, 3, 1, 1, "cave")
        self.world[max(0, x - 2):x + 7, y + 1:y + 4, z:] = 0
        return x + 2.1, y + 1, z + 2.1

    def mountain(self, cx: float, cy: float, r: float, tall: int, snow: float = 0.5) -> None:
        bumps = noise(self.n, 4.5, self.rng)
        for x, y in np.argwhere(self.inside):
            up = min(0.88, 1 - math.hypot(x - cx, y - cy) / r)                       # cut off short of a needle
            if up <= 0:
                continue
            h = int(tall * up ** 1.2 * (0.78 + 0.4 * bumps[x, y]) / 2) * 2                # in steps two blocks high
            z = self.ground[x, y]
            if h < 1 or not z:
                continue
            self.world[x, y, z - 1:z + h] = NUMBER["stone"]
            if h > tall * snow:
                self.world[x, y, z + int(tall * snow):z + h] = NUMBER["snow"]
            self.ground[x, y] = z + h

    def house(self, x: int, y: int) -> None:
        z = self.ground[x, y]
        self.level(x - 1, y - 1, x + 6, y + 6, z, "grass")
        self.box(x, y, z, 5, 4, 3, "plank")
        for corner in ((x, y), (x + 4, y), (x, y + 3), (x + 4, y + 3)):
            self.box(*corner, z, 1, 1, 3, "trunk")
        self.box(x + 2, y + 3, z, 1, 1, 2, "cave")
        self.put(x + 4, y + 1, z + 1, "window")
        self.put(x + 4, y + 2, z + 1, "window")
        for k in range(3):
            self.box(x - 1, y - 1 + k, z + 3 + k, 7, 6 - 2 * k, 1, "roof")
        self.box(x + 4, y + 1, z + 5, 1, 1, 2, "stone")

    def scatter(self, name: str, share: float, on: str) -> None:
        for x, y in np.argwhere(self.inside):
            z = self.ground[x, y]
            if z and self.world[x, y, z - 1] == NUMBER[on] and self.world[x, y, z] == 0 and self.rng.random() < share:
                self.put(x, y, z, name)


# ── putting a picture together ───────────────────────────────────────────────
def sky(w: int, h: int, top: str = "#1f5f95", middle: str = "#5fa9cf", bottom: str = "#cfeef0",
        sun: tuple[float, float] | None = None) -> Image.Image:
    t = np.linspace(0, 1, h)[:, None, None]
    a, b, c = rgb(top), rgb(middle), rgb(bottom)
    out = np.where(t < 0.55, a + (b - a) * (t / 0.55), b + (c - b) * ((t - 0.55) / 0.45))
    out = np.repeat(out, w, axis=1)
    if sun is not None:
        yy, xx = np.mgrid[0:h, 0:w]
        glow = 0.75 * np.exp(-(((xx - sun[0] * w) / (0.36 * w)) ** 2 + ((yy - sun[1] * h) / (0.62 * h)) ** 2))[..., None]
        out = out + (rgb("#e4f8ff") - out) * glow
    out += np.random.default_rng(1).normal(0, 0.7, (h, w, 1))                   # or a gradient this wide has stripes
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)).convert("RGBA")


def hazed(image: Image.Image, much: float, colour: str = "#a9d6e6") -> Image.Image:
    """Further away."""
    a = np.asarray(image).astype(float)
    a[..., :3] += (rgb(colour) - a[..., :3]) * much
    return Image.fromarray(a.astype(np.uint8), "RGBA")


def cloud(seed: int, n: int, size: float) -> Image.Image:
    rng = np.random.default_rng(seed)
    world = np.zeros((n, n, 3), np.int64)
    shape = noise(n, 3.2, rng)
    g = np.arange(n) - n / 2
    inside = np.hypot(g[:, None] * 0.8, g[None, :] * 1.5) / (n / 2) + (shape - 0.5) * 0.8 < 0.62
    world[inside, 0] = NUMBER["cloud"]
    world[inside & (shape > 0.55), 1] = NUMBER["cloud"]
    image, _ = render(world, size, line=0.05, shadows=False, grain=0.0)
    return image


def put(canvas: Image.Image, image: Image.Image, cx: float, cy: float, alpha: float = 1.0, *, top: bool = False) -> None:
    """``image`` with its middle, or its ``top``, at a place given as shares of the canvas."""
    if alpha < 1:
        image = image.copy()
        image.putalpha(image.getchannel("A").point(lambda v: int(v * alpha)))
    at = (round(cx * canvas.width - image.width / 2), round(cy * canvas.height - (0 if top else image.height / 2)))
    layer = Image.new("RGBA", canvas.size)
    layer.paste(image, at)
    canvas.alpha_composite(layer)


# ── the pictures ─────────────────────────────────────────────────────────────
def eyes(image: Image.Image, corner: tuple[float, float], at: tuple[float, float, float], size: float,
         view: View = CORNER) -> None:
    """The two red marks in the dark on Luanti's icon."""
    big = Image.new("RGBA", (image.width * 4, image.height * 4))
    pen = ImageDraw.Draw(big)
    for along in (0.0, 0.55):
        points = [view.at(at[0] + along + a, at[1], at[2] + b, size) for a, b in ((0, 0), (0.22, 0), (0.22, 0.34), (0, 0.34))]
        pen.polygon([((x + corner[0]) * 4, (y + corner[1]) * 4) for x, y in points], fill=(239, 41, 41, 255))
    image.alpha_composite(big.resize(image.size, Image.Resampling.LANCZOS))


def meadow(size: float) -> Image.Image:
    """Where somebody lives."""
    a = Island(26, 5, top="grass", deep=13, hills=3)
    a.fill(a.floor + 1)
    a.pond(8, 14, 19, 23, a.floor + 1, lambda x, y: math.hypot((x - 13) / 4.9, (y - 18) / 3.9) < 1)
    a.fall(12, 15, 30)
    a.house(6, 6)
    for x, y, tall, wide in ((18, 6, 3, 5), (19, 12, 3, 3), (4, 15, 2, 3), (15, 3, 3, 3), (22, 17, 2, 3)):
        a.tree(x, y, tall, wide)
    return render(a.world, size)[0]


def peaks(size: float) -> Image.Image:
    """Snow on top, and a cave with something in it."""
    a = Island(26, 11, top="grass", deep=14, hills=1, high=36)
    a.rng.random(int(a.inside.sum()))            # past the numbers that make a flatter mountain
    a.mountain(9, 9, 12.5, 20)
    red = a.cave(6, 17, a.floor + 1)
    for x, y, tall, wide in ((20, 8, 3, 3), (22, 14, 2, 3), (18, 20, 3, 3)):
        a.tree(x, y, tall, wide)
    image, corner = render(a.world, size)
    eyes(image, corner, red, size)
    return image


def desert(size: float) -> Image.Image:
    a = Island(20, 23, top="sand", deep=10, hills=2)
    for x, y, tall in ((5, 12, 4), (12, 6, 3), (15, 13, 5), (9, 15, 2)):
        a.cactus(x, y, tall)
    a.pond(8, 8, 12, 11, a.floor + 1)
    return render(a.world, size)[0]


def orchard(size: float, n: int = 16) -> Image.Image:
    a = Island(n, 31, top="grass", deep=9, hills=1)
    a.tree(5, 6, 3, 5, "blossom")
    a.tree(11, 9, 2, 3, "blossom")
    return render(a.world, size)[0]


def home(size: float) -> Image.Image:
    """A little of everything, as the icon has it: grass, sand, water, trees and cacti."""
    a = Island(26, 5, top="grass", deep=18, hills=1, high=26)
    for x in range(17, 26):
        for y in range(9, 26):
            if a.inside[x, y] and x - y * 0.25 > 14:
                a.level(x, y, x + 1, y + 1, a.floor + 1, "sand")
    a.fill(a.floor + 1)
    a.pond(6, 13, 17, 22, a.floor + 1, lambda x, y: math.hypot((x - 11.5) / 4.6, (y - 17) / 3.9) < 1)
    a.fall(11, 14, 40)
    a.house(7, 5)
    for x, y, tall, wide in ((17, 5, 3, 5), (3, 10, 3, 3), (4, 16, 2, 3)):
        a.tree(x, y, tall, wide)
    for x, y, tall in ((21, 11, 4), (19, 17, 3), (23, 15, 2)):
        a.cactus(x, y, tall)
    return render(a.world, size)[0]


LETTERS = {
    "L": ["##....", "##....", "##....", "##....", "##....", "##....", "##....", "######", "######"],
    "U": ["##...##", "##...##", "##...##", "##...##", "##...##", "##...##", "##...##", "#######", ".#####."],
    "A": [".#####.", "#######", "##...##", "##...##", "#######", "#######", "##...##", "##...##", "##...##"],
    "N": ["##....##", "###...##", "####..##", "#####.##", "##.#####", "##..####", "##...###", "##....##", "##....##"],
    "T": ["########", "########", "...##...", "...##...", "...##...", "...##...", "...##...", "...##...", "...##..."],
    "I": ["##", "##", "##", "##", "##", "##", "##", "##", "##"],
}


def logo(size: float = 34) -> Image.Image:
    """The name in blocks, with grass on top and the icon's things living in it."""
    tall, gap, thick, above = 9, 2, 3, 6
    wide = sum(len(LETTERS[c][0]) for c in "LUANTI") + gap * 5
    world = np.zeros((wide + 2, thick + 2, tall + above), np.int64)
    rng = np.random.default_rng(4)
    x, at = 1, {}
    for c in "LUANTI":
        rows = LETTERS[c]
        at.setdefault(c, x)
        for i in range(len(rows[0])):
            column = [rows[tall - 1 - z][i] == "#" for z in range(tall)]
            for z, there in enumerate(column):
                if not there:
                    continue
                world[x + i, 1:1 + thick, z] = NUMBER["letter"]
                if z == tall - 1 or not column[z + 1]:
                    hang = 1 + (rng.random() < 0.42)
                    if z >= hang - 1 and (z == tall - 1 or c == "L"):
                        world[x + i, 1:1 + thick, z + 1 - hang:z + 1] = NUMBER["turf"]
        x += len(rows[0]) + gap
    world[at["U"] + 2:at["U"] + 5, 1:thick, 2:6] = NUMBER["water"]
    world[at["A"] + 2:at["A"] + 5, 1:thick, 0:3] = NUMBER["cave"]
    tx = at["L"] + 4                             # on its foot, where there is room for one
    world[tx, 2, 2:4] = NUMBER["trunk"]
    world[tx - 1:tx + 2, 1:4, 4:7] = NUMBER["leaves"]
    world[at["I"], 2, tall:tall + 3] = NUMBER["cactus"]
    view = View((1.0, 0.0), (-0.20, 0.36), (0.0, -1.0), (1.0, 0.62, 1.0))
    image, corner = render(world, size, view, line=0.085, shade=0.80, grain=0.012)
    eyes(image, corner, (at["A"] + 3.05, thick, 1.25), size, view)
    # A dark edge all round it, so that it can be read on anything.
    edge = round(size * 0.36)
    out = Image.new("RGBA", (image.width + edge * 4, image.height + edge * 4))
    out.paste(image, (edge * 2, edge * 2))
    shape = out.getchannel("A").point(lambda v: 255 if v > 100 else 0)
    yy, xx = np.mgrid[-edge:edge + 1, -edge:edge + 1]
    ring = np.argwhere(np.abs(np.hypot(xx, yy) - edge) < 0.8) - edge
    solid = np.asarray(shape) > 0
    grown = solid.copy()
    for dy, dx in ring:
        grown |= _moved(solid, int(dx), int(dy))
    mask = Image.fromarray((grown * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8))
    back = Image.new("RGBA", out.size, "#1c1509")
    back.putalpha(mask)
    soft = Image.new("RGBA", out.size, (0, 0, 0, 0))
    soft.putalpha(mask.filter(ImageFilter.GaussianBlur(edge * 0.7)).point(lambda v: int(v * 0.45)))
    soft = Image.alpha_composite(soft, back)
    soft.alpha_composite(out)
    return soft.crop(soft.getbbox())


def _drawn(job) -> Image.Image:
    return globals()[job[0]](*job[1:])


def gather(jobs: list[tuple]) -> list[Image.Image]:
    """Several drawings at the same time."""
    with ProcessPoolExecutor(5) as pool:
        return list(pool.map(_drawn, jobs))


def hero() -> Image.Image:
    """Worlds hanging either side, and room between them for a name."""
    out = sky(3840, 1240, sun=(0.5, 0.42))
    clouds = ((3, 20, 17, 0.35, 0.15, 0.9), (8, 24, 14, 0.635, 0.10, 0.85), (5, 16, 18, 0.055, 0.13, 0.9),
              (9, 22, 17, 0.955, 0.17, 0.9))
    far = (("desert", 16, 0.402, 0.71, 0.20), ("orchard", 16, 0.606, 0.73, 0.20), ("orchard", 9, 0.505, 0.74, 0.42))
    drawn = gather([*(("cloud", *c[:3]) for c in clouds), *(f[:2] for f in far), ("meadow", 33), ("peaks", 32)])
    for image, c in zip(drawn, clouds, strict=False):
        put(out, image, *c[3:])
    for image, f in zip(drawn[len(clouds):], far, strict=False):
        put(out, hazed(image, f[4]), f[2], f[3])
    put(out, drawn[-2], 0.195, 0.145, top=True)
    put(out, drawn[-1], 0.815, 0.575)
    return out.convert("RGB")


def cover() -> Image.Image:
    """One world with everything on it, and its name over it."""
    out = sky(1200, 1800, sun=(0.5, 0.45))
    clouds = ((3, 18, 12, 0.12, 0.345, 0.9), (8, 20, 11, 0.90, 0.36, 0.85), (5, 14, 10, 0.82, 0.045, 0.7))
    images = gather([*(("cloud", *c[:3]) for c in clouds), ("orchard", 11), ("desert", 9), ("home", 29), ("logo", 26)])
    for image, c in zip(images, clouds, strict=False):
        put(out, image, *c[3:])
    put(out, hazed(images[3], 0.3), 0.15, 0.90)
    put(out, hazed(images[4], 0.35), 0.86, 0.915)
    put(out, images[5], 0.5, 0.33, top=True)
    name = images[6]
    name = name.resize((1060, round(name.height * 1060 / name.width)), Image.Resampling.LANCZOS)
    put(out, name, 0.5, 0.175)
    return out.convert("RGB").resize((600, 900), Image.Resampling.LANCZOS)


def main() -> int:
    wanted = sys.argv[1:] or ["logo", "hero", "cover"]
    if "logo" in wanted:
        logo().save(ASSETS / "logo.png", optimize=True)
    if "hero" in wanted:
        hero().save(ASSETS / "hero.jpg", quality=90, subsampling=0, optimize=True)
    if "cover" in wanted:
        cover().save(ASSETS / "cover.jpg", quality=92, subsampling=0, optimize=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
