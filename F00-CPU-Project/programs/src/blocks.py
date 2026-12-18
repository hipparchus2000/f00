# BLOCKS - falling blocks (tetris-ish) for f00 DOS.
# Arrows move/rotate/drop, q quits.  Clear lines to score.

W = 10
H = 20
well = bytearray(200)
piece = 0
px = 3
py = 0
rot = 0
score = 0
lines_done = 0
shapes = [0] * 28


def set_shapes():
    # 7 pieces x 4 cells, each cell x + y*4 in a 4x4 box.
    set_piece(0, 4, 5, 6, 7)        # I
    set_piece(1, 5, 6, 9, 10)       # O
    set_piece(2, 5, 8, 9, 10)       # T
    set_piece(3, 6, 8, 9, 10)       # L
    set_piece(4, 4, 8, 9, 10)       # J
    set_piece(5, 5, 6, 8, 9)        # S
    set_piece(6, 4, 5, 9, 10)       # Z


def set_piece(p, a, b, c, d):
    shapes[p * 4] = a
    shapes[p * 4 + 1] = b
    shapes[p * 4 + 2] = c
    shapes[p * 4 + 3] = d


def cell_xy(p, r, i):
    # Returns x in global cx, y in cy for cell i rotated r times.
    global cx, cy
    v = shapes[p * 4 + i]
    x = v % 4
    y = v // 4
    n = 0
    while n < r:
        t = x
        x = 3 - y
        y = t
        n = n + 1
    cx = x
    cy = y


cx = 0
cy = 0


def fits(p, r, ox, oy):
    i = 0
    while i < 4:
        cell_xy(p, r, i)
        x = ox + cx
        y = oy + cy
        if x < 0 or x >= W or y >= H:
            return 0
        if y >= 0 and well[y * W + x] != 0:
            return 0
        i = i + 1
    return 1


def draw():
    cls()
    cursor(0, 0)
    puts("BLOCKS  score ")
    putn(score)
    puts("  lines ")
    putn(lines_done)
    puts("   arrows move/rotate/drop  q quit")
    y = 0
    while y < H:
        cursor(2, y + 1)
        putc(124)
        x = 0
        while x < W:
            if well[y * W + x]:
                attr(0x0B)
                puts("[]")
                attr(7)
            else:
                puts(" .")
            x = x + 1
        putc(124)
        y = y + 1
    cursor(2, H + 1)
    putc(43)
    putrep(45, W * 2)
    putc(43)
    # falling piece
    i = 0
    while i < 4:
        cell_xy(piece, rot, i)
        x = px + cx
        y = py + cy
        if y >= 0:
            cursor(3 + x * 2, y + 1)
            attr(0x0E)
            puts("[]")
            attr(7)
        i = i + 1


def blip(period):
    # AY channel A blip with envelope decay (0x7FE0 registers)
    poke(0x7FE0, period & 255)
    poke(0x7FE1, period >> 8)
    poke(0x7FE7, 0x3E)
    poke(0x7FE8, 0x10)
    poke(0x7FEB, 200)
    poke(0x7FEC, 0)
    poke(0x7FED, 0)


def lock_piece():
    global score, lines_done
    i = 0
    while i < 4:
        cell_xy(piece, rot, i)
        x = px + cx
        y = py + cy
        if y >= 0:
            well[y * W + x] = 1
        i = i + 1
    # clear full lines
    y = H - 1
    while y >= 0:
        full = 1
        x = 0
        while x < W:
            if well[y * W + x] == 0:
                full = 0
            x = x + 1
        if full:
            lines_done = lines_done + 1
            score = score + 100
            blip(202)
            yy = y
            while yy > 0:
                memcpyb(well, yy * W, well, (yy - 1) * W, W)
                yy = yy - 1
            memsetb(well, 0, 0, W)
        else:
            y = y - 1


def main():
    global piece, px, py, rot
    set_shapes()
    piece = rand(7)
    while True:
        draw()
        delay(160)
        k = getkey_nb()
        while k != 0:
            if k == 113:
                cls()
                puts("Final score ")
                putn(score)
                putc(10)
                return
            elif k == KEY_LEFT:
                if fits(piece, rot, px - 1, py):
                    px = px - 1
            elif k == KEY_RIGHT:
                if fits(piece, rot, px + 1, py):
                    px = px + 1
            elif k == KEY_UP:
                nr = (rot + 1) % 4
                if fits(piece, nr, px, py):
                    rot = nr
            elif k == KEY_DOWN:
                if fits(piece, rot, px, py + 1):
                    py = py + 1
            k = getkey_nb()
        if fits(piece, rot, px, py + 1):
            py = py + 1
        else:
            lock_piece()
            piece = rand(7)
            px = 3
            py = 0
            rot = 0
            if not fits(piece, rot, px, py):
                draw()
                puts("\nGame over! Final score ")
                putn(score)
                putc(10)
                return
