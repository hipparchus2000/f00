# SORT - sort lines of a file.  Usage: SORT file [outfile]

data = bytearray(2048)
outbuf = bytearray(2048)
argbuf = bytearray(96)
namebuf = bytearray(64)
outname = bytearray(64)
starts = [0] * 128
lens = [0] * 128
count = 0


def line_cmp(a, b):
    i = 0
    while i < lens[a] and i < lens[b]:
        ca = data[starts[a] + i]
        cb = data[starts[b] + i]
        if ca != cb:
            return ca - cb
        i = i + 1
    return lens[a] - lens[b]


def main():
    global count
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
    while argbuf[i] == 32:
        i = i + 1
    j = 0
    while argbuf[i] != 0 and argbuf[i] != 32 and j < 60:
        outname[j] = argbuf[i]
        i = i + 1
        j = j + 1
    outname[j] = 0
    if namebuf[0] == 0:
        puts("Usage: SORT file [outfile]\n")
        return
    n = file_read(namebuf, data, 2047)
    if n == 0 - 1:
        puts("No such file: ")
        puts(namebuf)
        putc(10)
        return
    at = 0
    while at < n and count < 128:
        starts[count] = at
        while at < n and data[at] != 10:
            at = at + 1
        lens[count] = at - starts[count]
        count = count + 1
        at = at + 1
    # insertion sort of indices by swapping start/len pairs
    i = 1
    while i < count:
        j = i
        while j > 0 and line_cmp(j, j - 1) < 0:
            ts = starts[j]
            tl = lens[j]
            starts[j] = starts[j - 1]
            lens[j] = lens[j - 1]
            starts[j - 1] = ts
            lens[j - 1] = tl
            j = j - 1
        i = i + 1
    out = 0
    i = 0
    while i < count:
        if outname[0] != 0:
            memcpyb(outbuf, out, data, starts[i], lens[i])
            out = out + lens[i]
            outbuf[out] = 10
            out = out + 1
        else:
            putsn(data, starts[i], lens[i])
            putc(10)
        i = i + 1
    if outname[0] != 0:
        if file_write(outname, outbuf, out) == 0:
            puts("Sorted to ")
            puts(outname)
            putc(10)
        else:
            puts("Save FAILED\n")
