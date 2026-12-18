# F00 CPU VHDL Implementation

Complete 16-bit CPU in portable VHDL: the instruction state machine
(ISM) from Jeff Davies' original 1999 Abel design, translated to
VHDL and polished 18 Dec 2026, driving a datapath completed the same
day. It runs actual f00 code — the example programs in `../examples/`
execute on it under GHDL, verified against a golden ISA model.
See `DESIGN-DECISIONS.md` for every decision and its rationale.

## Files

- **`f00_cpu_top.vhd`** — top level: core + virtual UART decode at
  data physical address 0x7FFF (store pulses `UART_TX_VALID`, load
  returns `UART_RX_DATA`). Harvard external memory ports.
- **`f00_cpu.vhd`** — CPU core. The ISM sequences each instruction;
  the datapath performs the architectural action on the terminal
  state. PC, IR, flags (USR carry/zero/overflow), supervisor
  registers SR0–SR3, trap/interrupt entry, freeze.
- **`ism.vhd`** — instruction state machine, ~75 states, sequences
  for every instruction including rotates/shift-through-carry,
  SYSCALL, SUPERSWAP and hardware-interrupt entry.
- **`f00_alu.vhd`** — combinational ALU: ADD/SUB (carry=borrow),
  AND/OR/NOT, shifts, rotates, rotate-through-carry, overflow.
- **`f00_regfile.vhd`** — 32×16 register file, dual async read,
  sync write. R0 is a normal register.
- **`f00_mmu.vhd`** — 512-entry MMU (256 code + 256 data, 256-byte
  pages), supervisor bypass, valid/write-enable/physical-page
  entries via SUPERSWAP SR3/SR4, faults trap.
- **`f00_bram.vhd`** — synchronous block-RAM-friendly memory.
- **`control.vhd`** — earlier ISM wrapper, kept for reference; the
  core in `f00_cpu.vhd` supersedes it.
- **`ism_directed_tb.vhd`** — directed ISM testbench, 37 checks.
- **`verify/run_golden.py`** — golden-model verification harness.
- Xilinx-primitive `*.VHD` files are historical (need UNISIM);
  `online/` holds older EDA-Playground sketches, superseded by the
  core above. Neither is needed to build the CPU.

## Canonical encoding

Opcode = bits 15..10, operand1 (Ra) = bits 9..5, operand2 (Rb,
destination) = bits 4..0. JUMPRIMM* bits 9..0 = signed offset from
the jump's own PC; LOADIMM immediate is the following word. The
VHDL, web IDE assembler/simulator, golden model and Programmer's
Reference all agree on this as of 18 Dec 2026 (they did not before —
see DESIGN-DECISIONS.md).

## Run the tests

```bash
cd F00-CPU-Project/vhdl-implementation
./run-tests.sh        # needs ghdl + python3; GHDL=/path/to/ghdl
node ../tools/test_web_ide.js   # web IDE assembler/simulator checks
```

Expected: `DIRECTED TESTS: ALL PASS`, `GOLDEN TESTS: ALL PASS`,
`WEB IDE TESTS: ALL PASS`. The golden harness runs the four example
programs, directed syscall/illegal/interrupt/MMU/shift/jump programs
and 20 randomised programs on the VHDL CPU and compares registers,
flags, PC, UART output and a data-memory checksum against
`../tools/f00_golden.py`.

## Memory timing / FPGA notes

Synchronous-read Harvard memories: instruction address presented
during fetch, data latched at the end of the second fetch state;
LOADIMM immediate address (PC+1) presented in LOADIMM1/2, latched
end of LOADIMM2; data address presented from LOAD1/STORE1, load
data sampled end of LOAD3, store write-enable asserted in STORE3
(and in trap-push states). `f00_bram` meets this directly; attach
one to each memory port, drive CLK/RESET_N, and stream UART bytes
out. That is enough to run code on e.g. a Tang Nano 9K (Gowin
GW1NR-9) or Arty A7 (Artix-7): program the instruction BRAM with
assembled words (`tools/f00_golden.py` assembles; the web IDE
assembler produces the same encoding).

Resource/Fmax: **estimates only, no synthesis run recorded yet** —
expect roughly 1,500–3,000 LUTs plus block RAM (memories + MMU
tables), Fmax comfortably above 50 MHz for this multi-cycle design
(~5–8 cycles/instruction). Record real numbers here after a
Gowin/Vivado run; do not quote the estimates as measurements.

## Next steps

Synthesis on a real board (Tang Nano 9K first), then f64: the
64-bit out-of-order speculative successor
(`../../docs/F00-64-OOO-PROPOSAL.md`).

## SoC (Tang Nano 9K target)

`soc/` contains the system around the core: unified RAM serving
both Harvard ports (von Neumann behaviour, so the monitor/DOS can
load and run programs), a real 8N1 UART wired to the CPU's virtual
UART at `0x7FFF`, an SPI master and an SD-card controller
(CMD0/8/ACMD41/58 init, CMD17 read, CMD24 write) memory-mapped at
`0x7FF0`–`0x7FF7`, PSRAM bank register reserved at `0x7FF8`. See
`soc/README.md` for the register map and testbenches, and
`../documentation/MEMORY-MAP.md` for the board memory map, boot
sequence and stretch peripherals (PSRAM controller, HDMI text
console, PS/2 keyboard — documented, not implemented). Synthesis
and real-board bring-up have not been run yet; LUT/Fmax figures
anywhere in this repo are estimates until then.
