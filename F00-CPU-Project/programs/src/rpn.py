# RPN - reverse Polish calculator.  Numbers and + - * / MOD
# DUP DROP SWAP . CLEAR, q quits.  Stack shown after each line.

linebuf = bytearray(128)
tok = bytearray(32)
stack = [0] * 64
sp = 0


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


def tok_eq(word):
    i = 0
    while word[i] != 0:
        if tok[i] != word[i]:
            return 0
        i = i + 1
    return tok[i] == 0


def main():
    global sp
    puts("RPN calculator. Example: 3 4 + .   q quits.\n")
    while True:
        puts("> ")
        n = readline(linebuf, 120)
        i = 0
        while linebuf[i] != 0:
            if linebuf[i] >= 97 and linebuf[i] <= 122:
                linebuf[i] = linebuf[i] - 32
            i = i + 1
        at = 0
        while at < n:
            while at < n and linebuf[at] == 32:
                at = at + 1
            if at >= n:
                break
            j = 0
            while at < n and linebuf[at] != 32 and j < 30:
                tok[j] = linebuf[at]
                at = at + 1
                j = j + 1
            tok[j] = 0
            if tok_eq("Q") or tok_eq("QUIT"):
                return
            elif tok_eq("+"):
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
                    puts("div by zero ")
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
            elif tok_eq("."):
                putn(pop())
                putc(32)
            elif tok_eq("CLEAR"):
                sp = 0
            else:
                # number?
                k = 0
                sign = 1
                if tok[0] == 45 and tok[1] != 0:
                    sign = 0 - 1
                    k = 1
                v = 0
                ok = 1
                if tok[k] == 0:
                    ok = 0
                while tok[k] != 0:
                    if tok[k] >= 48 and tok[k] <= 57:
                        v = v * 10 + tok[k] - 48
                    else:
                        ok = 0
                    k = k + 1
                if ok:
                    push(v * sign)
                else:
                    puts(tok)
                    puts(" ? ")
        puts("  [")
        i = 0
        while i < sp:
            putn(stack[i])
            putc(32)
            i = i + 1
        puts("]\n")
