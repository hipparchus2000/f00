# COMMAND shell overlay: prompt/editor/dispatch/batch/run.
listbuf = bytearray(288)
# include shell_common.py

def exec_helper(path):
    i = 0
    while i < 95:
        pset(0x8D00, i, line[i])
        if line[i] == 0:
            i = 95
        i = i + 1
    pset(0x8D00, 95, 0)
    copy_buf(src, path)
    args[0] = 0
    doscall(0xF008, src, args, 0)
    src[0] = 82
    doscall(0xF008, src, args, 0)
    puts("NO FILE\n")

def dispatch():
    global pos, shelldrv
    pos = 0
    skip()
    if line[pos] == 64:
        pos = pos + 1
    if line[pos] == 58:
        return
    parse_token()
    if token[0] == 0:
        return
    if token[1] == 58 and token[2] == 0 and (token[0] == 65 or token[0] == 82):
        d = 0
        if token[0] == 82:
            d = 1
        block[3] = d
        if svc(12) != 0:
            puts("DISK ERROR\n")
        else:
            shelldrv = d
        return
    if eq(token, "HELP"):
        puts("DIR CD MD RD TYPE DEL COPY RUN PATH\nMEM FREE DATE TIME ECHO CLS VER\nHELP QUIT FORMAT R:  TAB completes\n")
    elif eq(token, "DIR") or eq(token, "TYPE") or eq(token, "DEL") or eq(token, "ERASE") or eq(token, "FREE"):
        exec_helper("A:\\CMDIO.F00")
    elif eq(token, "CD") or eq(token, "CHDIR"):
        if arg_path(src) == 0:
            print_prompt()
            putc(10)
        elif svc_path(5, src) != 0:
            puts("NO FILE\n")
    elif eq(token, "MD") or eq(token, "MKDIR") or eq(token, "RD") or eq(token, "RMDIR") or eq(token, "COPY") or eq(token, "FORMAT"):
        exec_helper("A:\\CMDUTIL.F00")
    elif eq(token, "CLS"):
        cls()
        uart_putc(27)
        uart_putc(91)
        uart_putc(50)
        uart_putc(74)
        uart_putc(27)
        uart_putc(91)
        uart_putc(72)
    elif eq(token, "VER"):
        puts("F00 DOS 1.0\n")
    elif eq(token, "QUIT"):
        puts("BYE\n")
        svc(17)
    elif eq(token, "ECHO"):
        skip()
        if line[pos] == 0:
            if sget(1):
                puts("ECHO ON\n")
            else:
                puts("ECHO OFF\n")
        else:
            save = pos
            parse_token()
            if eq(token, "ON"):
                sset(1, 1)
            elif eq(token, "OFF"):
                sset(1, 0)
            else:
                pos = save
                while line[pos] != 0:
                    putc(line[pos])
                    pos = pos + 1
                putc(10)
    elif eq(token, "REM"):
        return
    elif eq(token, "GOTO") or eq(token, "SHIFT"):
        exec_helper("A:\\CMDBAT.F00")
    elif eq(token, "CALL") or eq(token, "RUN"):
        cmd_run()
    elif eq(token, "PATH"):
        skip()
        if line[pos] == 0:
            bank255()
            puts(0x8100)
            putc(10)
        else:
            i = 0
            while line[pos] != 0 and i < 127:
                pset(0x8100, i, line[pos])
                i = i + 1
                pos = pos + 1
            pset(0x8100, i, 0)
    elif eq(token, "MEM"):
        puts("DOS 8K  Program 16K  R: 4MB\n")
    elif eq(token, "DATE"):
        skip()
        if line[pos] == 0:
            if sget(6) == 0:
                puts("SET DATE DD/MM/YYYY\n")
            else:
                put2(sget(6))
                putc(47)
                put2(sget(7))
                putc(47)
                putu(sget(8))
                putc(10)
        else:
            sset(6, parse_num())
            sset(7, parse_num())
            sset(8, parse_num())
    elif eq(token, "TIME"):
        skip()
        if line[pos] == 0:
            put2(sget(9))
            putc(58)
            put2(sget(10))
            putc(58)
            put2(sget(11))
            putc(10)
        else:
            sset(9, parse_num())
            sset(10, parse_num())
            sset(11, parse_num())
    elif eq(token, "PAUSE"):
        puts("Press a key . . .")
        getkey()
        putc(10)
    else:
        pos = 0
        cmd_run()

def main():
    global listmax
    listmax = 16
    if sget(0) != 0xF00D:
        i = 0
        while i < 16:
            sset(i, 0)
            i = i + 1
        sset(0, 0xF00D)
        sset(1, 1)
        sset(2, 1)
        if geometry(1) != 0:
            copy_buf(line, "FORMAT R:")
            exec_helper("A:\\CMDUTIL.F00")
    if sget(12):
        sset(12, 0)
        read_scratch_line()
        dispatch()
    while 1:
        if sget(3) > 0:
            line[0] = 0
            exec_helper("A:\\CMDBAT.F00")
            sset(3, 0)
        elif sget(2):
            sset(2, 0)
            copy_buf(src, "A:\\AUTOEXEC.BAT")
            args[0] = 0
            if stat_path(src) == 0:
                batch_start()
        else:
            print_prompt()
            read_line()
            hist_add()
            dispatch()
