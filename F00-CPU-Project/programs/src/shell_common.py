# COMMAND - f00 DOS shell overlay.
# Resident DOS loads COMMAND.F00 at boot and after every program
# exit.  This is a normal app-VM program using doscall() for the
# resident EXEC (0xF008) and SERVICE (0xF009) APIs.  State that
# must survive programs lives in PSRAM bank 255 scratch:
#   0x8100 PATH packed, 0x8200 state words, 0x8400 batch args,
#   0x8500 batch records, 0x8800 history.
# State words: 0 magic, 1 echo, 2 first, 3 batch depth,
# 4 hist count, 5 hist idx, 6-8 date, 9-11 time.

line = bytearray(96)
token = bytearray(32)
namebuf = bytearray(32)
src = bytearray(80)
dst = bytearray(80)
tmp = bytearray(80)
args = bytearray(80)
cwd = bytearray(80)
entry = bytearray(32)
savedst = bytearray(80)
savetmp = bytearray(80)
block = [0] * 10

pos = 0
page = 0
shelldrv = 0
spc = 1
maxclus = 0
fatlo = 0
fathi = 0
datalo = 0
datahi = 0
listmax = 32

def bank255():
    poke(0x7FF8, 255)

def sget(i):
    bank255()
    return peek(0x8200 + i)

def sset(i, v):
    bank255()
    poke(0x8200 + i, v)

def pget(base, i):
    bank255()
    w = peek(base + (i >> 1))
    if i & 1:
        return (w >> 8) & 255
    return w & 255

def pset(base, i, v):
    bank255()
    a = base + (i >> 1)
    w = peek(a)
    if i & 1:
        poke(a, (w & 255) | ((v & 255) << 8))
    else:
        poke(a, (w & 0xFF00) | (v & 255))

def upper(c):
    if c >= 97 and c <= 122:
        return c - 32
    return c

def slen(buf):
    return strlenb(buf)

def copy_buf(d, s):
    i = 0
    while s[i] != 0 and i < 95:
        d[i] = s[i]
        i = i + 1
    d[i] = 0
    return i

def append_buf(d, s):
    i = slen(d)
    j = 0
    while s[j] != 0 and i < 95:
        d[i] = s[j]
        i = i + 1
        j = j + 1
    d[i] = 0
    return i

def eq(a, b):
    i = 0
    while a[i] != 0 or b[i] != 0:
        if a[i] != b[i]:
            return 0
        i = i + 1
    return 1

def svc(op):
    block[0] = op
    return doscall(0xF009, block, 0, 0)

def svc_path(op, path):
    block[1] = path
    return svc(op)

def skip():
    global pos
    while line[pos] == 32:
        pos = pos + 1

def parse_token():
    global pos
    skip()
    i = 0
    while line[pos] != 0 and line[pos] != 32:
        if i < 31:
            token[i] = upper(line[pos])
            i = i + 1
        pos = pos + 1
    token[i] = 0
    return i

def arg_path(buf):
    global pos
    skip()
    if line[pos] == 0:
        buf[0] = 0
        return 0
    i = 0
    while line[pos] != 0 and line[pos] != 32:
        if i < 95:
            buf[i] = line[pos]
            i = i + 1
        pos = pos + 1
    buf[i] = 0
    return 1

def rest_args():
    global pos
    skip()
    i = 0
    while line[pos] != 0 and i < 95:
        args[i] = line[pos]
        i = i + 1
        pos = pos + 1
    args[i] = 0

def getcwd():
    global shelldrv
    block[3] = shelldrv
    block[2] = cwd
    svc(6)
    if block[4] != shelldrv:
        shelldrv = block[4]
        block[3] = shelldrv
        block[2] = cwd
        svc(6)
    return shelldrv

def drive_of(path):
    if path[1] == 58:
        if upper(path[0]) == 82:
            return 1
        return 0
    return getcwd()

def print_prompt():
    d = getcwd()
    if d == 1:
        putc(82)
    else:
        putc(65)
    putc(58)
    puts(cwd)
    puts("> ")

def geometry(d):
    global spc, maxclus, fatlo, fathi, datalo, datahi
    block[3] = d
    r = svc(10)
    if r != 0:
        return r
    spc = block[4]
    maxclus = block[5]
    fatlo = block[6]
    fathi = block[7]
    datalo = block[8]
    datahi = block[9]
    return 0

def u_lt(a, b):
    return (a ^ 0x8000) < (b ^ 0x8000)

def print_u32(lo, hi):
    if hi == 0:
        putu(lo)
        return
    # 10 digits max; extract with 32-bit compare/subtract helpers
    # encoded as lo/hi pairs for powers of ten.
    started = 0
    p = 9
    while p >= 0:
        plo = pow10lo(p)
        phi = pow10hi(p)
        digit = 0
        while hi > phi or (hi == phi and u_lt(lo, plo) == 0):
            borrow = u_lt(lo, plo)
            lo = lo - plo
            hi = hi - phi - borrow
            digit = digit + 1
        if digit != 0 or started or p == 0:
            putc(48 + digit)
            started = 1
        p = p - 1

def pow10lo(p):
    if p == 9:
        return 0xCA00
    if p == 8:
        return 0xE100
    if p == 7:
        return 0x9680
    if p == 6:
        return 0x4240
    if p == 5:
        return 0x86A0
    if p == 4:
        return 10000
    if p == 3:
        return 1000
    if p == 2:
        return 100
    if p == 1:
        return 10
    return 1

def pow10hi(p):
    if p == 9:
        return 0x3B9A
    if p == 8:
        return 0x05F5
    if p == 7:
        return 0x0098
    if p == 6:
        return 0x000F
    if p == 5:
        return 1
    return 0

def page_pause():
    global page
    page = page + 1
    if page < 22:
        return 0
    puts("-- MORE --")
    k = getkey()
    putc(10)
    page = 0
    if k == 27:
        return 1
    return 0

def list_src():
    block[1] = src
    block[2] = listbuf
    block[3] = listmax
    return svc(1)

def stat_path(path):
    block[1] = path
    block[2] = entry
    return svc(2)

def entry_name(idx, out):
    base = idx * 18
    j = 0
    i = 0
    while i < 8 and listbuf[base + i] != 32:
        out[j] = listbuf[base + i]
        j = j + 1
        i = i + 1
    if listbuf[base + 8] != 32:
        out[j] = 46
        j = j + 1
        i = 8
        while i < 11 and listbuf[base + i] != 32:
            out[j] = listbuf[base + i]
            j = j + 1
            i = i + 1
    out[j] = 0

def dir_of_src():
    copy_buf(tmp, src)
    i = slen(tmp)
    while i > 0:
        i = i - 1
        c = tmp[i]
        if c == 92 or c == 47:
            if i == 0:
                tmp[1] = 0
            else:
                tmp[i] = 0
            return
        if c == 58:
            tmp[i + 1] = 0
            return
    tmp[0] = 46
    tmp[1] = 0

def join_path(dirbuf, name, out):
    i = copy_buf(out, dirbuf)
    if i > 0 and out[i - 1] != 92 and out[i - 1] != 58:
        out[i] = 92
        i = i + 1
        out[i] = 0
    append_buf(out, name)

def read_at(path, offlo, offhi, dest, n):
    block[1] = path
    block[2] = dest
    block[3] = offlo
    block[4] = offhi
    block[5] = n
    return svc(9)

def print_free(d):
    if geometry(d) != 0:
        puts("DISK ERROR\n")
        return
    block[3] = d
    free = svc(16)
    if free == 0 - 1:
        puts("DISK ERROR\n")
        return
    lo = free
    hi = 0
    s = spc
    while s > 1:
        hi = (hi << 1) | ((lo >> 15) & 1)
        lo = lo << 1
        s = s >> 1
    n = 9
    while n > 0:
        hi = (hi << 1) | ((lo >> 15) & 1)
        lo = lo << 1
        n = n - 1
    print_u32(lo, hi)
    puts(" bytes free\n")

def cmd_dir():
    global page
    if arg_path(src) == 0:
        copy_buf(src, ".")
    count = list_src()
    if count == 0 - 1:
        puts("NO FILE\n")
        return
    page = 0
    total_lo = 0
    total_hi = 0
    shown = 0
    idx = 0
    while idx < count:
        base = idx * 18
        isdir = listbuf[base + 11] & 16
        entry_name(idx, namebuf)
        if isdir:
            putc(91)
            puts(namebuf)
            puts("]\n")
        else:
            puts(namebuf)
            putc(32)
            lo = listbuf[base + 12] | (listbuf[base + 13] << 8)
            hi = listbuf[base + 14] | (listbuf[base + 15] << 8)
            print_u32(lo, hi)
            putc(10)
            old = total_lo
            total_lo = total_lo + lo
            if u_lt(total_lo, old):
                total_hi = total_hi + 1
            total_hi = total_hi + hi
        shown = shown + 1
        if page_pause():
            idx = count
        else:
            idx = idx + 1
    putu(shown)
    puts(" file(s)  ")
    print_u32(total_lo, total_hi)
    puts(" bytes\n")
    print_free(drive_of(src))

def cmd_type():
    global page
    if arg_path(src) == 0:
        puts("BAD NAME\n")
        return
    offlo = 0
    offhi = 0
    page = 0
    while 1:
        n = read_at(src, offlo, offhi, filebuf, 512)
        if n == 0 - 1:
            puts("NO FILE\n")
            return
        if n == 0:
            return
        i = 0
        while i < n:
            c = filebuf[i]
            if c != 13:
                putc(c)
                if c == 10 and page_pause():
                    return
            i = i + 1
        old = offlo
        offlo = offlo + n
        if u_lt(offlo, old):
            offhi = offhi + 1

def cmd_del():
    if arg_path(src) == 0:
        puts("BAD NAME\n")
        return
    dir_of_src()
    count = list_src()
    if count == 0 - 1:
        puts("NO FILE\n")
        return
    done = 0
    idx = 0
    while idx < count:
        if (listbuf[idx * 18 + 11] & 16) == 0:
            entry_name(idx, namebuf)
            join_path(tmp, namebuf, dst)
            if svc_path(8, dst) != 0:
                puts("DISK ERROR\n")
                return
            done = done + 1
        idx = idx + 1
    if done == 0:
        puts("NO FILE\n")
        return
    putu(done)
    puts(" file(s)\n")

def alloc_cluster(d):
    block[3] = d
    return svc(3)

def set_fat(d, clus, val):
    block[3] = d
    block[4] = clus
    block[5] = val
    return svc(15)

def write_sector(d, lbalo, lbahi):
    block[1] = sector
    block[3] = d
    block[4] = lbalo
    block[5] = lbahi
    return svc(11)

def cluster_lba(clus):
    # returns lo in tmp global via block[8]/block[9] reuse: use globals
    global datalo, datahi
    v = clus - 2
    hi = 0
    s = spc
    while s > 1:
        hi = (hi << 1) | (v >> 15)
        v = (v << 1) & 0xFFFF
        s = s >> 1
    lo = v + datalo
    if u_lt(lo, v):
        hi = hi + 1
    hi = hi + datahi
    block[8] = lo
    block[9] = hi

def create_entry(path, attr, clus, sizelo, sizehi):
    block[1] = path
    block[3] = attr
    block[4] = clus
    block[5] = sizelo
    block[6] = sizehi
    return svc(7)

def copy_one(idx, dest_given):
    base = idx * 18
    sizelo = listbuf[base + 12] | (listbuf[base + 13] << 8)
    sizehi = listbuf[base + 14] | (listbuf[base + 15] << 8)
    entry_name(idx, namebuf)
    join_path(tmp, namebuf, args)
    if dest_given == 0:
        d = 1 - drive_of(src)
        if d == 1:
            copy_buf(dst, "R:\\")
        else:
            copy_buf(dst, "A:\\")
        append_buf(dst, namebuf)
    else:
        isdir = 0
        if stat_path(dst) == 0 and (entry[11] & 16):
            isdir = 1
        if slen(dst) > 0 and (dst[slen(dst) - 1] == 92 or dst[slen(dst) - 1] == 47):
            isdir = 1
        if isdir:
            copy_buf(tmp, dst)
            join_path(tmp, namebuf, dst)
    if stat_path(dst) == 0:
        return 0 - 2
    d = drive_of(dst)
    if geometry(d) != 0:
        return 0 - 1
    first = 0
    prev = 0
    cur = 0
    sic = 0
    offlo = 0
    offhi = 0
    leftlo = sizelo
    lefthi = sizehi
    while lefthi > 0 or leftlo != 0:
        if sic == 0:
            cur = alloc_cluster(d)
            if cur == 0 - 1:
                return 0 - 3
            if first == 0:
                first = cur
            if prev != 0:
                if set_fat(d, prev, cur) != 0:
                    return 0 - 1
            prev = cur
        n = read_at(args, offlo, offhi, sector, 512)
        if n == 0 - 1:
            return 0 - 1
        if n < 512:
            i = n
            while i < 512:
                sector[i] = 0
                i = i + 1
        cluster_lba(cur)
        lbalo = block[8] + sic
        lbahi = block[9]
        if u_lt(lbalo, block[8]):
            lbahi = lbahi + 1
        if write_sector(d, lbalo, lbahi) != 0:
            return 0 - 1
        sic = sic + 1
        if sic >= spc:
            sic = 0
        step = 512
        if lefthi == 0 and u_lt(leftlo, 512):
            step = leftlo
        old = offlo
        offlo = offlo + step
        if u_lt(offlo, old):
            offhi = offhi + 1
        borrow = u_lt(leftlo, step)
        leftlo = leftlo - step
        lefthi = lefthi - borrow
    r = create_entry(dst, 0x20, first, sizelo, sizehi)
    if r != 0:
        return r
    return 0

def cmd_copy():
    if arg_path(src) == 0:
        puts("BAD NAME\n")
        return
    dest_given = arg_path(dst)
    dir_of_src()
    count = list_src()
    if count == 0 - 1:
        puts("NO FILE\n")
        return
    done = 0
    idx = 0
    while idx < count:
        if (listbuf[idx * 18 + 11] & 16) == 0:
            copy_buf(savedst, dst)
            copy_buf(savetmp, tmp)
            r = copy_one(idx, dest_given)
            copy_buf(dst, savedst)
            copy_buf(tmp, savetmp)
            if r == 0 - 2:
                puts("EXISTS\n")
                return
            if r == 0 - 3:
                puts("NO SPACE\n")
                return
            if r != 0:
                puts("DISK ERROR\n")
                return
            done = done + 1
        idx = idx + 1
    if done == 0:
        puts("NO FILE\n")
        return
    putu(done)
    puts(" file(s)\n")

def zero_sector():
    i = 0
    while i < 512:
        sector[i] = 0
        i = i + 1

def cmd_md():
    if arg_path(src) == 0:
        puts("BAD NAME\n")
        return
    if stat_path(src) == 0:
        puts("EXISTS\n")
        return
    d = drive_of(src)
    if geometry(d) != 0:
        puts("DISK ERROR\n")
        return
    dir_of_src()
    parent = 0
    if stat_path(tmp) == 0:
        parent = entry[16] | (entry[17] << 8)
    clus = alloc_cluster(d)
    if clus == 0 - 1:
        puts("NO SPACE\n")
        return
    i = 0
    while i < spc:
        zero_sector()
        cluster_lba(clus)
        if write_sector(d, block[8] + i, block[9]) != 0:
            puts("DISK ERROR\n")
            return
        i = i + 1
    zero_sector()
    i = 0
    while i < 11:
        sector[i] = 32
        sector[32 + i] = 32
        i = i + 1
    sector[0] = 46
    sector[11] = 16
    sector[26] = clus & 255
    sector[27] = (clus >> 8) & 255
    sector[32] = 46
    sector[33] = 46
    sector[43] = 16
    sector[58] = parent & 255
    sector[59] = (parent >> 8) & 255
    cluster_lba(clus)
    if write_sector(d, block[8], block[9]) != 0:
        puts("DISK ERROR\n")
        return
    if create_entry(src, 16, clus, 0, 0) != 0:
        puts("DISK ERROR\n")
        return

def cmd_rd():
    if arg_path(src) == 0:
        puts("BAD NAME\n")
        return
    count = list_src()
    if count == 0 - 1:
        puts("NO FILE\n")
        return
    idx = 0
    while idx < count:
        if listbuf[idx * 18] != 46:
            puts("NOT EMPTY\n")
            return
        idx = idx + 1
    if svc_path(4, src) != 0:
        puts("DISK ERROR\n")

def format_r():
    zero_sector()
    sector[0] = 0xEB
    sector[1] = 0x3C
    sector[2] = 0x90
    i = 0
    while i < 8:
        sector[3 + i] = "F00DOS  "[i]
        i = i + 1
    sector[12] = 2
    sector[13] = 1
    sector[14] = 1
    sector[16] = 2
    sector[18] = 2
    sector[20] = 0x20
    sector[21] = 0xF8
    sector[22] = 32
    sector[24] = 63
    sector[26] = 255
    sector[38] = 0x29
    sector[39] = 0x0D
    sector[40] = 0xF0
    i = 0
    while i < 11:
        sector[43 + i] = "F00 RAMDISK"[i]
        i = i + 1
    i = 0
    while i < 8:
        sector[54 + i] = "FAT16   "[i]
        i = i + 1
    sector[510] = 0x55
    sector[511] = 0xAA
    if write_sector(1, 0, 0) != 0:
        return 0 - 1
    zero_sector()
    sector[0] = 0xF8
    sector[1] = 0xFF
    sector[2] = 0xFF
    sector[3] = 0xFF
    write_sector(1, 1, 0)
    write_sector(1, 33, 0)
    zero_sector()
    i = 2
    while i < 97:
        if i != 33:
            write_sector(1, i, 0)
        i = i + 1
    block[3] = 1
    return svc(13)

def is_bat(path):
    n = slen(path)
    if n < 4:
        return 0
    return upper(path[n - 4]) == 46 and upper(path[n - 3]) == 66 and upper(path[n - 2]) == 65 and upper(path[n - 1]) == 84

def batch_start():
    depth = sget(3)
    if depth >= 4:
        return
    rec = 0x8500 + depth * 32
    bank255()
    poke(rec, 0)
    poke(rec + 1, 0)
    i = 0
    while src[i] != 0 and i < 59:
        pset(rec + 2, i, src[i])
        i = i + 1
    pset(rec + 2, i, 0)
    # split args into 4 x 16 packed
    base = 0x8400 + depth * 32
    i = 0
    while i < 64:
        pset(base, i, 0)
        i = i + 1
    ai = 0
    si = 0
    while ai < 4:
        while args[si] == 32:
            si = si + 1
        if args[si] == 0:
            ai = 4
        else:
            j = 0
            while args[si] != 0 and args[si] != 32:
                if j < 15:
                    pset(base, ai * 16 + j, args[si])
                    j = j + 1
                si = si + 1
            ai = ai + 1
    sset(3, depth + 1)

def try_run():
    if stat_path(src) != 0:
        return 1
    if entry[11] & 16:
        return 1
    if is_bat(src):
        batch_start()
        return 0
    r = doscall(0xF008, src, args, 0)
    return 1

def has_dot(path):
    i = 0
    dot = 0
    while path[i] != 0:
        if path[i] == 92 or path[i] == 58:
            dot = 0
        if path[i] == 46:
            dot = 1
        i = i + 1
    return dot

def path_search():
    # base name of src into namebuf
    i = 0
    start = 0
    while src[i] != 0:
        if src[i] == 92 or src[i] == 58:
            start = i + 1
        i = i + 1
    j = 0
    while src[start] != 0 and j < 31:
        namebuf[j] = src[start]
        j = j + 1
        start = start + 1
    namebuf[j] = 0
    off = 0
    while pget(0x8100, off) != 0:
        j = 0
        while pget(0x8100, off) != 0 and pget(0x8100, off) != 59 and j < 95:
            tmp[j] = pget(0x8100, off)
            j = j + 1
            off = off + 1
        tmp[j] = 0
        if pget(0x8100, off) == 59:
            off = off + 1
        join_path(tmp, namebuf, src)
        if try_run() == 0:
            return 0
        if has_dot(src) == 0:
            append_buf(src, ".F00")
            if try_run() == 0:
                return 0
            src[slen(src) - 3] = 66
            src[slen(src) - 2] = 65
            src[slen(src) - 1] = 84
            if try_run() == 0:
                return 0
    return 1

def cmd_run():
    if arg_path(src) == 0:
        puts("BAD NAME\n")
        return
    rest_args()
    copy_buf(savedst, src)
    if try_run() == 0:
        return
    if has_dot(src) == 0:
        append_buf(src, ".F00")
        if try_run() == 0:
            return
        src[slen(src) - 3] = 66
        src[slen(src) - 2] = 65
        src[slen(src) - 1] = 84
        if try_run() == 0:
            return
    copy_buf(src, savedst)
    if path_search() == 0:
        return
    puts("NO FILE\n")

def batch_next():
    depth = sget(3)
    rec = 0x8500 + (depth - 1) * 32
    bank255()
    offlo = peek(rec)
    offhi = peek(rec + 1)
    i = 0
    while i < 59:
        c = pget(rec + 2, i)
        src[i] = c
        if c == 0:
            i = 59
        i = i + 1
    src[59] = 0
    n = read_at(src, offlo, offhi, filebuf, 512)
    if n == 0 - 1 or n == 0:
        sset(3, depth - 1)
        return
    i = 0
    j = 0
    while i < n and filebuf[i] != 10:
        if filebuf[i] != 13 and j < 95:
            line[j] = filebuf[i]
            j = j + 1
        i = i + 1
    line[j] = 0
    if i < n:
        i = i + 1
    old = offlo
    offlo = offlo + i
    if u_lt(offlo, old):
        offhi = offhi + 1
    bank255()
    poke(rec, offlo)
    poke(rec + 1, offhi)
    if line[0] != 64 and sget(1):
        print_prompt()
        puts(line)
        putc(10)
    batch_substitute(depth - 1)
    i = 0
    while i < 95:
        pset(0x8D00, i, line[i])
        if line[i] == 0:
            i = 95
        i = i + 1
    pset(0x8D00, 95, 0)
    sset(12, 1)
    copy_buf(src, "A:\\COMMAND.F00")
    args[0] = 0
    doscall(0xF008, src, args, 0)
    src[0] = 82
    doscall(0xF008, src, args, 0)
    sset(12, 0)
    sset(3, 0)

def batch_substitute(level):
    copy_buf(tmp, line)
    base = 0x8400 + level * 32
    i = 0
    j = 0
    while tmp[i] != 0 and j < 95:
        if tmp[i] == 37 and tmp[i + 1] >= 49 and tmp[i + 1] <= 52:
            ai = tmp[i + 1] - 49
            k = 0
            while k < 15 and pget(base, ai * 16 + k) != 0 and j < 95:
                line[j] = pget(base, ai * 16 + k)
                j = j + 1
                k = k + 1
            i = i + 2
        elif tmp[i] == 37 and tmp[i + 1] == 37:
            line[j] = 37
            j = j + 1
            i = i + 2
        else:
            line[j] = tmp[i]
            j = j + 1
            i = i + 1
    line[j] = 0

def cmd_goto():
    if sget(3) == 0:
        return
    parse_token()
    depth = sget(3)
    rec = 0x8500 + (depth - 1) * 32
    i = 0
    while i < 59:
        c = pget(rec + 2, i)
        src[i] = c
        if c == 0:
            i = 59
        i = i + 1
    src[59] = 0
    offlo = 0
    offhi = 0
    while 1:
        n = read_at(src, offlo, offhi, filebuf, 512)
        if n == 0 - 1 or n == 0:
            return
        i = 0
        while i < n:
            j = 0
            while i < n and filebuf[i] != 10:
                if filebuf[i] != 13 and j < 95:
                    line[j] = filebuf[i]
                    j = j + 1
                i = i + 1
            line[j] = 0
            if i < n:
                i = i + 1
            if line[0] == 58:
                k = 0
                ok = 1
                while token[k] != 0:
                    if upper(line[1 + k]) != token[k]:
                        ok = 0
                    k = k + 1
                if ok and line[1 + k] == 0:
                    bank255()
                    poke(rec, offlo + i)
                    poke(rec + 1, offhi + u_lt(offlo + i, offlo))
                    return
        old = offlo
        offlo = offlo + n
        if u_lt(offlo, old):
            offhi = offhi + 1

def cmd_shift():
    if sget(3) == 0:
        return
    base = 0x8400 + (sget(3) - 1) * 32
    ai = 1
    while ai < 4:
        k = 0
        while k < 16:
            pset(base, (ai - 1) * 16 + k, pget(base, ai * 16 + k))
            k = k + 1
        ai = ai + 1
    pset(base, 48, 0)

def hist_add():
    if line[0] == 0:
        return
    count = sget(4)
    if count >= 4:
        slot = 1
        while slot < 4:
            i = 0
            while i < 64:
                pset(0x8800 + (slot - 1) * 32, i, pget(0x8800 + slot * 32, i))
                i = i + 1
            slot = slot + 1
        count = 3
    i = 0
    while i < 63:
        pset(0x8800 + count * 32, i, line[i])
        if line[i] == 0:
            i = 63
        i = i + 1
    pset(0x8800 + count * 32, 63, 0)
    sset(4, count + 1)

def hist_recall():
    idx = sget(5)
    count = sget(4)
    n = slen(line)
    while n > 0:
        puts("\b \b")
        n = n - 1
    if idx >= count:
        line[0] = 0
        return 0
    i = 0
    while i < 63:
        c = pget(0x8800 + idx * 32, i)
        line[i] = c
        if c == 0:
            i = 63
        i = i + 1
    line[63] = 0
    puts(line)
    return slen(line)

def tab_complete(length):
    start = length
    while start > 0 and line[start - 1] != 32:
        start = start - 1
    plen = length - start
    if plen == 0:
        return length
    best = 0
    common = 0
    cand = tmp
    cand[0] = 0
    if start == 0:
        # command names packed in one string, space separated
        names = "HELP DIR CD MD MKDIR RD RMDIR RUN TYPE DEL COPY FORMAT CLS VER QUIT ECHO REM GOTO CALL PATH MEM FREE DATE TIME PAUSE SHIFT"
        i = 0
        while names[i] != 0:
            j = 0
            while names[i] != 0 and names[i] != 32:
                namebuf[j] = names[i]
                j = j + 1
                i = i + 1
            namebuf[j] = 0
            if names[i] == 32:
                i = i + 1
            r = consider(start, plen, best, common)
            best = r & 255
            common = r >> 8
    else:
        copy_buf(src, ".")
        count = list_src()
        if count == 0 - 1:
            return length
        idx = 0
        while idx < count:
            entry_name(idx, namebuf)
            r = consider(start, plen, best, common)
            best = r & 255
            common = r >> 8
            idx = idx + 1
    if best == 0 or common <= plen:
        return length
    i = plen
    while i < common and length < 95:
        line[length] = tmp[i]
        putc(tmp[i])
        length = length + 1
        i = i + 1
    line[length] = 0
    return length

def consider(start, plen, best, common):
    i = 0
    while i < plen:
        if upper(line[start + i]) != namebuf[i]:
            return best | (common << 8)
        i = i + 1
    best = best + 1
    if best == 1:
        copy_buf(tmp, namebuf)
        common = slen(namebuf)
    else:
        i = 0
        while i < common and tmp[i] == namebuf[i] and namebuf[i] != 0:
            i = i + 1
        common = i
    return best | (common << 8)

def read_line():
    length = 0
    line[0] = 0
    sset(5, sget(4))
    while 1:
        k = getkey()
        if k == 13 or k == 10:
            putc(10)
            line[length] = 0
            return
        if k == 8 or k == 127:
            if length > 0:
                length = length - 1
                line[length] = 0
                puts("\b \b")
        elif k == 9:
            length = tab_complete(length)
        elif k == 256:
            idx = sget(5)
            if idx > 0:
                sset(5, idx - 1)
                length = hist_recall()
        elif k == 257:
            idx = sget(5)
            if idx < sget(4):
                sset(5, idx + 1)
                length = hist_recall()
        elif k >= 32 and k < 256 and length < 95:
            line[length] = k
            length = length + 1
            line[length] = 0
            putc(k)

def put2(v):
    putc(48 + v // 10)
    putc(48 + v % 10)

def parse_num():
    global pos
    skip()
    v = 0
    while line[pos] >= 48 and line[pos] <= 57:
        v = v * 10 + line[pos] - 48
        pos = pos + 1
    if line[pos] == 47 or line[pos] == 58:
        pos = pos + 1
    return v

def read_scratch_line():
    i = 0
    while i < 95:
        c = pget(0x8D00, i)
        line[i] = c
        if c == 0:
            i = 95
        i = i + 1
    line[95] = 0
