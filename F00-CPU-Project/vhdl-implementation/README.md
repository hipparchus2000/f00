# F00 CPU VHDL Implementation

Instruction state machine (control unit) for the F00 16-bit CPU,
translated from the original 1999 Abel HDL design, polished and
GHDL-verified 18 Dec 2026. See `DESIGN-DECISIONS.md` for the polish
decisions and honest scope.

## Status — verified scope

- **`ism.vhd`** — instruction state machine, ~57 states, control
  sequences for MOVE/LOAD/STORE/LOADIMM/ADD/SUB/AND/OR/NOT/SHIFTL/
  SHIFTR/JUMPABS/JUMPREL/JUMPRIMM(+C/Z/O)/SYSCALL/SUPERSWAP and
  hardware-interrupt entry. Compiles clean under GHDL `--std=08`.
- **`control.vhd`** — wrapper interfacing the ISM to a datapath.
- **`ism_directed_tb.vhd`** — directed testbench (reset, fetch, MOVE
  cycle-by-cycle, illegal opcode, SYSCALL, SUPERSWAP, ADD, conditional
  jumps gated on flags, interrupt entry, async reset). All checks pass.
- **Not yet in VHDL:** datapath, ALU, register file, MMU. No
  instruction's architectural effect is verified; full-ISA execution
  exists only in the web IDE simulator (`../web-ide/`).
- **`f00_cpu_top.vhd`** — incomplete sketch using Xilinx IP entities
  that are not in this tree; does not elaborate. Kept as a sketch.
- Xilinx-primitive `*.VHD` files need the UNISIM library and are not
  GHDL-testable. No synthesis, LUT or Fmax claim is made for this tree.

## Run the tests

```bash
cd F00-CPU-Project/vhdl-implementation
./run-tests.sh        # needs ghdl on PATH; GHDL=/path/to/ghdl to override
```

Expected: every check `PASS` and `DIRECTED TESTS: ALL PASS`.

## Decode format

Opcode = `IBUS(15 downto 10)`, operand1 = `IBUS(9 downto 5)`,
operand2 = `IBUS(4 downto 0)`. Conditional jumps take `FLAG_CARRY` /
`FLAG_ZERO` / `FLAG_OVERFLOW` inputs. Rationale and other polish
decisions: `DESIGN-DECISIONS.md`.

## Next steps

Golden ISA model and randomised checking (stage 0 of
`../../docs/F00-64-OOO-PROPOSAL.md`), then datapath/ALU/register file,
then f00/64: 64-bit out-of-order speculative successor.
