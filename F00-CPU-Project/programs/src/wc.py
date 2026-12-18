# WC - count lines, words, characters.  Usage: WC file

data = bytearray(4096)
argbuf = bytearray(96)
namebuf = bytearray(64)


def main():
    getargs(argbuf, 95)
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
        puts("Usage: WC file\n")
        return
    n = file_read(namebuf, data, 4095)
    if n == 0 - 1:
        puts("No such file: ")
        puts(namebuf)
        putc(10)
        return
    lines = 0
    words = 0
    in_word = 0
    i = 0
    while i < n:
        ch = data[i]
        if ch == 10:
            lines = lines + 1
        if ch == 32 or ch == 10 or ch == 9 or ch == 13:
            in_word = 0
        elif not in_word:
            in_word = 1
            words = words + 1
        i = i + 1
    putn(lines)
    puts(" lines  ")
    putn(words)
    puts(" words  ")
    putn(n)
    puts(" chars  ")
    puts(namebuf)
    putc(10)
