# JUNE OF THE JUNGLE - original bitmap platformer for f00 DOS.
# June crosses two jungle levels: climbing vines to the canopy,
# throwing her knife at snakes and spiders, gathering gems and
# reaching the temple door.  All art, levels and sounds are
# original to this program.
#
# Bitmap mode 224x160 (gfx_* builtins).  The camera follows
# the player pixel-smoothly: tiles are drawn for the camera's
# tile column and the hardware scroll register carries the
# sub-tile offset (0..15), so the world moves 3px/frame with
# the player instead of snapping 16px every ~5 frames (the
# jerk in the first version).  A full visible-tile redraw
# happens when the camera tile changes; between steps only
# sprites are erased (by redrawing the tiles under them) and
# redrawn, plus the HUD at its scroll offset.  The scroll
# wrap strip at the right edge (up to 15px) shows the leftmost
# tile column -- mostly sky/ground, so it reads as scenery.
# A full redraw every frame is not affordable: one game frame
# measures ~112k VM steps even with sprite erase (see
# programs/README.md), against a 50k-step 60Hz frame budget.
# Controls: arrows/WASD move and climb vines, W/UP jumps when
# not on a vine, SPACE throws the knife, Q quit
# (restores text mode).

LW = 48
PW = 10
PH = 16
mapbuf = bytearray(480)
ex = [0] * 4
ey = [0] * 4
edir = [0] * 4
etype = [0] * 4
ealive = [0] * 4
ehome = [0] * 4
ebase = [0] * 4
nenemy = 0
px = 32
py = 100
vy = 0
face = 1
climbing = 0
score = 0
lives = 3
level = 1
camx = 0
camoff = 0
invuln = 0
hold = 0
move = 0
upq = 0
downq = 0
throwq = 0
kx = 0
ky = 0
kdir = 1
kactive = 0
frame_n = 0
startx = 32
starty = 100
quit = 0
complete = 0
gameover = 0

# 3x5 font, 2 bytes per glyph, bits row-major MSB first.
CHARSET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 !:-./+="
FONT = "\xed\x2b\xae\x6b\x23\x39\x6e\x6b\xa7\x79\xa4\x79\x6b\x39\xed\x5b\x97\x74\x6a\x32\xad\x5b\x27\x49\xed\x5f\xfd\x5f\x6a\x2b\xa4\x6b\x73\x2b\xad\x6b\x8e\x38\x92\x74\x6f\x5b\x6a\x5b\xfd\x5b\xad\x5a\x92\x5a\xa7\x72\x6f\x7b\x97\x2c\xa7\x62\x8e\x62\xc9\x5b\x8e\x79\xaa\x39\x92\x72\xaa\x2a\xce\x2a\x00\x00\x82\x24\x10\x04\xc0\x01\x02\x00\xa4\x12\xd0\x05\x38\x0e"
# HUD digit/letter glyphs as 1bpp masks (3x5, padded to
# 6 bytes = 3 words each, since gfx src offsets are words,
# "0123456789") so the HUD can be repainted at the scroll
# offset every frame without draw_char rect-per-pixel cost.
HUDMASK = "\xe0\xa0\xa0\xa0\xe0\x00\x40\xc0\x40\x40\xe0\x00\xc0\x20\x40\x80\xe0\x00\xc0\x20\x40\x20\xc0\x00\xa0\xa0\xe0\x20\x20\x00\xe0\x80\xc0\x20\xc0\x00\x60\x80\xc0\xa0\x40\x00\xe0\x20\x40\x40\x40\x00\x40\xa0\x40\xa0\x40\x00\x40\xa0\x60\x20\xc0\x00"

# Sprite data, pre-packed for gfx_blit (nibbles, low = left
# pixel, 0 transparent) and gfx_mask (1bpp MSB first).  The
# patterns they were packed from are in the comments; hex
# digit = palette index.
# HERO:
#   ...4444...
#   ..444444..
#   .A666666A.
#   .A662666A.
#   .A666666A.
#   ..666666..
#   ...6666...
#   ..777777..
#   .67777776.
#   .67777776.
#   ..888888..
#   ..88..88..
#   ..66..66..
#   ..66...66.
#   .BBB...BBB
#   BBB....BBB
HERO_R = "\x00\x40\x44\x04\x00\x00\x44\x44\x44\x00\xa0\x66\x66\x66\x0a\xa0\x66\x62\x66\x0a\xa0\x66\x66\x66\x0a\x00\x66\x66\x66\x00\x00\x60\x66\x06\x00\x00\x77\x77\x77\x00\x60\x77\x77\x77\x06\x60\x77\x77\x77\x06\x00\x88\x88\x88\x00\x00\x88\x00\x88\x00\x00\x66\x00\x66\x00\x00\x66\x00\x60\x06\xb0\xbb\x00\xb0\xbb\xbb\x0b\x00\xb0\xbb"
HERO_L = "\x00\x40\x44\x04\x00\x00\x44\x44\x44\x00\xa0\x66\x66\x66\x0a\xa0\x66\x26\x66\x0a\xa0\x66\x66\x66\x0a\x00\x66\x66\x66\x00\x00\x60\x66\x06\x00\x00\x77\x77\x77\x00\x60\x77\x77\x77\x06\x60\x77\x77\x77\x06\x00\x88\x88\x88\x00\x00\x88\x00\x88\x00\x00\x66\x00\x66\x00\x60\x06\x00\x66\x00\xbb\x0b\x00\xbb\x0b\xbb\x0b\x00\xb0\xbb"
# SNAKE:
#   ..........FFFF
#   .........F22FF
#   .........FFFFF
#   ..FFFF....FFF.
#   .FFFFFFFF.....
#   FFFF..FFFFFF..
#   .FFFF....FFFF.
#   ..FFFFFFFFFF..
SNAKE_R = "\x00\x00\x00\x00\x00\xff\xff\x00\x00\x00\x00\xf0\x22\xff\x00\x00\x00\x00\xf0\xff\xff\x00\xff\xff\x00\x00\xff\x0f\xf0\xff\xff\xff\x0f\x00\x00\xff\xff\x00\xff\xff\xff\x00\xf0\xff\x0f\x00\xf0\xff\x0f\x00\xff\xff\xff\xff\xff\x00"
SNAKE_L = "\xff\xff\x00\x00\x00\x00\x00\xff\x22\x0f\x00\x00\x00\x00\xff\xff\x0f\x00\x00\x00\x00\xf0\xff\x00\x00\xff\xff\x00\x00\x00\xf0\xff\xff\xff\x0f\x00\xff\xff\xff\x00\xff\xff\xf0\xff\x0f\x00\xf0\xff\x0f\x00\xff\xff\xff\xff\xff\x00"
# SPIDER:
#   .2......2.
#   ..2....2..
#   ...2222...
#   ..222222..
#   .22444222.
#   .22222222.
#   ..222222..
#   ...2222...
#   ..2....2..
#   .2......2.
SPIDER_R = "\x20\x00\x00\x00\x02\x00\x02\x00\x20\x00\x00\x20\x22\x02\x00\x00\x22\x22\x22\x00\x20\x42\x44\x22\x02\x20\x22\x22\x22\x02\x00\x22\x22\x22\x00\x00\x20\x22\x02\x00\x00\x02\x00\x20\x00\x20\x00\x00\x00\x02"
# GEM:
#   ...CC...
#   ..C33C..
#   .CCCCCC.
#   CCCCC3CC
#   .CCCCCC.
#   ..CCCC..
#   ...CC...
#   ....C...
GEM_R = "\x00\xc0\x0c\x00\x00\x3c\xc3\x00\xc0\xcc\xcc\x0c\xcc\xcc\x3c\xcc\xc0\xcc\xcc\x0c\x00\xcc\xcc\x00\x00\xc0\x0c\x00\x00\x00\x0c\x00"
# HEART:
#   .##.##.
#   #######
#   #######
#   .#####.
#   ..###..
#   ...#...
HEART_M = "\x6c\xfe\xfe\x7c\x38\x10"
# KNIFE (mask, handle at right; flipped copy for left):
#   ......##
#   ########
#   ......##
KNIFE_R = "\x03\xff\x03"
KNIFE_L = "\xc0\xff\xc0"
# LEAF (mask):
#   ....####........
#   ..########......
#   .############...
#   ################
#   .##############.
#   ..############..
#   ....####..##....
#   ........##......
LEAF_M = "\x0f\x00\x3f\xc0\x7f\xf8\xff\xff\x7f\xfe\x3f\xfc\x0f\x30\x00\xc0"
# Palette RGB444, low/high byte pairs: mint sky, dark green,
# white, red, yellow, skin, khaki, leaf, dark leaf, brown,
# dark brown, cyan gem, stone, bright yellow, orange.
PAL = "\x00\x00\xdb\x09\x32\x01\xff\x0f\x33\x0f\xc3\x0f\xca\x0f\x64\x08\xa2\x02\x53\x01\x62\x0a\x42\x06\xee\x00\x99\x09\xf0\x0f\x60\x0f"

# Tiles: # floor, = branch, L leaf platform, V vine, g gem,
# E temple door, ^ thorns, F flower, P start, s snake,
# p spider.  Rows concatenated, 48 tiles wide.
# MAP1 (packed 4 bits/tile, low nibble first;
# tile codes: .0 #1 =2 L3 V4 g5 E6 ^7 F8 P9 s10 p11):
#   ................................................
#   ......F...................F.....................
#   ..................g.g...........................
#   .................LLLLL..........................
#   ........g...........V...............g...........
#   ......=====.........V.............=====.........
#   ....................V.......p...................
#   ............====....V.........====..............
#   ..P.......s.........V...g...............^^...E..
#   ##################..################..##########
MAP1 = "\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x05\x05\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x30\x33\x33\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x05\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\x05\x00\x00\x00\x00\x00\x00\x00\x00\x22\x22\x02\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x22\x22\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x0b\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x22\x22\x00\x00\x04\x00\x00\x00\x00\x22\x22\x00\x00\x00\x00\x00\x00\x00\x00\x09\x00\x00\x00\x0a\x00\x00\x00\x00\x04\x00\x05\x00\x00\x00\x00\x00\x00\x00\x77\x00\x60\x00\x11\x11\x11\x11\x11\x11\x11\x11\x11\x00\x11\x11\x11\x11\x11\x11\x11\x11\x00\x11\x11\x11\x11\x11"
# MAP2 (packed 4 bits/tile, low nibble first;
# tile codes: .0 #1 =2 L3 V4 g5 E6 ^7 F8 P9 s10 p11):
#   ................................................
#   ................................................
#   ........................g.g.g...................
#   .......................LLLLLLL..................
#   ..........p.....V...............V.....g.......
#   ........=====...V...............V.....=====.....
#   ................V...............V...............
#   ................V...====........V.........===...
#   ..P...s.........V.........s.....V...^^.......E..
#   #############..#################..##############
MAP2 = "\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x05\x05\x05\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x30\x33\x33\x33\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x0b\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x05\x00\x00\x00\x00\x00\x00\x00\x22\x22\x02\x00\x04\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x22\x22\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00\x22\x22\x00\x00\x00\x00\x04\x00\x00\x00\x00\x22\x02\x00\x00\x09\x00\x0a\x00\x00\x00\x00\x04\x00\x00\x00\x00\x0a\x00\x00\x04\x00\x77\x00\x00\x00\x60\x00\x11\x11\x11\x11\x11\x11\x01\x10\x11\x11\x11\x11\x11\x11\x11\x11\x00\x11\x11\x11\x11\x11\x11\x11"


def sfx(p):
    # AY channel A tone with envelope decay, period p.
    poke(0x7FE0, p & 255)
    poke(0x7FE1, p >> 8)
    poke(0x7FE7, 0x3E)
    poke(0x7FE8, 0x10)
    poke(0x7FEB, 220)
    poke(0x7FEC, 0)
    poke(0x7FED, 0)


def silence():
    poke(0x7FE7, 0x3F)
    poke(0x7FE8, 0)
    poke(0x7FE9, 0)
    poke(0x7FEA, 0)


def init_gfx():
    gfx_mode(1)
    i = 0
    while i < 16:
        gfx_palette(i, PAL[i * 2] | (PAL[i * 2 + 1] << 8))
        i = i + 1


def draw_char(x, y, ch, col, sc):
    if ch >= 65 and ch <= 90:
        idx = ch - 65
    elif ch >= 48 and ch <= 57:
        idx = 26 + ch - 48
    else:
        idx = 36
        while idx < 44 and CHARSET[idx] != ch:
            idx = idx + 1
        if idx >= 44:
            return
    v = FONT[idx * 2] | (FONT[idx * 2 + 1] << 8)
    m = 16384
    rx = x
    ry = y
    cx = 0
    i = 0
    while i < 15:
        if v & m:
            gfx_rect(rx, ry, sc, sc, col)
        m = m >> 1
        rx = rx + sc
        cx = cx + 1
        if cx == 3:
            cx = 0
            rx = x
            ry = ry + sc
        i = i + 1


def draw_text(x, y, s, col, sc):
    i = 0
    while s[i]:
        draw_char(x, y, s[i], col, sc)
        x = x + 4 * sc
        i = i + 1


def draw_text_c(y, s, col, sc):
    w = strlenb(s) * 4 * sc - sc
    draw_text((224 - w) // 2, y, s, col, sc)


def draw_num(x, y, n, col):
    d = 1000
    while d > 0:
        draw_char(x, y, 48 + (n // d) % 10, col, 1)
        x = x + 4
        d = d // 10


def solid_px(x, y):
    if x < 0 or x >= 768:
        return 1
    if y < 0 or y >= 160:
        return 0
    c = mapbuf[(y >> 4) * LW + (x >> 4)]
    return c == 1 or c == 2 or c == 3


def solid_row(x, y):
    if y < 0 or y >= 160:
        return 0
    r = (y >> 4) * 48 + (x >> 4)
    c = mapbuf[r]
    if c == 1 or c == 2 or c == 3:
        return 1
    if (x & 15) <= 6:
        return 0                # right corner in same tile
    c = mapbuf[r + 1]
    if c == 1 or c == 2 or c == 3:
        return 1
    return 0


def collide(x, y):
    # Corner-tile test without four solid_px calls (they
    # dominated frame cost at up to a dozen checks a frame).
    if x < 0 or x > 758:
        return 1
    if solid_row(x, y):
        return 1
    return solid_row(x, y + PH - 1)


def on_vine():
    if py < 0 or py > 144:
        return 0
    cx = (px + 5) >> 4
    return (mapbuf[((py + 2) >> 4) * LW + cx] == 4 or
            mapbuf[((py + 8) >> 4) * LW + cx] == 4 or
            mapbuf[((py + 14) >> 4) * LW + cx] == 4)

def load_level(n):
    global nenemy, px, py, vy, camx, camoff, startx, starty, invuln
    global complete, move, hold, upq, downq, climbing, kactive
    src = MAP1
    if n == 2:
        src = MAP2
    memcpyb(mapbuf, 0, src, 0, 240)
    i = 239
    while i >= 0:
        b = mapbuf[i]
        mapbuf[i * 2] = b & 15
        mapbuf[i * 2 + 1] = b >> 4
        i = i - 1
    nenemy = 0
    i = 0
    while i < 480:
        c = mapbuf[i]
        if c >= 9:
            mapbuf[i] = 0
            if c == 9:
                startx = (i % LW) * 16 + 3
                starty = (i // LW) * 16
            elif nenemy < 4:
                ex[nenemy] = (i % LW) * 16 + 1
                ehome[nenemy] = ex[nenemy]
                edir[nenemy] = 0 - 1
                ealive[nenemy] = 1
                if c == 10:
                    etype[nenemy] = 0
                    ey[nenemy] = (i // LW) * 16 + 8
                else:
                    etype[nenemy] = 1
                    ey[nenemy] = (i // LW) * 16
                ebase[nenemy] = ey[nenemy]
                nenemy = nenemy + 1
        i = i + 1
    px = startx
    py = starty
    vy = 0
    camx = 0
    camoff = 0
    invuln = 0
    complete = 0
    move = 0
    hold = 0
    upq = 0
    downq = 0
    climbing = 0
    kactive = 0


def hurt():
    global lives, px, py, vy, invuln, gameover, camx, climbing
    if invuln > 0:
        return
    lives = lives - 1
    sfx(900)
    if lives <= 0:
        gameover = 1
        return
    px = startx
    py = starty
    vy = 0
    camx = 0
    climbing = 0
    invuln = 80


def update_knife():
    global kactive, kx, score
    if not kactive:
        return
    kx = kx + kdir * 5
    if solid_px(kx + 4, ky + 1) or kx < camx - 16 or kx > camx + 240:
        kactive = 0
        return
    i = 0
    while i < nenemy:
        if (ealive[i] and kx < ex[i] + 14 and kx + 8 > ex[i] and
                ky < ey[i] + 10 and ky + 3 > ey[i]):
            ealive[i] = 0
            score = score + 200
            kactive = 0
            sfx(520)
            i = nenemy
        i = i + 1


def update_enemies():
    global score, vy
    i = 0
    while i < nenemy:
        if ealive[i] and ex[i] > camx - 40 and ex[i] < camx + 264:
            if etype[i] == 0:
                nx = ex[i] + edir[i]
                front = nx + 13
                if edir[i] < 0:
                    front = nx
                if solid_px(front, ey[i] + 4) or not solid_px(front, ey[i] + 8):
                    edir[i] = 0 - edir[i]
                else:
                    ex[i] = nx
            else:
                ex[i] = ex[i] + edir[i]
                if ex[i] < ehome[i] - 20 or ex[i] > ehome[i] + 20:
                    edir[i] = 0 - edir[i]
                bob = (frame_n >> 2) & 15
                if bob > 8:
                    bob = 16 - bob
                ey[i] = ebase[i] + bob - 4
            if (px < ex[i] + 14 and px + PW > ex[i] and
                    py < ey[i] + 10 and py + PH > ey[i]):
                if vy > 0 and py + PH - ey[i] < 9:
                    ealive[i] = 0
                    score = score + 200
                    vy = 0 - 7
                    sfx(520)
                else:
                    hurt()
        i = i + 1


def update():
    global px, py, vy, camx, camoff, invuln, hold, move, score
    global complete, climbing, upq, downq, throwq
    global kx, ky, kdir, kactive
    if hold > 0:
        hold = hold - 1
    else:
        move = 0
    if upq > 0:
        upq = upq - 1
    if downq > 0:
        downq = downq - 1
    if throwq > 0:
        throwq = throwq - 1
    ground = collide(px, py + 1)
    if climbing:
        vy = 0
        if upq > 0 and not collide(px, py - 2):
            py = py - 2
        if downq > 0 and not collide(px, py + 2):
            py = py + 2
        if hold >= 6 and move != 0:
            climbing = 0
        elif not on_vine():
            climbing = 0
            if upq > 0:
                vy = 0 - 9
                upq = 0
                sfx(320)
        elif collide(px, py + 1) and downq > 0:
            climbing = 0
    else:
        if on_vine() and (upq > 0 or downq > 0):
            climbing = 1
            px = ((px + 5) // 16) * 16 + 3
            vy = 0
        elif upq > 0 and ground:
            vy = 0 - 10
            upq = 0
            ground = 0
            sfx(320)
    if throwq > 0 and not kactive:
        kdir = face
        kx = px + 10
        if face < 0:
            kx = px - 8
        ky = py + 6
        kactive = 1
        throwq = 0
        sfx(200)
    if not climbing:
        # Move the full 3px, then back out of any wall: one
        # collide check instead of three (3px < tile, no tunnel).
        if move != 0:
            px = px + move + move + move
            while collide(px, py):
                px = px - move
        if px < 0:
            px = 0
        if px > LW * 16 - PW:
            px = LW * 16 - PW
        vy = vy + 1
        if vy > 8:
            vy = 8
        # Full vertical step, then back out (vy <= 8 < tile).
        if vy != 0:
            vstep = 1
            if vy < 0:
                vstep = 0 - 1
            py = py + vy
            if collide(px, py):
                while collide(px, py):
                    py = py - vstep
                vy = 0
    ground = collide(px, py + 1)
    if py < 150:
        if mapbuf[((py + PH - 2) >> 4) * LW + ((px + 5) >> 4)] == 7:
            hurt()
        idx = ((py + 8) >> 4) * LW + ((px + 5) >> 4)
        c = mapbuf[idx]
        if c == 5:
            mapbuf[idx] = 0
            score = score + 100
            sfx(140)
        elif c == 6:
            complete = 1
            score = score + 500
            sfx(240)
    if py > 168:
        invuln = 0
        hurt()
    if invuln > 0:
        invuln = invuln - 1
    update_knife()
    update_enemies()
    smooth = px + 5 - 112
    if smooth < 0:
        smooth = 0
    if smooth > 544:            # LW*16 - 224
        smooth = 544
    camoff = smooth & 15
    camx = smooth - camoff


def draw_tile(tx, ty, sx, sy):
    c = 0
    idx = ty * LW + tx
    if tx >= 0 and tx < LW and ty >= 0 and ty < 10:
        c = mapbuf[idx]
    if c == 1:
        gfx_rect(sx, sy, 16, 16, 10)
        above = 0
        if ty > 0:
            above = mapbuf[idx - LW]
        if above < 1 or above > 3:
            gfx_rect(sx, sy, 16, 4, 8)
            gfx_rect(sx, sy + 4, 16, 1, 9)
        return
    gfx_rect(sx, sy, 16, 16, 1)
    if c == 2:
        gfx_rect(sx, sy + 5, 16, 6, 10)
        gfx_rect(sx, sy + 5, 16, 2, 8)
    elif c == 3:
        gfx_rect(sx, sy, 16, 10, 8)
        gfx_rect(sx, sy, 16, 3, 14)
    elif c == 4:
        gfx_rect(sx + 7, sy, 2, 16, 9)
        gfx_pixel(sx + 5, sy + 4, 8)
        gfx_pixel(sx + 10, sy + 11, 8)
    elif c == 5:
        gfx_blit(sx + 4, sy + 5, 8, 8, GEM_R, 0)
    elif c == 6:
        gfx_rect(sx, sy - 14, 16, 30, 13)
        gfx_rect(sx + 3, sy - 10, 10, 26, 2)
        gfx_blit(sx + 4, sy - 13, 8, 8, GEM_R, 0)
    elif c == 7:
        gfx_rect(sx, sy + 14, 16, 2, 9)
        i = 0
        while i < 4:
            gfx_rect(sx + i * 4 + 1, sy + 10, 2, 4, 9)
            gfx_pixel(sx + i * 4 + 1, sy + 8, 4)
            i = i + 1

def draw_sprites():
    i = 0
    while i < nenemy:
        if ealive[i] and ex[i] > camx - 16 and ex[i] < camx + 224:
            if etype[i] == 0:
                off = SNAKE_R
                if edir[i] < 0:
                    off = SNAKE_L
                gfx_blit(ex[i] - camx, ey[i], 14, 8, off, 0)
            else:
                gfx_blit(ex[i] - camx, ey[i], 10, 10, SPIDER_R, 0)
        i = i + 1
    if kactive:
        off = KNIFE_R
        if kdir < 0:
            off = KNIFE_L
        gfx_mask(kx - camx, ky, 8, 3, off, 13)
    off = HERO_R
    if face < 0:
        off = HERO_L
    gfx_blit(px - camx, py, 10, 16, off, 0)


def draw_hud(off):
    # Painted in the framebuffer at x=off so the scroll
    # register leaves the HUD stationary on screen.  The bar
    # itself is full-width in fb (painted by draw(), and
    # repainted if sprite erase touches it), so only the
    # elements move; erase their previous positions first.
    gfx_rect(0, 0, 52, 13, 2)
    gfx_rect(88, 0, 32, 13, 2)
    gfx_rect(172, 0, 52, 13, 2)
    gfx_blit(4 + off, 2, 8, 8, GEM_R, 0)
    d = 1000
    x = 16 + off
    while d > 0:
        gfx_mask(x, 4, 3, 5, HUDMASK + ((score // d) % 10) * 3, 3)
        x = x + 4
        d = d // 10
    gfx_mask(100 + off, 4, 3, 5, HUDMASK + level * 3, 14)
    i = 0
    while i < lives:
        gfx_mask(196 - i * 10 + off, 3, 7, 6, HEART_M, 4)
        i = i + 1


def draw():
    gfx_clear(1)
    tx = camx // 16
    while tx < camx // 16 + 14:
        ty = 0
        idx = tx
        while ty < 10:
            if mapbuf[idx] != 0:
                draw_tile(tx, ty, tx * 16 - camx, ty * 16)
            idx = idx + LW
            ty = ty + 1
        tx = tx + 1
    draw_sprites()
    gfx_rect(0, 0, 224, 13, 2)
    draw_hud(camoff)
    gfx_scroll(camoff, 0)


def erase_region(x, y, w, h):
    tx = 0
    if x > 0:
        tx = x >> 4
    ty = 0
    if y > 0:
        ty = y >> 4
    tx1 = (x + w - 1) >> 4
    ty1 = (y + h - 1) >> 4
    if ty1 > 9:
        ty1 = 9
    while ty <= ty1:
        txx = tx
        while txx <= tx1:
            if txx >= 0 and txx < LW and mapbuf[ty * LW + txx] == 0:
                gfx_rect(txx * 16 - camx, ty * 16, 16, 16, 1)
            else:
                draw_tile(txx, ty, txx * 16 - camx, ty * 16)
            txx = txx + 1
        ty = ty + 1

def erase_sprites(oldpx, oldpy, oldkx, oldky, oldk):
    # Called after update, just before redraw, so sprites are
    # only missing briefly.  Enemy regions are expanded to
    # cover where they were before this frame's move.
    erase_region(oldpx, oldpy, PW, PH)
    if oldk:
        erase_region(oldkx, oldky, 8, 3)
    i = 0
    while i < nenemy:
        if ealive[i] and ex[i] > camx - 18 and ex[i] < camx + 224:
            erase_region(ex[i] - 2, ey[i] - 6, 18, 16)
        i = i + 1

def poll_keys():
    global move, hold, face, upq, downq, throwq, quit
    k = getkey_nb()
    while k != 0:
        if k == 113 or k == 81 or k == 27:
            quit = 1
        elif k == KEY_LEFT or k == 97:
            move = 0 - 1
            face = 0 - 1
            hold = 7
        elif k == KEY_RIGHT or k == 100:
            move = 1
            face = 1
            hold = 7
        elif k == KEY_DOWN or k == 115:
            downq = 6
            move = 0
            hold = 0
        elif k == KEY_UP or k == 119:
            upq = 6
        elif k == 32:
            throwq = 6
        k = getkey_nb()


def wait_key():
    global quit
    while True:
        k = getkey_nb()
        while k != 0:
            if k == 32 or k == 13 or k == 10:
                return 1
            if k == 113 or k == 81 or k == 27:
                quit = 1
                return 0
            k = getkey_nb()
        delay(10)

def title():
    gfx_clear(1)
    gfx_rect(0, 122, 224, 38, 9)
    draw_text_c(24, "JUNE", 9, 6)
    draw_text_c(56, "OF THE JUNGLE", 2, 2)
    gfx_blit(107, 88, 10, 16, HERO_R, 0)
    draw_text_c(126, "WASD CLIMB", 3, 1)
    draw_text_c(134, "PRESS SPACE", 3, 1)
    draw_text_c(144, "SPACE KNIFE", 3, 1)
    return wait_key()


def banner(lines, col):
    gfx_scroll(0, 0)
    gfx_clear(2)
    draw_text_c(52, lines, col, 3)
    draw_num(96, 92, score, 3)
    return wait_key()


def play():
    global level, score, lives, gameover, frame_n
    score = 0
    lives = 3
    level = 1
    gameover = 0
    while level <= 2:
        load_level(level)
        draw()
        while not quit and not complete and not gameover:
            poll_keys()
            oldcam = camx
            oldoff = camoff
            oldscore = score
            oldlives = lives
            oldpx = px
            oldpy = py
            oldkx = kx
            oldky = ky
            oldk = kactive
            update()
            if camx != oldcam or score != oldscore or lives != oldlives:
                draw()
            else:
                erase_sprites(oldpx, oldpy, oldkx, oldky, oldk)
                draw_sprites()
                if py < 16:
                    gfx_rect(0, 0, 224, 13, 2)
                    draw_hud(camoff)
                elif camoff != oldoff:
                    draw_hud(camoff)
            gfx_scroll(camoff, 0)
            gfx_vsync()
            frame_n = frame_n + 1
        if quit or gameover:
            return
        if level == 2:
            level = 3
        else:
            level = 2
            gfx_scroll(0, 0)
            gfx_clear(2)
            draw_text_c(64, "LEVEL 2", 3, 3)
            if not wait_key():
                return

def main():
    global quit
    init_gfx()
    quit = 0
    while not quit:
        if not title():
            break
        play()
        if quit:
            break
        if gameover:
            if not banner("GAME OVER", 4):
                break
        else:
            if not banner("YOU WIN!", 14):
                break
    silence()
    gfx_scroll(0, 0)
    gfx_mode(0)
    cls()
    puts("JUNE OF THE JUNGLE - final score ")
    putn(score)
    puts("\nThanks for playing.\n")
