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
