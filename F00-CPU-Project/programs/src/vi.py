# VI - vi-like modal editor for f00 DOS.
# Normal: hjkl, i/a/A/I/o/O, x, dd, yy, p/P, gg/G, 0/$, w/b,
# /search, n, :w :q :q! :wq :e file.  Insert: Esc to normal.
# Usage: VI [file]

text = bytearray(2560)
yank = bytearray(256)
namebuf = bytearray(64)
argbuf = bytearray(64)
cmdbuf = bytearray(64)
searchbuf = bytearray(64)
tlen = 0
pos = 0
top = 0
modified = 0
hasname = 0
mode = 0
pend = 0
yanklen = 0
msg = ""


def line_start(p):
    while p > 0 and text[p - 1] != 10:
        p = p - 1
    return p


def line_end(p):
    while p < tlen and text[p] != 10:
        p = p + 1
    return p


def line_of(p):
    n = 0
    i = 0
    while i < p:
        if text[i] == 10:
            n = n + 1
        i = i + 1
    return n


def line_offset(n):
    i = 0
    while n > 0 and i < tlen:
        if text[i] == 10:
            n = n - 1
        i = i + 1
    return i


def clamp_normal():
    global pos
    if pos > tlen:
        pos = tlen
    if pos > 0 and (pos == tlen or text[pos] == 10):
        if line_start(pos) < pos:
            pos = pos - 1


def insert_byte(ch):
    global tlen, pos, modified
    if tlen >= 2559:
        return
    memcpyb(text, pos + 1, text, pos, tlen - pos)
    text[pos] = ch
    tlen = tlen + 1
    pos = pos + 1
    modified = 1


def delete_range(a, b):
    global tlen, modified
    if b > tlen:
        b = tlen
    if a >= b:
        return
    memcpyb(text, a, text, b, tlen - b)
    tlen = tlen - (b - a)
    modified = 1


def draw():
    global top
    cline = line_of(pos)
    col = pos - line_start(pos)
    if cline < top:
        top = cline
    if cline >= top + 22:
        top = cline - 21
    hoff = 0
    if col >= 80:
        hoff = col - 79
    cls()
    attr(0x70)
    cursor(0, 0)
    puts(" VI  ")
    if hasname:
        puts(namebuf)
    else:
        puts("[No file]")
    if modified:
        puts(" [+]")
    attr(7)
    off = line_offset(top)
    row = 0
    while row < 22 and off <= tlen:
        end = line_end(off)
        cursor(0, row + 1)
        if end - off > hoff:
            n = end - off - hoff
            if n > 80:
                n = 80
            putsn(text, off + hoff, n)
        cursor(0, row + 1)
        if end >= tlen:
            off = tlen + 1
        else:
            off = end + 1
        row = row + 1
    attr(0x70)
    cursor(0, 23)
    if mode == 1:
        puts("-- INSERT --  ")
    if msg != "":
        puts(msg)
    else:
        puts(" Line ")
        putn(cline + 1)
        puts(" Col ")
        putn(col + 1)
    cursor(0, 24)
    puts("i insert  Esc normal  :w write  :q quit  /search  dd del  yy yank  p paste")
    attr(7)
    cursor(col - hoff, cline - top + 1)


def prompt(label, buf):
    attr(0x70)
    cursor(0, 23)
    putrep(32, 79)
    cursor(0, 23)
    puts(label)
    attr(7)
    return readline(buf, 60)


def save_file():
    global modified, hasname, msg
    if not hasname:
        n = prompt("File name: ", namebuf)
        if n == 0:
            msg = "No file name"
            return 0
        hasname = 1
    if file_write(namebuf, text, tlen) == 0:
        modified = 0
        msg = "Written"
        return 1
    msg = "Write FAILED"
    return 0


def load_file():
    global tlen, pos, modified, msg
    n = file_read(namebuf, text, 2559)
    if n == 0 - 1:
        tlen = 0
        msg = "New file"
        return
    w = 0
    i = 0
    while i < n:
        ch = text[i]
        if ch == 13:
            pass
        elif ch == 9:
            text[w] = 32
            w = w + 1
        elif ch >= 32 or ch == 10:
            text[w] = ch
            w = w + 1
        i = i + 1
    tlen = w
    pos = 0
    modified = 0
    msg = "Loaded"


def move_up():
    global pos
    col = pos - line_start(pos)
    start = line_start(pos)
    if start == 0:
        return
    prev_end = start - 1
    prev_start = line_start(prev_end)
    pos = prev_start + col
    if pos > prev_end:
        pos = prev_end


def move_down():
    global pos
    col = pos - line_start(pos)
    end = line_end(pos)
    if end >= tlen:
        return
    next_start = end + 1
    next_end = line_end(next_start)
    pos = next_start + col
    if pos > next_end:
        pos = next_end


def do_search_from(start):
    global pos, msg
    n = strlenb(searchbuf)
    if n == 0:
        return
    i = start
    while i + n <= tlen:
        j = 0
        while j < n and text[i + j] == searchbuf[j]:
            j = j + 1
        if j == n:
            pos = i
            msg = "Found"
            return
        i = i + 1
    msg = "Not found"


def yank_line():
    global yanklen, msg
    a = line_start(pos)
    b = line_end(pos)
    if b < tlen:
        b = b + 1
    yanklen = b - a
    if yanklen > 255:
        yanklen = 255
    memcpyb(yank, 0, text, a, yanklen)
    msg = "Yanked line"


def paste_line(below):
    global pos, tlen, modified
    if yanklen == 0:
        return
    if below:
        at = line_end(pos)
        if at < tlen:
            at = at + 1
        else:
            insert_byte(10)
            at = tlen
    else:
        at = line_start(pos)
    if tlen + yanklen >= 2559:
        return
    memcpyb(text, at + yanklen, text, at, tlen - at)
    memcpyb(text, at, yank, 0, yanklen)
    tlen = tlen + yanklen
    pos = at
    modified = 1


def run_command():
    global msg, hasname
    n = prompt(":", cmdbuf)
    if n == 0:
        return 0
    if cmdbuf[0] == 119 and n == 1:             # w
        save_file()
        return 0
    if cmdbuf[0] == 113 and n == 1:             # q
        if modified:
            msg = "Modified - :q! to quit anyway"
            return 0
        return 1
    if cmdbuf[0] == 113 and cmdbuf[1] == 33:    # q!
        return 1
    if cmdbuf[0] == 119 and cmdbuf[1] == 113:   # wq
        if save_file():
            return 1
        return 0
    if cmdbuf[0] == 101 and cmdbuf[1] == 32:    # e file
        i = 2
        j = 0
        while cmdbuf[i] != 0 and j < 60:
            namebuf[j] = cmdbuf[i]
            i = i + 1
            j = j + 1
        namebuf[j] = 0
        hasname = 1
        load_file()
        return 0
    msg = "Unknown command"
    return 0


def main():
    global pos, msg, hasname, mode, pend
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
    if j > 0:
        hasname = 1
        load_file()
    while True:
        draw()
        k = getkey()
        msg = ""
        if mode == 1:                            # insert mode
            if k == 27:
                mode = 0
                if pos > 0 and line_start(pos) < pos:
                    pos = pos - 1
            elif k == KEY_LEFT:
                if pos > 0:
                    pos = pos - 1
            elif k == KEY_RIGHT:
                if pos < tlen:
                    pos = pos + 1
            elif k == KEY_UP:
                move_up()
            elif k == KEY_DOWN:
                move_down()
            elif k == KEY_DEL:
                delete_range(pos, pos + 1)
            elif k == 8 or k == 127:
                if pos > 0:
                    delete_range(pos - 1, pos)
                    pos = pos - 1
            elif k == 13 or k == 10:
                insert_byte(10)
            elif k == 9:
                insert_byte(32)
                insert_byte(32)
            elif k >= 32 and k < 127:
                insert_byte(k)
        else:                                    # normal mode
            if pend == 100:                      # d...
                pend = 0
                if k == 100:                     # dd
                    yank_line()
                    a = line_start(pos)
                    b = line_end(pos)
                    if b < tlen:
                        b = b + 1
                    delete_range(a, b)
                    pos = a
                    clamp_normal()
                    msg = "Line deleted"
                continue
            if pend == 121:                      # y...
                pend = 0
                if k == 121:                     # yy
                    yank_line()
                continue
            if pend == 103:                      # g...
                pend = 0
                if k == 103:                     # gg
                    pos = 0
                continue
            if k == 104 or k == KEY_LEFT:        # h
                if pos > line_start(pos):
                    pos = pos - 1
            elif k == 108 or k == KEY_RIGHT:     # l
                if pos < line_end(pos) - 1 or pos < line_start(pos):
                    if pos + 1 < line_end(pos):
                        pos = pos + 1
                    elif line_end(pos) == line_start(pos):
                        pass
                    elif pos < line_end(pos) - 1:
                        pos = pos + 1
            elif k == 106 or k == KEY_DOWN:      # j
                move_down()
                clamp_normal()
            elif k == 107 or k == KEY_UP:        # k
                move_up()
                clamp_normal()
            elif k == 105:                       # i
                mode = 1
            elif k == 97:                        # a
                if pos < line_end(pos):
                    pos = pos + 1
                mode = 1
            elif k == 65:                        # A
                pos = line_end(pos)
                mode = 1
            elif k == 73:                        # I
                pos = line_start(pos)
                mode = 1
            elif k == 111:                       # o
                pos = line_end(pos)
                insert_byte(10)
                mode = 1
            elif k == 79:                        # O
                pos = line_start(pos)
                insert_byte(10)
                pos = pos - 1
                mode = 1
            elif k == 120:                       # x
                if pos < line_end(pos):
                    delete_range(pos, pos + 1)
                    clamp_normal()
            elif k == 100:                       # d
                pend = 100
            elif k == 121:                       # y
                pend = 121
            elif k == 103:                       # g
                pend = 103
            elif k == 71:                        # G
                pos = tlen
                clamp_normal()
            elif k == 48 or k == KEY_HOME:       # 0
                pos = line_start(pos)
            elif k == 36 or k == KEY_END:        # $
                pos = line_end(pos)
                clamp_normal()
            elif k == 119:                       # w next word
                while pos < tlen and text[pos] != 32 and text[pos] != 10:
                    pos = pos + 1
                while pos < tlen and (text[pos] == 32 or text[pos] == 10):
                    pos = pos + 1
                clamp_normal()
            elif k == 98:                        # b prev word
                if pos > 0:
                    pos = pos - 1
                while pos > 0 and (text[pos] == 32 or text[pos] == 10):
                    pos = pos - 1
                while pos > 0 and text[pos - 1] != 32 and text[pos - 1] != 10:
                    pos = pos - 1
            elif k == 112:                       # p
                paste_line(1)
            elif k == 80:                        # P
                paste_line(0)
            elif k == 58:                        # :
                if run_command():
                    cls()
                    return
            elif k == 47:                        # /
                n = prompt("/", searchbuf)
                if n > 0:
                    do_search_from(pos + 1)
            elif k == 110:                       # n
                do_search_from(pos + 1)
            elif k == KEY_PGDN:
                n = 0
                while n < 22:
                    move_down()
                    n = n + 1
                clamp_normal()
            elif k == KEY_PGUP:
                n = 0
                while n < 22:
                    move_up()
                    n = n + 1
                clamp_normal()
