# FORTH - small Forth system for f00 DOS.
# Stack words, arithmetic, IF/ELSE/THEN, BEGIN/UNTIL,
# DO/LOOP, : definitions ;, VARIABLE, CONSTANT, ." text",
# @ ! C@ C!, KEY EMIT PAGE WORDS BYE.

dictbuf = bytearray(1536)
linebuf = bytearray(128)
tok = bytearray(32)
stack = [0] * 64
rstack = [0] * 32
vars_ = [0] * 32
varnames = bytearray(512)
sp = 0
rsp = 0
dictlen = 0
varcount = 0
src = 0
srclen = 0
pc = 0
quit_flag = 0
ctrl_pc = [0] * 16
ctrl_type = [0] * 16
ctrl_sp = 0


def push(v):
    global sp
    if sp < 64:
        stack[sp] = v
        sp = sp + 1


def pop():
    global sp
    if sp > 0:
        sp = sp - 1
        return stack[sp]
    puts("stack underflow ")
    return 0


def is_digit(ch):
    return ch >= 48 and ch <= 57


def skip_spaces():
    global pc
    while pc < srclen and (src[pc] == 32 or src[pc] == 10 or src[pc] == 9):
        pc = pc + 1


def next_token():
    # Fills tok, returns length (0 at end).
    global pc
    skip_spaces()
    n = 0
    while pc < srclen and src[pc] != 32 and src[pc] != 10 and src[pc] != 9:
        if n < 30:
            tok[n] = src[pc]
            n = n + 1
        pc = pc + 1
    tok[n] = 0
    return n


def tok_eq(word):
    i = 0
    while word[i] != 0:
        if tok[i] != word[i]:
            return 0
        i = i + 1
    return tok[i] == 0


def tok_number():
    # (value, ok) packed: ok in global via return of tuple not
    # supported, so caller checks first char separately.
    i = 0
    sign = 1
    if tok[0] == 45:
        sign = 0 - 1
        i = 1
    v = 0
    while is_digit(tok[i]):
        v = v * 10 + tok[i] - 48
        i = i + 1
    return v * sign


def is_number():
    i = 0
    if tok[0] == 45:
        i = 1
    if not is_digit(tok[i]):
        return 0
    while tok[i] != 0:
        if not is_digit(tok[i]):
            return 0
        i = i + 1
    return 1


def find_definition():
    # Returns body offset in dictbuf or -1.  Definitions stored
    # as "NAME body ; " sequences.
    at = 0
    while at < dictlen:
        start = at
        while at < dictlen and dictbuf[at] != 32:
            at = at + 1
        name_len = at - start
        i = 0
        same = 1
        while i < name_len:
            if dictbuf[start + i] != tok[i]:
                same = 0
            i = i + 1
        if same and tok[name_len] == 0:
            return at + 1
        # Skip to after ';'
        while at < dictlen and dictbuf[at] != 59:
            at = at + 1
        at = at + 2
    return 0 - 1


def find_variable():
    at = 0
    idx = 0
    while idx < varcount:
        start = at
        while varnames[at] != 32:
            at = at + 1
        name_len = at - start
        i = 0
        same = 1
        while i < name_len:
            if varnames[start + i] != tok[i]:
                same = 0
            i = i + 1
        if same and tok[name_len] == 0:
            return idx
        at = at + 1
        idx = idx + 1
    return 0 - 1


def skip_to(words):
    # Skip tokens until one of ELSE/THEN (words=1) at depth 0;
    # leaves pc after that token, returns which (1 ELSE, 2 THEN).
    depth = 0
    while True:
        n = next_token()
        if n == 0:
            return 2
        if tok_eq("IF"):
            depth = depth + 1
        elif tok_eq("THEN"):
            if depth == 0:
                return 2
            depth = depth - 1
        elif tok_eq("ELSE"):
            if depth == 0:
                return 1


def interpret(buf, base, length):
    global src, srclen, pc, rsp, quit_flag, ctrl_sp
    save_src = src
    save_len = srclen
    save_pc = pc
    save_ctrl = ctrl_sp
    src = buf
    srclen = base + length
    pc = base
    while not quit_flag:
        n = next_token()
        if n == 0:
            break
        if tok_eq(";"):
            break
        execute_word()
    src = save_src
    srclen = save_len
    pc = save_pc
    ctrl_sp = save_ctrl


def execute_word():
    global pc, rsp, quit_flag, ctrl_sp, dictlen, varcount
    if is_number():
        push(tok_number())
        return
    if tok_eq("+"):
        b = pop()
        push(pop() + b)
    elif tok_eq("-"):
        b = pop()
        push(pop() - b)
    elif tok_eq("*"):
        b = pop()
        push(pop() * b)
    elif tok_eq("/"):
        b = pop()
        a = pop()
        if b == 0:
            push(0)
        else:
            push(a // b)
    elif tok_eq("MOD"):
        b = pop()
        a = pop()
        if b == 0:
            push(0)
        else:
            push(a % b)
    elif tok_eq("="):
        b = pop()
        push(pop() == b)
    elif tok_eq("<"):
        b = pop()
        push(pop() < b)
    elif tok_eq(">"):
        b = pop()
        push(pop() > b)
    elif tok_eq("<="):
        b = pop()
        push(pop() <= b)
    elif tok_eq(">="):
        b = pop()
        push(pop() >= b)
    elif tok_eq("AND"):
        b = pop()
        push(pop() and b)
    elif tok_eq("OR"):
        b = pop()
        push(pop() or b)
    elif tok_eq("XOR"):
        b = pop()
        push(pop() ^ b)
    elif tok_eq("NOT") or tok_eq("0="):
        push(pop() == 0)
    elif tok_eq("DUP"):
        v = pop()
        push(v)
        push(v)
    elif tok_eq("DROP"):
        pop()
    elif tok_eq("SWAP"):
        b = pop()
        a = pop()
        push(b)
        push(a)
    elif tok_eq("OVER"):
        push(stack[sp - 2])
    elif tok_eq("ROT"):
        c = pop()
        b = pop()
        a = pop()
        push(b)
        push(c)
        push(a)
    elif tok_eq("."):
        putn(pop())
        putc(32)
    elif tok_eq(".S"):
        i = 0
        while i < sp:
            putn(stack[i])
            putc(32)
            i = i + 1
    elif tok_eq("CR"):
        putc(10)
    elif tok_eq("EMIT"):
        putc(pop())
    elif tok_eq("SPACE"):
        putc(32)
    elif tok_eq("KEY"):
        push(getkey())
    elif tok_eq("PAGE"):
        cls()
    elif tok_eq("@"):
        push(peek(pop()))
    elif tok_eq("!"):
        addr = pop()
        poke(addr, pop())
    elif tok_eq("C@"):
        addr = pop()
        push(peek(addr) & 255)
    elif tok_eq("C!"):
        addr = pop()
        poke(addr, pop() & 255)
    elif tok_eq(">R"):
        if rsp < 32:
            rstack[rsp] = pop()
            rsp = rsp + 1
    elif tok_eq("R>"):
        if rsp > 0:
            rsp = rsp - 1
            push(rstack[rsp])
    elif tok_eq("I"):
        push(rstack[rsp - 1])
    elif tok_eq("IF"):
        if pop() == 0:
            skip_to(1)
    elif tok_eq("ELSE"):
        skip_to(1)
    elif tok_eq("THEN"):
        pass
    elif tok_eq("BEGIN"):
        if ctrl_sp < 16:
            ctrl_pc[ctrl_sp] = pc
            ctrl_type[ctrl_sp] = 1
            ctrl_sp = ctrl_sp + 1
    elif tok_eq("UNTIL"):
        if pop() == 0:
            pc = ctrl_pc[ctrl_sp - 1]
        else:
            ctrl_sp = ctrl_sp - 1
    elif tok_eq("DO"):
        start = pop()
        limit = pop()
        if rsp < 30:
            rstack[rsp] = limit
            rstack[rsp + 1] = start
            rsp = rsp + 2
        if ctrl_sp < 16:
            ctrl_pc[ctrl_sp] = pc
            ctrl_type[ctrl_sp] = 2
            ctrl_sp = ctrl_sp + 1
    elif tok_eq("LOOP"):
        rstack[rsp - 1] = rstack[rsp - 1] + 1
        if rstack[rsp - 1] < rstack[rsp - 2]:
            pc = ctrl_pc[ctrl_sp - 1]
        else:
            rsp = rsp - 2
            ctrl_sp = ctrl_sp - 1
    elif tok_eq(".\""):
        skip_spaces()
        while pc < srclen and src[pc] != 34:
            putc(src[pc])
            pc = pc + 1
        pc = pc + 1
    elif tok_eq("("):
        while pc < srclen and src[pc] != 41:
            pc = pc + 1
        pc = pc + 1
    elif tok_eq(":"):
        define_word()
    elif tok_eq("VARIABLE"):
        next_token()
        at = 0
        idx = 0
        while idx < varcount:
            while varnames[at] != 32:
                at = at + 1
            at = at + 1
            idx = idx + 1
        i = 0
        while tok[i] != 0 and at < 510:
            varnames[at] = tok[i]
            at = at + 1
            i = i + 1
        varnames[at] = 32
        vars_[varcount] = 0
        varcount = varcount + 1
    elif tok_eq("WORDS"):
        puts("DUP DROP SWAP OVER ROT + - * / MOD = < > AND OR XOR NOT . .S CR EMIT KEY PAGE @ ! IF ELSE THEN BEGIN UNTIL DO LOOP I : ; VARIABLE BYE\n")
        at = 0
        while at < dictlen:
            while at < dictlen and dictbuf[at] != 32:
                putc(dictbuf[at])
                at = at + 1
            putc(32)
            while at < dictlen and dictbuf[at] != 59:
                at = at + 1
            at = at + 2
        putc(10)
    elif tok_eq("BYE"):
        quit_flag = 1
    else:
        body = find_definition()
        if body >= 0:
            interpret(dictbuf, body, dictlen - body)
            return
        var = find_variable()
        if var >= 0:
            push(vars_ + var)
            return
        puts(tok)
        puts(" ? ")
        quit_flag = 0


def define_word():
    global pc, dictlen
    # Copy "NAME body ; " from src into dictbuf.
    skip_spaces()
    start = pc
    while pc < srclen and src[pc] != 59:
        pc = pc + 1
    length = pc - start
    if dictlen + length + 3 >= 1535:
        puts("dictionary full ")
        return
    memcpyb(dictbuf, dictlen, src, start, length)
    dictlen = dictlen + length
    dictbuf[dictlen] = 59
    dictbuf[dictlen + 1] = 32
    dictlen = dictlen + 2
    pc = pc + 1


def main():
    global quit_flag
    puts("F00 FORTH\n")
    while not quit_flag:
        n = readline(linebuf, 120)
        # Uppercase outside strings.
        i = 0
        in_str = 0
        while linebuf[i] != 0:
            if linebuf[i] == 34:
                in_str = 1 - in_str
            elif not in_str and linebuf[i] >= 97 and linebuf[i] <= 122:
                linebuf[i] = linebuf[i] - 32
            i = i + 1
        interpret(linebuf, 0, n)
        if not quit_flag:
            puts("ok\n")
