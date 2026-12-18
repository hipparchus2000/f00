# SNAKE - snake game for f00 DOS.  Arrows or WASD, q quits.

W = 40
H = 20
sx = [0] * 128
sy = [0] * 128
length = 4
dirx = 1
diry = 0
foodx = 30
foody = 10
score = 0


def blip(period):
    # AY channel A blip with envelope decay (0x7FE0 registers)
    poke(0x7FE0, period & 255)
    poke(0x7FE1, period >> 8)
    poke(0x7FE7, 0x3E)
    poke(0x7FE8, 0x10)
    poke(0x7FEB, 200)
    poke(0x7FEC, 0)
    poke(0x7FED, 0)


def place_food():
    global foodx, foody
    while True:
        foodx = 1 + rand(W - 2)
        foody = 1 + rand(H - 2)
        ok = 1
        i = 0
        while i < length:
            if sx[i] == foodx and sy[i] == foody:
                ok = 0
            i = i + 1
        if ok:
            return


def draw():
    cls()
    cursor(0, 0)
    puts("SNAKE  score ")
    putn(score)
    puts("  length ")
    putn(length)
    puts("   arrows/WASD  q quit")
    x = 0
    while x < W:
        cursor(x, 1)
        putc(35)
        cursor(x, H)
        putc(35)
        x = x + 1
    y = 1
    while y < H:
        cursor(0, y + 1)
        putc(35)
        cursor(W - 1, y + 1)
        putc(35)
        y = y + 1
    cursor(foodx, foody + 1)
    attr(0x0E)
    putc(42)
    attr(7)
    i = length - 1
    while i >= 0:
        cursor(sx[i], sy[i] + 1)
        if i == 0:
            attr(0x0F)
            putc(64)
        else:
            attr(0x0A)
            putc(111)
        i = i - 1
    attr(7)


def main():
    global length, dirx, diry, score
    i = 0
    while i < length:
        sx[i] = 10 - i
        sy[i] = 10
        i = i + 1
    place_food()
    while True:
        draw()
        delay(120)
        k = getkey_nb()
        while k != 0:
            if k == 113:
                cls()
                puts("Final score ")
                putn(score)
                putc(10)
                return
            elif (k == KEY_UP or k == 119) and diry != 1:
                dirx = 0
                diry = 0 - 1
            elif (k == KEY_DOWN or k == 115) and diry != 0 - 1:
                dirx = 0
                diry = 1
            elif (k == KEY_LEFT or k == 97) and dirx != 1:
                dirx = 0 - 1
                diry = 0
            elif (k == KEY_RIGHT or k == 100) and dirx != 0 - 1:
                dirx = 1
                diry = 0
            k = getkey_nb()
        nx = sx[0] + dirx
        ny = sy[0] + diry
        if nx <= 0 or nx >= W - 1 or ny <= 0 or ny >= H - 1:
            draw()
            blip(640)
            puts("\nYou hit the wall! Final score ")
            putn(score)
            putc(10)
            return
        i = 0
        while i < length:
            if sx[i] == nx and sy[i] == ny:
                draw()
                blip(640)
                puts("\nYou bit yourself! Final score ")
                putn(score)
                putc(10)
                return
            i = i + 1
        eat = nx == foodx and ny == foody
        if eat and length < 120:
            length = length + 1
            score = score + 10
            blip(160)
        i = length - 1
        while i > 0:
            sx[i] = sx[i - 1]
            sy[i] = sy[i - 1]
            i = i - 1
        sx[0] = nx
        sy[0] = ny
        if eat:
            place_food()
