#!/usr/bin/env python3
"""f00 golden ISA model + assembler (canonical encoding, 18 Dec 2026).

This is the reference the VHDL CPU, web IDE assembler and web IDE
simulator are all checked against.  Canonical encoding (see
documentation/F00-CPU-Programmers-Reference.md):

    bits 15..10  opcode (6 bits, values in OPCODES below)
    bits  9..5   operand1 (Ra, or SR number for SUPERSWAP)
    bits  4..0   operand2 (Rb, destination register)
    JUMPRIMM*    bits 9..0 = signed 10-bit offset from the jump's own PC
    LOADIMM      operand2 = 0, immediate is the following word

Semantics: destination is operand2.  ADD Ra,Rb -> Rb = Ra + Rb,
SUB Ra,Rb -> Rb = Ra - Rb, MOVE Ra,Rb -> Rb = Ra,
LOAD Ra,Rb -> Rb = Mem[Ra], STORE Ra,Rb -> Mem[Rb] = Ra.
"""
import re

OPCODES = {
    'LOAD': 0, 'STORE': 1, 'MOVE': 2, 'SHIFTL': 3, 'SHIFTR': 4,
    'JUMPABS': 5, 'JUMPRIMM': 6, 'JUMPRIMMC': 7, 'JUMPRIMMZ': 8,
    'JUMPRIMMO': 9, 'JUMPREL': 10, 'ADD': 11, 'SUB': 12,
    'LOADIMM': 16, 'SUPERSWAP': 32, 'AND': 33, 'OR': 34, 'NOT': 35,
    'ROTATEL': 37, 'ROTATER': 38, 'SHIFTLC': 39, 'SHIFTRC': 40,
    'ROTATELC': 41, 'ROTATERC': 42, 'SYSCALL': 48,
}
UART_ADDR = 0x7FFF
# SR0 bits
SR_ILLEGAL, SR_FREEZE, SR_IE, SR_SOFTINT, SR_SUPER = 1, 2, 4, 8, 16
# USR bits
USR_C, USR_Z, USR_V = 1, 2, 4


def _num(tok, symbols):
    tok = tok.strip()
    if tok in symbols:
        return symbols[tok]
    m = re.match(r"^(.+?)([+-]\d+)$", tok)
    if m and m.group(1) in symbols:
        return symbols[m.group(1)] + int(m.group(2))
    if len(tok) == 3 and tok[0] == "'" and tok[2] == "'":
        return ord(tok[1])
    return int(tok, 0)


def assemble(source):
    """Return (imem dict addr->word, dmem dict addr->word, symbols)."""
    lines = []
    for raw in source.splitlines():
        line = raw.split(';')[0].split('#')[0].strip() if not raw.lstrip().startswith('#') else ''
        # '#' starts a comment only at line start or after whitespace in
        # these sources; immediates are written without '#'.
        lines.append(line)
    symbols = {}
    for passno in (1, 2):
        pc = 0
        dptr = 0
        imem, dmem = {}, {}
        for line in lines:
            if not line:
                continue
            if ':' in line:
                label, line = line.split(':', 1)
                label, line = label.strip(), line.strip()
                if passno == 1 and label:
                    # WORD labels name data addresses, others code.
                    symbols[label] = dptr if line.upper().startswith('WORD') else pc
                if not line:
                    continue
            toks = [t for t in re.split(r'[,\s]+', line) if t]
            op = toks[0].upper()
            args = toks[1:]
            if op == 'CODEORG':
                pc = _num(args[0], symbols)
                continue
            if op == 'DATAORG':
                dptr = _num(args[0], symbols)
                continue
            if op == 'WORD':
                if passno == 2:
                    dmem[dptr] = _num(args[0], symbols) & 0xFFFF
                dptr += 1
                continue
            if op not in OPCODES:
                raise ValueError(f'unknown opcode {op}')
            size = 2 if op == 'LOADIMM' else 1
            if passno == 2:
                imem[pc] = encode(op, args, pc, symbols)
                if op == 'LOADIMM':
                    imem[pc + 1] = _num(args[1], symbols) & 0xFFFF
            pc += size
    return imem, dmem, symbols


def _reg(tok):
    tok = tok.strip().upper()
    if not re.fullmatch(r'R\d+', tok) or not 0 <= int(tok[1:]) <= 31:
        raise ValueError(f'invalid register {tok}')
    return int(tok[1:])


def encode(op, args, pc, symbols):
    code = OPCODES[op] << 10
    if op == 'LOADIMM':
        return code | (_reg(args[0]) << 5)
    if op.startswith('JUMPRIMM'):
        if args[0] in symbols:
            off = symbols[args[0]] - pc
        else:
            off = _num(args[0], symbols)
        if not -512 <= off <= 511:
            raise ValueError(f'jump offset {off} out of range at {pc}')
        return code | (off & 0x3FF)
    if op == 'SYSCALL':
        return code
    if op == 'SUPERSWAP':
        m = re.fullmatch(r'SR(\d+)', args[0].strip().upper())
        if not m:
            raise ValueError(f'invalid supervisor register {args[0]}')
        return code | (int(m.group(1)) << 5) | _reg(args[1])
    if len(args) == 1:  # JUMPABS / JUMPREL
        return code | (_reg(args[0]) << 5)
    return code | (_reg(args[0]) << 5) | _reg(args[1])


class F00:
    """Architectural model. Harvard 64Kx16 imem + 64Kx16 dmem.

    Optional system hooks (used by tools/f00_system.py, off by
    default so existing behaviour is unchanged):
      unified=True  imem and dmem are one shared list (von Neumann
                    over the Harvard ports, as in the SoC).
      self.mmio     object with read(phys)/write(phys, value); when
                    set, LOAD/STORE to a physical address >= 0x7FD0 (bitmap + AY + MMIO + PSRAM window)
                    go through it instead of dmem/UART.  Instruction
                    fetch and the trap return-PC push still use the
                    memory lists directly.
    """

    def __init__(self, imem=None, dmem=None, unified=False):
        self.unified = unified
        self.mmio = None
        if unified:
            self.imem = self.dmem = [0] * 65536
        else:
            self.imem = [0] * 65536
            self.dmem = [0] * 65536
        for a, w in (imem or {}).items():
            self.imem[a & 0xFFFF] = w & 0xFFFF
        for a, w in (dmem or {}).items():
            self.dmem[a & 0xFFFF] = w & 0xFFFF
        self.regs = [0] * 32
        self.pc = 0
        self.usr = 0
        self.sr = [SR_SUPER, 0, 0, 0, 0]
        self.mmu_code = [0] * 256   # entry: valid<<15 | phys page
        self.mmu_data = [0] * 256   # entry: valid<<15 | write<<14 | phys page
        self.uart_out = []
        self.uart_in = []
        self.irq = False
        self.steps = 0

    @property
    def super_mode(self):
        return bool(self.sr[0] & SR_SUPER)

    def _translate(self, addr, code, write=False):
        """Return physical address or None on MMU fault."""
        if self.super_mode:
            return addr & 0xFFFF
        entry = (self.mmu_code if code else self.mmu_data)[(addr >> 8) & 0xFF]
        if not entry & 0x8000:
            return None
        if write and not code and not entry & 0x4000:
            return None
        return ((entry & 0xFF) << 8) | (addr & 0xFF)

    def _trap(self, return_pc, illegal=False, softint=False):
        self.dmem[self.sr[1] & 0xFFFF] = return_pc & 0xFFFF
        self.sr[1] = (self.sr[1] + 1) & 0xFFFF
        self.sr[0] |= SR_SUPER
        self.sr[0] &= ~SR_IE & 0xFFFF
        if illegal:
            self.sr[0] |= SR_ILLEGAL
        if softint:
            self.sr[0] |= SR_SOFTINT
            self.sr[0] &= ~(SR_FREEZE | SR_ILLEGAL) & 0xFFFF
        self.pc = self.sr[2] & 0xFFFF

    def _flags(self, result, carry=None, overflow=None):
        if result & 0xFFFF == 0:
            self.usr |= USR_Z
        else:
            self.usr &= ~USR_Z & 0xFFFF
        if carry is not None:
            self.usr = (self.usr | USR_C) if carry else (self.usr & ~USR_C & 0xFFFF)
        if overflow is not None:
            self.usr = (self.usr | USR_V) if overflow else (self.usr & ~USR_V & 0xFFFF)

    def step(self):
        """Execute one instruction (or interrupt entry). False if frozen."""
        if self.irq and (self.sr[0] & SR_IE):
            self.irq = False
            self.sr[0] &= ~SR_FREEZE & 0xFFFF
            self._trap(self.pc)
            self.steps += 1
            return True
        if self.sr[0] & SR_FREEZE:
            return False
        pc = self.pc
        phys = self._translate(pc, code=True)
        if phys is None:
            self._trap(pc, illegal=True)
            self.steps += 1
            return True
        instr = self.imem[phys]
        op = instr >> 10
        a = (instr >> 5) & 31
        b = instr & 31
        imm10 = instr & 0x3FF
        if imm10 >= 512:
            imm10 -= 1024
        ra, rb = self.regs[a], self.regs[b]
        nxt = (pc + 1) & 0xFFFF
        name = {v: k for k, v in OPCODES.items()}.get(op)

        if name is None:
            self._trap(pc, illegal=True)
        elif name == 'LOAD':
            p = self._translate(ra, code=False)
            if p is None:
                self._trap(pc, illegal=True)
            elif self.mmio is not None and p >= 0x7FD0:
                self.regs[b] = self.mmio.read(p) & 0xFFFF
                self.pc = nxt
            elif p == UART_ADDR:
                self.regs[b] = self.uart_in.pop(0) if self.uart_in else 0
                self.pc = nxt
            else:
                self.regs[b] = self.dmem[p]
                self.pc = nxt
        elif name == 'STORE':
            p = self._translate(rb, code=False, write=True)
            if p is None:
                self._trap(pc, illegal=True)
            elif self.mmio is not None and p >= 0x7FD0:
                self.mmio.write(p, ra & 0xFFFF)
                self.pc = nxt
            elif p == UART_ADDR:
                self.uart_out.append(ra & 0xFF)
                self.pc = nxt
            else:
                self.dmem[p] = ra
                self.pc = nxt
        elif name == 'MOVE':
            self.regs[b] = ra
            self.pc = nxt
        elif name == 'LOADIMM':
            p = self._translate(nxt, code=True)
            if p is None:
                self._trap(pc, illegal=True)
            else:
                self.regs[a] = self.imem[p]
                self.pc = (pc + 2) & 0xFFFF
        elif name in ('ADD', 'SUB'):
            if name == 'ADD':
                full = ra + rb
                ovf = bool((ra ^ full) & (rb ^ full) & 0x8000)
                carry = full > 0xFFFF
            else:
                full = ra - rb
                ovf = bool((ra ^ rb) & (ra ^ full) & 0x8000)
                carry = ra < rb  # borrow
            self.regs[b] = full & 0xFFFF
            self._flags(full, carry=carry, overflow=ovf)
            self.pc = nxt
        elif name in ('AND', 'OR', 'NOT'):
            res = {'AND': ra & rb, 'OR': ra | rb, 'NOT': ~ra & 0xFFFF}[name]
            self.regs[b] = res
            self._flags(res)
            self.pc = nxt
        elif name in ('SHIFTL', 'SHIFTR', 'ROTATEL', 'ROTATER',
                      'SHIFTLC', 'SHIFTRC', 'ROTATELC', 'ROTATERC'):
            c = 1 if self.usr & USR_C else 0
            if name == 'SHIFTL':
                res, carry = (ra << 1) & 0xFFFF, ra >> 15
            elif name == 'SHIFTR':
                res, carry = ra >> 1, ra & 1
            elif name == 'ROTATEL':
                res = ((ra << 1) | (ra >> 15)) & 0xFFFF
                carry = ra >> 15
            elif name == 'ROTATER':
                res = (ra >> 1) | ((ra & 1) << 15)
                carry = ra & 1
            elif name == 'SHIFTLC':
                res, carry = ((ra << 1) | c) & 0xFFFF, ra >> 15
            elif name == 'SHIFTRC':
                res, carry = (ra >> 1) | (c << 15), ra & 1
            elif name == 'ROTATELC':
                res = ((ra << 1) | c) & 0xFFFF
                carry = ra >> 15
            else:  # ROTATERC: 17-bit rotate through carry
                res = (ra >> 1) | (c << 15)
                carry = ra & 1
            self.regs[b] = res
            self._flags(res, carry=bool(carry))
            self.pc = nxt
        elif name == 'JUMPABS':
            self.pc = ra
        elif name == 'JUMPREL':
            self.pc = (pc + (ra - 65536 if ra >= 32768 else ra)) & 0xFFFF
        elif name.startswith('JUMPRIMM'):
            take = (name == 'JUMPRIMM'
                    or (name == 'JUMPRIMMC' and self.usr & USR_C)
                    or (name == 'JUMPRIMMZ' and self.usr & USR_Z)
                    or (name == 'JUMPRIMMO' and self.usr & USR_V))
            self.pc = (pc + imm10) & 0xFFFF if take else nxt
        elif name == 'SYSCALL':
            self._trap(nxt, softint=True)
        elif name == 'SUPERSWAP':
            if not self.super_mode or a > 4:
                self._trap(pc, illegal=True)
            else:
                if a == 4:
                    idx = self.sr[3] & 0x1FF
                    table = self.mmu_code if idx & 0x100 else self.mmu_data
                    old = table[idx & 0xFF]
                    table[idx & 0xFF] = rb
                else:
                    old = self.sr[a]
                    self.sr[a] = rb & 0x1F if a == 0 else rb
                self.regs[b] = old
                self.pc = nxt
        self.steps += 1
        return True

    def run(self, max_steps=100000):
        """Run until self-jump halt, freeze, or max_steps. Returns steps."""
        n = 0
        while n < max_steps:
            phys = self._translate(self.pc, code=True)
            if phys is not None:
                instr = self.imem[phys]
                if instr >> 10 == OPCODES['JUMPRIMM'] and (instr & 0x3FF) == 0:
                    break
            if not self.step():
                break
            n += 1
        return n


if __name__ == '__main__':
    import sys
    src = open(sys.argv[1]).read()
    imem, dmem, _ = assemble(src)
    cpu = F00(imem, dmem)
    steps = cpu.run()
    print(f'steps={steps} pc={cpu.pc} usr={cpu.usr:#06x} sr0={cpu.sr[0]:#06x}')
    print('uart:', repr(bytes(cpu.uart_out).decode('latin1')))
    print('regs:', ' '.join(f'{r:04x}' for r in cpu.regs))
