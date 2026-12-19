"""QR Code do pareamento em SVG: modo byte, correção M, versões 1 a 10 (ISO/IEC 18004). Sem dependência."""
from __future__ import annotations

# versão: (bytes de correção por bloco, [(blocos, bytes de dados por bloco), ...]) no nível M
BLOCKS = {1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
          6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]),
          10: (26, [(4, 43), (1, 44)])}
ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42],
         9: [6, 26, 46], 10: [6, 28, 50]}
MASKS = (lambda r, c: (r + c) % 2, lambda r, c: r % 2, lambda r, c: c % 3, lambda r, c: (r + c) % 3,
         lambda r, c: (r // 2 + c // 3) % 2, lambda r, c: r * c % 2 + r * c % 3,
         lambda r, c: (r * c % 2 + r * c % 3) % 2, lambda r, c: ((r + c) % 2 + r * c % 3) % 2)

EXP = [1] * 512
for _i in range(1, 512):
    _v = EXP[_i - 1] << 1
    EXP[_i] = _v ^ 0x11D if _v & 0x100 else _v
LOG = {EXP[i]: i for i in range(255)}


def _mul(a: int, b: int) -> int:
    return EXP[LOG[a] + LOG[b]] if a and b else 0


def ecc(data: list[int], n: int) -> list[int]:
    gen = [1]
    for i in range(n):
        gen = [a ^ _mul(b, EXP[i]) for a, b in zip(gen + [0], [0] + gen)]
    rem = data + [0] * n
    for i in range(len(data)):
        f = rem[i]
        for j, g in enumerate(gen):
            rem[i + j] ^= _mul(g, f)
    return rem[-n:]


def _bch(value: int, poly: int, bits: int) -> int:
    v = value << bits
    while v.bit_length() > bits:
        v ^= poly << (v.bit_length() - poly.bit_length())
    return value << bits | v


def codewords(data: bytes) -> tuple[int, list[int]]:
    for ver, (n_ecc, groups) in BLOCKS.items():
        total = sum(q * k for q, k in groups)
        head = 4 + (8 if ver < 10 else 16)
        if head + 8 * len(data) <= 8 * total:
            break
    else:
        raise ValueError("texto longo demais para o QR")
    bits = "0100" + format(len(data), "b").zfill(head - 4) + "".join(format(b, "08b") for b in data)
    bits += "0" * min(4, 8 * total - len(bits))
    bits += "0" * (-len(bits) % 8)
    raw = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    raw += [(0xEC, 0x11)[i % 2] for i in range(total - len(raw))]
    blocks, pos = [], 0
    for q, k in groups:
        for _ in range(q):
            blocks.append(raw[pos:pos + k])
            pos += k
    eccs = [ecc(b, n_ecc) for b in blocks]
    out = [b[i] for i in range(max(map(len, blocks))) for b in blocks if i < len(b)]
    return ver, out + [e[i] for i in range(n_ecc) for e in eccs]


def _penalty(m: list[list[int]]) -> int:
    n, score = len(m), 0
    for lines in (m, list(zip(*m))):
        for line in lines:
            s = "".join(map(str, line))
            run = 1
            for a, b in zip(s, s[1:] + "x"):
                if a == b:
                    run += 1
                else:
                    score += run - 2 if run >= 5 else 0
                    run = 1
            score += 40 * sum(s.startswith(p, i) for p in ("10111010000", "00001011101") for i in range(n - 10))
    score += 3 * sum(m[r][c] == m[r + 1][c] == m[r][c + 1] == m[r + 1][c + 1]
                     for r in range(n - 1) for c in range(n - 1))
    return score + 10 * int(abs(sum(map(sum, m)) * 20 / (n * n) - 10))


def matrix(text: str) -> list[list[int]]:
    ver, words = codewords(text.encode("utf-8"))
    n = 17 + 4 * ver
    m: list[list[int]] = [[0] * n for _ in range(n)]
    fixed = [[False] * n for _ in range(n)]

    def put(r: int, c: int, v: int) -> None:
        if 0 <= r < n and 0 <= c < n:
            m[r][c], fixed[r][c] = int(v), True

    for i in range(n):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for r0, c0 in ((3, 3), (3, n - 4), (n - 4, 3)):
        for r in range(-4, 5):
            for c in range(-4, 5):
                put(r0 + r, c0 + c, max(abs(r), abs(c)) not in (2, 4))
    for r0 in ALIGN[ver]:
        for c0 in ALIGN[ver]:
            if (r0, c0) not in ((6, 6), (6, n - 7), (n - 7, 6)):
                for r in range(-2, 3):
                    for c in range(-2, 3):
                        put(r0 + r, c0 + c, max(abs(r), abs(c)) != 1)

    def fmt(mask: int) -> None:
        v = _bch(mask, 0x537, 10) ^ 0x5412  # nível M = 00
        for i in range(15):
            bit = v >> i & 1
            put(i if i < 6 else i + 1 if i < 8 else n - 15 + i, 8, bit)
            put(8, n - 1 - i if i < 8 else 7 if i == 8 else 14 - i, bit)
        put(n - 8, 8, 1)

    fmt(0)
    if ver >= 7:
        v = _bch(ver, 0x1F25, 12)
        for i in range(18):
            put(n - 11 + i % 3, i // 3, v >> i & 1)
            put(i // 3, n - 11 + i % 3, v >> i & 1)
    bits = "".join(format(w, "08b") for w in words)
    cells = []
    for k, right in enumerate([c for c in range(n - 1, 0, -2) if c > 6] + [5, 3, 1]):
        for r in (range(n - 1, -1, -1) if k % 2 == 0 else range(n)):
            cells += [(r, c) for c in (right, right - 1) if not fixed[r][c]]
    best = None
    for mask, f in enumerate(MASKS):
        fmt(mask)
        for i, (r, c) in enumerate(cells):
            m[r][c] = (int(bits[i]) if i < len(bits) else 0) ^ (f(r, c) == 0)
        p = _penalty(m)
        if best is None or p < best[0]:
            best = (p, [row[:] for row in m])
    return best[1]


def svg(text: str) -> str:
    m = matrix(text)
    n = len(m) + 8  # margem de 4 módulos
    path = "".join(f"M{c + 4} {r + 4}h1v1h-1z" for r, row in enumerate(m) for c, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
            f'<path fill="#fff" d="M0 0h{n}v{n}H0z"/><path fill="#000" d="{path}"/></svg>')
