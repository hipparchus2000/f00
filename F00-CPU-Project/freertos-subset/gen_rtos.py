#!/usr/bin/env python3
"""Generate rtos.f00: a FreeRTOS-*style* preemptive RTOS subset for F00.

IMPORTANT HONESTY BOUNDARY: this is NOT FreeRTOS.  No FreeRTOS source
code is used, ported or translated.  There is no C compiler for the
F00 (see unix/README.md), so the actual FreeRTOS kernel (tasks.c /
queue.c / list.c in C) cannot be compiled for this CPU today.  This
is a from-scratch F00 assembly kernel implementing the same core
semantics a minimal FreeRTOS configuration provides -- fixed-priority
preemptive scheduling with round-robin time slicing, tick delays,
blocking queues, counting/binary semaphores and mutexes with priority
inheritance -- so the behaviour can be run and measured on the F00
simulator, and so a future real port has a measured size baseline.
See README.md in this directory for the full assessment (actual
FreeRTOS port, BSD TCP/IP stack, DOS-on-top).

House style follows dos/gen_dos.py and unix/gen_kernel.py: helper
macros in Python, generated .f00 checked in, rerunning this script
must reproduce it byte for byte.

Register / ABI convention (tasks and kernel):
    R1, R2, R3   API arguments; R1 result (R2 = received value)
    R4-R24       task locals, preserved across preemption;
                 caller-saved across API calls (API clobbers them)
    R25-R27      macro scratch; preserved across preemption,
                 never live across an API call
    R28          software stack pointer, grows up (as in the DOS)
    R29          KERNEL RESERVED: tasks must never use R29.  The
                 trap/resume path needs one scratch register that
                 is not part of task context.
    R30          return address        R31  call-target scratch
    Calls: LOADIMM R30,ret / LOADIMM R31,target / JUMPABS R31.
    A routine that itself makes a call pushes R30 on entry.

ISA reminders (destination is operand2):
    LOAD Ra,Rb   Rb = Mem[Ra]        STORE Ra,Rb  Mem[Rb] = Ra
    ADD  Ra,Rb   Rb = Ra + Rb        SUB   Ra,Rb  Rb = Ra - Rb
    SUB sets C on borrow (Ra < Rb) and Z on equality.
    LOADIMM/MOVE/LOAD/STORE/jumps/SUPERSWAP do not affect flags.
    ADD/SUB set C,Z,V.  AND/OR/NOT set Z only (C,V preserved).

The flag problem, and the solution used here:
    The USR flag register (C/Z/V) cannot be read or written by any
    instruction (SUPERSWAP reaches SR0-SR4 only; the VHDL ISM has
    ENABLE_USR_TO_BUS/FROM_BUS signals but they are tied off/open).
    A naive preemptive kernel would corrupt a task interrupted
    between e.g. SUB and JUMPRIMMZ.  This kernel instead captures
    C/Z/V at trap entry with an 8-way branch tree of JUMPRIMMC/Z/O
    before any flag-modifying instruction executes, and restores
    them on resume by synthesising C,V with one ADD/SUB and then
    fixing Z with an AND (which preserves C,V), reloading scratch
    registers from memory afterwards (LOAD leaves flags alone).
    The demo flag task verifies all eight C/Z/V combinations
    survive tick preemption.  A future ISA revision should expose
    USR via SUPERSWAP SR5; that would delete ~90 words here.

Memory layout (unified memory; everything below 0x2000, so the
image fits the Tang Nano 9K 16K-word BSRAM window -- but the Tang
design has no periodic timer IRQ yet, only the user button, so on
hardware this needs a small timer added to the VHDL; in the
simulator the test harness injects the tick):
    0x0000-0x0FFF  kernel + demo code (generator asserts the fit)
    0x1000         kernel variables / cells
    0x1100         TCBs, 8 tasks x 16 words
    0x1200         queues, 4 x 24 words (8 header + 16 buffer)
    0x1280         semaphores, 4 x 4 words
    0x1290         mutexes, 2 x 4 words
    0x1400         task stacks, 8 x 256 words (canary at base)
    0x1C00         demo variables
    0x7FFF         UART (store = transmit)
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))

UART = 0x7FFF
VARS = 0x1000
CURTASK, TICK, SWITCHES, STARTED = VARS + 0, VARS + 1, VARS + 2, VARS + 3
FAULTS, INHERITED, CURFLAGS = VARS + 4, VARS + 5, VARS + 6
DELAYED = VARS + 15       # tasks with a wake tick (delay/timeout)
CELL25, CELL26, CELL27, CELLPC, CAUSE = (VARS + 7, VARS + 8, VARS + 9,
                                         VARS + 10, VARS + 11)
CELL10 = VARS + 20  # CELL10..CELL14: task R10-R14 saved at trap entry
TRAPSTACK = VARS + 32
TCBS, QUEUES, SEMS, MUTEXES, STACKS, DEMO = (0x1100, 0x1200, 0x1280,
                                             0x1290, 0x1400, 0x1C00)
DONE, FLAGOK, SEMOK, TIMEOUTOK = DEMO, DEMO + 1, DEMO + 2, DEMO + 3
RRA, RRB, CONSUMED = DEMO + 4, DEMO + 5, DEMO + 6

MAXTASKS, STACK_WORDS, CANARY, FILL = 8, 256, 0xCAFE, 0x5A5A
F_SP, F_PRIO, F_BASE, F_STATE = 0, 1, 2, 3
F_WAKE, F_OBJ, F_KIND, F_TX = 4, 5, 6, 7
F_RESULT, F_STACK, F_ENTRY, F_ARG = 8, 9, 10, 11
F_CRIT, F_TIMEOUT = 12, 13
ST_UNUSED, ST_READY, ST_BLOCKED = 0, 1, 2
WK_NONE, WK_DELAY, WK_QSEND, WK_QRECV, WK_SEM, WK_MUTEX = range(6)
Q_LEN, Q_HEAD, Q_TAIL, Q_COUNT, Q_BUF = 0, 1, 2, 3, 8
S_COUNT, S_MAX, M_OWNER = 0, 1, 0
REQ_BLOCK, REQ_YIELD, REQ_EXIT = 1, 2, 3
SR_SUPER_IE, SR_SUPER = 0x14, 0x10


class Asm:
    """Emitter with far-branch/call resolution (cf. dos/gen_dos.py).

    Conditional jumps reach +-512 words; branches/calls are markers
    resolved to the near form when in range, else a far trampoline
    through R31 (never live across a branch in generated code).
    Sizing starts far and only shrinks, reaching a fixed point.
    """

    def __init__(self):
        self.items = []
        self._uniq = 0

    def uniq(self, prefix):
        self._uniq += 1
        return "%s_%d" % (prefix, self._uniq)

    def raw(self, text=""):
        self.items.append(("raw", text))

    def comment(self, text):
        for line in text.splitlines():
            self.items.append(("raw", "; " + line if line else ";"))

    def emit(self, instr, comment=None):
        line = "        " + instr
        if comment:
            line = "%-36s; %s" % (line, comment)
        self.items.append(("raw", line))

    def label(self, name, comment=None):
        line = name + ":"
        if comment:
            line = "%-36s; %s" % (line, comment)
        self.items.append(("raw", line))

    def jmp(self, target):
        self.items.append(("jmp", target))

    def cond(self, op, target):
        self.items.append(("cond", op, target))

    def jz(self, t):
        self.cond("JUMPRIMMZ", t)

    def jc(self, t):
        self.cond("JUMPRIMMC", t)

    def jo(self, t):
        self.cond("JUMPRIMMO", t)

    def jnz(self, t):
        skip = self.uniq("SKIP")
        self.jz(skip)
        self.jmp(t)
        self.label(skip)

    def jnc(self, t):
        skip = self.uniq("SKIP")
        self.jc(skip)
        self.jmp(t)
        self.label(skip)

    def call(self, target):
        self.items.append(("call", target))

    def ret(self):
        self.emit("JUMPABS R30")

    # ---- macros; clobber R26/R27 unless stated -----------------------
    def li(self, reg, value, comment=None):
        self.emit("LOADIMM %s,%s" % (reg, value), comment)

    def mov(self, src, dst):
        if src != dst:
            self.emit("MOVE %s,%s" % (src, dst))

    def inc(self, reg):
        assert reg not in ("R26", "R27")
        self.li("R26", 1)
        self.emit("ADD R26,%s" % reg)

    def dec(self, reg):
        assert reg not in ("R26", "R27")
        self.li("R26", 1)
        self.emit("SUB %s,R26" % reg)
        self.mov("R26", reg)

    def addi(self, reg, n):
        assert reg not in ("R26", "R27")
        self.li("R26", n)
        self.emit("ADD R26,%s" % reg)

    def cmpi(self, reg, n):
        """Z iff reg==n, C iff reg<n.  reg preserved."""
        assert reg != "R26"
        self.li("R26", n)
        self.emit("SUB %s,R26" % reg)

    def cmpr(self, ra, rb):
        """Z iff ra==rb, C iff ra<rb.  Both preserved."""
        assert ra not in ("R26", "R27") and rb not in ("R26", "R27")
        self.mov(rb, "R27")
        self.emit("SUB %s,R27" % ra)

    def load_cell(self, addr, dst):
        assert dst not in ("R26", "R27")
        self.li("R26", addr)
        self.emit("LOAD R26,%s" % dst)

    def store_cell(self, src, addr):
        assert src not in ("R26", "R27")
        self.li("R26", addr)
        self.emit("STORE %s,R26" % src)

    def load_field(self, base, off, dst):
        assert dst not in ("R26", "R27") and dst != base
        self.mov(base, "R27")
        if off:
            self.li("R26", off)
            self.emit("ADD R26,R27")
        self.emit("LOAD R27,%s" % dst)

    def store_field(self, src, base, off):
        assert src not in ("R26", "R27")
        self.mov(base, "R27")
        if off:
            self.li("R26", off)
            self.emit("ADD R26,R27")
        self.emit("STORE %s,R27" % src)

    def push(self, reg):
        assert reg != "R26"
        self.emit("STORE %s,R28" % reg)
        self.inc("R28")

    def pop(self, reg):
        assert reg != "R26"
        self.dec("R28")
        self.emit("LOAD R28,%s" % reg)

    def tcb_ptr(self, id_reg, dst):
        assert dst not in ("R26", "R27")
        self.mov(id_reg, dst)
        for _ in range(4):
            self.emit("SHIFTL %s,%s" % (dst, dst))
        self.li("R26", TCBS)
        self.emit("ADD R26,%s" % dst)

    def putc_imm(self, ch):
        self.li("R26", UART)
        self.li("R27", ord(ch))
        self.emit("STORE R27,R26")

    def putc_reg(self, reg):
        assert reg not in ("R26", "R27")
        self.li("R26", UART)
        self.emit("STORE %s,R26" % reg)

    # ---- sizing / rendering ------------------------------------------
    @staticmethod
    def _raw_words(text):
        if not text or text.startswith(";"):
            return 0
        if text.startswith("        "):
            instr = text.strip().split(";")[0].strip()
            return (2 if instr.startswith("LOADIMM") else 1) if instr else 0
        rest = text.split(":", 1)[1].strip() if ":" in text else ""
        if rest and not rest.startswith(";"):
            return 2 if rest.startswith("LOADIMM") else 1
        return 0

    def _layout(self, near):
        addr, pc = {}, 0
        for it in self.items:
            if it[0] == "raw":
                text = it[1]
                if text and not text.startswith(";") and \
                        not text.startswith(" "):
                    addr[text.split(":")[0].strip()] = pc
                pc += self._raw_words(text)
            elif it[0] == "jmp":
                pc += 1 if near.get(id(it)) else 3
            elif it[0] == "cond":
                pc += 1 if near.get(id(it)) else 5
            elif it[0] == "call":
                pc += 5
        return addr, pc

    def render(self):
        near = {}
        for _ in range(30):
            addr, _ = self._layout(near)
            changed, pc = False, 0
            for it in self.items:
                if it[0] == "raw":
                    pc += self._raw_words(it[1])
                elif it[0] in ("jmp", "cond"):
                    size = 1 if near.get(id(it)) else \
                        (3 if it[0] == "jmp" else 5)
                    if not near.get(id(it)) and it[-1] in addr and \
                            -512 <= addr[it[-1]] - pc <= 511:
                        near[id(it)] = True
                        changed = True
                        size = 1
                    pc += size
                elif it[0] == "call":
                    pc += 5
            if not changed:
                break
        addr, total = self._layout(near)
        out = []
        for it in self.items:
            if it[0] == "raw":
                out.append(it[1])
            elif it[0] == "jmp":
                if near.get(id(it)):
                    out.append("        JUMPRIMM %s" % it[1])
                else:
                    out.append("        LOADIMM R31,%s" % it[1])
                    out.append("        JUMPABS R31")
            elif it[0] == "cond":
                if near.get(id(it)):
                    out.append("        %s %s" % (it[1], it[2]))
                else:
                    out.append("        %s 2" % it[1])
                    out.append("        JUMPRIMM 4")  # skip LOADIMM(2)+JUMPABS
                    out.append("        LOADIMM R31,%s" % it[2])
                    out.append("        JUMPABS R31")
            elif it[0] == "call":
                ret = self.uniq("RET")
                out.append("        LOADIMM R30,%s" % ret)
                out.append("        LOADIMM R31,%s" % it[1])
                out.append("        JUMPABS R31")
                out.append(ret + ":")
        return "\n".join(out) + "\n", total, addr


def build():
    a = Asm()
    a.comment("rtos.f00 -- GENERATED by gen_rtos.py; do not edit.\n"
              "FreeRTOS-style RTOS subset for F00.  NOT FreeRTOS:\n"
              "no FreeRTOS source is used (no F00 C compiler exists\n"
              "to compile it).  See README.md in this directory.")
    a.raw("CODEORG 0")

    # ================================================================
    # Boot
    # ================================================================
    a.label("BOOT")
    a.li("R1", TRAPSTACK)
    a.emit("SUPERSWAP SR1,R1", "trap stack pointer")
    a.li("R1", "TRAP_ENTRY")
    a.emit("SUPERSWAP SR2,R1", "trap vector")
    a.li("R1", SR_SUPER)
    a.emit("SUPERSWAP SR0,R1", "supervisor, IE off until start")
    a.li("R10", VARS)
    a.li("R11", 0x1300)
    a.label("BOOT_ZERO")
    a.li("R12", 0)
    a.emit("STORE R12,R10")
    a.inc("R10")
    a.cmpr("R10", "R11")
    a.jc("BOOT_ZERO")
    a.li("R10", DEMO)
    a.li("R11", DEMO + 16)
    a.label("BOOT_ZERO2")
    a.li("R12", 0)
    a.emit("STORE R12,R10")
    a.inc("R10")
    a.cmpr("R10", "R11")
    a.jc("BOOT_ZERO2")
    for ch in "F00RTOS subset (not FreeRTOS)\n":
        a.putc_imm(ch)
    a.li("R1", 0)                 # queue 0, length 8
    a.li("R2", 8)
    a.call("RTOS_QUEUE_INIT")
    a.li("R1", 0)                 # semaphore 0, binary, empty
    a.li("R2", 0)
    a.li("R3", 1)
    a.call("RTOS_SEM_INIT")
    for entry, prio in (("TASK_CONSUMER", 4), ("TASK_PRODUCER", 3),
                        ("TASK_SEMWAITER", 2), ("TASK_RRA", 2),
                        ("TASK_RRB", 2), ("TASK_FLAG", 1)):
        a.li("R1", entry)
        a.li("R2", prio)
        a.li("R3", 0)
        a.call("RTOS_CREATE")
    a.call("RTOS_START")          # never returns
    a.label("BOOT_HALT")
    a.emit("MOVE R0,R0")
    a.jmp("BOOT_HALT")

    # ================================================================
    # Trap entry: flag-capture branch tree first (no flag-modifying
    # instruction before it; only R29, kernel-reserved, is used).
    # Leaves jump to SAVE0..SAVE7 with bits known as an immediate.
    # ================================================================
    a.comment("---- trap entry: capture C/Z/V before anything ----")
    a.label("TRAP_ENTRY")
    a.emit("JUMPRIMMC FC1")
    a.emit("JUMPRIMMZ FZ1")
    a.emit("JUMPRIMMO SAVE4")
    a.jmp("SAVE0")
    a.label("FZ1")
    a.emit("JUMPRIMMO SAVE6")
    a.jmp("SAVE2")
    a.label("FC1")
    a.emit("JUMPRIMMZ FZ2")
    a.emit("JUMPRIMMO SAVE5")
    a.jmp("SAVE1")
    a.label("FZ2")
    a.emit("JUMPRIMMO SAVE7")
    a.jmp("SAVE3")
    for bits in range(8):
        a.label("SAVE%d" % bits)
        for reg in range(10, 15):
            a.li("R29", CELL10 + reg - 10)
            a.emit("STORE R%d,R29" % reg)
        a.li("R29", CELL25)
        a.emit("STORE R25,R29")
        a.li("R29", CELL26)
        a.emit("STORE R26,R29")
        a.li("R29", CELL27)
        a.emit("STORE R27,R29")
        a.li("R29", bits)
        a.li("R26", CURFLAGS)
        a.emit("STORE R29,R26")
        a.jmp("SAVE_COMMON")
    a.comment("---- save cause + return PC; resume-tail re-entry ----")
    a.label("SAVE_COMMON")
    # cause: read SR0 (swap out and back; R25/R26/R27 already saved)
    # swap SR0 with SR_SUPER: reading it must not clear the
    # supervisor bit (a swap with 0 would drop to user mode and
    # the next SUPERSWAP would trap as illegal)
    a.li("R29", SR_SUPER)
    a.emit("SUPERSWAP SR0,R29", "R29 = old SR0, SR0 = super/IE-off")
    a.li("R26", CAUSE)
    a.emit("STORE R29,R26")
    # return PC: SR1 was incremented past the pushed PC
    a.li("R29", 0)
    a.emit("SUPERSWAP SR1,R29", "R29 = SR1")
    a.li("R26", TRAPSTACK)
    a.emit("SUPERSWAP SR1,R26", "SR1 reset for next trap")
    a.dec("R29")                  # R29 = &pushed PC (clobbers R26)
    a.emit("LOAD R29,R25", "R25 = return PC")
    # If the tick landed in a resume tail (IE already on, task
    # context fully restored, only the final jump outstanding),
    # CELLPC still holds the task PC and CURFLAGS/CELL25-27 were
    # just overwritten with identical values: re-run flag
    # synthesis + tail (SAVE_COMMON clobbers R25-R27 and flags,
    # so re-entry goes through the flag leaf, which reloads
    # R25-R27 from cells).  Check before CELLPC is overwritten.
    a.cmpi("R25", "RESUME_TAIL_IE")
    a.jc("PC_NOT_TAIL1")
    a.cmpi("R25", "RESUME_TAIL_IE_END")
    a.jc("RESUME_FLAG_IE")
    a.label("PC_NOT_TAIL1")
    a.cmpi("R25", "RESUME_TAIL_NOIE")
    a.jc("PC_NOT_TAIL2")
    a.cmpi("R25", "RESUME_TAIL_NOIE_END")
    a.jc("RESUME_FLAG_NOIE")
    a.label("PC_NOT_TAIL2")
    a.store_cell("R25", CELLPC)
    # ---- save frame on current task stack ----
    a.load_cell(CURTASK, "R10")
    a.tcb_ptr("R10", "R11")       # R11 = TCB ptr
    a.load_field("R11", F_STACK, "R12")
    a.load_field("R12", 0, "R13") if False else None
    a.emit("LOAD R12,R13", "canary word")
    a.cmpi("R13", CANARY)
    a.jnz("STACK_FAULT")
    a.cmpr("R28", "R12")
    a.jc("STACK_FAULT")           # SP below stack base
    a.mov("R28", "R13")
    a.addi("R13", 33)             # frame at SP+1..SP+32 (see below)
    a.mov("R12", "R14")
    a.addi("R14", STACK_WORDS)
    a.cmpr("R14", "R13")
    a.jc("STACK_FAULT")           # frame would pass stack top
    # Frame goes at SP+1, not SP: a tick can land mid-push (after
    # STORE, before SP increments) or mid-pop (after SP decrements,
    # before LOAD), when the word at SP is live.  Resume sets
    # SP = frame_base-1, restoring the exact interrupted SP.
    a.mov("R28", "R29")           # frame ptr (kernel-reserved reg)
    a.li("R26", 1)
    a.emit("ADD R26,R29")
    a.li("R26", 1)                # ptr increment, kept in R26
    for reg in range(25):         # R0..R24
        if 10 <= reg <= 14:
            a.load_cell(CELL10 + reg - 10, "R0")  # R0 already saved
            a.emit("STORE R0,R29")
            a.li("R26", 1)
        else:
            a.emit("STORE R%d,R29" % reg)
        a.emit("ADD R26,R29")
    for cell in (CELL25, CELL26, CELL27):
        a.load_cell(cell, "R0")
        a.emit("STORE R0,R29")
        a.li("R26", 1)
        a.emit("ADD R26,R29")
    a.emit("STORE R30,R29")
    a.emit("ADD R26,R29")
    a.emit("STORE R31,R29")
    a.emit("ADD R26,R29")
    a.load_cell(CELLPC, "R0")
    a.emit("STORE R0,R29")
    a.li("R26", 1)
    a.emit("ADD R26,R29")
    a.load_cell(CURFLAGS, "R0")
    a.emit("STORE R0,R29")
    a.li("R26", 1)
    a.emit("ADD R26,R29")
    a.mov("R29", "R10")
    a.store_field("R10", "R11", F_SP)   # TCB.sp = frame base + 32
    # ---- dispatch on cause ----
    a.load_cell(CAUSE, "R10")
    a.li("R26", 1)
    a.emit("AND R26,R10", "illegal bit")
    a.jnz("FAULT_HANDLER")
    a.load_cell(CAUSE, "R10")
    a.li("R26", 8)
    a.emit("AND R26,R10", "softint bit = SYSCALL")
    a.jnz("SYSCALL_HANDLER")
    a.jmp("TICK_HANDLER")         # neither bit: hardware tick IRQ
    a.label("STACK_FAULT")
    a.putc_imm("S")
    a.label("STACK_FAULT_HALT")
    a.emit("MOVE R0,R0")
    a.jmp("STACK_FAULT_HALT")

    # ================================================================
    # Tick: advance time, wake delayed / timed-out tasks, schedule.
    # ================================================================
    a.comment("---- tick handler ----")
    a.label("TICK_HANDLER")
    a.load_cell(TICK, "R10")
    a.inc("R10")
    a.store_cell("R10", TICK)
    a.load_cell(DELAYED, "R10")
    a.cmpi("R10", 0)
    a.jz("SCHEDULE")              # nobody sleeping: fast path
    a.li("R14", 0)                # id scan
    a.li("R15", TCBS)             # TCB ptr, incremented by 16
    a.label("TICK_SCAN")
    a.cmpi("R14", MAXTASKS)
    a.jnc("SCHEDULE")
    a.load_field("R15", F_STATE, "R16")
    a.cmpi("R16", ST_BLOCKED)
    a.jnz("TICK_NEXT")
    a.load_field("R15", F_TIMEOUT, "R16")
    a.cmpi("R16", 0)
    a.jz("TICK_NEXT")
    a.load_field("R15", F_WAKE, "R16")
    a.load_cell(TICK, "R17")
    a.mov("R16", "R27")
    a.emit("SUB R17,R27", "R27 = tick - wake")
    a.li("R26", 0x8000)
    a.emit("AND R26,R27", "sign bit: not due yet if set")
    a.jnz("TICK_NEXT")
    a.load_field("R15", F_KIND, "R16")
    a.cmpi("R16", WK_DELAY)
    a.jz("TICK_WAKE_DELAY")
    a.li("R11", 0)
    a.jmp("TICK_WAKE")
    a.label("TICK_WAKE_DELAY")
    a.li("R11", 1)
    a.label("TICK_WAKE")
    a.mov("R14", "R10")
    a.li("R12", 0)
    a.push("R14") if False else None
    # WAKE_TASK clobbers R14-R17: save scan state in R20/R21
    # (kernel context: R20/R21 are the outgoing task's, already
    # saved in its frame, so they are free scratch here)
    a.mov("R14", "R20")
    a.mov("R15", "R21")
    a.call("WAKE_TASK")
    a.mov("R20", "R14")
    a.mov("R21", "R15")
    a.label("TICK_NEXT")
    a.inc("R14")
    a.addi("R15", 16)
    a.jmp("TICK_SCAN")

    # ================================================================
    # SYSCALL: R1 = request (task registers still intact).
    # ================================================================
    a.comment("---- syscall handler ----")
    a.label("SYSCALL_HANDLER")
    a.cmpi("R1", REQ_EXIT)
    a.jz("SYSCALL_EXIT")
    a.jmp("SCHEDULE")             # BLOCK (TCB already set) or YIELD
    a.label("SYSCALL_EXIT")
    a.load_cell(CURTASK, "R10")
    a.cmpi("R10", 0)
    a.jz("FAULT_HALT")            # idle must never exit
    a.tcb_ptr("R10", "R11")
    a.li("R12", ST_UNUSED)
    a.store_field("R12", "R11", F_STATE)
    a.jmp("SCHEDULE")

    a.comment("---- illegal instruction / MMU fault: kill task ----")
    a.label("FAULT_HANDLER")
    a.load_cell(FAULTS, "R10")
    a.inc("R10")
    a.store_cell("R10", FAULTS)
    a.putc_imm("!")
    a.load_cell(CURTASK, "R10")
    a.cmpi("R10", 0)
    a.jz("FAULT_HALT")
    a.tcb_ptr("R10", "R11")
    a.li("R12", ST_UNUSED)
    a.store_field("R12", "R11", F_STATE)
    a.jmp("SCHEDULE")
    a.label("FAULT_HALT")
    a.emit("MOVE R0,R0")
    a.jmp("FAULT_HALT")

    # ================================================================
    # Schedule: highest-priority ready task; round-robin among
    # equals by scanning circularly from current+1.
    # ================================================================
    a.comment("---- scheduler ----")
    a.label("SCHEDULE")
    # Single circular pass from current+1: strictly greater
    # priority replaces the best, equal priority keeps the
    # earlier task in circular order (round-robin among equals).
    a.load_cell(CURTASK, "R14")
    a.inc("R14")
    a.li("R26", MAXTASKS - 1)
    a.emit("AND R26,R14", "start id = (current+1) mod 8")
    a.tcb_ptr("R14", "R15")
    a.li("R16", 0)                # scanned count
    a.li("R17", 0)                # best priority
    a.li("R18", 0xFFFF)           # best id (-1 = none yet)
    a.label("SCHED_SCAN")
    a.cmpi("R16", MAXTASKS)
    a.jnc("SCHED_DONE")
    a.load_field("R15", F_STATE, "R19")
    a.cmpi("R19", ST_READY)
    a.jnz("SCHED_NEXT")
    a.load_field("R15", F_PRIO, "R19")
    a.cmpi("R18", 0xFFFF)
    a.jz("SCHED_TAKE")
    a.cmpr("R17", "R19")
    a.jnc("SCHED_NEXT")           # best >= prio: keep best
    a.label("SCHED_TAKE")
    a.mov("R19", "R17")
    a.mov("R14", "R18")
    a.label("SCHED_NEXT")
    a.inc("R14")
    a.li("R26", MAXTASKS - 1)
    a.emit("AND R26,R14")
    a.addi("R15", 16)
    a.cmpi("R15", TCBS + MAXTASKS * 16)
    a.jc("SCHED_NOWRAP")
    a.li("R15", TCBS)
    a.label("SCHED_NOWRAP")
    a.inc("R16")
    a.jmp("SCHED_SCAN")
    a.label("SCHED_DONE")
    a.cmpi("R18", 0xFFFF)
    a.jz("FAULT_HALT")            # no ready task: idle is broken
    a.load_cell(CURTASK, "R17")
    a.cmpr("R18", "R17")
    a.jz("SCHED_SAME")
    a.load_cell(SWITCHES, "R17")
    a.inc("R17")
    a.store_cell("R17", SWITCHES)
    a.label("SCHED_SAME")
    a.store_cell("R18", CURTASK)
    a.jmp("RESUME")

    # ================================================================
    # Resume CURTASK: restore frame, synthesise flags, final tail.
    # IE stays off until the tail; the tail is idempotent and the
    # trap entry re-runs it if a tick lands inside it (see above).
    # ================================================================
    a.comment("---- resume ----")
    a.label("RESUME")
    a.load_cell(CURTASK, "R10")
    a.tcb_ptr("R10", "R11")
    a.load_field("R11", F_SP, "R12")
    a.mov("R12", "R13")
    a.li("R26", 32)
    a.emit("SUB R13,R26")
    a.mov("R26", "R13")           # R13 = frame base
    a.mov("R13", "R28")
    a.dec("R28")                  # task SP = frame base - 1
    # copy R25/R26/R27/PC/flags from frame to cells first
    for off, cell in ((25, CELL25), (26, CELL26), (27, CELL27),
                      (30, CELLPC), (31, CURFLAGS)):
        a.load_field("R13", off, "R14")
        a.store_cell("R14", cell)
    a.mov("R13", "R29")           # frame ptr (kernel-reserved reg)
    a.li("R26", 1)
    for reg in range(25):         # R0..R24
        a.emit("LOAD R29,R%d" % reg)
        a.emit("ADD R26,R29")
    a.li("R26", 3)                # skip R25/R26/R27 slots
    a.emit("ADD R26,R29")
    a.emit("LOAD R29,R30")
    a.li("R26", 1)
    a.emit("ADD R26,R29")
    a.emit("LOAD R29,R31")
    # SR1 reset (already reset at trap entry; harmless to repeat,
    # and needed on the RTOS_START path)
    a.li("R29", TRAPSTACK)
    a.emit("SUPERSWAP SR1,R29")
    # Choose tail by critical-section nesting.  Task registers
    # R0-R24/R30/R31 are already restored, so from here only
    # R25/R26/R27/R29 may be used (R25-R27 are reloaded from
    # cells in the flag leaf, R29 is kernel-reserved).
    a.load_cell(CURTASK, "R25")
    a.tcb_ptr("R25", "R25")
    a.mov("R25", "R27")
    a.li("R26", F_CRIT)
    a.emit("ADD R26,R27")
    a.emit("LOAD R27,R25", "crit nesting count")
    a.cmpi("R25", 0)
    a.jnz("RESUME_NOIE")
    a.load_cell(STARTED, "R25")
    a.cmpi("R25", 0)
    a.jz("RESUME_NOIE")
    a.label("RESUME_FLAG_IE")
    a.load_cell(CURFLAGS, "R25")
    for bits in range(8):
        a.cmpi("R25", bits)
        a.jz("RLEAF_IE_%d" % bits)
    a.jmp("RLEAF_IE_0")
    a.label("RESUME_NOIE")
    a.label("RESUME_FLAG_NOIE")
    a.load_cell(CURFLAGS, "R25")
    for bits in range(8):
        a.cmpi("R25", bits)
        a.jz("RLEAF_NOIE_%d" % bits)
    a.jmp("RLEAF_NOIE_0")
    # Flag leaves: synthesise C,V with ADD/SUB, fix Z with AND,
    # reload R25/R26/R27 (LOAD preserves flags), enter tail.
    # Recipes: C0V0 ADD 1+1; C1V0 SUB 0-1; C0V1 ADD 0x7FFF+1;
    #          C1V1 SUB 0x7FFF-0xFFFF.
    recipes = {0: (1, 1, "ADD"), 1: (0, 1, "SUB"),
               4: (0x7FFF, 1, "ADD"), 5: (0x7FFF, 0xFFFF, "SUB")}
    for tail in ("IE", "NOIE"):
        for bits in range(8):
            a.label("RLEAF_%s_%d" % (tail, bits))
            x, y, op = recipes[bits & 5]
            a.li("R26", x)
            a.li("R27", y)
            a.emit("%s R26,R27" % op, "set C,V")
            if bits & 2:          # Z=1
                a.li("R26", 0)
                a.emit("AND R26,R27", "Z=1, C/V preserved")
            else:                 # Z=0
                a.li("R26", 1)
                a.li("R27", 1)
                a.emit("AND R26,R27", "Z=0, C/V preserved")
            a.li("R29", CELL25)
            a.emit("LOAD R29,R25")
            a.li("R29", CELL26)
            a.emit("LOAD R29,R26")
            a.li("R29", CELL27)
            a.emit("LOAD R29,R27")
            a.jmp("RESUME_TAIL_%s" % tail)
    a.comment("---- resume tails: idempotent, flag-preserving ----")
    a.label("RESUME_TAIL_IE")
    a.li("R29", SR_SUPER_IE)
    a.emit("SUPERSWAP SR0,R29", "IE on: tick may land here")
    a.li("R29", CELLPC)
    a.emit("LOAD R29,R29", "R29 = task PC")
    a.emit("JUMPABS R29")
    a.label("RESUME_TAIL_IE_END")
    a.label("RESUME_TAIL_NOIE")
    a.li("R29", SR_SUPER)
    a.emit("SUPERSWAP SR0,R29", "IE off (critical section)")
    a.li("R29", CELLPC)
    a.emit("LOAD R29,R29")
    a.emit("JUMPABS R29")
    a.label("RESUME_TAIL_NOIE_END")

    # ================================================================
    # Kernel helpers.  Convention: arguments/results in R10-R13,
    # clobber R14-R19, preserve R20-R24 and R30 (no nested calls).
    # ================================================================
    a.comment("---- helpers ----")
    a.label("WAKE_TASK", "R10=id R11=result R12=value")
    a.tcb_ptr("R10", "R14")
    a.li("R15", ST_READY)
    a.store_field("R15", "R14", F_STATE)
    a.load_field("R14", F_TIMEOUT, "R15")
    a.cmpi("R15", 0)
    a.jz("WAKE_NO_TIMEOUT")
    a.load_cell(DELAYED, "R15")
    a.dec("R15")
    a.store_cell("R15", DELAYED)
    a.label("WAKE_NO_TIMEOUT")
    a.li("R15", WK_NONE)
    a.store_field("R15", "R14", F_KIND)
    a.li("R15", 0)
    a.store_field("R15", "R14", F_TIMEOUT)
    a.store_field("R11", "R14", F_RESULT)
    a.load_field("R14", F_SP, "R15")
    a.li("R26", 32)
    a.emit("SUB R15,R26")
    a.mov("R26", "R15")           # frame base
    a.store_field("R11", "R15", 1)   # saved R1 = result
    a.store_field("R12", "R15", 2)   # saved R2 = value
    a.ret()

    a.label("FIND_WAITER", "R10=kind R11=obj -> R12=id/-1 R13=prio")
    a.li("R12", 0xFFFF)
    a.li("R13", 0)
    a.li("R14", 0)
    a.label("FW_SCAN")
    a.cmpi("R14", MAXTASKS)
    a.jnc("FW_DONE")
    a.tcb_ptr("R14", "R15")
    a.load_field("R15", F_STATE, "R16")
    a.cmpi("R16", ST_BLOCKED)
    a.jnz("FW_NEXT")
    a.load_field("R15", F_KIND, "R16")
    a.cmpr("R16", "R10")
    a.jnz("FW_NEXT")
    a.load_field("R15", F_OBJ, "R16")
    a.cmpr("R16", "R11")
    a.jnz("FW_NEXT")
    a.load_field("R15", F_PRIO, "R16")
    a.cmpi("R12", 0xFFFF)
    a.jz("FW_TAKE")
    a.cmpr("R13", "R16")
    a.jnc("FW_NEXT")              # existing waiter prio >= this
    a.label("FW_TAKE")
    a.mov("R14", "R12")
    a.mov("R16", "R13")
    a.label("FW_NEXT")
    a.inc("R14")
    a.jmp("FW_SCAN")
    a.label("FW_DONE")
    a.ret()

    a.label("CUR_TCB", "-> R10=TCB ptr R11=id")
    a.load_cell(CURTASK, "R11")
    a.tcb_ptr("R11", "R10")
    a.ret()

    a.label("BLOCK_SELF", "R10=kind R11=obj R12=timeout R13=tx")
    # timeout: 0xFFFF = forever, else ticks (>0).  Caller holds a
    # critical section and SYSCALLs immediately after this returns.
    a.mov("R10", "R14")
    a.mov("R11", "R15")
    a.mov("R12", "R16")
    a.mov("R13", "R17")
    a.load_cell(CURTASK, "R18")
    a.tcb_ptr("R18", "R19")
    a.li("R10", ST_BLOCKED)
    a.store_field("R10", "R19", F_STATE)
    a.store_field("R14", "R19", F_KIND)
    a.store_field("R15", "R19", F_OBJ)
    a.store_field("R17", "R19", F_TX)
    a.cmpi("R16", 0xFFFF)
    a.jz("BS_FOREVER")
    a.li("R10", 1)
    a.store_field("R10", "R19", F_TIMEOUT)
    a.load_cell(DELAYED, "R10")
    a.inc("R10")
    a.store_cell("R10", DELAYED)
    a.load_cell(TICK, "R10")
    a.emit("ADD R16,R10")         # R10 = tick + timeout
    a.store_field("R10", "R19", F_WAKE)
    a.ret()
    a.label("BS_FOREVER")
    a.li("R10", 0)
    a.store_field("R10", "R19", F_TIMEOUT)
    a.ret()

    # Critical sections: nesting count in TCB; IE off while >0.
    # Resume restores IE from the count, so a blocking API call
    # made inside its own critical section resumes with IE off
    # and its crit-exit re-enables.  User critical sections must
    # not yield/block (as in FreeRTOS ports without nesting save).
    a.label("RTOS_CRIT_ENTER")
    a.li("R10", SR_SUPER)
    a.emit("SUPERSWAP SR0,R10", "IE off first")
    a.load_cell(CURTASK, "R11")
    a.tcb_ptr("R11", "R10")
    a.load_field("R10", F_CRIT, "R11")
    a.inc("R11")
    a.store_field("R11", "R10", F_CRIT)
    a.ret()

    a.label("RTOS_CRIT_EXIT")
    a.load_cell(CURTASK, "R11")
    a.tcb_ptr("R11", "R10")
    a.load_field("R10", F_CRIT, "R11")
    a.cmpi("R11", 0)
    a.jz("CE_DONE")
    a.dec("R11")
    a.store_field("R11", "R10", F_CRIT)
    a.cmpi("R11", 0)
    a.jnz("CE_DONE")
    a.load_cell(STARTED, "R11")
    a.cmpi("R11", 0)
    a.jz("CE_DONE")
    a.li("R10", SR_SUPER_IE)
    a.emit("SUPERSWAP SR0,R10", "IE back on")
    a.label("CE_DONE")
    a.ret()

    a.label("YIELD_IF_HIGHER", "R10=woken prio; yield if > current")
    a.mov("R10", "R14")
    a.load_cell(CURTASK, "R11")
    a.tcb_ptr("R11", "R10")
    a.load_field("R10", F_PRIO, "R11")
    a.cmpr("R11", "R14")
    a.jnc("YIH_DONE")             # current >= woken: no yield
    a.li("R1", REQ_YIELD)
    a.emit("SYSCALL")
    a.label("YIH_DONE")
    a.ret()

    # INIT_TCB: R10=id R11=entry R12=prio R13=arg.  Task context or
    # boot context; makes no calls, uses no stack.
    a.label("INIT_TCB")
    a.mov("R10", "R14")
    a.mov("R11", "R15")
    a.mov("R12", "R16")
    a.mov("R13", "R17")
    a.tcb_ptr("R14", "R18")
    a.li("R10", 0)
    for off in range(16):
        a.store_field("R10", "R18", off)
    a.store_field("R16", "R18", F_PRIO)
    a.store_field("R16", "R18", F_BASE)
    a.li("R10", ST_READY)
    a.store_field("R10", "R18", F_STATE)
    a.store_field("R15", "R18", F_ENTRY)
    a.store_field("R17", "R18", F_ARG)
    # stack base = STACKS + id*256
    a.mov("R14", "R19")
    for _ in range(8):
        a.emit("SHIFTL R19,R19")
    a.li("R26", STACKS)
    a.emit("ADD R26,R19")
    a.store_field("R19", "R18", F_STACK)
    # fill stack with pattern (high-water mark), canary at base
    a.mov("R19", "R10")
    a.mov("R19", "R11")
    a.addi("R11", STACK_WORDS)
    a.label("IT_FILL")
    a.li("R12", FILL)
    a.emit("STORE R12,R10")
    a.inc("R10")
    a.cmpr("R10", "R11")
    a.jc("IT_FILL")
    a.li("R12", CANARY)
    a.emit("STORE R12,R19")
    # initial frame at stack+65 (resume SP = stack+64): zeroed,
    # R1=arg, PC=entry, flags=0
    a.mov("R19", "R10")
    a.addi("R10", 65)
    a.mov("R10", "R11")
    a.li("R12", 0)
    a.li("R13", 32)
    a.label("IT_FRAME")
    a.emit("STORE R12,R11")
    a.inc("R11")
    a.dec("R13")
    a.jnz("IT_FRAME")
    a.store_field("R17", "R10", 1)
    a.store_field("R15", "R10", 30)
    a.mov("R10", "R11")
    a.addi("R11", 32)
    a.store_field("R11", "R18", F_SP)
    a.ret()

    # ================================================================
    # Public API.  Args R1-R3, result R1 (R2 for queue receive).
    # Clobbers R4-R27; preserves R28 stack discipline and R30.
    # Timeout convention: 0 = poll, 0xFFFF = wait forever, else
    # ticks.  Blocking calls return 1 on success, 0 on timeout.
    # ================================================================
    a.comment("---- API ----")
    a.label("RTOS_CREATE", "R1=entry R2=prio R3=arg -> R1=id/-1")
    a.push("R30")
    a.mov("R1", "R20")
    a.mov("R2", "R21")
    a.mov("R3", "R22")
    a.call("RTOS_CRIT_ENTER")
    a.li("R23", 1)
    a.label("CREATE_SCAN")
    a.cmpi("R23", MAXTASKS)
    a.jnc("CREATE_FULL")
    a.tcb_ptr("R23", "R10")
    a.load_field("R10", F_STATE, "R11")
    a.cmpi("R11", ST_UNUSED)
    a.jz("CREATE_FOUND")
    a.inc("R23")
    a.jmp("CREATE_SCAN")
    a.label("CREATE_FOUND")
    a.mov("R23", "R10")
    a.mov("R20", "R11")
    a.mov("R21", "R12")
    a.mov("R22", "R13")
    a.call("INIT_TCB")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R23", "R1")
    a.pop("R30")
    a.ret()
    a.label("CREATE_FULL")
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 0xFFFF)
    a.pop("R30")
    a.ret()

    a.label("RTOS_START", "create idle, start scheduler; no return")
    a.li("R10", 0)
    a.li("R11", "TASK_IDLE")
    a.li("R12", 0)
    a.li("R13", 0)
    a.call("INIT_TCB")
    a.li("R10", 1)
    a.store_cell("R10", STARTED)
    a.li("R10", 0)
    a.store_cell("R10", CURTASK)
    a.jmp("SCHEDULE")

    a.label("RTOS_YIELD")
    a.li("R1", REQ_YIELD)
    a.emit("SYSCALL")
    a.li("R1", 1)
    a.ret()

    a.label("RTOS_EXIT", "terminate calling task; no return")
    a.li("R1", REQ_EXIT)
    a.emit("SYSCALL")
    a.label("EXIT_SPIN")
    a.emit("MOVE R0,R0")
    a.jmp("EXIT_SPIN")

    a.label("RTOS_DELAY", "R1=ticks (0 = yield)")
    a.cmpi("R1", 0)
    a.jnz("DELAY_GO")
    a.jmp("RTOS_YIELD")
    a.label("DELAY_GO")
    a.push("R30")
    a.mov("R1", "R20")
    a.call("RTOS_CRIT_ENTER")
    a.load_cell(CURTASK, "R18")
    a.tcb_ptr("R18", "R19")
    a.li("R10", ST_BLOCKED)
    a.store_field("R10", "R19", F_STATE)
    a.li("R10", WK_DELAY)
    a.store_field("R10", "R19", F_KIND)
    a.li("R10", 1)
    a.store_field("R10", "R19", F_TIMEOUT)
    a.load_cell(DELAYED, "R10")
    a.inc("R10")
    a.store_cell("R10", DELAYED)
    a.load_cell(TICK, "R10")
    a.emit("ADD R20,R10")
    a.store_field("R10", "R19", F_WAKE)
    a.li("R1", REQ_BLOCK)
    a.emit("SYSCALL")
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()

    a.label("RTOS_TICK_COUNT", "-> R1=tick")
    a.load_cell(TICK, "R1")
    a.ret()

    a.label("RTOS_QUEUE_INIT", "R1=qid R2=len (max 16)")
    a.mov("R1", "R10")
    for _ in range(3):
        a.emit("SHIFTL R10,R10")
    a.mov("R10", "R11")
    a.emit("SHIFTL R11,R11")
    a.emit("ADD R11,R10")         # qid*24
    a.li("R26", QUEUES)
    a.emit("ADD R26,R10")
    a.store_field("R2", "R10", Q_LEN)
    a.li("R11", 0)
    a.store_field("R11", "R10", Q_HEAD)
    a.store_field("R11", "R10", Q_TAIL)
    a.store_field("R11", "R10", Q_COUNT)
    a.ret()

    # queue address helper inline: qid in R20 -> addr in R20
    def queue_addr(reg="R20"):
        a.mov(reg, "R10")
        for _ in range(3):
            a.emit("SHIFTL R10,R10")
        a.mov("R10", "R11")
        a.emit("SHIFTL R11,R11")
        a.emit("ADD R11,R10")
        a.li("R26", QUEUES)
        a.emit("ADD R26,R10")
        a.mov("R10", reg)

    a.label("RTOS_QUEUE_SEND", "R1=qid R2=value R3=timeout -> R1=ok")
    a.push("R30")
    a.mov("R1", "R20")
    a.mov("R2", "R21")
    a.mov("R3", "R22")
    queue_addr()
    a.call("RTOS_CRIT_ENTER")
    a.li("R10", WK_QRECV)
    a.mov("R20", "R11")
    a.call("FIND_WAITER")
    a.cmpi("R12", 0xFFFF)
    a.jz("QS_NO_WAITER")
    a.mov("R12", "R10")
    a.mov("R13", "R23")           # waiter prio
    a.li("R11", 1)
    a.mov("R21", "R12")
    a.call("WAKE_TASK")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R23", "R10")
    a.call("YIELD_IF_HIGHER")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()
    a.label("QS_NO_WAITER")
    a.load_field("R20", Q_COUNT, "R10")
    a.load_field("R20", Q_LEN, "R11")
    a.cmpr("R10", "R11")
    a.jnc("QS_FULL")              # count >= len
    a.load_field("R20", Q_TAIL, "R10")
    a.mov("R20", "R11")
    a.addi("R11", Q_BUF)
    a.emit("ADD R10,R11")
    a.emit("STORE R21,R11")
    a.load_field("R20", Q_TAIL, "R10")
    a.inc("R10")
    a.load_field("R20", Q_LEN, "R11")
    a.cmpr("R10", "R11")
    a.jc("QS_TAIL_OK")
    a.li("R10", 0)
    a.label("QS_TAIL_OK")
    a.store_field("R10", "R20", Q_TAIL)
    a.load_field("R20", Q_COUNT, "R10")
    a.inc("R10")
    a.store_field("R10", "R20", Q_COUNT)
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()
    a.label("QS_FULL")
    a.cmpi("R22", 0)
    a.jnz("QS_BLOCK")
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 0)
    a.pop("R30")
    a.ret()
    a.label("QS_BLOCK")
    a.li("R10", WK_QSEND)
    a.mov("R20", "R11")
    a.mov("R22", "R12")
    a.mov("R21", "R13")
    a.call("BLOCK_SELF")
    a.li("R1", REQ_BLOCK)
    a.emit("SYSCALL")             # R1=result on wake
    a.mov("R1", "R20")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R20", "R1")
    a.pop("R30")
    a.ret()

    a.label("RTOS_QUEUE_RECV", "R1=qid R2=timeout -> R1=ok R2=value")
    a.push("R30")
    a.mov("R1", "R20")
    a.mov("R2", "R22")
    queue_addr()
    a.call("RTOS_CRIT_ENTER")
    a.load_field("R20", Q_COUNT, "R10")
    a.cmpi("R10", 0)
    a.jz("QR_EMPTY")
    a.load_field("R20", Q_HEAD, "R10")
    a.mov("R20", "R11")
    a.addi("R11", Q_BUF)
    a.emit("ADD R10,R11")
    a.emit("LOAD R11,R21")        # value
    a.load_field("R20", Q_HEAD, "R10")
    a.inc("R10")
    a.load_field("R20", Q_LEN, "R11")
    a.cmpr("R10", "R11")
    a.jc("QR_HEAD_OK")
    a.li("R10", 0)
    a.label("QR_HEAD_OK")
    a.store_field("R10", "R20", Q_HEAD)
    a.load_field("R20", Q_COUNT, "R10")
    a.dec("R10")
    a.store_field("R10", "R20", Q_COUNT)
    # a blocked sender's item moves into the freed slot
    a.li("R10", WK_QSEND)
    a.mov("R20", "R11")
    a.call("FIND_WAITER")
    a.cmpi("R12", 0xFFFF)
    a.jz("QR_DONE")
    a.mov("R12", "R23")           # sender id
    a.mov("R13", "R24")           # sender prio
    a.tcb_ptr("R23", "R10")
    a.load_field("R10", F_TX, "R11")
    a.load_field("R20", Q_TAIL, "R12")
    a.mov("R20", "R13")
    a.addi("R13", Q_BUF)
    a.emit("ADD R12,R13")
    a.emit("STORE R11,R13")
    a.load_field("R20", Q_TAIL, "R10")
    a.inc("R10")
    a.load_field("R20", Q_LEN, "R11")
    a.cmpr("R10", "R11")
    a.jc("QR_TAIL_OK")
    a.li("R10", 0)
    a.label("QR_TAIL_OK")
    a.store_field("R10", "R20", Q_TAIL)
    a.load_field("R20", Q_COUNT, "R10")
    a.inc("R10")
    a.store_field("R10", "R20", Q_COUNT)
    a.mov("R23", "R10")
    a.li("R11", 1)
    a.li("R12", 0)
    a.call("WAKE_TASK")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R24", "R10")
    a.call("YIELD_IF_HIGHER")
    a.mov("R21", "R2")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()
    a.label("QR_DONE")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R21", "R2")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()
    a.label("QR_EMPTY")
    a.cmpi("R22", 0)
    a.jnz("QR_BLOCK")
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 0)
    a.pop("R30")
    a.ret()
    a.label("QR_BLOCK")
    a.li("R10", WK_QRECV)
    a.mov("R20", "R11")
    a.mov("R22", "R12")
    a.li("R13", 0)
    a.call("BLOCK_SELF")
    a.li("R1", REQ_BLOCK)
    a.emit("SYSCALL")             # R1=result R2=value on wake
    a.mov("R1", "R20")
    a.mov("R2", "R21")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R20", "R1")
    a.mov("R21", "R2")
    a.pop("R30")
    a.ret()

    a.label("RTOS_SEM_INIT", "R1=sid R2=initial R3=max")
    a.mov("R1", "R10")
    a.emit("SHIFTL R10,R10")
    a.emit("SHIFTL R10,R10")
    a.li("R26", SEMS)
    a.emit("ADD R26,R10")
    a.store_field("R2", "R10", S_COUNT)
    a.store_field("R3", "R10", S_MAX)
    a.ret()

    def obj_addr(base, reg="R20"):
        a.mov(reg, "R10")
        a.emit("SHIFTL R10,R10")
        a.emit("SHIFTL R10,R10")
        a.li("R26", base)
        a.emit("ADD R26,R10")
        a.mov("R10", reg)

    a.label("RTOS_SEM_TAKE", "R1=sid R2=timeout -> R1=ok")
    a.push("R30")
    a.mov("R1", "R20")
    a.mov("R2", "R22")
    obj_addr(SEMS)
    a.call("RTOS_CRIT_ENTER")
    a.load_field("R20", S_COUNT, "R10")
    a.cmpi("R10", 0)
    a.jz("ST_EMPTY")
    a.dec("R10")
    a.store_field("R10", "R20", S_COUNT)
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()
    a.label("ST_EMPTY")
    a.cmpi("R22", 0)
    a.jnz("ST_BLOCK")
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 0)
    a.pop("R30")
    a.ret()
    a.label("ST_BLOCK")
    a.li("R10", WK_SEM)
    a.mov("R20", "R11")
    a.mov("R22", "R12")
    a.li("R13", 0)
    a.call("BLOCK_SELF")
    a.li("R1", REQ_BLOCK)
    a.emit("SYSCALL")
    a.mov("R1", "R20")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R20", "R1")
    a.pop("R30")
    a.ret()

    a.label("RTOS_SEM_GIVE", "R1=sid -> R1=1")
    a.push("R30")
    a.mov("R1", "R20")
    obj_addr(SEMS)
    a.call("RTOS_CRIT_ENTER")
    a.li("R10", WK_SEM)
    a.mov("R20", "R11")
    a.call("FIND_WAITER")
    a.cmpi("R12", 0xFFFF)
    a.jz("SG_NO_WAITER")
    a.mov("R12", "R10")
    a.mov("R13", "R23")
    a.li("R11", 1)
    a.li("R12", 0)
    a.call("WAKE_TASK")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R23", "R10")
    a.call("YIELD_IF_HIGHER")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()
    a.label("SG_NO_WAITER")
    a.load_field("R20", S_COUNT, "R10")
    a.load_field("R20", S_MAX, "R11")
    a.cmpr("R10", "R11")
    a.jnc("SG_FULL")
    a.inc("R10")
    a.store_field("R10", "R20", S_COUNT)
    a.label("SG_FULL")
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()

    a.label("RTOS_MUTEX_LOCK", "R1=mid R2=timeout -> R1=ok")
    a.push("R30")
    a.mov("R1", "R20")
    a.mov("R2", "R22")
    obj_addr(MUTEXES)
    a.call("RTOS_CRIT_ENTER")
    a.load_field("R20", M_OWNER, "R10")
    a.cmpi("R10", 0)
    a.jnz("ML_HELD")
    a.load_cell(CURTASK, "R10")
    a.inc("R10")
    a.store_field("R10", "R20", M_OWNER)
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()
    a.label("ML_HELD")
    a.load_cell(CURTASK, "R11")
    a.inc("R11")
    a.cmpr("R10", "R11")
    a.jnz("ML_OTHER")
    a.call("RTOS_CRIT_EXIT")      # non-recursive: already owner
    a.li("R1", 0)
    a.pop("R30")
    a.ret()
    a.label("ML_OTHER")
    # priority inheritance: raise owner to our priority if lower
    a.mov("R10", "R23")           # owner id+1
    a.dec("R23")
    a.tcb_ptr("R23", "R10")
    a.load_field("R10", F_PRIO, "R11")
    a.load_cell(CURTASK, "R12")
    a.tcb_ptr("R12", "R13")
    a.load_field("R13", F_PRIO, "R14")
    a.cmpr("R11", "R14")
    a.jnc("ML_NO_RAISE")          # owner prio >= ours
    a.store_field("R14", "R10", F_PRIO)
    a.li("R11", 1)
    a.store_cell("R11", INHERITED)
    a.label("ML_NO_RAISE")
    a.cmpi("R22", 0)
    a.jnz("ML_BLOCK")
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 0)
    a.pop("R30")
    a.ret()
    a.label("ML_BLOCK")
    a.li("R10", WK_MUTEX)
    a.mov("R20", "R11")
    a.mov("R22", "R12")
    a.li("R13", 0)
    a.call("BLOCK_SELF")
    a.li("R1", REQ_BLOCK)
    a.emit("SYSCALL")             # ownership transferred on wake
    a.mov("R1", "R20")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R20", "R1")
    a.pop("R30")
    a.ret()

    a.label("RTOS_MUTEX_UNLOCK", "R1=mid -> R1=ok")
    a.push("R30")
    a.mov("R1", "R20")
    obj_addr(MUTEXES)
    a.call("RTOS_CRIT_ENTER")
    a.load_field("R20", M_OWNER, "R10")
    a.load_cell(CURTASK, "R11")
    a.inc("R11")
    a.cmpr("R10", "R11")
    a.jz("MU_OWNER")
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 0)
    a.pop("R30")
    a.ret()
    a.label("MU_OWNER")
    # restore our priority to base (inheritance ends)
    a.load_cell(CURTASK, "R10")
    a.tcb_ptr("R10", "R11")
    a.load_field("R11", F_BASE, "R12")
    a.store_field("R12", "R11", F_PRIO)
    a.li("R10", WK_MUTEX)
    a.mov("R20", "R11")
    a.call("FIND_WAITER")
    a.cmpi("R12", 0xFFFF)
    a.jnz("MU_WAITER")
    a.li("R10", 0)
    a.store_field("R10", "R20", M_OWNER)
    a.call("RTOS_CRIT_EXIT")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()
    a.label("MU_WAITER")
    a.mov("R12", "R23")           # new owner id
    a.mov("R13", "R24")           # its priority
    a.mov("R23", "R10")
    a.inc("R10")
    a.store_field("R10", "R20", M_OWNER)
    a.mov("R23", "R10")
    a.li("R11", 1)
    a.li("R12", 0)
    a.call("WAKE_TASK")
    # if another waiter outranks the new owner, inherit again
    a.li("R10", WK_MUTEX)
    a.mov("R20", "R11")
    a.call("FIND_WAITER")
    a.cmpi("R12", 0xFFFF)
    a.jz("MU_DONE")
    a.cmpr("R24", "R13")
    a.jnc("MU_DONE")              # new owner prio >= waiter prio
    a.tcb_ptr("R23", "R10")
    a.store_field("R13", "R10", F_PRIO)
    a.li("R11", 1)
    a.store_cell("R11", INHERITED)
    a.label("MU_DONE")
    a.call("RTOS_CRIT_EXIT")
    a.mov("R24", "R10")
    a.call("YIELD_IF_HIGHER")
    a.li("R1", 1)
    a.pop("R30")
    a.ret()

    # ================================================================
    # Demo application
    # ================================================================
    a.comment("---- demo ----")
    a.label("TASK_IDLE")
    a.emit("MOVE R0,R0")
    a.jmp("TASK_IDLE")

    a.label("PRINT1", "R1=char; mutex 0 serialises UART output")
    a.push("R30")
    a.push("R1")
    a.li("R1", 0)
    a.li("R2", 0xFFFF)
    a.call("RTOS_MUTEX_LOCK")
    a.pop("R1")
    a.putc_reg("R1")
    a.li("R1", 0)
    a.call("RTOS_MUTEX_UNLOCK")
    a.pop("R30")
    a.ret()

    a.label("TASK_PRODUCER", "prio 3: queue 1..5, give sem, mutex1")
    a.li("R1", 10)
    a.call("RTOS_DELAY")          # let semwaiter take mutex1 first
    a.li("R20", 1)                # i (stack-saved across API calls)
    a.label("PROD_LOOP")
    a.push("R20")
    a.li("R1", 0)
    a.mov("R20", "R2")
    a.li("R3", 0xFFFF)
    a.call("RTOS_QUEUE_SEND")
    a.pop("R20")
    a.push("R20")
    a.li("R1", ord("P"))
    a.call("PRINT1")
    a.pop("R20")
    a.push("R20")
    a.mov("R20", "R1")
    a.addi("R1", ord("0"))
    a.call("PRINT1")
    a.pop("R20")
    a.push("R20")
    a.li("R1", 3)
    a.call("RTOS_DELAY")
    a.pop("R20")
    a.inc("R20")
    a.cmpi("R20", 6)
    a.jc("PROD_LOOP")
    a.li("R1", 0)
    a.call("RTOS_SEM_GIVE")
    a.li("R1", 1)                 # mutex1: blocks, inherits holder
    a.li("R2", 0xFFFF)
    a.call("RTOS_MUTEX_LOCK")
    a.li("R1", ord("M"))
    a.call("PRINT1")
    a.li("R1", 1)
    a.call("RTOS_MUTEX_UNLOCK")
    a.call("RTOS_EXIT")

    a.label("TASK_CONSUMER", "prio 4: receive 1..5, timeout, DONE")
    a.li("R20", 0)
    a.label("CONS_LOOP")
    a.push("R20")
    a.li("R1", 0)
    a.li("R2", 0xFFFF)
    a.call("RTOS_QUEUE_RECV")     # R2 = value
    a.mov("R2", "R21")
    a.pop("R20")
    a.load_cell(CONSUMED, "R10")
    a.inc("R10")
    a.store_cell("R10", CONSUMED)
    a.push("R20")
    a.mov("R21", "R1")
    a.addi("R1", ord("0"))
    a.call("PRINT1")
    a.pop("R20")
    a.inc("R20")
    a.cmpi("R20", 5)
    a.jc("CONS_LOOP")
    a.li("R1", 0)                 # queue now empty: recv times out
    a.li("R2", 3)
    a.call("RTOS_QUEUE_RECV")
    a.cmpi("R1", 0)
    a.jnz("CONS_NO_TIMEOUT")
    a.li("R10", 1)
    a.store_cell("R10", TIMEOUTOK)
    a.label("CONS_NO_TIMEOUT")
    for ch in "DONE\n":
        a.li("R1", ord(ch))
        a.call("PRINT1")
    a.li("R10", 1)
    a.store_cell("R10", DONE)
    a.call("RTOS_EXIT")

    a.label("TASK_SEMWAITER", "prio 2: hold mutex1, wait sem0")
    a.li("R1", 1)
    a.li("R2", 0xFFFF)
    a.call("RTOS_MUTEX_LOCK")
    a.li("R1", 0)
    a.li("R2", 0xFFFF)
    a.call("RTOS_SEM_TAKE")
    a.li("R10", 1)
    a.store_cell("R10", SEMOK)
    a.li("R1", 2)                 # hold mutex1 a little longer
    a.call("RTOS_DELAY")
    a.li("R1", 1)
    a.call("RTOS_MUTEX_UNLOCK")
    a.call("RTOS_EXIT")

    def rr_task(name, cell):
        a.label(name, "prio 2: spin-count to 5000 (round-robin)")
        a.li("R20", cell)
        a.label(name + "_LOOP")
        a.emit("LOAD R20,R21")
        a.inc("R21")
        a.emit("STORE R21,R20")
        a.cmpi("R21", 5000)
        a.jc(name + "_LOOP")
        a.call("RTOS_EXIT")

    rr_task("TASK_RRA", RRA)
    rr_task("TASK_RRB", RRB)

    # Flag task: all eight C/Z/V combinations, each followed by a
    # padding run of flag-preserving instructions long enough for
    # several ticks to land inside it, then a check.  Any kernel
    # that clobbers flags on context switch fails here.
    a.label("TASK_FLAG", "prio 1: flag preservation across ticks")
    a.li("R20", 0)                # iterations
    a.label("FLAG_LOOP")
    checks = [
        # (setup emitter, [(jump op, should_take)], name)
        ("C1Z0V0", [("li", "R4", 0), ("li", "R5", 1),
                    ("emit", "SUB R4,R5")],
         [("JUMPRIMMC", True), ("JUMPRIMMZ", False),
          ("JUMPRIMMO", False)]),
        ("C0Z1V0", [("li", "R4", 1), ("li", "R5", 1),
                    ("emit", "SUB R4,R5")],
         [("JUMPRIMMZ", True), ("JUMPRIMMC", False)]),
        ("C0Z0V1", [("li", "R4", 0x7FFF), ("li", "R5", 1),
                    ("emit", "ADD R4,R5")],
         [("JUMPRIMMO", True), ("JUMPRIMMC", False),
          ("JUMPRIMMZ", False)]),
        ("C1Z1V0", [("li", "R4", 0xFFFF), ("li", "R5", 1),
                    ("emit", "ADD R4,R5")],
         [("JUMPRIMMC", True), ("JUMPRIMMZ", True),
          ("JUMPRIMMO", False)]),
        ("C1Z0V1", [("li", "R4", 0x7FFF), ("li", "R5", 0xFFFF),
                    ("emit", "SUB R4,R5")],
         [("JUMPRIMMC", True), ("JUMPRIMMO", True),
          ("JUMPRIMMZ", False)]),
        ("C1Z1V1", [("li", "R4", 0x8000), ("li", "R5", 0x8000),
                    ("emit", "ADD R4,R5")],
         [("JUMPRIMMC", True), ("JUMPRIMMZ", True),
          ("JUMPRIMMO", True)]),
        ("C0Z1V1", [("li", "R4", 0x7FFF), ("li", "R5", 1),
                    ("emit", "ADD R4,R5"), ("li", "R4", 0),
                    ("emit", "AND R4,R5")],
         [("JUMPRIMMZ", True), ("JUMPRIMMO", True),
          ("JUMPRIMMC", False)]),
        ("C0Z0V0", [("li", "R4", 1), ("li", "R5", 1),
                    ("emit", "ADD R4,R5")],
         [("JUMPRIMMC", False), ("JUMPRIMMZ", False),
          ("JUMPRIMMO", False)]),
    ]
    for name, setup, tests in checks:
        for item in setup:
            if item[0] == "li":
                a.li(item[1], item[2])
            else:
                a.emit(item[1])
        a.call("FLAG_PAD")        # tick lands in here
        for op, should_take in tests:
            ok = a.uniq("FLAGOK")
            if should_take:
                a.cond(op, ok)
                a.jmp("FLAG_FAIL")
            else:
                a.cond(op, "FLAG_FAIL")
            a.label(ok)
    a.inc("R20")
    a.cmpi("R20", 30)
    a.jc("FLAG_LOOP")
    a.li("R10", 1)
    a.store_cell("R10", FLAGOK)
    a.call("RTOS_EXIT")
    a.label("FLAG_PAD", "200 flag-preserving instructions")
    for _ in range(200):
        a.emit("MOVE R6,R6")
    a.ret()
    a.label("FLAG_FAIL")
    a.li("R10", 0xFF)
    a.store_cell("R10", FLAGOK)
    a.putc_imm("F")
    a.call("RTOS_EXIT")

    return a


def main():
    asm = build()
    text, total, addr = asm.render()
    assert total < 0x1000, "code %d words exceeds 0x1000 budget" % total
    header = ("; code words: %d (budget 4096, Tang RAM 16384)\n"
              "; data: vars 0x1000 TCBs 0x1100 queues 0x1200 "
              "stacks 0x1400-0x1BFF\n" % total)
    out = os.path.join(HERE, "rtos.f00")
    with open(out, "w") as f:
        f.write(header + text)
    print("rtos.f00: %d code words, end 0x%04X" % (total, total))
    for name in ("TRAP_ENTRY", "SCHEDULE", "RESUME", "RTOS_QUEUE_SEND",
                 "TASK_PRODUCER", "TASK_FLAG"):
        print("  %-18s 0x%04X" % (name, addr[name]))


if __name__ == "__main__":
    main()
