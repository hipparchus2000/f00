# CMDBAT overlay: batch next-line, GOTO, SHIFT.
filebuf = bytearray(512)
# include shell_common.py

def main():
    global pos
    read_scratch_line()
    pos = 0
    skip()
    if line[pos] == 64:
        pos = pos + 1
    parse_token()
    if eq(token, "GOTO"):
        cmd_goto()
    elif eq(token, "SHIFT"):
        cmd_shift()
    else:
        batch_next()
