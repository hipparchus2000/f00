# DISASM - disassemble a .F00 program.  Usage: DISASM file.F00
# Space for next page, q quit.

data = bytearray(4096)
argbuf = bytearray(64)
namebuf = bytearray(64)


def word_at(at):
    return data[at] | data[at + 1] * 256


def op_name(op):
    if op == 0:
        puts("LOAD")
    elif op == 1:
        puts("STORE")
    elif op == 2:
        puts("MOVE")
    elif op == 3:
        puts("SHIFTL")
    elif op == 4:
        puts("SHIFTR")
    elif op == 5:
        puts("JUMPABS")
    elif op == 6:
        puts("JUMPRIMM")
    elif op == 7:
        puts("JUMPRIMMC")
    elif op == 8:
        puts("JUMPRIMMZ")
    elif op == 9:
        puts("JUMPRIMMO")
    elif op == 10:
        puts("JUMPREL")
    elif op == 11:
        puts("ADD")
    elif op == 12:
        puts("SUB")
    elif op == 16:
        puts("LOADIMM")
    elif op == 32:
        puts("SUPERSWAP")
    elif op == 33:
        puts("AND")
    elif op == 34:
        puts("OR")
    elif op == 35:
        puts("NOT")
    elif op == 37:
        puts("ROTATEL")
    elif op == 38:
        puts("ROTATER")
    elif op == 39:
        puts("SHIFTLC")
    elif op == 40:
        puts("SHIFTRC")
    elif op == 41:
        puts("ROTATELC")
    elif op == 42:
        puts("ROTATERC")
    elif op == 48:
        puts("SYSCALL")
    else:
        puts("ILLEGAL")
        putn(op)


def main():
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
        puts("Usage: DISASM file.F00\n")
        return
    n = file_read(namebuf, data, 4096)
    if n == 0 - 1:
        puts("No such file: ")
        puts(namebuf)
        putc(10)
        return
    if n < 16 or data[0] != 70 or data[1] != 48 or data[2] != 48 or data[3] != 80:
        puts("Not a .F00 program (no F00P header).\n")
        return
    entry = word_at(4)
    code_words = word_at(6)
    data_addr = word_at(8)
    data_words = word_at(10)
    puts(namebuf)
    puts(" entry ")
    putx(entry)
    puts(" code ")
    putn(code_words)
    puts(" words, data at ")
    putx(data_addr)
    puts(" ")
    putn(data_words)
    puts(" words\n")
    at = 16
    addr = entry
    shown = 0
    while at + 1 < n and addr < entry + code_words:
        w = word_at(at)
        op = w // 1024
        ra = (w // 32) % 32
        rb = w % 32
        putx(addr)
        puts("  ")
        putx(w)
        puts("  ")
        op_name(op)
        if op == 16:
            puts(" R")
            putn(ra)
            puts(",")
            if at + 3 < n:
                putx(word_at(at + 2))
            at = at + 2
            addr = addr + 1
        elif op >= 6 and op <= 9:
            off = w % 1024
            if off >= 512:
                off = off - 1024
            puts(" ")
            putx(addr + off)
        elif op == 48:
            pass
        elif op == 5 or op == 10:
            puts(" R")
            putn(ra)
        else:
            puts(" R")
            putn(ra)
            puts(",R")
            putn(rb)
        putc(10)
        at = at + 2
        addr = addr + 1
        shown = shown + 1
        if shown % 20 == 0:
            puts("-- space for more, q quit --")
            k = getkey()
            putc(10)
            if k == 113:
                return
