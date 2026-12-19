# CMDUTIL overlay: COPY/MD/RD/FORMAT.
listbuf = bytearray(576)
filebuf = bytearray(512)
sector = bytearray(512)
# include shell_common.py

def main():
    global pos
    read_scratch_line()
    pos = 0
    skip()
    if line[pos] == 64:
        pos = pos + 1
    parse_token()
    if eq(token, "COPY"):
        cmd_copy()
    elif eq(token, "MD") or eq(token, "MKDIR"):
        cmd_md()
    elif eq(token, "RD") or eq(token, "RMDIR"):
        cmd_rd()
    elif eq(token, "FORMAT"):
        if arg_path(src) and drive_of(src) == 1:
            if format_r() != 0:
                puts("DISK ERROR\n")
        else:
            puts("BAD NAME\n")
