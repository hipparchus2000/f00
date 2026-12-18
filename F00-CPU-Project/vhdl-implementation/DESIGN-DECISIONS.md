# f00 VHDL design decisions — 18 Dec 2026 polish

Jeff Davies approved polishing f00 ("yes go ahead", 18 Dec 2026) after
GHDL verification found the VHDL did not compile as-is and README claims
overstated verified status. Decisions below are the smallest sensible
engineering choices consistent with
`documentation/F00-CPU-Programmers-Reference.md`. They are Jeff's design:
each is reversible if he disagrees.

## Verified scope (honest)

- `ism.vhd` — instruction state machine (control unit), ~57 states,
  sequences for MOVE/LOAD/STORE/LOADIMM/ADD/SUB/AND/OR/NOT/SHIFTL/
  SHIFTR/JUMPABS/JUMPREL/JUMPRIMM(+C/Z/O)/SYSCALL/SUPERSWAP/interrupt.
- `control.vhd` — wrapper interfacing ISM to a datapath that does not
  exist in this tree yet.
- `ism_directed_tb.vhd` — directed tests, all passing under GHDL.
- No datapath, ALU, register file or MMU in VHDL yet, so no
  instruction's architectural effect is verified. Full-ISA execution
  exists only in the web IDE simulator.
- `f00_cpu_top.vhd` is an incomplete sketch (Xilinx IP entities absent)
  and does not elaborate; marked as such in its header.
- Xilinx-primitive `*.VHD` files need the UNISIM library; not GHDL-
  testable here. No synthesis or Fmax claim is made.

## Decisions

1. **Decode format.** Opcode = `IBUS(15 downto 10)` (6 bits),
   operand1 = `IBUS(9 downto 5)`, operand2 = `IBUS(4 downto 0)`.
   6+5+5 = 16, no overlap. This matches the existing opcode constants
   (SYSCALL `110000`, SUPERSWAP `100000`, AND `100001`, LOADIMM
   `010000` — the "format" bits are simply the top bits of the opcode).
   Previously opcode was `IBUS(13 downto 8)`, overlapping operand1.
   Note: the web IDE assembler's encoding for opcodes above 15 and the
   Programmer's Reference format diagrams do not perfectly agree with
   this; reconciling assembler/simulator encoding with the VHDL is a
   follow-up for Jeff.
2. **Flag inputs.** Added `FLAG_CARRY`, `FLAG_ZERO`, `FLAG_OVERFLOW`
   inputs; JUMPRIMMC/Z/O assert `LOAD_PC` only when the flag is set.
   Previously conditional jumps were unconditional.
3. **SUPERSWAP outputs.** Read superreg (address from instruction
   word), latch user register, write back both. Previously fell into
   the `others` branch driving RESET-like outputs.
4. **JUMPRIMMO outputs.** Same sequence as JUMPRIMMC/Z, gated on
   overflow. Previously no output case.
5. **INTERRUPT.** Entry sequence INTERRUPT1/2 sampled at IFETCH1:
   set superbit, save PC via superreg write, vector through SR2 —
   mirroring SYSCALL, per Programmer's Reference interrupt processing.
   Previously the input was unused.
6. **Illegal opcode.** `UC_LOAD_ILLEGAL` asserted in IFETCH3 for
   unknown opcodes; recovery to IFETCH1 unchanged.
7. **`others` output branch** is now neutral defaults, not RESET-like.
8. **Compile fixes.** Internal signals renamed (`opcode_i` etc., VHDL
   is case-insensitive); four missing outputs declared
   (`ENABLE_UP_REGADDR_TO_REG`, `ENABLE_TEMP_TO_ALU`, `INCREMENT_PC`,
   `UPDATE_FLAGS`).

## Running the tests

```bash
cd F00-CPU-Project/vhdl-implementation
./run-tests.sh        # needs ghdl on PATH
```

Analyses `ism.vhd`, `control.vhd`, `ism_directed_tb.vhd` with
`--std=08`, elaborates and runs the directed testbench. Expected:
every check PASS and `DIRECTED TESTS: ALL PASS`.

## Completion — 18 Dec 2026 (Jeff: "lets finish f00 as vhdl")

The polish changes above had **not** rippled to the web IDE or
simulator. Reconciling all four descriptions found:

- VHDL decode: 6-bit opcode in bits 15..10 (polish decision 1).
- Web IDE assembler: emitted `format<<14 | opcode<<10`, double-
  counting the format bits. For opcodes < 16 that produced words the
  VHDL decodes as different instructions (MOVE assembled to OR);
  for opcodes >= 32 it accidentally matched the VHDL.
- Web IDE simulator: decoded only bits 13..10 as opcode, so
  AND/OR/NOT/SUPERSWAP/SYSCALL/rotates could never execute (they
  decoded as STORE/MOVE/SHIFTL/LOAD). The disassembler already used
  the canonical 6-bit field.
- Programmer's Reference: format diagrams showed 2 format bits plus
  a 6-bit opcode (18 bits total); encoding strings likewise.
- Assembler JUMPRIMM with a label emitted the absolute address, not
  the PC-relative offset the simulator/VHDL use, so label jumps
  (including every `HALT: JUMPRIMM HALT`) went to the wrong place.
- Simulator memory was unified (ROM below 0x8000, RAM above) rather
  than Harvard; SYSCALL did not save the return PC and landed at
  SR2+1; illegal instructions halted instead of trapping; flag
  updates cleared carry on logic ops and shifts-right.

**Canonical encoding** is the VHDL one: opcode bits 15..10,
operand1 bits 9..5, operand2 bits 4..0, destination operand2,
JUMPRIMM* signed 10-bit offset from the jump's own PC, LOADIMM
immediate in the following word. Assembler, simulator, disassembler,
Reference and golden model (`tools/f00_golden.py`) now all implement
exactly that, plus identical semantics for flags, traps, MMU and
SUPERSWAP. `examples/fibonacci.f00` was rewritten: its counter-
restore logic printed `0` forever under correct semantics.

### Datapath completion decisions

9. **Architecture.** ISM remains the sequencer; `f00_cpu.vhd`
   datapath executes architecturally on each instruction's terminal
   state. Portable VHDL only — the Xilinx-IP top sketch was replaced
   by a real top (`f00_cpu_top.vhd`, core + UART decode).
10. **Rotate/shift-through-carry** ISM sequences added (opcodes
    37–42 had none). SHIFTLC/ROTATELC and SHIFTRC/ROTATERC are the
    same 17-bit rotate-through-carry under two mnemonics.
11. **Flags.** USR bit0 carry, bit1 zero, bit2 overflow (Reference
    left overflow homeless). ADD/SUB set C/Z/V, SUB carry = borrow;
    logic sets Z only; shifts/rotates set C/Z.
12. **Traps.** SYSCALL/illegal/MMU-fault/interrupt push the return
    PC at data-memory [SR1] and increment SR1 (SR1 = trap stack
    pointer), set supervisor, clear interrupt-enable, PC ← SR2.
    SYSCALL return PC is PC+1 and sets softint, clears
    freeze/illegal; illegal/fault set the illegal bit; interrupt is
    taken only when interrupt-enable is set, sampled between
    instructions. No dedicated stack pointer register.
13. **MMU.** 512 entries as the Reference says; entry format
    defined here (valid / write-enable / physical page), accessed
    via SUPERSWAP SR3 (index, bit8 = code table) and SR4 (entry).
    All invalid at reset. Faults trap as illegal.
14. **User-mode return** is explicit: clear the supervisor bit via
    SUPERSWAP SR0. Jumps do not restore user mode (Reference
    corrected). Freeze bit halts architectural progress until an
    enabled interrupt or reset.
15. **JUMPREL** register offset is signed. **WORD/DATAORG** data
    goes to data memory (Harvard), in assembler, simulator and
    golden model alike.

### Verification

`verify/run_golden.py`: 4 example programs, directed
syscall/illegal/interrupt/MMU-user/MMU-fault/shifts/jumps programs
and 20 randomised programs run on the VHDL CPU under GHDL and
compared against the golden model (registers, USR, SR0, PC, UART,
data-memory checksum). `tools/test_web_ide.js` runs the same
examples through the web IDE assembler+simulator headlessly.
ISM directed tests (37 checks) still pass. No synthesis run yet:
LUT/Fmax figures in the README are labelled estimates.

16. **Unified memory (Jeff, 18 Dec 2026).** Harvard ports, von
    Neumann backing: the SoC maps instruction fetch and data access
    to the same physical RAM so the monitor/DOS can load and run
    programs (self-modifying code possible). The web IDE simulator
    models the same single array; the golden model keeps separate
    memories by default with a unified mode for program tests. Tang
    Nano 9K map, PSRAM banking, boot sequence and stretch
    peripherals (HDMI console, PS/2 keyboard) are recorded in
    `documentation/MEMORY-MAP.md`. BSRAM (468 Kbit) holds a
    generic-sized RAM window (8K words default in the SoC); the
    8 MB PSRAM is banked expansion/RAM disk/framebuffer, controller
    not yet implemented.
