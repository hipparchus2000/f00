# f00 instruction test suite

Per-instruction directed programs, each ending in a self-jump halt
with its evidence in registers / data memory / UART output.
`expected.json` holds the golden-model architectural state
(registers, USR, SR0, PC, UART, nonzero data memory) for each.

The same programs run identically in three places — this is the
regression gate for f00, and later for f64:

```bash
python3 tools/instruction_suite.py   # regenerate .f00 + expected.json
node tools/test_web_ide.js           # web IDE assembler + simulator
cd vhdl-implementation && ./run-tests.sh   # VHDL CPU under GHDL
                                       # (suite + examples + randomised)
```

Coverage: 17 programs, 304 golden steps, **25/25 opcodes** —
ALU add/sub edge cases (carry/zero/overflow), logic flag rules,
shifts, rotates and rotate-through-carry, carry chaining,
conditional branches taken/not-taken for C/Z/V, absolute/relative/
immediate jumps, load/store addressing and data WORD images,
manual stack with nested call/return, SYSCALL trap/return, illegal
opcode trap, supervisor/user protection, MMU translation and
faults, hardware interrupt entry/return, MOVE/LOADIMM operand
order. Randomised instruction-stream comparison against the golden
model (20 programs × ~300 instructions) runs in the GHDL harness.
