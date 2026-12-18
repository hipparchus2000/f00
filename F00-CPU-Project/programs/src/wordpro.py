# WORDPRO - WordPro-lite word processor for f00 DOS.
# Word wrap with margins, Ctrl-B bold, Ctrl-U underline,
# Ctrl-O save, Ctrl-X exit, Ctrl-P print to file.
# Usage: WORDPRO [file]

text = bytearray(2048)
printbuf = bytearray(2048)
namebuf = bytearray(64)
argbuf = bytearray(32)
printname = bytearray(32)
tlen = 0
pos = 0
top = 0
modified = 0
hasname = 0
msg = ""
cur_row = 0
cur_col = 5
cur_bold = 0
cur_under = 0
LM = 5
RM = 75


def insert_byte(ch):
    global tlen, pos, modified
    if tlen >= 2047:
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


def wrap_pass(drawing):
    # Simulate word wrap; optionally draw rows top..top+20.
    # Records cursor display position and style at cursor.
    global cur_row, cur_col, cur_bold, cur_under
    row = 0
    col = LM
    bold = 0
    under = 0
    i = 0
    while i < tlen:
        if i == pos:
            cur_row = row
            cur_col = col
            cur_bold = bold
            cur_under = under
        ch = text[i]
        if ch == 1:
            bold = 1 - bold
            i = i + 1
        elif ch == 2:
            under = 1 - under
            i = i + 1
        elif ch == 10:
            row = row + 1
            col = LM
            i = i + 1
        elif ch == 32:
            if col >= RM:
                row = row + 1
                col = LM
            else:
                col = col + 1
            i = i + 1
        else:
            # Measure word.
            w = 0
            j = i
            while j < tlen and text[j] != 32 and text[j] != 10:
                if text[j] != 1 and text[j] != 2:
                    w = w + 1
                j = j + 1
            if col + w > RM and col > LM:
                row = row + 1
                col = LM
                if i == pos:
                    cur_row = row
                    cur_col = col
            while i < j:
                if i == pos:
                    cur_row = row
                    cur_col = col
                    cur_bold = bold
                    cur_under = under
                ch = text[i]
                if ch == 1:
                    bold = 1 - bold
                elif ch == 2:
                    under = 1 - under
                else:
                    if drawing and row >= top and row < top + 21:
                        if bold and under:
                            attr(0x0D)
                        elif bold:
                            attr(0x0F)
                        elif under:
                            attr(0x09)
                        else:
                            attr(7)
                        cursor(col, row - top + 1)
                        putc(ch)
                    col = col + 1
                    if col > RM:
                        row = row + 1
                        col = LM
                i = i + 1
    if pos >= tlen:
        cur_row = row
        cur_col = col
        cur_bold = bold
        cur_under = under


def draw():
    global top
    wrap_pass(0)
    if cur_row < top:
        top = cur_row
    if cur_row >= top + 21:
        top = cur_row - 20
    cls()
    attr(0x70)
    cursor(0, 0)
    puts(" WORDPRO  ")
    if hasname:
        puts(namebuf)
    else:
        puts("[New document]")
    if modified:
        puts(" *")
    attr(7)
    wrap_pass(1)
    attr(0x70)
    cursor(0, 23)
    if msg != "":
        puts(msg)
    else:
        puts(" Margins 5-75  ")
        putn(tlen)
        puts(" bytes")
        if cur_bold:
            puts("  BOLD")
        if cur_under:
            puts("  UNDERLINE")
    cursor(0, 24)
    puts("^B Bold  ^U Underline  ^O Save  ^P Print to file  ^X Exit")
    attr(7)
    cursor(cur_col, cur_row - top + 1)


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
        if prompt("File name: ", namebuf) == 0:
            msg = "Save cancelled"
            return 0
        hasname = 1
    if file_write(namebuf, text, tlen) == 0:
        modified = 0
        msg = "Saved"
        return 1
    msg = "Save FAILED"
    return 0


def load_file():
    global tlen, pos, modified, msg
    n = file_read(namebuf, text, 2047)
    if n == 0 - 1:
        tlen = 0
        msg = "New document"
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
        elif ch >= 32 or ch == 10 or ch == 1 or ch == 2:
            text[w] = ch
            w = w + 1
        i = i + 1
    tlen = w
    pos = 0
    modified = 0
    msg = "Loaded"


def print_to_file():
    global msg
    if prompt("Print to file: ", printname) == 0:
        msg = "Print cancelled"
        return
    # Wrap to margins, strip style markers.
    out = 0
    col = LM
    i = 0
    while i < tlen and out < 2046:
        ch = text[i]
        if ch == 1 or ch == 2:
            i = i + 1
        elif ch == 10:
            printbuf[out] = 10
            out = out + 1
            col = LM
            i = i + 1
        elif ch == 32:
            if col >= RM:
                printbuf[out] = 10
                out = out + 1
                col = LM
            else:
                if col == LM:
                    k = 0
                    while k < LM:
                        printbuf[out] = 32
                        out = out + 1
                        k = k + 1
                    col = LM + 1
                else:
                    printbuf[out] = 32
                    out = out + 1
                    col = col + 1
            i = i + 1
        else:
            w = 0
            j = i
            while j < tlen and text[j] != 32 and text[j] != 10:
                if text[j] != 1 and text[j] != 2:
                    w = w + 1
                j = j + 1
            if col + w > RM and col > LM:
                printbuf[out] = 10
                out = out + 1
                col = LM
            if col == LM:
                k = 0
                while k < LM:
                    printbuf[out] = 32
                    out = out + 1
                    k = k + 1
            while i < j and out < 2046:
                if text[i] != 1 and text[i] != 2:
                    printbuf[out] = text[i]
                    out = out + 1
                    col = col + 1
                i = i + 1
    printbuf[out] = 10
    out = out + 1
    if file_write(printname, printbuf, out) == 0:
        msg = "Printed to file"
    else:
        msg = "Print FAILED"


def main():
    global pos, msg, hasname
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
        if k == 24:                      # Ctrl-X
            if modified:
                attr(0x70)
                cursor(0, 23)
                putrep(32, 79)
                cursor(0, 23)
                puts("Save modified document? Y/N ")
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
        elif k == 15:                    # Ctrl-O
            save_file()
        elif k == 2:                     # Ctrl-B
            insert_byte(1)
        elif k == 21:                    # Ctrl-U
            insert_byte(2)
        elif k == 16:                    # Ctrl-P
            print_to_file()
        elif k == KEY_LEFT:
            if pos > 0:
                pos = pos - 1
        elif k == KEY_RIGHT:
            if pos < tlen:
                pos = pos + 1
        elif k == KEY_HOME:
            pos = 0
        elif k == KEY_END:
            pos = tlen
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
