# BASIC - simple BASIC interpreter for f00 DOS.
# Line numbers, PRINT, LET, INPUT, IF/THEN, GOTO, GOSUB/RETURN,
# FOR/NEXT, END, REM, POKE, arrays A(n), ABS/RND/PEEK.
# Direct: RUN LIST NEW LOAD SAVE BYE HELP.  Usage: BASIC [file]

prog = bytearray(1920)
linebuf = bytearray(96)
namebuf = bytearray(32)
vars_ = [0] * 26
arr = [0] * 130
stack_type = [0] * 16
stack_pc = [0] * 16
stack_var = [0] * 16
stack_lim = [0] * 16
stack_step = [0] * 16
plen = 0
pc = 0
src = 0
sp = 0
running = 0
err = 0
jumped = 0


def is_digit(ch):
    return ch >= 48 and ch <= 57


def is_alpha(ch):
    return ch >= 65 and ch <= 90


def skip_spaces():
    global pc
    while src[pc] == 32:
        pc = pc + 1


def match(word):
    # If src at pc matches word (and next char not alpha), eat it.
    global pc
    skip_spaces()
    i = 0
    while word[i] != 0:
        if src[pc + i] != word[i]:
            return 0
        i = i + 1
    if is_alpha(src[pc + i]):
        return 0
    pc = pc + i
    return 1


def parse_int():
    global pc
    skip_spaces()
    sign = 1
    if src[pc] == 45:
        sign = 0 - 1
        pc = pc + 1
    v = 0
    while is_digit(src[pc]):
        v = v * 10 + src[pc] - 48
        pc = pc + 1
    return v * sign


def expr():
    # Without global pc, pc was a fresh local (0) in the VM
    # and + / - were never seen: PRINT 5+1 printed 5.
    global pc
    v = term()
    while True:
        skip_spaces()
        if src[pc] == 43:
            pc = pc + 1
            v = v + term()
        elif src[pc] == 45:
            pc = pc + 1
            v = v - term()
        elif match("OR"):
            v = (v != 0) or (term() != 0)
        else:
            return v


def term():
    global pc
    v = factor()
    while True:
        skip_spaces()
        if src[pc] == 42:
            pc = pc + 1
            v = v * factor()
        elif src[pc] == 47:
            pc = pc + 1
            d = factor()
            if d == 0:
                v = 0
            else:
                v = v // d
        elif match("MOD"):
            d = factor()
            if d == 0:
                v = 0
            else:
                v = v % d
        elif match("AND"):
            v = (v != 0) and (factor() != 0)
        else:
            return v


def factor():
    global pc, err
    skip_spaces()
    ch = src[pc]
    if ch == 40:
        pc = pc + 1
        v = comparison()
        skip_spaces()
        if src[pc] == 41:
            pc = pc + 1
        return v
    if ch == 45:
        pc = pc + 1
        return 0 - factor()
    if is_digit(ch):
        return parse_int()
    if match("ABS"):
        return abs_val(factor())
    if match("RND"):
        return rand(factor())
    if match("PEEK"):
        return peek(factor())
    if match("NOT"):
        return factor() == 0
    if is_alpha(ch):
        var = ch - 65
        pc = pc + 1
        skip_spaces()
        if src[pc] == 40:
            pc = pc + 1
            idx = comparison()
            skip_spaces()
            if src[pc] == 41:
                pc = pc + 1
            if idx < 0:
                idx = 0
            if idx > 4:
                idx = 4
            return arr[var * 5 + idx]
        return vars_[var]
    err = 1
    return 0


def abs_val(v):
    if v < 0:
        return 0 - v
    return v


def comparison():
    global pc
    v = expr()
    skip_spaces()
    if src[pc] == 61:
        pc = pc + 1
        return v == expr()
    if src[pc] == 60:
        pc = pc + 1
        if src[pc] == 62:
            pc = pc + 1
            return v != expr()
        if src[pc] == 61:
            pc = pc + 1
            return v <= expr()
        return v < expr()
    if src[pc] == 62:
        pc = pc + 1
        if src[pc] == 61:
            pc = pc + 1
            return v >= expr()
        return v > expr()
    return v


def find_line(num):
    # Offset of line num in prog, or -1.
    at = 0
    while at < plen:
        start = at
        n = 0
        while is_digit(prog[at]):
            n = n * 10 + prog[at] - 48
            at = at + 1
        if n == num:
            return start
        while at < plen and prog[at] != 10:
            at = at + 1
        at = at + 1
    return 0 - 1


def goto_line(num):
    global pc, err, running, jumped
    at = find_line(num)
    if at < 0:
        puts("?NO LINE ")
        putn(num)
        putc(10)
        err = 1
        running = 0
        return
    pc = at
    while is_digit(src[pc]):
        pc = pc + 1
    jumped = 1


def skip_to_eol():
    global pc
    while src[pc] != 0 and src[pc] != 10:
        pc = pc + 1


def statement():
    global pc, sp, running, err, jumped
    skip_spaces()
    if src[pc] == 0 or src[pc] == 10 or src[pc] == 58:
        return
    if match("REM"):
        skip_to_eol()
        return
    if match("PRINT"):
        do_print()
        return
    if match("INPUT"):
        do_input()
        return
    if match("IF"):
        cond = comparison()
        if match("THEN"):
            skip_spaces()
            if cond:
                if is_digit(src[pc]):
                    goto_line(parse_int())
                else:
                    statement()
            else:
                skip_to_eol()
        return
    if match("GOTO"):
        goto_line(parse_int())
        return
    if match("GOSUB"):
        num = parse_int()
        if sp < 16:
            stack_type[sp] = 1
            stack_pc[sp] = pc
            sp = sp + 1
        goto_line(num)
        return
    if match("RETURN"):
        while sp > 0 and stack_type[sp - 1] != 1:
            sp = sp - 1
        if sp > 0:
            sp = sp - 1
            pc = stack_pc[sp]
            jumped = 1
        else:
            err = 1
            running = 0
        return
    if match("FOR"):
        skip_spaces()
        var = src[pc] - 65
        pc = pc + 1
        skip_spaces()
        if src[pc] == 61:
            pc = pc + 1
        vars_[var] = comparison()
        if match("TO"):
            limit = comparison()
            step = 1
            if match("STEP"):
                step = comparison()
            if sp < 16:
                stack_type[sp] = 2
                stack_pc[sp] = pc
                stack_var[sp] = var
                stack_lim[sp] = limit
                stack_step[sp] = step
                sp = sp + 1
        return
    if match("NEXT"):
        skip_spaces()
        if is_alpha(src[pc]):
            pc = pc + 1
        while sp > 0 and stack_type[sp - 1] != 2:
            sp = sp - 1
        if sp > 0:
            frame = sp - 1
            var = stack_var[frame]
            vars_[var] = vars_[var] + stack_step[frame]
            if (stack_step[frame] > 0 and vars_[var] <= stack_lim[frame]) or (stack_step[frame] < 0 and vars_[var] >= stack_lim[frame]):
                pc = stack_pc[frame]
                jumped = 1
            else:
                sp = frame
        return
    if match("END") or match("STOP"):
        running = 0
        skip_to_eol()
        return
    if match("POKE"):
        addr = comparison()
        skip_spaces()
        if src[pc] == 44:
            pc = pc + 1
        poke(addr, comparison())
        return
    if match("LET"):
        do_assign()
        return
    if is_alpha(src[pc]):
        do_assign()
        return
    err = 1
    skip_to_eol()


def do_assign():
    global pc
    skip_spaces()
    var = src[pc] - 65
    pc = pc + 1
    skip_spaces()
    idx = 0 - 1
    if src[pc] == 40:
        pc = pc + 1
        idx = comparison()
        skip_spaces()
        if src[pc] == 41:
            pc = pc + 1
    skip_spaces()
    if src[pc] == 61:
        pc = pc + 1
    v = comparison()
    if idx >= 0:
        if idx > 4:
            idx = 4
        arr[var * 5 + idx] = v
    else:
        vars_[var] = v


def do_print():
    global pc
    newline = 1
    while True:
        skip_spaces()
        ch = src[pc]
        if ch == 0 or ch == 10 or ch == 58:
            break
        if ch == 34:
            pc = pc + 1
            while src[pc] != 34 and src[pc] != 0 and src[pc] != 10:
                putc(src[pc])
                pc = pc + 1
            if src[pc] == 34:
                pc = pc + 1
        else:
            putn(comparison())
        skip_spaces()
        if src[pc] == 59:
            pc = pc + 1
            newline = 0
            skip_spaces()
            if src[pc] == 0 or src[pc] == 10 or src[pc] == 58:
                break
            newline = 1
        elif src[pc] == 44:
            pc = pc + 1
            puts("   ")
            newline = 0
        else:
            break
    if newline:
        putc(10)


def do_input():
    global pc, src
    skip_spaces()
    if src[pc] == 34:
        pc = pc + 1
        while src[pc] != 34 and src[pc] != 0:
            putc(src[pc])
            pc = pc + 1
        if src[pc] == 34:
            pc = pc + 1
        skip_spaces()
        if src[pc] == 59:
            pc = pc + 1
    skip_spaces()
    var = src[pc] - 65
    pc = pc + 1
    puts("? ")
    readline(linebuf, 60)
    save_src = src
    save_pc = pc
    src = linebuf
    pc = 0
    vars_[var] = parse_int()
    src = save_src
    pc = save_pc


def run_program():
    global pc, src, sp, running, err, jumped
    src = prog
    pc = 0
    sp = 0
    err = 0
    running = 1
    while running and pc < plen:
        while is_digit(src[pc]):
            pc = pc + 1
        while running and src[pc] != 10 and src[pc] != 0:
            jumped = 0
            statement()
            if jumped:
                # GOTO/GOSUB/RETURN/NEXT moved pc to the target;
                # execute there instead of treating the target
                # line as leftover syntax on the current line
                # (which skipped it: 10 PRINT "hello" /
                # 20 GOTO 10 printed once, then spun).
                continue
            skip_spaces()
            if src[pc] == 58:
                pc = pc + 1
            elif src[pc] != 10 and src[pc] != 0:
                if err:
                    puts("?SYNTAX ERROR\n")
                    running = 0
                skip_to_eol()
        pc = pc + 1
    running = 0


def store_line():
    # linebuf holds "NNN text"; insert/replace/delete in prog.
    global plen
    at = 0
    num = 0
    while is_digit(linebuf[at]):
        num = num * 10 + linebuf[at] - 48
        at = at + 1
    while linebuf[at] == 32:
        at = at + 1
    text_len = strlenb(linebuf)
    # Find existing line and insertion point.
    pos = 0
    insert_at = plen
    while pos < plen:
        start = pos
        n = 0
        while is_digit(prog[pos]):
            n = n * 10 + prog[pos] - 48
            pos = pos + 1
        while pos < plen and prog[pos] != 10:
            pos = pos + 1
        pos = pos + 1
        if n == num:
            memcpyb(prog, start, prog, pos, plen - pos)
            plen = plen - (pos - start)
            insert_at = start
            break
        if n > num:
            insert_at = start
            break
    if linebuf[at] == 0:
        return                           # delete only
    need = text_len + 1
    if plen + need >= 1919:
        puts("?PROGRAM TOO BIG\n")
        return
    memcpyb(prog, insert_at + need, prog, insert_at, plen - insert_at)
    memcpyb(prog, insert_at, linebuf, 0, text_len)
    prog[insert_at + text_len] = 10
    plen = plen + need


def direct():
    global pc, src, plen, err, running
    src = linebuf
    pc = 0
    err = 0
    if match("RUN"):
        run_program()
    elif match("LIST"):
        putsn(prog, 0, plen)
    elif match("NEW"):
        plen = 0
    elif match("BYE") or match("EXIT"):
        return 1
    elif match("HELP"):
        puts("RUN LIST NEW LOAD SAVE BYE\n")
        puts("10 PRINT \"HI\" : FOR I=1 TO 5 : PRINT I : NEXT I\n")
    elif match("SAVE"):
        skip_spaces()
        if src[pc] == 34:
            pc = pc + 1
        i = 0
        while src[pc] != 34 and src[pc] != 0 and i < 60:
            namebuf[i] = src[pc]
            pc = pc + 1
            i = i + 1
        namebuf[i] = 0
        if file_write(namebuf, prog, plen) == 0:
            puts("SAVED\n")
        else:
            puts("?SAVE FAILED\n")
    elif match("LOAD"):
        skip_spaces()
        if src[pc] == 34:
            pc = pc + 1
        i = 0
        while src[pc] != 34 and src[pc] != 0 and i < 60:
            namebuf[i] = src[pc]
            pc = pc + 1
            i = i + 1
        namebuf[i] = 0
        n = file_read(namebuf, prog, 1919)
        if n == 0 - 1:
            puts("?NO FILE\n")
        else:
            plen = n
            puts("LOADED\n")
    else:
        running = 1
        statement()
        if err:
            puts("?SYNTAX ERROR\n")
    return 0


def main():
    global src
    src = linebuf
    puts("F00 BASIC\nREADY\n")
    while True:
        readline(linebuf, 90)
        # Uppercase outside strings (simple: whole line).
        i = 0
        in_str = 0
        while linebuf[i] != 0:
            if linebuf[i] == 34:
                in_str = 1 - in_str
            elif not in_str and linebuf[i] >= 97 and linebuf[i] <= 122:
                linebuf[i] = linebuf[i] - 32
            i = i + 1
        if is_digit(linebuf[0]):
            store_line()
        elif linebuf[0] != 0:
            if direct():
                return
            puts("READY\n")
