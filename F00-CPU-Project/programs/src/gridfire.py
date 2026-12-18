# GRIDFIRE - Llamasoft-inspired colour grid shooter (original).
# Arrows/WASD move on the grid, SPACE fire, q quit.
# Enemies ride the lanes down at you; colours cycle, obviously.

W = 15
H = 16
OX = 25
OY = 4
px = 7
py = 14
score = 0
lives = 3
wave = 1
tickn = 0
# enemies (12)
ex = [0] * 12
ey = [0] * 12
ealive = bytearray(12)
# player shots (6), enemy shots (6)
sx = [0] * 6
sy = [0] * 6
ebx = [0] * 6
eby = [0] * 6


def sfx(n):
    # TODO: AY-3-8910 effects once AY lands in simulator/IDE.
    pass


def spawn_wave():
    i = 0
    while i < 12:
        ealive[i] = 1
        ex[i] = i % W
        ey[i] = i // W
        i = i + 1
    i = 0
    while i < 6:
        sy[i] = 0 - 1
        eby[i] = 0 - 1
        i = i + 1


def remaining():
    n = 0
    i = 0
    while i < 12:
        n = n + ealive[i]
        i = i + 1
    return n


def draw():
    cls()
    cursor(0, 0)
    attr(0x0F)
    puts("GRIDFIRE  score ")
    putn(score)
    puts("  lives ")
    putn(lives)
    puts("  wave ")
    putn(wave)
    puts("   arrows move  SPACE fire  q quit")
    # psychedelic grid: lane colours cycle with time
    y = 0
    while y < H:
        x = 0
        while x < W:
            cursor(OX + x * 2, OY + y)
            attr(1 + (x + y + tickn // 3) % 6)
            putc(43)
            x = x + 1
        y = y + 1
    i = 0
    while i < 12:
        if ealive[i]:
            cursor(OX + ex[i] * 2, OY + ey[i])
            attr(0x0C)
            putc(88)
        i = i + 1
    i = 0
    while i < 6:
        if sy[i] >= 0:
            cursor(OX + sx[i] * 2, OY + sy[i])
            attr(0x0E)
            putc(124)
        if eby[i] >= 0:
            cursor(OX + ebx[i] * 2, OY + eby[i])
            attr(0x0D)
            putc(33)
        i = i + 1
    cursor(OX + px * 2 - 1, OY + py)
    attr(0x0A)
    puts("<A>")
    attr(7)


def main():
    global px, py, score, lives, wave, tickn
    spawn_wave()
    while True:
        draw()
        delay(60)
        tickn = tickn + 1
        k = getkey_nb()
        while k != 0:
            if k == 113:
                cls()
                puts("Final score ")
                putn(score)
                putc(10)
                return
            elif k == KEY_LEFT or k == 97:
                if px > 0:
                    px = px - 1
            elif k == KEY_RIGHT or k == 100:
                if px < W - 1:
                    px = px + 1
            elif k == KEY_UP or k == 119:
                if py > 9:
                    py = py - 1
            elif k == KEY_DOWN or k == 115:
                if py < H - 1:
                    py = py + 1
            elif k == 32:
                i = 0
                while i < 6:
                    if sy[i] < 0:
                        sx[i] = px
                        sy[i] = py - 1
                        sfx(1)
                        i = 99
                    i = i + 1
            k = getkey_nb()
        # enemies descend lanes, weaving
        if tickn % 5 == 0:
            i = 0
            while i < 12:
                if ealive[i]:
                    ey[i] = ey[i] + 1
                    if rand(3) == 0 and ex[i] > 0:
                        ex[i] = ex[i] - 1
                    elif rand(3) == 0 and ex[i] < W - 1:
                        ex[i] = ex[i] + 1
                    if ey[i] >= H:
                        ey[i] = 0
                        lives = lives - 1
                        sfx(3)
                    if ex[i] == px and ey[i] == py:
                        ealive[i] = 0
                        lives = lives - 1
                        sfx(3)
                i = i + 1
        # enemy fire
        if tickn % 14 == 0:
            cand = rand(12)
            if ealive[cand]:
                i = 0
                while i < 6:
                    if eby[i] < 0:
                        ebx[i] = ex[cand]
                        eby[i] = ey[cand] + 1
                        i = 99
                    i = i + 1
        i = 0
        while i < 6:
            if eby[i] >= 0:
                eby[i] = eby[i] + 1
                if ebx[i] == px and eby[i] == py:
                    lives = lives - 1
                    eby[i] = 0 - 1
                    sfx(3)
                elif eby[i] >= H:
                    eby[i] = 0 - 1
            if sy[i] >= 0:
                sy[i] = sy[i] - 1
                if sy[i] < 0:
                    sy[i] = 0 - 1
                else:
                    j = 0
                    while j < 12:
                        if ealive[j] and ex[j] == sx[i]:
                            if ey[j] == sy[i] or ey[j] == sy[i] + 1:
                                ealive[j] = 0
                                score = score + 100
                                sy[i] = 0 - 1
                                sfx(2)
                                j = 99
                        j = j + 1
            i = i + 1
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
        if remaining() == 0:
            wave = wave + 1
            score = score + 500
            spawn_wave()
