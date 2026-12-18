# CALC - SuperCalc-style spreadsheet for f00 DOS.
# 6 columns (A-F) x 16 rows, integer formulas with + - * /,
# parentheses, cell refs and SUM/AVG/MIN/MAX over ranges.
# Arrows move, Enter edits cell, Del clears, Ctrl-S save,
# Ctrl-L load, Ctrl-Q quit.  Usage: CALC [file]

COLS = 6
ROWS = 16
cells = bytearray(1536)
values = [0] * 96
types = [0] * 96
# 32-byte buffers: DOS filenames are short, and CALC sits at the
# 4096-word data limit, so buffer size is bytecode room.
namebuf = bytearray(32)
argbuf = bytearray(32)
editbuf = bytearray(32)
filebuf = bytearray(1536)
cur = 0
hasname = 0
modified = 0
msg = ""
parse_at = 0
parse_src = 0


def cell_off(idx):
    return idx * 16


def cell_len(idx):
    off = cell_off(idx)
    n = 0
    while cells[off + n] != 0:
        n = n + 1
    return n


def is_digit(ch):
    return ch >= 48 and ch <= 57


def parse_number(buf, at):
    # Returns value; parse_at advanced past digits.
    global parse_at
    sign = 1
    if buf[at] == 45:
        sign = 0 - 1
        at = at + 1
    v = 0
    while is_digit(buf[at]):
        v = v * 10 + buf[at] - 48
        at = at + 1
    parse_at = at
    return v * sign


def skip_spaces():
    global parse_at
    while parse_src[parse_at] == 32:
        parse_at = parse_at + 1


def eval_expr():
    global parse_at
    v = eval_term()
    while True:
        skip_spaces()
        ch = parse_src[parse_at]
        if ch == 43:
            parse_at = parse_at + 1
            v = v + eval_term()
        elif ch == 45:
            parse_at = parse_at + 1
            v = v - eval_term()
        else:
            return v


def eval_term():
    global parse_at
    v = eval_factor()
    while True:
        skip_spaces()
        ch = parse_src[parse_at]
        if ch == 42:
            parse_at = parse_at + 1
            v = v * eval_factor()
        elif ch == 47:
            parse_at = parse_at + 1
            d = eval_factor()
            if d == 0:
                v = 0
            else:
                v = v // d
        else:
            return v


def cell_ref_value(col, row):
    if col < 0 or col >= COLS or row < 0 or row >= ROWS:
        return 0
    return values[row * COLS + col]


def eval_factor():
    global parse_at
    skip_spaces()
    ch = parse_src[parse_at]
    if ch == 40:                         # (
        parse_at = parse_at + 1
        v = eval_expr()
        skip_spaces()
        if parse_src[parse_at] == 41:
            parse_at = parse_at + 1
        return v
    if ch == 45:
        parse_at = parse_at + 1
        return 0 - eval_factor()
    if is_digit(ch):
        return parse_number(parse_src, parse_at)
    if ch >= 65 and ch <= 90:
        # Function or cell reference.
        start = parse_at
        while parse_src[parse_at] >= 65 and parse_src[parse_at] <= 90:
            parse_at = parse_at + 1
        name_len = parse_at - start
        if parse_src[parse_at] == 40:
            return eval_function(start, name_len)
        col = parse_src[start] - 65
        row = parse_number(parse_src, parse_at) - 1
        return cell_ref_value(col, row)
    if ch != 0:
        parse_at = parse_at + 1
    return 0


def eval_function(start, name_len):
    global parse_at
    # parse_at at '(' ; range like A1:B3
    parse_at = parse_at + 1
    skip_spaces()
    col1 = parse_src[parse_at] - 65
    parse_at = parse_at + 1
    row1 = parse_number(parse_src, parse_at) - 1
    skip_spaces()
    if parse_src[parse_at] == 58:
        parse_at = parse_at + 1
    skip_spaces()
    col2 = parse_src[parse_at] - 65
    parse_at = parse_at + 1
    row2 = parse_number(parse_src, parse_at) - 1
    skip_spaces()
    if parse_src[parse_at] == 41:
        parse_at = parse_at + 1
    total = 0
    count = 0
    best = 0
    r = row1
    while r <= row2:
        c = col1
        while c <= col2:
            v = cell_ref_value(c, r)
            total = total + v
            if count == 0 or v < best:
                if parse_src[start] == 77 and parse_src[start + 1] == 73:
                    best = v             # MIN
            if count == 0 or v > best:
                if parse_src[start] == 77 and parse_src[start + 1] == 65:
                    best = v             # MAX
            count = count + 1
            c = c + 1
        r = r + 1
    if parse_src[start] == 83:           # SUM
        return total
    if parse_src[start] == 65:           # AVG
        if count == 0:
            return 0
        return total // count
    return best                          # MIN / MAX


def recalc():
    global parse_src, parse_at
    passes = 0
    while passes < 4:
        idx = 0
        while idx < 96:
            if types[idx] == 2:
                parse_src = cells
                parse_at = cell_off(idx) + 1   # skip '='
                values[idx] = eval_expr()
            idx = idx + 1
        passes = passes + 1


def set_cell(idx, buf):
    global modified
    off = cell_off(idx)
    i = 0
    while buf[i] != 0 and i < 15:
        ch = buf[i]
        # Formulas are case-insensitive (SuperCalc-style): a1 is A1,
        # sum(...) is SUM(...).  Normalise to uppercase on entry.
        # Text cells keep their case.
        if buf[0] == 61 and ch >= 97 and ch <= 122:
            ch = ch - 32
        cells[off + i] = ch
        i = i + 1
    cells[off + i] = 0
    if i == 0:
        types[idx] = 0
        values[idx] = 0
    elif buf[0] == 61:
        types[idx] = 2
    elif is_digit(buf[0]) or (buf[0] == 45 and is_digit(buf[1])):
        types[idx] = 1
        values[idx] = parse_number(buf, 0)
    else:
        types[idx] = 3
        values[idx] = 0
    modified = 1
    recalc()


def digits_of(v):
    if v == 0:
        return 1
    n = 0
    if v < 0:
        n = 1
        v = 0 - v
    while v > 0:
        n = n + 1
        v = v // 10
    return n


def draw():
    cls()
    attr(0x70)
    cursor(0, 0)
    puts(" CALC  ")
    if hasname:
        puts(namebuf)
    if modified:
        puts(" *")
    attr(7)
    cursor(4, 1)
    c = 0
    while c < COLS:
        putrep(32, 5)
        putc(65 + c)
        putrep(32, 6)
        c = c + 1
    r = 0
    while r < ROWS:
        cursor(0, r + 2)
        attr(0x70)
        if r + 1 < 10:
            putc(32)
        putn(r + 1)
        putc(32)
        attr(7)
        c = 0
        while c < COLS:
            idx = r * COLS + c
            if idx == cur:
                attr(0x70)
            if types[idx] == 3:
                n = cell_len(idx)
                if n > 11:
                    n = 11
                putsn(cells, cell_off(idx), n)
                putrep(32, 12 - n)
            elif types[idx] == 0:
                putrep(32, 12)
            else:
                d = digits_of(values[idx])
                if d > 11:
                    d = 11
                putrep(32, 11 - d)
                putn(values[idx])
                putc(32)
            attr(7)
            c = c + 1
        r = r + 1
    attr(0x70)
    cursor(0, 19)
    putc(65 + cur % COLS)
    putn(cur // COLS + 1)
    puts(": ")
    if types[cur] != 0:
        putsn(cells, cell_off(cur), cell_len(cur))
    cursor(0, 20)
    if msg != "":
        puts(msg)
    cursor(0, 21)
    puts("Enter edit  Del clear  ^S save  ^L load  ^Q quit")
    cursor(0, 22)
    puts("Formula: =A1+B2*3  =SUM(A1:A5)  =AVG(B1:B9)")
    attr(7)
    cursor(4 + (cur % COLS) * 12, cur // COLS + 2)


def prompt(label, buf):
    attr(0x70)
    cursor(0, 20)
    putrep(32, 79)
    cursor(0, 20)
    puts(label)
    attr(7)
    return readline(buf, 31)


def save_file():
    global modified, hasname, msg
    if not hasname:
        if prompt("File name: ", namebuf) == 0:
            msg = "Save cancelled"
            return 0
        hasname = 1
    n = 0
    idx = 0
    while idx < 96:
        if types[idx] != 0:
            filebuf[n] = 65 + idx % COLS
            n = n + 1
            row = idx // COLS + 1
            if row >= 10:
                filebuf[n] = 48 + row // 10
                n = n + 1
            filebuf[n] = 48 + row % 10
            n = n + 1
            filebuf[n] = 32
            n = n + 1
            off = cell_off(idx)
            i = 0
            while cells[off + i] != 0:
                filebuf[n] = cells[off + i]
                n = n + 1
                i = i + 1
            filebuf[n] = 10
            n = n + 1
        idx = idx + 1
    if file_write(namebuf, filebuf, n) == 0:
        modified = 0
        msg = "Saved"
        return 1
    msg = "Save FAILED"
    return 0


def load_file():
    global modified, msg
    n = file_read(namebuf, filebuf, 1535)
    if n == 0 - 1:
        msg = "New sheet"
        return
    idx = 0
    while idx < 96:
        types[idx] = 0
        values[idx] = 0
        cells[cell_off(idx)] = 0
        idx = idx + 1
    at = 0
    while at < n:
        if (filebuf[at] >= 65 and filebuf[at] <= 90) or (filebuf[at] >= 97 and filebuf[at] <= 122):
            col = filebuf[at] - 65
            if col >= 32:
                col = col - 32
            at = at + 1
            row = parse_number(filebuf, at) - 1
            at = parse_at
            while filebuf[at] == 32:
                at = at + 1
            i = 0
            while at < n and filebuf[at] != 10 and i < 31:
                editbuf[i] = filebuf[at]
                at = at + 1
                i = i + 1
            editbuf[i] = 0
            if col < COLS and row >= 0 and row < ROWS:
                set_cell(row * COLS + col, editbuf)
        while at < n and filebuf[at] != 10:
            at = at + 1
        at = at + 1
    modified = 0
    msg = "Loaded"
    recalc()


def main():
    global cur, msg, hasname, modified
    getargs(argbuf, 31)
    i = 0
    while argbuf[i] == 32:
        i = i + 1
    j = 0
    while argbuf[i] != 0 and argbuf[i] != 32 and j < 31:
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
        if k == 17:                      # Ctrl-Q
            cls()
            return
        elif k == 19:                    # Ctrl-S
            save_file()
        elif k == 12:                    # Ctrl-L
            if prompt("Load file: ", namebuf) > 0:
                hasname = 1
                load_file()
        elif k == KEY_LEFT:
            if cur % COLS > 0:
                cur = cur - 1
        elif k == KEY_RIGHT:
            if cur % COLS < COLS - 1:
                cur = cur + 1
        elif k == KEY_UP:
            if cur >= COLS:
                cur = cur - COLS
        elif k == KEY_DOWN:
            if cur < 96 - COLS:
                cur = cur + COLS
        elif k == KEY_DEL:
            editbuf[0] = 0
            set_cell(cur, editbuf)
        elif k == 13 or k == 10:
            attr(0x70)
            cursor(0, 20)
            putrep(32, 79)
            cursor(0, 20)
            putc(65 + cur % COLS)
            putn(cur // COLS + 1)
            puts(": ")
            attr(7)
            if readline(editbuf, 15) > 0:
                set_cell(cur, editbuf)
            if cur < 96 - COLS:
                cur = cur + COLS
