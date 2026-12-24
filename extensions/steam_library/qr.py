"""A QR code for a short address, so that nothing has to be installed to show one.

Bytes only, error correction M, versions 1 to 10: up to 213 characters, where
Steam's address has forty.
"""

from __future__ import annotations

# for each version: (error correction bytes per block, [data bytes of each block]) at level M
_BLOCKS = {1: (10, [16]), 2: (16, [28]), 3: (26, [44]), 4: (18, [32, 32]), 5: (24, [43, 43]), 6: (16, [27] * 4), 7: (18, [31] * 4),
           8: (22, [38, 38, 39, 39]), 9: (22, [36, 36, 36, 37, 37]), 10: (26, [43, 43, 43, 43, 44])}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46],
          10: [6, 28, 50]}
_MASKS = (lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
          lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: r * c % 2 + r * c % 3 == 0,
          lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0)

_EXP, _LOG = [0] * 512, [0] * 256
_value = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _value
    _LOG[_value] = _i
    _value = _value << 1 ^ (0x11D if _value & 0x80 else 0)


def _correction(data: list[int], count: int) -> list[int]:
    generator = [1]
    for i in range(count):
        longer = [*generator, 0]
        for j, term in enumerate(generator):
            if term:
                longer[j + 1] ^= _EXP[_LOG[term] + i]
        generator = longer
    rest = [*data, *[0] * count]
    for i in range(len(data)):
        lead = rest[i]
        if lead:
            for j, term in enumerate(generator):
                rest[i + j] ^= _EXP[_LOG[term] + _LOG[lead]]
    return rest[len(data):]


def _codewords(text: str) -> tuple[int, list[int]]:
    raw = text.encode("utf-8")
    for version, (count, blocks) in _BLOCKS.items():
        room, wide = sum(blocks), 16 if version > 9 else 8
        if 4 + wide + 8 * len(raw) <= room * 8:
            break
    else:
        raise ValueError("that is too long for a QR code")
    bits = f"0100{len(raw):0{wide}b}" + "".join(f"{b:08b}" for b in raw)
    bits += "0" * min(4, room * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    data = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    data += [(0xEC, 0x11)[i % 2] for i in range(room - len(data))]
    parts, at = [], 0
    for size in blocks:
        parts.append(data[at:at + size])
        at += size
    checks = [_correction(part, count) for part in parts]
    woven = [part[i] for i in range(max(blocks)) for part in parts if i < len(part)]
    return version, woven + [check[i] for i in range(count) for check in checks]


def _remainder(value: int, polynomial: int, bits: int) -> int:
    out = value << bits
    while out.bit_length() > bits:
        out ^= polynomial << (out.bit_length() - polynomial.bit_length())
    return value << bits | out


def _penalty(grid: list[list[bool]]) -> int:
    size, total = len(grid), 0
    for lines in (grid, list(zip(*grid, strict=True))):
        for line in lines:
            run, before = 0, None
            for cell in line:
                run = run + 1 if cell == before else 1
                before = cell
                total += 3 if run == 5 else 1 if run > 5 else 0
            text = "".join("1" if cell else "0" for cell in line)
            for shape in ("10111010000", "00001011101"):
                at = text.find(shape)
                while at >= 0:
                    total += 40
                    at = text.find(shape, at + 1)
    total += 3 * sum(grid[r][c] == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]
                     for r in range(size - 1) for c in range(size - 1))
    dark = sum(map(sum, grid)) * 100 / size ** 2
    return total + int(abs(dark - 50) // 5) * 10


def encode(text: str) -> list[list[bool]]:
    """The rows of the code, ``True`` for dark. The quiet edge around it is not in there."""
    version, words = _codewords(text)
    size = 17 + 4 * version
    grid: list[list[bool | None]] = [[None] * size for _ in range(size)]

    def put(row: int, column: int, dark: bool) -> None:
        if 0 <= row < size and 0 <= column < size:
            grid[row][column] = dark

    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                inside = 0 <= r <= 6 and 0 <= c <= 6
                put(top + r, left + c, inside and (r in (0, 6) or c in (0, 6) or (2 <= r <= 4 and 2 <= c <= 4)))
    marks = _ALIGN[version]
    for row in marks:
        for column in marks:
            if grid[row][column] is None:
                for r in range(-2, 3):
                    for c in range(-2, 3):
                        put(row + r, column + c, max(abs(r), abs(c)) != 1)
    for i in range(8, size - 8):
        for row, column in ((6, i), (i, 6)):
            if grid[row][column] is None:
                put(row, column, i % 2 == 0)
    put(size - 8, 8, True)
    about = [((8, i if i < 6 else i + 1 if i < 8 else size - 15 + i),
              (size - 1 - i, 8) if i < 7 else (8, size - 8) if i == 7 else (7 if i == 8 else 14 - i, 8)) for i in range(15)]
    for places in about:
        for row, column in places:
            if grid[row][column] is None:
                grid[row][column] = False
    if version > 6:
        number = _remainder(version, 0x1F25, 12)
        for i in range(18):
            dark = bool(number >> i & 1)
            put(i // 3, size - 11 + i % 3, dark)
            put(size - 11 + i % 3, i // 3, dark)
    free = [[cell is None for cell in row] for row in grid]
    stream = iter("".join(f"{word:08b}" for word in words))
    column, up = size - 1, True
    while column > 0:
        column -= column == 6
        for row in (range(size - 1, -1, -1) if up else range(size)):
            for c in (column, column - 1):
                if free[row][c]:
                    grid[row][c] = next(stream, "0") == "1"
        column, up = column - 2, not up

    def finished(number: int) -> list[list[bool]]:
        out = [[bool(cell) ^ (free[r][c] and _MASKS[number](r, c)) for c, cell in enumerate(row)] for r, row in enumerate(grid)]
        code = _remainder(0b00 << 3 | number, 0x537, 10) ^ 0x5412          # 00 is level M
        for i, places in enumerate(about):
            for row, column in places:
                out[row][column] = bool(code >> (14 - i) & 1)
        out[size - 8][8] = True
        return out
    return min((finished(n) for n in range(8)), key=_penalty)
