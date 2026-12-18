# HEX - hex editor/dump for f00 DOS.  Usage: HEX file
# Arrows move, hex digits edit byte, PgUp/PgDn page,
# Ctrl-S save, q quit.

data = bytearray(2048)
namebuf = bytearray(64)
argbuf = bytearray(64)
dlen = 0
cur = 0
top = 0
modified = 0
nibble = 0


def draw():
    global top
    row = cur // 16
    if row < top:
        top = row
    if row >= top + 16:
        top = row - 15
    cls()
    attr(0x70)
    cursor(0, 0)
    puts(" HEX  ")
    puts(namebuf)
    puts("  ")
    putn(dlen)
    puts(" bytes")
    if modified:
        puts(" *")
    attr(7)
    r = 0
    while r < 16:
        off = (top + r) * 16
        if off >= dlen:
            break
        cursor(0, r + 2)
        putx(off)
        puts("  ")
        c = 0
        while c < 16 and off + c < dlen:
            if off + c == cur:
                attr(0x70)
            v = data[off + c]
            putc(48 + v // 16 + (7 if v // 16 > 9 else 0))
            putc(48 + v % 16 + (7 if v % 16 > 9 else 0))
            attr(7)
            putc(32)
            c = c + 1
        cursor(56, r + 2)
        c = 0
        while c < 16 and off + c < dlen:
            v = data[off + c]
            if v >= 32 and v < 127:
                putc(v)
            else:
                putc(46)
            c = c + 1
        r = r + 1
    attr(0x70)
    cursor(0, 20)
    puts("Offset ")
    putx(cur)
    puts("  byte ")
    if dlen > 0:
        putx(data[cur])
    cursor(0, 21)
    puts("Arrows move  hex digits edit  PgUp/PgDn  ^S save  q quit")
    attr(7)


def main():
    global dlen, cur, modified, nibble
    getargs(argbuf, 63)
    i = 0
    while argbuf[i] == 32:
        i = i + 1
    j = 0
    while argbuf[i] != 0 and argbuf[i] != 32 and j < 60:
        namebuf[j] = argbuf[i]
        i = i + 1
        j = j + 1
    namebuf[j] = 0
    if j == 0:
        puts("Usage: HEX file\n")
        return
    n = file_read(namebuf, data, 2048)
    if n == 0 - 1:
        puts("No such file: ")
        puts(namebuf)
        putc(10)
        return
    dlen = n
    while True:
        draw()
        k = getkey()
        if k == 113:                     # q
            cls()
            return
        elif k == 19:                    # Ctrl-S
            if file_write(namebuf, data, dlen) == 0:
                modified = 0
        elif k == KEY_LEFT:
            if cur > 0:
                cur = cur - 1
            nibble = 0
        elif k == KEY_RIGHT:
            if cur < dlen - 1:
                cur = cur + 1
            nibble = 0
        elif k == KEY_UP:
            if cur >= 16:
                cur = cur - 16
            nibble = 0
        elif k == KEY_DOWN:
            if cur + 16 < dlen:
                cur = cur + 16
            nibble = 0
        elif k == KEY_PGDN:
            cur = cur + 256
            if cur >= dlen:
                cur = dlen - 1
            nibble = 0
        elif k == KEY_PGUP:
            cur = cur - 256
            if cur < 0:
                cur = 0
            nibble = 0
        elif (k >= 48 and k <= 57) or (k >= 97 and k <= 102) or (k >= 65 and k <= 70):
            if k >= 97:
                v = k - 87
            elif k >= 65:
                v = k - 55
            else:
                v = k - 48
            if nibble == 0:
                data[cur] = v * 16 + data[cur] % 16
                nibble = 1
            else:
                data[cur] = data[cur] // 16 * 16 + v
                nibble = 0
                if cur < dlen - 1:
                    cur = cur + 1
            modified = 1
