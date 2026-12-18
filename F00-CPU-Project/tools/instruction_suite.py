#!/usr/bin/env python3
"""f00 instruction test suite: per-instruction directed programs.

Each program is assembly in tests/instruction/<name>.f00, runs to a
self-jump halt, and leaves its evidence in registers / data memory /
UART output. Expected architectural state (from the golden model) is
written to tests/instruction/expected.json. The same programs run in:
  - the golden model (here),
  - the VHDL CPU under GHDL (vhdl-implementation/verify/run_golden.py),
  - the web IDE simulator (tools/test_web_ide.js).
This suite is the regression gate for f00 and, later, f64.

Regenerate: python3 tools/instruction_suite.py
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
from f00_golden import F00, assemble, OPCODES  # noqa: E402

OUT = os.path.join(ROOT, 'tests', 'instruction')

# Helper snippets. Record flag outcomes: after an operation, branch
# on each flag and store 1/0 markers. R28 = record pointer base.
PROGRAMS = {}

PROGRAMS['alu-add-edges'] = """
; ADD edge cases: carry, zero, overflow. Results -> R3..R6, flags
; probed by conditional jumps into R10..R13.
        LOADIMM R1,0xFFFF
        LOADIMM R2,1
        ADD R1,R2
        MOVE R2,R3
        JUMPRIMMC C1
        LOADIMM R10,0
        JUMPRIMM Z1
C1:     LOADIMM R10,1
Z1:     JUMPRIMMZ Z2
        LOADIMM R11,0
        JUMPRIMM OV1
Z2:     LOADIMM R11,1
OV1:    LOADIMM R1,0x7FFF
        LOADIMM R2,1
        ADD R1,R2
        MOVE R2,R4
        JUMPRIMMO OV2
        LOADIMM R12,0
        JUMPRIMM NEG
OV2:    LOADIMM R12,1
NEG:    LOADIMM R1,0x8000
        LOADIMM R2,0x8000
        ADD R1,R2
        MOVE R2,R5
        LOADIMM R1,0
        LOADIMM R2,0
        ADD R1,R2
        MOVE R2,R6
        JUMPRIMMZ Z3
        LOADIMM R13,0
        JUMPRIMM HALT
Z3:     LOADIMM R13,1
HALT:   JUMPRIMM HALT
"""

PROGRAMS['alu-sub-edges'] = """
; SUB edge cases: borrow (carry), zero, overflow.
        LOADIMM R1,0
        LOADIMM R2,1
        SUB R1,R2
        MOVE R2,R3
        JUMPRIMMC C1
        LOADIMM R10,0
        JUMPRIMM EQ
C1:     LOADIMM R10,1
EQ:     LOADIMM R1,42
        LOADIMM R2,42
        SUB R1,R2
        MOVE R2,R4
        JUMPRIMMZ Z1
        LOADIMM R11,0
        JUMPRIMM OV
Z1:     LOADIMM R11,1
OV:     LOADIMM R1,0x8000
        LOADIMM R2,1
        SUB R1,R2
        MOVE R2,R5
        JUMPRIMMO OV2
        LOADIMM R12,0
        JUMPRIMM HALT
OV2:    LOADIMM R12,1
HALT:   JUMPRIMM HALT
"""

PROGRAMS['logic-ops'] = """
; AND/OR/NOT: zero flag only, carry preserved across logic ops.
        LOADIMM R1,0xFFFF
        LOADIMM R2,1
        ADD R1,R2
        LOADIMM R3,0xFF0F
        LOADIMM R4,0x0F0F
        AND R3,R4
        JUMPRIMMC C1
        LOADIMM R10,0
        JUMPRIMM ORT
C1:     LOADIMM R10,1
ORT:    LOADIMM R5,0x1234
        LOADIMM R6,0x5678
        OR R5,R6
        NOT R5,R7
        LOADIMM R8,0
        LOADIMM R9,0
        AND R8,R9
        JUMPRIMMZ Z1
        LOADIMM R11,0
        JUMPRIMM HALT
Z1:     LOADIMM R11,1
HALT:   JUMPRIMM HALT
"""

PROGRAMS['shifts'] = """
; SHIFTL/SHIFTR carry-out and zero.
        LOADIMM R1,0x8001
        SHIFTL R1,R2
        JUMPRIMMC C1
        LOADIMM R10,0
        JUMPRIMM SR
C1:     LOADIMM R10,1
SR:     SHIFTR R1,R3
        JUMPRIMMC C2
        LOADIMM R11,0
        JUMPRIMM ZT
C2:     LOADIMM R11,1
ZT:     LOADIMM R4,0x8000
        SHIFTL R4,R5
        JUMPRIMMZ Z1
        LOADIMM R12,0
        JUMPRIMM HALT
Z1:     LOADIMM R12,1
HALT:   JUMPRIMM HALT
"""

PROGRAMS['rotates'] = """
; ROTATEL/ROTATER and rotate-through-carry family.
        LOADIMM R1,0x8001
        ROTATEL R1,R2
        ROTATER R1,R3
        LOADIMM R4,0xFFFF
        LOADIMM R5,1
        ADD R4,R5
        SHIFTLC R1,R6
        SHIFTRC R1,R7
        LOADIMM R4,0
        LOADIMM R5,0
        ADD R4,R5
        ROTATELC R1,R8
        ROTATERC R1,R9
HALT:   JUMPRIMM HALT
"""

PROGRAMS['carry-chain'] = """
; 32-bit add via carry: 0x0000FFFF + 1, high word via SHIFTLC trick
; is not available, so record carry and add it explicitly.
        LOADIMM R1,0xFFFF
        LOADIMM R2,1
        ADD R1,R2
        JUMPRIMMC CARRY
        LOADIMM R3,0
        JUMPRIMM DONE
CARRY:  LOADIMM R3,1
DONE:   LOADIMM R4,0
        ADD R3,R4
HALT:   JUMPRIMM HALT
"""

PROGRAMS['branches-cond'] = """
; Conditional branches taken and not taken for C, Z, V.
        LOADIMM R10,0
        LOADIMM R1,0xFFFF
        LOADIMM R2,1
        ADD R1,R2
        JUMPRIMMC T1
        JUMPRIMM F1
T1:     LOADIMM R3,1
        ADD R3,R10
F1:     LOADIMM R1,1
        LOADIMM R2,2
        ADD R1,R2
        JUMPRIMMC T2
        JUMPRIMM F2
T2:     LOADIMM R3,16
        ADD R3,R10
F2:     LOADIMM R1,5
        LOADIMM R2,5
        SUB R1,R2
        JUMPRIMMZ T3
        JUMPRIMM F3
T3:     LOADIMM R3,2
        ADD R3,R10
F3:     LOADIMM R1,5
        LOADIMM R2,6
        SUB R1,R2
        JUMPRIMMZ T4
        JUMPRIMM F4
T4:     LOADIMM R3,32
        ADD R3,R10
F4:     LOADIMM R1,0x7FFF
        LOADIMM R2,1
        ADD R1,R2
        JUMPRIMMO T5
        JUMPRIMM F5
T5:     LOADIMM R3,4
        ADD R3,R10
F5:     LOADIMM R1,1
        LOADIMM R2,1
        ADD R1,R2
        JUMPRIMMO T6
        JUMPRIMM HALT
T6:     LOADIMM R3,64
        ADD R3,R10
HALT:   JUMPRIMM HALT
"""

PROGRAMS['jumps'] = """
; JUMPABS, JUMPREL forward/backward, JUMPRIMM label/offset.
        LOADIMM R1,5
        JUMPREL R1
        LOADIMM R2,0xBAD
        LOADIMM R2,0xBAD
        LOADIMM R2,0x600D
        LOADIMM R3,TARGET
        JUMPABS R3
        LOADIMM R4,0xBAD
TARGET: LOADIMM R4,0x600D
        JUMPRIMM FWD
BACK:   LOADIMM R6,0x600D
        JUMPRIMM HALT
FWD:    LOADIMM R5,0xFFFB
        JUMPREL R5
        LOADIMM R6,0xBAD
HALT:   JUMPRIMM HALT
"""

PROGRAMS['load-store'] = """
; LOAD/STORE addressing, data WORD image, UART store.
CODEORG 0
        LOADIMM R0,32767
        LOADIMM R1,0x4000
        LOADIMM R2,0xABCD
        STORE R2,R1
        LOAD R1,R3
        LOADIMM R4,DATAWORD
        LOAD R4,R5
        LOADIMM R6,88
        STORE R6,R0
        LOADIMM R7,10
        STORE R7,R0
HALT:   JUMPRIMM HALT
DATAORG 0x200
DATAWORD: WORD 0xBEEF
"""

PROGRAMS['stack-call'] = """
; Manual stack in R30, nested call/return with saved return address.
        LOADIMM R30,0x5000
        LOADIMM R5,21
        LOADIMM R29,SUB1
        LOADIMM R31,RET1
        JUMPABS R29
RET1:   MOVE R5,R6
HALT:   JUMPRIMM HALT
SUB1:   STORE R31,R30
        LOADIMM R7,1
        ADD R7,R30
        LOADIMM R29,SUB2
        LOADIMM R31,RET2
        JUMPABS R29
RET2:   LOADIMM R7,0xFFFF
        ADD R7,R30
        LOAD R30,R31
        JUMPABS R31
SUB2:   ADD R5,R5
        JUMPABS R31
"""

PROGRAMS['syscall'] = """
; SYSCALL trap: return PC pushed at SR1, softint set, handler returns.
        LOADIMM R1,0x8000
        SUPERSWAP SR1,R1
        LOADIMM R1,HANDLER
        SUPERSWAP SR2,R1
        LOADIMM R5,7
        SYSCALL
        LOADIMM R6,99
HALT:   JUMPRIMM HALT
HANDLER:
        LOADIMM R7,0x8000
        LOAD R7,R8
        LOADIMM R9,1
        ADD R9,R5
        SUPERSWAP SR0,R10
        JUMPABS R8
"""

PROGRAMS['illegal-opcode'] = None  # raw word patched in below

PROGRAMS['protection'] = """
; User-mode SUPERSWAP traps; supervisor reg > 4 traps.
        LOADIMM R1,0x8000
        SUPERSWAP SR1,R1
        LOADIMM R1,HANDLER
        SUPERSWAP SR2,R1
        LOADIMM R1,0x100
        SUPERSWAP SR3,R1
        LOADIMM R1,0x8000
        SUPERSWAP SR4,R1
        LOADIMM R1,0
        SUPERSWAP SR0,R1
        SUPERSWAP SR1,R5
        LOADIMM R6,0xBAD
HALT:   JUMPRIMM HALT
HANDLER:
        LOADIMM R7,0x600D
        SUPERSWAP SR0,R8
        JUMPRIMM HALT
"""

PROGRAMS['mmu-user'] = """
; MMU: code page 0 identity, data page 0 -> physical page 0x40.
        LOADIMM R1,0x8000
        SUPERSWAP SR1,R1
        LOADIMM R1,HANDLER
        SUPERSWAP SR2,R1
        LOADIMM R1,0x100
        SUPERSWAP SR3,R1
        LOADIMM R1,0x8000
        SUPERSWAP SR4,R1
        LOADIMM R1,0x000
        SUPERSWAP SR3,R1
        LOADIMM R1,0xC040
        SUPERSWAP SR4,R1
        LOADIMM R1,0
        SUPERSWAP SR0,R1
        LOADIMM R2,0x1234
        LOADIMM R3,0x0010
        STORE R2,R3
        LOAD R3,R4
        LOADIMM R6,0x600D
HALT:   JUMPRIMM HALT
HANDLER:
        LOADIMM R7,0xBAD
        JUMPRIMM HALT
"""

PROGRAMS['mmu-faults'] = """
; MMU faults: store to read-only page traps.
        LOADIMM R1,0x8000
        SUPERSWAP SR1,R1
        LOADIMM R1,HANDLER
        SUPERSWAP SR2,R1
        LOADIMM R1,0x100
        SUPERSWAP SR3,R1
        LOADIMM R1,0x8000
        SUPERSWAP SR4,R1
        LOADIMM R1,0x000
        SUPERSWAP SR3,R1
        LOADIMM R1,0x8040
        SUPERSWAP SR4,R1
        LOADIMM R1,0
        SUPERSWAP SR0,R1
        LOADIMM R2,0x1234
        LOADIMM R3,0x0010
        STORE R2,R3
        LOADIMM R6,0xBAD
HALT:   JUMPRIMM HALT
HANDLER:
        LOADIMM R7,0x600D
        JUMPRIMM HALT
"""

PROGRAMS['interrupt'] = """
; Hardware interrupt entry/return (irq injected by harness).
        LOADIMM R1,0x8000
        SUPERSWAP SR1,R1
        LOADIMM R1,HANDLER
        SUPERSWAP SR2,R1
        LOADIMM R1,0x14
        SUPERSWAP SR0,R1
        LOADIMM R5,0
        LOADIMM R11,0
LOOP:   LOADIMM R6,1
        ADD R6,R5
        LOADIMM R7,0
        SUB R11,R7
        JUMPRIMMZ LOOP
HALT:   JUMPRIMM HALT
HANDLER:
        LOADIMM R10,0x600D
        LOADIMM R11,1
        LOADIMM R7,0x8000
        LOAD R7,R8
        LOADIMM R9,0x14
        SUPERSWAP SR0,R9
        JUMPABS R8
"""

PROGRAMS['move-loadimm'] = """
; MOVE operand order, LOADIMM label/negative/hex, R0 is writable.
        LOADIMM R1,0x1234
        MOVE R1,R2
        LOADIMM R0,0x5678
        MOVE R0,R3
        LOADIMM R4,-1
        LOADIMM R5,HALT
HALT:   JUMPRIMM HALT
"""

IRQ_AFTER = {'interrupt': 40}


def build():
    os.makedirs(OUT, exist_ok=True)
    expected = {}
    covered = set()
    for name, src in PROGRAMS.items():
        if name == 'illegal-opcode':
            src = """
; Illegal opcode 0xFC00 traps to handler (word patched by suite
; generator; in the .f00 file it is the JUMPRIMM BAD placeholder
; replaced in the assembled image — see expected.json note).
        LOADIMM R1,0x8000
        SUPERSWAP SR1,R1
        LOADIMM R1,HANDLER
        SUPERSWAP SR2,R1
        JUMPRIMM BAD
HALT:   JUMPRIMM HALT
HANDLER:
        LOADIMM R7,0x600D
        SUPERSWAP SR0,R8
        JUMPRIMM HALT
BAD:    JUMPRIMM BAD
"""
        with open(os.path.join(OUT, name + '.f00'), 'w') as f:
            f.write(src.lstrip('\n'))
        imem, dmem, symbols = assemble(src)
        if name == 'illegal-opcode':
            imem[symbols['BAD']] = 0xFC00
        for w in imem.values():
            covered.add(w >> 10)
        cpu = F00(imem, dmem)
        irq_after = IRQ_AFTER.get(name)
        steps = 0
        while steps < 100000:
            if irq_after is not None and steps == irq_after:
                cpu.irq = True
            phys = cpu._translate(cpu.pc, code=True)
            if phys is not None:
                instr = cpu.imem[phys]
                if instr >> 10 == OPCODES['JUMPRIMM'] and not instr & 0x3FF:
                    break
            if not cpu.step():
                break
            steps += 1
        if steps >= 100000:
            raise RuntimeError(f'{name} did not halt')
        expected[name] = {
            'steps': steps,
            'pc': cpu.pc, 'usr': cpu.usr, 'sr0': cpu.sr[0],
            'regs': cpu.regs,
            'uart': bytes(cpu.uart_out).decode('latin1'),
            'dmem_nonzero': {str(a): w for a, w in enumerate(cpu.dmem) if w},
            'irq_after_steps': irq_after,
            'imem_patch': ({str(symbols['BAD']): 0xFC00}
                           if name == 'illegal-opcode' else None),
            'code_words': max(imem) + 1 if imem else 0,
        }
    with open(os.path.join(OUT, 'expected.json'), 'w') as f:
        json.dump(expected, f, indent=1)
    all_ops = set(OPCODES.values())
    print(f'{len(expected)} instruction-suite programs, '
          f'{sum(e["steps"] for e in expected.values())} golden steps')
    print(f'opcode coverage in suite: {len(covered & all_ops)}/'
          f'{len(all_ops)} '
          f'(missing: {sorted(all_ops - covered)})')
    return expected


if __name__ == '__main__':
    build()
