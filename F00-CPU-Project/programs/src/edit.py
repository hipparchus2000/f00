# EDIT - nano-like full-screen editor for f00 DOS.
# Ctrl-O save, Ctrl-X exit, Ctrl-W search, Ctrl-K cut line,
# Ctrl-G help.  Usage: EDIT [file]

text = bytearray(4096)
namebuf = bytearray(64)
argbuf = bytearray(64)
searchbuf = bytearray(64)
tlen = 0
pos = 0
top = 0
modified = 0
hasname = 0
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
    # Offset of start of line n (0-based), or tlen.
    i = 0
    while n > 0 and i < tlen:
        if text[i] == 10:
            n = n - 1
        i = i + 1
    return i


def insert_byte(ch):
    global tlen, pos, modified
    if tlen >= 4095:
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
    puts(" EDIT  ")
    if hasname:
        puts(namebuf)
    else:
        puts("[New file]")
    if modified:
        puts(" *")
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
        if end >= tlen:
            off = tlen + 1
        else:
            off = end + 1
        row = row + 1
    attr(0x70)
    cursor(0, 23)
    if msg != "":
        puts(msg)
    else:
        puts(" Line ")
        putn(cline + 1)
        puts(" Col ")
        putn(col + 1)
        puts("  ")
        putn(tlen)
        puts(" bytes")
    cursor(0, 24)
    puts("^O Save  ^X Exit  ^W Search  ^K Cut line  ^G Help")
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
            msg = "Save cancelled"
            return 0
        hasname = 1
    if file_write(namebuf, text, tlen) == 0:
        modified = 0
        msg = "Saved"
        return 1
    msg = "Save FAILED (disk error)"
    return 0


def load_file():
    global tlen, pos, modified, msg
    n = file_read(namebuf, text, 4095)
    if n == 0 - 1:
        tlen = 0
        msg = "New file"
        return
    # Normalise: drop CR, tab -> space.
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


def do_search():
    global pos, msg
    n = prompt("Search: ", searchbuf)
    if n == 0:
        return
    start = pos + 1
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


def help_screen():
    cls()
    puts("EDIT help\n\n")
    puts("  Ctrl-O  save file\n")
    puts("  Ctrl-X  exit (asks if modified)\n")
    puts("  Ctrl-W  search\n")
    puts("  Ctrl-K  cut current line\n")
    puts("  Ctrl-A  start of line    Ctrl-E  end of line\n")
    puts("  Arrows, Home, End, PgUp, PgDn, Delete, Backspace\n\n")
    puts("Usage: EDIT [file]   (A: or R: prefix allowed)\n\n")
    puts("Press any key")
    getkey()


def main():
    global pos, msg, hasname, modified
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
        if k == 24:                      # Ctrl-X exit
            if modified:
                attr(0x70)
                cursor(0, 23)
                putrep(32, 79)
                cursor(0, 23)
                puts("Save modified file? Y/N ")
                attr(7)
                ans = getkey()
                if ans == 121 or ans == 89:
                    if save_file():
                        cls()
                        return
                elif ans == 110 or ans == 78:
                    cls()
                    return
                else:
                    msg = "Exit cancelled"
            else:
                cls()
                return
        elif k == 15:                    # Ctrl-O save
            save_file()
        elif k == 23:                    # Ctrl-W search
            do_search()
        elif k == 11:                    # Ctrl-K cut line
            a = line_start(pos)
            b = line_end(pos)
            if b < tlen:
                b = b + 1
            delete_range(a, b)
            pos = a
            if pos > tlen:
                pos = tlen
            msg = "Line cut"
        elif k == 7:                     # Ctrl-G help
            help_screen()
        elif k == 1:                     # Ctrl-A
            pos = line_start(pos)
        elif k == 5:                     # Ctrl-E
            pos = line_end(pos)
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
        elif k == KEY_HOME:
            pos = line_start(pos)
        elif k == KEY_END:
            pos = line_end(pos)
        elif k == KEY_PGUP:
            n = 0
            while n < 22:
                move_up()
                n = n + 1
        elif k == KEY_PGDN:
            n = 0
            while n < 22:
                move_down()
                n = n + 1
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
            insert_byte(32)
            insert_byte(32)
        elif k >= 32 and k < 127:
            insert_byte(k)
