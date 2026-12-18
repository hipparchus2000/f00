# PACMAN - colour maze chase for f00 DOS (original maze).
# Arrows/WASD steer, q quit.  Eat dots, dodge ghosts,
# corner pellets turn the tables briefly.

W = 38
H = 19
OX = 20
OY = 3
dots = bytearray(722)
wallmap = bytearray(722)
px = 18
py = 14
pdx = 1
pdy = 0
ndx = 1
ndy = 0
score = 0
lives = 3
level = 1
fright = 0
tickn = 0
opx = 18
opy = 14
ogx = [0] * 4
ogy = [0] * 4
gx = [0] * 4
gy = [0] * 4
gdx = [0] * 4
gdy = [0] * 4
# wall rectangles x,y,w,h (original layout)
wx = [0] * 18
wy = [0] * 18
ww = [0] * 18
wh = [0] * 18


def sfx(n):
    # TODO: AY-3-8910 effects once AY lands in simulator/IDE.
    pass


def set_wall(i, x, y, w, h):
    wx[i] = x
    wy[i] = y
    ww[i] = w
    wh[i] = h


def build_maze():
    set_wall(0, 2, 2, 6, 2)
    set_wall(1, 10, 2, 5, 2)
    set_wall(2, 23, 2, 5, 2)
    set_wall(3, 30, 2, 6, 2)
    set_wall(4, 2, 6, 3, 5)
    set_wall(5, 33, 6, 3, 5)
    set_wall(6, 8, 6, 8, 2)
    set_wall(7, 22, 6, 8, 2)
    set_wall(8, 15, 8, 8, 3)
    set_wall(9, 8, 11, 3, 4)
    set_wall(10, 27, 11, 3, 4)
    set_wall(11, 13, 13, 12, 2)
    set_wall(12, 2, 15, 6, 2)
    set_wall(13, 30, 15, 6, 2)
    set_wall(14, 17, 4, 4, 2)
    set_wall(15, 17, 16, 4, 2)
    set_wall(16, 6, 9, 2, 2)
    set_wall(17, 30, 9, 2, 2)


def is_wall(x, y):
    if x < 0 or x >= W or y < 0 or y >= H:
        return 1
    return wallmap[y * W + x]


def fill_wallmap():
    i = 0
    while i < 722:
        wallmap[i] = 0
        i = i + 1
    x = 0
    while x < W:
        wallmap[x] = 1
        wallmap[(H - 1) * W + x] = 1
        x = x + 1
    y = 0
    while y < H:
        wallmap[y * W] = 1
        wallmap[y * W + W - 1] = 1
        y = y + 1
    r = 0
    while r < 18:
        yy = 0
        while yy < wh[r]:
            xx = 0
            while xx < ww[r]:
                wallmap[(wy[r] + yy) * W + wx[r] + xx] = 1
                xx = xx + 1
            yy = yy + 1
        r = r + 1


def reset_positions():
    global px, py, pdx, pdy, ndx, ndy, fright
    px = 18
    py = 14
    pdx = 1
    pdy = 0
    ndx = 1
    ndy = 0
    fright = 0
    gx[0] = 16
    gy[0] = 7
    gx[1] = 18
    gy[1] = 7
    gx[2] = 20
    gy[2] = 7
    gx[3] = 18
    gy[3] = 12
    i = 0
    while i < 4:
        gdx[i] = 1
        gdy[i] = 0
        i = i + 1


def new_level():
    build_maze()
    fill_wallmap()
    y = 0
    while y < H:
        x = 0
        while x < W:
            if is_wall(x, y):
                dots[y * W + x] = 0
            else:
                dots[y * W + x] = 1
            x = x + 1
        y = y + 1
    dots[1 * W + 1] = 2
    dots[1 * W + W - 2] = 2
    dots[(H - 2) * W + 1] = 2
    dots[(H - 2) * W + W - 2] = 2
    dots[14 * W + 18] = 0
    reset_positions()


def dots_left():
    n = 0
    i = 0
    while i < 722:
        if dots[i] != 0:
            n = n + 1
        i = i + 1
    return n


def draw_cell(x, y):
    cursor(OX + x, OY + y)
    if is_wall(x, y):
        attr(0x19)
        putc(35)
    elif dots[y * W + x] == 1:
        attr(0x0F)
        putc(46)
    elif dots[y * W + x] == 2:
        attr(0x0E)
        putc(79)
    else:
        putc(32)


def draw_maze():
    y = 0
    while y < H:
        cursor(OX, OY + y)
        last = 0 - 1
        x = 0
        while x < W:
            if wallmap[y * W + x]:
                a = 0x19
                c = 35
            elif dots[y * W + x] == 1:
                a = 0x0F
                c = 46
            elif dots[y * W + x] == 2:
                a = 0x0E
                c = 79
            else:
                a = 7
                c = 32
            if a != last:
                attr(a)
                last = a
            putc(c)
            x = x + 1
        y = y + 1


def draw():
    global opx, opy
    cursor(0, 0)
    attr(0x0E)
    puts("PACMAN  score ")
    putn(score)
    puts("  lives ")
    putn(lives)
    puts("  level ")
    putn(level)
    puts("   arrows/WASD  q quit   ")
    draw_cell(opx, opy)
    i = 0
    while i < 4:
        draw_cell(ogx[i], ogy[i])
        i = i + 1
    cursor(OX + px, OY + py)
    attr(0x0E)
    if pdx == 1:
        putc(60)
    elif pdx == 0 - 1:
        putc(62)
    elif pdy == 1:
        putc(94)
    else:
        putc(118)
    i = 0
    while i < 4:
        cursor(OX + gx[i], OY + gy[i])
        if fright > 0:
            attr(0x09)
        elif i == 0:
            attr(0x0C)
        elif i == 1:
            attr(0x0D)
        elif i == 2:
            attr(0x0B)
        else:
            attr(0x06)
        putc(77)
        ogx[i] = gx[i]
        ogy[i] = gy[i]
        i = i + 1
    opx = px
    opy = py
    attr(7)


def move_ghost(i):
    # greedy chase (or flee when frightened), some randomness
    best = 0 - 9999
    bx2 = gx[i]
    by2 = gy[i]
    d = 0
    while d < 4:
        dx = 0
        dy = 0
        if d == 0:
            dx = 1
        elif d == 1:
            dx = 0 - 1
        elif d == 2:
            dy = 1
        else:
            dy = 0 - 1
        nx = gx[i] + dx
        ny = gy[i] + dy
        if is_wall(nx, ny) == 0:
            if dx != 0 - gdx[i] or dy != 0 - gdy[i]:
                dist = px - nx
                if dist < 0:
                    dist = 0 - dist
                t = py - ny
                if t < 0:
                    t = 0 - t
                dist = dist + t
                val = 0 - dist
                if fright > 0:
                    val = dist
                if i == 3:
                    val = val + rand(6)
                if val > best:
                    best = val
                    bx2 = nx
                    by2 = ny
                    gdx[i] = dx
                    gdy[i] = dy
        d = d + 1
    gx[i] = bx2
    gy[i] = by2


def main():
    global px, py, pdx, pdy, ndx, ndy, score, lives, level
    global fright, tickn
    cls()
    cursor(0, 0)
    attr(0x0E)
    puts("PACMAN  score 0  loading maze...")
    new_level()
    draw_maze()
    while True:
        draw()
        delay(90)
        tickn = tickn + 1
        k = getkey_nb()
        while k != 0:
            if k == 113:
                cls()
                puts("Final score ")
                putn(score)
                putc(10)
                return
            elif k == KEY_UP or k == 119:
                ndx = 0
                ndy = 0 - 1
            elif k == KEY_DOWN or k == 115:
                ndx = 0
                ndy = 1
            elif k == KEY_LEFT or k == 97:
                ndx = 0 - 1
                ndy = 0
            elif k == KEY_RIGHT or k == 100:
                ndx = 1
                ndy = 0
            k = getkey_nb()
        if is_wall(px + ndx, py + ndy) == 0:
            pdx = ndx
            pdy = ndy
        if is_wall(px + pdx, py + pdy) == 0:
            px = px + pdx
            py = py + pdy
        cell = dots[py * W + px]
        if cell == 1:
            score = score + 10
            dots[py * W + px] = 0
            sfx(1)
        elif cell == 2:
            score = score + 50
            dots[py * W + px] = 0
            fright = 70
            sfx(2)
        if fright > 0:
            fright = fright - 1
        if tickn % 2 == 0 or fright > 0:
            i = 0
            while i < 4:
                move_ghost(i)
                i = i + 1
        i = 0
        while i < 4:
            if gx[i] == px and gy[i] == py:
                if fright > 0:
                    score = score + 200
                    gx[i] = 18
                    gy[i] = 7
                    sfx(3)
                else:
                    lives = lives - 1
                    sfx(4)
                    if lives <= 0:
                        draw()
                        cursor(34, 12)
                        attr(0x0C)
                        puts("GAME OVER")
                        cursor(0, 24)
                        attr(7)
                        puts("Final score ")
                        putn(score)
                        putc(10)
                        return
                    reset_positions()
                    i = 99
            i = i + 1
        if dots_left() == 0:
            level = level + 1
            score = score + 1000
            new_level()
            draw_maze()
