#!/usr/bin/env python3
"""Generate dos/dos.f00, dos/boot.f00, dos/boot_tang.f00,
vhdl-implementation/tang/f00_boot_init.vhd and dos/README.md.

boot.f00 is the simulator placement (org 0x6000, buffers 0x2000);
boot_tang.f00 is the same boot ROM at the Tang hardware placement
(org 0x2000, buffers 0x2800), and f00_boot_init.vhd is its sparse
BSRAM-init image (stub at 0x0000 plus the boot_tang words) for
the Tang bitstream source.

The DOS and boot ROM are f00 assembly (canonical encoding, see
tools/f00_golden.py).  This generator exists because the assembly is
long and repetitive: it provides readable helper macros (far
jumps/calls, stack push/pop, compares, variable and MMIO access),
packs strings two bytes per word, builds the UK PS/2 translation
tables, and lays out the data segment deterministically.  The
generated .f00 files are checked in; rerunning this script must
reproduce them byte for byte.

Register convention (DOS and boot ROM):
    R0        console address 0x7FF9 (also the loaded-program R0)
    R1, R2    argument / result
    R10-R24   routine locals (clobbers documented per routine)
    R25       UART address 0x7FFF (DOS only)
    R26, R27  scratch, never live across a macro
    R28       software stack pointer (grows up, DOS only)
    R29       jump/call target, R30 return address

Calls: LOADIMM R30,ret / LOADIMM R29,target / JUMPABS R29.
Any routine that itself makes a call pushes R30 on entry and pops
it before returning.  Conditional jumps are +-512 words, so
conditional branches and calls are emitted as markers
(jz_far/jnz_far/jc_far/jnc_far, call, jmp) and resolved to the
near JUMPRIMM form when the target is within +-512 words, else
a far trampoline through R29.

ISA reminders (destination is operand2):
    LOAD Ra,Rb   Rb = Mem[Ra]        STORE Ra,Rb  Mem[Rb] = Ra
    ADD  Ra,Rb   Rb = Ra + Rb        SUB   Ra,Rb  Rb = Ra - Rb
    SUB sets C on borrow (Ra < Rb) and Z on equality, so
    "LOADIMM R26,n / SUB Rx,R26" compares Rx against n.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# MMIO contract (see documentation/DOS.md)
SD_CTRL = 0x7FF0      # W 1 INIT 2 READ 4 WRITE; R bit0 ready bit1 busy bit2 error
SD_LBA_LO = 0x7FF1
SD_LBA_HI = 0x7FF2
SD_DATA_PTR = 0x7FF3
SD_DATA_BYTE = 0x7FF4  # auto-increments DATA_PTR
SD_ERROR = 0x7FF5
UART_STATUS = 0x7FF6   # bit0 RX valid
SD_ID = 0x7FF7
BANK = 0x7FF8          # PSRAM bank
CONSOLE = 0x7FF9       # W putc, R getc (DOS reads KB_DATA/UART instead)
SCR_CURSOR = 0x7FFA
SCR_CTRL = 0x7FFB      # W 1 clear, 2 scroll
KB_DATA = 0x7FFC       # R pop PS/2 set-2 scancode, 0 = none
KB_STATUS = 0x7FFD     # bit0 ready
SCR_ATTR = 0x7FFE
UART = 0x7FFF


class Asm:
    """Assembly emitter with helper macros."""

    def __init__(self):
        self.items = []          # strings, or branch/call markers
        self._uniq = 0

    def uniq(self, prefix):
        self._uniq += 1
        return "%s_%d" % (prefix, self._uniq)

    def raw(self, text=""):
        self.items.append(text)

    def comment(self, text):
        for line in text.splitlines():
            self.items.append("; " + line if line else ";")

    def emit(self, instr, comment=None):
        line = "        " + instr
        if comment:
            line = "%-34s; %s" % (line, comment)
        self.items.append(line)

    def label(self, name, comment=None):
        line = name + ":"
        if comment:
            line = "%-34s; %s" % (line, comment)
        self.items.append(line)

    # ---- basic macros -------------------------------------------------
    def li(self, reg, value, comment=None):
        self.emit("LOADIMM %s,%s" % (reg, value), comment)

    def mov(self, src, dst, comment=None):
        self.emit("MOVE %s,%s" % (src, dst), comment)

    def inc(self, reg):
        if reg == "R27":
            self.li("R26", 1)
            self.emit("ADD R26,R27")
        else:
            self.li("R27", 1)
            self.emit("ADD R27,%s" % reg)

    def dec(self, reg):
        # Flags describe the old value: Z if it was 1, C if it was 0.
        if reg == "R27":
            self.li("R26", 1)
            self.emit("SUB R27,R26")
            self.mov("R26", "R27")
        else:
            self.li("R27", 1)
            self.emit("SUB %s,R27" % reg)
            self.mov("R27", reg)

    def addi(self, reg, imm):
        self.li("R27", imm)
        self.emit("ADD R27,%s" % reg)

    def subi(self, reg, imm):
        self.li("R27", imm)
        self.emit("SUB %s,R27" % reg)
        self.mov("R27", reg)

    def cmpi(self, reg, imm):
        """Compare reg with imm: Z if equal, C if reg < imm."""
        self.li("R26", imm)
        self.emit("SUB %s,R26" % reg)

    def cmpr(self, a, b):
        """Compare a with b: Z if equal, C if a < b.  Neither may be R26."""
        self.mov(b, "R26")
        self.emit("SUB %s,R26" % a)

    def tst(self, reg):
        self.cmpi(reg, 0)

    def andi(self, reg, mask):
        self.li("R26", mask)
        self.emit("AND R26,%s" % reg)

    def ori(self, reg, bits):
        self.li("R26", bits)
        self.emit("OR R26,%s" % reg)

    def shr(self, reg, n):
        for _ in range(n):
            self.emit("SHIFTR %s,%s" % (reg, reg))

    def shl(self, reg, n):
        for _ in range(n):
            self.emit("SHIFTL %s,%s" % (reg, reg))

    def jmp(self, target, comment=None):
        self.items.append(("jmp", target, comment))

    def call(self, target, comment=None):
        ret = self.uniq("RET")
        self.items.append(("call", target, ret,
                           comment or ("call " + target)))
        self.label(ret)

    def ret(self):
        self.emit("JUMPABS R30", "return")

    # Near conditional jumps: local labels only (assembler range-checks).
    def jz(self, target):
        self.emit("JUMPRIMMZ %s" % target)

    def jc(self, target):
        self.emit("JUMPRIMMC %s" % target)

    def jnear(self, target):
        self.emit("JUMPRIMM %s" % target)

    # Conditional jumps: emitted as markers and resolved by
    # render() to the near form when the target is within the
    # +-512-word JUMPRIMM range, else a far trampoline.
    def _far(self, cond_op, target, invert):
        kind = {("JUMPRIMMZ", False): "jz", ("JUMPRIMMZ", True): "jnz",
                ("JUMPRIMMC", False): "jc",
                ("JUMPRIMMC", True): "jnc"}[(cond_op, invert)]
        self.items.append(("branch", kind, target,
                           self.uniq("SKIP"), self.uniq("FAR")))

    def jz_far(self, target):
        self._far("JUMPRIMMZ", target, invert=False)

    def jnz_far(self, target):
        self._far("JUMPRIMMZ", target, invert=True)

    def jc_far(self, target):
        self._far("JUMPRIMMC", target, invert=False)

    def jnc_far(self, target):
        self._far("JUMPRIMMC", target, invert=True)

    # Software stack at R28, grows up.
    def push(self, reg):
        self.emit("STORE %s,R28" % reg, "push %s" % reg)
        self.inc("R28")

    def pop(self, reg):
        self.dec("R28")
        self.emit("LOAD R28,%s" % reg, "pop %s" % reg)

    # Variables in the data segment.
    def ldvar(self, reg, name):
        self.li("R26", name)
        self.emit("LOAD R26,%s" % reg)

    def stvar(self, reg, name):
        assert reg != "R26"
        self.li("R26", name)
        self.emit("STORE %s,R26" % reg)

    def ldvar_off(self, reg, base, off):
        self.li("R26", "%s+%d" % (base, off))
        self.emit("LOAD R26,%s" % reg)

    def stvar_off(self, reg, base, off):
        assert reg != "R26"
        self.li("R26", "%s+%d" % (base, off))
        self.emit("STORE %s,R26" % reg)

    # MMIO.
    def mmio_r(self, addr, reg):
        self.li("R26", addr)
        self.emit("LOAD R26,%s" % reg)

    def mmio_w(self, addr, reg):
        assert reg != "R26"
        self.li("R26", addr)
        self.emit("STORE %s,R26" % reg)

    def mmio_wi(self, addr, imm):
        self.li("R26", addr)
        self.li("R27", imm)
        self.emit("STORE R27,R26")

    def upper(self, reg):
        """Uppercase reg in place if it is a-z."""
        skip = self.uniq("UPR")
        self.cmpi(reg, 97)
        self.jc(skip)            # below 'a'
        self.cmpi(reg, 123)
        self.jnc_far(skip)       # above 'z' (far form: skip is near,
        # but JUMPRIMMC cannot be inverted directly)
        self.subi(reg, 32)
        self.label(skip)

    # Near/far sizes per marker kind: (near words, far words).
    _SIZES = {"jz": (1, 5), "jc": (1, 5), "jnz": (3, 4), "jnc": (3, 4),
              "jmp": (1, 3), "call": (3, 5)}

    def _marker_kind(self, item):
        return item[1] if item[0] == "branch" else item[0]

    def render(self):
        """Resolve branch/call markers to near or far form.

        Sizes only ever grow (near -> far) as label addresses move,
        so iterating to a fixed point terminates.  The generated
        assembly is plain readable code either way.
        """
        import re as _re
        sizes = {}
        for i, item in enumerate(self.items):
            if isinstance(item, tuple):
                sizes[i] = self._SIZES[self._marker_kind(item)][0]
        for _ in range(50):
            labels = {}
            pcs = {}
            pc = 0
            for i, item in enumerate(self.items):
                if isinstance(item, tuple):
                    pcs[i] = pc
                    pc += sizes[i]
                    continue
                line = item.strip()
                m = _re.match(r"([A-Za-z_]\w*):", line)
                if m:
                    labels[m.group(1)] = pc
                    line = line[m.end():].strip()
                    if not line or line.startswith(";"):
                        continue
                if not line or line.startswith(";"):
                    continue
                op = line.split()[0].upper()
                if op == "CODEORG":
                    pc = int(line.split()[1], 0)
                elif op in ("DATAORG", "WORD"):
                    pass
                elif op == "LOADIMM":
                    pc += 2
                else:
                    pc += 1
            changed = False
            for i, item in enumerate(self.items):
                if not isinstance(item, tuple):
                    continue
                kind = self._marker_kind(item)
                near, far = self._SIZES[kind]
                if sizes[i] == far:
                    continue
                target = labels.get(item[2] if kind in
                                    ("jz", "jc", "jnz", "jnc")
                                    else item[1])
                if target is None:
                    sizes[i] = far
                    changed = True
                    continue
                # Offset of the JUMPRIMM* instruction in near form.
                at = pcs[i] + (1 if kind in ("jnz", "jnc") else
                               2 if kind == "call" else 0)
                if not -512 <= target - at <= 511:
                    sizes[i] = far
                    changed = True
            if not changed:
                break
        out = []
        for i, item in enumerate(self.items):
            if not isinstance(item, tuple):
                out.append(item)
                continue
            kind = self._marker_kind(item)
            far = sizes[i] == self._SIZES[kind][1]
            if item[0] == "jmp":
                _, target, comment = item
                if far:
                    out.append("        LOADIMM R29,%s%s" % (
                        target, "  ; " + comment if comment else ""))
                    out.append("        JUMPABS R29")
                else:
                    out.append("        JUMPRIMM %s%s" % (
                        target, "  ; " + comment if comment else ""))
            elif item[0] == "call":
                _, target, ret, comment = item
                out.append("%-34s; %s" % ("        LOADIMM R30," + ret,
                                           comment))
                if far:
                    out.append("        LOADIMM R29,%s" % target)
                    out.append("        JUMPABS R29")
                else:
                    out.append("        JUMPRIMM %s" % target)
            else:
                _, _, target, skip, farlab = item
                cond = "JUMPRIMMZ" if kind in ("jz", "jnz") \
                    else "JUMPRIMMC"
                if kind in ("jz", "jc"):
                    if far:
                        out.append("        %s %s" % (cond, farlab))
                        out.append("        JUMPRIMM %s" % skip)
                        out.append(farlab + ":")
                        out.append("        LOADIMM R29,%s" % target)
                        out.append("        JUMPABS R29")
                        out.append(skip + ":")
                    else:
                        out.append("        %s %s" % (cond, target))
                else:
                    out.append("        %s %s" % (cond, skip))
                    if far:
                        out.append("        LOADIMM R29,%s" % target)
                        out.append("        JUMPABS R29")
                    else:
                        out.append("        JUMPRIMM %s" % target)
                    out.append(skip + ":")
        return "\n".join(out) + "\n"


class Data:
    """Data-segment builder.

    Emits the CODEORG/DATAORG dance the assembler needs: CODEORG
    before a label makes the label value the data address, WORD
    writes through the DATAORG pointer.  Reserved buffers emit no
    WORDs (sparse zero space in the image); a DATAORG resyncs the
    pointer before the next emitted word.
    """

    def __init__(self, base):
        self.base = base
        self.addr = base
        self.lines = []
        self._need_dataorg = True
        self.items = []          # (label, addr, size)

    def _sync(self):
        if self._need_dataorg:
            self.lines.append("DATAORG %d" % self.addr)
            self._need_dataorg = False

    def words(self, label, values, comment=None):
        self._sync()
        self.lines.append("CODEORG %d" % self.addr)
        first = True
        for v in values:
            line = "%s: WORD %d" % (label, v) if first else "        WORD %d" % v
            if first and comment:
                line = "%-34s; %s" % (line, comment)
            self.lines.append(line)
            first = False
        self.items.append((label, self.addr, len(values)))
        self.addr += len(values)

    def string(self, label, text):
        """Zero-terminated string packed two bytes per word, LE."""
        bs = [ord(c) for c in text] + [0]
        if len(bs) % 2:
            bs.append(0)
        vals = [bs[i] | (bs[i + 1] << 8) for i in range(0, len(bs), 2)]
        self.words(label, vals, "packed string %r" % text)

    def packed_bytes(self, label, bs, comment=None):
        bs = list(bs)
        if len(bs) % 2:
            bs.append(0)
        vals = [bs[i] | (bs[i + 1] << 8) for i in range(0, len(bs), 2)]
        self.words(label, vals, comment)

    def var(self, label, init=0, comment=None):
        self.words(label, [init], comment)

    def reserve(self, label, size, comment=None):
        self.lines.append("CODEORG %d" % self.addr)
        line = label + ":"
        note = "reserved %d words" % size
        if comment:
            note = comment + "; " + note
        self.lines.append("%-34s; %s" % (line, note))
        self.items.append((label, self.addr, size))
        self.addr += size
        self._need_dataorg = True


def pack_table(mapping, size):
    """PS/2 scancode -> ASCII table as a byte list."""
    table = [0] * size
    for code, ch in mapping.items():
        table[code] = ord(ch)
    return table


# UK PS/2 set-2 layout.  Shift-2 is '"', shift-' is '@', the 0x5D key
# is '#/~' and the extra UK key 0x61 is '\\/|'.  Shift-3 is the pound
# sign on a UK board; ASCII has no pound sign, so it maps to '#'.
KB_NORMAL = {
    0x0E: "`", 0x15: "q", 0x16: "1", 0x1A: "z", 0x1B: "s", 0x1C: "a",
    0x1D: "w", 0x1E: "2", 0x21: "c", 0x22: "x", 0x23: "d", 0x24: "e",
    0x25: "4", 0x26: "3", 0x29: " ", 0x2A: "v", 0x2B: "f", 0x2C: "t",
    0x2D: "r", 0x2E: "5", 0x31: "n", 0x32: "b", 0x33: "h", 0x34: "g",
    0x35: "y", 0x36: "6", 0x3A: "m", 0x3B: "j", 0x3C: "u", 0x3D: "7",
    0x3E: "8", 0x41: ",", 0x42: "k", 0x43: "i", 0x44: "o", 0x45: "0",
    0x46: "9", 0x49: ".", 0x4A: "/", 0x4B: "l", 0x4C: ";", 0x4D: "p",
    0x4E: "-", 0x52: "'", 0x54: "[", 0x55: "=", 0x5B: "]", 0x5D: "#",
    0x61: "\\",
}
KB_SHIFTED = {
    0x0E: "~", 0x15: "Q", 0x16: "!", 0x1A: "Z", 0x1B: "S", 0x1C: "A",
    0x1D: "W", 0x1E: '"', 0x21: "C", 0x22: "X", 0x23: "D", 0x24: "E",
    0x25: "$", 0x26: "#", 0x29: " ", 0x2A: "V", 0x2B: "F", 0x2C: "T",
    0x2D: "R", 0x2E: "%", 0x31: "N", 0x32: "B", 0x33: "H", 0x34: "G",
    0x35: "Y", 0x36: "^", 0x3A: "M", 0x3B: "J", 0x3C: "U", 0x3D: "&",
    0x3E: "*", 0x41: "<", 0x42: "K", 0x43: "I", 0x44: "O", 0x45: ")",
    0x46: "(", 0x49: ">", 0x4A: "?", 0x4B: "L", 0x4C: ":", 0x4D: "P",
    0x4E: "_", 0x52: "@", 0x54: "{", 0x55: "+", 0x5B: "}", 0x5D: "~",
    0x61: "|",
}
KB_TABLE_SIZE = 0x67     # up to and including backspace 0x66

# Drive-parameter block offsets (16 words per drive, plus a current copy).
DP_FAT_LO, DP_FAT_HI = 0, 1
DP_ROOT_LO, DP_ROOT_HI = 2, 3
DP_DATA_LO, DP_DATA_HI = 4, 5
DP_ROOT_SECS, DP_SPC, DP_FATSZ, DP_NFATS = 6, 7, 8, 9
DP_VALID, DP_TOT_LO, DP_TOT_HI, DP_MAXCLUS = 10, 11, 12, 13


# ----------------------------------------------------------------------
# DOS
# ----------------------------------------------------------------------

DOS_CODE_ORG = 0x0000
DOS_DATA_ORG = 0x1C40
DOS_DATA_END = 0x2000

DOS_VARS = [
    "CURDRV",
    # per-drive parameter blocks and the current-drive copy
    "DP_A", "DP_A_1", "DP_A_2", "DP_A_3", "DP_A_4", "DP_A_5", "DP_A_6",
    "DP_A_7", "DP_A_8", "DP_A_9", "DP_A_10", "DP_A_11", "DP_A_12",
    "DP_A_13", "DP_A_14", "DP_A_15",
    "DP_R", "DP_R_1", "DP_R_2", "DP_R_3", "DP_R_4", "DP_R_5", "DP_R_6",
    "DP_R_7", "DP_R_8", "DP_R_9", "DP_R_10", "DP_R_11", "DP_R_12",
    "DP_R_13", "DP_R_14", "DP_R_15",
    "CUR", "CUR_1", "CUR_2", "CUR_3", "CUR_4", "CUR_5", "CUR_6",
    "CUR_7", "CUR_8", "CUR_9", "CUR_10", "CUR_11", "CUR_12",
    "CUR_13", "CUR_14", "CUR_15",
    # sector layer arguments
    "S_DRV", "S_LBA_LO", "S_LBA_HI", "S_BUF",
    # FAT sector cache (BUF)
    "FAT_CACHE_VALID", "FAT_CACHE_DRV", "FAT_CACHE_LO", "FAT_CACHE_HI",
    "FAT_SEC_OFF",
    # found-file record
    "F_FOUND", "F_CLUS", "F_SIZE_LO", "F_SIZE_HI",
    "F_DIRSEC_LO", "F_DIRSEC_HI", "F_DIROFF",
    # copy state
    "SRC_DRV", "DST_DRV", "SRC_CLUS",
    "DST_DIRSEC_LO", "DST_DIRSEC_HI", "DST_DIROFF",
    "DST_FIRST", "SRC_SIZE_LO", "SRC_SIZE_HI", "CREATE_ATTR",
    "DST_PREV", "DST_SIC", "FAT_IO",
    # byte-stream reader
    "RD_CLUS", "RD_SIC", "RD_OFF", "RD_REM_LO", "RD_REM_HI",
    # directory scan
    "DIR_SEC_LO", "DIR_SEC_HI", "DIR_LEFT", "DIR_OFF",
    # parser / keyboard
    "PARSE_PTR", "NAME_DRV", "NAME_DEFEXT", "LINE_LEN",
    "SHIFT", "CAPS", "KB_EXT", "KB_BREAK",
    # mount / format / misc
    "MOUNT_DRV", "FREE_CLUS", "ALLOC_CLUS", "SETFAT_CLUS", "SETFAT_VAL",
    "DEC_LO", "DEC_HI", "H_ENTRY", "H_CODEW", "H_DATA", "H_DATAW",
    "T1", "T2", "T3", "T4", "T5", "T6", "T7", "T8",
    # DOS API / keyboard extensions
    "CTRL", "GK_NB", "API_FN", "API_A2", "API_A3", "API_A4",
    "API_RET", "API_COUNT", "WR_SRC", "WR_LEN", "WR_POS",
]


def build_dos_data():
    d = Data(DOS_DATA_ORG)
    d.string("MSG_BANNER", "F00 DOS 1.0\n")
    d.string("MSG_PROMPT", "A> ")
    d.string("MSG_HELP",
             "DIR CD MD RD TYPE DEL COPY RUN\n"
             "PATH MEM FREE DATE TIME ECHO\n"
             "CLS VER HELP QUIT FORMAT R:\n")
    d.string("MSG_VER", "F00 DOS 1.0\n")
    d.string("MSG_BYE", "BYE\n")
    d.string("MSG_NOFILE", "NO FILE\n")
    d.string("MSG_DISKERR", "DISK ERROR\n")
    d.string("MSG_BADPROG", "BAD PROGRAM\n")
    d.string("MSG_BADNAME", "BAD NAME\n")
    d.string("MSG_EXISTS", "EXISTS\n")
    d.string("MSG_NOSPACE", "NO SPACE\n")
    d.string("MSG_TRAP", "TRAP ERROR\n")
    d.string("MSG_FORMAT_ONLY", "FORMAT R: ONLY\n")
    for name in ("HELP", "DIR", "RUN", "TYPE", "DEL", "COPY",
                 "FORMAT", "CLS", "VER", "QUIT"):
        d.string("S_" + name, name)  # not CMD_*: handler labels
    pow10 = []
    for p in (1000000000, 100000000, 10000000, 1000000, 100000,
              10000, 1000, 100, 10, 1):
        pow10 += [p & 0xFFFF, (p >> 16) & 0xFFFF]
    d.words("POW10", pow10, "powers of ten, lo/hi pairs")
    d.packed_bytes("KB_TABLE", pack_table(KB_NORMAL, KB_TABLE_SIZE),
                   "PS/2 set-2 UK layout, unshifted, packed")
    d.packed_bytes("KB_SPECIAL", [0x75,0x72,0x74,0x6B,0x6C,0x69,0x7D,0x79,0x71],
                   "E0 special codes -> 256+index")
    d.string("KB_SHIFT_MAP", "`~1!2\"3#4$5%6^7&8*9(0)-_=+[{]}\\|;:'@,.<>/?")
    # Variables: zeroed at START, so a trimmed DOS.SYS image or
    # garbage RAM cannot leave stale state behind.
    d.reserve("VARS_START", 0, "variable area start (zeroed at boot)")
    for v in DOS_VARS:
        d.var(v)
    d.reserve("VARS_END", 0, "variable area end")
    d.reserve("LINE", 80, "command line, byte per word")
    d.reserve("ARGS", 48, "program arguments, byte per word")
    d.reserve("TOKEN", 16, "command token, byte per word")
    d.reserve("NAME11", 11, "8.3 name, 11 bytes, space padded")
    d.reserve("BUF", 256, "sector buffer, packed byte pairs")
    d.reserve("STACK", 44, "DOS software stack (R28, grows up)")
    d.reserve("TRAPSTACK", 24, "trap stack (SR1)")
    return d


def build_dos():
    data = build_dos_data()
    a = Asm()
    a.comment("dos.f00 - f00 DOS.  GENERATED by dos/gen_dos.py; do not edit.")
    a.comment("Code below DOS_DATA_ORG, data to 0x1FFF.  See dos/README.md")
    a.comment("for commands, the program contract and honest limits.")
    a.raw()
    a.comment("---- data segment (strings/tables packed, buffers reserved) ----")
    for line in data.lines:
        a.raw(line)
    a.raw()
    a.comment("---- code ----")
    a.raw("CODEORG %d" % DOS_CODE_ORG)

    # ---- START -------------------------------------------------------
    a.raw()
    a.comment("START: cold entry from the boot ROM (jump to 0x0000).")
    a.label("START")
    a.li("R0", CONSOLE, "R0 = console")
    a.li("R25", UART, "R25 = UART")
    a.li("R28", "STACK", "software stack")
    a.li("R26", "TRAPSTACK")
    a.emit("SUPERSWAP SR1,R26", "SR1 = trap stack")
    a.li("R26", "TRAP_HANDLER")
    a.emit("SUPERSWAP SR2,R26", "SR2 = trap handler")
    a.mmio_wi(SCR_CTRL, 1)
    a.mmio_wi(KB_DATA, 0)        # clear keyboard queue
    # Zero the variable area.
    a.li("R10", "VARS_START")
    a.li("R11", "VARS_END")
    a.li("R12", 0)
    a.label("START_ZERO")
    a.cmpr("R10", "R11")
    a.jnc_far("START_ZEROED")
    a.emit("STORE R12,R10")
    a.inc("R10")
    a.jnear("START_ZERO")
    a.label("START_ZEROED")
    a.li("R10", "MSG_BANNER")
    a.call("PUTS")
    # Mount A: (SD).  Failure is reported but R: still works.
    a.call("SD_INIT")
    a.tst("R1")
    a.jnz_far("START_A_BAD")
    a.li("R10", 0)
    a.call("MOUNT")
    a.tst("R1")
    a.jz_far("START_R")
    a.label("START_A_BAD")
    a.li("R10", "MSG_DISKERR")
    a.call("PUTS")
    # Check R: (PSRAM RAM disk); auto-format if no BPB signature.
    a.label("START_R")
    a.li("R10", 1)
    a.stvar("R10", "S_DRV")
    a.li("R10", 0)
    a.stvar("R10", "S_LBA_LO")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("START_FORMAT_R")
    a.li("R10", 510)
    a.call("BUF_BYTE")
    a.cmpi("R1", 0x55)
    a.jnz_far("START_FORMAT_R")
    a.li("R10", 511)
    a.call("BUF_BYTE")
    a.cmpi("R1", 0xAA)
    a.jnz_far("START_FORMAT_R")
    a.li("R10", 1)
    a.call("MOUNT")
    a.tst("R1")
    a.jz_far("PROMPT")
    a.label("START_FORMAT_R")
    a.call("FORMAT_R")
    a.jmp("PROMPT")

    # ---- PROMPT / line editor ---------------------------------------
    a.raw()
    a.comment("PROMPT: reset DOS registers (a loaded program may have")
    a.comment("clobbered them), select A:, print prompt, read a line.")
    a.label("PROMPT")
    a.li("R0", CONSOLE)
    a.li("R25", UART)
    a.li("R28", "STACK")
    a.li("R26", "TRAPSTACK")
    a.emit("SUPERSWAP SR1,R26")
    a.li("R26", "TRAP_HANDLER")
    a.emit("SUPERSWAP SR2,R26")
    a.li("R10", 0)
    a.call("SET_DRIVE")
    a.li("R10", "MSG_PROMPT")
    a.call("PUTS")
    a.call("READ_LINE")
    a.jmp("DISPATCH")

    a.raw()
    a.comment("ERR_PROMPT: R10 = packed message; print it, back to prompt.")
    a.comment("Reached by jump, never returns (stack resets at PROMPT).")
    a.label("ERR_PROMPT")
    a.call("PUTS")
    a.jmp("PROMPT")

    a.raw()
    a.comment("READ_LINE: echoing line editor into LINE, zero-terminated.")
    a.comment("Backspace deletes, tab becomes space, other controls ignored.")
    a.label("READ_LINE")
    a.push("R30")
    a.li("R10", 0)
    a.stvar("R10", "LINE_LEN")
    a.label("RL_LOOP")
    a.call("GETKEY")             # R1 = ASCII
    a.cmpi("R1", 13)
    a.jz_far("RL_DONE")
    a.cmpi("R1", 10)
    a.jz_far("RL_DONE")
    a.cmpi("R1", 8)
    a.jz_far("RL_BS")
    a.cmpi("R1", 127)
    a.jz_far("RL_BS")
    a.cmpi("R1", 9)
    a.jnz_far("RL_NOT_TAB")
    a.li("R1", 32)
    a.label("RL_NOT_TAB")
    a.cmpi("R1", 256)
    a.jnc_far("RL_LOOP")         # ignore special keys
    a.cmpi("R1", 32)
    a.jc_far("RL_LOOP")          # ignore other control chars
    a.ldvar("R10", "LINE_LEN")
    a.cmpi("R10", 79)
    a.jnc_far("RL_LOOP")         # line full
    a.li("R11", "LINE")
    a.emit("ADD R10,R11")        # R11 = LINE + len
    a.emit("STORE R1,R11")
    a.inc("R10")
    a.stvar("R10", "LINE_LEN")
    a.call("PUTC")               # echo (R1 preserved by PUTC)
    a.jnear("RL_LOOP")
    a.label("RL_BS")
    a.ldvar("R10", "LINE_LEN")
    a.tst("R10")
    a.jz_far("RL_LOOP")
    a.dec("R10")
    a.stvar("R10", "LINE_LEN")
    a.li("R1", 8)
    a.call("PUTC")
    a.li("R1", 32)
    a.call("PUTC")
    a.li("R1", 8)
    a.call("PUTC")
    a.jnear("RL_LOOP")
    a.label("RL_DONE")
    a.li("R1", 10)
    a.call("PUTC")
    a.ldvar("R10", "LINE_LEN")
    a.li("R11", "LINE")
    a.emit("ADD R10,R11")
    a.li("R12", 0)
    a.emit("STORE R12,R11", "zero-terminate")
    a.pop("R30")
    a.ret()

    # ---- dispatch ----------------------------------------------------
    a.raw()
    a.comment("DISPATCH: first token is a command, or a bare program name.")
    a.label("DISPATCH")
    a.li("R10", "LINE")
    a.stvar("R10", "PARSE_PTR")
    a.call("PARSE_TOKEN")        # TOKEN = first word, uppercased
    a.li("R10", "TOKEN")
    a.emit("LOAD R10,R11")
    a.tst("R11")
    a.jz_far("PROMPT")           # empty line
    for cmd, target in (("HELP", "CMD_HELP"), ("DIR", "CMD_DIR"),
                        ("RUN", "CMD_RUN"), ("TYPE", "CMD_TYPE"),
                        ("DEL", "CMD_DEL"), ("COPY", "CMD_COPY"),
                        ("FORMAT", "CMD_FORMAT"), ("CLS", "CMD_CLS"),
                        ("VER", "CMD_VER"), ("QUIT", "CMD_QUIT")):
        a.li("R10", "TOKEN")
        a.li("R11", "S_" + cmd)
        a.call("STRCMP_TOKEN")
        a.tst("R1")
        a.jnz_far(target)
    # Bare name: reparse the whole line as a filename and run it.
    a.li("R10", "LINE")
    a.stvar("R10", "PARSE_PTR")
    a.jmp("RUN_BARE")

    a.label("CMD_HELP")
    a.li("R10", "MSG_HELP")
    a.call("PUTS")
    a.jmp("PROMPT")
    a.label("CMD_VER")
    a.li("R10", "MSG_VER")
    a.call("PUTS")
    a.jmp("PROMPT")
    a.label("CMD_CLS")
    a.mmio_wi(SCR_CTRL, 1)
    for ch in (27, 91, 50, 74, 27, 91, 72):   # ESC[2J ESC[H to UART
        a.li("R1", ch)
        a.emit("STORE R1,R25")
    a.jmp("PROMPT")
    a.label("CMD_QUIT")
    a.li("R10", "MSG_BYE")
    a.call("PUTS")
    a.label("HALT")
    a.emit("JUMPRIMM HALT", "halt: self-jump")

    a.raw()
    a.comment("CMD_DIR: DIR [A:|R:]")
    a.label("CMD_DIR")
    a.call("PARSE_DRIVE_ARG")    # R1 = drive, or 2 = bad argument
    a.cmpi("R1", 2)
    a.jz_far("BAD_NAME_ERR")
    a.mov("R1", "R10")
    a.call("SET_DRIVE")
    a.call("CHECK_CUR_VALID")
    a.call("DIR_LIST")
    a.jmp("PROMPT")

    a.raw()
    a.comment("CMD_FORMAT: FORMAT R: only; A: is never formatted.")
    a.label("CMD_FORMAT")
    a.call("PARSE_DRIVE_ARG")
    a.cmpi("R1", 1)
    a.jnz_far("FORMAT_ONLY_ERR")
    a.call("FORMAT_R")
    a.tst("R1")
    a.jnz_far("DISK_ERR")
    a.jmp("PROMPT")
    a.label("FORMAT_ONLY_ERR")
    a.li("R10", "MSG_FORMAT_ONLY")
    a.jmp("ERR_PROMPT")
    a.label("BAD_NAME_ERR")
    a.li("R10", "MSG_BADNAME")
    a.jmp("ERR_PROMPT")
    a.label("DISK_ERR")
    a.li("R10", "MSG_DISKERR")
    a.jmp("ERR_PROMPT")
    a.label("NO_FILE_ERR")
    a.li("R10", "MSG_NOFILE")
    a.jmp("ERR_PROMPT")

    # ---- console output ---------------------------------------------
    a.raw()
    a.comment("PUTC: R1 = char; write to screen (R0) and UART mirror (R25).")
    a.comment("LF becomes CR+LF on both.  Preserves R1; clobbers R26 only.")
    a.label("PUTC")
    a.cmpi("R1", 10)
    a.jnz_far("PUTC_RAW")
    a.li("R26", 13)
    a.emit("STORE R26,R0")
    a.emit("STORE R26,R25")
    a.label("PUTC_RAW")
    a.emit("STORE R1,R0")
    a.emit("STORE R1,R25")
    a.ret()

    a.raw()
    a.comment("PUTS: R10 = packed zero-terminated string.  Clobbers R1,R10-R12.")
    a.label("PUTS")
    a.push("R30")
    a.label("PUTS_LOOP")
    a.emit("LOAD R10,R11", "R11 = packed word")
    a.mov("R11", "R12")
    a.andi("R12", 255)
    a.tst("R12")
    a.jz_far("PUTS_DONE")
    a.mov("R12", "R1")
    a.call("PUTC")
    a.mov("R11", "R12")
    a.shr("R12", 8)
    a.tst("R12")
    a.jz_far("PUTS_DONE")
    a.mov("R12", "R1")
    a.call("PUTC")
    a.inc("R10")
    a.jnear("PUTS_LOOP")
    a.label("PUTS_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("PUTDEC32: print DEC_LO/DEC_HI as unsigned decimal.")
    a.comment("Repeated subtraction of powers of ten.  Clobbers R1,R10-R19.")
    a.label("PUTDEC32")
    a.push("R30")
    a.ldvar("R12", "DEC_LO")
    a.ldvar("R13", "DEC_HI")
    a.li("R16", "POW10")
    a.li("R17", 10, "ten powers")
    a.li("R18", 0, "started flag")
    a.label("PD_POWER")
    a.emit("LOAD R16,R14", "power lo")
    a.inc("R16")
    a.emit("LOAD R16,R15", "power hi")
    a.inc("R16")
    a.li("R19", 0, "digit")
    a.label("PD_SUB")
    # if value < power, done subtracting
    a.cmpr("R13", "R15")
    a.jc_far("PD_DIGIT")         # hi below: value < power
    a.jnz_far("PD_DO_SUB")       # hi above: value >= power
    a.cmpr("R12", "R14")
    a.jc_far("PD_DIGIT")
    a.label("PD_DO_SUB")
    # value -= power (32-bit, borrow into hi)
    a.mov("R14", "R26")
    a.emit("SUB R12,R26")        # R26 = lo - power_lo, C = borrow
    a.mov("R26", "R12")
    a.jnc_far("PD_NO_BORROW")
    a.dec("R13")
    a.label("PD_NO_BORROW")
    a.mov("R15", "R26")
    a.emit("SUB R13,R26")
    a.mov("R26", "R13")
    a.inc("R19")
    a.jnear("PD_SUB")
    a.label("PD_DIGIT")
    a.tst("R19")
    a.jnz_far("PD_PRINT")
    a.tst("R18")
    a.jnz_far("PD_PRINT")
    a.cmpi("R17", 1)
    a.jnz_far("PD_NEXT")         # suppress leading zeros, but print 0
    a.label("PD_PRINT")
    a.li("R18", 1)
    a.mov("R19", "R1")
    a.addi("R1", 48)
    a.push("R12")
    a.push("R13")
    a.push("R16")
    a.push("R17")
    a.push("R18")
    a.call("PUTC")
    a.pop("R18")
    a.pop("R17")
    a.pop("R16")
    a.pop("R13")
    a.pop("R12")
    a.label("PD_NEXT")
    a.dec("R17")
    a.jnz_far("PD_POWER")
    a.pop("R30")
    a.ret()

    # ---- keyboard / UART input --------------------------------------
    a.raw()
    a.comment("GETKEY: returns a key in R1 (ASCII/control, or")
    a.comment("256+special for arrows/Home/End/PgUp/PgDn/Delete).")
    a.comment("Raw PS/2 set-2 scancodes from KB_DATA, translated here")
    a.comment("(UK layout, shift/caps/ctrl state, F0 break, E0")
    a.comment("extended).  UART RX is the fallback when no scancode")
    a.comment("is queued.  GK_NB=1 makes it non-blocking (0 = none).")
    a.comment("Clobbers R10-R12.")
    a.label("GETKEY")
    a.push("R30")
    a.label("GK_LOOP")
    a.mmio_r(KB_STATUS, "R10")
    a.andi("R10", 1)
    a.tst("R10")
    a.jz_far("GK_UART")
    a.mmio_r(KB_DATA, "R10")
    a.andi("R10", 255)
    a.tst("R10")
    a.jz_far("GK_LOOP")
    a.cmpi("R10", 0xF0)
    a.jnz_far("GK_NOT_F0")
    a.li("R11", 1)
    a.stvar("R11", "KB_BREAK")
    a.jnear("GK_LOOP")
    a.label("GK_NOT_F0")
    a.cmpi("R10", 0xE0)
    a.jnz_far("GK_NOT_E0")
    a.li("R11", 1)
    a.stvar("R11", "KB_EXT")
    a.jnear("GK_LOOP")
    a.label("GK_NOT_E0")
    a.ldvar("R11", "KB_BREAK")
    a.tst("R11")
    a.jz_far("GK_MAKE")
    # Break code: only shift/ctrl release matters.
    a.li("R11", 0)
    a.stvar("R11", "KB_BREAK")
    a.stvar("R11", "KB_EXT")
    a.cmpi("R10", 0x14)
    a.jnz_far("GK_BR_NOT_CTRL")
    a.stvar("R11", "CTRL")
    a.jnear("GK_LOOP")
    a.label("GK_BR_NOT_CTRL")
    a.cmpi("R10", 0x12)
    a.jz_far("GK_SHIFT_UP")
    a.cmpi("R10", 0x59)
    a.jnz_far("GK_LOOP")
    a.label("GK_SHIFT_UP")
    a.li("R11", 0)
    a.stvar("R11", "SHIFT")
    a.jnear("GK_LOOP")
    a.label("GK_MAKE")
    a.ldvar("R11", "KB_EXT")
    a.tst("R11")
    a.jz_far("GK_NORMAL")
    a.li("R11", 0)
    a.stvar("R11", "KB_EXT")
    a.cmpi("R10", 0x14)          # right ctrl
    a.jnz_far("GK_EXT_NOT_CTRL")
    a.li("R11", 1)
    a.stvar("R11", "CTRL")
    a.jnear("GK_LOOP")
    a.label("GK_EXT_NOT_CTRL")
    a.cmpi("R10", 0x5A)
    a.jnz_far("GK_EXT_SPECIAL")
    a.li("R1", 13)               # keypad enter
    a.jmp("GK_DONE")
    a.label("GK_EXT_SPECIAL")
    # Arrows/Home/End/PgUp/PgDn/Delete -> 256..264 (KB_SPECIAL).
    a.li("R11", "KB_SPECIAL")
    a.li("R12", 0)
    a.label("GK_EXT_LOOP")
    a.cmpi("R12", 9)
    a.jnc_far("GK_LOOP")         # other extended keys ignored
    a.mov("R12", "R26")
    a.shr("R26", 1)
    a.mov("R11", "R27")
    a.emit("ADD R26,R27")
    a.emit("LOAD R27,R13")       # R13 = table word (andi/tst use R26)
    a.mov("R12", "R27")
    a.andi("R27", 1)
    a.tst("R27")
    a.jz_far("GK_EXT_LOW")
    a.shr("R13", 8)
    a.label("GK_EXT_LOW")
    a.mov("R13", "R27")
    a.andi("R27", 255)
    a.cmpr("R10", "R27")
    a.jnz_far("GK_EXT_NEXT")
    a.mov("R12", "R1")
    a.addi("R1", 256)
    a.jmp("GK_DONE")
    a.label("GK_EXT_NEXT")
    a.inc("R12")
    a.jnear("GK_EXT_LOOP")
    a.label("GK_NORMAL")
    a.cmpi("R10", 0x14)          # left ctrl
    a.jnz_far("GK_NOT_CTRL")
    a.li("R11", 1)
    a.stvar("R11", "CTRL")
    a.jnear("GK_LOOP")
    a.label("GK_NOT_CTRL")
    a.cmpi("R10", 0x12)
    a.jz_far("GK_SHIFT_DN")
    a.cmpi("R10", 0x59)
    a.jnz_far("GK_NOT_SHIFT")
    a.label("GK_SHIFT_DN")
    a.li("R11", 1)
    a.stvar("R11", "SHIFT")
    a.jnear("GK_LOOP")
    a.label("GK_NOT_SHIFT")
    a.cmpi("R10", 0x58)
    a.jnz_far("GK_NOT_CAPS")
    a.ldvar("R11", "CAPS")
    a.li("R26", 1)
    a.emit("SUB R26,R11")        # R11 = 1 - caps (toggle, caps is 0/1)
    a.stvar("R11", "CAPS")
    a.jnear("GK_LOOP")
    a.label("GK_NOT_CAPS")
    a.cmpi("R10", 0x66)
    a.jnz_far("GK_NOT_BS")
    a.li("R1", 8)
    a.jmp("GK_DONE")
    a.label("GK_NOT_BS")
    a.cmpi("R10", 0x5A)
    a.jnz_far("GK_NOT_ENTER")
    a.li("R1", 13)
    a.jmp("GK_DONE")
    a.label("GK_NOT_ENTER")
    a.cmpi("R10", 0x76)
    a.jnz_far("GK_NOT_ESC")
    a.li("R1", 27)
    a.jmp("GK_DONE")
    a.label("GK_NOT_ESC")
    a.cmpi("R10", 0x0D)
    a.jnz_far("GK_TABLE")
    a.li("R1", 9)                # tab
    a.jmp("GK_DONE")
    a.label("GK_TABLE")
    a.cmpi("R10", KB_TABLE_SIZE)
    a.jnc_far("GK_LOOP")         # out of table range
    a.li("R11", "KB_TABLE")
    a.label("GK_LOOKUP")
    # packed byte: word = table[code>>1], odd code = high byte
    a.mov("R10", "R12")
    a.shr("R12", 1)
    a.emit("ADD R12,R11")        # R11 = table + code/2
    a.emit("LOAD R11,R12")
    a.andi("R10", 1)
    a.tst("R10")
    a.jz_far("GK_LOW")
    a.shr("R12", 8)
    a.label("GK_LOW")
    a.andi("R12", 255)
    a.tst("R12")
    a.jz_far("GK_LOOP")          # unmapped key
    # Shift: letters uppercase, symbols via KB_SHIFT_MAP pairs.
    a.ldvar("R11", "SHIFT")
    a.tst("R11")
    a.jz_far("GK_CAPS")
    a.mov("R12", "R10")
    a.upper("R10")
    a.cmpr("R10", "R12")
    a.jz_far("GK_SHIFT_SYM")
    a.mov("R10", "R12")
    a.jnear("GK_CAPS")
    a.label("GK_SHIFT_SYM")
    a.li("R10", "KB_SHIFT_MAP")
    a.li("R11", 0)
    a.label("GK_SHIFT_LOOP")
    a.mov("R11", "R13")
    a.shr("R13", 1)
    a.mov("R10", "R14")
    a.emit("ADD R13,R14")
    a.emit("LOAD R14,R13")
    a.mov("R11", "R14")
    a.andi("R14", 1)
    a.tst("R14")
    a.jz_far("GK_SHIFT_LOW")
    a.shr("R13", 8)
    a.label("GK_SHIFT_LOW")
    a.andi("R13", 255)
    a.tst("R13")
    a.jz_far("GK_CAPS")
    a.cmpr("R13", "R12")
    a.jnz_far("GK_SHIFT_NEXT")
    a.addi("R11", 1)
    a.mov("R11", "R13")
    a.shr("R13", 1)
    a.mov("R10", "R14")
    a.emit("ADD R13,R14")
    a.emit("LOAD R14,R12")
    a.mov("R11", "R14")
    a.andi("R14", 1)
    a.tst("R14")
    a.jz_far("GK_SHIFT_GOT_LOW")
    a.shr("R12", 8)
    a.label("GK_SHIFT_GOT_LOW")
    a.andi("R12", 255)
    a.jnear("GK_CAPS")
    a.label("GK_SHIFT_NEXT")
    a.addi("R11", 2)
    a.jnear("GK_SHIFT_LOOP")
    a.label("GK_CAPS")
    # Caps lock flips letter case.
    a.ldvar("R11", "CAPS")
    a.tst("R11")
    a.jz_far("GK_CHAR")
    a.mov("R12", "R10")
    a.upper("R10")
    a.cmpr("R10", "R12")
    a.jz_far("GK_CAPS_LOWER")    # was not a-z: maybe A-Z
    a.mov("R10", "R12")          # a-z -> A-Z
    a.jnear("GK_CHAR")
    a.label("GK_CAPS_LOWER")
    a.cmpi("R12", 65)
    a.jc_far("GK_CHAR")
    a.cmpi("R12", 91)
    a.jnc_far("GK_CHAR")
    a.addi("R12", 32)            # A-Z -> a-z
    a.label("GK_CHAR")
    a.ldvar("R11", "CTRL")
    a.tst("R11")
    a.jz_far("GK_CHAR_DONE")
    a.mov("R12", "R10")
    a.upper("R10")
    a.cmpi("R10", 64)
    a.jc_far("GK_CHAR_DONE")     # below '@': leave as-is
    a.cmpi("R10", 96)
    a.jnc_far("GK_CHAR_DONE")    # above '`': leave as-is
    a.andi("R10", 31)            # Ctrl+letter -> 1..26 etc.
    a.mov("R10", "R12")
    a.label("GK_CHAR_DONE")
    a.mov("R12", "R1")
    a.jnear("GK_DONE")
    a.label("GK_UART")
    a.mmio_r(UART_STATUS, "R10")
    a.andi("R10", 1)
    a.tst("R10")
    a.jnz_far("GK_UART_RX")
    a.ldvar("R10", "GK_NB")
    a.tst("R10")
    a.jz_far("GK_LOOP")
    a.li("R1", 0)                # non-blocking: no key
    a.jnear("GK_DONE")
    a.label("GK_UART_RX")
    a.mmio_r(UART, "R1")
    a.andi("R1", 255)
    a.tst("R1")
    a.jz_far("GK_LOOP")
    a.label("GK_DONE")
    a.pop("R30")
    a.ret()

    # ---- parser ------------------------------------------------------
    a.raw()
    a.comment("SKIP_SPACES: advance PARSE_PTR past spaces.  Clobbers R10,R11.")
    a.label("SKIP_SPACES")
    a.ldvar("R10", "PARSE_PTR")
    a.label("SS_LOOP")
    a.emit("LOAD R10,R11")
    a.cmpi("R11", 32)
    a.jnz_far("SS_DONE")
    a.inc("R10")
    a.jnear("SS_LOOP")
    a.label("SS_DONE")
    a.stvar("R10", "PARSE_PTR")
    a.ret()

    a.raw()
    a.comment("PARSE_TOKEN: first word into TOKEN (uppercased, max 15).")
    a.label("PARSE_TOKEN")
    a.push("R30")
    a.call("SKIP_SPACES")
    a.ldvar("R10", "PARSE_PTR")
    a.li("R11", "TOKEN")
    a.li("R12", 0)
    a.label("PT_LOOP")
    a.emit("LOAD R10,R13")
    a.tst("R13")
    a.jz_far("PT_DONE")
    a.cmpi("R13", 32)
    a.jz_far("PT_DONE")
    a.cmpi("R12", 15)
    a.jnc_far("PT_SKIP")
    a.upper("R13")
    a.emit("STORE R13,R11")
    a.inc("R11")
    a.inc("R12")
    a.label("PT_SKIP")
    a.inc("R10")
    a.jnear("PT_LOOP")
    a.label("PT_DONE")
    a.li("R13", 0)
    a.emit("STORE R13,R11")
    a.stvar("R10", "PARSE_PTR")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("STRCMP_TOKEN: R10 = byte-per-word buffer, R11 = packed")
    a.comment("string; R1 = 1 if equal.  Clobbers R10-R14.")
    a.label("STRCMP_TOKEN")
    a.push("R30")
    a.li("R12", 0, "packed byte index")
    a.label("SC_LOOP")
    # packed byte at index R12 from R11 -> R13
    a.mov("R12", "R13")
    a.shr("R13", 1)
    a.mov("R11", "R14")
    a.emit("ADD R13,R14")
    a.emit("LOAD R14,R13")
    a.mov("R12", "R14")
    a.andi("R14", 1)
    a.tst("R14")
    a.jz_far("SC_LOW")
    a.shr("R13", 8)
    a.label("SC_LOW")
    a.andi("R13", 255)
    a.emit("LOAD R10,R14")
    a.cmpr("R13", "R14")
    a.jnz_far("SC_NO")
    a.tst("R13")
    a.jz_far("SC_YES")
    a.inc("R10")
    a.inc("R12")
    a.jnear("SC_LOOP")
    a.label("SC_YES")
    a.li("R1", 1)
    a.jnear("SC_DONE")
    a.label("SC_NO")
    a.li("R1", 0)
    a.label("SC_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("PARSE_DRIVE_ARG: optional A:/R: argument.")
    a.comment("R1 = 0 (A:, also the default), 1 (R:) or 2 (bad).")
    a.label("PARSE_DRIVE_ARG")
    a.push("R30")
    a.call("SKIP_SPACES")
    a.ldvar("R10", "PARSE_PTR")
    a.emit("LOAD R10,R11")
    a.tst("R11")
    a.jz_far("PDA_A")
    a.upper("R11")
    a.inc("R10")
    a.emit("LOAD R10,R12")
    a.cmpi("R12", 58)            # ':'
    a.jnz_far("PDA_BAD")
    a.inc("R10")
    a.stvar("R10", "PARSE_PTR")
    a.cmpi("R11", 82)            # 'R'
    a.jz_far("PDA_R")
    a.cmpi("R11", 65)            # 'A'
    a.jnz_far("PDA_BAD")
    a.label("PDA_A")
    a.li("R1", 0)
    a.jnear("PDA_DONE")
    a.label("PDA_R")
    a.li("R1", 1)
    a.jnear("PDA_DONE")
    a.label("PDA_BAD")
    a.li("R1", 2)
    a.label("PDA_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("PARSE_FILENAME: [A:|R:]name[.ext] into NAME11 (8.3,")
    a.comment("space-padded, uppercased) and NAME_DRV.  NAME_DEFEXT=1")
    a.comment("gives a missing extension as F00.  R1 = 0 ok, 1 bad name.")
    a.label("PARSE_FILENAME")
    a.push("R30")
    a.call("SKIP_SPACES")
    a.ldvar("R20", "PARSE_PTR")
    a.li("R10", 0)
    a.stvar("R10", "NAME_DRV")
    # Drive prefix?  char followed by ':'
    a.emit("LOAD R20,R11")
    a.tst("R11")
    a.jz_far("PF_BAD")
    a.mov("R20", "R10")
    a.inc("R10")
    a.emit("LOAD R10,R12")
    a.cmpi("R12", 58)
    a.jnz_far("PF_NO_DRIVE")
    a.upper("R11")
    a.cmpi("R11", 82)
    a.jnz_far("PF_NOT_R")
    a.li("R10", 1)
    a.stvar("R10", "NAME_DRV")
    a.jnear("PF_DRIVE_DONE")
    a.label("PF_NOT_R")
    a.cmpi("R11", 65)
    a.jnz_far("PF_BAD")
    a.label("PF_DRIVE_DONE")
    a.addi("R20", 2)
    a.label("PF_NO_DRIVE")
    # Fill NAME11 with spaces.
    a.li("R10", "NAME11")
    a.li("R11", 11)
    a.li("R12", 32)
    a.label("PF_FILL")
    a.emit("STORE R12,R10")
    a.inc("R10")
    a.dec("R11")
    a.jnz_far("PF_FILL")
    # Name part: up to 8 chars until '.', space or end.
    a.li("R21", "NAME11")
    a.li("R22", 0)
    a.label("PF_NAME_LOOP")
    a.emit("LOAD R20,R13")
    a.tst("R13")
    a.jz_far("PF_NAME_DONE")
    a.cmpi("R13", 32)
    a.jz_far("PF_NAME_DONE")
    a.cmpi("R13", 46)            # '.'
    a.jz_far("PF_EXT")
    a.cmpi("R13", 58)            # ':' inside name is bad
    a.jz_far("PF_BAD")
    a.cmpi("R22", 8)
    a.jnc_far("PF_BAD")          # name too long
    a.upper("R13")
    a.emit("STORE R13,R21")
    a.inc("R21")
    a.inc("R22")
    a.inc("R20")
    a.jnear("PF_NAME_LOOP")
    a.label("PF_EXT")
    a.tst("R22")
    a.jz_far("PF_BAD")           # empty name
    a.inc("R20")                 # skip '.'
    a.li("R21", "NAME11+8")
    a.li("R22", 0)
    a.label("PF_EXT_LOOP")
    a.emit("LOAD R20,R13")
    a.tst("R13")
    a.jz_far("PF_OK")
    a.cmpi("R13", 32)
    a.jz_far("PF_OK")
    a.cmpi("R22", 3)
    a.jnc_far("PF_BAD")
    a.upper("R13")
    a.emit("STORE R13,R21")
    a.inc("R21")
    a.inc("R22")
    a.inc("R20")
    a.jnear("PF_EXT_LOOP")
    a.label("PF_NAME_DONE")
    a.tst("R22")
    a.jz_far("PF_BAD")
    a.ldvar("R10", "NAME_DEFEXT")
    a.tst("R10")
    a.jz_far("PF_OK")
    a.li("R10", "NAME11+8")
    a.li("R11", 70)              # 'F'
    a.emit("STORE R11,R10")
    a.inc("R10")
    a.li("R11", 48)              # '0'
    a.emit("STORE R11,R10")
    a.inc("R10")
    a.emit("STORE R11,R10")
    a.label("PF_OK")
    a.stvar("R20", "PARSE_PTR")
    a.li("R1", 0)
    a.jnear("PF_DONE")
    a.label("PF_BAD")
    a.li("R1", 1)
    a.label("PF_DONE")
    a.pop("R30")
    a.ret()

    # ---- drive selection / mount ------------------------------------
    a.raw()
    a.comment("SET_DRIVE: R10 = drive (0=A:, 1=R:); copy its parameter")
    a.comment("block into CUR so FAT code uses fixed variable offsets.")
    a.label("SET_DRIVE")
    a.stvar("R10", "CURDRV")
    a.tst("R10")
    a.jz_far("SD_A")
    a.li("R11", "DP_R")
    a.jnear("SD_COPY")
    a.label("SD_A")
    a.li("R11", "DP_A")
    a.label("SD_COPY")
    a.li("R12", "CUR")
    a.li("R13", 16)
    a.label("SD_LOOP")
    a.emit("LOAD R11,R14")
    a.emit("STORE R14,R12")
    a.inc("R11")
    a.inc("R12")
    a.dec("R13")
    a.jnz_far("SD_LOOP")
    a.ret()

    a.raw()
    a.comment("CHECK_CUR_VALID: jump to DISK ERROR prompt if CUR drive")
    a.comment("did not mount.  Returns only when valid.")
    a.label("CHECK_CUR_VALID")
    a.ldvar_off("R10", "CUR", DP_VALID)
    a.tst("R10")
    a.jz_far("DISK_ERR")
    a.ret()

    a.raw()
    a.comment("BUF_BYTE: R10 = byte offset in packed BUF; R1 = byte.")
    a.comment("Clobbers R10-R12.")
    a.label("BUF_BYTE")
    a.mov("R10", "R11")
    a.shr("R11", 1)
    a.li("R12", "BUF")
    a.emit("ADD R11,R12")
    a.emit("LOAD R12,R1")
    a.andi("R10", 1)
    a.tst("R10")
    a.jz_far("BB_DONE")
    a.shr("R1", 8)
    a.label("BB_DONE")
    a.andi("R1", 255)
    a.ret()

    a.raw()
    a.comment("BUF_PUT_BYTE: R10 = byte offset, R11 = byte value.")
    a.comment("Clobbers R10-R14.")
    a.label("BUF_PUT_BYTE")
    a.mov("R10", "R12")
    a.shr("R12", 1)
    a.li("R13", "BUF")
    a.emit("ADD R12,R13")
    a.andi("R10", 1)
    a.tst("R10")
    a.jnz_far("BPB_ODD")
    a.emit("LOAD R13,R14")
    a.li("R10", 0xFF00)
    a.emit("AND R10,R14")
    a.andi("R11", 255)
    a.emit("OR R11,R14")
    a.emit("STORE R14,R13")
    a.ret()
    a.label("BPB_ODD")
    a.emit("LOAD R13,R14")
    a.andi("R14", 255)
    a.andi("R11", 255)
    a.shl("R11", 8)
    a.emit("OR R11,R14")
    a.emit("STORE R14,R13")
    a.ret()

    a.raw()
    a.comment("BUF_WORD16: R10 = byte offset in BUF; R1 = little-endian")
    a.comment("16-bit value.  Clobbers R10-R12.")
    a.label("BUF_WORD16")
    a.push("R30")
    a.push("R10")
    a.call("BUF_BYTE")
    a.pop("R10")
    a.push("R1")
    a.inc("R10")
    a.call("BUF_BYTE")
    a.pop("R12")
    a.shl("R1", 8)
    a.emit("ADD R12,R1")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("MOUNT: R10 = drive; read sector 0, parse the FAT16 BPB")
    a.comment("into that drive's parameter block.  R1 = 0 ok, 1 fail.")
    a.comment("Bytes/sector must be 512; spc must be a power of two.")
    a.label("MOUNT")
    a.push("R30")
    a.stvar("R10", "MOUNT_DRV")
    # Mark invalid first.
    a.call("DP_BASE")            # R11 = parameter block base
    a.mov("R11", "R10")
    a.addi("R10", DP_VALID)
    a.li("R12", 0)
    a.emit("STORE R12,R10")
    # Read sector 0 into BUF.
    a.ldvar("R10", "MOUNT_DRV")
    a.stvar("R10", "S_DRV")
    a.li("R10", 0)
    a.stvar("R10", "S_LBA_LO")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("MOUNT_FAIL")
    # Signature 0x55AA at 510.
    a.li("R10", 510)
    a.call("BUF_BYTE")
    a.cmpi("R1", 0x55)
    a.jnz_far("MOUNT_FAIL")
    a.li("R10", 511)
    a.call("BUF_BYTE")
    a.cmpi("R1", 0xAA)
    a.jnz_far("MOUNT_FAIL")
    # Bytes per sector at 11 must be 512.
    a.li("R10", 11)
    a.call("BUF_WORD16")
    a.cmpi("R1", 512)
    a.jnz_far("MOUNT_FAIL")
    # Collect fields into T1..T6: spc, reserved, nfats, root
    # entries, fatsz, total16.
    a.li("R10", 13)
    a.call("BUF_BYTE")
    a.stvar("R1", "T1")          # spc
    a.tst("R1")
    a.jz_far("MOUNT_FAIL")
    a.li("R10", 14)
    a.call("BUF_WORD16")
    a.stvar("R1", "T2")          # reserved
    a.li("R10", 16)
    a.call("BUF_BYTE")
    a.stvar("R1", "T3")          # nfats
    a.tst("R1")
    a.jz_far("MOUNT_FAIL")
    a.li("R10", 17)
    a.call("BUF_WORD16")
    a.stvar("R1", "T4")          # root entries
    a.li("R10", 22)
    a.call("BUF_WORD16")
    a.stvar("R1", "T5")          # fatsz
    a.tst("R1")
    a.jz_far("MOUNT_FAIL")
    a.li("R10", 19)
    a.call("BUF_WORD16")
    a.stvar("R1", "T6")          # total16
    a.li("R10", 32)
    a.call("BUF_WORD16")
    a.stvar("R1", "T7")          # total32 lo
    a.li("R10", 34)
    a.call("BUF_WORD16")
    a.stvar("R1", "T8")          # total32 hi
    # fat_lba = reserved; root_lba = reserved + nfats*fatsz.
    a.ldvar("R10", "T2")
    a.stvar("R10", "DIR_SEC_LO")  # reuse as scratch: root_lba lo
    a.li("R10", 0)
    a.stvar("R10", "DIR_SEC_HI")
    a.ldvar("R11", "T3")
    a.label("MOUNT_FATS")
    a.tst("R11")
    a.jz_far("MOUNT_ROOT")
    a.ldvar("R10", "DIR_SEC_LO")
    a.ldvar("R12", "T5")
    a.emit("ADD R12,R10")
    a.stvar("R10", "DIR_SEC_LO")
    a.jnc_far("MOUNT_NO_CARRY")
    a.ldvar("R10", "DIR_SEC_HI")
    a.inc("R10")
    a.stvar("R10", "DIR_SEC_HI")
    a.label("MOUNT_NO_CARRY")
    a.dec("R11")
    a.jnear("MOUNT_FATS")
    a.label("MOUNT_ROOT")
    # root_secs = root_entries / 16; data_lba = root_lba + root_secs.
    a.ldvar("R10", "T4")
    a.shr("R10", 4)
    a.stvar("R10", "DIR_LEFT")   # scratch: root_secs
    # Store everything into the parameter block.
    a.call("DP_BASE")            # R11 = base
    a.mov("R11", "R20")
    a.ldvar("R10", "T2")
    a.mov("R20", "R11")
    a.addi("R11", DP_FAT_LO)
    a.emit("STORE R10,R11")
    a.li("R10", 0)
    a.mov("R20", "R11")
    a.addi("R11", DP_FAT_HI)
    a.emit("STORE R10,R11")
    a.ldvar("R10", "DIR_SEC_LO")
    a.mov("R20", "R11")
    a.addi("R11", DP_ROOT_LO)
    a.emit("STORE R10,R11")
    a.ldvar("R10", "DIR_SEC_HI")
    a.mov("R20", "R11")
    a.addi("R11", DP_ROOT_HI)
    a.emit("STORE R10,R11")
    # data_lba = root_lba + root_secs (32-bit; capture carry
    # before addi clobbers the flags)
    a.ldvar("R10", "DIR_SEC_LO")
    a.ldvar("R12", "DIR_LEFT")
    a.emit("ADD R12,R10")
    a.stvar("R10", "DEC_LO")
    a.ldvar("R10", "DIR_SEC_HI")
    a.jnc_far("MOUNT_DATA_HI")
    a.inc("R10")
    a.label("MOUNT_DATA_HI")
    a.stvar("R10", "DEC_HI")
    a.ldvar("R10", "DEC_LO")
    a.mov("R20", "R11")
    a.addi("R11", DP_DATA_LO)
    a.emit("STORE R10,R11")
    a.ldvar("R10", "DEC_HI")
    a.mov("R20", "R11")
    a.addi("R11", DP_DATA_HI)
    a.emit("STORE R10,R11")
    for off, var in ((DP_ROOT_SECS, "DIR_LEFT"), (DP_SPC, "T1"),
                     (DP_FATSZ, "T5"), (DP_NFATS, "T3")):
        a.ldvar("R10", var)
        a.mov("R20", "R11")
        a.addi("R11", off)
        a.emit("STORE R10,R11")
    # Total sectors: total16 if nonzero else total32.
    a.ldvar("R10", "T6")
    a.tst("R10")
    a.jz_far("MOUNT_TOT32")
    a.mov("R20", "R11")
    a.addi("R11", DP_TOT_LO)
    a.emit("STORE R10,R11")
    a.li("R10", 0)
    a.mov("R20", "R11")
    a.addi("R11", DP_TOT_HI)
    a.emit("STORE R10,R11")
    a.jnear("MOUNT_MAXCLUS")
    a.label("MOUNT_TOT32")
    a.ldvar("R10", "T7")
    a.mov("R20", "R11")
    a.addi("R11", DP_TOT_LO)
    a.emit("STORE R10,R11")
    a.ldvar("R10", "T8")
    a.mov("R20", "R11")
    a.addi("R11", DP_TOT_HI)
    a.emit("STORE R10,R11")
    a.label("MOUNT_MAXCLUS")
    # maxclus = (total - data_lba) / spc + 1, capped at 0xFFF5.
    # Compute in DEC_LO/DEC_HI, dividing by repeated halving.
    a.mov("R20", "R11")
    a.addi("R11", DP_TOT_LO)
    a.emit("LOAD R11,R12")
    a.mov("R20", "R11")
    a.addi("R11", DP_DATA_LO)
    a.emit("LOAD R11,R13")
    a.mov("R13", "R26")
    a.emit("SUB R12,R26")
    a.mov("R26", "R12")
    a.stvar("R12", "DEC_LO")
    a.li("R14", 0)
    a.jnc_far("MOUNT_MC_NOBORROW")
    a.li("R14", 1)               # borrow into hi
    a.label("MOUNT_MC_NOBORROW")
    a.mov("R20", "R11")
    a.addi("R11", DP_TOT_HI)
    a.emit("LOAD R11,R12")
    a.tst("R14")
    a.jz_far("MOUNT_MC_HI")
    a.dec("R12")
    a.label("MOUNT_MC_HI")
    a.mov("R20", "R11")
    a.addi("R11", DP_DATA_HI)
    a.emit("LOAD R11,R13")
    a.mov("R13", "R26")
    a.emit("SUB R12,R26")
    a.mov("R26", "R12")
    a.stvar("R12", "DEC_HI")
    a.ldvar("R14", "T1")         # spc
    a.label("MOUNT_MC_SHIFT")
    a.cmpi("R14", 1)
    a.jz_far("MOUNT_MC_DONE")
    a.jc_far("MOUNT_MC_DONE")    # spc 0 already rejected; safety
    a.ldvar("R12", "DEC_HI")
    a.emit("SHIFTR R12,R12")     # C = bit entering lo
    a.stvar("R12", "DEC_HI")
    a.ldvar("R12", "DEC_LO")
    a.emit("SHIFTRC R12,R12")
    a.stvar("R12", "DEC_LO")
    a.shr("R14", 1)
    a.jnear("MOUNT_MC_SHIFT")
    a.label("MOUNT_MC_DONE")
    a.ldvar("R10", "DEC_HI")
    a.tst("R10")
    a.jnz_far("MOUNT_MC_CAP")
    a.ldvar("R10", "DEC_LO")
    a.inc("R10")
    a.cmpi("R10", 0xFFF6)
    a.jc_far("MOUNT_MC_STORE")
    a.label("MOUNT_MC_CAP")
    a.li("R10", 0xFFF5)
    a.label("MOUNT_MC_STORE")
    a.mov("R20", "R11")
    a.addi("R11", DP_MAXCLUS)
    a.emit("STORE R10,R11")
    a.li("R10", 1)
    a.mov("R20", "R11")
    a.addi("R11", DP_VALID)
    a.emit("STORE R10,R11")
    a.li("R10", 0)
    a.stvar("R10", "FAT_CACHE_VALID")
    a.li("R1", 0)
    a.jnear("MOUNT_DONE")
    a.label("MOUNT_FAIL")
    a.li("R1", 1)
    a.label("MOUNT_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("DP_BASE: R11 = parameter block base for MOUNT_DRV.")
    a.label("DP_BASE")
    a.ldvar("R11", "MOUNT_DRV")
    a.tst("R11")
    a.jz_far("DP_BASE_A")
    a.li("R11", "DP_R")
    a.ret()
    a.label("DP_BASE_A")
    a.li("R11", "DP_A")
    a.ret()

    # ---- sector layer ------------------------------------------------
    a.raw()
    a.comment("FAT_CACHE_CHECK: BUF is shared with the FAT cache;")
    a.comment("non-FAT sector I/O into BUF invalidates the cache.")
    a.label("FAT_CACHE_CHECK")
    a.ldvar("R10", "FAT_IO")
    a.tst("R10")
    a.jnz_far("FCC_DONE")
    a.ldvar("R10", "S_BUF")
    a.li("R11", "BUF")
    a.cmpr("R10", "R11")
    a.jnz_far("FCC_DONE")
    a.li("R10", 0)
    a.stvar("R10", "FAT_CACHE_VALID")
    a.label("FCC_DONE")
    a.ret()

    a.raw()
    a.comment("READ_SECTOR / WRITE_SECTOR: S_DRV (0=SD, 1=PSRAM),")
    a.comment("S_LBA_LO/HI, S_BUF (512 byte-per-word buffer).")
    a.comment("R1 = 0 ok, 1 error.  Clobbers R10-R15.")
    a.label("READ_SECTOR")
    a.push("R30")
    a.call("FAT_CACHE_CHECK")
    a.ldvar("R10", "S_DRV")
    a.tst("R10")
    a.jz_far("SD_READ")
    a.call("PSRAM_READ")
    a.jnear("RS_DONE")
    a.label("SD_READ")
    a.call("SD_READ_SECTOR")
    a.label("RS_DONE")
    a.pop("R30")
    a.ret()
    a.label("WRITE_SECTOR")
    a.push("R30")
    a.call("FAT_CACHE_CHECK")
    a.ldvar("R10", "S_DRV")
    a.tst("R10")
    a.jz_far("SD_WRITE")
    a.call("PSRAM_WRITE")
    a.jnear("WS_DONE")
    a.label("SD_WRITE")
    a.call("SD_WRITE_SECTOR")
    a.label("WS_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("SD_INIT: R1 = 0 ok, 1 error.")
    a.label("SD_INIT")
    a.push("R30")
    a.mmio_wi(SD_CTRL, 1)
    a.call("SD_POLL")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("SD_POLL: wait for busy (bit1) to clear; R1 = 1 on error")
    a.comment("bit (bit2) or timeout.  Clobbers R10-R12.")
    a.label("SD_POLL")
    a.li("R10", 0xFFFF)
    a.label("SD_POLL_LOOP")
    a.mmio_r(SD_CTRL, "R11")
    a.mov("R11", "R12")
    a.andi("R12", 2)
    a.tst("R12")
    a.jz_far("SD_POLL_DONE")
    a.dec("R10")
    a.jnz_far("SD_POLL_LOOP")
    a.li("R1", 1)
    a.ret()
    a.label("SD_POLL_DONE")
    a.andi("R11", 4)
    a.tst("R11")
    a.jz_far("SD_POLL_OK")
    a.li("R1", 1)
    a.ret()
    a.label("SD_POLL_OK")
    a.li("R1", 0)
    a.ret()

    a.raw()
    a.comment("SD_READ_SECTOR / SD_WRITE_SECTOR via the MMIO contract:")
    a.comment("LBA registers, control command, poll, DATA_PTR reset,")
    a.comment("512 DATA_BYTE transfers (pointer auto-increments).")
    a.label("SD_READ_SECTOR")
    a.push("R30")
    a.ldvar("R10", "S_LBA_LO")
    a.mmio_w(SD_LBA_LO, "R10")
    a.ldvar("R10", "S_LBA_HI")
    a.mmio_w(SD_LBA_HI, "R10")
    a.mmio_wi(SD_CTRL, 2)
    a.call("SD_POLL")
    a.tst("R1")
    a.jnz_far("SDRS_DONE")
    a.mmio_wi(SD_DATA_PTR, 0)
    a.ldvar("R11", "S_BUF")
    a.li("R10", 256)
    a.label("SDRS_LOOP")
    a.mmio_r(SD_DATA_BYTE, "R12")
    a.andi("R12", 255)
    a.mmio_r(SD_DATA_BYTE, "R13")
    a.andi("R13", 255)
    a.shl("R13", 8)
    a.emit("OR R13,R12")
    a.emit("STORE R12,R11")
    a.inc("R11")
    a.dec("R10")
    a.jnz_far("SDRS_LOOP")
    a.li("R1", 0)
    a.label("SDRS_DONE")
    a.pop("R30")
    a.ret()

    a.label("SD_WRITE_SECTOR")
    a.push("R30")
    a.mmio_wi(SD_DATA_PTR, 0)
    a.ldvar("R11", "S_BUF")
    a.li("R10", 256)
    a.label("SDWS_LOOP")
    a.emit("LOAD R11,R12")
    a.mmio_w(SD_DATA_BYTE, "R12")
    a.shr("R12", 8)
    a.mmio_w(SD_DATA_BYTE, "R12")
    a.inc("R11")
    a.dec("R10")
    a.jnz_far("SDWS_LOOP")
    a.ldvar("R10", "S_LBA_LO")
    a.mmio_w(SD_LBA_LO, "R10")
    a.ldvar("R10", "S_LBA_HI")
    a.mmio_w(SD_LBA_HI, "R10")
    a.mmio_wi(SD_CTRL, 4)
    a.call("SD_POLL")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("PSRAM_READ / PSRAM_WRITE: RAM-disk sector S_LBA_LO")
    a.comment("(8192 sectors).  Bank = sector>>6, word offset in the")
    a.comment("0x8000 window = (sector&63)*256, bytes packed LE pairs.")
    a.label("PSRAM_ADDR")
    # R11 = window pointer, BANK set.  Clobbers R10.
    a.ldvar("R10", "S_LBA_LO")
    a.mov("R10", "R11")
    a.shr("R11", 6)
    a.mmio_w(BANK, "R11")
    a.andi("R10", 63)
    a.shl("R10", 8)
    a.li("R11", 0x8000)
    a.emit("ADD R10,R11")
    a.ret()
    a.label("PSRAM_READ")
    a.push("R30")
    a.call("PSRAM_ADDR")         # R11 = window pointer
    a.ldvar("R12", "S_BUF")
    a.li("R10", 256)
    a.label("PSR_LOOP")
    a.emit("LOAD R11,R13")
    a.emit("STORE R13,R12")
    a.inc("R12")
    a.inc("R11")
    a.dec("R10")
    a.jnz_far("PSR_LOOP")
    a.li("R1", 0)
    a.pop("R30")
    a.ret()
    a.label("PSRAM_WRITE")
    a.push("R30")
    a.call("PSRAM_ADDR")
    a.ldvar("R12", "S_BUF")
    a.li("R10", 256)
    a.label("PSW_LOOP")
    a.emit("LOAD R12,R13")
    a.emit("STORE R13,R11")
    a.inc("R12")
    a.inc("R11")
    a.dec("R10")
    a.jnz_far("PSW_LOOP")
    a.li("R1", 0)
    a.pop("R30")
    a.ret()

    # ---- FAT core ----------------------------------------------------
    a.raw()
    a.comment("CLUSTER_LBA: R10 = cluster; S_LBA_LO/HI = first sector of")
    a.comment("the cluster on CUR drive: data_lba + (cluster-2)*spc.")
    a.comment("Clobbers R10-R13.")
    a.label("CLUSTER_LBA")
    a.subi("R10", 2)
    a.stvar("R10", "S_LBA_LO")
    a.li("R10", 0)
    a.stvar("R10", "S_LBA_HI")
    a.ldvar_off("R13", "CUR", DP_SPC)
    a.label("CL_SHIFT")
    a.cmpi("R13", 1)
    a.jz_far("CL_ADD_DATA")
    a.jc_far("CL_ADD_DATA")
    a.ldvar("R10", "S_LBA_LO")
    a.emit("SHIFTL R10,R10")     # C = bit entering hi
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R11", "S_LBA_HI")
    a.emit("SHIFTLC R11,R11")
    a.stvar("R11", "S_LBA_HI")
    a.shr("R13", 1)
    a.jnear("CL_SHIFT")
    a.label("CL_ADD_DATA")
    a.ldvar("R10", "S_LBA_LO")
    a.ldvar_off("R11", "CUR", DP_DATA_LO)
    a.emit("ADD R11,R10")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "S_LBA_HI")
    a.jnc_far("CL_NO_CARRY")     # flags survive LOADIMM/LOAD/STORE
    a.inc("R10")
    a.label("CL_NO_CARRY")
    a.ldvar_off("R11", "CUR", DP_DATA_HI)
    a.emit("ADD R11,R10")
    a.stvar("R10", "S_LBA_HI")
    a.ret()

    a.raw()
    a.comment("FAT_LOAD: R10 = cluster; ensure the FAT sector holding")
    a.comment("its entry is in BUF (cached).  R1 = 0 ok, 1 disk error.")
    a.comment("FAT sector offset = cluster>>8 (256 entries per sector).")
    a.label("FAT_LOAD")
    a.push("R30")
    a.mov("R10", "R11")
    a.shr("R11", 8)
    a.stvar("R11", "FAT_SEC_OFF")
    # Cache hit?  valid, same drive, same absolute sector.
    a.ldvar("R12", "FAT_CACHE_VALID")
    a.tst("R12")
    a.jz_far("FL_READ")
    a.ldvar("R12", "FAT_CACHE_DRV")
    a.ldvar("R13", "CURDRV")
    a.cmpr("R12", "R13")
    a.jnz_far("FL_READ")
    # Absolute LBA = CUR fat_lba + offset; compare with cache.
    # (Compute into T1/T2 first so the carry is captured before
    # any compare clobbers the flags.)
    a.ldvar_off("R12", "CUR", DP_FAT_LO)
    a.emit("ADD R11,R12")
    a.stvar("R12", "T1")
    a.ldvar_off("R12", "CUR", DP_FAT_HI)
    a.jnc_far("FL_HI")
    a.inc("R12")
    a.label("FL_HI")
    a.stvar("R12", "T2")
    a.ldvar("R12", "T1")
    a.ldvar("R13", "FAT_CACHE_LO")
    a.cmpr("R12", "R13")
    a.jnz_far("FL_READ")
    a.ldvar("R12", "T2")
    a.ldvar("R13", "FAT_CACHE_HI")
    a.cmpr("R12", "R13")
    a.jnz_far("FL_READ")
    a.li("R1", 0)
    a.jnear("FL_DONE")
    a.label("FL_READ")
    a.ldvar("R10", "CURDRV")
    a.stvar("R10", "S_DRV")
    a.ldvar_off("R10", "CUR", DP_FAT_LO)
    a.ldvar("R11", "FAT_SEC_OFF")
    a.emit("ADD R11,R10")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "S_LBA_LO")
    a.stvar("R10", "FAT_CACHE_LO")
    a.ldvar_off("R10", "CUR", DP_FAT_HI)
    a.jnc_far("FL_READ_HI")
    a.inc("R10")
    a.label("FL_READ_HI")
    a.stvar("R10", "S_LBA_HI")
    a.stvar("R10", "FAT_CACHE_HI")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.li("R10", 1)
    a.stvar("R10", "FAT_IO")
    a.call("READ_SECTOR")
    a.li("R10", 0)
    a.stvar("R10", "FAT_IO")
    a.tst("R1")
    a.jnz_far("FL_ERR")
    a.li("R10", 1)
    a.stvar("R10", "FAT_CACHE_VALID")
    a.ldvar("R10", "CURDRV")
    a.stvar("R10", "FAT_CACHE_DRV")
    a.li("R1", 0)
    a.jnear("FL_DONE")
    a.label("FL_ERR")
    a.li("R10", 0)
    a.stvar("R10", "FAT_CACHE_VALID")
    a.li("R1", 1)
    a.label("FL_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("NEXT_CLUSTER: R10 = cluster; R1 = FAT entry value,")
    a.comment("R2 = 0 ok / 1 disk error.  Entry offset (cluster&255)*2.")
    a.label("NEXT_CLUSTER")
    a.push("R30")
    a.push("R10")
    a.call("FAT_LOAD")
    a.pop("R10")
    a.tst("R1")
    a.jnz_far("NC_ERR")
    a.andi("R10", 255)
    a.li("R11", "BUF")
    a.emit("ADD R10,R11")
    a.emit("LOAD R11,R1")
    a.li("R2", 0)
    a.jnear("NC_DONE")
    a.label("NC_ERR")
    a.li("R1", 0xFFFF)
    a.li("R2", 1)
    a.label("NC_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("SET_FAT: R10 = cluster, R11 = value; update the entry in")
    a.comment("BUF and write it back to both FAT copies.  R1 = status.")
    a.label("SET_FAT")
    a.push("R30")
    a.stvar("R10", "SETFAT_CLUS")
    a.stvar("R11", "SETFAT_VAL")
    a.call("FAT_LOAD")           # R10 still cluster
    a.tst("R1")
    a.jnz_far("SF_DONE")
    a.ldvar("R10", "SETFAT_CLUS")
    a.andi("R10", 255)
    a.li("R11", "BUF")
    a.emit("ADD R10,R11")        # R11 = entry pointer in BUF
    a.ldvar("R12", "SETFAT_VAL")
    a.emit("STORE R12,R11")
    # Write to first FAT (cache LBA) then second FAT (+fatsz).
    a.ldvar("R10", "CURDRV")
    a.stvar("R10", "S_DRV")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.ldvar("R10", "FAT_CACHE_LO")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "FAT_CACHE_HI")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", 1)
    a.stvar("R10", "FAT_IO")
    a.call("WRITE_SECTOR")
    a.li("R10", 0)
    a.stvar("R10", "FAT_IO")
    a.tst("R1")
    a.jnz_far("SF_DONE")
    a.ldvar_off("R11", "CUR", DP_NFATS)
    a.cmpi("R11", 2)
    a.jc_far("SF_OK")            # only one FAT
    a.ldvar("R10", "FAT_CACHE_LO")
    a.ldvar_off("R11", "CUR", DP_FATSZ)
    a.emit("ADD R11,R10")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "FAT_CACHE_HI")
    a.jnc_far("SF_HI")
    a.inc("R10")
    a.label("SF_HI")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", 1)
    a.stvar("R10", "FAT_IO")
    a.call("WRITE_SECTOR")
    a.li("R10", 0)
    a.stvar("R10", "FAT_IO")
    a.jnear("SF_DONE")
    a.label("SF_OK")
    a.li("R1", 0)
    a.label("SF_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("FREE_CHAIN: R10 = first cluster on CUR drive; zero its")
    a.comment("whole FAT chain.  R1 = 0 ok, 1 disk error.")
    a.label("FREE_CHAIN")
    a.push("R30")
    a.stvar("R10", "FREE_CLUS")
    a.label("FC_LOOP")
    a.ldvar("R10", "FREE_CLUS")
    a.cmpi("R10", 2)
    a.jc_far("FC_OK")
    a.cmpi("R10", 0xFFF8)
    a.jnc_far("FC_OK")
    a.call("NEXT_CLUSTER")       # R1 = next, R2 = status
    a.tst("R2")
    a.jnz_far("FC_ERR")
    a.push("R1")
    a.ldvar("R10", "FREE_CLUS")
    a.li("R11", 0)
    a.call("SET_FAT")
    a.pop("R10")
    a.tst("R1")
    a.jnz_far("FC_ERR")
    a.stvar("R10", "FREE_CLUS")
    a.jnear("FC_LOOP")
    a.label("FC_OK")
    a.li("R1", 0)
    a.jnear("FC_DONE")
    a.label("FC_ERR")
    a.li("R1", 1)
    a.label("FC_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("ALLOC_CLUSTER: find and mark (EOC) a free cluster on CUR")
    a.comment("drive.  R1 = cluster, R2 = 0 ok / 1 no space or error.")
    a.label("ALLOC_CLUSTER")
    a.push("R30")
    a.li("R10", 2)
    a.stvar("R10", "ALLOC_CLUS")
    a.label("AC_LOOP")
    a.ldvar("R10", "ALLOC_CLUS")
    a.ldvar_off("R11", "CUR", DP_MAXCLUS)
    a.cmpr("R11", "R10")
    a.jc_far("AC_NONE")          # maxclus < cluster: no space
    a.call("NEXT_CLUSTER")
    a.tst("R2")
    a.jnz_far("AC_NONE")
    a.tst("R1")
    a.jz_far("AC_FOUND")
    a.ldvar("R10", "ALLOC_CLUS")
    a.inc("R10")
    a.stvar("R10", "ALLOC_CLUS")
    a.jnear("AC_LOOP")
    a.label("AC_FOUND")
    a.ldvar("R10", "ALLOC_CLUS")
    a.li("R11", 0xFFFF)
    a.call("SET_FAT")
    a.tst("R1")
    a.jnz_far("AC_NONE")
    a.ldvar("R1", "ALLOC_CLUS")
    a.li("R2", 0)
    a.jnear("AC_DONE")
    a.label("AC_NONE")
    a.li("R1", 0)
    a.li("R2", 1)
    a.label("AC_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("FIND_FILE: NAME11 on CUR drive, root directory scan.")
    a.comment("Sets F_FOUND and, when found, F_CLUS/F_SIZE/F_DIRSEC/")
    a.comment("F_DIROFF.  R1 = 0 found, 1 not found, 2 disk error.")
    a.comment("Uses BUF.")
    a.label("FIND_FILE")
    a.push("R30")
    a.li("R10", 0)
    a.stvar("R10", "F_FOUND")
    a.ldvar_off("R10", "CUR", DP_ROOT_LO)
    a.stvar("R10", "DIR_SEC_LO")
    a.ldvar_off("R10", "CUR", DP_ROOT_HI)
    a.stvar("R10", "DIR_SEC_HI")
    a.ldvar_off("R10", "CUR", DP_ROOT_SECS)
    a.stvar("R10", "DIR_LEFT")
    a.label("FF_SECTOR")
    a.ldvar("R10", "DIR_LEFT")
    a.tst("R10")
    a.jz_far("FF_NOT_FOUND")
    a.ldvar("R10", "CURDRV")
    a.stvar("R10", "S_DRV")
    a.ldvar("R10", "DIR_SEC_LO")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "DIR_SEC_HI")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("FF_DISK_ERR")
    a.li("R10", 0)
    a.stvar("R10", "DIR_OFF")
    a.label("FF_ENTRY")
    a.ldvar("R10", "DIR_OFF")
    a.cmpi("R10", 512)
    a.jnc_far("FF_NEXT_SECTOR")
    a.call("BUF_BYTE")           # R10 = offset, R1 = first byte
    a.tst("R1")
    a.jz_far("FF_NOT_FOUND")     # end of directory
    a.cmpi("R1", 0xE5)
    a.jz_far("FF_NEXT_ENTRY")
    # Attribute at +11: skip volume labels, directories, LFN entries.
    a.ldvar("R10", "DIR_OFF")
    a.addi("R10", 11)
    a.call("BUF_BYTE")
    a.andi("R1", 0x18)
    a.tst("R1")
    a.jnz_far("FF_NEXT_ENTRY")
    # Compare 11 name bytes.
    a.li("R20", 0)
    a.label("FF_CMP")
    a.cmpi("R20", 11)
    a.jnc_far("FF_MATCH")
    a.ldvar("R10", "DIR_OFF")
    a.emit("ADD R20,R10")
    a.call("BUF_BYTE")
    a.li("R11", "NAME11")
    a.emit("ADD R20,R11")
    a.emit("LOAD R11,R12")
    a.cmpr("R1", "R12")
    a.jnz_far("FF_NEXT_ENTRY")
    a.inc("R20")
    a.jnear("FF_CMP")
    a.label("FF_MATCH")
    a.li("R10", 1)
    a.stvar("R10", "F_FOUND")
    a.ldvar("R10", "DIR_SEC_LO")
    a.stvar("R10", "F_DIRSEC_LO")
    a.ldvar("R10", "DIR_SEC_HI")
    a.stvar("R10", "F_DIRSEC_HI")
    a.ldvar("R10", "DIR_OFF")
    a.stvar("R10", "F_DIROFF")
    a.addi("R10", 26)
    a.call("BUF_WORD16")
    a.stvar("R1", "F_CLUS")
    a.ldvar("R10", "F_DIROFF")
    a.addi("R10", 28)
    a.call("BUF_WORD16")
    a.stvar("R1", "F_SIZE_LO")
    a.ldvar("R10", "F_DIROFF")
    a.addi("R10", 30)
    a.call("BUF_WORD16")
    a.stvar("R1", "F_SIZE_HI")
    a.li("R1", 0)
    a.jnear("FF_DONE")
    a.label("FF_NEXT_ENTRY")
    a.ldvar("R10", "DIR_OFF")
    a.addi("R10", 32)
    a.stvar("R10", "DIR_OFF")
    a.jnear("FF_ENTRY")
    a.label("FF_NEXT_SECTOR")
    a.ldvar("R10", "DIR_SEC_LO")
    a.inc("R10")
    a.stvar("R10", "DIR_SEC_LO")
    a.jnc_far("FF_SEC_HI")
    a.ldvar("R10", "DIR_SEC_HI")
    a.inc("R10")
    a.stvar("R10", "DIR_SEC_HI")
    a.label("FF_SEC_HI")
    a.ldvar("R10", "DIR_LEFT")
    a.dec("R10")
    a.stvar("R10", "DIR_LEFT")
    a.jnear("FF_SECTOR")
    a.label("FF_NOT_FOUND")
    a.li("R1", 1)
    a.jnear("FF_DONE")
    a.label("FF_DISK_ERR")
    a.li("R1", 2)
    a.label("FF_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("DIR_LIST: list CUR drive root directory, name + size KB ceil.")
    a.label("DIR_LIST")
    a.push("R30")
    a.ldvar_off("R10", "CUR", DP_ROOT_LO)
    a.stvar("R10", "DIR_SEC_LO")
    a.ldvar_off("R10", "CUR", DP_ROOT_HI)
    a.stvar("R10", "DIR_SEC_HI")
    a.ldvar_off("R10", "CUR", DP_ROOT_SECS)
    a.stvar("R10", "DIR_LEFT")
    a.label("DL_SECTOR")
    a.ldvar("R10", "DIR_LEFT")
    a.tst("R10")
    a.jz_far("DL_DONE")
    a.ldvar("R10", "CURDRV")
    a.stvar("R10", "S_DRV")
    a.ldvar("R10", "DIR_SEC_LO")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "DIR_SEC_HI")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("DL_ERR")
    a.li("R10", 0)
    a.stvar("R10", "DIR_OFF")
    a.label("DL_ENTRY")
    a.ldvar("R10", "DIR_OFF")
    a.cmpi("R10", 512)
    a.jnc_far("DL_NEXT_SECTOR")
    a.call("BUF_BYTE")
    a.tst("R1")
    a.jz_far("DL_DONE")          # end of directory
    a.cmpi("R1", 0xE5)
    a.jz_far("DL_NEXT_ENTRY")
    a.ldvar("R10", "DIR_OFF")
    a.addi("R10", 11)
    a.call("BUF_BYTE")
    a.andi("R1", 0x18)
    a.tst("R1")
    a.jnz_far("DL_NEXT_ENTRY")
    # Print name: 8 chars, space, 3 chars, two spaces.
    a.li("R20", 0)
    a.label("DL_NAME")
    a.cmpi("R20", 8)
    a.jnc_far("DL_EXT_SEP")
    a.ldvar("R10", "DIR_OFF")
    a.emit("ADD R20,R10")
    a.call("BUF_BYTE")
    a.call("PUTC")
    a.inc("R20")
    a.jnear("DL_NAME")
    a.label("DL_EXT_SEP")
    a.li("R1", 32)
    a.call("PUTC")
    a.li("R20", 8)
    a.label("DL_EXT")
    a.cmpi("R20", 11)
    a.jnc_far("DL_SIZE")
    a.ldvar("R10", "DIR_OFF")
    a.emit("ADD R20,R10")
    a.call("BUF_BYTE")
    a.call("PUTC")
    a.inc("R20")
    a.jnear("DL_EXT")
    a.label("DL_SIZE")
    a.li("R1", 32)
    a.call("PUTC")
    a.li("R1", 32)
    a.call("PUTC")
    # Size in KB, ceil(bytes/1024) like DOS (Jeff, 18 Dec 2026:
    # size>>10 showed every program under 1 KB as 0K; any partial
    # KB counts as 1K, empty file 0K).  Add 1023 then shift >>10.
    a.ldvar("R10", "DIR_OFF")
    a.addi("R10", 30)
    a.call("BUF_WORD16")
    a.mov("R1", "R20")           # R20 = size hi
    a.ldvar("R10", "DIR_OFF")
    a.addi("R10", 28)
    a.call("BUF_WORD16")
    a.addi("R1", 1023)           # C = carry into hi
    a.stvar("R1", "DEC_LO")
    a.jnc_far("DL_NO_CARRY")
    a.inc("R20")
    a.label("DL_NO_CARRY")
    a.stvar("R20", "DEC_HI")
    a.li("R20", 10)
    a.label("DL_SHIFT")
    a.ldvar("R10", "DEC_HI")
    a.emit("SHIFTR R10,R10")
    a.stvar("R10", "DEC_HI")
    a.ldvar("R10", "DEC_LO")
    a.emit("SHIFTRC R10,R10")
    a.stvar("R10", "DEC_LO")
    a.dec("R20")
    a.jnz_far("DL_SHIFT")
    a.call("PUTDEC32")
    a.li("R1", 75)               # 'K'
    a.call("PUTC")
    a.li("R1", 10)
    a.call("PUTC")
    a.label("DL_NEXT_ENTRY")
    a.ldvar("R10", "DIR_OFF")
    a.addi("R10", 32)
    a.stvar("R10", "DIR_OFF")
    a.jnear("DL_ENTRY")
    a.label("DL_NEXT_SECTOR")
    a.ldvar("R10", "DIR_SEC_LO")
    a.inc("R10")
    a.stvar("R10", "DIR_SEC_LO")
    a.jnc_far("DL_SEC_HI")
    a.ldvar("R10", "DIR_SEC_HI")
    a.inc("R10")
    a.stvar("R10", "DIR_SEC_HI")
    a.label("DL_SEC_HI")
    a.ldvar("R10", "DIR_LEFT")
    a.dec("R10")
    a.stvar("R10", "DIR_LEFT")
    a.jnear("DL_SECTOR")
    a.label("DL_ERR")
    a.li("R10", "MSG_DISKERR")
    a.call("PUTS")
    a.label("DL_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("OPEN_READER: start byte-stream over the found file.")
    a.label("OPEN_READER")
    a.ldvar("R10", "F_CLUS")
    a.stvar("R10", "RD_CLUS")
    a.ldvar("R10", "F_SIZE_LO")
    a.stvar("R10", "RD_REM_LO")
    a.ldvar("R10", "F_SIZE_HI")
    a.stvar("R10", "RD_REM_HI")
    a.li("R10", 0)
    a.stvar("R10", "RD_SIC")
    a.li("R10", 512)
    a.stvar("R10", "RD_OFF")     # force first sector load
    a.ret()

    a.raw()
    a.comment("READ_BYTE: R1 = next file byte, R2 = 0 ok / 1 EOF /")
    a.comment("2 disk error.  Reader state in RD_*; data in BUF,")
    a.comment("FAT lookups in BUF.  CUR drive must stay selected.")
    a.label("READ_BYTE")
    a.push("R30")
    a.ldvar("R10", "RD_REM_LO")
    a.ldvar("R11", "RD_REM_HI")
    a.emit("OR R11,R10")
    a.tst("R10")
    a.jz_far("RB_EOF")
    a.ldvar("R10", "RD_OFF")
    a.cmpi("R10", 512)
    a.jc_far("RB_HAVE")
    # Load next sector.
    a.ldvar("R10", "RD_SIC")
    a.ldvar_off("R11", "CUR", DP_SPC)
    a.cmpr("R10", "R11")
    a.jc_far("RB_LOAD")          # sector-in-cluster < spc
    # Advance to next cluster.
    a.ldvar("R10", "RD_CLUS")
    a.call("NEXT_CLUSTER")
    a.tst("R2")
    a.jnz_far("RB_ERR")
    a.cmpi("R1", 0xFFF8)
    a.jnc_far("RB_ERR")          # chain ended before size did
    a.cmpi("R1", 2)
    a.jc_far("RB_ERR")
    a.stvar("R1", "RD_CLUS")
    a.li("R10", 0)
    a.stvar("R10", "RD_SIC")
    a.label("RB_LOAD")
    a.ldvar("R10", "RD_CLUS")
    a.cmpi("R10", 2)
    a.jc_far("RB_ERR")
    a.call("CLUSTER_LBA")        # S_LBA = cluster first sector
    a.ldvar("R10", "S_LBA_LO")
    a.ldvar("R11", "RD_SIC")
    a.emit("ADD R11,R10")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "S_LBA_HI")
    a.jnc_far("RB_LBA_HI")
    a.inc("R10")
    a.label("RB_LBA_HI")
    a.stvar("R10", "S_LBA_HI")
    a.ldvar("R10", "CURDRV")
    a.stvar("R10", "S_DRV")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("RB_ERR")
    a.ldvar("R10", "RD_SIC")
    a.inc("R10")
    a.stvar("R10", "RD_SIC")
    a.li("R10", 0)
    a.stvar("R10", "RD_OFF")
    a.label("RB_HAVE")
    a.ldvar("R10", "RD_OFF")
    a.call("BUF_BYTE")           # R1 = byte
    a.push("R1")
    a.ldvar("R10", "RD_OFF")
    a.inc("R10")
    a.stvar("R10", "RD_OFF")
    # remaining -= 1 (32-bit)
    a.ldvar("R10", "RD_REM_LO")
    a.dec("R10")                 # C set if it was zero
    a.stvar("R10", "RD_REM_LO")
    a.jnc_far("RB_REM_DONE")
    a.ldvar("R10", "RD_REM_HI")
    a.dec("R10")
    a.stvar("R10", "RD_REM_HI")
    a.label("RB_REM_DONE")
    a.pop("R1")
    a.li("R2", 0)
    a.jnear("RB_DONE")
    a.label("RB_EOF")
    a.li("R1", 0)
    a.li("R2", 1)
    a.jnear("RB_DONE")
    a.label("RB_ERR")
    a.li("R1", 0)
    a.li("R2", 2)
    a.label("RB_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("READ_WORD: R1 = next little-endian word, R2 = status")
    a.comment("as READ_BYTE.")
    a.label("READ_WORD")
    a.push("R30")
    a.call("READ_BYTE")
    a.tst("R2")
    a.jnz_far("RW_DONE")
    a.push("R1")
    a.call("READ_BYTE")
    a.pop("R10")
    a.tst("R2")
    a.jnz_far("RW_DONE")
    a.shl("R1", 8)
    a.emit("ADD R10,R1")
    a.li("R2", 0)
    a.label("RW_DONE")
    a.pop("R30")
    a.ret()

    # ---- RUN / TYPE / DEL -------------------------------------------
    a.raw()
    a.comment("CMD_RUN / RUN_BARE: parse name (default .F00), load the")
    a.comment(".F00 program and jump to it.  Header: 'F00P', entry,")
    a.comment("code words, data address, data words, 4 reserved bytes;")
    a.comment("then code words and data words, little-endian.")
    a.label("CMD_RUN")
    a.label("RUN_BARE")
    a.li("R10", 1)
    a.stvar("R10", "NAME_DEFEXT")
    a.call("PARSE_FILENAME")
    a.tst("R1")
    a.jnz_far("BAD_NAME_ERR")
    a.ldvar("R10", "NAME_DRV")
    a.call("SET_DRIVE")
    a.call("CHECK_CUR_VALID")
    a.call("FIND_FILE")
    a.cmpi("R1", 2)
    a.jz_far("DISK_ERR")
    a.tst("R1")
    a.jnz_far("NO_FILE_ERR")
    a.call("OPEN_READER")
    # Magic 'F','0','0','P'.
    for ch in (70, 48, 48, 80):
        a.call("READ_BYTE")
        a.tst("R2")
        a.jnz_far("RUN_BAD")
        a.cmpi("R1", ch)
        a.jnz_far("RUN_BAD")
    a.call("READ_WORD")
    a.tst("R2")
    a.jnz_far("RUN_BAD")
    a.stvar("R1", "H_ENTRY")
    a.call("READ_WORD")
    a.tst("R2")
    a.jnz_far("RUN_BAD")
    a.stvar("R1", "H_CODEW")
    a.call("READ_WORD")
    a.tst("R2")
    a.jnz_far("RUN_BAD")
    a.stvar("R1", "H_DATA")
    a.call("READ_WORD")
    a.tst("R2")
    a.jnz_far("RUN_BAD")
    a.stvar("R1", "H_DATAW")
    a.call("READ_WORD")          # reserved
    a.tst("R2")
    a.jnz_far("RUN_BAD")
    a.call("READ_WORD")          # reserved
    a.tst("R2")
    a.jnz_far("RUN_BAD")
    # Validate: entry and data at/above 0x2000 (never overwrite DOS),
    # code/data ends at or below 0x7FF0 (below MMIO), code nonempty.
    a.ldvar("R10", "H_CODEW")
    a.tst("R10")
    a.jz_far("RUN_BAD")
    a.ldvar("R10", "H_ENTRY")
    a.cmpi("R10", 0x2000)
    a.jc_far("RUN_BAD")
    a.cmpi("R10", 0x7FF1)
    a.jnc_far("RUN_BAD")
    a.li("R11", 0x7FF0)
    a.mov("R10", "R26")
    a.emit("SUB R11,R26")        # R26 = 0x7FF0 - entry
    a.ldvar("R10", "H_CODEW")
    a.mov("R26", "R11")
    a.cmpr("R11", "R10")
    a.jc_far("RUN_BAD")          # room < code words
    a.ldvar("R10", "H_DATA")
    a.cmpi("R10", 0x2000)
    a.jc_far("RUN_BAD")
    a.cmpi("R10", 0x7FF1)
    a.jnc_far("RUN_BAD")
    a.li("R11", 0x7FF0)
    a.mov("R10", "R26")
    a.emit("SUB R11,R26")
    a.ldvar("R10", "H_DATAW")
    a.mov("R26", "R11")
    a.cmpr("R11", "R10")
    a.jc_far("RUN_BAD")
    # Load code words to entry, then data words to data address.
    a.ldvar("R20", "H_ENTRY")
    a.ldvar("R21", "H_CODEW")
    a.call("LOAD_WORDS")
    a.tst("R2")
    a.jnz_far("RUN_BAD")
    a.ldvar("R20", "H_DATA")
    a.ldvar("R21", "H_DATAW")
    a.call("LOAD_WORDS")
    a.tst("R2")
    a.jnz_far("RUN_BAD")
    # Save the argument tail (PARSE_PTR is just past the program
    # name) into ARGS for the getargs API service.
    a.call("SKIP_SPACES")
    a.ldvar("R20", "PARSE_PTR")
    a.li("R21", "ARGS")
    a.li("R22", 47)
    a.label("RUN_ARGS_COPY")
    a.emit("LOAD R20,R12")
    a.emit("STORE R12,R21")
    a.tst("R12")
    a.jz_far("RUN_ARGS_DONE")
    a.inc("R20")
    a.inc("R21")
    a.dec("R22")
    a.jnz_far("RUN_ARGS_COPY")
    a.li("R12", 0)
    a.emit("STORE R12,R21")
    a.label("RUN_ARGS_DONE")
    # Launch: R0 = console, trap vector to the DOS exit handler.
    a.li("R26", "TRAPSTACK")
    a.emit("SUPERSWAP SR1,R26")
    a.li("R26", "TRAP_HANDLER")
    a.emit("SUPERSWAP SR2,R26")
    a.li("R0", CONSOLE)
    a.li("R28", "STACK")
    a.li("R1", 0)
    a.ldvar("R29", "H_ENTRY")
    a.emit("JUMPABS R29", "run program; SYSCALL exits to DOS")
    a.label("RUN_BAD")
    a.li("R10", "MSG_BADPROG")
    a.jmp("ERR_PROMPT")

    a.raw()
    a.comment("LOAD_WORDS: R20 = destination, R21 = word count; stream")
    a.comment("words from the reader.  R2 = status as READ_BYTE.")
    a.label("LOAD_WORDS")
    a.push("R30")
    a.label("LW_LOOP")
    a.tst("R21")
    a.jz_far("LW_OK")
    a.push("R20")
    a.push("R21")
    a.call("READ_WORD")
    a.pop("R21")
    a.pop("R20")
    a.tst("R2")
    a.jnz_far("LW_DONE")
    a.emit("STORE R1,R20")
    a.inc("R20")
    a.dec("R21")
    a.jnear("LW_LOOP")
    a.label("LW_OK")
    a.li("R2", 0)
    a.label("LW_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("CMD_TYPE: stream a file to the console.")
    a.label("CMD_TYPE")
    a.li("R10", 0)
    a.stvar("R10", "NAME_DEFEXT")
    a.call("PARSE_FILENAME")
    a.tst("R1")
    a.jnz_far("BAD_NAME_ERR")
    a.ldvar("R10", "NAME_DRV")
    a.call("SET_DRIVE")
    a.call("CHECK_CUR_VALID")
    a.call("FIND_FILE")
    a.cmpi("R1", 2)
    a.jz_far("DISK_ERR")
    a.tst("R1")
    a.jnz_far("NO_FILE_ERR")
    a.call("OPEN_READER")
    a.li("R10", 10)
    a.stvar("R10", "T1")         # last char printed
    a.label("TYPE_LOOP")
    a.call("READ_BYTE")
    a.cmpi("R2", 1)
    a.jz_far("TYPE_DONE")
    a.tst("R2")
    a.jnz_far("DISK_ERR")
    a.stvar("R1", "T1")
    a.call("PUTC")
    a.jnear("TYPE_LOOP")
    a.label("TYPE_DONE")
    a.ldvar("R10", "T1")
    a.cmpi("R10", 10)
    a.jz_far("PROMPT")
    a.li("R1", 10)
    a.call("PUTC")
    a.jmp("PROMPT")

    a.raw()
    a.comment("CMD_DEL: mark the directory entry deleted (0xE5) and")
    a.comment("free the cluster chain (both FAT copies updated).")
    a.label("CMD_DEL")
    a.li("R10", 0)
    a.stvar("R10", "NAME_DEFEXT")
    a.call("PARSE_FILENAME")
    a.tst("R1")
    a.jnz_far("BAD_NAME_ERR")
    a.ldvar("R10", "NAME_DRV")
    a.call("SET_DRIVE")
    a.call("CHECK_CUR_VALID")
    a.call("FIND_FILE")
    a.cmpi("R1", 2)
    a.jz_far("DISK_ERR")
    a.tst("R1")
    a.jnz_far("NO_FILE_ERR")
    a.call("DELETE_FOUND")
    a.tst("R1")
    a.jnz_far("DISK_ERR")
    a.jmp("PROMPT")

    a.raw()
    a.comment("DELETE_FOUND: delete the FIND_FILE result on CUR drive.")
    a.comment("R1 = 0 ok, nonzero disk error.")
    a.label("DELETE_FOUND")
    a.push("R30")
    # Re-read the directory sector and mark the entry.
    a.ldvar("R10", "CURDRV")
    a.stvar("R10", "S_DRV")
    a.ldvar("R10", "F_DIRSEC_LO")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "F_DIRSEC_HI")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("DF_ERR")
    a.ldvar("R10", "F_DIROFF")
    a.li("R11", 0xE5)
    a.call("BUF_PUT_BYTE")
    a.call("WRITE_SECTOR")       # S_* still describe the sector
    a.tst("R1")
    a.jnz_far("DF_ERR")
    a.ldvar("R10", "F_CLUS")
    a.call("FREE_CHAIN")
    a.tst("R1")
    a.jnz_far("DF_ERR")
    a.li("R1", 0)
    a.jnear("DF_DONE")
    a.label("DF_ERR")
    a.li("R1", 1)
    a.label("DF_DONE")
    a.pop("R30")
    a.ret()

    # ---- COPY --------------------------------------------------------
    a.raw()
    a.comment("CMD_COPY: COPY name copies A: -> R: (a drive prefix")
    a.comment("reverses the direction).  Sector-at-a-time through BUF,")
    a.comment("allocating destination clusters and linking the FAT.")
    a.comment("Refuses to overwrite an existing destination file.")
    a.label("CMD_COPY")
    a.li("R10", 1)
    a.stvar("R10", "NAME_DEFEXT")
    a.call("PARSE_FILENAME")
    a.tst("R1")
    a.jnz_far("BAD_NAME_ERR")
    a.ldvar("R10", "NAME_DRV")
    a.stvar("R10", "SRC_DRV")
    a.li("R11", 1)
    a.emit("SUB R11,R10")        # R10 = 1 - src drive
    a.stvar("R10", "DST_DRV")
    a.ldvar("R10", "SRC_DRV")
    a.call("SET_DRIVE")
    a.call("CHECK_CUR_VALID")
    a.call("FIND_FILE")
    a.cmpi("R1", 2)
    a.jz_far("DISK_ERR")
    a.tst("R1")
    a.jnz_far("NO_FILE_ERR")
    a.ldvar("R10", "F_CLUS")
    a.stvar("R10", "SRC_CLUS")
    a.ldvar("R10", "F_SIZE_LO")
    a.stvar("R10", "SRC_SIZE_LO")
    a.ldvar("R10", "F_SIZE_HI")
    a.stvar("R10", "SRC_SIZE_HI")
    a.ldvar("R10", "DST_DRV")
    a.call("SET_DRIVE")
    a.call("CHECK_CUR_VALID")
    a.call("FIND_FILE")
    a.cmpi("R1", 2)
    a.jz_far("DISK_ERR")
    a.tst("R1")
    a.jz_far("COPY_EXISTS")
    a.call("FIND_FREE_SLOT")
    a.cmpi("R1", 2)
    a.jz_far("DISK_ERR")
    a.tst("R1")
    a.jnz_far("COPY_NO_SPACE")
    # Initialise copy state.  DEC_LO/HI = sectors left to copy:
    # ceil(size / 512).
    a.li("R10", 0)
    a.stvar("R10", "DST_FIRST")
    a.li("R10", 0x20)
    a.stvar("R10", "CREATE_ATTR")
    a.li("R10", 0)
    a.stvar("R10", "DST_PREV")
    a.stvar("R10", "DST_SIC")
    a.stvar("R10", "RD_SIC")
    a.ldvar("R10", "SRC_CLUS")
    a.stvar("R10", "RD_CLUS")
    a.ldvar("R10", "SRC_SIZE_LO")
    a.stvar("R10", "DEC_LO")
    a.ldvar("R10", "SRC_SIZE_HI")
    a.stvar("R10", "DEC_HI")
    a.li("R20", 9)
    a.label("COPY_SHIFT")
    a.ldvar("R10", "DEC_HI")
    a.emit("SHIFTR R10,R10")
    a.stvar("R10", "DEC_HI")
    a.ldvar("R10", "DEC_LO")
    a.emit("SHIFTRC R10,R10")
    a.stvar("R10", "DEC_LO")
    a.dec("R20")
    a.jnz_far("COPY_SHIFT")
    a.ldvar("R10", "SRC_SIZE_LO")
    a.andi("R10", 511)
    a.tst("R10")
    a.jz_far("COPY_LOOP")
    a.ldvar("R10", "DEC_LO")
    a.inc("R10")
    a.stvar("R10", "DEC_LO")
    a.jnc_far("COPY_LOOP")
    a.ldvar("R10", "DEC_HI")
    a.inc("R10")
    a.stvar("R10", "DEC_HI")
    a.label("COPY_LOOP")
    a.ldvar("R10", "DEC_LO")
    a.ldvar("R11", "DEC_HI")
    a.emit("OR R11,R10")
    a.tst("R10")
    a.jz_far("COPY_FINISH")
    # Allocate destination cluster first: FAT shares BUF, so
    # allocation must not happen while source data is in BUF.
    a.ldvar("R10", "DST_DRV")
    a.call("SET_DRIVE")
    a.ldvar("R10", "DST_SIC")
    a.tst("R10")
    a.jz_far("COPY_ALLOC")
    a.ldvar_off("R11", "CUR", DP_SPC)
    a.cmpr("R10", "R11")
    a.jc_far("COPY_SRC")
    a.label("COPY_ALLOC")
    a.call("ALLOC_LINK")
    a.tst("R1")
    a.jnz_far("COPY_NO_SPACE_FAIL")
    a.label("COPY_SRC")
    # --- read one source sector into BUF ---
    a.ldvar("R10", "SRC_DRV")
    a.call("SET_DRIVE")
    a.ldvar("R10", "RD_SIC")
    a.ldvar_off("R11", "CUR", DP_SPC)
    a.cmpr("R10", "R11")
    a.jc_far("COPY_SRC_LOAD")
    a.ldvar("R10", "RD_CLUS")
    a.call("NEXT_CLUSTER")
    a.tst("R2")
    a.jnz_far("COPY_DISK_FAIL")
    a.cmpi("R1", 0xFFF8)
    a.jnc_far("COPY_DISK_FAIL")
    a.stvar("R1", "RD_CLUS")
    a.li("R10", 0)
    a.stvar("R10", "RD_SIC")
    a.label("COPY_SRC_LOAD")
    a.ldvar("R10", "RD_CLUS")
    a.cmpi("R10", 2)
    a.jc_far("COPY_DISK_FAIL")
    a.call("CLUSTER_LBA")
    a.ldvar("R10", "S_LBA_LO")
    a.ldvar("R11", "RD_SIC")
    a.emit("ADD R11,R10")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "S_LBA_HI")
    a.jnc_far("COPY_SRC_HI")
    a.inc("R10")
    a.label("COPY_SRC_HI")
    a.stvar("R10", "S_LBA_HI")
    a.ldvar("R10", "SRC_DRV")
    a.stvar("R10", "S_DRV")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("COPY_DISK_FAIL")
    a.ldvar("R10", "RD_SIC")
    a.inc("R10")
    a.stvar("R10", "RD_SIC")
    # --- write it to the destination cluster allocated above ---
    a.ldvar("R10", "DST_DRV")
    a.call("SET_DRIVE")
    a.label("COPY_DST_WRITE")
    a.ldvar("R10", "T3")
    a.call("CLUSTER_LBA")
    a.ldvar("R10", "S_LBA_LO")
    a.ldvar("R11", "DST_SIC")
    a.emit("ADD R11,R10")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "S_LBA_HI")
    a.jnc_far("COPY_DST_HI")
    a.inc("R10")
    a.label("COPY_DST_HI")
    a.stvar("R10", "S_LBA_HI")
    a.ldvar("R10", "DST_DRV")
    a.stvar("R10", "S_DRV")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("WRITE_SECTOR")
    a.tst("R1")
    a.jnz_far("COPY_DISK_FAIL")
    a.ldvar("R10", "DST_SIC")
    a.inc("R10")
    a.stvar("R10", "DST_SIC")
    # sectors left -= 1 (32-bit)
    a.ldvar("R10", "DEC_LO")
    a.dec("R10")
    a.stvar("R10", "DEC_LO")
    a.jnc_far("COPY_LOOP")
    a.ldvar("R10", "DEC_HI")
    a.dec("R10")
    a.stvar("R10", "DEC_HI")
    a.jmp("COPY_LOOP")
    a.label("COPY_FINISH")
    a.call("CREATE_ENTRY")
    a.tst("R1")
    a.jnz_far("COPY_DISK_FAIL")
    a.jmp("PROMPT")

    a.raw()
    a.comment("CREATE_ENTRY: create the directory entry for NAME11 on")
    a.comment("DST_DRV at DST_DIRSEC/DST_DIROFF, first cluster")
    a.comment("DST_FIRST, size SRC_SIZE_LO/HI.  R1 = 0 ok, 1 error.")
    a.label("CREATE_ENTRY")
    a.push("R30")
    a.ldvar("R10", "DST_DRV")
    a.call("SET_DRIVE")
    a.stvar("R10", "S_DRV")
    a.ldvar("R10", "DST_DIRSEC_LO")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "DST_DIRSEC_HI")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("CE_ERR")
    # Zero entry, copy name, attr/cluster/size via packed-byte puts.
    a.li("R20", 0)
    a.label("COPY_ZERO_ENTRY")
    a.cmpi("R20", 32)
    a.jnc_far("COPY_NAME_INIT")
    a.ldvar("R10", "DST_DIROFF")
    a.emit("ADD R20,R10")
    a.li("R11", 0)
    a.push("R20")
    a.call("BUF_PUT_BYTE")
    a.pop("R20")
    a.inc("R20")
    a.jnear("COPY_ZERO_ENTRY")
    a.label("COPY_NAME_INIT")
    a.li("R20", 0)
    a.label("COPY_NAME")
    a.cmpi("R20", 11)
    a.jnc_far("COPY_ATTR")
    a.li("R11", "NAME11")
    a.emit("ADD R20,R11")
    a.emit("LOAD R11,R11")
    a.ldvar("R10", "DST_DIROFF")
    a.emit("ADD R20,R10")
    a.push("R20")
    a.call("BUF_PUT_BYTE")
    a.pop("R20")
    a.inc("R20")
    a.jnear("COPY_NAME")
    a.label("COPY_ATTR")
    a.ldvar("R10", "DST_DIROFF")
    a.addi("R10", 11)
    a.ldvar("R11", "CREATE_ATTR")
    a.call("BUF_PUT_BYTE")
    # first cluster + size as four little-endian words at +26.
    a.li("R20", 0)
    a.label("COPY_FIELDS")
    a.cmpi("R20", 3)
    a.jnc_far("COPY_FIELDS_DONE")
    a.li("R11", "DST_FIRST")
    a.emit("ADD R20,R11")
    a.emit("LOAD R11,R21")
    a.mov("R20", "R10")
    a.shl("R10", 1)
    a.ldvar("R11", "DST_DIROFF")
    a.emit("ADD R11,R10")
    a.addi("R10", 26)
    a.mov("R21", "R11")
    a.push("R20")
    a.push("R21")
    a.call("BUF_PUT_BYTE")
    a.pop("R21")
    a.pop("R20")
    a.mov("R20", "R10")
    a.shl("R10", 1)
    a.ldvar("R11", "DST_DIROFF")
    a.emit("ADD R11,R10")
    a.addi("R10", 27)
    a.shr("R21", 8)
    a.mov("R21", "R11")
    a.push("R20")
    a.call("BUF_PUT_BYTE")
    a.pop("R20")
    a.inc("R20")
    a.jnear("COPY_FIELDS")
    a.label("COPY_FIELDS_DONE")
    a.call("WRITE_SECTOR")       # S_* still describe the dir sector
    a.tst("R1")
    a.jnz_far("CE_ERR")
    a.li("R1", 0)
    a.jnear("CE_DONE")
    a.label("CE_ERR")
    a.li("R1", 1)
    a.label("CE_DONE")
    a.pop("R30")
    a.ret()
    a.label("COPY_EXISTS")
    a.li("R10", "MSG_EXISTS")
    a.jmp("ERR_PROMPT")
    a.label("COPY_NO_SPACE")
    a.li("R10", "MSG_NOSPACE")
    a.jmp("ERR_PROMPT")
    a.label("COPY_NO_SPACE_FAIL")
    a.call("COPY_CLEANUP")
    a.li("R10", "MSG_NOSPACE")
    a.jmp("ERR_PROMPT")
    a.label("COPY_DISK_FAIL")
    a.call("COPY_CLEANUP")
    a.li("R10", "MSG_DISKERR")
    a.jmp("ERR_PROMPT")

    a.raw()
    a.comment("ALLOC_LINK: allocate a cluster on CUR drive, link it")
    a.comment("after DST_PREV (DST_FIRST if first), T3 = cluster,")
    a.comment("DST_PREV = cluster, DST_SIC = 0.  R1 = 0 ok, 1 error.")
    a.label("ALLOC_LINK")
    a.push("R30")
    a.call("ALLOC_CLUSTER")      # R1 = new cluster, R2 = status
    a.tst("R2")
    a.jnz_far("AL_ERR")
    a.stvar("R1", "T3")
    a.ldvar("R10", "DST_FIRST")
    a.tst("R10")
    a.jnz_far("AL_LINK")
    a.ldvar("R10", "T3")
    a.stvar("R10", "DST_FIRST")
    a.label("AL_LINK")
    a.ldvar("R10", "DST_PREV")
    a.tst("R10")
    a.jz_far("AL_LINKED")
    a.ldvar("R11", "T3")
    a.call("SET_FAT")            # prev -> new
    a.tst("R1")
    a.jnz_far("AL_ERR")
    a.label("AL_LINKED")
    a.ldvar("R10", "T3")
    a.stvar("R10", "DST_PREV")
    a.li("R10", 0)
    a.stvar("R10", "DST_SIC")
    a.li("R1", 0)
    a.jnear("AL_DONE")
    a.label("AL_ERR")
    a.li("R1", 1)
    a.label("AL_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("COPY_CLEANUP: free a partially copied destination chain")
    a.comment("so a failed COPY does not leak clusters.")
    a.label("COPY_CLEANUP")
    a.push("R30")
    a.ldvar("R10", "DST_FIRST")
    a.tst("R10")
    a.jz_far("CC_DONE")
    a.ldvar("R10", "DST_DRV")
    a.call("SET_DRIVE")
    a.ldvar("R10", "DST_FIRST")
    a.call("FREE_CHAIN")
    a.label("CC_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("FIND_FREE_SLOT: first free/deleted root entry on CUR")
    a.comment("drive into DST_DIRSEC/DST_DIROFF.  R1 = 0 ok, 1 none,")
    a.comment("2 disk error.")
    a.label("FIND_FREE_SLOT")
    a.push("R30")
    a.ldvar_off("R10", "CUR", DP_ROOT_LO)
    a.stvar("R10", "DIR_SEC_LO")
    a.ldvar_off("R10", "CUR", DP_ROOT_HI)
    a.stvar("R10", "DIR_SEC_HI")
    a.ldvar_off("R10", "CUR", DP_ROOT_SECS)
    a.stvar("R10", "DIR_LEFT")
    a.label("FFS_SECTOR")
    a.ldvar("R10", "DIR_LEFT")
    a.tst("R10")
    a.jz_far("FFS_NONE")
    a.ldvar("R10", "CURDRV")
    a.stvar("R10", "S_DRV")
    a.ldvar("R10", "DIR_SEC_LO")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "DIR_SEC_HI")
    a.stvar("R10", "S_LBA_HI")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("READ_SECTOR")
    a.tst("R1")
    a.jnz_far("FFS_ERR")
    a.li("R10", 0)
    a.stvar("R10", "DIR_OFF")
    a.label("FFS_ENTRY")
    a.ldvar("R10", "DIR_OFF")
    a.cmpi("R10", 512)
    a.jnc_far("FFS_NEXT_SECTOR")
    a.call("BUF_BYTE")
    a.tst("R1")
    a.jz_far("FFS_FOUND")
    a.cmpi("R1", 0xE5)
    a.jz_far("FFS_FOUND")
    a.ldvar("R10", "DIR_OFF")
    a.addi("R10", 32)
    a.stvar("R10", "DIR_OFF")
    a.jnear("FFS_ENTRY")
    a.label("FFS_NEXT_SECTOR")
    a.ldvar("R10", "DIR_SEC_LO")
    a.inc("R10")
    a.stvar("R10", "DIR_SEC_LO")
    a.jnc_far("FFS_SEC_HI")
    a.ldvar("R10", "DIR_SEC_HI")
    a.inc("R10")
    a.stvar("R10", "DIR_SEC_HI")
    a.label("FFS_SEC_HI")
    a.ldvar("R10", "DIR_LEFT")
    a.dec("R10")
    a.stvar("R10", "DIR_LEFT")
    a.jnear("FFS_SECTOR")
    a.label("FFS_FOUND")
    a.ldvar("R10", "DIR_SEC_LO")
    a.stvar("R10", "DST_DIRSEC_LO")
    a.ldvar("R10", "DIR_SEC_HI")
    a.stvar("R10", "DST_DIRSEC_HI")
    a.ldvar("R10", "DIR_OFF")
    a.stvar("R10", "DST_DIROFF")
    a.li("R1", 0)
    a.jnear("FFS_DONE")
    a.label("FFS_NONE")
    a.li("R1", 1)
    a.jnear("FFS_DONE")
    a.label("FFS_ERR")
    a.li("R1", 2)
    a.label("FFS_DONE")
    a.pop("R30")
    a.ret()

    # ---- FORMAT R: ---------------------------------------------------
    a.raw()
    a.comment("ZERO_BUF: zero the packed 256-word sector buffer.")
    a.label("ZERO_BUF")
    a.li("R10", "BUF")
    a.li("R11", 256)
    a.li("R12", 0)
    a.label("ZB_LOOP")
    a.emit("STORE R12,R10")
    a.inc("R10")
    a.dec("R11")
    a.jnz_far("ZB_LOOP")
    a.ret()

    a.raw()
    a.comment("FORMAT_R: write a fresh FAT16 volume to the PSRAM RAM")
    a.comment("disk: 4 MB, 8192 sectors, spc=1, reserved=1, 2 FATs of")
    a.comment("32 sectors, 512 root entries (32 sectors), data at")
    a.comment("sector 97.  Then mount R:.  R1 = 0 ok, 1 error.")
    a.label("FORMAT_R")
    a.push("R30")

    _buf_bytes = {}

    def set_buf(off, val):
        _buf_bytes[off] = val

    def flush_buf():
        words = {}
        for off, val in _buf_bytes.items():
            words[off // 2] = words.get(off // 2, 0) | (
                val << (8 if off % 2 else 0))
        for woff in sorted(words):
            a.li("R26", "BUF+%d" % woff)
            a.li("R27", words[woff])
            a.emit("STORE R27,R26")
        _buf_bytes.clear()

    def write_r_sector(sec_reg):
        flush_buf()
        a.li("R10", 1)
        a.stvar("R10", "S_DRV")
        a.stvar(sec_reg, "S_LBA_LO")
        a.li("R10", 0)
        a.stvar("R10", "S_LBA_HI")
        a.li("R10", "BUF")
        a.stvar("R10", "S_BUF")
        a.call("WRITE_SECTOR")

    a.call("ZERO_BUF")
    _buf_bytes.clear()
    set_buf(0, 0xEB)
    set_buf(1, 0x3C)
    set_buf(2, 0x90)
    for i, ch in enumerate("F00DOS  "):
        set_buf(3 + i, ord(ch))
    set_buf(11, 0x00)
    set_buf(12, 0x02)            # 512 bytes/sector
    set_buf(13, 1)               # sectors/cluster
    set_buf(14, 1)               # reserved sectors
    set_buf(16, 2)               # FATs
    set_buf(17, 0x00)
    set_buf(18, 0x02)            # 512 root entries
    set_buf(19, 0x00)
    set_buf(20, 0x20)            # 8192 total sectors
    set_buf(21, 0xF8)            # media
    set_buf(22, 32)              # sectors/FAT
    set_buf(24, 63)              # sectors/track (cosmetic)
    set_buf(26, 255)             # heads (cosmetic)
    set_buf(38, 0x29)            # extended boot signature
    set_buf(39, 0x0D)
    set_buf(40, 0xF0)            # volume id 0x0000F00D
    for i, ch in enumerate("F00 RAMDISK"):
        set_buf(43 + i, ord(ch))
    for i, ch in enumerate("FAT16   "):
        set_buf(54 + i, ord(ch))
    set_buf(510, 0x55)
    set_buf(511, 0xAA)
    a.li("R20", 0)
    write_r_sector("R20")
    a.tst("R1")
    a.jnz_far("FR_DONE")
    # First sector of each FAT: media byte + end-of-chain markers.
    a.call("ZERO_BUF")
    _buf_bytes.clear()
    set_buf(0, 0xF8)
    set_buf(1, 0xFF)
    set_buf(2, 0xFF)
    set_buf(3, 0xFF)
    a.li("R20", 1)
    write_r_sector("R20")
    a.tst("R1")
    a.jnz_far("FR_DONE")
    a.li("R20", 33)
    write_r_sector("R20")
    a.tst("R1")
    a.jnz_far("FR_DONE")
    # Zero the rest of both FATs and the root directory:
    # sectors 2..32, 34..64 and 65..96.
    a.call("ZERO_BUF")
    _buf_bytes.clear()
    for first, last in ((2, 32), (34, 96)):
        a.li("R20", first)
        loop = a.uniq("FR_ZERO")
        done = a.uniq("FR_ZERO_DONE")
        a.label(loop)
        a.cmpi("R20", last + 1)
        a.jnc_far(done)
        a.push("R20")
        write_r_sector("R20")
        a.pop("R20")
        a.tst("R1")
        a.jnz_far("FR_DONE")
        a.inc("R20")
        a.jnear(loop)
        a.label(done)
    a.li("R10", 0)
    a.stvar("R10", "FAT_CACHE_VALID")
    a.li("R10", 1)
    a.call("MOUNT")
    a.label("FR_DONE")
    a.pop("R30")
    a.ret()


    # ---- DOS API (SYSCALL services) ----------------------------------
    a.raw()
    a.comment("API_DISPATCH: R1 = function 0xF001-0xF006 (args in")
    a.comment("API_A2..A4), result in R1.  See dos/README.md API table.")
    a.comment("Names/buffers are packed bytes, two per word LE.")

    def packed_fetch(src, index, dst):
        # dst = packed byte at src[index] via PACKED_FETCH
        # (R20=src, R22=index -> R12); src/index preserved.
        if src != "R20":
            a.mov(src, "R20")
        if index != "R22":
            a.push("R22")
            a.mov(index, "R22")
            a.call("PACKED_FETCH")
            a.pop("R22")
        else:
            a.call("PACKED_FETCH")
        if dst != "R12":
            a.mov("R12", dst)

    def packed_store(dst_addr, index, val):
        # packed byte dst_addr[index] = val via PACKED_STORE
        # (R21=dst, R23=index, R12=val); dst/index preserved.
        if val != "R12":
            a.mov(val, "R12")
        if dst_addr != "R21":
            a.mov(dst_addr, "R21")
        if index != "R23":
            a.push("R23")
            a.mov(index, "R23")
            a.call("PACKED_STORE")
            a.pop("R23")
        else:
            a.call("PACKED_STORE")

    a.label("PACKED_FETCH")
    a.mov("R22", "R12")
    a.shr("R12", 1)
    a.emit("ADD R20,R12")
    a.emit("LOAD R12,R12")
    a.mov("R22", "R27")
    a.andi("R27", 1)
    a.tst("R27")
    a.jz_far("PKF_DONE")
    a.shr("R12", 8)
    a.label("PKF_DONE")
    a.andi("R12", 255)
    a.ret()

    a.label("PACKED_STORE")
    a.mov("R23", "R24")
    a.shr("R24", 1)
    a.emit("ADD R21,R24")
    a.mov("R23", "R27")
    a.andi("R27", 1)
    a.tst("R27")
    a.jnz_far("PKS_ODD")
    a.emit("STORE R12,R24")
    a.ret()
    a.label("PKS_ODD")
    a.emit("LOAD R24,R26")
    a.mov("R12", "R27")
    a.shl("R27", 8)
    a.emit("OR R27,R26")
    a.emit("STORE R26,R24")
    a.ret()

    a.label("API_DISPATCH")
    a.push("R30")
    a.cmpi("R1", 0xF003)
    a.jnc_far("API_NOT_GETKEY")
    a.subi("R1", 0xF001)         # 0 blocking, 1 non-blocking
    a.stvar("R1", "GK_NB")
    a.call("GETKEY")
    a.li("R10", 0)
    a.stvar("R10", "GK_NB")
    a.jnear("API_DONE")
    a.label("API_NOT_GETKEY")
    a.cmpi("R1", 0xF006)
    a.jnz_far("API_FILE_OP")
    # getargs: copy ARGS (byte per word) packed to API_A2, max API_A3.
    a.li("R20", "ARGS")
    a.ldvar("R21", "API_A2")
    a.ldvar("R22", "API_A3")
    a.li("R23", 0)               # count
    a.label("API_ARGS_LOOP")
    a.mov("R22", "R10")
    a.dec("R10")                 # max-1
    a.cmpr("R23", "R10")
    a.jnc_far("API_ARGS_TERM")   # count >= max-1
    a.emit("LOAD R20,R12")
    packed_store("R21", "R23", "R12")
    a.tst("R12")
    a.jz_far("API_ARGS_DONE")
    a.inc("R20")
    a.inc("R23")
    a.jnear("API_ARGS_LOOP")
    a.label("API_ARGS_TERM")
    a.li("R12", 0)
    packed_store("R21", "R23", "R12")
    a.label("API_ARGS_DONE")
    a.mov("R23", "R1")
    a.jnear("API_DONE")
    a.label("API_FILE_OP")
    a.call("API_PARSE_NAME")
    a.tst("R1")
    a.jnz_far("API_ERR")
    a.ldvar("R10", "API_FN")
    a.cmpi("R10", 0xF003)
    a.jz_far("API_READ")
    a.cmpi("R10", 0xF004)
    a.jz_far("API_WRITE")
    a.cmpi("R10", 0xF005)
    a.jnz_far("API_ERR")
    # delete
    a.call("FIND_FILE")
    a.tst("R1")
    a.jnz_far("API_ERR")
    a.call("DELETE_FOUND")
    a.tst("R1")
    a.jnz_far("API_ERR")
    a.li("R1", 0)
    a.jnear("API_DONE")
    a.label("API_ERR")
    a.li("R1", 0xFFFF)
    a.label("API_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("API_PARSE_NAME: packed name at API_A2 -> NAME11/NAME_DRV,")
    a.comment("CUR drive selected and valid.  R1 = 0 ok, 1 error.")
    a.label("API_PARSE_NAME")
    a.push("R30")
    a.ldvar("R20", "API_A2")
    a.li("R21", "LINE")
    a.li("R22", 0)
    a.label("API_NAME_LOOP")
    a.cmpi("R22", 79)
    a.jnc_far("API_NAME_TERM")
    packed_fetch("R20", "R22", "R12")
    a.li("R10", "LINE")
    a.emit("ADD R22,R10")
    a.emit("STORE R12,R10")
    a.tst("R12")
    a.jz_far("API_NAME_PARSE")
    a.inc("R22")
    a.jnear("API_NAME_LOOP")
    a.label("API_NAME_TERM")
    a.li("R12", 0)
    a.li("R10", "LINE+79")
    a.emit("STORE R12,R10")
    a.label("API_NAME_PARSE")
    a.li("R10", "LINE")
    a.stvar("R10", "PARSE_PTR")
    a.li("R10", 0)
    a.stvar("R10", "NAME_DEFEXT")
    a.call("PARSE_FILENAME")
    a.tst("R1")
    a.jnz_far("API_NAME_DONE")
    a.ldvar("R10", "NAME_DRV")
    a.call("SET_DRIVE")
    a.ldvar_off("R10", "CUR", DP_VALID)
    a.tst("R10")
    a.jnz_far("API_NAME_OK")
    a.li("R1", 1)
    a.jnear("API_NAME_DONE")
    a.label("API_NAME_OK")
    a.li("R1", 0)
    a.label("API_NAME_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("API_READ: file -> packed bytes at API_A3, max API_A4.")
    a.label("API_READ")
    a.call("FIND_FILE")
    a.tst("R1")
    a.jnz_far("API_ERR")
    a.call("OPEN_READER")
    a.li("R10", 0)
    a.stvar("R10", "API_COUNT")
    a.label("API_READ_LOOP")
    a.ldvar("R10", "API_COUNT")
    a.ldvar("R11", "API_A4")
    a.cmpr("R10", "R11")
    a.jnc_far("API_READ_DONE")   # count >= max
    a.call("READ_BYTE")          # R1 byte, R2 status
    a.cmpi("R2", 1)
    a.jz_far("API_READ_DONE")    # EOF
    a.tst("R2")
    a.jnz_far("API_READ_DISKERR")
    a.ldvar("R21", "API_A3")
    a.ldvar("R23", "API_COUNT")
    packed_store("R21", "R23", "R1")
    a.inc("R23")
    a.stvar("R23", "API_COUNT")
    a.jnear("API_READ_LOOP")
    a.label("API_READ_DISKERR")
    a.ldvar("R10", "API_COUNT")
    a.tst("R10")
    a.jz_far("API_ERR")
    a.label("API_READ_DONE")
    a.ldvar("R1", "API_COUNT")
    a.jnear("API_DONE")

    a.raw()
    a.comment("API_WRITE: packed bytes at API_A3, length API_A4,")
    a.comment("create/truncate NAME11 on NAME_DRV.")
    a.label("API_WRITE")
    a.call("FIND_FILE")
    a.cmpi("R1", 2)
    a.jz_far("API_ERR")
    a.tst("R1")
    a.jnz_far("API_WRITE_NEW")
    a.call("DELETE_FOUND")
    a.tst("R1")
    a.jnz_far("API_ERR")
    a.label("API_WRITE_NEW")
    a.call("FIND_FREE_SLOT")
    a.tst("R1")
    a.jnz_far("API_ERR")
    a.ldvar("R10", "NAME_DRV")
    a.stvar("R10", "DST_DRV")
    a.li("R10", 0)
    a.stvar("R10", "DST_FIRST")
    a.li("R10", 0x20)
    a.stvar("R10", "CREATE_ATTR")
    a.li("R10", 0)
    a.stvar("R10", "DST_PREV")
    a.stvar("R10", "DST_SIC")
    a.ldvar("R10", "API_A4")
    a.stvar("R10", "SRC_SIZE_LO")
    a.stvar("R10", "WR_LEN")
    a.li("R10", 0)
    a.stvar("R10", "SRC_SIZE_HI")
    a.stvar("R10", "WR_POS")
    a.ldvar("R10", "API_A3")
    a.stvar("R10", "WR_SRC")
    a.label("API_WRITE_SECTOR")
    a.ldvar("R10", "WR_POS")
    a.ldvar("R11", "WR_LEN")
    a.cmpr("R10", "R11")
    a.jnc_far("API_WRITE_FINISH")
    # Allocate first: FAT shares BUF with the data being filled.
    a.ldvar("R10", "DST_SIC")
    a.tst("R10")
    a.jz_far("API_WRITE_NEWCLUS")
    a.ldvar_off("R11", "CUR", DP_SPC)
    a.cmpr("R10", "R11")
    a.jc_far("API_WRITE_FILLBUF")
    a.label("API_WRITE_NEWCLUS")
    a.call("ALLOC_LINK")
    a.tst("R1")
    a.jnz_far("API_WRITE_FAIL")
    a.label("API_WRITE_FILLBUF")
    a.call("ZERO_BUF")
    _buf_bytes.clear()
    a.li("R23", 0)               # byte in sector
    a.label("API_WRITE_FILL")
    a.cmpi("R23", 512)
    a.jnc_far("API_WRITE_PUT")
    a.ldvar("R10", "WR_POS")
    a.ldvar("R11", "WR_LEN")
    a.cmpr("R10", "R11")
    a.jnc_far("API_WRITE_PUT")
    a.ldvar("R20", "WR_SRC")
    packed_fetch("R20", "R10", "R12")
    a.mov("R23", "R10")
    a.mov("R12", "R11")
    a.push("R23")
    a.call("BUF_PUT_BYTE")
    a.pop("R23")
    a.ldvar("R10", "WR_POS")
    a.inc("R10")
    a.stvar("R10", "WR_POS")
    a.inc("R23")
    a.jnear("API_WRITE_FILL")
    a.label("API_WRITE_PUT")
    a.ldvar("R10", "T3")
    a.call("CLUSTER_LBA")
    a.ldvar("R10", "S_LBA_LO")
    a.ldvar("R11", "DST_SIC")
    a.emit("ADD R11,R10")
    a.stvar("R10", "S_LBA_LO")
    a.ldvar("R10", "S_LBA_HI")
    a.jnc_far("API_WRITE_HI")
    a.inc("R10")
    a.label("API_WRITE_HI")
    a.stvar("R10", "S_LBA_HI")
    a.ldvar("R10", "DST_DRV")
    a.stvar("R10", "S_DRV")
    a.li("R10", "BUF")
    a.stvar("R10", "S_BUF")
    a.call("WRITE_SECTOR")
    a.tst("R1")
    a.jnz_far("API_WRITE_FAIL")
    a.ldvar("R10", "DST_SIC")
    a.inc("R10")
    a.stvar("R10", "DST_SIC")
    a.jnear("API_WRITE_SECTOR")
    a.label("API_WRITE_FINISH")
    a.call("CREATE_ENTRY")
    a.tst("R1")
    a.jnz_far("API_WRITE_FAIL")
    a.li("R1", 0)
    a.jnear("API_DONE")
    a.label("API_WRITE_FAIL")
    a.call("COPY_CLEANUP")
    a.jnear("API_ERR")

    # ---- trap handler ------------------------------------------------
    a.raw()
    a.comment("TRAP_HANDLER: SYSCALL with R1=0xF001..0xF006 is a DOS")
    a.comment("API call (returns to the program); other SYSCALLs exit")
    a.comment("(newline + re-prompt); any other trap (illegal")
    a.comment("instruction) prints TRAP ERROR.  SR0 is read and cleared")
    a.comment("back to supervisor-only in one SUPERSWAP.")
    a.label("TRAP_HANDLER")
    a.li("R0", CONSOLE)
    a.li("R25", UART)
    a.li("R28", "STACK")
    a.li("R26", 16)              # SR_SUPER
    a.emit("SUPERSWAP SR0,R26", "R26 = old SR0, SR0 = super only")
    a.mov("R26", "R10")
    a.andi("R10", 8)             # SR_SOFTINT
    a.tst("R10")
    a.jz_far("TRAP_BAD")
    # DOS API?  R1 in 0xF001..0xF006 (0xF007 = exit, R1=0 = exit).
    a.cmpi("R1", 0xF001)
    a.jc_far("TRAP_EXIT")
    a.cmpi("R1", 0xF007)
    a.jnc_far("TRAP_EXIT")
    a.stvar("R1", "API_FN")
    a.stvar("R2", "API_A2")
    a.stvar("R3", "API_A3")
    a.stvar("R4", "API_A4")
    a.li("R26", "TRAPSTACK")
    a.emit("LOAD R26,R10", "return PC pushed by SYSCALL trap")
    a.stvar("R10", "API_RET")
    a.li("R26", "TRAPSTACK")
    a.emit("SUPERSWAP SR1,R26", "reset trap stack for next call")
    a.ldvar("R1", "API_FN")
    a.call("API_DISPATCH")
    a.li("R0", CONSOLE)
    a.li("R25", UART)
    a.ldvar("R29", "API_RET")
    a.emit("JUMPABS R29", "return to program, result in R1")
    a.label("TRAP_EXIT")
    a.li("R1", 10)
    a.call("PUTC")
    a.jmp("PROMPT")
    a.label("TRAP_BAD")
    a.li("R10", "MSG_TRAP")
    a.call("PUTS")
    a.jmp("PROMPT")

    return a.render(), data


# ----------------------------------------------------------------------
# Boot ROM
# ----------------------------------------------------------------------

BOOT_ORG = 0x6000
BOOT_BUF_ORG = 0x2000    # program area: clear of the DOS image (<0x2000)
# Tang hardware placement: boot code sits just above the DOS image
# (<0x2000) in the BSRAM-initialised unified RAM, buffers above the
# boot code (which must end below 0x2800; verify() checks this).
TANG_BOOT_ORG = 0x2000
TANG_BOOT_BUF_ORG = 0x2800

BOOT_VARS = [
    "B_LBA_LO", "B_LBA_HI", "B_BUF",
    "B_FAT_LO", "B_FAT_HI", "B_ROOT_LO", "B_ROOT_HI",
    "B_DATA_LO", "B_DATA_HI", "B_ROOT_SECS", "B_SPC",
    "B_CLUS", "B_SIZE_LO", "B_SIZE_HI", "B_DEST",
    "B_REM_LO", "B_REM_HI", "B_SIC",
    "B_DIRSEC_LO", "B_DIRSEC_HI", "B_LEFT", "B_OFF",
    "B_T1", "B_T2", "B_T3", "B_T4", "B_T5",
]


def build_boot_data(buf_org=BOOT_BUF_ORG):
    d = Data(buf_org)
    d.reserve("BBUF", 512, "sector buffer (program area, clear of DOS)")
    d.reserve("BBUF2", 512, "FAT sector buffer")
    for v in BOOT_VARS:
        d.var(v)
    d.reserve("B_STACK", 64, "boot software stack (R28)")
    return d


def build_boot(org=BOOT_ORG, buf_org=BOOT_BUF_ORG):
    """Boot ROM source at the given code/buffer placement.

    The defaults reproduce boot.f00 (simulator) byte for byte;
    build_boot(TANG_BOOT_ORG, TANG_BOOT_BUF_ORG) is boot_tang.f00
    for the Tang BSRAM-init image.  Only the header comment, the
    CODEORG and the buffer/variable addresses differ: relative
    branches resolve identically, so the code size is the same.
    """
    data = build_boot_data(buf_org)
    a = Asm()
    if org == BOOT_ORG and buf_org == BOOT_BUF_ORG:
        a.comment("boot.f00 - f00 boot ROM.  GENERATED by dos/gen_dos.py; do not edit.")
        a.comment("Org 0x6000 (simulator placement; BSRAM init on hardware).")
        a.comment("Initialises SD, parses the FAT16 BPB, finds DOS.SYS in the")
        a.comment("root directory, follows its cluster chain loading the file")
        a.comment("bytes packed little-endian into RAM words from 0x0000, then")
        a.comment("jumps to 0x0000.  Any failure prints NO DOS and halts.")
        a.comment("Buffers live in the program area (0x2000+) so loading the")
        a.comment("DOS image below 0x2000 cannot overwrite them.")
    else:
        a.comment("boot_tang.f00 - f00 boot ROM, Tang placement.")
        a.comment("GENERATED by dos/gen_dos.py; do not edit.")
        a.comment("Org %#06x, buffers %#06x: BSRAM-initialised in the Tang"
                  % (org, buf_org))
        a.comment("bitstream (vhdl-implementation/tang/f00_boot_init.vhd,")
        a.comment("also generated by gen_dos.py) and reached via the stub")
        a.comment("at 0x0000 (LOADIMM R29,%#06x; JUMPABS R29)." % org)
        a.comment("Initialises SD (TF card), parses the FAT16 BPB, finds")
        a.comment("DOS.SYS in the root directory, follows its cluster chain")
        a.comment("loading the file bytes packed little-endian into RAM")
        a.comment("words from 0x0000, then jumps to 0x0000.  Any failure")
        a.comment("prints NO DOS and halts.  Buffers at %#06x are clear of"
                  % buf_org)
        a.comment("the DOS image (below 0x2000) and of this boot code.")
    a.raw()
    for line in data.lines:
        a.raw(line)
    a.raw()
    a.comment("---- code ----")
    a.raw("CODEORG %d" % org)
    a.raw()
    a.label("BOOT_START")
    a.li("R0", CONSOLE)
    a.li("R25", UART)
    a.li("R28", "B_STACK")
    # SD INIT.
    a.mmio_wi(SD_CTRL, 1)
    a.call("B_SD_POLL")
    a.tst("R1")
    a.jnz_far("BOOT_FAIL")
    # Read sector 0.
    a.li("R10", 0)
    a.stvar("R10", "B_LBA_LO")
    a.stvar("R10", "B_LBA_HI")
    a.li("R10", "BBUF")
    a.stvar("R10", "B_BUF")
    a.call("B_SD_READ")
    a.tst("R1")
    a.jnz_far("BOOT_FAIL")
    a.li("R10", 510)
    a.call("B_BUF_BYTE")
    a.cmpi("R1", 0x55)
    a.jnz_far("BOOT_FAIL")
    a.li("R10", 511)
    a.call("B_BUF_BYTE")
    a.cmpi("R1", 0xAA)
    a.jnz_far("BOOT_FAIL")
    a.li("R10", 11)
    a.call("B_BUF_WORD16")
    a.cmpi("R1", 512)
    a.jnz_far("BOOT_FAIL")
    # BPB fields: spc, reserved, nfats, root entries, fatsz.
    a.li("R10", 13)
    a.call("B_BUF_BYTE")
    a.stvar("R1", "B_SPC")
    a.tst("R1")
    a.jz_far("BOOT_FAIL")
    a.li("R10", 14)
    a.call("B_BUF_WORD16")
    a.stvar("R1", "B_T1")        # reserved
    a.stvar("R1", "B_FAT_LO")
    a.li("R10", 0)
    a.stvar("R10", "B_FAT_HI")
    a.li("R10", 16)
    a.call("B_BUF_BYTE")
    a.stvar("R1", "B_T2")        # nfats
    a.tst("R1")
    a.jz_far("BOOT_FAIL")
    a.li("R10", 17)
    a.call("B_BUF_WORD16")
    a.shr("R1", 4)
    a.stvar("R1", "B_ROOT_SECS")
    a.li("R10", 22)
    a.call("B_BUF_WORD16")
    a.stvar("R1", "B_T3")        # fatsz
    a.tst("R1")
    a.jz_far("BOOT_FAIL")
    # root_lba = reserved + nfats*fatsz; data_lba = root + root_secs.
    a.ldvar("R10", "B_T1")
    a.stvar("R10", "B_ROOT_LO")
    a.li("R10", 0)
    a.stvar("R10", "B_ROOT_HI")
    a.ldvar("R11", "B_T2")
    a.label("BOOT_FATS")
    a.tst("R11")
    a.jz_far("BOOT_ROOT_DONE")
    a.ldvar("R10", "B_ROOT_LO")
    a.ldvar("R12", "B_T3")
    a.emit("ADD R12,R10")
    a.stvar("R10", "B_ROOT_LO")
    a.jnc_far("BOOT_FATS_NC")
    a.ldvar("R10", "B_ROOT_HI")
    a.inc("R10")
    a.stvar("R10", "B_ROOT_HI")
    a.label("BOOT_FATS_NC")
    a.dec("R11")
    a.jnear("BOOT_FATS")
    a.label("BOOT_ROOT_DONE")
    a.ldvar("R10", "B_ROOT_LO")
    a.ldvar("R11", "B_ROOT_SECS")
    a.emit("ADD R11,R10")
    a.stvar("R10", "B_DATA_LO")
    a.ldvar("R10", "B_ROOT_HI")
    a.jnc_far("BOOT_DATA_HI")
    a.inc("R10")
    a.label("BOOT_DATA_HI")
    a.stvar("R10", "B_DATA_HI")
    # Scan root directory for DOS.SYS.
    a.ldvar("R10", "B_ROOT_LO")
    a.stvar("R10", "B_DIRSEC_LO")
    a.ldvar("R10", "B_ROOT_HI")
    a.stvar("R10", "B_DIRSEC_HI")
    a.ldvar("R10", "B_ROOT_SECS")
    a.stvar("R10", "B_LEFT")
    a.label("BOOT_DIR_SECTOR")
    a.ldvar("R10", "B_LEFT")
    a.tst("R10")
    a.jz_far("BOOT_FAIL")
    a.ldvar("R10", "B_DIRSEC_LO")
    a.stvar("R10", "B_LBA_LO")
    a.ldvar("R10", "B_DIRSEC_HI")
    a.stvar("R10", "B_LBA_HI")
    a.li("R10", "BBUF")
    a.stvar("R10", "B_BUF")
    a.call("B_SD_READ")
    a.tst("R1")
    a.jnz_far("BOOT_FAIL")
    a.li("R10", 0)
    a.stvar("R10", "B_OFF")
    a.label("BOOT_DIR_ENTRY")
    a.ldvar("R10", "B_OFF")
    a.cmpi("R10", 512)
    a.jnc_far("BOOT_DIR_NEXT_SECTOR")
    a.call("B_BUF_BYTE")
    a.tst("R1")
    a.jz_far("BOOT_FAIL")        # end of directory: no DOS
    a.cmpi("R1", 0xE5)
    a.jz_far("BOOT_DIR_NEXT_ENTRY")
    for i, ch in enumerate("DOS     SYS"):
        a.ldvar("R10", "B_OFF")
        if i:
            a.addi("R10", i)
        a.call("B_BUF_BYTE")
        a.cmpi("R1", ord(ch))
        a.jnz_far("BOOT_DIR_NEXT_ENTRY")
    # Found: first cluster at +26, size at +28.
    a.ldvar("R10", "B_OFF")
    a.addi("R10", 26)
    a.call("B_BUF_WORD16")
    a.stvar("R1", "B_CLUS")
    a.ldvar("R10", "B_OFF")
    a.addi("R10", 28)
    a.call("B_BUF_WORD16")
    a.stvar("R1", "B_SIZE_LO")
    a.stvar("R1", "B_REM_LO")
    a.ldvar("R10", "B_OFF")
    a.addi("R10", 30)
    a.call("B_BUF_WORD16")
    a.stvar("R1", "B_SIZE_HI")
    a.stvar("R1", "B_REM_HI")
    # Size must be nonzero and fit below 0x2000 words (16 KiB).
    a.tst("R1")
    a.jnz_far("BOOT_FAIL")
    a.ldvar("R10", "B_SIZE_LO")
    a.tst("R10")
    a.jz_far("BOOT_FAIL")
    a.cmpi("R10", 0x4001)
    a.jnc_far("BOOT_FAIL")
    a.li("R10", 0)
    a.stvar("R10", "B_DEST")
    a.label("BOOT_LOAD_CLUSTER")
    a.li("R10", 0)
    a.stvar("R10", "B_SIC")
    a.label("BOOT_LOAD_SECTOR")
    a.ldvar("R10", "B_REM_LO")
    a.ldvar("R11", "B_REM_HI")
    a.emit("OR R11,R10")
    a.tst("R10")
    a.jz_far("BOOT_GO")
    a.ldvar("R10", "B_SIC")
    a.ldvar("R11", "B_SPC")
    a.cmpr("R10", "R11")
    a.jc_far("BOOT_LOAD_READ")
    # Next cluster via FAT.
    a.ldvar("R10", "B_CLUS")
    a.call("B_NEXT_CLUSTER")
    a.tst("R2")
    a.jnz_far("BOOT_FAIL")
    a.cmpi("R1", 0xFFF8)
    a.jnc_far("BOOT_FAIL")
    a.cmpi("R1", 2)
    a.jc_far("BOOT_FAIL")
    a.stvar("R1", "B_CLUS")
    a.jmp("BOOT_LOAD_CLUSTER")
    a.label("BOOT_LOAD_READ")
    a.ldvar("R10", "B_CLUS")
    a.cmpi("R10", 2)
    a.jc_far("BOOT_FAIL")
    a.call("B_CLUSTER_LBA")
    a.ldvar("R10", "B_LBA_LO")
    a.ldvar("R11", "B_SIC")
    a.emit("ADD R11,R10")
    a.stvar("R10", "B_LBA_LO")
    a.ldvar("R10", "B_LBA_HI")
    a.jnc_far("BOOT_LOAD_HI")
    a.inc("R10")
    a.label("BOOT_LOAD_HI")
    a.stvar("R10", "B_LBA_HI")
    a.li("R10", "BBUF")
    a.stvar("R10", "B_BUF")
    a.call("B_SD_READ")
    a.tst("R1")
    a.jnz_far("BOOT_FAIL")
    a.ldvar("R10", "B_SIC")
    a.inc("R10")
    a.stvar("R10", "B_SIC")
    # Copy 256 packed words from BBUF to B_DEST, honouring B_REM.
    a.li("R20", 0)               # byte offset in BBUF
    a.label("BOOT_COPY")
    a.cmpi("R20", 512)
    a.jnc_far("BOOT_LOAD_SECTOR")
    a.ldvar("R10", "B_REM_LO")
    a.ldvar("R11", "B_REM_HI")
    a.emit("OR R11,R10")
    a.tst("R10")
    a.jz_far("BOOT_GO")
    a.li("R11", "BBUF")
    a.emit("ADD R20,R11")
    a.emit("LOAD R11,R12")       # low byte
    a.inc("R11")
    a.emit("LOAD R11,R13")       # high byte
    a.shl("R13", 8)
    a.emit("ADD R13,R12")
    a.ldvar("R11", "B_DEST")
    a.emit("STORE R12,R11")
    a.inc("R11")
    a.stvar("R11", "B_DEST")
    a.addi("R20", 2)
    # remaining -= 2, saturating at zero for an odd final byte.
    for _ in range(2):
        a.ldvar("R10", "B_REM_LO")
        a.ldvar("R11", "B_REM_HI")
        a.emit("OR R11,R10")
        a.tst("R10")
        a.jz_far("BOOT_COPY")
        a.ldvar("R10", "B_REM_LO")
        a.dec("R10")
        a.stvar("R10", "B_REM_LO")
        rem_ok = a.uniq("BOOT_REM_OK")
        a.jnc_far(rem_ok)
        a.ldvar("R10", "B_REM_HI")
        a.dec("R10")
        a.stvar("R10", "B_REM_HI")
        a.label(rem_ok)
    a.jnear("BOOT_COPY")
    a.label("BOOT_GO")
    a.li("R29", 0)
    a.emit("JUMPABS R29", "enter DOS at 0x0000")
    a.label("BOOT_DIR_NEXT_ENTRY")
    a.ldvar("R10", "B_OFF")
    a.addi("R10", 32)
    a.stvar("R10", "B_OFF")
    a.jmp("BOOT_DIR_ENTRY")
    a.label("BOOT_DIR_NEXT_SECTOR")
    a.ldvar("R10", "B_DIRSEC_LO")
    a.inc("R10")
    a.stvar("R10", "B_DIRSEC_LO")
    a.jnc_far("BOOT_DIR_SEC_HI")
    a.ldvar("R10", "B_DIRSEC_HI")
    a.inc("R10")
    a.stvar("R10", "B_DIRSEC_HI")
    a.label("BOOT_DIR_SEC_HI")
    a.ldvar("R10", "B_LEFT")
    a.dec("R10")
    a.stvar("R10", "B_LEFT")
    a.jmp("BOOT_DIR_SECTOR")
    a.label("BOOT_FAIL")
    for ch in "NO DOS\n":
        a.li("R1", ord(ch))
        a.call("B_PUTC")
    a.label("BOOT_HALT")
    a.emit("JUMPRIMM BOOT_HALT", "halt: self-jump")

    # Boot helpers (lean versions of the DOS routines).
    a.raw()
    a.comment("B_PUTC: R1 = char to console + UART, LF becomes CR+LF.")
    a.label("B_PUTC")
    a.cmpi("R1", 10)
    a.jnz_far("B_PUTC_RAW")
    a.li("R26", 13)
    a.emit("STORE R26,R0")
    a.emit("STORE R26,R25")
    a.label("B_PUTC_RAW")
    a.emit("STORE R1,R0")
    a.emit("STORE R1,R25")
    a.ret()

    a.raw()
    a.comment("B_SD_POLL: wait for SD busy to clear; R1 = 1 on error/timeout.")
    a.label("B_SD_POLL")
    a.li("R10", 0xFFFF)
    a.label("B_POLL_LOOP")
    a.mmio_r(SD_CTRL, "R11")
    a.mov("R11", "R12")
    a.andi("R12", 2)
    a.tst("R12")
    a.jz_far("B_POLL_DONE")
    a.dec("R10")
    a.jnz_far("B_POLL_LOOP")
    a.li("R1", 1)
    a.ret()
    a.label("B_POLL_DONE")
    a.andi("R11", 4)
    a.tst("R11")
    a.jz_far("B_POLL_OK")
    a.li("R1", 1)
    a.ret()
    a.label("B_POLL_OK")
    a.li("R1", 0)
    a.ret()

    a.raw()
    a.comment("B_SD_READ: sector B_LBA_LO/HI into B_BUF.  R1 = status.")
    a.label("B_SD_READ")
    a.push("R30")
    a.ldvar("R10", "B_LBA_LO")
    a.mmio_w(SD_LBA_LO, "R10")
    a.ldvar("R10", "B_LBA_HI")
    a.mmio_w(SD_LBA_HI, "R10")
    a.mmio_wi(SD_CTRL, 2)
    a.call("B_SD_POLL")
    a.tst("R1")
    a.jnz_far("B_SDR_DONE")
    a.mmio_wi(SD_DATA_PTR, 0)
    a.ldvar("R11", "B_BUF")
    a.li("R10", 512)
    a.label("B_SDR_LOOP")
    a.mmio_r(SD_DATA_BYTE, "R12")
    a.andi("R12", 255)
    a.emit("STORE R12,R11")
    a.inc("R11")
    a.dec("R10")
    a.jnz_far("B_SDR_LOOP")
    a.li("R1", 0)
    a.label("B_SDR_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("B_BUF_BYTE / B_BUF_WORD16: byte / LE word at offset R10 in BBUF.")
    a.label("B_BUF_BYTE")
    a.li("R11", "BBUF")
    a.emit("ADD R10,R11")
    a.emit("LOAD R11,R1")
    a.ret()
    a.label("B_BUF_WORD16")
    a.li("R11", "BBUF")
    a.emit("ADD R10,R11")
    a.emit("LOAD R11,R1")
    a.inc("R11")
    a.emit("LOAD R11,R12")
    a.shl("R12", 8)
    a.emit("ADD R12,R1")
    a.ret()

    a.raw()
    a.comment("B_CLUSTER_LBA: R10 = cluster; B_LBA = data + (cluster-2)*spc.")
    a.label("B_CLUSTER_LBA")
    a.subi("R10", 2)
    a.stvar("R10", "B_LBA_LO")
    a.li("R10", 0)
    a.stvar("R10", "B_LBA_HI")
    a.ldvar("R13", "B_SPC")
    a.label("B_CL_SHIFT")
    a.cmpi("R13", 1)
    a.jz_far("B_CL_ADD")
    a.jc_far("B_CL_ADD")
    a.ldvar("R10", "B_LBA_LO")
    a.emit("SHIFTL R10,R10")
    a.stvar("R10", "B_LBA_LO")
    a.ldvar("R11", "B_LBA_HI")
    a.emit("SHIFTLC R11,R11")
    a.stvar("R11", "B_LBA_HI")
    a.shr("R13", 1)
    a.jnear("B_CL_SHIFT")
    a.label("B_CL_ADD")
    a.ldvar("R10", "B_LBA_LO")
    a.ldvar("R11", "B_DATA_LO")
    a.emit("ADD R11,R10")
    a.stvar("R10", "B_LBA_LO")
    a.ldvar("R10", "B_LBA_HI")
    a.jnc_far("B_CL_NC")
    a.inc("R10")
    a.label("B_CL_NC")
    a.ldvar("R11", "B_DATA_HI")
    a.emit("ADD R11,R10")
    a.stvar("R10", "B_LBA_HI")
    a.ret()

    a.raw()
    a.comment("B_NEXT_CLUSTER: R10 = cluster; R1 = FAT entry, R2 = status.")
    a.label("B_NEXT_CLUSTER")
    a.push("R30")
    a.push("R10")
    a.mov("R10", "R11")
    a.shr("R11", 8)              # FAT sector offset
    a.ldvar("R10", "B_FAT_LO")
    a.emit("ADD R11,R10")
    a.stvar("R10", "B_LBA_LO")
    a.ldvar("R10", "B_FAT_HI")
    a.jnc_far("B_NC_HI")
    a.inc("R10")
    a.label("B_NC_HI")
    a.stvar("R10", "B_LBA_HI")
    a.li("R10", "BBUF2")
    a.stvar("R10", "B_BUF")
    a.call("B_SD_READ")
    a.pop("R10")
    a.tst("R1")
    a.jnz_far("B_NC_ERR")
    a.andi("R10", 255)
    a.shl("R10", 1)
    a.li("R11", "BBUF2")
    a.emit("ADD R10,R11")
    a.emit("LOAD R11,R1")
    a.inc("R11")
    a.emit("LOAD R11,R12")
    a.shl("R12", 8)
    a.emit("ADD R12,R1")
    a.li("R2", 0)
    a.jnear("B_NC_DONE")
    a.label("B_NC_ERR")
    a.li("R1", 0xFFFF)
    a.li("R2", 1)
    a.label("B_NC_DONE")
    a.pop("R30")
    a.ret()

    return a.render(), data


# ----------------------------------------------------------------------
# README + driver
# ----------------------------------------------------------------------

README_TEMPLATE = """# f00 DOS and boot ROM

`dos.f00` is a small DOS in f00 assembly for the proposed Tang
hardware, run first in the simulator; `boot.f00` is the boot ROM
that loads it (simulator placement), and `boot_tang.f00` is the
same boot ROM at the Tang hardware placement, also emitted as the
sparse BSRAM-init VHDL package
`vhdl-implementation/tang/f00_boot_init.vhd`.  All are generated
by `gen_dos.py` in this folder (helper macros for far jumps/calls,
stack push/pop and compares; strings packed two bytes per word;
UK PS/2 tables built in Python).  The generated `.f00` files are
checked in and readable; rerunning the generator reproduces them
(and the VHDL package) deterministically:

    python3 dos/gen_dos.py

It assembles the files with `tools/f00_golden.py`, checks the size
limits below and rewrites this README with the measured sizes.
The register contract is `documentation/DOS.md`; the DOS talks
only to those MMIO registers, never to simulator internals.

## Layout and measured sizes

| Piece | Where | Size |
|---|---|---|
| DOS code | `0x0000`–`0x1C3F` | %(dos_code)d words (limit 0x1C40) |
| DOS data/strings/vars/buffers/stack | `0x1C40`–`0x1FFF` | %(dos_data)d words (limit 0x3C0) |
| Program code / data | `0x2000` / `0x3000` | per .F00 header |
| Boot ROM (simulator, `boot.f00`) | `0x6000` | %(boot_code)d words |
| Boot buffers/vars/stack (simulator) | `0x2000`–`0x24FF` | program area, clear of the DOS image |
| Boot ROM (Tang, `boot_tang.f00`) | `0x2000`–`0x%(tang_boot_end)s` | %(tang_boot_code)d words, BSRAM init |
| Boot buffers/vars/stack (Tang) | `0x2800`–`0x2CFF` | clear of the DOS image and boot code |
| Boot stub (Tang) | `0x0000` | 3 words: `LOADIMM R29,0x2000; JUMPABS R29` |

DOS data holds the two 512-word sector buffers (`BUF` for data and
directory sectors, `BUF` for FAT sectors, byte per word), the
command line and name buffers, the software stack and the trap
stack.  Buffers are reserved zero space in the assembly, not
emitted words.

`DOS.SYS` on the SD image is the DOS memory image: code words from
`0x0000` followed by data words at `0x1C40`, little-endian, gaps
zero-filled (16 KiB for the full `0x0000`–`0x1FFF` span; a
trailing-zero-trimmed file also works because the DOS zeroes its
variable area at startup).  The boot ROM loads at most 16 KiB.

## Boot

The boot ROM initialises the SD card through MMIO, parses the
FAT16 BPB (512-byte sectors assumed and checked), computes the
root directory and data LBAs, scans the root for `DOS.SYS`,
follows its FAT16 cluster chain loading the file bytes packed
little-endian into RAM words from `0x0000`, and jumps there.
Any failure — no card, bad BPB, no `DOS.SYS`, oversized file,
broken chain — prints `NO DOS` to screen and UART and halts in a
self-jump.

On Tang hardware the boot ROM is BSRAM-initialised into the
unified RAM at bitstream configuration: a 3-word stub at `0x0000`
(`LOADIMM R29,0x2000; JUMPABS R29`) jumps to the boot ROM at
`0x2000` (`boot_tang.f00`, buffers/vars/stack at `0x2800`, clear
of both the DOS image below `0x2000` and the boot code), which
loads `DOS.SYS` from the TF card to `0x0000` and jumps there, as
above.  The sparse init words (stub plus boot code/data) are the
generated package `vhdl-implementation/tang/f00_boot_init.vhd`,
consumed by `f00_tang_ram` in `f00_tang_top.vhd` (generic
`BOOT_ENABLE`, default on); RAM outside the listed words
initialises to zero, and the image needs the full 16K-word RAM
(boot buffers/stack end below `0x2C5B`).  Once the DOS is running
the boot area is ordinary program-area RAM again — a loaded
program at `0x2000` overwrites the boot ROM, which is fine
because booting is done.  BSRAM init happens at configuration,
not at reset: after a successful boot a reset re-enters the DOS
at `0x0000` (the stub was overwritten by the DOS image), while
after a failed boot the stub and boot ROM are intact, so a reset
retries the TF card.  In the simulator the same boot
ROM runs at org `0x6000` with buffers at `0x2000` (`boot.f00`).

## DOS behaviour

On entry the DOS clears the screen, prints a banner, mounts `A:`
(the SD FAT16 volume; failure prints `DISK ERROR` but the prompt
still appears), checks `R:` (the 4 MB PSRAM RAM disk) and
auto-formats it if the BPB signature is absent or unparseable,
then prompts `A> `.

Output goes to the screen console (`0x7FF9`) mirrored to the UART
(`0x7FFF`); LF is sent as CR+LF on both.  Input is raw PS/2 set-2
scancodes from `KB_DATA`, translated in the DOS with a UK layout
(shift and caps-lock state, `F0` break codes, `E0` extended codes
ignored except keypad enter; shift-2 is `"`, shift-' is `@`, the
`0x5D` key is `#/~`, the extra UK key is `\\/|`, and shift-3 maps
to `#` because ASCII has no pound sign).  UART RX is polled as a
fallback whenever no scancode is queued.  The line editor echoes,
supports backspace, and turns tab into space.  `CONSOLE` read is
deliberately not used, so the keyboard has exactly one input path.

## Commands

Case-insensitive, 8.3 names, root directory only:

| Command | Meaning |
|---|---|
| `HELP` | list commands |
| `DIR [A:\\|R:]` | list root directory, name and size in KB rounded up (partial KB = 1K) |
| `RUN name` or bare `name` | run a program; `.F00` default extension, `R:` prefix for the RAM disk |
| `TYPE name` | stream a file to the console |
| `DEL name` | delete a file, freeing its cluster chain in both FATs |
| `COPY name` | copy `A:` file to `R:` (`.F00` default; a drive prefix reverses the direction); refuses to overwrite |
| `FORMAT R:` | reformat the RAM disk (A: is never formatted) |
| `CLS` | clear screen (and send ANSI clear to the UART) |
| `VER` | print version |
| `QUIT` | print `BYE` and halt |

Errors print `NO FILE`, `DISK ERROR`, `BAD PROGRAM`, `BAD NAME`,
`EXISTS` or `NO SPACE` and return to the prompt; a missing file
never hangs the DOS.  Successful `DEL`/`COPY`/`FORMAT` are silent
apart from the returning prompt.

`R:` format parameters: 8192 sectors, 1 sector/cluster, 1 reserved
sector, 2 FATs of 32 sectors, 512 root entries (32 sectors), data
starting at sector 97.  The PSRAM window is banked by `0x7FF8`:
sector `s` is bank `s>>6`, word offset `(s&63)*256` in
`0x8000`–`0xBFFF`, bytes packed little-endian pairs.

## Program contract (.F00 files)

16-byte header: magic `F00P`, entry address (u16), code words
(u16), data address (u16), data words (u16), 4 reserved bytes;
then code words and data words, little-endian.  `RUN` verifies the
magic, requires entry and data at or above `0x2000` with ends at or
below `0x7FF0` (so a program cannot overwrite the DOS or MMIO by
loading), loads code to the entry address and data to the data
address, sets `R0 = 0x7FF9` (console), `R28` to the DOS stack,
`SR1` to the trap stack and `SR2` to the DOS trap handler, and
jumps to the entry address.  The conventional layout is code
`0x2000`, data `0x3000`.

A program exits with `SYSCALL` and `R1 = 0`: the trap handler sees
the softint bit (SR0 bit3), prints a newline and re-prompts.  Any
other trap (illegal instruction) prints `TRAP ERROR` and
re-prompts.  The handler resets `R0`, the UART pointer, the stack
and the trap vector, so a program may clobber registers freely.

### DOS API (SYSCALL services for programs)

`SYSCALL` with `R1` in `0xF001`–`0xF00F` is a DOS service call,
not an exit: the handler performs the service and returns to the
instruction after the `SYSCALL`, with the result in `R1`.  All
other registers except `R0` (console, restored) may be clobbered;
`SR1`/`SR2` are reset for the next call.  Names and buffers are
packed bytes (two per word, little-endian, zero-terminated names,
`[A:|R:]NAME.EXT` 8.3, root directory only):

| R1 | Service | Arguments | Result in R1 |
|---|---|---|---|
| `0xF001` | getkey (blocking) | — | key: ASCII/control, or 256+special (256 up, 257 down, 258 right, 259 left, 260 home, 261 end, 262 PgUp, 263 PgDn, 264 Delete) |
| `0xF002` | getkey (non-blocking) | — | key as above, or 0 if none queued |
| `0xF003` | read file | R2=name, R3=dest, R4=max bytes | bytes read (truncated at max), or `0xFFFF` on error |
| `0xF004` | write file (create/truncate) | R2=name, R3=src, R4=length | 0 ok, `0xFFFF` on error |
| `0xF005` | delete file | R2=name | 0 ok, `0xFFFF` on error |
| `0xF006` | get command-line args | R2=dest, R3=max bytes | length copied (zero-terminated, text after the program name) |
| `0xF007` | exit | — | (does not return) |

Keyboard translation (DOS `GETKEY`, used by the line editor and
the API): UK layout, shift/caps, Ctrl+letter gives control codes
1–26, arrows/Home/End/PgUp/PgDn/Delete give 256–264 above, UART
RX is the fallback when no scancode is queued.

## Filesystem

FAT16 only, root directory only, 8.3 names (no long filenames;
volume-label, directory and LFN entries are skipped).  Both drives'
BPB parameters are kept in memory; switching drive reloads the
current-parameter block.  Sector I/O is 32-bit LBA throughout:
`A:` through the SD MMIO block (LBA registers, control command,
poll busy/error, `DATA_PTR` reset, 512 `DATA_BYTE` transfers),
`R:` through the banked PSRAM window.  File reading is a
byte-stream over the cluster chain with FAT sectors cached in
`BUF`; `COPY` moves sector-at-a-time, allocating destination
clusters, linking the FAT and creating the directory entry, and
frees the partial chain if it fails.  `DEL` marks the entry
`0xE5` and frees the chain.  Both FAT copies are updated on every
FAT write.  Directory timestamps are written as zero.

## Contract assumptions

* SD status: bit0 ready, bit1 busy, bit2 error.  The DOS polls for
  busy to clear (with a 65535-iteration timeout) and then checks
  the error bit; it does not require the ready bit.
* `DATA_PTR` is reset to 0 before every 512-byte `DATA_BYTE`
  transfer, for both reads and writes; writes fill the sector
  buffer first, then issue the WRITE command.
* UART status bit0 means RX valid; keyboard status bit0 means a
  scancode is queued.  Writing 0 to `KB_DATA` clears the queue.
* Bytes/sector is 512 and sectors/cluster is a power of two on
  both volumes (checked/assumed at mount).
* Programs run in supervisor mode: there is no MMU confinement, so
  a program can overwrite the DOS if it tries.  The loader checks
  only the load ranges.
* RAM-disk contents vanish at power-off, as RAM disks do.
"""


def verify(dos_src, boot_src, dos_data, boot_data,
           tang_src, tang_data):
    """Assemble with the golden assembler; return measured sizes."""
    # Duplicate labels silently overwrite assembler symbols
    # (a data string once shadowed a code handler); reject them.
    import collections
    import re
    for src in (dos_src, boot_src, tang_src):
        labels = [m.group(1) for m in
                  (re.match(r"([A-Za-z_]\w*):", line)
                   for line in src.splitlines()) if m]
        dup = [k for k, v in collections.Counter(labels).items() if v > 1]
        assert not dup, "duplicate labels: %s" % dup
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import f00_golden
    dos_imem, dos_dmem, _ = f00_golden.assemble(dos_src)
    boot_imem, boot_dmem, _ = f00_golden.assemble(boot_src)
    tang_imem, tang_dmem, _ = f00_golden.assemble(tang_src)
    dos_code = max(dos_imem) + 1 if dos_imem else 0
    boot_code = max(boot_imem) - BOOT_ORG + 1 if boot_imem else 0
    tang_boot_code = (max(tang_imem) - TANG_BOOT_ORG + 1
                      if tang_imem else 0)
    sizes = {
        "dos_code": dos_code,
        "dos_data": dos_data.addr - DOS_DATA_ORG,
        "boot_code": boot_code,
        "tang_boot_code": tang_boot_code,
        "tang_boot_end": "%04X" % (TANG_BOOT_ORG + tang_boot_code - 1),
    }
    assert dos_code <= DOS_DATA_ORG, "DOS code %d words exceeds data org" % dos_code
    assert dos_data.addr <= DOS_DATA_END, \
        "DOS data ends at %#x, past 0x2000" % dos_data.addr
    assert max(boot_imem) < 0x7FF0, "boot ROM reaches MMIO"
    assert all(a < DOS_DATA_ORG for a in dos_imem), "DOS code overlaps data"
    assert all(DOS_DATA_ORG <= a < DOS_DATA_END for a in dos_dmem), \
        "DOS data word outside data segment"
    # Tang placement: same code size as the simulator boot ROM,
    # code clear of the DOS image (<0x2000) and of the buffers at
    # 0x2800, data words inside the buffer area, and the whole
    # image (buffers/vars/stack included) inside the 16K-word RAM.
    assert tang_boot_code == boot_code, \
        "Tang boot code %d words, simulator %d" % (tang_boot_code,
                                                   boot_code)
    assert min(tang_imem) == TANG_BOOT_ORG, "Tang boot org wrong"
    assert max(tang_imem) < TANG_BOOT_BUF_ORG, \
        "Tang boot code ends at %#x, into buffers at %#x" % (
            max(tang_imem), TANG_BOOT_BUF_ORG)
    assert all(TANG_BOOT_BUF_ORG <= a < 0x4000 for a in tang_dmem), \
        "Tang boot data word outside 0x2800-0x3FFF"
    assert tang_data.addr <= 0x4000, \
        "Tang boot buffers end at %#x, past 16K RAM" % tang_data.addr
    assert not set(tang_imem) & set(tang_dmem), \
        "Tang boot code/data overlap"
    return sizes


def build_boot_init_vhdl(tang_src):
    """Sparse BSRAM-init VHDL package for the Tang boot image.

    Words: the stub at 0x0000 (LOADIMM R29,TANG_BOOT_ORG;
    JUMPABS R29, assembled here so the encoding is the golden
    one) plus every boot_tang code and data word.  Reserved
    buffers/stack emit no words and initialise to zero with the
    rest of RAM.  Returns (vhdl_text, word_count).
    """
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import f00_golden
    stub_imem, stub_dmem, _ = f00_golden.assemble(
        "LOADIMM R29,%d\nJUMPABS R29\n" % TANG_BOOT_ORG)
    assert sorted(stub_imem) == [0, 1, 2] and not stub_dmem, \
        "boot stub is not 3 words at 0x0000"
    tang_imem, tang_dmem, _ = f00_golden.assemble(tang_src)
    words = {}
    for part in (stub_imem, tang_imem, tang_dmem):
        overlap = set(words) & set(part)
        assert not overlap, "boot init overlap at %s" % sorted(overlap)
        words.update(part)
    lines = [
        "-- f00_boot_init: sparse BSRAM-init image for the Tang",
        "-- DOS boot ROM.  GENERATED by dos/gen_dos.py from",
        "-- dos/boot_tang.f00; do not edit (rerun the generator).",
        "--",
        "-- Hardware boot: f00_tang_ram initialises the unified",
        "-- RAM with these words (all other words zero) when",
        "-- BOOT_ENABLE is true.  The stub at 0x0000",
        "-- (LOADIMM R29,0x2000; JUMPABS R29) jumps to the boot",
        "-- ROM at 0x2000 (buffers/vars/stack at 0x2800, clear",
        "-- of the DOS image below 0x2000 and of the boot code),",
        "-- which loads DOS.SYS from the TF card (FAT16) into",
        "-- RAM from 0x0000 and jumps there; any failure prints",
        "-- NO DOS to screen + UART and halts.  Needs the full",
        "-- 16K-word RAM (boot buffers/stack end below 0x2C5B).",
        "library IEEE;",
        "use IEEE.std_logic_1164.all;",
        "",
        "package f00_boot_init is",
        "    constant F00_BOOT_ORG     : natural := 16#%04X#;"
        % TANG_BOOT_ORG,
        "    constant F00_BOOT_BUF_ORG : natural := 16#%04X#;"
        % TANG_BOOT_BUF_ORG,
        "",
        "    type f00_boot_word_t is record",
        "        addr : natural;",
        "        data : std_logic_vector(15 downto 0);",
        "    end record;",
        "    type f00_boot_init_t is array (natural range <>)",
        "        of f00_boot_word_t;",
        "",
        "    -- (address, word) pairs, ascending; %d words:"
        % len(words),
        "    -- 3 stub + %d boot code + %d boot data (zeroed"
        % (len(tang_imem), len(tang_dmem)),
        "    -- variables; reserved buffers/stack stay zero).",
        "    constant F00_BOOT_INIT_WORDS : f00_boot_init_t := (",
    ]
    sections = [(0, "        -- stub at 0x0000 -> boot ROM"),
                (TANG_BOOT_ORG,
                 "        -- boot ROM code (dos/boot_tang.f00)"),
                (min(tang_dmem),
                 "        -- boot variables (buffers/stack reserved)")]
    addrs = sorted(words)
    row = []
    for i, addr in enumerate(addrs):
        for start, comment in sections:
            if addr == start:
                if row:
                    lines.append("        " + " ".join(row))
                    row = []
                lines.append(comment)
        entry = "(16#%04X#, x\"%04X\")" % (addr, words[addr])
        entry += "," if i < len(addrs) - 1 else ""
        row.append(entry)
        if len(row) == 3:
            lines.append("        " + " ".join(row))
            row = []
    if row:
        lines.append("        " + " ".join(row))
    lines.append("    );")
    lines.append("end package f00_boot_init;")
    return "\n".join(lines) + "\n", len(words)


def main():
    dos_src, dos_data = build_dos()
    boot_src, boot_data = build_boot()
    tang_src, tang_data = build_boot(TANG_BOOT_ORG,
                                     TANG_BOOT_BUF_ORG)
    sizes = verify(dos_src, boot_src, dos_data, boot_data,
                   tang_src, tang_data)
    boot_init_vhdl, boot_init_words = build_boot_init_vhdl(tang_src)
    with open(os.path.join(HERE, "dos.f00"), "w") as f:
        f.write(dos_src)
    with open(os.path.join(HERE, "boot.f00"), "w") as f:
        f.write(boot_src)
    with open(os.path.join(HERE, "boot_tang.f00"), "w") as f:
        f.write(tang_src)
    boot_init_path = os.path.join(ROOT, "vhdl-implementation",
                                  "tang", "f00_boot_init.vhd")
    with open(boot_init_path, "w") as f:
        f.write(boot_init_vhdl)
    with open(os.path.join(HERE, "README.md"), "w") as f:
        f.write(README_TEMPLATE % sizes)
    print("dos.f00:  code %d words (limit %d), data %d words "
          "(0x1C40-0x%04X, limit 0x2000)"
          % (sizes["dos_code"], DOS_DATA_ORG, sizes["dos_data"],
             dos_data.addr - 1))
    print("boot.f00: code %d words at 0x6000-0x%04X"
          % (sizes["boot_code"], BOOT_ORG + sizes["boot_code"] - 1))
    print("boot_tang.f00: code %d words at 0x2000-0x%s, "
          "buffers 0x2800-0x%04X"
          % (sizes["tang_boot_code"], sizes["tang_boot_end"],
             tang_data.addr - 1))
    print("f00_boot_init.vhd: %d sparse init words "
          "(stub + boot code/data)" % boot_init_words)
    print("README.md written")


if __name__ == "__main__":
    main()
