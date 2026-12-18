# GREP - print lines matching a pattern.  Usage: GREP pattern file

data = bytearray(4096)
argbuf = bytearray(96)
pattern = bytearray(32)
namebuf = bytearray(64)


def main():
    getargs(argbuf, 95)
    i = 0
    while argbuf[i] == 32:
        i = i + 1
    j = 0
    while argbuf[i] != 0 and argbuf[i] != 32 and j < 30:
        pattern[j] = argbuf[i]
        i = i + 1
        j = j + 1
    pattern[j] = 0
    plen = j
    while argbuf[i] == 32:
        i = i + 1
    j = 0
    while argbuf[i] != 0 and argbuf[i] != 32 and j < 60:
        namebuf[j] = argbuf[i]
        i = i + 1
        j = j + 1
    namebuf[j] = 0
    if plen == 0 or j == 0:
        puts("Usage: GREP pattern file\n")
        return
    n = file_read(namebuf, data, 4095)
    if n == 0 - 1:
        puts("No such file: ")
        puts(namebuf)
        putc(10)
        return
    matches = 0
    line_no = 1
    at = 0
    while at < n:
        start = at
        while at < n and data[at] != 10:
            at = at + 1
        length = at - start
        found = 0
        k = 0
        while k + plen <= length and not found:
            m = 0
            while m < plen and data[start + k + m] == pattern[m]:
                m = m + 1
            if m == plen:
                found = 1
            k = k + 1
        if found:
            putn(line_no)
            puts(": ")
            putsn(data, start, length)
            putc(10)
            matches = matches + 1
        at = at + 1
        line_no = line_no + 1
    if matches == 0:
        puts("No matches.\n")
