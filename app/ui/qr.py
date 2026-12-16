"""Pure-Python QR code encoder (Byte mode, EC-L, Versions 1-10) rendering crisp SVG."""

from html import escape

# Version capacities in bytes for Error Correction Level L (8-bit byte mode)
_CAPACITY_L = {
    1: 17,
    2: 32,
    3: 53,
    4: 78,
    5: 106,
    6: 134,
    7: 154,
    8: 192,
    9: 230,
    10: 271,
}

# Total codewords, EC codewords per block, (num_blocks_g1, data_per_g1, num_blocks_g2, data_per_g2)
_RS_PARAMS_L = {
    1: (19, 7, 1, 19, 0, 0),
    2: (34, 10, 1, 34, 0, 0),
    3: (55, 15, 1, 55, 0, 0),
    4: (80, 20, 1, 80, 0, 0),
    5: (108, 26, 1, 108, 0, 0),
    6: (136, 18, 2, 68, 0, 0),
    7: (156, 20, 2, 78, 0, 0),
    8: (194, 24, 2, 97, 0, 0),
    9: (232, 30, 2, 116, 0, 0),
    10: (274, 18, 2, 68, 2, 69),
}

_ALIGNMENT_POSITIONS = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for idx, coef in enumerate(poly):
            next_poly[idx] ^= coef
            next_poly[idx + 1] ^= _gf_mul(coef, factor)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    buf = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


def _select_version(byte_len: int) -> int:
    for version in range(1, 11):
        char_bits = 8 if version <= 9 else 16
        header_bytes = (4 + char_bits + 7) // 8
        # Compute exact bit capacity: total_data_bytes * 8 >= 4 + char_bits + 8 * byte_len
        total_data_bytes = _RS_PARAMS_L[version][0]
        if 4 + char_bits + 8 * byte_len <= total_data_bytes * 8:
            return version
    raise ValueError(f"Payload too long ({byte_len} bytes) for QR Versions 1-10")


def _encode_codewords(payload: bytes, version: int) -> list[int]:
    total_data, ec_per_block, g1_cnt, g1_len, g2_cnt, g2_len = _RS_PARAMS_L[version]
    bits: list[int] = []

    def push_bits(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push_bits(0b0100, 4)  # Byte mode
    push_bits(len(payload), 8 if version <= 9 else 16)
    for b in payload:
        push_bits(b, 8)

    max_bits = total_data * 8
    terminator = min(4, max_bits - len(bits))
    bits.extend([0] * terminator)
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = [
        sum(bits[i + j] << (7 - j) for j in range(8)) for i in range(0, len(bits), 8)
    ]
    pad_bytes = (0xEC, 0x11)
    idx = 0
    while len(codewords) < total_data:
        codewords.append(pad_bytes[idx % 2])
        idx += 1

    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for count, length in ((g1_cnt, g1_len), (g2_cnt, g2_len)):
        for _ in range(count):
            blk = codewords[offset : offset + length]
            offset += length
            data_blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_per_block))

    interleaved: list[int] = []
    max_data_len = max(len(b) for b in data_blocks)
    for i in range(max_data_len):
        for blk in data_blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_per_block):
        for blk in ec_blocks:
            interleaved.append(blk[i])
    return interleaved


def _build_base_matrix(version: int) -> tuple[list[list[int]], list[list[bool]]]:
    size = 17 + 4 * version
    grid = [[0] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_module(r: int, c: int, val: int) -> None:
        grid[r][c] = val
        reserved[r][c] = True

    def add_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_inner = 2 <= dr <= 4 and 2 <= dc <= 4
                    set_module(r, c, 1 if (in_outer and (on_border or in_inner)) else 0)

    add_finder(0, 0)
    add_finder(0, size - 7)
    add_finder(size - 7, 0)

    # Alignment patterns
    positions = _ALIGNMENT_POSITIONS[version]
    for ar in positions:
        for ac in positions:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    val = 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0
                    set_module(ar + dr, ac + dc, val)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not reserved[6][i]:
            set_module(6, i, val)
        if not reserved[i][6]:
            set_module(i, 6, val)

    # Dark module and reserve format info areas
    set_module(4 * version + 9, 8, 1)
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(size - 8, size):
        reserved[8][i] = True
        reserved[i][8] = True

    # Version info for v >= 7
    if version >= 7:
        v_bits = version << 12
        rem = v_bits
        for shift in range(5, -1, -1):
            if rem & (1 << (shift + 12)):
                rem ^= 0x1F25 << shift
        v_info = v_bits | rem
        for idx in range(18):
            bit = (v_info >> idx) & 1
            r = idx // 3
            c = size - 11 + (idx % 3)
            set_module(r, c, bit)
            set_module(c, r, bit)

    return grid, reserved


def _apply_format_info(grid: list[list[int]], mask: int) -> None:
    size = len(grid)
    # EC-L format indicator is 01
    fmt_data = (0b01 << 3) | mask
    rem = fmt_data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    fmt = ((fmt_data << 10) | rem) ^ 0x5412

    for i in range(6):
        bit = (fmt >> i) & 1
        grid[8][i] = bit
        grid[size - 1 - i][8] = bit
    grid[8][7] = (fmt >> 6) & 1
    grid[size - 7][8] = (fmt >> 6) & 1
    grid[8][8] = (fmt >> 7) & 1
    grid[8][size - 8] = (fmt >> 7) & 1
    grid[7][8] = (fmt >> 8) & 1
    grid[8][size - 7] = (fmt >> 8) & 1
    for i in range(9, 15):
        bit = (fmt >> i) & 1
        grid[14 - i][8] = bit
        grid[8][size - 15 + i] = bit


def _penalty_score(grid: list[list[int]]) -> int:
    size = len(grid)
    score = 0
    for line in grid:
        run = 1
        for i in range(1, size):
            if line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(size):
        run = 1
        for r in range(1, size):
            if grid[r][c] == grid[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for r in range(size - 1):
        for c in range(size - 1):
            v = grid[r][c]
            if v == grid[r][c + 1] == grid[r + 1][c] == grid[r + 1][c + 1]:
                score += 3
    return score


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode UTF-8 text into a QR matrix (True = dark module) using EC Level L."""
    payload = text.encode("utf-8")
    version = _select_version(len(payload))
    codewords = _encode_codewords(payload, version)
    data_bits = [(cw >> shift) & 1 for cw in codewords for shift in range(7, -1, -1)]

    base_grid, reserved = _build_base_matrix(version)
    size = len(base_grid)

    mask_fns = [
        lambda r, c: (r + c) % 2 == 0,
        lambda r, c: r % 2 == 0,
        lambda r, c: c % 3 == 0,
        lambda r, c: (r + c) % 3 == 0,
        lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
        lambda r, c: ((r * c) % 2 + (r * c) % 3) == 0,
        lambda r, c: (((r * c) % 2 + (r * c) % 3) % 2) == 0,
        lambda r, c: (((r + c) % 2 + (r * c) % 3) % 2) == 0,
    ]

    best_grid: list[list[int]] | None = None
    best_score = 10**9
    for mask_id, mask_fn in enumerate(mask_fns):
        grid = [row[:] for row in base_grid]
        bit_idx = 0
        col = size - 1
        upward = True
        while col > 0:
            if col == 6:
                col -= 1
            rows = range(size - 1, -1, -1) if upward else range(size)
            for r in rows:
                for dc in (0, -1):
                    c = col + dc
                    if not reserved[r][c]:
                        bit = data_bits[bit_idx] if bit_idx < len(data_bits) else 0
                        bit_idx += 1
                        grid[r][c] = bit ^ (1 if mask_fn(r, c) else 0)
            upward = not upward
            col -= 2

        _apply_format_info(grid, mask_id)
        score = _penalty_score(grid)
        if score < best_score:
            best_score = score
            best_grid = grid

    assert best_grid is not None
    return [[bool(cell) for cell in row] for row in best_grid]


def render_qr_svg(text: str, *, module_px: int = 5, quiet_modules: int = 4) -> str:
    """Render an inline SVG QR code for the provided URI or text."""
    matrix = encode_qr_matrix(text)
    dim = len(matrix)
    total = (dim + quiet_modules * 2) * module_px
    rects: list[str] = []
    for r, row in enumerate(matrix):
        for c, dark in enumerate(row):
            if dark:
                x = (c + quiet_modules) * module_px
                y = (r + quiet_modules) * module_px
                rects.append(f'<rect x="{x}" y="{y}" width="{module_px}" height="{module_px}"/>')
    joined = "".join(rects)
    label = escape(text)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" role="img" aria-label="UPI QR for {label}">'
        f'<rect width="100%" height="100%" fill="#ffffff"/>'
        f'<g fill="#111827">{joined}</g>'
        f"</svg>"
    )
