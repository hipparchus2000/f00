# GALAXIAN - colour formation shooter for f00 DOS.
# Arrows/A,D move, SPACE fire, q quit.  Aliens swoop at you.

COLS = 8
ROWS = 3
alive = bytearray(24)
px = 39
score = 0
lives = 3
wave = 1
formx = 10
formdir = 1
tickn = 0
# swooping attacker (-1 = none)
sw = -1
swx = 0
swy = 0
swphase = 0
# player bullet
bx = 0
by = 0
# enemy bullets (4)
ebx = [0] * 4
eby = [0] * 4


def sfx(n):
    # TODO: AY-3-8910 effects once AY lands in simulator/IDE.
    pass


def alien_xy(i):
    global ax, ay
    ax = formx + (i % COLS) * 7
    ay = 3 + (i // COLS) * 2


ax = 0
ay = 0


def new_wave():
    global formx, formdir, sw, by
    i = 0
    while i < 24:
        alive[i] = 1
        i = i + 1
    formx = 10
    formdir = 1
    sw = -1
    by = 0 - 1
    i = 0
    while i < 4:
        eby[i] = 0 - 1
        i = i + 1


def remaining():
    n = 0
    i = 0
    while i < 24:
        n = n + alive[i]
        i = i + 1
    return n


def draw():
    cls()
    cursor(0, 0)
    attr(0x0F)
    puts("GALAXIAN  score ")
    putn(score)
    puts("  lives ")
    putn(lives)
    puts("  wave ")
    putn(wave)
    puts("   arrows move  SPACE fire  q quit")
    # stars
    i = 0
    while i < 30:
        cursor((i * 37 + tickn // 4) % 80, 2 + (i * 13) % 21)
        attr(0x08)
        putc(46)
        i = i + 1
    i = 0
    while i < 24:
        if alive[i] and i != sw:
            alien_xy(i)
            cursor(ax, ay)
            if i < 8:
                attr(0x0D)
                puts("<W>")
            elif i < 16:
                attr(0x0E)
                puts("<V>")
            else:
                attr(0x0B)
                puts("<o>")
        i = i + 1
    if sw >= 0 and alive[sw]:
        cursor(swx, swy)
        attr(0x0C)
        puts("<W>")
    if by >= 0:
        cursor(bx, by)
        attr(0x0F)
        putc(124)
    i = 0
    while i < 4:
        if eby[i] >= 0:
            cursor(ebx[i], eby[i])
            attr(0x0C)
            putc(33)
        i = i + 1
    cursor(px - 1, 23)
    attr(0x0A)
    puts("/A\\")
    attr(7)


def hit_player(x, y):
    return y == 23 and x >= px - 1 and x <= px + 1


def main():
    global px, score, lives, wave, formx, formdir, tickn
    global sw, swx, swy, swphase, bx, by
    new_wave()
    while True:
        draw()
        delay(55)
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
                if px > 2:
                    px = px - 2
            elif k == KEY_RIGHT or k == 100:
                if px < 77:
                    px = px + 2
            elif k == 32:
                if by < 0:
                    bx = px
                    by = 22
                    sfx(1)
            k = getkey_nb()
        # formation drift
        if tickn % 6 == 0:
            formx = formx + formdir
            if formx > 18 or formx < 4:
                formdir = 0 - formdir
        # launch a swooper
        if sw < 0 and tickn % 40 == 0 and remaining() > 0:
            tries = 0
            while tries < 24:
                cand = rand(24)
                if alive[cand]:
                    sw = cand
                    alien_xy(cand)
                    swx = ax + 1
                    swy = ay
                    swphase = 0
                    tries = 99
                tries = tries + 1
        if sw >= 0:
            swphase = swphase + 1
            swy = swy + 1
            if swphase % 4 < 2:
                swx = swx + 2
            else:
                swx = swx - 2
            if swx < 1:
                swx = 1
            if swx > 76:
                swx = 76
            if hit_player(swx + 1, swy):
                lives = lives - 1
                alive[sw] = 0
                sw = -1
                sfx(3)
            elif swy > 23:
                sw = -1
        # enemy fire
        if tickn % 18 == 0:
            i = 0
            while i < 4:
                if eby[i] < 0:
                    cand = rand(24)
                    if alive[cand] and cand != sw:
                        alien_xy(cand)
                        ebx[i] = ax + 1
                        eby[i] = ay + 1
                    i = 99
                i = i + 1
        i = 0
        while i < 4:
            if eby[i] >= 0:
                eby[i] = eby[i] + 1
                if hit_player(ebx[i], eby[i]):
                    lives = lives - 1
                    eby[i] = 0 - 1
                    sfx(3)
                elif eby[i] > 23:
                    eby[i] = 0 - 1
            i = i + 1
        # player bullet
        if by >= 0:
            by = by - 1
            if by < 1:
                by = 0 - 1
            else:
                i = 0
                while i < 24:
                    if alive[i] and i != sw:
                        alien_xy(i)
                        if by == ay and bx >= ax and bx <= ax + 2:
                            alive[i] = 0
                            score = score + 30 + (2 - i // COLS) * 20
                            by = 0 - 1
                            sfx(2)
                            i = 99
                    i = i + 1
                if by >= 0 and sw >= 0 and alive[sw]:
                    if by == swy and bx >= swx and bx <= swx + 2:
                        alive[sw] = 0
                        score = score + 150
                        sw = -1
                        by = 0 - 1
                        sfx(2)
        if lives <= 0:
            draw()
            cursor(30, 12)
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
            new_wave()
