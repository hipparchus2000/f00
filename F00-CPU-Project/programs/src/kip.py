# COMMANDER KIP - original bitmap platformer for f00 DOS.
# A small explorer in an orange cap crosses two tile levels,
# stomping patrol bots and swooping birds, gathering stars and
# reaching the exit door.  All art, levels and sounds are
# original to this program.
#
# Bitmap mode 224x160 (gfx_* builtins).  The camera follows
# the player in tile steps: a full visible-tile redraw happens
# when the camera tile changes, and between steps only sprites
# are erased (by redrawing the tiles under them) and redrawn.
# A bytecode VM cannot afford a full redraw every frame; this
# is the performant simple choice.  Background is sky plus
# tile decorations, so tile redraw exactly restores it.
# Controls: arrows/WASD move, SPACE/W/UP jump, S/DOWN stop,
# Q quit (restores text mode).

LW = 48
PW = 12
PH = 14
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
ground = 0
score = 0
lives = 3
level = 1
camx = 0
camoff = 0
invuln = 0
hold = 0
move = 0
jumpq = 0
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
# "0123456789LV") so the HUD can be repainted at the scroll
# offset every frame without draw_char rect-per-pixel cost.
HUDMASK = "\xe0\xa0\xa0\xa0\xe0\x00\x40\xc0\x40\x40\xe0\x00\xc0\x20\x40\x80\xe0\x00\xc0\x20\x40\x20\xc0\x00\xa0\xa0\xe0\x20\x20\x00\xe0\x80\xc0\x20\xc0\x00\x60\x80\xc0\xa0\x40\x00\xe0\x20\x40\x40\x40\x00\x40\xa0\x40\xa0\x40\x00\x40\xa0\x60\x20\xc0\x00\x80\x80\x80\x80\xe0\x00\xa0\xa0\xa0\xa0\x40\x00"

# Sprite data, pre-packed for gfx_blit (nibbles, low = left
# pixel, 0 transparent) and gfx_mask (1bpp MSB first).  The
# patterns they were packed from are in the comments; hex
# digit = palette index.
# HERO:
#   ....4444....
#   ..44444444..
#   ..444444444.
#   ...666666...
#   ...662666...
#   ...666666...
#   ....6666....
#   ..77777777..
#   .6777777776.
#   .6777777776.
#   ...777777...
#   ...77..77...
#   ..777..777..
#   .4444..4444.
HERO_R = "\x00\x00\x44\x44\x00\x00\x00\x44\x44\x44\x44\x00\x00\x44\x44\x44\x44\x04\x00\x60\x66\x66\x06\x00\x00\x60\x26\x66\x06\x00\x00\x60\x66\x66\x06\x00\x00\x00\x66\x66\x00\x00\x00\x77\x77\x77\x77\x00\x60\x77\x77\x77\x77\x06\x60\x77\x77\x77\x77\x06\x00\x70\x77\x77\x07\x00\x00\x70\x07\x70\x07\x00\x00\x77\x07\x70\x77\x00\x40\x44\x04\x40\x44\x04"
HERO_L = "\x00\x00\x44\x44\x00\x00\x00\x44\x44\x44\x44\x00\x40\x44\x44\x44\x44\x00\x00\x60\x66\x66\x06\x00\x00\x60\x66\x62\x06\x00\x00\x60\x66\x66\x06\x00\x00\x00\x66\x66\x00\x00\x00\x77\x77\x77\x77\x00\x60\x77\x77\x77\x77\x06\x60\x77\x77\x77\x77\x06\x00\x70\x77\x77\x07\x00\x00\x70\x07\x70\x07\x00\x00\x77\x07\x70\x77\x00\x40\x44\x04\x40\x44\x04"
# WALKER:
#   .....33.....
#   .....33.....
#   ..FFFFFFFF..
#   .FFFFFFFFFF.
#   .F22FFFF22F.
#   .FFFFFFFFFF.
#   ..FF3333FF..
#   ...FFFFFF...
#   ..FF....FF..
#   .333....333.
WALKER_R = "\x00\x00\x30\x03\x00\x00\x00\x00\x30\x03\x00\x00\x00\xff\xff\xff\xff\x00\xf0\xff\xff\xff\xff\x0f\xf0\x22\xff\xff\x22\x0f\xf0\xff\xff\xff\xff\x0f\x00\xff\x33\x33\xff\x00\x00\xf0\xff\xff\x0f\x00\x00\xff\x00\x00\xff\x00\x30\x33\x00\x00\x33\x03"
# FLYER:
#   CC..........CC
#   .CCC......CCC.
#   ..CCCC..CCCC..
#   ...CCFFFFCC...
#   ....F22FF.....
#   ....FFFFFF....
#   .....FFFF.....
#   ......FF......
FLYER_R = "\xcc\x00\x00\x00\x00\x00\xcc\xc0\xcc\x00\x00\x00\xcc\x0c\x00\xcc\xcc\x00\xcc\xcc\x00\x00\xc0\xfc\xff\xcf\x0c\x00\x00\x00\x2f\xf2\x0f\x00\x00\x00\x00\xff\xff\xff\x00\x00\x00\x00\xf0\xff\x0f\x00\x00\x00\x00\x00\xff\x00\x00\x00"
FLYER_L = "\xcc\x00\x00\x00\x00\x00\xcc\xc0\xcc\x00\x00\x00\xcc\x0c\x00\xcc\xcc\x00\xcc\xcc\x00\x00\xc0\xfc\xff\xcf\x0c\x00\x00\x00\xf0\x2f\xf2\x00\x00\x00\x00\xff\xff\xff\x00\x00\x00\x00\xf0\xff\x0f\x00\x00\x00\x00\x00\xff\x00\x00\x00"
# STAR:
#   ...EE...
#   ...EE...
#   .EEEEEE.
#   EEEEEEEE
#   .EE33EE.
#   ..EEEE..
#   .EE..EE.
#   EE....EE
STAR_R = "\x00\xe0\x0e\x00\x00\xe0\x0e\x00\xe0\xee\xee\x0e\xee\xee\xee\xee\xe0\x3e\xe3\x0e\x00\xee\xee\x00\xe0\x0e\xe0\x0e\xee\x00\x00\xee"
# HEART:
#   .##.##.
#   #######
#   #######
#   .#####.
#   ..###..
#   ...#...
HEART_M = "\x6c\xfe\xfe\x7c\x38\x10"
# CLOUD:
#   .....####.......
#   ...########.....
#   ..############..
#   .##############.
#   ################
CLOUD_M = "\x07\x80\x1f\xe0\x3f\xfc\x7f\xfe\xff\xff"
# Palette RGB444, low/high byte pairs: sky, dark blue,
# white, red, yellow, skin, jeans, grass, dark green,
# dirt, dark brown, pink, grey, bright yellow, orange.
PAL = "\x00\x00\x7c\x04\x24\x01\xff\x0f\x33\x0f\xc3\x0f\xca\x0f\x6a\x02\xa2\x02\x64\x01\x62\x0a\x42\x06\x8c\x0f\x88\x08\xf0\x0f\x60\x0f"

# Tiles: # ground, = platform, S spring, * star,
# E exit, ^ spikes, C cloud, P start, e walker, f flyer.
# MAP1 (packed 4 bits/tile, low nibble first;
# tile codes: .0 #1 =2 S3 *4 E5 ^6 C7 P8 e9 f10):
#   ................................................
#   ....C.................C...............C.........
#   ..............................*.*...............
#   .............................===................
#   ..........*.................................*...
#   ........=====.............................=====.
#   ................*.................e.............
#   ..............====......f.......====............
#   ..P.........e.....*.......S.............^^...E..
#   ####################..##############..##########
MAP1 = "\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x07\x00\x00\x00\x00\x00\x00\x00\x00\x07\x00\x00\x00\x00\x00\x00\x00\x07\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x20\x22\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x22\x22\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x22\x22\x02\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x09\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x22\x22\x00\x00\x00\x0a\x00\x00\x00\x22\x22\x00\x00\x00\x00\x00\x00\x00\x08\x00\x00\x00\x00\x09\x00\x00\x04\x00\x00\x00\x03\x00\x00\x00\x00\x00\x00\x66\x00\x50\x00\x11\x11\x11\x11\x11\x11\x11\x11\x11\x11\x00\x11\x11\x11\x11\x11\x11\x11\x00\x11\x11\x11\x11\x11"
# MAP2 (packed 4 bits/tile, low nibble first;
# tile codes: .0 #1 =2 S3 *4 E5 ^6 C7 P8 e9 f10):
#   ................................................
#   ........C.....................C.................
#   ....................*.*.*.......................
#   ...................=======......................
#   ......*.................................f.......
#   ....====..............................=====.....
#   ............f...............*...................
#   ..........========........====..................
#   ..P.....e.............e.......S.....^^.......E..
#   ##############...################..#############
MAP2 = "\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x07\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x07\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x04\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x20\x22\x22\x22\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x0a\x00\x00\x00\x00\x00\x22\x22\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x22\x22\x02\x00\x00\x00\x00\x00\x00\x00\x00\x0a\x00\x00\x00\x00\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x22\x22\x22\x22\x00\x00\x00\x00\x22\x22\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x08\x00\x00\x09\x00\x00\x00\x00\x00\x00\x09\x00\x00\x00\x03\x00\x00\x66\x00\x00\x00\x50\x00\x11\x11\x11\x11\x11\x11\x11\x00\x10\x11\x11\x11\x11\x11\x11\x11\x01\x10\x11\x11\x11\x11\x11\x11"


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
    return c == 1 or c == 2


def solid_row(x, y):
    if y < 0 or y >= 160:
        return 0
    r = (y >> 4) * 48 + (x >> 4)
    c = mapbuf[r]
    if c == 1 or c == 2:
        return 1
    if (x & 15) <= 4:
        return 0                # right corner in same tile
    c = mapbuf[r + 1]
    if c == 1 or c == 2:
        return 1
    return 0


def collide(x, y):
    # Corner-tile test without four solid_px calls (they
    # dominated frame cost at up to a dozen checks a frame).
    if x < 0 or x > 756:
        return 1
    if solid_row(x, y):
        return 1
    return solid_row(x, y + PH - 1)


def load_level(n):
    global nenemy, px, py, vy, camx, camoff, startx, starty, invuln
    global complete, move, hold, jumpq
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
        if c >= 8:
            mapbuf[i] = 0
            if c == 8:
                startx = (i % LW) * 16 + 2
                starty = (i // LW) * 16 + 2
            elif nenemy < 4:
                ex[nenemy] = (i % LW) * 16 + 2
                ehome[nenemy] = ex[nenemy]
                edir[nenemy] = 0 - 1
                ealive[nenemy] = 1
                if c == 9:
                    etype[nenemy] = 0
                    ey[nenemy] = (i // LW) * 16 + 6
                else:
                    etype[nenemy] = 1
                    ey[nenemy] = (i // LW) * 16 + 4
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
    jumpq = 0


def hurt():
    global lives, px, py, vy, invuln, gameover, camx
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
    invuln = 80


def update_enemies():
    global score, vy
    i = 0
    while i < nenemy:
        if ealive[i] and ex[i] > camx - 40 and ex[i] < camx + 264:
            if etype[i] == 0:
                nx = ex[i] + edir[i]
                front = nx + 11
                if edir[i] < 0:
                    front = nx
                if solid_px(front, ey[i] + 5) or not solid_px(front, ey[i] + 10):
                    edir[i] = 0 - edir[i]
                else:
                    ex[i] = nx
            else:
                ex[i] = ex[i] + edir[i]
                if ex[i] < ehome[i] - 36 or ex[i] > ehome[i] + 36:
                    edir[i] = 0 - edir[i]
                bob = (frame_n // 4) % 16
                if bob > 8:
                    bob = 16 - bob
                ey[i] = ebase[i] + bob - 4
            if (px < ex[i] + 12 and px + PW > ex[i] and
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
    global px, py, vy, ground, camx, camoff, invuln, jumpq, hold, move
    global score, complete
    if hold > 0:
        hold = hold - 1
    else:
        move = 0
    if jumpq > 0:
        jumpq = jumpq - 1
    ground = collide(px, py + 1)
    if jumpq > 0 and ground:
        vy = 0 - 10
        jumpq = 0
        ground = 0
        sfx(320)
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
    # Gravity and vertical movement.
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
    # Springs, spikes, pickups and the exit, by centre tile.
    if py < 150:
        c = mapbuf[((py + PH - 2) >> 4) * LW + ((px + 6) >> 4)]
        if c == 3 and vy >= 0:
            vy = 0 - 14
            sfx(110)
        elif c == 6:
            hurt()
        idx = ((py + 7) >> 4) * LW + ((px + 6) >> 4)
        c = mapbuf[idx]
        if c == 4:
            mapbuf[idx] = 0
            score = score + 100
            sfx(160)
        elif c == 5:
            complete = 1
            score = score + 500
            sfx(240)
    if py > 168:
        invuln = 0
        hurt()
    if invuln > 0:
        invuln = invuln - 1
    update_enemies()
    smooth = px + 6 - 112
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
    if c == 0:
        gfx_rect(sx, sy, 16, 16, 1)
    elif c == 1:
        gfx_rect(sx, sy, 16, 16, 10)
        above = 0
        if ty > 0:
            above = mapbuf[idx - LW]
        if above != 1 and above != 2:
            gfx_rect(sx, sy, 16, 4, 8)
            gfx_rect(sx, sy + 4, 16, 1, 9)
    elif c == 2:
        gfx_rect(sx, sy, 16, 16, 1)
        gfx_rect(sx, sy, 16, 6, 10)
        gfx_rect(sx, sy, 16, 2, 5)
    elif c == 3:
        gfx_rect(sx, sy, 16, 16, 1)
        gfx_rect(sx + 1, sy + 13, 14, 3, 13)
        gfx_rect(sx + 3, sy + 10, 10, 3, 15)
        gfx_rect(sx + 5, sy + 7, 6, 2, 13)
    elif c == 4:
        gfx_rect(sx, sy, 16, 16, 1)
        gfx_blit(sx + 4, sy + 4 + (((frame_n >> 3) + tx) & 1),
                 8, 8, STAR_R, 0)
    elif c == 5:
        gfx_rect(sx, sy, 16, 16, 1)
        gfx_rect(sx + 1, sy - 14, 14, 30, 11)
        gfx_rect(sx + 3, sy - 12, 10, 28, 7)
        gfx_rect(sx + 5, sy - 8, 6, 8, 1)
        gfx_pixel(sx + 11, sy + 6, 14)
        draw_text(sx + 2, sy - 13, "EXIT", 14, 1)
    elif c == 6:
        gfx_rect(sx, sy, 16, 16, 1)
        gfx_rect(sx, sy + 14, 16, 2, 13)
        i = 0
        while i < 4:
            gfx_rect(sx + i * 4 + 1, sy + 10, 2, 4, 3)
            gfx_pixel(sx + i * 4 + 1, sy + 8, 3)
            i = i + 1
    elif c == 7:
        gfx_rect(sx, sy, 16, 16, 1)
        gfx_mask(sx, sy, 16, 5, CLOUD_M, 3)

def draw_sprites():
    i = 0
    while i < nenemy:
        if ealive[i] and ex[i] > camx - 16 and ex[i] < camx + 224:
            if etype[i] == 0:
                gfx_blit(ex[i] - camx, ey[i], 12, 10, WALKER_R, 0)
            else:
                off = FLYER_R
                if edir[i] < 0:
                    off = FLYER_L
                gfx_blit(ex[i] - camx, ey[i], 14, 8, off, 0)
        i = i + 1
    if invuln % 8 < 6:
        off = HERO_R
        if face < 0:
            off = HERO_L
        bob = 0
        if ground and move != 0 and (frame_n >> 2) & 1:
            bob = 0 - 1
        gfx_blit(px - camx, py + bob, 12, 14, off, 0)


def draw_hud(off):
    # Painted in the framebuffer at x=off so the scroll
    # register leaves the HUD stationary on screen.  The bar
    # itself is full-width in fb (painted by draw(), and
    # repainted if sprite erase touches it), so only the
    # elements move; erase their previous positions first.
    gfx_rect(0, 0, 52, 13, 2)
    gfx_rect(88, 0, 32, 13, 2)
    gfx_rect(172, 0, 52, 13, 2)
    gfx_blit(4 + off, 2, 8, 8, STAR_R, 0)
    d = 1000
    x = 16 + off
    while d > 0:
        gfx_mask(x, 4, 3, 5, HUDMASK + ((score // d) % 10) * 3, 3)
        x = x + 4
        d = d // 10
    gfx_mask(92 + off, 4, 3, 5, HUDMASK + 30, 3)
    gfx_mask(96 + off, 4, 3, 5, HUDMASK + 33, 3)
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

def erase_sprites(oldpx, oldpy):
    # Called after update, just before redraw, so sprites are
    # only missing briefly.  Enemy regions are expanded to
    # cover where they were before this frame's move.
    erase_region(oldpx, oldpy - 1, PW, PH + 1)
    i = 0
    while i < nenemy:
        if ealive[i] and ex[i] > camx - 18 and ex[i] < camx + 224:
            erase_region(ex[i] - 2, ey[i] - 6, 18, 16)
        i = i + 1

def poll_keys():
    global move, hold, face, jumpq, quit
    k = getkey_nb()
    while k != 0:
        if k == 113 or k == 81 or k == 27:
            quit = 1
        elif k == KEY_LEFT or k == 97 or k == 65:
            move = 0 - 1
            face = 0 - 1
            hold = 7
        elif k == KEY_RIGHT or k == 100 or k == 68:
            move = 1
            face = 1
            hold = 7
        elif k == KEY_DOWN or k == 115 or k == 83:
            move = 0
            hold = 0
        elif k == KEY_UP or k == 119 or k == 87 or k == 32:
            jumpq = 6
        k = getkey_nb()


def wait_key():
    # Returns 1 for space/enter, 0 for Q/ESC.  Blinks prompt.
    global quit
    t = 0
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
        t = t + 1
        if t % 24 == 12:
            gfx_rect(52, 132, 120, 12, 2)
        elif t % 24 == 0:
            draw_text_c(134, "PRESS SPACE", 3, 1)


def title():
    # Scrolling hills intro, then the title proper.
    gfx_clear(1)
    i = 0
    while i < 6:
        gfx_rect(i * 48 - 16, 104, 48, 56, 9)
        gfx_rect(i * 48 - 4, 84, 24, 20, 8)
        gfx_mask(i * 61 % 208, 24 + (i * 13) % 30, 16, 5, CLOUD_M, 3)
        i = i + 1
    i = 0
    while i < 24:
        gfx_scroll(i, 0)
        k = getkey_nb()
        if k == 113 or k == 27:
            gfx_scroll(0, 0)
            return 0
        if k == 32:
            gfx_scroll(0, 0)
            return 1
        delay(12)
        i = i + 1
    gfx_scroll(0, 0)
    gfx_clear(1)
    gfx_rect(0, 118, 224, 42, 8)
    gfx_rect(0, 118, 224, 4, 9)
    i = 0
    while i < 5:
        gfx_mask(i * 53 % 208, 16 + (i * 19) % 28, 16, 5, CLOUD_M, 3)
        i = i + 1
    draw_text_c(26, "COMMANDER", 2, 3)
    draw_text_c(46, "KIP", 4, 6)
    gfx_blit(106, 92, 12, 14, HERO_R, 0)
    gfx_blit(70, 96, 12, 10, WALKER_R, 0)
    gfx_blit(142, 90, 14, 8, FLYER_R, 0)
    draw_text_c(126, "ARROWS/WASD JUMP", 3, 1)
    draw_text_c(134, "PRESS SPACE", 3, 1)
    draw_text_c(144, "Q QUIT", 2, 1)
    return wait_key()


def banner(lines, col):
    gfx_scroll(0, 0)
    gfx_clear(2)
    draw_text_c(52, lines, col, 3)
    draw_num(96, 92, score, 3)
    draw_text_c(134, "PRESS SPACE", 3, 1)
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
            update()
            if camx != oldcam or score != oldscore or lives != oldlives:
                draw()
            else:
                erase_sprites(oldpx, oldpy)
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
            draw_text_c(134, "PRESS SPACE", 3, 1)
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
    puts("COMMANDER KIP - final score ")
    putn(score)
    puts("\nThanks for playing.")
