# CAL - calendar.  Usage: CAL [year month]  (no RTC, so tell it)

argbuf = bytearray(64)
linebuf = bytearray(64)


def days_in_month(y, m):
    if m == 2:
        if (y % 4 == 0 and y % 100 != 0) or y % 400 == 0:
            return 29
        return 28
    if m == 4 or m == 6 or m == 9 or m == 11:
        return 30
    return 31


def weekday(y, m, d):
    # Sakamoto: 0 Sunday.
    t = 0
    if m == 1:
        t = 0
    elif m == 2:
        t = 3
    elif m == 3:
        t = 2
    elif m == 4:
        t = 5
    elif m == 5:
        t = 0
    elif m == 6:
        t = 3
    elif m == 7:
        t = 5
    elif m == 8:
        t = 1
    elif m == 9:
        t = 4
    elif m == 10:
        t = 6
    elif m == 11:
        t = 2
    elif m == 12:
        t = 4
    if m < 3:
        y = y - 1
    return (y + y // 4 - y // 100 + y // 400 + t + d) % 7


def month_name(m):
    if m == 1:
        puts("January")
    elif m == 2:
        puts("February")
    elif m == 3:
        puts("March")
    elif m == 4:
        puts("April")
    elif m == 5:
        puts("May")
    elif m == 6:
        puts("June")
    elif m == 7:
        puts("July")
    elif m == 8:
        puts("August")
    elif m == 9:
        puts("September")
    elif m == 10:
        puts("October")
    elif m == 11:
        puts("November")
    else:
        puts("December")


def parse_nums(buf):
    global n1, n2
    i = 0
    vals = 0
    n1 = 0
    n2 = 0
    while buf[i] != 0 and vals < 2:
        while buf[i] == 32:
            i = i + 1
        v = 0
        while buf[i] >= 48 and buf[i] <= 57:
            v = v * 10 + buf[i] - 48
            i = i + 1
        if vals == 0:
            n1 = v
        else:
            n2 = v
        vals = vals + 1
        while buf[i] != 0 and buf[i] != 32:
            i = i + 1


n1 = 0
n2 = 0


def main():
    getargs(argbuf, 63)
    parse_nums(argbuf)
    year = n1
    month = n2
    if year == 0:
        puts("Year month (e.g. 2026 12): ")
        readline(linebuf, 60)
        parse_nums(linebuf)
        year = n1
        month = n2
    if month < 1 or month > 12 or year < 1:
        puts("Usage: CAL year month\n")
        return
    month_name(month)
    putc(32)
    putn(year)
    putc(10)
    puts("Su Mo Tu We Th Fr Sa\n")
    first = weekday(year, month, 1)
    col = 0
    while col < first:
        puts("   ")
        col = col + 1
    day = 1
    last = days_in_month(year, month)
    while day <= last:
        if day < 10:
            putc(32)
        putn(day)
        putc(32)
        col = col + 1
        if col == 7:
            putc(10)
            col = 0
        day = day + 1
    putc(10)
