"""Zero-dependency pure-Python QR Code (Model 2, Byte mode, ECC-L) SVG generator.

Supports Versions 1 through 10 (up to 271 UTF-8 bytes), more than enough for
Stryk! handoff URLs. Follows ISO/IEC 18004.
"""

from __future__ import annotations

# (version, total_codewords, ec_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw, align_centers)
_VERSION_SPECS: list[tuple[int, int, int, int, int, int, int, tuple[int, ...]]] = [
    (1, 26, 7, 1, 19, 0, 0, ()),
    (2, 44, 10, 1, 34, 0, 0, (6, 18)),
    (3, 70, 15, 1, 55, 0, 0, (6, 22)),
    (4, 100, 20, 1, 80, 0, 0, (6, 26)),
    (5, 134, 26, 1, 108, 0, 0, (6, 30)),
    (6, 172, 18, 2, 68, 0, 0, (6, 34)),
    (7, 196, 20, 2, 78, 0, 0, (6, 22, 38)),
    (8, 242, 24, 2, 97, 0, 0, (6, 24, 42)),
    (9, 292, 30, 2, 116, 0, 0, (6, 26, 46)),
    (10, 346, 18, 2, 68, 2, 69, (6, 28, 50)),
]

# Precomputed GF(256) log/exp tables with primitive polynomial 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    g = [1]
    for i in range(degree):
        ng = [0] * (len(g) + 1)
        root = _EXP[i]
        for j, coef in enumerate(g):
            ng[j] ^= coef
            ng[j + 1] ^= _gf_mul(coef, root)
        g = ng
    return g


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = res[i]
        if factor != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], factor)
    return res[len(data):]


def _pick_version(byte_len: int) -> tuple[int, int, int, int, int, int, int, tuple[int, ...]]:
    for spec in _VERSION_SPECS:
        ver, _total, _ec, g1b, g1d, g2b, g2d, _align = spec
        data_cw = g1b * g1d + g2b * g2d
        header_bits = 4 + (8 if ver <= 9 else 16)
        max_bytes = (data_cw * 8 - header_bits) // 8
        if byte_len <= max_bytes:
            return spec
    raise ValueError(f"URL too long for QR code ({byte_len} bytes)")


def _encode_data(raw: bytes, spec: tuple[int, int, int, int, int, int, int, tuple[int, ...]]) -> list[int]:
    ver, _total, ec_len, g1b, g1d, g2b, g2d, _align = spec
    data_cw = g1b * g1d + g2b * g2d
    bits: list[int] = []

    def push(val: int, length: int) -> None:
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)

    # Byte mode indicator: 0100
    push(0b0100, 4)
    push(len(raw), 8 if ver <= 9 else 16)
    for b in raw:
        push(b, 8)

    total_data_bits = data_cw * 8
    terminator = min(4, total_data_bits - len(bits))
    push(0, terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = []
    for i in range(0, len(bits), 8):
        v = 0
        for j in range(8):
            v = (v << 1) | bits[i + j]
        codewords.append(v)

    pad_bytes = (0xEC, 0x11)
    p = 0
    while len(codewords) < data_cw:
        codewords.append(pad_bytes[p % 2])
        p += 1

    # Split into blocks and compute RS ECC
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    idx = 0
    for _ in range(g1b):
        blk = codewords[idx:idx + g1d]
        idx += g1d
        blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_len))
    for _ in range(g2b):
        blk = codewords[idx:idx + g2d]
        idx += g2d
        blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_len))

    # Interleave data codewords then ECC codewords
    interleaved: list[int] = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for b in blocks:
            if i < len(b):
                interleaved.append(b[i])
    for i in range(ec_len):
        for eb in ec_blocks:
            interleaved.append(eb[i])

    out_bits: list[int] = []
    for cw in interleaved:
        for i in range(7, -1, -1):
            out_bits.append((cw >> i) & 1)
    return out_bits


def _format_bits(ecc_bits: int, mask: int) -> int:
    data = (ecc_bits << 3) | mask
    rem = data << 10
    gen = 0b10100110111
    for i in range(4, -1, -1):
        if rem & (1 << (i + 10)):
            rem ^= gen << i
    return ((data << 10) | rem) ^ 0b101010000010010


def _version_bits(ver: int) -> int:
    rem = ver << 12
    gen = 0b1111100100101
    for i in range(5, -1, -1):
        if rem & (1 << (i + 12)):
            rem ^= gen << i
    return (ver << 12) | rem


def _build_base_matrix(ver: int, align: tuple[int, ...]) -> tuple[list[list[int]], list[list[bool]]]:
    size = 17 + 4 * ver
    grid = [[0] * size for _ in range(size)]
    func = [[False] * size for _ in range(size)]

    def set_fn(r: int, c: int, val: int) -> None:
        grid[r][c] = val
        func[r][c] = True

    def place_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    dark = in_outer and (
                        dr in (0, 6)
                        or dc in (0, 6)
                        or (2 <= dr <= 4 and 2 <= dc <= 4)
                    )
                    set_fn(r, c, 1 if dark else 0)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Alignment patterns
    for ar in align:
        for ac in align:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == size - 7) or (ar == size - 7 and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) in (0, 2)
                    set_fn(ar + dr, ac + dc, 1 if dark else 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not func[6][i]:
            set_fn(6, i, val)
        if not func[i][6]:
            set_fn(i, 6, val)

    # Dark module
    set_fn(4 * ver + 9, 8, 1)

    # Reserve format info cells
    for i in range(9):
        if not func[8][i]:
            func[8][i] = True
        if not func[i][8]:
            func[i][8] = True
    for i in range(8):
        func[8][size - 1 - i] = True
        func[size - 1 - i][8] = True

    # Version info for v >= 7
    if ver >= 7:
        vbits = _version_bits(ver)
        for i in range(18):
            bit = (vbits >> i) & 1
            a = size - 11 + (i % 3)
            b = i // 3
            set_fn(a, b, bit)
            set_fn(b, a, bit)

    return grid, func


def _mask_fn(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _apply_format(grid: list[list[int]], mask: int) -> None:
    size = len(grid)
    # ECC Level L indicator = 01
    fb = _format_bits(0b01, mask)
    for i in range(6):
        grid[8][i] = (fb >> (14 - i)) & 1
    grid[8][7] = (fb >> 8) & 1
    grid[8][8] = (fb >> 7) & 1
    grid[7][8] = (fb >> 6) & 1
    for i in range(6):
        grid[5 - i][8] = (fb >> (5 - i)) & 1

    for i in range(8):
        grid[8][size - 1 - i] = (fb >> i) & 1
    for i in range(7):
        grid[size - 1 - i][8] = (fb >> (14 - i)) & 1


def _penalty(grid: list[list[int]]) -> int:
    n = len(grid)
    score = 0
    # Rule 1: runs of >= 5
    for r in range(n):
        run = 1
        for c in range(1, n):
            if grid[r][c] == grid[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    for c in range(n):
        run = 1
        for r in range(1, n):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        if run >= 5:
            score += run - 2
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    # Rule 3: finder-like pattern
    p1 = [1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]
    p2 = [0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1]
    for r in range(n):
        row = grid[r]
        for c in range(n - 10):
            seg = row[c:c + 11]
            if seg == p1 or seg == p2:
                score += 40
    for c in range(n):
        for r in range(n - 10):
            seg = [grid[r + k][c] for k in range(11)]
            if seg == p1 or seg == p2:
                score += 40
    # Rule 4: dark ratio
    dark = sum(sum(row) for row in grid)
    pct = (dark * 100) / (n * n)
    score += int(abs(pct - 50) // 5) * 10
    return score


def make_qr_matrix(text: str) -> list[list[int]]:
    raw = text.encode("utf-8")
    spec = _pick_version(len(raw))
    ver = spec[0]
    align = spec[7]
    bits = _encode_data(raw, spec)
    base, func = _build_base_matrix(ver, align)
    size = len(base)

    # Place data bits in zig-zag
    placed = [row[:] for row in base]
    bi = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        row_iter = range(size - 1, -1, -1) if up else range(size)
        for r in row_iter:
            for dc in (0, -1):
                c = col + dc
                if not func[r][c]:
                    placed[r][c] = bits[bi] if bi < len(bits) else 0
                    bi += 1
        up = not up
        col -= 2

    best_score = 10**9
    best_grid = placed
    for mask in range(8):
        cand = [row[:] for row in placed]
        for r in range(size):
            for c in range(size):
                if not func[r][c] and _mask_fn(mask, r, c):
                    cand[r][c] ^= 1
        _apply_format(cand, mask)
        s = _penalty(cand)
        if s < best_score:
            best_score = s
            best_grid = cand
    return best_grid


def qr_svg(text: str, quiet: int = 3, module_px: int = 6) -> str:
    """Return a clean, crisp inline SVG QR code string."""
    matrix = make_qr_matrix(text)
    n = len(matrix)
    total = n + quiet * 2
    size_px = total * module_px
    paths = []
    for r, row in enumerate(matrix):
        for c, val in enumerate(row):
            if val:
                paths.append(f"M{c + quiet},{r + quiet}h1v1h-1z")
    d = "".join(paths)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{size_px}" height="{size_px}" shape-rendering="crispEdges" role="img" '
        f'aria-label="QR code for umpire handoff link">'
        f'<rect width="{total}" height="{total}" fill="#FFFFFF"/>'
        f'<path d="{d}" fill="#0F172A"/>'
        f'</svg>'
    )

