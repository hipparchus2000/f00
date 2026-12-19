# CMDIO overlay: DIR/TYPE/DEL/FREE.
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
    if eq(token, "DIR"):
        cmd_dir()
    elif eq(token, "TYPE"):
        cmd_type()
    elif eq(token, "DEL") or eq(token, "ERASE"):
        cmd_del()
    elif eq(token, "FREE"):
        if arg_path(src):
            print_free(drive_of(src))
        else:
            print_free(getcwd())
