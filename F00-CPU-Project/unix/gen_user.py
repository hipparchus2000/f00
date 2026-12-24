#!/usr/bin/env python3
"""Generate F00 Unix userland: unix/userbin/<name> (F00X binaries)
plus readable unix/userbin/<name>.f00 assembly sources.

Contract: unix/SPEC.md (frozen).  Programs: init, sh, ls, cat, echo,
pwd, mkdir, rm, cp, mv, wc, grep, head, ps, kill, date, whoami,
chmod, ln, touch, sleep, true, false.  Modelled on V6 behaviour,
written as generated F00 assembly (no C compiler for F00 yet),
same generator style as dos/gen_dos.py (Asm/Data imported from it).

Machine / register convention for every user program:
    R1          syscall number, then result (0xFFFF = error,
                R2 = errno); at entry R1 = argc
    R2,R3,R4    syscall arguments; at entry R2 = argv byte ptr;
                wait() status and time() high word return in R2
    R5-R9       preserved by the shared runtime; free for programs
    R10-R19     runtime arguments / results / scratch (clobbered
                by runtime calls unless a routine says otherwise)
    R20-R24     callee-saved by runtime routines (they push/pop
                any they use); programs may keep values live in
                them across runtime calls
    R25         RESERVED by the kernel trap handler (trap save
                area base).  User code must never use it; the
                kernel resets it on every return to user.  This
                generator asserts no emitted instruction names it.
    R26,R27     scratch, never live across a macro (Asm macros
                use them)
    R28         stack pointer (word address, grows up), set by
                the kernel at exec; push/pop via Asm macros
    R29         jump/call target (far jumps and calls)
    R30         return address; any routine that itself makes a
                call pushes R30 on entry and pops it before
                returning.  MAIN never returns: it exits through
                the EXIT runtime routine (status in R10).

Byte addressing: user byte pointer = 2*wordaddr + byteoffset,
low byte first.  A data label L is a word address, so its byte
pointer is 2*L (li_bp below).  Strings are packed two bytes per
word, little-endian (Data.string).  argv is an array of u16 byte
pointers, 0-terminated; argv word address = argv_byte_ptr >> 1.

Code org 0, data org 0 (separate spaces).  Data labels are all
prefixed D_ so they cannot collide with code labels in the
assembler's single symbol table.  Emitted data (strings, vars)
comes first; reserved buffers (bss) are queued and flushed after
all emitted data, so data_words covers exactly the emitted words
and bss_words covers exactly the reserved words.

Assumptions about the kernel, all from SPEC.md: syscalls preserve
registers other than R1 (result), R2 (errno / wait status / time
high) and flags; open() of /dev/console in init returns fd 0;
dup(fd) returns the lowest free fd; getcwd NUL-terminates;
proclist(buf, n) takes n as the maximum number of 16-byte
entries; pipe(buf) fills two u16 fds at buf.
"""
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "dos"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from gen_dos import Asm, Data          # noqa: E402
from f00_golden import assemble        # noqa: E402

OUTDIR = os.path.join(HERE, "userbin")
MAX_WORDS = 16 * 256                   # 16 pages per space (SPEC)


class UAsm(Asm):
    """Asm plus userland macros."""

    def sys(self, number, comment=None):
        """SYSCALL with R1=number; args already in R2,R3,R4."""
        self.li("R1", number)
        self.emit("SYSCALL", comment or ("syscall %d" % number))

    def li_bp(self, reg, label, comment=None):
        """Load byte pointer of data label: reg = 2*label."""
        self.li(reg, label, comment)
        self.shl(reg, 1)


# ------------------------------------------------------------------
# Python-side emit helpers.  Flag reminder: SUB a,b sets C on
# borrow (a < b unsigned) and Z on equality, so cmpi/cmpr followed
# by jc means "less than", jnc "greater or equal", jz "equal".
# ------------------------------------------------------------------

def subr(a, x, y, dst):
    """dst = x - y.  None of x, y, dst may be R26/R27."""
    assert "R26" not in (x, y, dst) and "R27" not in (x, y, dst)
    a.mov(y, "R26")
    a.emit("SUB %s,R26" % x)           # R26 = x - y
    a.mov("R26", dst)


def addr(a, x, y, dst):
    """dst = x + y.  None of x, y, dst may be R26/R27."""
    assert "R26" not in (x, y, dst) and "R27" not in (x, y, dst)
    a.mov(x, "R26")
    a.mov(y, dst)
    a.emit("ADD R26,%s" % dst)         # dst = x + y


def ldb_inline(a, ptr, dst, tmp):
    """dst = byte at byte-ptr `ptr`.  ptr preserved; tmp clobbered.
    dst and tmp must differ from ptr and from each other."""
    assert len({ptr, dst, tmp}) == 3
    skip = a.uniq("LDBE")
    a.mov(ptr, tmp)
    a.shr(tmp, 1)                      # word address
    a.emit("LOAD %s,%s" % (tmp, dst))
    a.mov(ptr, tmp)
    a.andi(tmp, 1)                     # odd byte?
    a.jz(skip)
    a.shr(dst, 8)                      # high byte
    a.label(skip)
    a.andi(dst, 255)


def stb_inline(a, ptr, val, tmp_addr, tmp_word, tmp_byte):
    """Store byte `val` at byte-ptr `ptr`.  ptr and val preserved;
    the three tmp registers are clobbered and must all differ from
    ptr and val."""
    assert len({ptr, val, tmp_addr, tmp_word, tmp_byte}) == 5
    odd = a.uniq("STBO")
    store = a.uniq("STBS")
    a.mov(ptr, tmp_addr)
    a.shr(tmp_addr, 1)
    a.emit("LOAD %s,%s" % (tmp_addr, tmp_word))
    a.mov(ptr, tmp_byte)
    a.andi(tmp_byte, 1)
    a.jnz_far(odd)
    a.andi(tmp_word, 0xFF00)           # keep high byte
    a.mov(val, tmp_byte)
    a.andi(tmp_byte, 255)
    a.emit("OR %s,%s" % (tmp_byte, tmp_word))
    a.jmp(store)
    a.label(odd)
    a.andi(tmp_word, 255)              # keep low byte
    a.mov(val, tmp_byte)
    a.andi(tmp_byte, 255)
    a.shl(tmp_byte, 8)
    a.emit("OR %s,%s" % (tmp_byte, tmp_word))
    a.label(store)
    a.emit("STORE %s,%s" % (tmp_word, tmp_addr))


def puts(a, label):
    a.li_bp("R10", label)
    a.call("PUTS")


def eputs(a, label):
    a.li_bp("R10", label)
    a.call("EPUTS")


def exitc(a, code):
    a.li("R10", code)
    a.call("EXIT")


def check_err(a, target):
    """Jump to target if the last syscall returned 0xFFFF."""
    a.cmpi("R1", 0xFFFF)
    a.jz_far(target)


def setvar(a, label, value):
    """D_label = immediate value."""
    a.li("R10", value)
    a.stvar("R10", label)


def incvar(a, label):
    a.ldvar("R10", label)
    a.inc("R10")
    a.stvar("R10", label)


def decvar(a, label):
    a.ldvar("R10", label)
    a.dec("R10")
    a.stvar("R10", label)


def cmpvar_imm(a, label, imm):
    """Compare var with imm: jc if var < imm, jz if equal."""
    a.ldvar("R10", label)
    a.cmpi("R10", imm)


def cmpvar_var(a, x, y):
    """Compare var x with var y: jc if x < y, jz if equal."""
    a.ldvar("R10", x)
    a.ldvar("R11", y)
    a.cmpr("R10", "R11")


def ldarr(a, label, index_reg, dst):
    """dst = word array label[index_reg].  Neither reg may be R26."""
    assert index_reg != "R26" and dst != "R26"
    a.li("R26", label)
    a.emit("ADD %s,R26" % index_reg)   # R26 = base + index
    a.emit("LOAD R26,%s" % dst)


def starr(a, label, index_reg, val_reg):
    """word array label[index_reg] = val_reg.  No reg may be R26."""
    assert index_reg != "R26" and val_reg != "R26"
    a.li("R26", label)
    a.emit("ADD %s,R26" % index_reg)
    a.emit("STORE %s,R26" % val_reg)


def arg_to(a, index, reg):
    """reg = argv[index] byte ptr, or 0.  reg not R10/R11."""
    assert reg not in ("R10", "R11")
    a.li("R10", index)
    a.call("ARG")
    a.mov("R11", reg)


def argvar_to(a, index_label, reg):
    """reg = argv[var] byte ptr, or 0.  reg not R10/R11."""
    assert reg not in ("R10", "R11")
    a.ldvar("R10", index_label)
    a.call("ARG")
    a.mov("R11", reg)


# ------------------------------------------------------------------
# Program builder
# ------------------------------------------------------------------

class Prog:
    def __init__(self, name, desc):
        self.name = name
        self.desc = desc
        self.a = UAsm()
        self.d = Data(0)
        self.libs = []
        self.reserves = []             # (label, words, comment)
        self._reserve_labels = set()
        # Common data, present in every program.
        self.d.var("D_ARGC", 0, "argc saved at entry")
        self.d.var("D_ARGV", 0, "argv byte ptr saved at entry")
        self.d.var("D_CHBUF", 0, "one-byte scratch for PUTCH/READLINE")
        # Entry: code word 0.  Save argc/argv, fall into MAIN.
        # MAIN never returns; it exits via EXIT (status in R10).
        a = self.a
        a.label("START", "entry: R1=argc R2=argv R28=stack R30=0")
        a.stvar("R1", "D_ARGC")
        a.stvar("R2", "D_ARGV")
        a.label("MAIN")
        self.need("EXIT")

    def need(self, *names):
        for n in names:
            if n not in self.libs:
                self.libs.append(n)

    def reserve(self, label, words, comment=None):
        """Queue a bss buffer; flushed after all emitted data."""
        assert label not in self._reserve_labels, label
        assert label.startswith("D_"), label
        self._reserve_labels.add(label)
        self.reserves.append((label, words, comment))

    def build(self):
        # Resolve runtime dependencies (post-order, deduplicated).
        order, seen = [], set()

        def visit(n):
            if n in seen:
                return
            seen.add(n)
            for dep in LIB[n][0]:
                visit(dep)
            order.append(n)

        for n in self.libs:
            visit(n)
        emitted = set()
        for n in order:
            fn = LIB[n][1]
            if id(fn) in emitted:
                continue               # e.g. PUTS/EPUTS share a body
            emitted.add(id(fn))
            fn(self)
        # Flush bss reserves after every emitted data word.
        bss_words = 0
        for label, words, comment in self.reserves:
            self.d.reserve(label, words, comment)
            bss_words += words

        body = []
        body.append("; ---- data segment (org 0; labels are word "
                    "addresses, byte ptr = 2*label) ----")
        body.extend(self.d.lines)
        body.append("")
        body.append("; ---- code segment (org 0) ----")
        body.append("CODEORG 0")
        body.append(self.a.render())
        source = "\n".join(body)

        # The assembler silently overwrites duplicate labels;
        # that once sent head's file loop into its read loop.
        labels = re.findall(r"^([A-Za-z_]\w*):", source, re.M)
        dupes = sorted({x for x in labels if labels.count(x) > 1})
        assert not dupes, (self.name, "duplicate labels", dupes)

        imem, dmem, symbols = assemble(source)
        code_words = max(imem) + 1 if imem else 0
        data_words = max(dmem) + 1 if dmem else 0
        assert symbols.get("START") == 0, self.name
        assert set(imem) == set(range(code_words)), \
            (self.name, "code not contiguous")
        assert set(dmem) == set(range(data_words)), \
            (self.name, "data not contiguous")
        assert code_words <= MAX_WORDS, (self.name, code_words)
        assert data_words + bss_words <= MAX_WORDS, \
            (self.name, data_words, bss_words)
        # The kernel-reserved register must never be named by an
        # emitted instruction (comments may mention it).
        for line in source.splitlines():
            code = line.split(";")[0]
            assert not re.search(r"\bR25\b", code), (self.name, line)

        header = (
            "; %s.f00 - F00 Unix %s.  GENERATED by unix/gen_user.py;"
            " do not edit.\n"
            "; %s\n"
            "; F00X: code %d words, data %d words, bss %d words, "
            "entry 0.\n"
            "; Byte ptr = 2*wordaddr + offset.  R28 stack (up), "
            "R30 return,\n"
            "; R29 jump target, R26/R27 scratch, R25 kernel-"
            "reserved (never used).\n"
            "; Syscalls: R1=number, args R2/R3/R4, result R1, "
            "error R1=0xFFFF R2=errno.\n\n"
            % (self.name, self.name, self.desc, code_words,
               data_words, bss_words))
        source = header + source
        # Re-assemble the exact checked-in text as a final check.
        imem2, dmem2, _ = assemble(source)
        assert imem2 == imem and dmem2 == dmem, self.name

        binary = struct.pack("<4sHHHHHH", b"F00X", code_words,
                             data_words, bss_words, 0, 0, 0)
        binary += b"".join(struct.pack("<H", imem[i])
                            for i in range(code_words))
        binary += b"".join(struct.pack("<H", dmem[i])
                            for i in range(data_words))
        stats = {"name": self.name, "code": code_words,
                 "data": data_words, "bss": bss_words,
                 "file": len(binary)}
        return source, binary, stats


# ------------------------------------------------------------------
# Shared runtime.  LIB[name] = (dependencies, emit function).
# Every routine preserves R5-R9 and R20-R24 (pushing any it uses)
# and R28 balance; R1-R4 and R10-R19 are clobbered unless the
# routine's comment says a register is preserved.  Routines that
# make calls push/pop R30.
# ------------------------------------------------------------------

def lib_exit(p):
    a = p.a
    a.raw()
    a.comment("EXIT: R10 = status; never returns.")
    a.label("EXIT")
    a.mov("R10", "R2")
    a.sys(1, "exit(status)")
    a.jmp("EXIT", "if it ever returns, try again")


def lib_strlen(p):
    a = p.a
    a.raw()
    a.comment("STRLEN: R10 = byte ptr -> R11 = length.  "
              "Preserves R10; clobbers R12-R14.")
    a.label("STRLEN")
    a.li("R11", 0)
    a.label("STRLEN_L")
    a.mov("R10", "R12")
    a.emit("ADD R11,R12")              # R12 = ptr + len
    ldb_inline(a, "R12", "R13", "R14")
    a.tst("R13")
    a.jz_far("STRLEN_D")
    a.inc("R11")
    a.jmp("STRLEN_L")
    a.label("STRLEN_D")
    a.ret()


def lib_ldb(p):
    a = p.a
    a.raw()
    a.comment("LDB: R10 = byte ptr -> R11 = byte.  Preserves R10; "
              "clobbers R12.")
    a.label("LDB")
    ldb_inline(a, "R10", "R11", "R12")
    a.ret()


def lib_stb(p):
    a = p.a
    a.raw()
    a.comment("STB: store byte R11 at byte ptr R10.  Preserves "
              "R10, R11; clobbers R12-R14.")
    a.label("STB")
    stb_inline(a, "R10", "R11", "R12", "R13", "R14")
    a.ret()


def lib_strcmp(p):
    a = p.a
    a.raw()
    a.comment("STRCMP: R10, R11 = byte ptrs -> R12 = 0 if equal, "
              "1 if first > second, 0xFFFF if first < second.  "
              "Clobbers R10, R11, R13, R14.")
    a.label("STRCMP")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.mov("R10", "R20")
    a.mov("R11", "R21")
    a.label("STRCMP_L")
    a.mov("R20", "R10")
    a.call("LDB")
    a.mov("R11", "R13")                # byte from first string
    a.mov("R21", "R10")
    a.call("LDB")                      # R11 = byte from second
    a.cmpr("R13", "R11")
    a.jc_far("STRCMP_LT")              # first byte < second
    a.jnz_far("STRCMP_NE")             # first byte > second
    a.tst("R13")
    a.jz_far("STRCMP_EQ")
    a.inc("R20")
    a.inc("R21")
    a.jmp("STRCMP_L")
    a.label("STRCMP_EQ")
    a.li("R12", 0)
    a.jmp("STRCMP_OUT")
    a.label("STRCMP_NE")
    a.li("R12", 1)
    a.jmp("STRCMP_OUT")
    a.label("STRCMP_LT")
    a.li("R12", 0xFFFF)
    a.label("STRCMP_OUT")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_strcpy(p):
    a = p.a
    a.raw()
    a.comment("STRCPY: R10 = dst byte ptr, R11 = src byte ptr -> "
              "R12 = ptr to terminating NUL in dst.  Clobbers "
              "R10, R11, R13, R14.")
    a.label("STRCPY")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.mov("R10", "R20")                # dst cursor
    a.mov("R11", "R21")                # src cursor
    a.label("STRCPY_L")
    a.mov("R21", "R10")
    a.call("LDB")
    a.mov("R11", "R22")                # byte
    a.mov("R20", "R10")
    a.mov("R22", "R11")
    a.call("STB")
    a.tst("R22")
    a.jz_far("STRCPY_D")
    a.inc("R20")
    a.inc("R21")
    a.jmp("STRCPY_L")
    a.label("STRCPY_D")
    a.mov("R20", "R12")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_strcat(p):
    a = p.a
    a.raw()
    a.comment("STRCAT: R10 = dst, R11 = src -> R12 = end ptr.  "
              "Clobbers R10, R11, R13, R14.")
    a.label("STRCAT")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.mov("R10", "R20")
    a.mov("R11", "R21")
    a.call("STRLEN")                   # R11 = len(dst), R10 kept
    a.emit("ADD R11,R20")              # R20 = dst + len
    a.mov("R20", "R10")
    a.mov("R21", "R11")
    a.call("STRCPY")                   # R12 = end
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_memcpy(p):
    a = p.a
    a.raw()
    a.comment("MEMCPY: R10 = dst, R11 = src, R12 = byte count.  "
              "Clobbers R10-R14.")
    a.label("MEMCPY")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.mov("R10", "R20")
    a.mov("R11", "R21")
    a.mov("R12", "R22")
    a.label("MEMCPY_L")
    a.tst("R22")
    a.jz_far("MEMCPY_D")
    a.mov("R21", "R10")
    a.call("LDB")
    a.mov("R11", "R13")
    a.mov("R20", "R10")
    a.mov("R13", "R11")
    a.call("STB")
    a.inc("R20")
    a.inc("R21")
    a.dec("R22")
    a.jmp("MEMCPY_L")
    a.label("MEMCPY_D")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_putfd(p):
    a = p.a
    a.raw()
    a.comment("PUTFD: R10 = string byte ptr, R11 = fd.  "
              "Preserves R10; clobbers R1-R4, R11-R14.")
    a.label("PUTFD")
    a.push("R30")
    a.push("R20")
    a.mov("R11", "R20")                # fd
    a.call("STRLEN")                   # R11 = length, R10 kept
    a.mov("R11", "R4")
    a.mov("R10", "R3")
    a.mov("R20", "R2")
    a.sys(4, "write(fd, string, length)")
    a.pop("R20")
    a.pop("R30")
    a.ret()
    a.raw()
    a.comment("PUTS: R10 = string -> fd 1.  EPUTS: -> fd 2.")
    a.label("PUTS")
    a.li("R11", 1)
    a.jmp("PUTFD")
    a.label("EPUTS")
    a.li("R11", 2)
    a.jmp("PUTFD")


def lib_putch(p):
    a = p.a
    p.d.string("D_LIB_NL", "\n")
    a.raw()
    a.comment("PUTCH: R10 = character -> fd 1.  Preserves R10.")
    a.label("PUTCH")
    a.push("R30")
    a.push("R20")
    a.mov("R10", "R20")
    a.li_bp("R10", "D_CHBUF")
    a.mov("R20", "R11")
    a.call("STB")
    a.li("R2", 1)
    a.li_bp("R3", "D_CHBUF")
    a.li("R4", 1)
    a.sys(4, "write(1, &ch, 1)")
    a.mov("R20", "R10")
    a.pop("R20")
    a.pop("R30")
    a.ret()
    a.raw()
    a.comment("PUTNL: newline to fd 1.")
    a.label("PUTNL")
    a.push("R30")
    puts(a, "D_LIB_NL")
    a.pop("R30")
    a.ret()


def lib_writeall(p):
    a = p.a
    a.raw()
    a.comment("WRITEALL: R10 = fd, R11 = byte ptr, R12 = length "
              "-> R13 = 0 ok, 0xFFFF error.  Loops over partial "
              "writes.  Clobbers R1-R4, R10-R12, R14.")
    a.label("WRITEALL")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.mov("R10", "R20")                # fd
    a.mov("R11", "R21")                # ptr
    a.mov("R12", "R22")                # remaining
    a.label("WRITEALL_L")
    a.tst("R22")
    a.jz_far("WRITEALL_OK")
    a.mov("R20", "R2")
    a.mov("R21", "R3")
    a.mov("R22", "R4")
    a.sys(4, "write(fd, ptr, remaining)")
    check_err(a, "WRITEALL_ERR")
    a.tst("R1")
    a.jz_far("WRITEALL_ERR")           # wrote nothing: give up
    a.emit("ADD R1,R21")               # ptr += written
    subr(a, "R22", "R1", "R22")        # remaining -= written
    a.jmp("WRITEALL_L")
    a.label("WRITEALL_OK")
    a.li("R13", 0)
    a.jmp("WRITEALL_OUT")
    a.label("WRITEALL_ERR")
    a.li("R13", 0xFFFF)
    a.label("WRITEALL_OUT")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.ret()


def lib_copyfd(p):
    a = p.a
    p.reserve("D_IOBUF", 256, "512-byte copy buffer")
    a.raw()
    a.comment("COPYFD: R10 = src fd, R11 = dst fd -> R12 = 0 ok, "
              "1 error.  Copies until EOF.")
    a.label("COPYFD")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.mov("R10", "R20")
    a.mov("R11", "R21")
    a.label("COPYFD_L")
    a.mov("R20", "R2")
    a.li_bp("R3", "D_IOBUF")
    a.li("R4", 512)
    a.sys(3, "read(src, buf, 512)")
    check_err(a, "COPYFD_ERR")
    a.tst("R1")
    a.jz_far("COPYFD_OK")              # EOF
    a.mov("R1", "R22")                 # count
    a.mov("R21", "R10")
    a.li_bp("R11", "D_IOBUF")
    a.mov("R22", "R12")
    a.call("WRITEALL")
    a.tst("R13")
    a.jnz_far("COPYFD_ERR")
    a.jmp("COPYFD_L")
    a.label("COPYFD_OK")
    a.li("R12", 0)
    a.jmp("COPYFD_OUT")
    a.label("COPYFD_ERR")
    a.li("R12", 1)
    a.label("COPYFD_OUT")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_readline(p):
    a = p.a
    a.raw()
    a.comment("READLINE: R10 = buf byte ptr, R11 = buf size "
              "(bytes, incl NUL), R12 = fd -> R13 = length "
              "without newline, or 0xFFFF on EOF with no bytes.  "
              "Strips trailing LF and any CRs.  A line longer "
              "than the buffer is truncated but consumed to the "
              "newline so the tail is not read as a new line.")
    a.label("READLINE")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.push("R23")
    a.push("R24")
    a.mov("R10", "R20")                # buf
    a.mov("R11", "R21")                # size
    a.mov("R12", "R22")                # fd
    a.li("R23", 0)                     # stored length
    a.li("R24", 0)                     # any bytes seen
    a.label("READLINE_L")
    a.mov("R22", "R2")
    a.li_bp("R3", "D_CHBUF")
    a.li("R4", 1)
    a.sys(3, "read(fd, &ch, 1)")
    check_err(a, "READLINE_EOF")
    a.tst("R1")
    a.jz_far("READLINE_EOF")
    a.li("R24", 1)
    a.li_bp("R10", "D_CHBUF")
    a.call("LDB")
    a.mov("R11", "R18")                # ch (R18 survives STB)
    a.cmpi("R18", 10)
    a.jz_far("READLINE_D")             # LF ends the line
    a.cmpi("R18", 13)
    a.jz_far("READLINE_L")             # drop CR
    a.mov("R21", "R12")
    a.dec("R12")                       # size - 1
    a.cmpr("R23", "R12")
    a.jnc_far("READLINE_L")            # full: discard, keep eating
    addr(a, "R20", "R23", "R10")
    a.mov("R18", "R11")
    a.call("STB")
    a.inc("R23")
    a.jmp("READLINE_L")
    a.label("READLINE_EOF")
    a.tst("R24")
    a.jnz_far("READLINE_D")            # partial line at EOF
    a.tst("R23")
    a.jnz_far("READLINE_D")
    addr(a, "R20", "R23", "R10")       # NUL-terminate empty buf
    a.li("R11", 0)
    a.call("STB")
    a.li("R13", 0xFFFF)
    a.jmp("READLINE_OUT")
    a.label("READLINE_D")
    addr(a, "R20", "R23", "R10")
    a.li("R11", 0)
    a.call("STB")
    a.mov("R23", "R13")
    a.label("READLINE_OUT")
    a.pop("R24")
    a.pop("R23")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_divmod(p):
    a = p.a
    a.raw()
    a.comment("DIVMOD: R10 = dividend, R11 = divisor -> R12 = "
              "quotient, R13 = remainder (unsigned, 16 iterations "
              "of shift/subtract).  Preserves R10, R11; clobbers "
              "R14, R15.  Divisor 0 gives quotient 0, remainder = "
              "dividend.")
    a.label("DIVMOD")
    a.tst("R11")
    a.jnz_far("DIVMOD_GO")
    a.li("R12", 0)
    a.mov("R10", "R13")
    a.ret()
    a.label("DIVMOD_GO")
    a.li("R12", 0)                     # quotient
    a.li("R13", 0)                     # remainder
    a.li("R14", 32768)                 # bit mask
    a.label("DIVMOD_L")
    a.shl("R13", 1)
    a.mov("R10", "R15")
    a.emit("AND R14,R15")              # dividend bit set?
    a.tst("R15")
    a.jz_far("DIVMOD_NOBIT")
    a.inc("R13")
    a.label("DIVMOD_NOBIT")
    a.cmpr("R13", "R11")
    a.jc_far("DIVMOD_SKIP")            # remainder < divisor
    subr(a, "R13", "R11", "R13")
    a.emit("OR R14,R12")               # set quotient bit
    a.label("DIVMOD_SKIP")
    a.shr("R14", 1)
    a.jnz_far("DIVMOD_L")              # flags from the shift
    a.ret()


def lib_print_dec(p):
    a = p.a
    p.d.var("D_PD_FD", 1, "PRINT_DEC output fd")
    p.reserve("D_NUMBUF", 8, "16-byte number buffer")
    a.raw()
    a.comment("PRINT_DEC: R10 = unsigned value, printed decimal "
              "to fd 1 (EPRINT_DEC: fd 2).  Clobbers R1-R4, "
              "R10-R15.")
    a.label("PRINT_DEC")
    a.li("R12", 1)                     # R10 holds the value
    a.stvar("R12", "D_PD_FD")
    a.jmp("PRINT_DEC_BODY")
    a.label("EPRINT_DEC")
    a.li("R12", 2)
    a.stvar("R12", "D_PD_FD")
    a.label("PRINT_DEC_BODY")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.mov("R10", "R20")                # value
    a.li_bp("R21", "D_NUMBUF")
    a.addi("R21", 16)                  # one past the end
    a.label("PRINT_DEC_L")
    a.mov("R20", "R10")
    a.li("R11", 10)
    a.call("DIVMOD")                   # R12 quot, R13 digit
    a.mov("R12", "R20")
    a.addi("R13", 48)                  # '0'
    a.dec("R21")
    a.mov("R21", "R10")
    a.mov("R13", "R11")
    a.call("STB")
    a.tst("R20")
    a.jnz_far("PRINT_DEC_L")
    a.ldvar("R10", "D_PD_FD")
    a.mov("R21", "R11")
    a.li_bp("R12", "D_NUMBUF")
    a.addi("R12", 16)
    subr(a, "R12", "R21", "R12")       # length
    a.call("WRITEALL")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_print_dec32(p):
    a = p.a
    p.reserve("D_NUMBUF32", 8, "16-byte 32-bit number buffer")
    a.raw()
    a.comment("PRINT_DEC32: R10 = value low, R11 = value high, "
              "printed decimal to fd 1.  Each digit divides the "
              "32-bit value by 10 in three 16-bit DIVMOD steps "
              "(high word, then two byte-sized chunks; the "
              "intermediate quotients fit in a byte because the "
              "running remainder is < 10).")
    a.label("PRINT_DEC32")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.push("R23")
    a.push("R24")
    a.mov("R10", "R20")                # low
    a.mov("R11", "R21")                # high
    a.li_bp("R22", "D_NUMBUF32")
    a.addi("R22", 16)
    a.label("PRINT_DEC32_L")
    a.mov("R21", "R10")
    a.li("R11", 10)
    a.call("DIVMOD")
    a.mov("R12", "R23")                # quotient high
    a.mov("R13", "R24")                # remainder
    a.mov("R24", "R10")
    a.shl("R10", 8)
    a.mov("R20", "R11")
    a.shr("R11", 8)
    a.emit("OR R11,R10")               # mid = (rem<<8)|(low>>8)
    a.li("R11", 10)
    a.call("DIVMOD")
    a.mov("R12", "R18")                # quotient byte 1
    a.mov("R13", "R24")                # remainder
    a.mov("R24", "R10")
    a.shl("R10", 8)
    a.mov("R20", "R11")
    a.andi("R11", 255)
    a.emit("OR R11,R10")               # low chunk
    a.li("R11", 10)
    a.call("DIVMOD")                   # R12 quot byte 0, R13 digit
    a.mov("R18", "R20")
    a.shl("R20", 8)
    a.emit("OR R12,R20")               # new low
    a.mov("R23", "R21")                # new high
    a.addi("R13", 48)
    a.dec("R22")
    a.mov("R22", "R10")
    a.mov("R13", "R11")
    a.call("STB")
    a.mov("R20", "R10")
    a.emit("OR R21,R10")
    a.tst("R10")
    a.jnz_far("PRINT_DEC32_L")
    a.li("R10", 1)
    a.mov("R22", "R11")
    a.li_bp("R12", "D_NUMBUF32")
    a.addi("R12", 16)
    subr(a, "R12", "R22", "R12")
    a.call("WRITEALL")
    a.pop("R24")
    a.pop("R23")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_print_pad2(p):
    a = p.a
    a.raw()
    a.comment("PRINT_PAD2: R10 = value; prints two digits with a "
              "leading zero (date fields).  Values >= 100 print "
              "in full via PRINT_DEC.")
    a.label("PRINT_PAD2")
    a.push("R30")
    a.push("R20")
    a.mov("R10", "R20")
    a.cmpi("R20", 100)
    a.jc_far("PRINT_PAD2_SMALL")
    a.mov("R20", "R10")
    a.call("PRINT_DEC")
    a.jmp("PRINT_PAD2_OUT")
    a.label("PRINT_PAD2_SMALL")
    a.mov("R20", "R10")
    a.li("R11", 10)
    a.call("DIVMOD")                   # R12 tens, R13 ones
    a.mov("R13", "R20")
    a.mov("R12", "R10")
    a.addi("R10", 48)
    a.call("PUTCH")
    a.mov("R20", "R10")
    a.addi("R10", 48)
    a.call("PUTCH")
    a.label("PRINT_PAD2_OUT")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def _parse_number(p, name, base, digit_max):
    """Shared body for PARSE_DEC / PARSE_OCT."""
    a = p.a
    a.raw()
    a.comment("%s: R10 = byte ptr -> R11 = value (mod 65536), "
              "R12 = end ptr, R13 = digits consumed.  Skips "
              "leading spaces/tabs%s." %
              (name, ", accepts a leading - or +" if base == 10
               else ""))
    a.label(name)
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.push("R23")
    a.mov("R10", "R20")                # cursor
    a.li("R21", 0)                     # value
    a.li("R22", 0)                     # digits
    a.li("R23", 0)                     # sign
    a.label(name + "_SKIP")
    a.mov("R20", "R10")
    a.call("LDB")
    a.cmpi("R11", 32)
    a.jz_far(name + "_SKIP1")
    a.cmpi("R11", 9)
    a.jnz_far(name + "_SIGN")
    a.label(name + "_SKIP1")
    a.inc("R20")
    a.jmp(name + "_SKIP")
    a.label(name + "_SIGN")
    if base == 10:
        a.cmpi("R11", 45)              # '-'
        a.jnz_far(name + "_PLUS")
        a.li("R23", 1)
        a.inc("R20")
        a.jmp(name + "_L")
        a.label(name + "_PLUS")
        a.cmpi("R11", 43)              # '+'
        a.jnz_far(name + "_L")
        a.inc("R20")
    a.label(name + "_L")
    a.mov("R20", "R10")
    a.call("LDB")                      # R11 = ch
    a.cmpi("R11", 48)
    a.jc_far(name + "_D")              # below '0'
    a.cmpi("R11", 48 + digit_max + 1)
    a.jnc_far(name + "_D")             # above last digit
    a.subi("R11", 48)
    if base == 10:                     # value = value*10 + digit
        a.mov("R21", "R14")
        a.shl("R21", 3)
        a.shl("R14", 1)
        a.emit("ADD R14,R21")
    else:                              # value = value*8 + digit
        a.shl("R21", 3)
    a.emit("ADD R11,R21")
    a.inc("R20")
    a.inc("R22")
    a.jmp(name + "_L")
    a.label(name + "_D")
    if base == 10:
        a.tst("R23")
        a.jz_far(name + "_POS")
        a.li("R12", 0)
        subr(a, "R12", "R21", "R21")   # negate
        a.label(name + "_POS")
    a.mov("R21", "R11")
    a.mov("R20", "R12")
    a.mov("R22", "R13")
    a.pop("R23")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_parse_dec(p):
    _parse_number(p, "PARSE_DEC", 10, 9)


def lib_parse_oct(p):
    _parse_number(p, "PARSE_OCT", 8, 7)


def lib_arg(p):
    a = p.a
    a.raw()
    a.comment("ARG: R10 = index -> R11 = argv[index] byte ptr, "
              "or 0 if out of range.  Preserves R10; clobbers R12.")
    a.label("ARG")
    a.ldvar("R12", "D_ARGC")
    a.cmpr("R10", "R12")
    a.jnc_far("ARG_NONE")              # index >= argc
    a.ldvar("R12", "D_ARGV")
    a.shr("R12", 1)                    # argv word address
    a.emit("ADD R10,R12")
    a.emit("LOAD R12,R11")
    a.ret()
    a.label("ARG_NONE")
    a.li("R11", 0)
    a.ret()


def lib_basename(p):
    a = p.a
    a.raw()
    a.comment("BASENAME: R10 = path byte ptr -> R11 = ptr to the "
              "part after the last '/'.  Clobbers R10, R12-R14.")
    a.label("BASENAME")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.mov("R10", "R20")                # cursor
    a.mov("R10", "R21")                # basename so far
    a.label("BASENAME_L")
    a.mov("R20", "R10")
    a.call("LDB")
    a.tst("R11")
    a.jz_far("BASENAME_D")
    a.cmpi("R11", 47)                  # '/'
    a.jnz_far("BASENAME_NEXT")
    a.mov("R20", "R21")
    a.inc("R21")
    a.label("BASENAME_NEXT")
    a.inc("R20")
    a.jmp("BASENAME_L")
    a.label("BASENAME_D")
    a.mov("R21", "R11")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_joinpath(p):
    a = p.a
    a.raw()
    a.comment("JOINPATH: R10 = dst buf, R11 = dir, R12 = name; "
              "dst = dir + '/' + name (no double slash if dir "
              "ends with one, no slash if dir is empty).  Caller "
              "sizes dst.  Clobbers R10-R14.")
    a.label("JOINPATH")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.mov("R10", "R20")                # dst
    a.mov("R12", "R21")                # name
    a.call("STRCPY")                   # dst = dir, R12 = end
    a.mov("R12", "R22")
    a.cmpr("R22", "R20")
    a.jz_far("JOINPATH_NAME")          # empty dir
    a.mov("R22", "R10")
    a.dec("R10")
    a.call("LDB")                      # last char of dir
    a.cmpi("R11", 47)
    a.jz_far("JOINPATH_NAME")          # already ends with '/'
    a.mov("R22", "R10")
    a.li("R11", 47)
    a.call("STB")
    a.inc("R22")
    a.mov("R22", "R10")
    a.li("R11", 0)
    a.call("STB")
    a.label("JOINPATH_NAME")
    a.mov("R22", "R10")
    a.mov("R21", "R11")
    a.call("STRCPY")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def lib_rdget(p):
    a = p.a
    p.d.var("D_RD_FD", 0, "buffered-reader fd")
    p.d.var("D_RD_POS", 0, "buffered-reader position")
    p.d.var("D_RD_LEN", 0, "buffered-reader bytes valid")
    p.reserve("D_RD_BUF", 256, "512-byte buffered-reader buffer")
    a.raw()
    a.comment("RDINIT: R10 = fd.  RDGET: -> R11 = next byte, or "
              "0xFFFF at EOF/error.  One buffered stream at a "
              "time (grep).")
    a.label("RDINIT")
    a.stvar("R10", "D_RD_FD")
    setvar(a, "D_RD_POS", 0)
    setvar(a, "D_RD_LEN", 0)
    a.ret()
    a.label("RDGET")
    a.push("R30")
    a.label("RDGET_L")
    cmpvar_var(a, "D_RD_POS", "D_RD_LEN")
    a.jc_far("RDGET_HAVE")             # pos < len
    a.ldvar("R2", "D_RD_FD")
    a.li_bp("R3", "D_RD_BUF")
    a.li("R4", 512)
    a.sys(3, "read(fd, buf, 512)")
    check_err(a, "RDGET_EOF")
    a.tst("R1")
    a.jz_far("RDGET_EOF")
    a.stvar("R1", "D_RD_LEN")
    setvar(a, "D_RD_POS", 0)
    a.jmp("RDGET_L")
    a.label("RDGET_HAVE")
    a.li_bp("R10", "D_RD_BUF")
    a.ldvar("R11", "D_RD_POS")
    a.emit("ADD R11,R10")              # R10 = buf + pos
    a.call("LDB")                      # R11 = byte
    incvar(a, "D_RD_POS")              # clobbers R10 only
    a.pop("R30")
    a.ret()
    a.label("RDGET_EOF")
    a.li("R11", 0xFFFF)
    a.pop("R30")
    a.ret()


LIB = {
    "EXIT": ([], lib_exit),
    "STRLEN": ([], lib_strlen),
    "LDB": ([], lib_ldb),
    "STB": ([], lib_stb),
    "STRCMP": (["LDB"], lib_strcmp),
    "STRCPY": (["LDB", "STB"], lib_strcpy),
    "STRCAT": (["STRLEN", "STRCPY"], lib_strcat),
    "MEMCPY": (["LDB", "STB"], lib_memcpy),
    "PUTFD": (["STRLEN"], lib_putfd),
    "PUTS": (["PUTFD"], lib_putfd),
    "EPUTS": (["PUTFD"], lib_putfd),
    "PUTCH": (["STB", "PUTS"], lib_putch),
    "PUTNL": (["STB", "PUTS"], lib_putch),
    "WRITEALL": ([], lib_writeall),
    "COPYFD": (["WRITEALL"], lib_copyfd),
    "READLINE": (["LDB", "STB"], lib_readline),
    "DIVMOD": ([], lib_divmod),
    "PRINT_DEC": (["DIVMOD", "STB", "WRITEALL"], lib_print_dec),
    "EPRINT_DEC": (["DIVMOD", "STB", "WRITEALL"], lib_print_dec),
    "PRINT_DEC32": (["DIVMOD", "STB", "WRITEALL"], lib_print_dec32),
    "PRINT_PAD2": (["DIVMOD", "PUTCH", "PRINT_DEC"], lib_print_pad2),
    "PARSE_DEC": (["LDB"], lib_parse_dec),
    "PARSE_OCT": (["LDB"], lib_parse_oct),
    "ARG": ([], lib_arg),
    "BASENAME": (["LDB"], lib_basename),
    "JOINPATH": (["STRCPY", "LDB", "STB"], lib_joinpath),
    "RDGET": (["LDB"], lib_rdget),
    "RDINIT": (["LDB"], lib_rdget),
}


# ------------------------------------------------------------------
# init
# ------------------------------------------------------------------

def prog_init():
    p = Prog("init", "proc 1: open console, print motd, login "
             "prompt, fork/exec /bin/sh, respawn on exit")
    a, d = p.a, p.d
    d.string("D_CONSOLE", "/dev/console")
    d.string("D_MOTD", "/etc/motd")
    d.string("D_LOGIN", "login: ")
    d.string("D_SH", "/bin/sh")
    d.string("D_SHNAME", "sh")
    d.string("D_ROOT", "root")
    d.string("D_HOME_ROOT", "/")
    d.string("D_HOME_JEFF", "/home/jeff")
    d.string("D_EXECFAIL", "init: cannot exec /bin/sh\n")
    d.var("D_UID", 0, "uid for the shell child")
    d.var("D_HOME", 0, "home byte ptr for the shell child")
    p.reserve("D_LINE", 32, "64-byte login name buffer")
    p.reserve("D_ARGV_SH", 2, "argv array for sh: [\"sh\", 0]")
    p.need("PUTS", "EPUTS", "COPYFD", "READLINE", "STRCMP",
           "STRLEN", "LDB", "STB")

    a.comment("init is proc 1 and never exits.  Any login name is")
    a.comment("accepted with no password: \"root\" gets uid 0 and")
    a.comment("home /, any other name uid 10 and home /home/jeff.")
    a.comment("setuid/chdir happen in the child so init itself")
    a.comment("stays root and can set up the next login.")
    a.li_bp("R10", "D_SHNAME")
    a.stvar("R10", "D_ARGV_SH")
    a.li("R10", 0)
    a.stvar_off("R10", "D_ARGV_SH", 1)

    a.label("INIT_OPEN")
    a.li_bp("R2", "D_CONSOLE")
    a.li("R3", 2)                      # read/write
    a.sys(5, "open(\"/dev/console\", 2) -> fd 0")
    check_err(a, "INIT_OPEN_WAIT")
    a.jmp("INIT_DUP")
    a.label("INIT_OPEN_WAIT")
    a.li("R2", 1)
    a.sys(35, "sleep(1), then retry the console")
    a.jmp("INIT_OPEN")
    a.label("INIT_DUP")
    a.comment("open returned fd 0 (SPEC); dup it to 1 and 2.")
    a.li("R2", 0)
    a.sys(41, "dup(0) -> 1")
    a.li("R2", 0)
    a.sys(41, "dup(0) -> 2")

    a.comment("Print /etc/motd if present.")
    a.li_bp("R2", "D_MOTD")
    a.li("R3", 0)
    a.sys(5, "open(\"/etc/motd\", 0)")
    check_err(a, "INIT_LOGIN")
    a.mov("R1", "R20")                 # motd fd
    a.mov("R20", "R10")
    a.li("R11", 1)
    a.call("COPYFD")
    a.mov("R20", "R2")
    a.sys(6, "close(motd)")

    a.label("INIT_LOGIN")
    puts(a, "D_LOGIN")
    a.li_bp("R10", "D_LINE")
    a.li("R11", 64)
    a.li("R12", 0)
    a.call("READLINE")
    a.cmpi("R13", 0xFFFF)
    a.jz_far("INIT_EOF")
    a.tst("R13")
    a.jz_far("INIT_LOGIN")             # empty name: ask again
    a.comment("Trim leading/trailing spaces and tabs.")
    a.li_bp("R20", "D_LINE")           # name ptr
    a.label("INIT_TRIML")
    a.mov("R20", "R10")
    a.call("LDB")
    a.cmpi("R11", 32)
    a.jz_far("INIT_TRIML_INC")
    a.cmpi("R11", 9)
    a.jnz_far("INIT_TRIMR")
    a.label("INIT_TRIML_INC")
    a.inc("R20")
    a.jmp("INIT_TRIML")
    a.label("INIT_TRIMR")
    a.mov("R20", "R10")
    a.call("STRLEN")
    a.mov("R11", "R21")                # length
    a.label("INIT_TRIMR_L")
    a.tst("R21")
    a.jz_far("INIT_TRIMMED")
    addr(a, "R20", "R21", "R10")
    a.dec("R10")
    a.call("LDB")                      # last char
    a.cmpi("R11", 32)
    a.jz_far("INIT_TRIMR_CUT")
    a.cmpi("R11", 9)
    a.jnz_far("INIT_TRIMMED")
    a.label("INIT_TRIMR_CUT")
    a.dec("R21")
    addr(a, "R20", "R21", "R10")
    a.li("R11", 0)
    a.call("STB")
    a.jmp("INIT_TRIMR_L")
    a.label("INIT_TRIMMED")
    a.tst("R21")
    a.jz_far("INIT_LOGIN")             # all whitespace
    a.mov("R20", "R10")
    a.li_bp("R11", "D_ROOT")
    a.call("STRCMP")
    a.tst("R12")
    a.jnz_far("INIT_JEFF")
    setvar(a, "D_UID", 0)
    a.li_bp("R10", "D_HOME_ROOT")
    a.stvar("R10", "D_HOME")
    a.jmp("INIT_FORK")
    a.label("INIT_JEFF")
    setvar(a, "D_UID", 10)
    a.li_bp("R10", "D_HOME_JEFF")
    a.stvar("R10", "D_HOME")

    a.label("INIT_FORK")
    a.sys(2, "fork()")
    check_err(a, "INIT_FORK_WAIT")
    a.tst("R1")
    a.jz_far("INIT_CHILD")
    a.comment("Parent: wait for the shell, then prompt again.")
    a.sys(7, "wait() -> pid, R2 = status")
    a.jmp("INIT_LOGIN")
    a.label("INIT_FORK_WAIT")
    a.li("R2", 1)
    a.sys(35, "sleep(1) after fork failure")
    a.jmp("INIT_LOGIN")
    a.label("INIT_EOF")
    a.li("R2", 1)
    a.sys(35, "sleep(1) on console EOF, avoid spinning")
    a.jmp("INIT_LOGIN")

    a.label("INIT_CHILD")
    a.ldvar("R2", "D_UID")
    a.sys(23, "setuid(uid)")
    a.ldvar("R2", "D_HOME")
    a.sys(12, "chdir(home); error ignored")
    a.li_bp("R2", "D_SH")
    a.li_bp("R3", "D_ARGV_SH")
    a.sys(11, "exec(\"/bin/sh\", [\"sh\", 0])")
    eputs(a, "D_EXECFAIL")
    exitc(a, 1)                        # init respawns / re-prompts
    exitc(a, 1)                        # guard: MAIN never falls out
    return p


# ------------------------------------------------------------------
# sh
# ------------------------------------------------------------------

T_WORD, T_PIPE, T_SEMI, T_AMP, T_LT, T_GT, T_GTGT = range(7)
MAXTOK = 64
MAXSTAGE = 4


def prog_sh():
    p = Prog("sh", "shell: #/$ prompt, quotes, ; & | < > >>, "
             "# comments, builtins cd/exit/wait/pwd/echo")
    a, d = p.a, p.d
    d.string("D_PROMPT_ROOT", "# ")
    d.string("D_PROMPT_USER", "$ ")
    d.string("D_BIN", "/bin/")
    d.string("D_USRBIN", "/usr/bin/")
    d.string("D_DOTSLASH", "./")
    d.string("D_NOTFOUND", ": not found\n")
    d.string("D_CANNOTOPEN", ": cannot open\n")
    d.string("D_CANNOTCREAT", ": cannot create\n")
    d.string("D_TOOMANY", "sh: too many words\n")
    d.string("D_CANNOTFORK", "sh: cannot fork\n")
    d.string("D_CANNOTPIPE", "sh: cannot pipe\n")
    d.string("D_SYNTAX", "sh: syntax error\n")
    d.string("D_B_CD", "cd")
    d.string("D_B_EXIT", "exit")
    d.string("D_B_WAIT", "wait")
    d.string("D_B_PWD", "pwd")
    d.string("D_B_ECHO", "echo")
    d.string("D_HOME_ROOT", "/")
    d.string("D_HOME_JEFF", "/home/jeff")
    d.string("D_CD_ERR1", "cd: ")
    d.string("D_CD_ERR2", ": cannot chdir\n")
    d.string("D_CD_ERRHOME", "cd: cannot chdir home\n")
    d.string("D_PWD_ERR", "pwd: cannot getcwd\n")
    d.string("D_SPACE", " ")
    d.string("D_MINUS_N", "-n")
    for v in ("D_NTOK", "D_SEG_START", "D_SEG_END", "D_BG",
              "D_NSTAGE", "D_STAGE_I", "D_TOK_I", "D_STAGE_CURSTART",
              "D_SEG_ERR", "D_NPIPES", "D_PIPE_I", "D_WAIT_I",
              "D_CUR_START", "D_CUR_END", "D_BUILTIN", "D_BARGC",
              "D_EARGC", "D_LASTSTAT", "D_TTY", "D_REDIR_TYPE",
              "D_ECHO_I", "D_ECHO_FIRST", "D_ECHO_NL", "D_CP_I",
              "D_CP_N"):
        d.var(v, 0)
    p.reserve("D_LINE", 256, "512-byte input line")
    p.reserve("D_TOKBUF", 256, "512-byte token text (separate from "
              "D_LINE so NUL-terminating a word cannot overwrite "
              "an operator not yet lexed)")
    p.reserve("D_TOKPTR", MAXTOK, "token byte ptrs")
    p.reserve("D_TOKTYPE", MAXTOK, "token types 0..6")
    p.reserve("D_STAGE_START", MAXSTAGE, "stage token ranges")
    p.reserve("D_STAGE_END", MAXSTAGE, "stage token ranges")
    p.reserve("D_PIPEFDS", 2 * (MAXSTAGE - 1), "pipe fds")
    p.reserve("D_PIDS", MAXSTAGE, "child pids")
    p.reserve("D_EARGV", 34, "external argv byte ptrs")
    p.reserve("D_BARGV", 34, "builtin argv byte ptrs")
    p.reserve("D_PATHBUF", 64, "128-byte exec path")
    p.reserve("D_CWDBUF", 128, "256-byte getcwd buffer")
    p.reserve("D_STATBUF", 8, "stat buffer (16 bytes)")
    p.need("PUTS", "EPUTS", "PUTNL", "PRINT_DEC", "READLINE",
           "LDB", "STB", "STRCMP", "STRCPY", "STRCAT", "PARSE_DEC")

    a.comment("sh: prompt only when fd 0 is a character device")
    a.comment("(fstat mode char bit), so scripted input stays")
    a.comment("clean.  SIGINT is ignored in the shell and reset")
    a.comment("to default in children.  No globbing, variables")
    a.comment("or $? expansion (V6 sh had no variables either).")
    a.li("R2", 2)                      # SIGINT
    a.li("R3", 1)                      # ignore
    a.sys(48, "signal(2, ignore)")
    a.li("R2", 0)
    a.li_bp("R3", "D_STATBUF")
    a.sys(28, "fstat(0, buf)")
    check_err(a, "SH_TTY_YES")         # cannot tell: prompt
    a.li("R26", "D_STATBUF")
    a.emit("LOAD R26,R10")             # mode word
    a.andi("R10", 8192)                # 020000 octal: char device
    a.tst("R10")
    a.jz_far("SH_TTY_NO")
    a.label("SH_TTY_YES")
    setvar(a, "D_TTY", 1)
    a.jmp("SH_LOOP")
    a.label("SH_TTY_NO")
    setvar(a, "D_TTY", 0)

    a.label("SH_LOOP")
    cmpvar_imm(a, "D_TTY", 0)
    a.jz_far("SH_READ")
    a.sys(24, "getuid()")
    a.tst("R1")
    a.jnz_far("SH_PROMPT_USER")
    puts(a, "D_PROMPT_ROOT")
    a.jmp("SH_READ")
    a.label("SH_PROMPT_USER")
    puts(a, "D_PROMPT_USER")
    a.label("SH_READ")
    a.li_bp("R10", "D_LINE")
    a.li("R11", 512)
    a.li("R12", 0)
    a.call("READLINE")
    a.cmpi("R13", 0xFFFF)
    a.jz_far("SH_EOF")
    a.call("LEX")
    a.tst("R12")
    a.jnz_far("SH_LOOP")               # lexer already complained
    a.call("EXEC_LINE")
    a.jmp("SH_LOOP")
    a.label("SH_EOF")
    cmpvar_imm(a, "D_TTY", 0)
    a.jz_far("SH_EXIT")
    a.call("PUTNL")
    a.label("SH_EXIT")
    exitc(a, 0)

    _sh_lexer(p)
    _sh_exec(p)
    _sh_builtins(p)
    _sh_child(p)
    return p


def _sh_emit_token(a, type_value):
    """Append an operator token; R22 = ntok.  Jumps to
    LEX_TOOMANY when the table is full."""
    a.cmpi("R22", MAXTOK)
    a.jnc_far("LEX_TOOMANY")
    a.li("R10", 0)
    starr(a, "D_TOKPTR", "R22", "R10")
    a.li("R10", type_value)
    starr(a, "D_TOKTYPE", "R22", "R10")
    a.inc("R22")


def _sh_lexer(p):
    a = p.a
    a.raw()
    a.comment("LEX: tokenise D_LINE into D_TOKPTR/D_TOKTYPE, word")
    a.comment("text copied to D_TOKBUF with quotes removed.")
    a.comment("Types: 0 word 1 | 2 ; 3 & 4 < 5 > 6 >>.")
    a.comment("Single quotes literal, double quotes allow \\x,")
    a.comment("backslash quotes the next char outside quotes,")
    a.comment("# at a token boundary comments out the rest.")
    a.comment("-> R12 = 0 ok, 1 error (message printed).")
    a.label("LEX")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.li_bp("R20", "D_LINE")           # read ptr
    a.li_bp("R21", "D_TOKBUF")         # write ptr
    a.li("R22", 0)                     # ntok
    a.label("LEX_MAIN")
    a.mov("R20", "R10")
    a.call("LDB")
    a.mov("R11", "R18")                # ch
    a.tst("R18")
    a.jz_far("LEX_DONE")
    a.cmpi("R18", 32)
    a.jz_far("LEX_SKIP")
    a.cmpi("R18", 9)
    a.jz_far("LEX_SKIP")
    a.cmpi("R18", 35)                  # '#'
    a.jz_far("LEX_DONE")
    a.cmpi("R18", 124)                 # '|'
    a.jz_far("LEX_PIPE")
    a.cmpi("R18", 59)                  # ';'
    a.jz_far("LEX_SEMI")
    a.cmpi("R18", 38)                  # '&'
    a.jz_far("LEX_AMP")
    a.cmpi("R18", 60)                  # '<'
    a.jz_far("LEX_LT")
    a.cmpi("R18", 62)                  # '>'
    a.jz_far("LEX_GT")
    a.comment("Word token.")
    a.cmpi("R22", MAXTOK)
    a.jnc_far("LEX_TOOMANY")
    starr(a, "D_TOKPTR", "R22", "R21")
    a.li("R10", T_WORD)
    starr(a, "D_TOKTYPE", "R22", "R10")
    a.inc("R22")
    a.label("LEX_WORD")
    a.mov("R20", "R10")
    a.call("LDB")
    a.mov("R11", "R18")
    a.tst("R18")
    a.jz_far("LEX_WORD_END")
    for ch in (32, 9, 124, 59, 38, 60, 62):
        a.cmpi("R18", ch)
        a.jz_far("LEX_WORD_END")
    a.cmpi("R18", 39)                  # single quote
    a.jz_far("LEX_SQ_START")
    a.cmpi("R18", 34)                  # double quote
    a.jz_far("LEX_DQ_START")
    a.cmpi("R18", 92)                  # backslash
    a.jz_far("LEX_BS")
    a.mov("R21", "R10")                # ordinary char: copy
    a.mov("R18", "R11")
    a.call("STB")
    a.inc("R20")
    a.inc("R21")
    a.jmp("LEX_WORD")
    a.label("LEX_BS")
    a.inc("R20")
    a.mov("R20", "R10")
    a.call("LDB")
    a.mov("R11", "R18")
    a.tst("R18")
    a.jz_far("LEX_WORD_END")
    a.mov("R21", "R10")
    a.mov("R18", "R11")
    a.call("STB")
    a.inc("R20")
    a.inc("R21")
    a.jmp("LEX_WORD")
    a.label("LEX_SQ_START")
    a.inc("R20")
    a.label("LEX_SQ")
    a.mov("R20", "R10")
    a.call("LDB")
    a.mov("R11", "R18")
    a.tst("R18")
    a.jz_far("LEX_WORD_END")           # unterminated: accept
    a.cmpi("R18", 39)
    a.jz_far("LEX_SQ_END")
    a.mov("R21", "R10")
    a.mov("R18", "R11")
    a.call("STB")
    a.inc("R20")
    a.inc("R21")
    a.jmp("LEX_SQ")
    a.label("LEX_SQ_END")
    a.inc("R20")
    a.jmp("LEX_WORD")
    a.label("LEX_DQ_START")
    a.inc("R20")
    a.label("LEX_DQ")
    a.mov("R20", "R10")
    a.call("LDB")
    a.mov("R11", "R18")
    a.tst("R18")
    a.jz_far("LEX_WORD_END")
    a.cmpi("R18", 34)
    a.jz_far("LEX_DQ_END")
    a.cmpi("R18", 92)
    a.jnz_far("LEX_DQ_COPY")
    a.inc("R20")                       # escaped char in quotes
    a.mov("R20", "R10")
    a.call("LDB")
    a.mov("R11", "R18")
    a.tst("R18")
    a.jz_far("LEX_WORD_END")
    a.label("LEX_DQ_COPY")
    a.mov("R21", "R10")
    a.mov("R18", "R11")
    a.call("STB")
    a.inc("R20")
    a.inc("R21")
    a.jmp("LEX_DQ")
    a.label("LEX_DQ_END")
    a.inc("R20")
    a.jmp("LEX_WORD")
    a.label("LEX_WORD_END")
    a.mov("R21", "R10")
    a.li("R11", 0)
    a.call("STB")
    a.inc("R21")
    a.jmp("LEX_MAIN")
    a.label("LEX_SKIP")
    a.inc("R20")
    a.jmp("LEX_MAIN")
    a.label("LEX_PIPE")
    _sh_emit_token(a, T_PIPE)
    a.inc("R20")
    a.jmp("LEX_MAIN")
    a.label("LEX_SEMI")
    _sh_emit_token(a, T_SEMI)
    a.inc("R20")
    a.jmp("LEX_MAIN")
    a.label("LEX_AMP")
    _sh_emit_token(a, T_AMP)
    a.inc("R20")
    a.jmp("LEX_MAIN")
    a.label("LEX_LT")
    _sh_emit_token(a, T_LT)
    a.inc("R20")
    a.jmp("LEX_MAIN")
    a.label("LEX_GT")
    a.mov("R20", "R10")
    a.inc("R10")
    a.call("LDB")                      # next char
    a.cmpi("R11", 62)
    a.jnz_far("LEX_GT_ONE")
    _sh_emit_token(a, T_GTGT)
    a.inc("R20")
    a.inc("R20")
    a.jmp("LEX_MAIN")
    a.label("LEX_GT_ONE")
    _sh_emit_token(a, T_GT)
    a.inc("R20")
    a.jmp("LEX_MAIN")
    a.label("LEX_DONE")
    a.stvar("R22", "D_NTOK")
    a.li("R12", 0)
    a.jmp("LEX_OUT")
    a.label("LEX_TOOMANY")
    eputs(a, "D_TOOMANY")
    a.stvar("R22", "D_NTOK")
    a.li("R12", 1)
    a.label("LEX_OUT")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def _tok_type(a, index_label, dst="R11"):
    a.ldvar("R10", index_label)
    ldarr(a, "D_TOKTYPE", "R10", dst)


def _sh_exec(p):
    a = p.a
    a.raw()
    a.comment("EXEC_LINE: run each ;- or &-separated segment.")
    a.label("EXEC_LINE")
    a.push("R30")
    setvar(a, "D_SEG_START", 0)
    a.label("EL_SEG_LOOP")
    cmpvar_var(a, "D_SEG_START", "D_NTOK")
    a.jnc_far("EL_DONE")               # start >= ntok
    a.ldvar("R10", "D_SEG_START")
    a.stvar("R10", "D_SEG_END")
    setvar(a, "D_BG", 0)
    a.label("EL_FIND")
    cmpvar_var(a, "D_SEG_END", "D_NTOK")
    a.jnc_far("EL_HAVE_SEG")
    _tok_type(a, "D_SEG_END")
    a.cmpi("R11", T_SEMI)
    a.jz_far("EL_HAVE_SEG")
    a.cmpi("R11", T_AMP)
    a.jz_far("EL_BG")
    incvar(a, "D_SEG_END")
    a.jmp("EL_FIND")
    a.label("EL_BG")
    setvar(a, "D_BG", 1)
    a.label("EL_HAVE_SEG")
    a.call("EXEC_SEGMENT")
    cmpvar_var(a, "D_SEG_END", "D_NTOK")
    a.jnc_far("EL_DONE")
    a.ldvar("R10", "D_SEG_END")
    a.inc("R10")
    a.stvar("R10", "D_SEG_START")      # skip the separator
    a.jmp("EL_SEG_LOOP")
    a.label("EL_DONE")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("ADD_STAGE: record stage [D_STAGE_CURSTART,")
    a.comment("D_TOK_I).  Sets D_SEG_ERR on syntax error / more")
    a.comment("than 4 stages.  An empty whole segment is allowed")
    a.comment("(empty line, stray ;); an empty pipeline stage")
    a.comment("is a syntax error.")
    a.label("ADD_STAGE")
    a.push("R30")
    cmpvar_imm(a, "D_NSTAGE", MAXSTAGE)
    a.jnc_far("ADD_STAGE_ERR")
    cmpvar_var(a, "D_STAGE_CURSTART", "D_TOK_I")
    a.jnz_far("ADD_STAGE_OK")
    cmpvar_var(a, "D_SEG_START", "D_SEG_END")
    a.jz_far("ADD_STAGE_OK")           # empty segment
    a.jmp("ADD_STAGE_ERR")
    a.label("ADD_STAGE_OK")
    a.ldvar("R10", "D_NSTAGE")
    a.ldvar("R11", "D_STAGE_CURSTART")
    starr(a, "D_STAGE_START", "R10", "R11")
    a.ldvar("R10", "D_NSTAGE")
    a.ldvar("R11", "D_TOK_I")
    starr(a, "D_STAGE_END", "R10", "R11")
    incvar(a, "D_NSTAGE")
    a.pop("R30")
    a.ret()
    a.label("ADD_STAGE_ERR")
    eputs(a, "D_SYNTAX")
    setvar(a, "D_SEG_ERR", 1)
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("EXEC_SEGMENT: one pipeline (or single command).")
    a.comment("A lone foreground builtin with no redirection")
    a.comment("runs in the shell (cd/exit must); everything else")
    a.comment("forks one child per stage, pipes wired before")
    a.comment("redirection, parent waits unless background.")
    a.label("EXEC_SEGMENT")
    a.push("R30")
    setvar(a, "D_NSTAGE", 0)
    setvar(a, "D_SEG_ERR", 0)
    a.ldvar("R10", "D_SEG_START")
    a.stvar("R10", "D_TOK_I")
    a.stvar("R10", "D_STAGE_CURSTART")
    a.label("ES_SPLIT")
    cmpvar_var(a, "D_TOK_I", "D_SEG_END")
    a.jnc_far("ES_LASTSTAGE")
    _tok_type(a, "D_TOK_I")
    a.cmpi("R11", T_PIPE)
    a.jnz_far("ES_SPLIT_NEXT")
    a.call("ADD_STAGE")
    cmpvar_imm(a, "D_SEG_ERR", 0)
    a.jnz_far("ES_RET")
    incvar(a, "D_TOK_I")
    a.ldvar("R10", "D_TOK_I")
    a.stvar("R10", "D_STAGE_CURSTART")
    a.jmp("ES_SPLIT")
    a.label("ES_SPLIT_NEXT")
    incvar(a, "D_TOK_I")
    a.jmp("ES_SPLIT")
    a.label("ES_LASTSTAGE")
    a.ldvar("R10", "D_SEG_END")
    a.stvar("R10", "D_TOK_I")
    a.call("ADD_STAGE")
    cmpvar_imm(a, "D_SEG_ERR", 0)
    a.jnz_far("ES_RET")
    cmpvar_imm(a, "D_NSTAGE", 1)
    a.jnz_far("ES_RUN")
    a.li("R10", 0)
    ldarr(a, "D_STAGE_START", "R10", "R11")
    a.li("R10", 0)
    ldarr(a, "D_STAGE_END", "R10", "R12")
    a.cmpr("R11", "R12")
    a.jz_far("ES_RET")                 # empty segment
    a.label("ES_RUN")
    a.call("CHECK_BUILTIN_INPROC")     # R12 = builtin code or 0
    a.tst("R12")
    a.jz_far("ES_FORK_ALL")
    a.li("R10", 0)
    ldarr(a, "D_STAGE_START", "R10", "R11")
    a.stvar("R11", "D_CUR_START")
    a.li("R10", 0)
    ldarr(a, "D_STAGE_END", "R10", "R11")
    a.stvar("R11", "D_CUR_END")
    a.mov("R12", "R10")
    a.call("RUN_BUILTIN")              # R1 = status
    a.stvar("R1", "D_LASTSTAT")
    a.jmp("ES_RET")

    a.label("ES_FORK_ALL")
    a.ldvar("R10", "D_NSTAGE")
    a.dec("R10")
    a.stvar("R10", "D_NPIPES")
    setvar(a, "D_PIPE_I", 0)
    a.label("ES_PIPE_LOOP")
    cmpvar_var(a, "D_PIPE_I", "D_NPIPES")
    a.jnc_far("ES_FORK_INIT")
    a.li_bp("R2", "D_PIPEFDS")
    a.ldvar("R10", "D_PIPE_I")
    a.shl("R10", 2)                    # 2 words = 4 bytes per pipe
    a.emit("ADD R10,R2")
    a.sys(42, "pipe(&fds[2*i]) fills two u16 fds")
    check_err(a, "ES_PIPE_ERR")
    incvar(a, "D_PIPE_I")
    a.jmp("ES_PIPE_LOOP")
    a.label("ES_PIPE_ERR")
    eputs(a, "D_CANNOTPIPE")
    a.ldvar("R10", "D_PIPE_I")         # close pipes made so far
    a.stvar("R10", "D_NPIPES")
    a.call("CLOSE_PIPES")
    a.jmp("ES_RET")
    a.label("ES_FORK_INIT")
    setvar(a, "D_STAGE_I", 0)
    a.label("ES_FORK_LOOP")
    cmpvar_var(a, "D_STAGE_I", "D_NSTAGE")
    a.jnc_far("ES_PARENT_CLOSE")
    a.sys(2, "fork()")
    check_err(a, "ES_FORK_ERR")
    a.tst("R1")
    a.jz_far("ES_CHILD")
    a.ldvar("R10", "D_STAGE_I")
    starr(a, "D_PIDS", "R10", "R1")
    incvar(a, "D_STAGE_I")
    a.jmp("ES_FORK_LOOP")
    a.label("ES_FORK_ERR")
    eputs(a, "D_CANNOTFORK")
    a.ldvar("R10", "D_STAGE_I")        # wait only for forked stages
    a.stvar("R10", "D_NSTAGE")
    a.label("ES_PARENT_CLOSE")
    a.call("CLOSE_PIPES")
    cmpvar_imm(a, "D_BG", 0)
    a.jnz_far("ES_BG_PRINT")
    setvar(a, "D_WAIT_I", 0)
    a.label("ES_WAIT")
    cmpvar_var(a, "D_WAIT_I", "D_NSTAGE")
    a.jnc_far("ES_RET")
    a.sys(7, "wait() -> pid, R2 = status")
    check_err(a, "ES_RET")             # no children left
    a.stvar("R2", "D_LASTSTAT")
    incvar(a, "D_WAIT_I")
    a.jmp("ES_WAIT")
    a.label("ES_BG_PRINT")
    cmpvar_imm(a, "D_NSTAGE", 0)
    a.jz_far("ES_RET")
    a.ldvar("R10", "D_NSTAGE")
    a.dec("R10")
    ldarr(a, "D_PIDS", "R10", "R10")   # last stage pid
    a.call("PRINT_DEC")
    a.call("PUTNL")
    a.jmp("ES_RET")
    a.label("ES_CHILD")
    a.call("CHILD_EXEC")               # never returns
    exitc(a, 127)
    a.label("ES_RET")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("CLOSE_PIPES: close every pipe fd > 2 (originals;")
    a.comment("dup'ed 0/1 are never in the table).")
    a.label("CLOSE_PIPES")
    a.push("R30")
    a.ldvar("R10", "D_NPIPES")
    a.shl("R10", 1)
    a.stvar("R10", "D_CP_N")
    setvar(a, "D_CP_I", 0)
    a.label("CLOSE_PIPES_L")
    cmpvar_var(a, "D_CP_I", "D_CP_N")
    a.jnc_far("CLOSE_PIPES_D")
    a.ldvar("R10", "D_CP_I")
    ldarr(a, "D_PIPEFDS", "R10", "R11")
    a.cmpi("R11", 3)
    a.jc_far("CLOSE_PIPES_NEXT")       # fd <= 2: leave it
    a.mov("R11", "R2")
    a.sys(6, "close(pipe fd)")
    a.label("CLOSE_PIPES_NEXT")
    incvar(a, "D_CP_I")
    a.jmp("CLOSE_PIPES_L")
    a.label("CLOSE_PIPES_D")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("REDIR_FD: R10 = fd, R11 = target (0 or 1).  Close")
    a.comment("target, dup(fd) into the lowest free slot (the")
    a.comment("target, since 0/1/2 are otherwise open), close fd.")
    a.label("REDIR_FD")
    a.cmpr("R10", "R11")
    a.jz_far("REDIR_FD_D")
    a.push("R20")
    a.push("R21")
    a.mov("R10", "R20")
    a.mov("R11", "R21")
    a.mov("R21", "R2")
    a.sys(6, "close(target)")
    a.mov("R20", "R2")
    a.sys(41, "dup(fd) -> target")
    a.mov("R20", "R2")
    a.sys(6, "close(fd)")
    a.pop("R21")
    a.pop("R20")
    a.label("REDIR_FD_D")
    a.ret()

    a.raw()
    a.comment("CHECK_BUILTIN_INPROC: -> R12 = builtin code if")
    a.comment("this segment is a lone foreground builtin with")
    a.comment("no redirection, else 0.")
    a.label("CHECK_BUILTIN_INPROC")
    a.push("R30")
    setvar(a, "D_BUILTIN", 0)
    cmpvar_imm(a, "D_NSTAGE", 1)
    a.jnz_far("CB_NO")
    cmpvar_imm(a, "D_BG", 0)
    a.jnz_far("CB_NO")
    a.li("R10", 0)
    ldarr(a, "D_STAGE_START", "R10", "R11")
    a.stvar("R11", "D_TOK_I")
    a.li("R10", 0)
    ldarr(a, "D_STAGE_END", "R10", "R11")
    a.stvar("R11", "D_CUR_END")
    a.label("CB_SCAN")
    cmpvar_var(a, "D_TOK_I", "D_CUR_END")
    a.jnc_far("CB_FIRST")
    _tok_type(a, "D_TOK_I")
    a.cmpi("R11", T_WORD)
    a.jnz_far("CB_NO")                 # redirection present
    incvar(a, "D_TOK_I")
    a.jmp("CB_SCAN")
    a.label("CB_FIRST")
    a.li("R10", 0)
    ldarr(a, "D_STAGE_START", "R10", "R11")
    a.stvar("R11", "D_TOK_I")
    cmpvar_var(a, "D_TOK_I", "D_CUR_END")
    a.jnc_far("CB_NO")                 # empty
    a.ldvar("R10", "D_TOK_I")
    ldarr(a, "D_TOKPTR", "R10", "R10")
    a.call("BUILTIN_CODE")             # R11 = code
    a.stvar("R11", "D_BUILTIN")
    a.mov("R11", "R12")
    a.pop("R30")
    a.ret()
    a.label("CB_NO")
    a.li("R12", 0)
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("BUILTIN_CODE: R10 = word -> R11 = 1 cd, 2 exit,")
    a.comment("3 wait, 4 pwd, 5 echo, 0 not a builtin.")
    a.label("BUILTIN_CODE")
    a.push("R30")
    a.push("R20")
    a.mov("R10", "R20")
    for code, label in ((1, "D_B_CD"), (2, "D_B_EXIT"),
                        (3, "D_B_WAIT"), (4, "D_B_PWD"),
                        (5, "D_B_ECHO")):
        a.mov("R20", "R10")
        a.li_bp("R11", label)
        a.call("STRCMP")
        a.tst("R12")
        a.jz_far("BUILTIN_CODE_%d" % code)
    a.li("R11", 0)
    a.jmp("BUILTIN_CODE_OUT")
    for code in range(1, 6):
        a.label("BUILTIN_CODE_%d" % code)
        a.li("R11", code)
        a.jmp("BUILTIN_CODE_OUT")
    a.label("BUILTIN_CODE_OUT")
    a.pop("R20")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("HAS_SLASH: R10 = word -> R11 = 1 if it contains '/'.")
    a.label("HAS_SLASH")
    a.push("R30")
    a.push("R20")
    a.mov("R10", "R20")
    a.label("HAS_SLASH_L")
    a.mov("R20", "R10")
    a.call("LDB")
    a.tst("R11")
    a.jz_far("HAS_SLASH_NO")
    a.cmpi("R11", 47)
    a.jz_far("HAS_SLASH_YES")
    a.inc("R20")
    a.jmp("HAS_SLASH_L")
    a.label("HAS_SLASH_YES")
    a.li("R11", 1)
    a.jmp("HAS_SLASH_OUT")
    a.label("HAS_SLASH_NO")
    a.li("R11", 0)
    a.label("HAS_SLASH_OUT")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def _build_argv(a, argv_label, argc_label, tag):
    """Collect word tokens in [D_CUR_START, D_CUR_END) into a
    0-terminated argv array, skipping redirection operators and
    their targets.  Sets argc_label.  Clobbers R10-R12."""
    setvar(a, argc_label, 0)
    a.ldvar("R10", "D_CUR_START")
    a.stvar("R10", "D_TOK_I")
    a.label(tag + "_L")
    cmpvar_var(a, "D_TOK_I", "D_CUR_END")
    a.jnc_far(tag + "_D")
    _tok_type(a, "D_TOK_I")
    a.cmpi("R11", T_WORD)
    a.jz_far(tag + "_WORD")
    incvar(a, "D_TOK_I")               # operator: skip it and
    incvar(a, "D_TOK_I")               # its target word
    a.jmp(tag + "_L")
    a.label(tag + "_WORD")
    cmpvar_imm(a, argc_label, 33)
    a.jnc_far(tag + "_NEXT")           # argv full: drop extras
    a.ldvar("R10", "D_TOK_I")
    ldarr(a, "D_TOKPTR", "R10", "R11")
    a.ldvar("R10", argc_label)
    starr(a, argv_label, "R10", "R11")
    incvar(a, argc_label)
    a.label(tag + "_NEXT")
    incvar(a, "D_TOK_I")
    a.jmp(tag + "_L")
    a.label(tag + "_D")
    a.ldvar("R10", argc_label)
    a.li("R11", 0)
    starr(a, argv_label, "R10", "R11")


def _sh_builtins(p):
    a = p.a
    a.raw()
    a.comment("RUN_BUILTIN: R10 = builtin code, stage tokens in")
    a.comment("D_CUR_START/D_CUR_END -> R1 = status.  exit never")
    a.comment("returns.  Runs in the shell or in a forked child")
    a.comment("(pipeline/background/redirection), same code.")
    a.label("RUN_BUILTIN")
    a.push("R30")
    a.stvar("R10", "D_BUILTIN")
    _build_argv(a, "D_BARGV", "D_BARGC", "RB_ARGV")
    cmpvar_imm(a, "D_BUILTIN", 1)
    a.jz_far("RB_CD")
    cmpvar_imm(a, "D_BUILTIN", 2)
    a.jz_far("RB_EXIT")
    cmpvar_imm(a, "D_BUILTIN", 3)
    a.jz_far("RB_WAIT")
    cmpvar_imm(a, "D_BUILTIN", 4)
    a.jz_far("RB_PWD")
    a.jmp("RB_ECHO")

    a.label("RB_CD")
    cmpvar_imm(a, "D_BARGC", 2)
    a.jc_far("RB_CD_HOME")             # no argument: go home
    a.li("R10", 1)
    ldarr(a, "D_BARGV", "R10", "R2")
    a.sys(12, "chdir(arg)")
    check_err(a, "RB_CD_ERR")
    a.li("R1", 0)
    a.jmp("RB_OUT")
    a.label("RB_CD_ERR")
    eputs(a, "D_CD_ERR1")
    a.li("R10", 1)
    ldarr(a, "D_BARGV", "R10", "R10")
    a.call("EPUTS")
    eputs(a, "D_CD_ERR2")
    a.li("R1", 1)
    a.jmp("RB_OUT")
    a.label("RB_CD_HOME")
    a.sys(24, "getuid()")
    a.tst("R1")
    a.jnz_far("RB_CD_HOME_JEFF")
    a.li_bp("R2", "D_HOME_ROOT")
    a.jmp("RB_CD_HOME_GO")
    a.label("RB_CD_HOME_JEFF")
    a.li_bp("R2", "D_HOME_JEFF")
    a.label("RB_CD_HOME_GO")
    a.sys(12, "chdir(home)")
    check_err(a, "RB_CD_HOME_ERR")
    a.li("R1", 0)
    a.jmp("RB_OUT")
    a.label("RB_CD_HOME_ERR")
    eputs(a, "D_CD_ERRHOME")
    a.li("R1", 1)
    a.jmp("RB_OUT")

    a.label("RB_EXIT")
    cmpvar_imm(a, "D_BARGC", 2)
    a.jc_far("RB_EXIT_0")
    a.li("R10", 1)
    ldarr(a, "D_BARGV", "R10", "R10")
    a.call("PARSE_DEC")                # R11 = status
    a.tst("R13")
    a.jz_far("RB_EXIT_0")
    a.mov("R11", "R10")
    a.call("EXIT")
    a.label("RB_EXIT_0")
    exitc(a, 0)

    a.label("RB_WAIT")
    a.sys(7, "wait() for background children")
    check_err(a, "RB_WAIT_D")
    a.jmp("RB_WAIT")
    a.label("RB_WAIT_D")
    a.li("R1", 0)
    a.jmp("RB_OUT")

    a.label("RB_PWD")
    a.li_bp("R2", "D_CWDBUF")
    a.li("R3", 256)
    a.sys(49, "getcwd(buf, 256)")
    check_err(a, "RB_PWD_ERR")
    a.li_bp("R10", "D_CWDBUF")
    a.call("PUTS")
    a.call("PUTNL")
    a.li("R1", 0)
    a.jmp("RB_OUT")
    a.label("RB_PWD_ERR")
    eputs(a, "D_PWD_ERR")
    a.li("R1", 1)
    a.jmp("RB_OUT")

    a.label("RB_ECHO")
    setvar(a, "D_ECHO_I", 1)
    setvar(a, "D_ECHO_FIRST", 1)
    setvar(a, "D_ECHO_NL", 1)
    cmpvar_imm(a, "D_BARGC", 2)
    a.jc_far("RB_ECHO_L")
    a.li("R10", 1)
    ldarr(a, "D_BARGV", "R10", "R10")
    a.li_bp("R11", "D_MINUS_N")
    a.call("STRCMP")
    a.tst("R12")
    a.jnz_far("RB_ECHO_L")
    setvar(a, "D_ECHO_NL", 0)
    setvar(a, "D_ECHO_I", 2)
    setvar(a, "D_ECHO_FIRST", 2)
    a.label("RB_ECHO_L")
    cmpvar_var(a, "D_ECHO_I", "D_BARGC")
    a.jnc_far("RB_ECHO_D")
    cmpvar_var(a, "D_ECHO_I", "D_ECHO_FIRST")
    a.jz_far("RB_ECHO_WORD")
    puts(a, "D_SPACE")
    a.label("RB_ECHO_WORD")
    a.ldvar("R10", "D_ECHO_I")
    ldarr(a, "D_BARGV", "R10", "R10")
    a.call("PUTS")
    incvar(a, "D_ECHO_I")
    a.jmp("RB_ECHO_L")
    a.label("RB_ECHO_D")
    cmpvar_imm(a, "D_ECHO_NL", 0)
    a.jz_far("RB_ECHO_OK")
    a.call("PUTNL")
    a.label("RB_ECHO_OK")
    a.li("R1", 0)
    a.label("RB_OUT")
    a.pop("R30")
    a.ret()


def _sh_child(p):
    a = p.a
    a.raw()
    a.comment("CHILD_EXEC: forked stage D_STAGE_I; never returns.")
    a.comment("Wire pipes, close originals, apply redirection")
    a.comment("(overrides pipes, as in V6), then builtin or exec.")
    a.comment("Search: name with '/' as given, else /bin/name,")
    a.comment("/usr/bin/name, ./name.  argv[0] is the typed name.")
    a.label("CHILD_EXEC")
    a.li("R2", 2)                      # SIGINT back to default
    a.li("R3", 0)
    a.sys(48, "signal(2, default)")
    cmpvar_imm(a, "D_STAGE_I", 0)
    a.jz_far("CE_OUTPIPE")
    a.ldvar("R10", "D_STAGE_I")
    a.dec("R10")
    a.shl("R10", 1)                    # read end of previous pipe
    ldarr(a, "D_PIPEFDS", "R10", "R10")
    a.li("R11", 0)
    a.call("REDIR_FD")
    a.label("CE_OUTPIPE")
    a.ldvar("R10", "D_STAGE_I")
    a.inc("R10")
    a.ldvar("R11", "D_NSTAGE")
    a.cmpr("R10", "R11")
    a.jnc_far("CE_CLOSE")              # last stage: no out pipe
    a.ldvar("R10", "D_STAGE_I")
    a.shl("R10", 1)
    a.inc("R10")                       # write end of this pipe
    ldarr(a, "D_PIPEFDS", "R10", "R10")
    a.li("R11", 1)
    a.call("REDIR_FD")
    a.label("CE_CLOSE")
    a.call("CLOSE_PIPES")
    a.ldvar("R10", "D_STAGE_I")
    ldarr(a, "D_STAGE_START", "R10", "R11")
    a.stvar("R11", "D_CUR_START")
    a.ldvar("R10", "D_STAGE_I")
    ldarr(a, "D_STAGE_END", "R10", "R11")
    a.stvar("R11", "D_CUR_END")

    a.comment("Redirection scan.")
    a.ldvar("R10", "D_CUR_START")
    a.stvar("R10", "D_TOK_I")
    a.label("CE_REDIR_L")
    cmpvar_var(a, "D_TOK_I", "D_CUR_END")
    a.jnc_far("CE_ARGV")
    _tok_type(a, "D_TOK_I")
    a.cmpi("R11", T_WORD)
    a.jz_far("CE_REDIR_NEXT")
    a.stvar("R11", "D_REDIR_TYPE")
    a.ldvar("R10", "D_TOK_I")
    a.inc("R10")
    a.ldvar("R11", "D_CUR_END")
    a.cmpr("R10", "R11")
    a.jnc_far("CE_SYNTAX")             # operator with no target
    ldarr(a, "D_TOKTYPE", "R10", "R11")
    a.cmpi("R11", T_WORD)
    a.jnz_far("CE_SYNTAX")
    a.ldvar("R10", "D_TOK_I")
    a.inc("R10")
    ldarr(a, "D_TOKPTR", "R10", "R20")  # target path
    cmpvar_imm(a, "D_REDIR_TYPE", T_LT)
    a.jz_far("CE_REDIR_IN")
    cmpvar_imm(a, "D_REDIR_TYPE", T_GT)
    a.jz_far("CE_REDIR_OUT")
    a.comment(">> : open for write and seek to end, else creat.")
    a.mov("R20", "R2")
    a.li("R3", 1)
    a.sys(5, "open(file, 1)")
    check_err(a, "CE_REDIR_APP_CREAT")
    a.mov("R1", "R21")                 # fd
    a.mov("R21", "R2")
    a.li("R3", 0)
    a.li("R4", 2)                      # whence = end
    a.sys(19, "lseek(fd, 0, 2)")
    a.mov("R21", "R10")
    a.li("R11", 1)
    a.call("REDIR_FD")
    a.jmp("CE_REDIR_SKIP2")
    a.label("CE_REDIR_APP_CREAT")
    a.mov("R20", "R2")
    a.li("R3", 438)                    # 0666 octal
    a.sys(8, "creat(file, 0666)")
    check_err(a, "CE_CREAT_ERR")
    a.mov("R1", "R10")
    a.li("R11", 1)
    a.call("REDIR_FD")
    a.jmp("CE_REDIR_SKIP2")
    a.label("CE_REDIR_OUT")
    a.mov("R20", "R2")
    a.li("R3", 438)
    a.sys(8, "creat(file, 0666)")
    check_err(a, "CE_CREAT_ERR")
    a.mov("R1", "R10")
    a.li("R11", 1)
    a.call("REDIR_FD")
    a.jmp("CE_REDIR_SKIP2")
    a.label("CE_REDIR_IN")
    a.mov("R20", "R2")
    a.li("R3", 0)
    a.sys(5, "open(file, 0)")
    check_err(a, "CE_OPEN_ERR")
    a.mov("R1", "R10")
    a.li("R11", 0)
    a.call("REDIR_FD")
    a.label("CE_REDIR_SKIP2")
    incvar(a, "D_TOK_I")
    incvar(a, "D_TOK_I")
    a.jmp("CE_REDIR_L")
    a.label("CE_REDIR_NEXT")
    incvar(a, "D_TOK_I")
    a.jmp("CE_REDIR_L")
    a.label("CE_SYNTAX")
    eputs(a, "D_SYNTAX")
    exitc(a, 1)
    a.label("CE_OPEN_ERR")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTOPEN")
    exitc(a, 1)
    a.label("CE_CREAT_ERR")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTCREAT")
    exitc(a, 1)

    a.label("CE_ARGV")
    _build_argv(a, "D_EARGV", "D_EARGC", "CE_ARGV_BUILD")
    cmpvar_imm(a, "D_EARGC", 0)
    a.jz_far("CE_EXIT0")               # bare redirection: done
    a.li("R10", 0)
    ldarr(a, "D_EARGV", "R10", "R20")  # command name
    a.mov("R20", "R10")
    a.call("BUILTIN_CODE")
    a.tst("R11")
    a.jz_far("CE_EXTERNAL")
    a.mov("R11", "R10")
    a.call("RUN_BUILTIN")
    a.mov("R1", "R10")
    a.call("EXIT")
    a.label("CE_EXIT0")
    exitc(a, 0)

    a.label("CE_EXTERNAL")
    a.mov("R20", "R10")
    a.call("HAS_SLASH")
    a.tst("R11")
    a.jnz_far("CE_EXEC_DIRECT")
    for prefix in ("D_BIN", "D_USRBIN", "D_DOTSLASH"):
        a.li_bp("R10", "D_PATHBUF")
        a.li_bp("R11", prefix)
        a.call("STRCPY")
        a.li_bp("R10", "D_PATHBUF")
        a.mov("R20", "R11")
        a.call("STRCAT")
        a.li_bp("R2", "D_PATHBUF")
        a.li_bp("R3", "D_EARGV")
        a.sys(11, "exec(path, argv); returns only on failure")
    a.jmp("CE_NOTFOUND")
    a.label("CE_EXEC_DIRECT")
    a.mov("R20", "R2")
    a.li_bp("R3", "D_EARGV")
    a.sys(11, "exec(name, argv)")
    a.label("CE_NOTFOUND")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_NOTFOUND")
    exitc(a, 127)


# ------------------------------------------------------------------
# Utilities.  Common conventions: usage/errors to fd 2, exit 1 on
# any error (grep: 1 = no match, 2 = error), operands processed
# left to right, "-" means stdin where V6 allows it.
# ------------------------------------------------------------------

def stat_word(a, index, dst):
    """dst = D_STATBUF word `index` (SPEC stat layout)."""
    assert dst not in ("R26", "R27")
    a.li("R26", "D_STATBUF")
    if index:
        a.addi("R26", index)
    a.emit("LOAD R26,%s" % dst)


def parse_flags(a, spec, usage_label, tag):
    """Emit a leading-flag parser: spec maps flag char -> var
    label to set to 1.  Leaves D_I at the first operand; "--"
    ends flags, a lone "-" is an operand.  Needs ARG, LDB, EPUTS
    and a D_I var.  Unknown flag: usage to fd 2, exit 1."""
    setvar(a, "D_I", 1)
    a.label(tag + "_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far(tag + "_D")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R10")
    a.call("LDB")
    a.cmpi("R11", 45)                  # '-'
    a.jnz_far(tag + "_D")
    a.mov("R20", "R10")
    a.inc("R10")
    a.call("LDB")
    a.tst("R11")
    a.jz_far(tag + "_D")               # lone "-": operand
    a.cmpi("R11", 45)
    a.jnz_far(tag + "_CHARS")
    a.mov("R20", "R10")
    a.addi("R10", 2)
    a.call("LDB")
    a.tst("R11")
    a.jnz_far(tag + "_CHARS")          # "--x": '-' is a bad flag
    incvar(a, "D_I")                   # "--": skip it, done
    a.jmp(tag + "_D")
    a.label(tag + "_CHARS")
    a.mov("R20", "R21")
    a.inc("R21")
    a.label(tag + "_CHAR_L")
    a.mov("R21", "R10")
    a.call("LDB")
    a.tst("R11")
    a.jz_far(tag + "_NEXTARG")
    for ch in spec:
        a.cmpi("R11", ord(ch))
        a.jz_far(tag + "_SET_" + ch)
    a.jmp(tag + "_USAGE")
    for ch, var in spec.items():
        a.label(tag + "_SET_" + ch)
        setvar(a, var, 1)
        a.jmp(tag + "_CHAR_NEXT")
    a.label(tag + "_CHAR_NEXT")
    a.inc("R21")
    a.jmp(tag + "_CHAR_L")
    a.label(tag + "_NEXTARG")
    incvar(a, "D_I")
    a.jmp(tag + "_L")
    a.label(tag + "_USAGE")
    eputs(a, usage_label)
    exitc(a, 1)
    a.label(tag + "_D")


def prog_ls():
    p = Prog("ls", "list directory contents, one per line; "
             "-l long format, -a include dot entries")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: ls [-la] [file ...]\n")
    d.string("D_LS_PREFIX", "ls: ")
    d.string("D_CANNOTSTAT", ": cannot stat\n")
    d.string("D_CANNOTOPEN", ": cannot open\n")
    d.string("D_COLON_NL", ":\n")
    d.string("D_DOT", ".")
    d.string("D_DOTDOT", "..")
    d.string("D_PERMSTR", "rwxrwxrwx")
    d.string("D_SPACE", " ")
    for v in ("D_I", "D_LFLAG", "D_AFLAG", "D_STATUS",
              "D_NOPERANDS", "D_OPERAND", "D_NNAMES", "D_NAME_I",
              "D_SORT_I", "D_SORT_J", "D_SORT_LIM", "D_DIRFD",
              "D_READ_N", "D_ENT_OFF", "D_PERM_I", "D_PERM_MASK",
              "D_FIRST"):
        d.var(v, 0)
    p.reserve("D_STATBUF", 8, "stat buffer")
    p.reserve("D_DIRBUF", 256, "512-byte directory read buffer")
    p.reserve("D_NAMES", 128 * 8, "128 names x 16 bytes, sorted")
    p.reserve("D_NAMEBUF", 8, "16-byte entry name")
    p.reserve("D_TMPNAME", 8, "16-byte sort swap buffer")
    p.reserve("D_PATHBUF", 64, "128-byte path")
    p.need("ARG", "LDB", "STB", "PUTS", "EPUTS", "PUTNL", "PUTCH",
           "PRINT_DEC", "PRINT_DEC32", "STRCMP", "MEMCPY",
           "JOINPATH")

    a.comment("ls: names sorted (bubble sort, STRCMP ordering),")
    a.comment("one per line always.  Directory entries are the")
    a.comment("V6 16-byte form: u16 inode, 14-byte name.  More")
    a.comment("than 128 names: the excess prints as encountered.")
    for v in ("D_LFLAG", "D_AFLAG", "D_STATUS"):
        setvar(a, v, 0)
    parse_flags(a, {"l": "D_LFLAG", "a": "D_AFLAG"}, "D_USAGE",
                "LS_FLAGS")
    a.ldvar("R10", "D_ARGC")
    a.ldvar("R11", "D_I")
    subr(a, "R10", "R11", "R10")
    a.stvar("R10", "D_NOPERANDS")
    cmpvar_imm(a, "D_NOPERANDS", 0)
    a.jnz_far("LS_OPERANDS")
    a.li_bp("R10", "D_DOT")
    a.call("LS_OPERAND")
    a.jmp("LS_EXIT")
    a.label("LS_OPERANDS")
    setvar(a, "D_FIRST", 1)
    a.label("LS_OP_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("LS_EXIT")
    argvar_to(a, "D_I", "R20")
    cmpvar_imm(a, "D_NOPERANDS", 1)
    a.jz_far("LS_OP_GO")               # single operand: no header
    cmpvar_imm(a, "D_FIRST", 0)
    a.jz_far("LS_OP_HDR")
    setvar(a, "D_FIRST", 0)
    a.jmp("LS_OP_HDR2")
    a.label("LS_OP_HDR")
    a.call("PUTNL")
    a.label("LS_OP_HDR2")
    a.mov("R20", "R10")
    a.call("PUTS")
    puts(a, "D_COLON_NL")
    a.label("LS_OP_GO")
    a.mov("R20", "R10")
    a.call("LS_OPERAND")
    incvar(a, "D_I")
    a.jmp("LS_OP_L")
    a.label("LS_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")

    a.raw()
    a.comment("LS_OPERAND: R10 = path.  File: print it.  Dir:")
    a.comment("collect, sort, print entries.")
    a.label("LS_OPERAND")
    a.push("R30")
    a.stvar("R10", "D_OPERAND")
    a.mov("R10", "R2")
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(path, buf)")
    check_err(a, "LS_OP_STATERR")
    stat_word(a, 0, "R10")             # mode
    a.andi("R10", 16384)               # 040000 octal: directory
    a.tst("R10")
    a.jnz_far("LS_OP_DIR")
    a.ldvar("R10", "D_OPERAND")        # plain file
    a.ldvar("R11", "D_OPERAND")
    a.call("LS_PRINT_ENTRY")
    a.pop("R30")
    a.ret()
    a.label("LS_OP_STATERR")
    eputs(a, "D_LS_PREFIX")
    a.ldvar("R10", "D_OPERAND")
    a.call("EPUTS")
    eputs(a, "D_CANNOTSTAT")
    setvar(a, "D_STATUS", 1)
    a.pop("R30")
    a.ret()

    a.label("LS_OP_DIR")
    a.ldvar("R2", "D_OPERAND")
    a.li("R3", 0)
    a.sys(5, "open(dir, 0)")
    check_err(a, "LS_OP_OPENERR")
    a.stvar("R1", "D_DIRFD")
    setvar(a, "D_NNAMES", 0)
    a.label("LS_READ_L")
    a.ldvar("R2", "D_DIRFD")
    a.li_bp("R3", "D_DIRBUF")
    a.li("R4", 512)
    a.sys(3, "read(dir, buf, 512)")
    check_err(a, "LS_READ_ERR")
    a.tst("R1")
    a.jz_far("LS_READ_D")
    a.stvar("R1", "D_READ_N")
    setvar(a, "D_ENT_OFF", 0)
    a.label("LS_ENT_L")
    a.ldvar("R10", "D_ENT_OFF")
    a.addi("R10", 16)
    a.ldvar("R11", "D_READ_N")
    a.cmpr("R10", "R11")
    a.jc_far("LS_ENT_GO")              # off+16 < n
    a.jz_far("LS_ENT_GO")              # off+16 == n
    a.jmp("LS_READ_L")                 # short tail: read more
    a.label("LS_ENT_GO")
    a.ldvar("R10", "D_ENT_OFF")        # inode word (ldvar uses
    a.shr("R10", 1)                    # R26, so load it after)
    a.li("R26", "D_DIRBUF")
    a.emit("ADD R10,R26")
    a.emit("LOAD R26,R11")
    a.tst("R11")
    a.jz_far("LS_ENT_NEXT")            # free entry
    a.li_bp("R11", "D_DIRBUF")         # name = buf + off + 2
    a.ldvar("R10", "D_ENT_OFF")
    a.emit("ADD R10,R11")
    a.addi("R11", 2)
    a.li_bp("R10", "D_NAMEBUF")
    a.li("R12", 14)
    a.call("MEMCPY")
    a.li_bp("R10", "D_NAMEBUF")
    a.addi("R10", 14)
    a.li("R11", 0)
    a.call("STB")
    cmpvar_imm(a, "D_AFLAG", 0)
    a.jnz_far("LS_ENT_KEEP")
    a.li_bp("R10", "D_NAMEBUF")
    a.li_bp("R11", "D_DOT")
    a.call("STRCMP")
    a.tst("R12")
    a.jz_far("LS_ENT_NEXT")
    a.li_bp("R10", "D_NAMEBUF")
    a.li_bp("R11", "D_DOTDOT")
    a.call("STRCMP")
    a.tst("R12")
    a.jz_far("LS_ENT_NEXT")
    a.label("LS_ENT_KEEP")
    cmpvar_imm(a, "D_NNAMES", 128)
    a.jnc_far("LS_ENT_OVERFLOW")
    a.li_bp("R10", "D_NAMES")          # slot = names + n*16
    a.ldvar("R11", "D_NNAMES")
    a.shl("R11", 4)
    a.emit("ADD R11,R10")
    a.li_bp("R11", "D_NAMEBUF")
    a.li("R12", 16)
    a.call("MEMCPY")
    incvar(a, "D_NNAMES")
    a.jmp("LS_ENT_NEXT")
    a.label("LS_ENT_OVERFLOW")
    a.li_bp("R10", "D_NAMEBUF")
    a.call("LS_PRINT_IN_DIR")
    a.label("LS_ENT_NEXT")
    a.ldvar("R10", "D_ENT_OFF")
    a.addi("R10", 16)
    a.stvar("R10", "D_ENT_OFF")
    a.jmp("LS_ENT_L")
    a.label("LS_READ_ERR")
    setvar(a, "D_STATUS", 1)
    a.label("LS_READ_D")
    a.ldvar("R2", "D_DIRFD")
    a.sys(6, "close(dir)")

    a.comment("Bubble sort D_NAMES[0..D_NNAMES).")
    setvar(a, "D_SORT_I", 0)
    a.label("LS_SORT_OUT")
    cmpvar_imm(a, "D_NNAMES", 2)
    a.jc_far("LS_PRINT_ALL")           # fewer than 2 names
    a.ldvar("R10", "D_NNAMES")
    a.dec("R10")
    a.ldvar("R11", "D_SORT_I")
    subr(a, "R10", "R11", "R10")
    a.stvar("R10", "D_SORT_LIM")       # nnames-1-i
    cmpvar_imm(a, "D_SORT_LIM", 0)
    a.jz_far("LS_PRINT_ALL")
    setvar(a, "D_SORT_J", 0)
    a.label("LS_SORT_IN")
    cmpvar_var(a, "D_SORT_J", "D_SORT_LIM")
    a.jnc_far("LS_SORT_NEXT")
    a.li_bp("R20", "D_NAMES")          # name[j]
    a.ldvar("R10", "D_SORT_J")
    a.shl("R10", 4)
    a.emit("ADD R10,R20")
    a.mov("R20", "R21")                # name[j+1]
    a.addi("R21", 16)
    a.mov("R20", "R10")
    a.mov("R21", "R11")
    a.call("STRCMP")
    a.cmpi("R12", 1)
    a.jnz_far("LS_SORT_NOSWAP")        # not greater: in order
    a.li_bp("R10", "D_TMPNAME")        # swap via temp
    a.mov("R20", "R11")
    a.li("R12", 16)
    a.call("MEMCPY")
    a.mov("R20", "R10")
    a.mov("R21", "R11")
    a.li("R12", 16)
    a.call("MEMCPY")
    a.mov("R21", "R10")
    a.li_bp("R11", "D_TMPNAME")
    a.li("R12", 16)
    a.call("MEMCPY")
    a.label("LS_SORT_NOSWAP")
    incvar(a, "D_SORT_J")
    a.jmp("LS_SORT_IN")
    a.label("LS_SORT_NEXT")
    incvar(a, "D_SORT_I")
    a.jmp("LS_SORT_OUT")

    a.label("LS_PRINT_ALL")
    setvar(a, "D_NAME_I", 0)
    a.label("LS_PRINT_L")
    cmpvar_var(a, "D_NAME_I", "D_NNAMES")
    a.jnc_far("LS_OP_RET")
    a.li_bp("R10", "D_NAMES")
    a.ldvar("R11", "D_NAME_I")
    a.shl("R11", 4)
    a.emit("ADD R11,R10")
    a.call("LS_PRINT_IN_DIR")
    incvar(a, "D_NAME_I")
    a.jmp("LS_PRINT_L")
    a.label("LS_OP_RET")
    a.pop("R30")
    a.ret()
    a.label("LS_OP_OPENERR")
    eputs(a, "D_LS_PREFIX")
    a.ldvar("R10", "D_OPERAND")
    a.call("EPUTS")
    eputs(a, "D_CANNOTOPEN")
    setvar(a, "D_STATUS", 1)
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("LS_PRINT_IN_DIR: R10 = entry name; stat path is")
    a.comment("operand/name in long format.")
    a.label("LS_PRINT_IN_DIR")
    a.push("R30")
    a.push("R20")
    a.mov("R10", "R20")
    cmpvar_imm(a, "D_LFLAG", 0)
    a.jz_far("LS_PID_PLAIN")
    a.li_bp("R10", "D_PATHBUF")
    a.ldvar("R11", "D_OPERAND")
    a.mov("R20", "R12")
    a.call("JOINPATH")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_PATHBUF")
    a.call("LS_PRINT_ENTRY")
    a.jmp("LS_PID_OUT")
    a.label("LS_PID_PLAIN")
    a.mov("R20", "R10")
    a.mov("R20", "R11")
    a.call("LS_PRINT_ENTRY")
    a.label("LS_PID_OUT")
    a.pop("R20")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("LS_PRINT_ENTRY: R10 = display name, R11 = path to")
    a.comment("stat for -l: mode nlink uid size name.")
    a.label("LS_PRINT_ENTRY")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.mov("R10", "R20")
    a.mov("R11", "R21")
    cmpvar_imm(a, "D_LFLAG", 0)
    a.jz_far("LS_PE_PLAIN")
    a.mov("R21", "R2")
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(path, buf)")
    check_err(a, "LS_PE_STATERR")
    stat_word(a, 0, "R10")             # mode
    a.mov("R10", "R22")                # save mode across calls
    a.jmp("LS_PE_MODE")
    a.label("LS_PE_STATERR")
    eputs(a, "D_LS_PREFIX")
    a.mov("R21", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTSTAT")
    setvar(a, "D_STATUS", 1)
    a.jmp("LS_PE_PLAIN")
    a.label("LS_PE_MODE")
    a.comment("R22 = mode.  Type char from mode & 060000 octal.")
    a.mov("R22", "R10")
    a.andi("R10", 24576)
    a.cmpi("R10", 16384)
    a.jz_far("LS_PE_DIR")
    a.cmpi("R10", 8192)
    a.jz_far("LS_PE_CHR")
    a.cmpi("R10", 24576)
    a.jz_far("LS_PE_BLK")
    a.li("R10", 45)                    # '-'
    a.jmp("LS_PE_TYPE")
    a.label("LS_PE_DIR")
    a.li("R10", 100)                   # 'd'
    a.jmp("LS_PE_TYPE")
    a.label("LS_PE_CHR")
    a.li("R10", 99)                    # 'c'
    a.jmp("LS_PE_TYPE")
    a.label("LS_PE_BLK")
    a.li("R10", 98)                    # 'b'
    a.label("LS_PE_TYPE")
    a.call("PUTCH")
    setvar(a, "D_PERM_I", 0)
    setvar(a, "D_PERM_MASK", 256)      # 0400 octal, owner read
    a.label("LS_PE_PERM_L")
    cmpvar_imm(a, "D_PERM_I", 9)
    a.jnc_far("LS_PE_FIELDS")
    a.mov("R22", "R10")
    a.ldvar("R11", "D_PERM_MASK")
    a.emit("AND R11,R10")
    a.tst("R10")
    a.jz_far("LS_PE_PERM_DASH")
    a.li_bp("R10", "D_PERMSTR")
    a.ldvar("R11", "D_PERM_I")
    a.emit("ADD R11,R10")
    a.call("LDB")                      # R11 = r/w/x char
    a.mov("R11", "R10")
    a.call("PUTCH")
    a.jmp("LS_PE_PERM_NEXT")
    a.label("LS_PE_PERM_DASH")
    a.li("R10", 45)
    a.call("PUTCH")
    a.label("LS_PE_PERM_NEXT")
    a.ldvar("R10", "D_PERM_MASK")
    a.shr("R10", 1)
    a.stvar("R10", "D_PERM_MASK")
    incvar(a, "D_PERM_I")
    a.jmp("LS_PE_PERM_L")
    a.label("LS_PE_FIELDS")
    puts(a, "D_SPACE")
    stat_word(a, 1, "R10")             # nlink
    a.call("PRINT_DEC")
    puts(a, "D_SPACE")
    stat_word(a, 2, "R10")             # uid | gid<<8
    a.andi("R10", 255)
    a.call("PRINT_DEC")
    puts(a, "D_SPACE")
    stat_word(a, 3, "R10")             # size low
    stat_word(a, 4, "R11")             # size high
    a.call("PRINT_DEC32")
    puts(a, "D_SPACE")
    a.label("LS_PE_PLAIN")
    a.mov("R20", "R10")
    a.call("PUTS")
    a.call("PUTNL")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()
    return p


def prog_cat():
    p = Prog("cat", "concatenate files (or stdin) to stdout")
    a, d = p.a, p.d
    d.string("D_CAT_PREFIX", "cat: ")
    d.string("D_CANNOTOPEN", ": cannot open\n")
    d.string("D_READERR", ": read error\n")
    d.string("D_DASH", "-")
    d.string("D_STDIN", "stdin")
    for v in ("D_I", "D_STATUS", "D_FD"):
        d.var(v, 0)
    p.need("ARG", "EPUTS", "COPYFD", "STRCMP")
    setvar(a, "D_STATUS", 0)
    cmpvar_imm(a, "D_ARGC", 2)
    a.jnc_far("CAT_ARGS")
    a.li("R10", 0)                     # no args: stdin
    a.li("R11", 1)
    a.call("COPYFD")
    a.tst("R12")
    a.jz_far("CAT_EXIT")
    eputs(a, "D_CAT_PREFIX")
    eputs(a, "D_STDIN")
    eputs(a, "D_READERR")
    setvar(a, "D_STATUS", 1)
    a.jmp("CAT_EXIT")
    a.label("CAT_ARGS")
    setvar(a, "D_I", 1)
    a.label("CAT_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("CAT_EXIT")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_DASH")
    a.call("STRCMP")
    a.tst("R12")
    a.jnz_far("CAT_FILE")
    setvar(a, "D_FD", 0)               # "-": stdin
    a.jmp("CAT_COPY")
    a.label("CAT_FILE")
    a.mov("R20", "R2")
    a.li("R3", 0)
    a.sys(5, "open(file, 0)")
    check_err(a, "CAT_OPENERR")
    a.stvar("R1", "D_FD")
    a.label("CAT_COPY")
    a.ldvar("R10", "D_FD")
    a.li("R11", 1)
    a.call("COPYFD")
    a.tst("R12")
    a.jz_far("CAT_CLOSE")
    eputs(a, "D_CAT_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_READERR")
    setvar(a, "D_STATUS", 1)
    a.label("CAT_CLOSE")
    cmpvar_imm(a, "D_FD", 0)
    a.jz_far("CAT_NEXT")
    a.ldvar("R2", "D_FD")
    a.sys(6, "close(file)")
    a.label("CAT_NEXT")
    incvar(a, "D_I")
    a.jmp("CAT_L")
    a.label("CAT_OPENERR")
    eputs(a, "D_CAT_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTOPEN")
    setvar(a, "D_STATUS", 1)
    incvar(a, "D_I")
    a.jmp("CAT_L")
    a.label("CAT_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")
    return p


def prog_echo():
    p = Prog("echo", "print arguments separated by spaces; "
             "-n suppresses the newline")
    a, d = p.a, p.d
    d.string("D_SPACE", " ")
    d.string("D_MINUS_N", "-n")
    for v in ("D_I", "D_FIRST", "D_NL"):
        d.var(v, 0)
    p.need("ARG", "PUTS", "PUTNL", "STRCMP")
    setvar(a, "D_I", 1)
    setvar(a, "D_FIRST", 1)
    setvar(a, "D_NL", 1)
    cmpvar_imm(a, "D_ARGC", 2)
    a.jc_far("ECHO_L")
    arg_to(a, 1, "R20")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_MINUS_N")
    a.call("STRCMP")
    a.tst("R12")
    a.jnz_far("ECHO_L")
    setvar(a, "D_NL", 0)
    setvar(a, "D_I", 2)
    setvar(a, "D_FIRST", 2)
    a.label("ECHO_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("ECHO_D")
    cmpvar_var(a, "D_I", "D_FIRST")
    a.jz_far("ECHO_WORD")
    puts(a, "D_SPACE")
    a.label("ECHO_WORD")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R10")
    a.call("PUTS")
    incvar(a, "D_I")
    a.jmp("ECHO_L")
    a.label("ECHO_D")
    cmpvar_imm(a, "D_NL", 0)
    a.jz_far("ECHO_OK")
    a.call("PUTNL")
    a.label("ECHO_OK")
    exitc(a, 0)
    return p


def prog_pwd():
    p = Prog("pwd", "print working directory")
    a, d = p.a, p.d
    d.string("D_PWD_ERR", "pwd: cannot getcwd\n")
    p.reserve("D_CWDBUF", 128, "256-byte getcwd buffer")
    p.need("PUTS", "EPUTS", "PUTNL")
    a.li_bp("R2", "D_CWDBUF")
    a.li("R3", 256)
    a.sys(49, "getcwd(buf, 256)")
    check_err(a, "PWD_ERR")
    a.li_bp("R10", "D_CWDBUF")
    a.call("PUTS")
    a.call("PUTNL")
    exitc(a, 0)
    a.label("PWD_ERR")
    eputs(a, "D_PWD_ERR")
    exitc(a, 1)
    return p


def prog_mkdir():
    p = Prog("mkdir", "create directories via mknod + . and .. "
             "links, as V6 mkdir did")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: mkdir dir ...\n")
    d.string("D_MKDIR_PREFIX", "mkdir: ")
    d.string("D_CANNOT", ": cannot create\n")
    d.string("D_DOT", ".")
    d.string("D_DOTDOT", "..")
    for v in ("D_I", "D_STATUS"):
        d.var(v, 0)
    p.reserve("D_PATHBUF", 64, "128-byte path")
    p.reserve("D_PARENTBUF", 64, "128-byte parent path")
    p.need("ARG", "EPUTS", "JOINPATH", "STRCPY", "LDB", "STB")
    a.comment("No mkdir syscall in SPEC: mknod with the directory")
    a.comment("mode bit (040777 octal = 16895), then link . and")
    a.comment(".. as V6 mkdir did.  If the kernel already made")
    a.comment("the dot entries in mknod, the links fail with")
    a.comment("EEXIST and are ignored.")
    cmpvar_imm(a, "D_ARGC", 2)
    a.jnc_far("MKDIR_GO")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    a.label("MKDIR_GO")
    setvar(a, "D_STATUS", 0)
    setvar(a, "D_I", 1)
    a.label("MKDIR_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("MKDIR_EXIT")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R2")
    a.li("R3", 16895)                  # 040777 octal
    a.li("R4", 0)
    a.sys(14, "mknod(dir, 040777, 0)")
    check_err(a, "MKDIR_ERR")
    a.li_bp("R10", "D_PATHBUF")        # link(dir/., dir)
    a.mov("R20", "R11")
    a.li_bp("R12", "D_DOT")
    a.call("JOINPATH")
    a.li_bp("R2", "D_PATHBUF")
    a.mov("R20", "R3")
    a.sys(9, "link(dir/., dir); error ignored")
    a.li_bp("R10", "D_PATHBUF")        # link(dir/.., parent)
    a.mov("R20", "R11")
    a.li_bp("R12", "D_DOTDOT")
    a.call("JOINPATH")
    a.mov("R20", "R10")
    a.call("MK_PARENT")                # D_PARENTBUF = parent
    a.li_bp("R2", "D_PATHBUF")
    a.li_bp("R3", "D_PARENTBUF")
    a.sys(9, "link(dir/.., parent); error ignored")
    a.jmp("MKDIR_NEXT")
    a.label("MKDIR_ERR")
    eputs(a, "D_MKDIR_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    setvar(a, "D_STATUS", 1)
    a.label("MKDIR_NEXT")
    incvar(a, "D_I")
    a.jmp("MKDIR_L")
    a.label("MKDIR_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")

    a.raw()
    a.comment("MK_PARENT: R10 = path -> D_PARENTBUF = parent dir")
    a.comment("(\".\" if no slash, \"/\" if slash is first).")
    a.label("MK_PARENT")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.mov("R10", "R21")                # src path
    a.li_bp("R10", "D_PARENTBUF")
    a.mov("R21", "R11")
    a.call("STRCPY")
    a.li_bp("R20", "D_PARENTBUF")      # cursor
    a.li("R21", 0)                     # last slash ptr
    a.label("MK_PARENT_L")
    a.mov("R20", "R10")
    a.call("LDB")
    a.tst("R11")
    a.jz_far("MK_PARENT_D")
    a.cmpi("R11", 47)
    a.jnz_far("MK_PARENT_NEXT")
    a.mov("R20", "R21")
    a.label("MK_PARENT_NEXT")
    a.inc("R20")
    a.jmp("MK_PARENT_L")
    a.label("MK_PARENT_D")
    a.tst("R21")
    a.jz_far("MK_PARENT_DOT")
    a.li_bp("R10", "D_PARENTBUF")
    a.cmpr("R21", "R10")
    a.jz_far("MK_PARENT_ROOT")
    a.mov("R21", "R10")                # truncate at last slash
    a.li("R11", 0)
    a.call("STB")
    a.jmp("MK_PARENT_OUT")
    a.label("MK_PARENT_ROOT")
    a.li_bp("R10", "D_PARENTBUF")
    a.inc("R10")
    a.li("R11", 0)
    a.call("STB")                      # parent = "/"
    a.jmp("MK_PARENT_OUT")
    a.label("MK_PARENT_DOT")
    a.li_bp("R10", "D_PARENTBUF")
    a.li_bp("R11", "D_DOT")
    a.call("STRCPY")
    a.label("MK_PARENT_OUT")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()
    return p


def prog_rm():
    p = Prog("rm", "remove files; -r recursive, -f ignore errors")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: rm [-fr] file ...\n")
    d.string("D_RM_PREFIX", "rm: ")
    d.string("D_ISDIR", ": is a directory\n")
    d.string("D_CANNOT", ": cannot remove\n")
    d.string("D_CANNOTSTAT", ": cannot stat\n")
    d.string("D_REFUSE", ": refusing to remove\n")
    d.string("D_DOT", ".")
    d.string("D_DOTDOT", "..")
    d.string("D_SLASH", "/")
    for v in ("D_I", "D_STATUS", "D_FFLAG", "D_RFLAG", "D_DEPTH"):
        d.var(v, 0)
    p.reserve("D_STATBUF", 8, "stat buffer")
    p.reserve("D_RMFDS", 16, "open dir fd per recursion level")
    p.reserve("D_RMPATHS", 16 * 64,
              "128-byte path per recursion level (depth 16)")
    p.reserve("D_ENTBUF", 8, "16-byte directory entry")
    p.reserve("D_NAMEBUF", 8, "16-byte entry name")
    p.need("ARG", "LDB", "STB", "EPUTS", "STRCMP", "STRCPY",
           "MEMCPY", "JOINPATH")
    for v in ("D_FFLAG", "D_RFLAG", "D_STATUS"):
        setvar(a, v, 0)
    parse_flags(a, {"f": "D_FFLAG", "r": "D_RFLAG"}, "D_USAGE",
                "RM_FLAGS")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jc_far("RM_GO")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    a.label("RM_GO")
    a.label("RM_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("RM_EXIT")
    argvar_to(a, "D_I", "R20")
    cmpvar_imm(a, "D_RFLAG", 0)
    a.jnz_far("RM_REC")
    a.mov("R20", "R2")                 # plain rm: refuse dirs
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(file, buf)")
    check_err(a, "RM_STATERR")
    stat_word(a, 0, "R10")
    a.andi("R10", 16384)
    a.tst("R10")
    a.jnz_far("RM_ISDIR")
    a.mov("R20", "R2")
    a.sys(10, "unlink(file)")
    check_err(a, "RM_ERR")
    a.jmp("RM_NEXT")
    a.label("RM_REC")
    setvar(a, "D_DEPTH", 0)
    a.mov("R20", "R10")
    a.call("RMREC")
    a.tst("R12")
    a.jz_far("RM_NEXT")
    setvar(a, "D_STATUS", 1)
    a.jmp("RM_NEXT")
    a.label("RM_STATERR")
    cmpvar_imm(a, "D_FFLAG", 0)
    a.jnz_far("RM_NEXT")
    eputs(a, "D_RM_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTSTAT")
    setvar(a, "D_STATUS", 1)
    a.jmp("RM_NEXT")
    a.label("RM_ISDIR")
    eputs(a, "D_RM_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_ISDIR")
    setvar(a, "D_STATUS", 1)
    a.jmp("RM_NEXT")
    a.label("RM_ERR")
    cmpvar_imm(a, "D_FFLAG", 0)
    a.jnz_far("RM_NEXT")
    eputs(a, "D_RM_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    setvar(a, "D_STATUS", 1)
    a.label("RM_NEXT")
    incvar(a, "D_I")
    a.jmp("RM_L")
    a.label("RM_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")

    a.raw()
    a.comment("RMREC: R10 = path -> R12 = 0 ok, 1 error.  Recursive")
    a.comment("remove: files unlinked, directories emptied then")
    a.comment("unlinked (dot entries unlinked first, V6 style;")
    a.comment("errors there ignored in case the kernel forbids")
    a.comment("it and removes an empty dir itself).  Per-level")
    a.comment("path buffer and fd, depth capped at 16, paths at")
    a.comment("127 bytes.  Refuses /, . and ..")
    a.label("RMREC")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.push("R22")
    a.push("R23")
    a.mov("R10", "R23")                # input path
    a.li("R21", 0)                     # accumulated error
    for label in ("D_SLASH", "D_DOT", "D_DOTDOT"):
        a.mov("R23", "R10")
        a.li_bp("R11", label)
        a.call("STRCMP")
        a.tst("R12")
        a.jz_far("RMREC_REFUSE")
    cmpvar_imm(a, "D_DEPTH", 16)
    a.jnc_far("RMREC_DEEP")
    a.li_bp("R20", "D_RMPATHS")        # this level's path buffer
    a.ldvar("R10", "D_DEPTH")
    a.shl("R10", 7)                    # 128 bytes per level
    a.emit("ADD R10,R20")
    a.mov("R20", "R10")
    a.mov("R23", "R11")
    a.call("STRCPY")
    a.mov("R20", "R2")
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(path, buf)")
    check_err(a, "RMREC_STATERR")
    stat_word(a, 0, "R22")             # mode
    a.mov("R22", "R10")
    a.andi("R10", 16384)
    a.tst("R10")
    a.jz_far("RMREC_UNLINK")
    a.mov("R20", "R2")                 # directory: open it
    a.li("R3", 0)
    a.sys(5, "open(dir, 0)")
    check_err(a, "RMREC_OPENERR")
    a.ldvar("R10", "D_DEPTH")
    starr(a, "D_RMFDS", "R10", "R1")
    incvar(a, "D_DEPTH")
    a.label("RMREC_LOOP")
    a.ldvar("R10", "D_DEPTH")          # fd of this level
    a.dec("R10")
    ldarr(a, "D_RMFDS", "R10", "R2")
    a.li_bp("R3", "D_ENTBUF")
    a.li("R4", 16)
    a.sys(3, "read(dir, entry, 16)")
    check_err(a, "RMREC_READERR")
    a.tst("R1")
    a.jz_far("RMREC_DIR_DONE")
    a.cmpi("R1", 16)
    a.jc_far("RMREC_DIR_DONE")         # short read: done
    a.li("R26", "D_ENTBUF")
    a.emit("LOAD R26,R11")             # inode
    a.tst("R11")
    a.jz_far("RMREC_LOOP")             # free entry
    a.li_bp("R10", "D_NAMEBUF")
    a.li_bp("R11", "D_ENTBUF")
    a.addi("R11", 2)
    a.li("R12", 14)
    a.call("MEMCPY")
    a.li_bp("R10", "D_NAMEBUF")
    a.addi("R10", 14)
    a.li("R11", 0)
    a.call("STB")
    for label in ("D_DOT", "D_DOTDOT"):
        a.li_bp("R10", "D_NAMEBUF")
        a.li_bp("R11", label)
        a.call("STRCMP")
        a.tst("R12")
        a.jz_far("RMREC_LOOP")
    a.li_bp("R10", "D_RMPATHS")        # child path, next level
    a.ldvar("R11", "D_DEPTH")
    a.shl("R11", 7)
    a.emit("ADD R11,R10")
    a.mov("R20", "R11")
    a.li_bp("R12", "D_NAMEBUF")
    a.call("JOINPATH")
    a.li_bp("R10", "D_RMPATHS")
    a.ldvar("R11", "D_DEPTH")
    a.shl("R11", 7)
    a.emit("ADD R11,R10")
    a.call("RMREC")
    a.tst("R12")
    a.jz_far("RMREC_LOOP")
    a.li("R21", 1)
    a.jmp("RMREC_LOOP")
    a.label("RMREC_READERR")
    a.li("R21", 1)
    a.label("RMREC_DIR_DONE")
    decvar(a, "D_DEPTH")
    a.ldvar("R10", "D_DEPTH")
    ldarr(a, "D_RMFDS", "R10", "R2")
    a.sys(6, "close(dir)")
    for label in ("D_DOT", "D_DOTDOT"):
        a.li_bp("R10", "D_RMPATHS")    # scratch: next level buffer
        a.ldvar("R11", "D_DEPTH")
        a.inc("R11")
        a.shl("R11", 7)
        a.emit("ADD R11,R10")
        a.mov("R20", "R11")
        a.li_bp("R12", label)
        a.call("JOINPATH")
        a.li_bp("R2", "D_RMPATHS")
        a.ldvar("R10", "D_DEPTH")
        a.inc("R10")
        a.shl("R10", 7)
        a.emit("ADD R10,R2")
        a.sys(10, "unlink(dir/. or dir/..); error ignored")
    a.mov("R20", "R2")
    a.sys(10, "unlink(dir)")
    check_err(a, "RMREC_DIRERR")
    a.mov("R21", "R12")
    a.jmp("RMREC_OUT")
    a.label("RMREC_DIRERR")
    cmpvar_imm(a, "D_FFLAG", 0)
    a.jnz_far("RMREC_DIRERR_F")
    eputs(a, "D_RM_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    a.li("R21", 1)
    a.label("RMREC_DIRERR_F")
    a.mov("R21", "R12")
    a.jmp("RMREC_OUT")
    a.label("RMREC_UNLINK")
    a.mov("R20", "R2")
    a.sys(10, "unlink(file)")
    check_err(a, "RMREC_UNLINKERR")
    a.li("R12", 0)
    a.jmp("RMREC_OUT")
    a.label("RMREC_UNLINKERR")
    cmpvar_imm(a, "D_FFLAG", 0)
    a.jnz_far("RMREC_F_OK")
    eputs(a, "D_RM_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    a.li("R12", 1)
    a.jmp("RMREC_OUT")
    a.label("RMREC_STATERR")
    cmpvar_imm(a, "D_FFLAG", 0)
    a.jnz_far("RMREC_F_OK")
    eputs(a, "D_RM_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTSTAT")
    a.li("R12", 1)
    a.jmp("RMREC_OUT")
    a.label("RMREC_OPENERR")
    eputs(a, "D_RM_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    a.li("R12", 1)
    a.jmp("RMREC_OUT")
    a.label("RMREC_REFUSE")
    eputs(a, "D_RM_PREFIX")
    a.mov("R23", "R10")
    a.call("EPUTS")
    eputs(a, "D_REFUSE")
    a.li("R12", 1)
    a.jmp("RMREC_OUT")
    a.label("RMREC_DEEP")
    eputs(a, "D_RM_PREFIX")
    a.mov("R23", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    a.li("R12", 1)
    a.jmp("RMREC_OUT")
    a.label("RMREC_F_OK")
    a.li("R12", 0)
    a.label("RMREC_OUT")
    a.pop("R23")
    a.pop("R22")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()
    return p


def _resolve_dst_sub(p):
    """Emit RESOLVE_DST: R10 = src, R11 = dst -> D_DSTBUF holds
    dst, or dst/basename(src) if dst is a directory.  Needs
    D_DSTBUF (128 bytes), D_STATBUF, STRCPY, JOINPATH, BASENAME."""
    a = p.a
    a.raw()
    a.comment("RESOLVE_DST: R10 = src, R11 = dst -> D_DSTBUF =")
    a.comment("dst, or dst/basename(src) if dst is a directory.")
    a.label("RESOLVE_DST")
    a.push("R30")
    a.push("R20")
    a.push("R21")
    a.mov("R10", "R20")
    a.mov("R11", "R21")
    a.mov("R21", "R2")
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(dst, buf)")
    check_err(a, "RESOLVE_DST_COPY")   # dst does not exist
    stat_word(a, 0, "R10")
    a.andi("R10", 16384)
    a.tst("R10")
    a.jz_far("RESOLVE_DST_COPY")
    a.mov("R20", "R10")
    a.call("BASENAME")                 # R11 = basename(src)
    a.mov("R11", "R12")
    a.li_bp("R10", "D_DSTBUF")
    a.mov("R21", "R11")
    a.call("JOINPATH")
    a.jmp("RESOLVE_DST_OUT")
    a.label("RESOLVE_DST_COPY")
    a.li_bp("R10", "D_DSTBUF")
    a.mov("R21", "R11")
    a.call("STRCPY")
    a.label("RESOLVE_DST_OUT")
    a.pop("R21")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def _copy_file_sub(p, prefix_label):
    """Emit COPY_FILE: R10 = src, R11 = dst -> R12 = 0 ok, 1
    error (message printed with the given prefix).  Refuses to
    copy a file onto itself (same inode), preserves permission
    bits.  Needs D_STATBUF and the D_CANNOTOPEN / D_CANNOTCREAT /
    D_WRITEERR / D_SAMEFILE strings."""
    a = p.a
    for v in ("D_CP_SRC", "D_CP_DST", "D_CP_SFD", "D_CP_DFD",
              "D_SRC_MODE", "D_SRC_INO"):
        p.d.var(v, 0)
    a.raw()
    a.comment("COPY_FILE: R10 = src, R11 = dst -> R12 = 0 ok,")
    a.comment("1 error.  Same-inode check before creat truncates")
    a.comment("the destination; mode preserved via chmod.")
    a.label("COPY_FILE")
    a.push("R30")
    a.push("R20")
    a.stvar("R10", "D_CP_SRC")
    a.stvar("R11", "D_CP_DST")
    a.mov("R10", "R2")
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(src, buf)")
    check_err(a, "COPY_FILE_OPEN")     # let open report it
    stat_word(a, 0, "R10")
    a.andi("R10", 511)                 # 0777 octal
    a.stvar("R10", "D_SRC_MODE")
    a.label("COPY_FILE_OPEN")
    a.ldvar("R2", "D_CP_SRC")
    a.li("R3", 0)
    a.sys(5, "open(src, 0)")
    check_err(a, "COPY_FILE_OPENERR")
    a.stvar("R1", "D_CP_SFD")
    a.mov("R1", "R2")
    a.li_bp("R3", "D_STATBUF")
    a.sys(28, "fstat(src fd, buf)")
    check_err(a, "COPY_FILE_CREAT")
    stat_word(a, 5, "R10")             # inode
    a.stvar("R10", "D_SRC_INO")
    a.ldvar("R2", "D_CP_DST")
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(dst, buf)")
    check_err(a, "COPY_FILE_CREAT")    # dst new: fine
    stat_word(a, 5, "R10")
    a.ldvar("R11", "D_SRC_INO")
    a.cmpr("R10", "R11")
    a.jz_far("COPY_FILE_SAME")
    a.label("COPY_FILE_CREAT")
    a.ldvar("R2", "D_CP_DST")
    a.li("R3", 438)                    # 0666 octal
    a.sys(8, "creat(dst, 0666)")
    check_err(a, "COPY_FILE_CREATERR")
    a.stvar("R1", "D_CP_DFD")
    a.ldvar("R10", "D_CP_SFD")
    a.ldvar("R11", "D_CP_DFD")
    a.call("COPYFD")
    a.mov("R12", "R20")                # copy result
    a.ldvar("R2", "D_CP_SFD")
    a.sys(6, "close(src)")
    a.ldvar("R2", "D_CP_DFD")
    a.sys(6, "close(dst)")
    a.tst("R20")
    a.jnz_far("COPY_FILE_WRITEERR")
    a.ldvar("R2", "D_CP_DST")
    a.ldvar("R3", "D_SRC_MODE")
    a.sys(15, "chmod(dst, src mode); error ignored")
    a.li("R12", 0)
    a.jmp("COPY_FILE_OUT")
    a.label("COPY_FILE_OPENERR")
    eputs(a, prefix_label)
    a.ldvar("R10", "D_CP_SRC")
    a.call("EPUTS")
    eputs(a, "D_CANNOTOPEN")
    a.li("R12", 1)
    a.jmp("COPY_FILE_OUT")
    a.label("COPY_FILE_SAME")
    eputs(a, prefix_label)
    a.ldvar("R10", "D_CP_DST")
    a.call("EPUTS")
    eputs(a, "D_SAMEFILE")
    a.ldvar("R2", "D_CP_SFD")
    a.sys(6, "close(src)")
    a.li("R12", 1)
    a.jmp("COPY_FILE_OUT")
    a.label("COPY_FILE_CREATERR")
    eputs(a, prefix_label)
    a.ldvar("R10", "D_CP_DST")
    a.call("EPUTS")
    eputs(a, "D_CANNOTCREAT")
    a.ldvar("R2", "D_CP_SFD")
    a.sys(6, "close(src)")
    a.li("R12", 1)
    a.jmp("COPY_FILE_OUT")
    a.label("COPY_FILE_WRITEERR")
    eputs(a, prefix_label)
    a.ldvar("R10", "D_CP_DST")
    a.call("EPUTS")
    eputs(a, "D_WRITEERR")
    a.li("R12", 1)
    a.label("COPY_FILE_OUT")
    a.pop("R20")
    a.pop("R30")
    a.ret()


def prog_cp():
    p = Prog("cp", "copy a file; destination may be a directory")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: cp file1 file2\n")
    d.string("D_CP_PREFIX", "cp: ")
    d.string("D_CANNOTOPEN", ": cannot open\n")
    d.string("D_CANNOTCREAT", ": cannot create\n")
    d.string("D_WRITEERR", ": write error\n")
    d.string("D_SAMEFILE", ": same file\n")
    p.reserve("D_STATBUF", 8, "stat buffer")
    p.reserve("D_DSTBUF", 64, "128-byte resolved destination")
    p.need("ARG", "EPUTS", "COPYFD", "STRCPY", "JOINPATH",
           "BASENAME")
    cmpvar_imm(a, "D_ARGC", 3)
    a.jz_far("CP_GO")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    a.label("CP_GO")
    arg_to(a, 1, "R20")
    arg_to(a, 2, "R21")
    a.mov("R20", "R10")
    a.mov("R21", "R11")
    a.call("RESOLVE_DST")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_DSTBUF")
    a.call("COPY_FILE")
    a.mov("R12", "R10")
    a.call("EXIT")
    _resolve_dst_sub(p)
    _copy_file_sub(p, "D_CP_PREFIX")
    return p


def prog_mv():
    p = Prog("mv", "move a file: link+unlink, copy fallback; "
             "destination may be a directory")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: mv file1 file2\n")
    d.string("D_MV_PREFIX", "mv: ")
    d.string("D_CANNOTOPEN", ": cannot open\n")
    d.string("D_CANNOTCREAT", ": cannot create\n")
    d.string("D_WRITEERR", ": write error\n")
    d.string("D_SAMEFILE", ": same file\n")
    d.string("D_CANNOTMOVE", ": cannot move\n")
    d.string("D_ISDIR", ": cannot move directory\n")
    p.reserve("D_STATBUF", 8, "stat buffer")
    p.reserve("D_DSTBUF", 64, "128-byte resolved destination")
    p.need("ARG", "EPUTS", "COPYFD", "STRCPY", "JOINPATH",
           "BASENAME", "STRCMP")
    cmpvar_imm(a, "D_ARGC", 3)
    a.jz_far("MV_GO")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    a.label("MV_GO")
    arg_to(a, 1, "R20")                # src
    arg_to(a, 2, "R21")                # dst
    a.mov("R20", "R10")
    a.mov("R21", "R11")
    a.call("RESOLVE_DST")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_DSTBUF")
    a.call("STRCMP")
    a.tst("R12")
    a.jz_far("MV_SAME")
    a.mov("R20", "R2")
    a.li_bp("R3", "D_DSTBUF")
    a.sys(9, "link(src, dst)")
    check_err(a, "MV_LINK2")
    a.jmp("MV_UNLINK_SRC")
    a.label("MV_LINK2")
    a.li_bp("R2", "D_DSTBUF")          # dst may exist: remove
    a.sys(10, "unlink(dst); error ignored")
    a.mov("R20", "R2")
    a.li_bp("R3", "D_DSTBUF")
    a.sys(9, "link(src, dst) again")
    check_err(a, "MV_COPY")
    a.label("MV_UNLINK_SRC")
    a.mov("R20", "R2")
    a.sys(10, "unlink(src)")
    check_err(a, "MV_UNLINK_ERR")
    exitc(a, 0)
    a.label("MV_UNLINK_ERR")
    eputs(a, "D_MV_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTMOVE")
    exitc(a, 1)
    a.label("MV_COPY")
    a.comment("Link failed twice (e.g. cross-device): copy, but")
    a.comment("never copy a directory's raw entries.")
    a.mov("R20", "R2")
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(src, buf)")
    check_err(a, "MV_COPY_GO")         # COPY_FILE will report
    stat_word(a, 0, "R10")
    a.andi("R10", 16384)
    a.tst("R10")
    a.jnz_far("MV_DIR_ERR")
    a.label("MV_COPY_GO")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_DSTBUF")
    a.call("COPY_FILE")
    a.tst("R12")
    a.jnz_far("MV_COPY_ERR")
    a.mov("R20", "R2")
    a.sys(10, "unlink(src)")
    check_err(a, "MV_UNLINK_ERR")
    exitc(a, 0)
    a.label("MV_COPY_ERR")
    exitc(a, 1)
    a.label("MV_DIR_ERR")
    eputs(a, "D_MV_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_ISDIR")
    exitc(a, 1)
    a.label("MV_SAME")
    eputs(a, "D_MV_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_SAMEFILE")
    exitc(a, 1)
    _resolve_dst_sub(p)
    _copy_file_sub(p, "D_MV_PREFIX")
    return p


def prog_ln():
    p = Prog("ln", "link old new; new may be a directory")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: ln old new\n")
    d.string("D_LN_PREFIX", "ln: ")
    d.string("D_CANNOT", ": cannot link\n")
    p.reserve("D_STATBUF", 8, "stat buffer")
    p.reserve("D_DSTBUF", 64, "128-byte resolved destination")
    p.need("ARG", "EPUTS", "STRCPY", "JOINPATH", "BASENAME")
    cmpvar_imm(a, "D_ARGC", 3)
    a.jz_far("LN_GO")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    a.label("LN_GO")
    arg_to(a, 1, "R20")
    arg_to(a, 2, "R21")
    a.mov("R20", "R10")
    a.mov("R21", "R11")
    a.call("RESOLVE_DST")
    a.mov("R20", "R2")
    a.li_bp("R3", "D_DSTBUF")
    a.sys(9, "link(old, new)")
    check_err(a, "LN_ERR")
    exitc(a, 0)
    a.label("LN_ERR")
    eputs(a, "D_LN_PREFIX")
    a.li_bp("R10", "D_DSTBUF")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    exitc(a, 1)
    _resolve_dst_sub(p)
    return p


def _inc32(a, lo_label, hi_label, tag):
    """Increment a 32-bit counter in two vars."""
    incvar(a, lo_label)
    cmpvar_imm(a, lo_label, 0)
    a.jnz_far(tag)
    incvar(a, hi_label)
    a.label(tag)


def _add32(a, dst_lo, dst_hi, src_lo, src_hi, tag):
    """dst += src for 32-bit counters in vars."""
    a.ldvar("R10", dst_lo)
    a.ldvar("R11", src_lo)
    a.emit("ADD R11,R10")
    a.jc_far(tag + "_CARRY")
    a.stvar("R10", dst_lo)
    a.jmp(tag + "_HI")
    a.label(tag + "_CARRY")
    a.stvar("R10", dst_lo)
    incvar(a, dst_hi)
    a.label(tag + "_HI")
    a.ldvar("R10", dst_hi)
    a.ldvar("R11", src_hi)
    a.emit("ADD R11,R10")
    a.stvar("R10", dst_hi)


def prog_wc():
    p = Prog("wc", "count lines, words, bytes; -l -w -c select")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: wc [-lwc] [file ...]\n")
    d.string("D_WC_PREFIX", "wc: ")
    d.string("D_CANNOTOPEN", ": cannot open\n")
    d.string("D_READERR", ": read error\n")
    d.string("D_DASH", "-")
    d.string("D_TOTAL", "total")
    d.string("D_SPACE", " ")
    counts = ("D_C_LINES_LO", "D_C_LINES_HI", "D_C_WORDS_LO",
              "D_C_WORDS_HI", "D_C_BYTES_LO", "D_C_BYTES_HI",
              "D_T_LINES_LO", "D_T_LINES_HI", "D_T_WORDS_LO",
              "D_T_WORDS_HI", "D_T_BYTES_LO", "D_T_BYTES_HI",
              "D_P_LINES_LO", "D_P_LINES_HI", "D_P_WORDS_LO",
              "D_P_WORDS_HI", "D_P_BYTES_LO", "D_P_BYTES_HI")
    for v in ("D_I", "D_LFLAG", "D_WFLAG", "D_CFLAG", "D_STATUS",
              "D_FD", "D_NFILES", "D_INWORD", "D_CHUNK_N",
              "D_CHUNK_I", "D_PRINTED", "D_NAME") + counts:
        d.var(v, 0)
    p.reserve("D_WCBUF", 256, "512-byte read buffer")
    p.need("ARG", "LDB", "EPUTS", "PUTS", "PUTNL", "PRINT_DEC32",
           "STRCMP")
    a.comment("Counts are 32-bit (lo/hi var pairs), printed with")
    a.comment("PRINT_DEC32, in lines words bytes order.")
    for v in ("D_LFLAG", "D_WFLAG", "D_CFLAG", "D_STATUS"):
        setvar(a, v, 0)
    parse_flags(a, {"l": "D_LFLAG", "w": "D_WFLAG", "c": "D_CFLAG"},
                "D_USAGE", "WC_FLAGS")
    a.ldvar("R10", "D_LFLAG")          # no flags: count all three
    a.ldvar("R11", "D_WFLAG")
    a.emit("OR R11,R10")
    a.ldvar("R11", "D_CFLAG")
    a.emit("OR R11,R10")
    a.tst("R10")
    a.jnz_far("WC_FLAGS_OK")
    for v in ("D_LFLAG", "D_WFLAG", "D_CFLAG"):
        setvar(a, v, 1)
    a.label("WC_FLAGS_OK")
    for v in counts[6:12]:
        setvar(a, v, 0)                # totals
    a.ldvar("R10", "D_ARGC")
    a.ldvar("R11", "D_I")
    subr(a, "R10", "R11", "R10")
    a.stvar("R10", "D_NFILES")
    cmpvar_imm(a, "D_NFILES", 0)
    a.jnz_far("WC_FILES")
    setvar(a, "D_FD", 0)
    a.call("WC_FILE")
    a.tst("R12")
    a.jz_far("WC_STDIN_PRINT")
    eputs(a, "D_WC_PREFIX")
    eputs(a, "D_DASH")
    eputs(a, "D_READERR")
    setvar(a, "D_STATUS", 1)
    a.label("WC_STDIN_PRINT")
    a.call("WC_COPY_PRINT")
    setvar(a, "D_NAME", 0)
    a.call("WC_PRINT")
    a.jmp("WC_EXIT")
    a.label("WC_FILES")
    a.label("WC_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("WC_TOTALS")
    argvar_to(a, "D_I", "R20")
    a.stvar("R20", "D_NAME")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_DASH")
    a.call("STRCMP")
    a.tst("R12")
    a.jnz_far("WC_OPEN")
    setvar(a, "D_FD", 0)
    a.jmp("WC_COUNT")
    a.label("WC_OPEN")
    a.mov("R20", "R2")
    a.li("R3", 0)
    a.sys(5, "open(file, 0)")
    check_err(a, "WC_OPENERR")
    a.stvar("R1", "D_FD")
    a.label("WC_COUNT")
    a.call("WC_FILE")
    a.tst("R12")
    a.jz_far("WC_CLOSE")
    eputs(a, "D_WC_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_READERR")
    setvar(a, "D_STATUS", 1)
    a.label("WC_CLOSE")
    cmpvar_imm(a, "D_FD", 0)
    a.jz_far("WC_PRINT_FILE")
    a.ldvar("R2", "D_FD")
    a.sys(6, "close(file)")
    a.label("WC_PRINT_FILE")
    _add32(a, "D_T_LINES_LO", "D_T_LINES_HI", "D_C_LINES_LO",
           "D_C_LINES_HI", "WC_ADD_L")
    _add32(a, "D_T_WORDS_LO", "D_T_WORDS_HI", "D_C_WORDS_LO",
           "D_C_WORDS_HI", "WC_ADD_W")
    _add32(a, "D_T_BYTES_LO", "D_T_BYTES_HI", "D_C_BYTES_LO",
           "D_C_BYTES_HI", "WC_ADD_B")
    a.call("WC_COPY_PRINT")
    a.call("WC_PRINT")
    incvar(a, "D_I")
    a.jmp("WC_L")
    a.label("WC_OPENERR")
    eputs(a, "D_WC_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTOPEN")
    setvar(a, "D_STATUS", 1)
    incvar(a, "D_I")
    a.jmp("WC_L")
    a.label("WC_TOTALS")
    cmpvar_imm(a, "D_NFILES", 1)
    a.jz_far("WC_EXIT")
    for dst, src in zip(counts[12:18], counts[6:12]):
        a.ldvar("R10", src)
        a.stvar("R10", dst)
    a.li_bp("R10", "D_TOTAL")
    a.stvar("R10", "D_NAME")
    a.call("WC_PRINT")
    a.label("WC_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")

    a.raw()
    a.comment("WC_COPY_PRINT: current counts -> print counts.")
    a.label("WC_COPY_PRINT")
    for dst, src in zip(counts[12:18], counts[0:6]):
        a.ldvar("R10", src)
        a.stvar("R10", dst)
    a.ret()

    a.raw()
    a.comment("WC_PRINT: selected D_P_* counts, then D_NAME if set.")
    a.label("WC_PRINT")
    a.push("R30")
    setvar(a, "D_PRINTED", 0)
    for flag, lo, hi, tag in (
            ("D_LFLAG", "D_P_LINES_LO", "D_P_LINES_HI", "WC_P_L"),
            ("D_WFLAG", "D_P_WORDS_LO", "D_P_WORDS_HI", "WC_P_W"),
            ("D_CFLAG", "D_P_BYTES_LO", "D_P_BYTES_HI", "WC_P_B")):
        cmpvar_imm(a, flag, 0)
        a.jz_far(tag + "_SKIP")
        cmpvar_imm(a, "D_PRINTED", 0)
        a.jz_far(tag + "_GO")
        puts(a, "D_SPACE")
        a.label(tag + "_GO")
        a.ldvar("R10", lo)
        a.ldvar("R11", hi)
        a.call("PRINT_DEC32")
        setvar(a, "D_PRINTED", 1)
        a.label(tag + "_SKIP")
    cmpvar_imm(a, "D_NAME", 0)
    a.jz_far("WC_P_NL")
    cmpvar_imm(a, "D_PRINTED", 0)
    a.jz_far("WC_P_NAME")
    puts(a, "D_SPACE")
    a.label("WC_P_NAME")
    a.ldvar("R10", "D_NAME")
    a.call("PUTS")
    a.label("WC_P_NL")
    a.call("PUTNL")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("WC_FILE: count D_FD into D_C_* -> R12 = 0 ok, 1 error.")
    a.label("WC_FILE")
    a.push("R30")
    for v in counts[0:6]:
        setvar(a, v, 0)
    setvar(a, "D_INWORD", 0)
    a.label("WC_FILE_L")
    a.ldvar("R2", "D_FD")
    a.li_bp("R3", "D_WCBUF")
    a.li("R4", 512)
    a.sys(3, "read(fd, buf, 512)")
    check_err(a, "WC_FILE_ERR")
    a.tst("R1")
    a.jz_far("WC_FILE_OK")
    a.stvar("R1", "D_CHUNK_N")
    a.ldvar("R10", "D_C_BYTES_LO")     # bytes += chunk length
    a.ldvar("R11", "D_CHUNK_N")
    a.emit("ADD R11,R10")
    a.jc_far("WC_BYTES_CARRY")
    a.stvar("R10", "D_C_BYTES_LO")
    a.jmp("WC_BYTES_DONE")
    a.label("WC_BYTES_CARRY")
    a.stvar("R10", "D_C_BYTES_LO")
    incvar(a, "D_C_BYTES_HI")
    a.label("WC_BYTES_DONE")
    setvar(a, "D_CHUNK_I", 0)
    a.label("WC_BYTE_L")
    cmpvar_var(a, "D_CHUNK_I", "D_CHUNK_N")
    a.jnc_far("WC_FILE_L")
    a.li_bp("R10", "D_WCBUF")
    a.ldvar("R11", "D_CHUNK_I")
    a.emit("ADD R11,R10")
    a.call("LDB")
    a.mov("R11", "R18")                # ch
    a.cmpi("R18", 10)
    a.jnz_far("WC_NOT_NL")
    _inc32(a, "D_C_LINES_LO", "D_C_LINES_HI", "WC_INC_LINES")
    a.label("WC_NOT_NL")
    for ch in (32, 9, 10, 13):
        a.cmpi("R18", ch)
        a.jz_far("WC_SPACE")
    cmpvar_imm(a, "D_INWORD", 0)
    a.jnz_far("WC_BYTE_NEXT")
    setvar(a, "D_INWORD", 1)
    _inc32(a, "D_C_WORDS_LO", "D_C_WORDS_HI", "WC_INC_WORDS")
    a.jmp("WC_BYTE_NEXT")
    a.label("WC_SPACE")
    setvar(a, "D_INWORD", 0)
    a.label("WC_BYTE_NEXT")
    incvar(a, "D_CHUNK_I")
    a.jmp("WC_BYTE_L")
    a.label("WC_FILE_OK")
    a.li("R12", 0)
    a.pop("R30")
    a.ret()
    a.label("WC_FILE_ERR")
    a.li("R12", 1)
    a.pop("R30")
    a.ret()
    return p


def prog_grep():
    p = Prog("grep", "print lines containing a substring; "
             "-v invert, -n line numbers")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: grep [-vn] pattern [file ...]\n")
    d.string("D_GREP_PREFIX", "grep: ")
    d.string("D_CANNOTOPEN", ": cannot open\n")
    d.string("D_COLON", ":")
    d.string("D_DASH", "-")
    for v in ("D_I", "D_VFLAG", "D_NFLAG", "D_FOUND", "D_ERR",
              "D_PATTERN", "D_PATLEN", "D_NFILES", "D_FD", "D_NAME",
              "D_LINENO", "D_LINE_LEN", "D_S_I", "D_S_J", "D_MATCH"):
        d.var(v, 0)
    p.reserve("D_LINEBUF", 256, "512-byte line buffer")
    p.need("ARG", "LDB", "STB", "EPUTS", "PUTS", "PUTNL",
           "PRINT_DEC", "STRCMP", "STRLEN", "RDGET")
    a.comment("Substring match (not regex).  Lines longer than")
    a.comment("511 bytes are searched/printed in segments, so a")
    a.comment("match spanning a segment boundary is missed and")
    a.comment("-n numbers count segments for such lines.")
    for v in ("D_VFLAG", "D_NFLAG", "D_FOUND", "D_ERR"):
        setvar(a, v, 0)
    parse_flags(a, {"v": "D_VFLAG", "n": "D_NFLAG"}, "D_USAGE",
                "GREP_FLAGS")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jc_far("GREP_PATTERN")
    eputs(a, "D_USAGE")
    exitc(a, 2)
    a.label("GREP_PATTERN")
    argvar_to(a, "D_I", "R20")
    a.stvar("R20", "D_PATTERN")
    a.mov("R20", "R10")
    a.call("STRLEN")
    a.stvar("R11", "D_PATLEN")
    incvar(a, "D_I")
    a.ldvar("R10", "D_ARGC")
    a.ldvar("R11", "D_I")
    subr(a, "R10", "R11", "R10")
    a.stvar("R10", "D_NFILES")
    cmpvar_imm(a, "D_NFILES", 0)
    a.jnz_far("GREP_FILES")
    setvar(a, "D_FD", 0)
    setvar(a, "D_NAME", 0)
    a.call("GREP_FILE")
    a.jmp("GREP_EXIT")
    a.label("GREP_FILES")
    a.label("GREP_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("GREP_EXIT")
    argvar_to(a, "D_I", "R20")
    a.stvar("R20", "D_NAME")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_DASH")
    a.call("STRCMP")
    a.tst("R12")
    a.jnz_far("GREP_OPEN")
    setvar(a, "D_FD", 0)
    a.jmp("GREP_COUNT")
    a.label("GREP_OPEN")
    a.mov("R20", "R2")
    a.li("R3", 0)
    a.sys(5, "open(file, 0)")
    check_err(a, "GREP_OPENERR")
    a.stvar("R1", "D_FD")
    a.label("GREP_COUNT")
    a.call("GREP_FILE")
    cmpvar_imm(a, "D_FD", 0)
    a.jz_far("GREP_NEXT")
    a.ldvar("R2", "D_FD")
    a.sys(6, "close(file)")
    a.label("GREP_NEXT")
    incvar(a, "D_I")
    a.jmp("GREP_L")
    a.label("GREP_OPENERR")
    eputs(a, "D_GREP_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTOPEN")
    setvar(a, "D_ERR", 1)
    incvar(a, "D_I")
    a.jmp("GREP_L")
    a.label("GREP_EXIT")
    cmpvar_imm(a, "D_ERR", 0)
    a.jnz_far("GREP_EXIT2")
    cmpvar_imm(a, "D_FOUND", 0)
    a.jnz_far("GREP_EXIT0")
    exitc(a, 1)                        # no match
    a.label("GREP_EXIT0")
    exitc(a, 0)
    a.label("GREP_EXIT2")
    exitc(a, 2)

    a.raw()
    a.comment("GREP_FILE: search D_FD line by line.")
    a.label("GREP_FILE")
    a.push("R30")
    a.ldvar("R10", "D_FD")
    a.call("RDINIT")
    setvar(a, "D_LINENO", 0)
    setvar(a, "D_LINE_LEN", 0)
    a.label("GREP_FILE_L")
    a.call("RDGET")
    a.cmpi("R11", 0xFFFF)
    a.jz_far("GREP_FILE_EOF")
    a.mov("R11", "R18")                # ch
    a.cmpi("R18", 10)
    a.jz_far("GREP_FILE_NL")
    cmpvar_imm(a, "D_LINE_LEN", 511)
    a.jc_far("GREP_FILE_STORE")
    a.call("GREP_PROCESS")             # overlong line segment
    setvar(a, "D_LINE_LEN", 0)
    a.label("GREP_FILE_STORE")
    a.li_bp("R10", "D_LINEBUF")
    a.ldvar("R11", "D_LINE_LEN")
    a.emit("ADD R11,R10")
    a.mov("R18", "R11")
    a.call("STB")
    incvar(a, "D_LINE_LEN")
    a.jmp("GREP_FILE_L")
    a.label("GREP_FILE_NL")
    a.call("GREP_PROCESS")
    setvar(a, "D_LINE_LEN", 0)
    a.jmp("GREP_FILE_L")
    a.label("GREP_FILE_EOF")
    cmpvar_imm(a, "D_LINE_LEN", 0)
    a.jz_far("GREP_FILE_D")
    a.call("GREP_PROCESS")             # final line, no newline
    a.label("GREP_FILE_D")
    a.pop("R30")
    a.ret()

    a.raw()
    a.comment("GREP_PROCESS: one line in D_LINEBUF/D_LINE_LEN;")
    a.comment("naive substring search, print if (inverted) match.")
    a.label("GREP_PROCESS")
    a.push("R30")
    incvar(a, "D_LINENO")
    a.li_bp("R10", "D_LINEBUF")
    a.ldvar("R11", "D_LINE_LEN")
    a.emit("ADD R11,R10")
    a.li("R11", 0)
    a.call("STB")
    setvar(a, "D_MATCH", 0)
    cmpvar_imm(a, "D_PATLEN", 0)
    a.jz_far("GREP_MATCH_YES")         # empty pattern matches
    cmpvar_var(a, "D_PATLEN", "D_LINE_LEN")
    a.jc_far("GREP_SEARCH")            # patlen < linelen
    a.jz_far("GREP_SEARCH")            # patlen == linelen
    a.jmp("GREP_MATCH_D")              # pattern longer than line
    a.label("GREP_SEARCH")
    setvar(a, "D_S_I", 0)
    a.label("GREP_S_OUT")
    a.ldvar("R10", "D_LINE_LEN")
    a.ldvar("R11", "D_PATLEN")
    subr(a, "R10", "R11", "R10")       # last start position
    a.ldvar("R11", "D_S_I")
    a.cmpr("R11", "R10")
    a.jc_far("GREP_S_GO")              # i < last
    a.jz_far("GREP_S_GO")              # i == last
    a.jmp("GREP_MATCH_D")
    a.label("GREP_S_GO")
    setvar(a, "D_S_J", 0)
    a.label("GREP_S_IN")
    cmpvar_var(a, "D_S_J", "D_PATLEN")
    a.jnc_far("GREP_MATCH_YES")
    a.li_bp("R10", "D_LINEBUF")
    a.ldvar("R11", "D_S_I")
    a.emit("ADD R11,R10")
    a.ldvar("R11", "D_S_J")
    a.emit("ADD R11,R10")
    a.call("LDB")
    a.mov("R11", "R18")                # line byte
    a.ldvar("R10", "D_PATTERN")
    a.ldvar("R11", "D_S_J")
    a.emit("ADD R11,R10")
    a.call("LDB")                      # pattern byte in R11
    a.cmpr("R18", "R11")
    a.jnz_far("GREP_S_NEXT")
    incvar(a, "D_S_J")
    a.jmp("GREP_S_IN")
    a.label("GREP_S_NEXT")
    incvar(a, "D_S_I")
    a.jmp("GREP_S_OUT")
    a.label("GREP_MATCH_YES")
    setvar(a, "D_MATCH", 1)
    a.label("GREP_MATCH_D")
    cmpvar_imm(a, "D_VFLAG", 0)
    a.jz_far("GREP_CHECK")
    a.ldvar("R10", "D_MATCH")          # invert
    a.li("R11", 1)
    subr(a, "R11", "R10", "R10")
    a.stvar("R10", "D_MATCH")
    a.label("GREP_CHECK")
    cmpvar_imm(a, "D_MATCH", 0)
    a.jz_far("GREP_P_OUT")
    setvar(a, "D_FOUND", 1)
    cmpvar_imm(a, "D_NFILES", 1)
    a.jz_far("GREP_P_NUM")             # one file: no name prefix
    cmpvar_imm(a, "D_NFILES", 0)
    a.jz_far("GREP_P_NUM")
    a.ldvar("R10", "D_NAME")
    a.call("PUTS")
    puts(a, "D_COLON")
    a.label("GREP_P_NUM")
    cmpvar_imm(a, "D_NFLAG", 0)
    a.jz_far("GREP_P_LINE")
    a.ldvar("R10", "D_LINENO")
    a.call("PRINT_DEC")
    puts(a, "D_COLON")
    a.label("GREP_P_LINE")
    a.li_bp("R10", "D_LINEBUF")
    a.call("PUTS")
    a.call("PUTNL")
    a.label("GREP_P_OUT")
    a.pop("R30")
    a.ret()
    return p


def prog_head():
    p = Prog("head", "print first N lines (default 10); "
             "-n N, -nN and -N forms")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: head [-n count] [file ...]\n")
    d.string("D_HEAD_PREFIX", "head: ")
    d.string("D_CANNOTOPEN", ": cannot open\n")
    d.string("D_READERR", ": read error\n")
    d.string("D_DASH", "-")
    d.string("D_HDR1", "==> ")
    d.string("D_HDR2", " <==\n")
    for v in ("D_I", "D_NLINES", "D_STATUS", "D_FD", "D_NFILES",
              "D_FIRST", "D_REMAIN", "D_CHUNK_N", "D_CHUNK_I"):
        d.var(v, 0)
    p.reserve("D_HEADBUF", 256, "512-byte read buffer")
    p.need("ARG", "LDB", "EPUTS", "PUTS", "PUTNL", "PARSE_DEC",
           "WRITEALL", "STRCMP")
    setvar(a, "D_NLINES", 10)
    setvar(a, "D_STATUS", 0)
    setvar(a, "D_I", 1)
    a.label("HEAD_PARSE")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("HEAD_FILES")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R10")
    a.call("LDB")
    a.cmpi("R11", 45)                  # '-'
    a.jnz_far("HEAD_FILES")
    a.mov("R20", "R10")
    a.inc("R10")
    a.call("LDB")
    a.tst("R11")
    a.jz_far("HEAD_FILES")             # lone "-": operand
    a.cmpi("R11", 110)                 # 'n'
    a.jz_far("HEAD_N")
    a.cmpi("R11", 45)
    a.jz_far("HEAD_DASHDASH")
    a.cmpi("R11", 48)
    a.jc_far("HEAD_USAGE")
    a.cmpi("R11", 58)
    a.jnc_far("HEAD_USAGE")
    a.mov("R20", "R10")                # -N form
    a.inc("R10")
    a.call("HEAD_PARSE_NUM")
    incvar(a, "D_I")
    a.jmp("HEAD_PARSE")
    a.label("HEAD_DASHDASH")
    a.mov("R20", "R10")
    a.addi("R10", 2)
    a.call("LDB")
    a.tst("R11")
    a.jnz_far("HEAD_USAGE")
    incvar(a, "D_I")
    a.jmp("HEAD_FILES")
    a.label("HEAD_N")
    a.mov("R20", "R10")
    a.addi("R10", 2)
    a.call("LDB")
    a.tst("R11")
    a.jnz_far("HEAD_N_ATTACHED")
    incvar(a, "D_I")                   # -n N: count is next arg
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("HEAD_USAGE")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R10")
    a.call("HEAD_PARSE_NUM")
    incvar(a, "D_I")
    a.jmp("HEAD_PARSE")
    a.label("HEAD_N_ATTACHED")         # -nN
    a.mov("R20", "R10")
    a.addi("R10", 2)
    a.call("HEAD_PARSE_NUM")
    incvar(a, "D_I")
    a.jmp("HEAD_PARSE")
    a.label("HEAD_USAGE")
    eputs(a, "D_USAGE")
    exitc(a, 1)

    a.label("HEAD_FILES")
    a.ldvar("R10", "D_ARGC")
    a.ldvar("R11", "D_I")
    subr(a, "R10", "R11", "R10")
    a.stvar("R10", "D_NFILES")
    cmpvar_imm(a, "D_NFILES", 0)
    a.jnz_far("HEAD_L")
    setvar(a, "D_FD", 0)
    a.call("HEAD_FILE")
    a.tst("R12")
    a.jz_far("HEAD_EXIT")
    eputs(a, "D_HEAD_PREFIX")
    eputs(a, "D_DASH")
    eputs(a, "D_READERR")
    setvar(a, "D_STATUS", 1)
    a.jmp("HEAD_EXIT")
    a.label("HEAD_L")
    setvar(a, "D_FIRST", 1)
    a.label("HEAD_FILE_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("HEAD_EXIT")
    argvar_to(a, "D_I", "R20")
    cmpvar_imm(a, "D_NFILES", 1)
    a.jz_far("HEAD_OPEN")
    cmpvar_imm(a, "D_FIRST", 0)
    a.jz_far("HEAD_HDR_NL")
    setvar(a, "D_FIRST", 0)
    a.jmp("HEAD_HDR")
    a.label("HEAD_HDR_NL")
    a.call("PUTNL")
    a.label("HEAD_HDR")
    puts(a, "D_HDR1")
    a.mov("R20", "R10")
    a.call("PUTS")
    puts(a, "D_HDR2")
    a.label("HEAD_OPEN")
    a.mov("R20", "R10")
    a.li_bp("R11", "D_DASH")
    a.call("STRCMP")
    a.tst("R12")
    a.jnz_far("HEAD_OPEN_FILE")
    setvar(a, "D_FD", 0)
    a.jmp("HEAD_COUNT")
    a.label("HEAD_OPEN_FILE")
    a.mov("R20", "R2")
    a.li("R3", 0)
    a.sys(5, "open(file, 0)")
    check_err(a, "HEAD_OPENERR")
    a.stvar("R1", "D_FD")
    a.label("HEAD_COUNT")
    a.call("HEAD_FILE")
    a.tst("R12")
    a.jz_far("HEAD_CLOSE")
    eputs(a, "D_HEAD_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_READERR")
    setvar(a, "D_STATUS", 1)
    a.label("HEAD_CLOSE")
    cmpvar_imm(a, "D_FD", 0)
    a.jz_far("HEAD_NEXT")
    a.ldvar("R2", "D_FD")
    a.sys(6, "close(file)")
    a.label("HEAD_NEXT")
    incvar(a, "D_I")
    a.jmp("HEAD_FILE_L")
    a.label("HEAD_OPENERR")
    eputs(a, "D_HEAD_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOTOPEN")
    setvar(a, "D_STATUS", 1)
    incvar(a, "D_I")
    a.jmp("HEAD_FILE_L")
    a.label("HEAD_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")

    a.raw()
    a.comment("HEAD_PARSE_NUM: R10 = decimal text -> D_NLINES;")
    a.comment("usage error exits.  Rejects signs and junk.")
    a.label("HEAD_PARSE_NUM")
    a.push("R30")
    a.push("R20")
    a.mov("R10", "R20")
    a.call("LDB")
    a.cmpi("R11", 48)
    a.jc_far("HEAD_NUM_USAGE")
    a.cmpi("R11", 58)
    a.jnc_far("HEAD_NUM_USAGE")
    a.mov("R20", "R10")
    a.call("PARSE_DEC")                # R11 val, R12 end, R13 n
    a.tst("R13")
    a.jz_far("HEAD_NUM_USAGE")
    a.stvar("R11", "D_NLINES")
    a.mov("R12", "R10")
    a.call("LDB")
    a.tst("R11")
    a.jnz_far("HEAD_NUM_USAGE")
    a.pop("R20")
    a.pop("R30")
    a.ret()
    a.label("HEAD_NUM_USAGE")
    eputs(a, "D_USAGE")
    exitc(a, 1)

    a.raw()
    a.comment("HEAD_FILE: copy D_FD to stdout until D_NLINES")
    a.comment("newlines seen, writing a partial final chunk.")
    a.comment("-> R12 = 0 ok, 1 error.")
    a.label("HEAD_FILE")
    a.push("R30")
    a.ldvar("R10", "D_NLINES")
    a.stvar("R10", "D_REMAIN")
    cmpvar_imm(a, "D_REMAIN", 0)
    a.jz_far("HEAD_FILE_OK")
    a.label("HEAD_READ_L")
    a.ldvar("R2", "D_FD")
    a.li_bp("R3", "D_HEADBUF")
    a.li("R4", 512)
    a.sys(3, "read(fd, buf, 512)")
    check_err(a, "HEAD_FILE_ERR")
    a.tst("R1")
    a.jz_far("HEAD_FILE_OK")
    a.stvar("R1", "D_CHUNK_N")
    setvar(a, "D_CHUNK_I", 0)
    a.label("HEAD_SCAN_L")
    cmpvar_var(a, "D_CHUNK_I", "D_CHUNK_N")
    a.jnc_far("HEAD_WRITE_ALL")
    a.li_bp("R10", "D_HEADBUF")
    a.ldvar("R11", "D_CHUNK_I")
    a.emit("ADD R11,R10")
    a.call("LDB")
    a.cmpi("R11", 10)
    a.jnz_far("HEAD_SCAN_NEXT")
    decvar(a, "D_REMAIN")
    cmpvar_imm(a, "D_REMAIN", 0)
    a.jnz_far("HEAD_SCAN_NEXT")
    a.li("R10", 1)                     # write up to this newline
    a.li_bp("R11", "D_HEADBUF")
    a.ldvar("R12", "D_CHUNK_I")
    a.inc("R12")
    a.call("WRITEALL")
    a.tst("R13")
    a.jnz_far("HEAD_FILE_ERR")
    a.jmp("HEAD_FILE_OK")
    a.label("HEAD_SCAN_NEXT")
    incvar(a, "D_CHUNK_I")
    a.jmp("HEAD_SCAN_L")
    a.label("HEAD_WRITE_ALL")
    a.li("R10", 1)
    a.li_bp("R11", "D_HEADBUF")
    a.ldvar("R12", "D_CHUNK_N")
    a.call("WRITEALL")
    a.tst("R13")
    a.jnz_far("HEAD_FILE_ERR")
    a.jmp("HEAD_READ_L")
    a.label("HEAD_FILE_OK")
    a.li("R12", 0)
    a.pop("R30")
    a.ret()
    a.label("HEAD_FILE_ERR")
    a.li("R12", 1)
    a.pop("R30")
    a.ret()
    return p


def prog_ps():
    p = Prog("ps", "list processes via proclist: "
             "PID PPID STAT UID CMD")
    a, d = p.a, p.d
    d.string("D_HEADER", "PID PPID STAT UID CMD\n")
    d.string("D_PS_ERR", "ps: cannot get process list\n")
    d.string("D_SPACE", " ")
    for v in ("D_COUNT", "D_I"):
        d.var(v, 0)
    p.reserve("D_PSBUF", 64, "8 proclist entries x 16 bytes")
    p.reserve("D_NAMEBUF", 8, "16-byte command name")
    p.need("PUTS", "EPUTS", "PUTNL", "PRINT_DEC", "MEMCPY", "STB")
    a.comment("STAT is the kernel's numeric state (SPEC does not")
    a.comment("define state values, so no letter mapping is")
    a.comment("invented here).")
    a.li_bp("R2", "D_PSBUF")
    a.li("R3", 8)                      # max processes (SPEC)
    a.sys(51, "proclist(buf, 8) -> count")
    check_err(a, "PS_ERR")
    a.stvar("R1", "D_COUNT")
    puts(a, "D_HEADER")
    setvar(a, "D_I", 0)
    a.label("PS_L")
    cmpvar_var(a, "D_I", "D_COUNT")
    a.jnc_far("PS_D")
    for offset in (0, 1, 2, 3):        # pid, ppid, state, uid
        a.ldvar("R10", "D_I")
        a.shl("R10", 3)                # 8 words per entry
        a.li("R26", "D_PSBUF")         # after ldvar (uses R26)
        a.emit("ADD R10,R26")
        if offset:
            a.addi("R26", offset)
        a.emit("LOAD R26,R10")
        a.call("PRINT_DEC")
        puts(a, "D_SPACE")
    a.li_bp("R10", "D_NAMEBUF")        # name: 8 bytes at +8
    a.li_bp("R11", "D_PSBUF")
    a.ldvar("R12", "D_I")
    a.shl("R12", 4)                    # 16 bytes per entry
    a.emit("ADD R12,R11")
    a.addi("R11", 8)
    a.li("R12", 8)
    a.call("MEMCPY")
    a.li_bp("R10", "D_NAMEBUF")
    a.addi("R10", 8)
    a.li("R11", 0)
    a.call("STB")
    a.li_bp("R10", "D_NAMEBUF")
    a.call("PUTS")
    a.call("PUTNL")
    incvar(a, "D_I")
    a.jmp("PS_L")
    a.label("PS_D")
    exitc(a, 0)
    a.label("PS_ERR")
    eputs(a, "D_PS_ERR")
    exitc(a, 1)
    return p


def prog_kill():
    p = Prog("kill", "send a signal: kill pid [sig] or "
             "kill [-sig] pid ... (default SIGTERM 15)")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: kill [-sig] pid ...\n")
    d.string("D_KILL_PREFIX", "kill: ")
    d.string("D_CANNOT", ": cannot kill\n")
    for v in ("D_I", "D_SIG", "D_SIGSET", "D_NNUMS", "D_STATUS",
              "D_TMPVAL", "D_NPIDS", "D_PID_I"):
        d.var(v, 0)
    p.reserve("D_NUMS", 16, "numeric arguments")
    p.need("ARG", "LDB", "EPUTS", "EPRINT_DEC", "PARSE_DEC")
    a.comment("Task form kill pid [sig]: exactly two bare numbers")
    a.comment("with no -sig are pid and signal.  With -sig, or")
    a.comment("one / three-plus bare numbers, bare numbers are")
    a.comment("pids.  So kill 5 9 signals pid 5 with signal 9,")
    a.comment("not pids 5 and 9; use kill -15 5 9 for that.")
    setvar(a, "D_SIG", 15)
    setvar(a, "D_SIGSET", 0)
    setvar(a, "D_NNUMS", 0)
    setvar(a, "D_STATUS", 0)
    setvar(a, "D_I", 1)
    a.label("KILL_PARSE")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("KILL_DECIDE")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R10")
    a.call("LDB")
    a.cmpi("R11", 45)                  # '-'
    a.jz_far("KILL_SIGARG")
    a.mov("R20", "R10")
    a.call("KILL_PARSE_NUM")           # R11 = value
    cmpvar_imm(a, "D_NNUMS", 16)
    a.jnc_far("KILL_USAGE")
    a.ldvar("R10", "D_NNUMS")
    starr(a, "D_NUMS", "R10", "R11")
    incvar(a, "D_NNUMS")
    incvar(a, "D_I")
    a.jmp("KILL_PARSE")
    a.label("KILL_SIGARG")
    a.mov("R20", "R10")
    a.inc("R10")
    a.call("KILL_PARSE_NUM")
    a.stvar("R11", "D_SIG")
    setvar(a, "D_SIGSET", 1)
    incvar(a, "D_I")
    a.jmp("KILL_PARSE")
    a.label("KILL_DECIDE")
    cmpvar_imm(a, "D_NNUMS", 0)
    a.jz_far("KILL_USAGE")
    cmpvar_imm(a, "D_SIGSET", 0)
    a.jnz_far("KILL_ALL_PIDS")
    cmpvar_imm(a, "D_NNUMS", 2)
    a.jnz_far("KILL_ALL_PIDS")
    a.li("R10", 1)                     # pid [sig] form
    ldarr(a, "D_NUMS", "R10", "R11")
    a.stvar("R11", "D_SIG")
    setvar(a, "D_NPIDS", 1)
    a.jmp("KILL_CHECK_SIG")
    a.label("KILL_ALL_PIDS")
    a.ldvar("R10", "D_NNUMS")
    a.stvar("R10", "D_NPIDS")
    a.label("KILL_CHECK_SIG")
    cmpvar_imm(a, "D_SIG", 32)
    a.jnc_far("KILL_USAGE")            # sig > 31 (32+ wraps check)
    setvar(a, "D_PID_I", 0)
    a.label("KILL_L")
    cmpvar_var(a, "D_PID_I", "D_NPIDS")
    a.jnc_far("KILL_EXIT")
    a.ldvar("R10", "D_PID_I")
    ldarr(a, "D_NUMS", "R10", "R20")   # pid
    a.tst("R20")
    a.jz_far("KILL_BADPID")
    a.mov("R20", "R2")
    a.ldvar("R3", "D_SIG")
    a.sys(37, "kill(pid, sig)")
    check_err(a, "KILL_ERR")
    a.jmp("KILL_NEXT")
    a.label("KILL_BADPID")
    a.jmp("KILL_ERR")
    a.label("KILL_ERR")
    eputs(a, "D_KILL_PREFIX")
    a.mov("R20", "R10")
    a.call("EPRINT_DEC")
    eputs(a, "D_CANNOT")
    setvar(a, "D_STATUS", 1)
    a.label("KILL_NEXT")
    incvar(a, "D_PID_I")
    a.jmp("KILL_L")
    a.label("KILL_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")
    a.label("KILL_USAGE")
    eputs(a, "D_USAGE")
    exitc(a, 1)

    a.raw()
    a.comment("KILL_PARSE_NUM: R10 = decimal text -> R11 = value;")
    a.comment("usage error exits.  Rejects signs and junk.")
    a.label("KILL_PARSE_NUM")
    a.push("R30")
    a.push("R20")
    a.mov("R10", "R20")
    a.call("LDB")
    a.cmpi("R11", 48)
    a.jc_far("KILL_NUM_USAGE")
    a.cmpi("R11", 58)
    a.jnc_far("KILL_NUM_USAGE")
    a.mov("R20", "R10")
    a.call("PARSE_DEC")
    a.tst("R13")
    a.jz_far("KILL_NUM_USAGE")
    a.stvar("R11", "D_TMPVAL")
    a.mov("R12", "R10")
    a.call("LDB")
    a.tst("R11")
    a.jnz_far("KILL_NUM_USAGE")
    a.ldvar("R11", "D_TMPVAL")
    a.pop("R20")
    a.pop("R30")
    a.ret()
    a.label("KILL_NUM_USAGE")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    return p


def prog_date():
    p = Prog("date", "print UTC date/time from time(): "
             "YYYY-MM-DD HH:MM:SS UTC")
    a, d = p.a, p.d
    d.string("D_DASH", "-")
    d.string("D_COLON", ":")
    d.string("D_SPACE", " ")
    d.string("D_UTC", " UTC\n")
    d.words("D_MONTHS", [31, 28, 31, 30, 31, 30, 31, 31, 30, 31,
                         30, 31], "month lengths, non-leap")
    for v in ("D_SEC_LO", "D_SEC_HI", "D_DAYS", "D_YEAR",
              "D_MONTH", "D_DAY", "D_HOUR", "D_MIN", "D_DIY",
              "D_MLEN"):
        d.var(v, 0)
    p.need("PUTS", "PRINT_DEC", "PRINT_PAD2", "DIVMOD")
    a.comment("Civil conversion by iteration: subtract whole")
    a.comment("days (86400 = 0x15180, so lo 20864 hi 1) from the")
    a.comment("32-bit seconds, then years of 365/366 and months")
    a.comment("from the table.  No multiplication needed and")
    a.comment("the leap rule is explicit.  Arguments ignored")
    a.comment("(UTC is the only zone the kernel knows).")
    a.sys(13, "time() -> R1 sec lo, R2 sec hi")
    a.stvar("R1", "D_SEC_LO")
    a.stvar("R2", "D_SEC_HI")
    setvar(a, "D_DAYS", 0)
    a.label("DATE_DAYS_L")
    cmpvar_imm(a, "D_SEC_HI", 0)
    a.jz_far("DATE_TIME")              # sec < 65536 < 86400
    cmpvar_imm(a, "D_SEC_HI", 1)
    a.jnz_far("DATE_SUBDAY")           # hi >= 2
    cmpvar_imm(a, "D_SEC_LO", 20864)
    a.jc_far("DATE_TIME")              # hi==1, lo < 20864
    a.label("DATE_SUBDAY")
    a.ldvar("R10", "D_SEC_LO")
    a.li("R11", 20864)
    a.cmpr("R10", "R11")
    a.jc_far("DATE_SUB_BORROW")
    subr(a, "R10", "R11", "R10")
    a.stvar("R10", "D_SEC_LO")
    a.jmp("DATE_SUB_HI")
    a.label("DATE_SUB_BORROW")
    subr(a, "R10", "R11", "R10")       # wraps, borrow below
    a.stvar("R10", "D_SEC_LO")
    decvar(a, "D_SEC_HI")
    a.label("DATE_SUB_HI")
    decvar(a, "D_SEC_HI")
    incvar(a, "D_DAYS")
    a.jmp("DATE_DAYS_L")

    a.label("DATE_TIME")
    setvar(a, "D_HOUR", 0)
    a.label("DATE_HOUR_L")
    a.li("R10", 3600)
    a.call("DATE_GE")
    a.tst("R11")
    a.jz_far("DATE_MIN")
    a.li("R10", 3600)
    a.call("DATE_SUB32")
    incvar(a, "D_HOUR")
    a.jmp("DATE_HOUR_L")
    a.label("DATE_MIN")
    setvar(a, "D_MIN", 0)
    a.label("DATE_MIN_L")
    a.li("R10", 60)
    a.call("DATE_GE")
    a.tst("R11")
    a.jz_far("DATE_YEAR")
    a.li("R10", 60)
    a.call("DATE_SUB32")
    incvar(a, "D_MIN")
    a.jmp("DATE_MIN_L")

    a.label("DATE_YEAR")
    setvar(a, "D_YEAR", 1970)
    a.label("DATE_YEAR_L")
    a.ldvar("R10", "D_YEAR")
    a.call("DATE_LEAP")
    a.tst("R11")
    a.jz_far("DATE_YEAR_365")
    setvar(a, "D_DIY", 366)
    a.jmp("DATE_YEAR_CMP")
    a.label("DATE_YEAR_365")
    setvar(a, "D_DIY", 365)
    a.label("DATE_YEAR_CMP")
    cmpvar_var(a, "D_DAYS", "D_DIY")
    a.jc_far("DATE_MONTH")             # days < days in year
    a.ldvar("R10", "D_DAYS")
    a.ldvar("R11", "D_DIY")
    subr(a, "R10", "R11", "R10")
    a.stvar("R10", "D_DAYS")
    incvar(a, "D_YEAR")
    a.jmp("DATE_YEAR_L")

    a.label("DATE_MONTH")
    setvar(a, "D_MONTH", 1)
    a.label("DATE_MONTH_L")
    a.ldvar("R10", "D_MONTH")
    a.dec("R10")
    a.li("R26", "D_MONTHS")            # after ldvar (uses R26)
    a.emit("ADD R10,R26")
    a.emit("LOAD R26,R10")
    a.stvar("R10", "D_MLEN")
    cmpvar_imm(a, "D_MONTH", 2)
    a.jnz_far("DATE_MONTH_CMP")
    a.ldvar("R10", "D_YEAR")
    a.call("DATE_LEAP")
    a.tst("R11")
    a.jz_far("DATE_MONTH_CMP")
    incvar(a, "D_MLEN")                # leap February
    a.label("DATE_MONTH_CMP")
    cmpvar_var(a, "D_DAYS", "D_MLEN")
    a.jc_far("DATE_PRINT")             # days < month length
    a.ldvar("R10", "D_DAYS")
    a.ldvar("R11", "D_MLEN")
    subr(a, "R10", "R11", "R10")
    a.stvar("R10", "D_DAYS")
    incvar(a, "D_MONTH")
    a.jmp("DATE_MONTH_L")

    a.label("DATE_PRINT")
    a.ldvar("R10", "D_DAYS")
    a.inc("R10")
    a.stvar("R10", "D_DAY")
    a.ldvar("R10", "D_YEAR")
    a.call("PRINT_DEC")
    puts(a, "D_DASH")
    a.ldvar("R10", "D_MONTH")
    a.call("PRINT_PAD2")
    puts(a, "D_DASH")
    a.ldvar("R10", "D_DAY")
    a.call("PRINT_PAD2")
    puts(a, "D_SPACE")
    a.ldvar("R10", "D_HOUR")
    a.call("PRINT_PAD2")
    puts(a, "D_COLON")
    a.ldvar("R10", "D_MIN")
    a.call("PRINT_PAD2")
    puts(a, "D_COLON")
    a.ldvar("R10", "D_SEC_LO")         # seconds remainder, hi = 0
    a.call("PRINT_PAD2")
    puts(a, "D_UTC")
    exitc(a, 0)

    a.raw()
    a.comment("DATE_GE: R10 = imm -> R11 = 1 if D_SEC >= imm")
    a.comment("(imm fits 16 bits; hi word means >= 65536).")
    a.label("DATE_GE")
    a.mov("R10", "R12")                # cmpvar_imm clobbers R10
    cmpvar_imm(a, "D_SEC_HI", 0)
    a.jnz_far("DATE_GE_YES")
    a.ldvar("R11", "D_SEC_LO")
    a.cmpr("R11", "R12")
    a.jc_far("DATE_GE_NO")
    a.label("DATE_GE_YES")
    a.li("R11", 1)
    a.ret()
    a.label("DATE_GE_NO")
    a.li("R11", 0)
    a.ret()

    a.raw()
    a.comment("DATE_SUB32: D_SEC -= R10 (16-bit imm, borrow).")
    a.label("DATE_SUB32")
    a.ldvar("R11", "D_SEC_LO")
    a.cmpr("R11", "R10")
    a.jc_far("DATE_SUB32_BORROW")
    subr(a, "R11", "R10", "R11")
    a.stvar("R11", "D_SEC_LO")
    a.ret()
    a.label("DATE_SUB32_BORROW")
    subr(a, "R11", "R10", "R11")
    a.stvar("R11", "D_SEC_LO")
    decvar(a, "D_SEC_HI")
    a.ret()

    a.raw()
    a.comment("DATE_LEAP: R10 = year -> R11 = 1 if leap year")
    a.comment("(divisible by 4, not by 100 unless by 400).")
    a.label("DATE_LEAP")
    a.push("R30")
    a.push("R20")
    a.mov("R10", "R20")
    a.li("R11", 4)
    a.call("DIVMOD")
    a.tst("R13")
    a.jnz_far("DATE_LEAP_NO")
    a.mov("R20", "R10")
    a.li("R11", 100)
    a.call("DIVMOD")
    a.tst("R13")
    a.jnz_far("DATE_LEAP_YES")
    a.mov("R20", "R10")
    a.li("R11", 400)
    a.call("DIVMOD")
    a.tst("R13")
    a.jnz_far("DATE_LEAP_NO")
    a.label("DATE_LEAP_YES")
    a.li("R11", 1)
    a.jmp("DATE_LEAP_OUT")
    a.label("DATE_LEAP_NO")
    a.li("R11", 0)
    a.label("DATE_LEAP_OUT")
    a.pop("R20")
    a.pop("R30")
    a.ret()
    return p


def prog_whoami():
    p = Prog("whoami", "print user name for getuid: root or jeff")
    a, d = p.a, p.d
    d.string("D_ROOT", "root\n")
    d.string("D_JEFF", "jeff\n")
    p.need("PUTS")
    a.sys(24, "getuid()")
    a.tst("R1")
    a.jnz_far("WHOAMI_JEFF")
    puts(a, "D_ROOT")
    exitc(a, 0)
    a.label("WHOAMI_JEFF")
    puts(a, "D_JEFF")
    exitc(a, 0)
    return p


def prog_chmod():
    p = Prog("chmod", "change file mode: chmod octal file ...")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: chmod octal file ...\n")
    d.string("D_CHMOD_PREFIX", "chmod: ")
    d.string("D_CANNOT", ": cannot chmod\n")
    for v in ("D_I", "D_MODE", "D_STATUS"):
        d.var(v, 0)
    p.need("ARG", "LDB", "EPUTS", "PARSE_OCT")
    cmpvar_imm(a, "D_ARGC", 3)
    a.jnc_far("CHMOD_PARSE")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    a.label("CHMOD_PARSE")
    arg_to(a, 1, "R20")
    a.mov("R20", "R10")
    a.call("PARSE_OCT")                # R11 mode, R12 end, R13 n
    a.tst("R13")
    a.jz_far("CHMOD_USAGE")
    a.stvar("R11", "D_MODE")
    a.mov("R12", "R10")
    a.call("LDB")
    a.tst("R11")
    a.jnz_far("CHMOD_USAGE")           # junk after octal digits
    cmpvar_imm(a, "D_MODE", 4096)
    a.jnc_far("CHMOD_USAGE")           # beyond 07777 octal
    setvar(a, "D_STATUS", 0)
    setvar(a, "D_I", 2)
    a.label("CHMOD_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("CHMOD_EXIT")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R2")
    a.ldvar("R3", "D_MODE")
    a.sys(15, "chmod(file, mode)")
    check_err(a, "CHMOD_ERR")
    a.jmp("CHMOD_NEXT")
    a.label("CHMOD_ERR")
    eputs(a, "D_CHMOD_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    setvar(a, "D_STATUS", 1)
    a.label("CHMOD_NEXT")
    incvar(a, "D_I")
    a.jmp("CHMOD_L")
    a.label("CHMOD_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")
    a.label("CHMOD_USAGE")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    return p


def prog_touch():
    p = Prog("touch", "create files if absent, else update mtime "
             "by rewriting the first byte")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: touch file ...\n")
    d.string("D_TOUCH_PREFIX", "touch: ")
    d.string("D_CANNOT", ": cannot touch\n")
    for v in ("D_I", "D_STATUS", "D_FD"):
        d.var(v, 0)
    p.reserve("D_STATBUF", 8, "stat buffer")
    p.reserve("D_TOUCHBUF", 1, "one byte")
    p.need("ARG", "EPUTS")
    a.comment("No utime syscall in SPEC.  Absent or empty file:")
    a.comment("creat (truncating an empty file changes nothing).")
    a.comment("Non-empty: read byte 0, seek back, write it back,")
    a.comment("which updates mtime without changing content.")
    cmpvar_imm(a, "D_ARGC", 2)
    a.jnc_far("TOUCH_GO")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    a.label("TOUCH_GO")
    setvar(a, "D_STATUS", 0)
    setvar(a, "D_I", 1)
    a.label("TOUCH_L")
    cmpvar_var(a, "D_I", "D_ARGC")
    a.jnc_far("TOUCH_EXIT")
    argvar_to(a, "D_I", "R20")
    a.mov("R20", "R2")
    a.li_bp("R3", "D_STATBUF")
    a.sys(18, "stat(file, buf)")
    check_err(a, "TOUCH_CREAT")
    stat_word(a, 3, "R10")             # size low
    stat_word(a, 4, "R11")             # size high
    a.emit("OR R11,R10")
    a.tst("R10")
    a.jz_far("TOUCH_CREAT")            # empty file
    a.mov("R20", "R2")
    a.li("R3", 2)                      # read/write
    a.sys(5, "open(file, 2)")
    check_err(a, "TOUCH_ERR")
    a.stvar("R1", "D_FD")
    a.mov("R1", "R2")
    a.li_bp("R3", "D_TOUCHBUF")
    a.li("R4", 1)
    a.sys(3, "read(fd, &byte, 1)")
    check_err(a, "TOUCH_CLOSE_ERR")
    a.tst("R1")
    a.jz_far("TOUCH_CLOSE_CREAT")      # raced to empty
    a.ldvar("R2", "D_FD")
    a.li("R3", 0)
    a.li("R4", 0)
    a.sys(19, "lseek(fd, 0, 0)")
    a.ldvar("R2", "D_FD")
    a.li_bp("R3", "D_TOUCHBUF")
    a.li("R4", 1)
    a.sys(4, "write(fd, &byte, 1) updates mtime")
    check_err(a, "TOUCH_CLOSE_ERR")
    a.ldvar("R2", "D_FD")
    a.sys(6, "close(fd)")
    a.jmp("TOUCH_NEXT")
    a.label("TOUCH_CLOSE_CREAT")
    a.ldvar("R2", "D_FD")
    a.sys(6, "close(fd)")
    a.jmp("TOUCH_CREAT")
    a.label("TOUCH_CLOSE_ERR")
    a.ldvar("R2", "D_FD")
    a.sys(6, "close(fd)")
    a.jmp("TOUCH_ERR")
    a.label("TOUCH_CREAT")
    a.mov("R20", "R2")
    a.li("R3", 438)                    # 0666 octal
    a.sys(8, "creat(file, 0666)")
    check_err(a, "TOUCH_ERR")
    a.mov("R1", "R2")
    a.sys(6, "close(fd)")
    a.jmp("TOUCH_NEXT")
    a.label("TOUCH_ERR")
    eputs(a, "D_TOUCH_PREFIX")
    a.mov("R20", "R10")
    a.call("EPUTS")
    eputs(a, "D_CANNOT")
    setvar(a, "D_STATUS", 1)
    a.label("TOUCH_NEXT")
    incvar(a, "D_I")
    a.jmp("TOUCH_L")
    a.label("TOUCH_EXIT")
    a.ldvar("R10", "D_STATUS")
    a.call("EXIT")
    return p


def prog_sleep():
    p = Prog("sleep", "sleep for N seconds")
    a, d = p.a, p.d
    d.string("D_USAGE", "usage: sleep seconds\n")
    d.var("D_SECS", 0)
    p.need("ARG", "LDB", "EPUTS", "PARSE_DEC")
    cmpvar_imm(a, "D_ARGC", 2)
    a.jz_far("SLEEP_PARSE")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    a.label("SLEEP_PARSE")
    arg_to(a, 1, "R20")
    a.mov("R20", "R10")
    a.call("LDB")
    a.cmpi("R11", 48)
    a.jc_far("SLEEP_USAGE")
    a.cmpi("R11", 58)
    a.jnc_far("SLEEP_USAGE")
    a.mov("R20", "R10")
    a.call("PARSE_DEC")
    a.tst("R13")
    a.jz_far("SLEEP_USAGE")
    a.stvar("R11", "D_SECS")
    a.mov("R12", "R10")
    a.call("LDB")
    a.tst("R11")
    a.jnz_far("SLEEP_USAGE")
    a.ldvar("R2", "D_SECS")
    a.sys(35, "sleep(seconds)")
    exitc(a, 0)
    a.label("SLEEP_USAGE")
    eputs(a, "D_USAGE")
    exitc(a, 1)
    return p


def prog_true():
    p = Prog("true", "exit 0")
    exitc(p.a, 0)
    return p


def prog_false():
    p = Prog("false", "exit 1")
    exitc(p.a, 1)
    return p


PROGRAMS = [prog_init, prog_sh, prog_ls, prog_cat, prog_echo,
            prog_pwd, prog_mkdir, prog_rm, prog_cp, prog_mv,
            prog_wc, prog_grep, prog_head, prog_ps, prog_kill,
            prog_date, prog_whoami, prog_chmod, prog_ln,
            prog_touch, prog_sleep, prog_true, prog_false]


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    rows = []
    for make in PROGRAMS:
        prog = make()
        source, binary, stats = prog.build()
        bin_path = os.path.join(OUTDIR, prog.name)
        asm_path = bin_path + ".f00"
        with open(bin_path, "wb") as f:
            f.write(binary)
        with open(asm_path, "w") as f:
            f.write(source)
        # Verify by parsing the files back: magic, sizes, and
        # that the .f00 source re-assembles to the same words.
        with open(bin_path, "rb") as f:
            data = f.read()
        magic, code_w, data_w, bss_w, entry, res1, res2 = \
            struct.unpack("<4sHHHHHH", data[:16])
        assert magic == b"F00X", prog.name
        assert entry == 0 and res1 == 0 and res2 == 0, prog.name
        assert len(data) == 16 + 2 * (code_w + data_w), prog.name
        assert (code_w, data_w, bss_w) == (stats["code"],
                                           stats["data"],
                                           stats["bss"]), prog.name
        assert code_w <= MAX_WORDS and data_w + bss_w <= MAX_WORDS
        with open(asm_path) as f:
            imem, dmem, symbols = assemble(f.read())
        assert symbols["START"] == 0, prog.name
        words = struct.unpack("<%dH" % (code_w + data_w),
                              data[16:])
        assert [imem[i] for i in range(code_w)] == \
            list(words[:code_w]), prog.name
        assert [dmem[i] for i in range(data_w)] == \
            list(words[code_w:]), prog.name
        rows.append(stats)
    print("%-8s %6s %6s %6s %8s" % ("program", "code", "data",
                                     "bss", "file"))
    for r in rows:
        print("%-8s %6d %6d %6d %8d" % (r["name"], r["code"],
                                         r["data"], r["bss"],
                                         r["file"]))
    print("%d programs, all F00X binaries verified against their "
          ".f00 sources; code and data+bss each < %d words "
          "(16 pages)" % (len(rows), MAX_WORDS))


if __name__ == "__main__":
    main()
