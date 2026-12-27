"""jarvis_self_qr: a QR code picture of any text, link, Wi-Fi login or contact card, made on this PC.

2026-12-26 repair: it always failed, because it needs the package "qrcode", which is not installed; and it saved into
the program's working folder, where nobody would find the picture. No other QR maker is on this PC, so the small one
here draws the code itself (bytes as UTF-8, error correction level M, all sizes, the best of the 8 masks) and writes the
PNG without any package. Pictures go to Desktop\\Images, like the ones create_image makes.
"""

from __future__ import annotations

import re
import struct
import zlib
from pathlib import Path
from typing import Any

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

# Level M (a code with 15 % of it damaged still reads), versions 1-40: check bytes in each block, number of blocks
_CHECK = (10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26, 26) + (28,) * 19
_BLOCKS = (1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16, 17, 17, 18, 20, 21, 23, 25, 26, 28, 29, 31,
           33, 35, 37, 38, 40, 43, 45, 47, 49)
_MASKS = (lambda x, y: (x + y) % 2, lambda x, y: y % 2, lambda x, y: x % 3, lambda x, y: (x + y) % 3,
          lambda x, y: (x // 3 + y // 2) % 2, lambda x, y: x * y % 2 + x * y % 3,
          lambda x, y: (x * y % 2 + x * y % 3) % 2, lambda x, y: ((x + y) % 2 + x * y % 3) % 2)
_EXP, _LOG = [1] * 510, [0] * 256              # powers of 2 in the number field the check bytes are worked out in
for _i in range(1, 510):
    _EXP[_i] = _EXP[_i - 1] << 1 ^ (0x11D if _EXP[_i - 1] & 128 else 0)
    if _i < 255:
        _LOG[_EXP[_i]] = _i


def _check_bytes(data: bytes, n: int) -> bytes:
    """The Reed-Solomon check bytes that let a scanner repair a damaged block."""
    def times(a: int, b: int) -> int:
        return _EXP[_LOG[a] + _LOG[b]] if a and b else 0

    gen = [1]
    for i in range(n):
        gen = [a ^ times(b, _EXP[i]) for a, b in zip(gen + [0], [0] + gen)]
    rest = [0] * n
    for byte in data:
        first = byte ^ rest[0]
        rest = [a ^ times(first, g) for a, g in zip(rest[1:] + [0], gen[1:])]
    return bytes(rest)


def _codewords(data: bytes) -> tuple[int, bytes]:
    """(version, all bytes of the smallest code that holds the data, in the order they are drawn)."""
    for v in range(1, 41):
        raw = (16 * v + 128) * v + 64                       # squares left for data once the fixed patterns are drawn
        if v > 1:
            a = v // 7 + 2
            raw -= (25 * a - 10) * a - 55 + (36 if v > 6 else 0)
        total, blocks, check = raw // 8, _BLOCKS[v - 1], _CHECK[v - 1]
        room, count = total - blocks * check, 8 if v < 10 else 16
        if 4 + count + 8 * len(data) <= room * 8:
            break
    else:
        raise ValueError(f"That is too long for a QR code: {len(data)} bytes, and at most 2,331 fit (one for each plain "
                         "letter). Shorten it, or put it online and use the link.")
    bits = f"0100{len(data):0{count}b}" + "".join(f"{b:08b}" for b in data)
    bits += "0" * min(4, room * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = (bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)) + b"\xec\x11" * room)[:room]
    size, short, parts, at = total // blocks - check, blocks - total % blocks, [], 0
    for i in range(blocks):                                 # the last blocks hold one byte more
        end = at + size + (i >= short)
        parts.append(words[at:end])
        at = end
    checks = [_check_bytes(p, check) for p in parts]
    return v, (bytes(p[i] for i in range(size + 1) for p in parts if i < len(p))
               + bytes(c[i] for i in range(check) for c in checks))


def _badness(rows: list[str]) -> int:
    """How hard a drawing is to scan (the four rules of the standard): the mask with the lowest score is used."""
    size, score = len(rows), 0
    for line in rows + ["".join(col) for col in zip(*rows)]:
        score += sum(len(run) - 2 for run in re.findall("0{5,}|1{5,}", line))                    # long runs
        score += 40 * len(re.findall("(?=10111010000|00001011101)", f"0000{line}0000"))         # looks like a corner
    nums, full = [int(r, 2) for r in rows], (1 << size) - 1
    for a, b in zip(nums, nums[1:]):                                                            # 2 x 2 blocks
        dark, light = a & b, ~(a | b) & full
        score += 3 * ((dark & dark >> 1).bit_count() + (light & light >> 1).bit_count())
    dark, every = sum(n.bit_count() for n in nums), size * size
    return score + 10 * ((abs(dark * 20 - every * 10) + every - 1) // every - 1)                # not half black


def _qr(data: bytes) -> list[str]:
    """The rows of the QR code, "1" = black."""
    v, words = _codewords(data)
    size = 17 + 4 * v
    grid: list[list[Any]] = [[None] * size for _ in range(size)]          # None = free for data

    def square(cx: int, cy: int, r: int, light: tuple[int, ...]) -> None:
        for y in range(max(0, cy - r), min(size, cy + r + 1)):
            for x in range(max(0, cx - r), min(size, cx + r + 1)):
                grid[y][x] = int(max(abs(x - cx), abs(y - cy)) not in light)

    def fixed(mask: int) -> None:
        """The marks that tell the scanner the mask and (from version 7) the size."""
        rest = mask                                         # level M is 0, so the mask is the whole message
        for _ in range(10):
            rest = rest << 1 ^ (rest >> 9) * 0x537
        code = (mask << 10 | rest) ^ 0x5412
        spots = [(8, y) for y in (0, 1, 2, 3, 4, 5, 7, 8)] + [(x, 8) for x in (7, 5, 4, 3, 2, 1, 0)]
        again = [(size - 1 - i, 8) for i in range(8)] + [(8, size - 15 + i) for i in range(8, 15)]
        for i, ((x, y), (x2, y2)) in enumerate(zip(spots, again)):
            grid[y][x] = grid[y2][x2] = code >> i & 1
        grid[size - 8][8] = 1
        if v > 6:
            rest = v
            for _ in range(12):
                rest = rest << 1 ^ (rest >> 11) * 0x1F25
            for i in range(18):
                a, b = size - 11 + i % 3, i // 3
                grid[a][b] = grid[b][a] = (v << 12 | rest) >> i & 1

    for i in range(size):
        grid[6][i] = grid[i][6] = 1 - i % 2
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        square(cx, cy, 4, (2, 4))
    if v > 1:
        a = v // 7 + 2
        step = (v * 8 + a * 3 + 5) // (a * 4 - 4) * 2
        at = [6] + [size - 7 - i * step for i in range(a - 1)]
        for cx in at:
            for cy in at:
                if (cx, cy) not in ((6, 6), (6, size - 7), (size - 7, 6)):
                    square(cx, cy, 2, (1,))
    fixed(0)
    free = [[cell is None for cell in row] for row in grid]
    bits = iter("".join(f"{w:08b}" for w in words))
    for right in range(size - 1, 0, -2):                    # up and down in columns two wide, right to left
        right -= right <= 6
        for i in range(size):
            y = size - 1 - i if (right + 1) & 2 == 0 else i
            for x in (right, right - 1):
                if free[y][x]:
                    grid[y][x] = int(next(bits, "0"))
    drawings = []
    for mask, rule in enumerate(_MASKS):
        fixed(mask)
        drawings.append(["".join(str(grid[y][x] ^ (free[y][x] and not rule(x, y))) for x in range(size)) for y in range(size)])
    return min(drawings, key=_badness)


def _png(rows: list[str]) -> tuple[bytes, int]:
    """(PNG file, width): black on white, the quiet border of 4 squares scanners need, at least 600 pixels wide."""
    edge = ["0" * (len(rows) + 8)] * 4
    rows = edge + [f"0000{r}0000" for r in rows] + edge
    scale = -(-600 // len(rows))
    wide = len(rows) * scale
    pixels = b"".join((b"\0" + b"".join((b"\0" if c == "1" else b"\xff") * scale for c in r)) * scale for r in rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", wide, wide, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels, 9)) + chunk(b"IEND", b"")), wide


def _folder() -> Path:
    from openjarvis.tools.jarvis_capable import _desktop

    return _desktop() / "Images"               # where Jarvis's other pictures go (the user's choice, 2026-11-07)


def _save(png: bytes, name: str) -> Path:
    """Save under a safe name, never over another file: "name.png", "name (2).png"..."""
    name = re.sub(r"(?i)\.png$", "", re.split(r"[\\/]", name.strip())[-1])
    name = re.sub(r'[<>:"|?*\x00-\x1f\s]+', " ", name).strip(" .")[:80].strip(" .")
    if not name or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):       # names Windows keeps for itself
        name = f"qr_code {name}".strip()
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        path = folder / (f"{name}.png" if n == 1 else f"{name} ({n}).png")
        try:
            with path.open("xb") as f:         # "x": fails when the file is there already
                f.write(png)
            return path
        except FileExistsError:
            n += 1


@ToolRegistry.register("jarvis_self_qr")
class JarvisSelfQrTool(BaseTool):
    tool_id = "jarvis_self_qr"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="jarvis_self_qr",
            description=(
                "Use when the user wants a QR code image for any text, URL, Wi-Fi login or contact card. Makes it offline and "
                "saves it as a PNG in Desktop\\Images. Give data exactly as the phone should read it. Wi-Fi: "
                "WIFI:T:WPA;S:<name>;P:<password>;; with a backslash before every ; , : \\ and \" inside the name or password. "
                "Contact: BEGIN:VCARD, VERSION:3.0, N:Last;First, FN:Full name, TEL:..., EMAIL:..., END:VCARD, each on its own "
                "line."),
            parameters={"type": "object", "properties": {
                "data": {"type": "string", "description": "The text, URL, Wi-Fi string, or contact card to put in the QR code."},
                "filename": {"type": "string", "description": "Optional name for the picture (default: qr_code.png)."}},
                "required": ["data"]},
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        def ok(text: str, success: bool = True) -> ToolResult:
            return ToolResult(tool_name="jarvis_self_qr", content=text, success=success)

        data = str(params.get("data") or "")
        if not data.strip():
            return ok("No data provided to encode.", False)
        try:
            png, wide = _png(_qr(data.encode("utf-8")))
            path = _save(png, str(params.get("filename") or "qr_code.png"))
        except ValueError as exc:
            return ok(str(exc), False)
        except OSError as exc:
            return ok(f"The QR code could not be saved: {exc}", False)
        return ok(f"QR code saved: {path} ({wide} x {wide} pixels). Tell the user where it is; a phone's camera reads it from "
                  "the screen.")
