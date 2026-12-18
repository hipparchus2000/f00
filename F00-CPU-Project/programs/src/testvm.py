# TESTVM - VM exerciser (not shipped on the DOS disk).
buf = bytearray(64)
arr = [0] * 16
g = 0


def show(label, value):
    puts(label)
    putn(value)
    putc(10)


def main():
    global g
    i = 0
    while i < 20:
        buf[i] = 65 + i
        i = i + 1
    puts("buf=")
    putsn(buf, 0, 20)
    putc(10)
    show("buf1=", buf[1])
    show("buf19=", buf[19])
    memcpyb(buf, 5, buf, 0, 10)
    puts("cpy=")
    putsn(buf, 0, 20)
    putc(10)
    memcpyb(buf, 0, buf, 5, 10)
    puts("back=")
    putsn(buf, 0, 20)
    putc(10)
    memsetb(buf, 2, 42, 3)
    puts("set=")
    putsn(buf, 0, 10)
    putc(10)
    arr[3] = 1234
    show("arr3=", arr[3])
    show("mul=", 123 * 45)
    show("div=", 0 - 100 // 7)
    show("mod=", 0 - 100 % 7)
    show("lt=", 0 - 5 < 3)
    show("strlen=", strlenb("hello"))
    puts("done\n")
