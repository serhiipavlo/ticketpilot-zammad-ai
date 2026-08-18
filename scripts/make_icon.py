"""Generate the launcher icons (no dependencies).

  ticketpilot.ico — blue rounded square, three ascending bars (metrics panel)
  helpdesk.ico    — orange rounded square, envelope (the ticket system)

Both are rendered with 4x supersampling for smooth edges and packed as
multi-size 32-bit BGRA .ico files.
"""

import math
import os
import struct

BLUE = (0x2A, 0x78, 0xD6)           # categorical slot 1
ORANGE = (0xEB, 0x68, 0x34)         # categorical slot 2
WHITE = (0xFF, 0xFF, 0xFF)
D = 48.0                            # design canvas
RADIUS = 10.0
SIZES = [16, 32, 48, 64, 128]
SS = 4                              # supersampling factor

BARS = [(10, 26, 8, 10), (20, 19, 8, 17), (30, 12, 8, 24)]  # x, y, w, h
ENV_BODY = (9.0, 15.0, 30.0, 19.0)                          # x, y, w, h
ENV_FLAP = [((9.8, 15.6), (24.0, 27.0)), ((24.0, 27.0), (38.2, 15.6))]
FLAP_W = 1.3                        # half-thickness of the flap stroke


def in_round_rect(u, v, x, y, w, h, r):
    if u < x or v < y or u >= x + w or v >= y + h:
        return False
    cx = min(max(u, x + r), x + w - r)
    cy = min(max(v, y + r), y + h - r)
    if cx == u or cy == v:
        return True
    return (u - cx) ** 2 + (v - cy) ** 2 <= r * r


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + dx * t), py - (ay + dy * t))


def bars_design(u, v):
    if not in_round_rect(u, v, 0, 0, D, D, RADIUS):
        return None
    for bx, by, bw, bh in BARS:
        if bx <= u < bx + bw and by <= v < by + bh:
            return WHITE
    return BLUE


def envelope_design(u, v):
    if not in_round_rect(u, v, 0, 0, D, D, RADIUS):
        return None
    x, y, w, h = ENV_BODY
    if not in_round_rect(u, v, x, y, w, h, 2.5):
        return ORANGE
    for (ax, ay), (bx, by) in ENV_FLAP:
        if seg_dist(u, v, ax, ay, bx, by) <= FLAP_W:
            return ORANGE
    return WHITE


def render(size, design):
    """Returns rows of (r, g, b, a), top-down."""
    scale = D / (size * SS)
    rows = []
    for py in range(size):
        row = []
        for px in range(size):
            acc = [0, 0, 0, 0]
            for sy in range(SS):
                for sx in range(SS):
                    c = design((px * SS + sx + 0.5) * scale, (py * SS + sy + 0.5) * scale)
                    if c is None:
                        continue
                    acc[0] += c[0]
                    acc[1] += c[1]
                    acc[2] += c[2]
                    acc[3] += 255
            n = SS * SS
            a = acc[3] / n
            if a < 0.5:
                row.append((0, 0, 0, 0))
            else:
                k = acc[3] / 255.0
                row.append((round(acc[0] / k), round(acc[1] / k), round(acc[2] / k),
                            round(a)))
        rows.append(row)
    return rows


def bmp_payload(rows):
    """BITMAPINFOHEADER + BGRA (bottom-up) + empty AND mask."""
    size = len(rows)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                         size * size * 4, 0, 0, 0, 0)
    pixels = bytearray()
    for row in reversed(rows):
        for r, g, b, a in row:
            pixels += bytes((b, g, r, a))
    mask_stride = ((size + 31) // 32) * 4
    return header + bytes(pixels) + bytes(mask_stride * size)


def write_ico(path, design):
    images = [(s, bmp_payload(render(s, design))) for s in SIZES]
    out = bytearray(struct.pack("<HHH", 0, 1, len(images)))
    offset = 6 + 16 * len(images)
    for size, data in images:
        dim = 0 if size >= 256 else size
        out += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    for _, data in images:
        out += data
    with open(path, "wb") as f:
        f.write(out)
    print(f"{os.path.basename(path)} — {len(out)} байт, розміри: {SIZES}")


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    write_ico(os.path.join(here, "ticketpilot.ico"), bars_design)
    write_ico(os.path.join(here, "helpdesk.ico"), envelope_design)


if __name__ == "__main__":
    main()
