#!/usr/bin/env python3
"""Assemble programs/*.f00, write hex images, and verify them on the
golden model (tools/f00_golden.py) against programs/manifest.json.

For each program in the manifest this:
  * assembles the source,
  * writes programs/images/<name>.hex (code image: one 4-hex-digit
    word per line, from the lowest to the highest code address,
    gaps filled with 0000) and programs/images/<name>.data.hex
    (same format for the data image, only if it is non-empty;
    load it at the manifest's data_org address),
  * checks the manifest entry / re-entry / load addresses against
    the assembler's symbol table where the manifest names symbols,
  * runs every manifest test on the golden model, feeding the test
    input to the UART, and compares the UART output byte-for-byte
    with the expected output. A test must also halt (reach a
    JUMPRIMM self-loop) within MAX_STEPS, so a program stuck
    polling for input that never comes fails instead of passing
    on a matching prefix.
  * prints code/data sizes against the memory budget:
    65536 code words + 65536 data words = 131072 words (256 KiB).

The monitor test runs with unified memory: one shared list backs
both imem and dmem, containing the monitor code and data images,
so words stored by its L command are fetched by its R command.
That mirrors the SoC backing memory the monitor assumes (see
programs/README.md). Other programs run Harvard, as assembled.

Usage:  python3 tools/build_programs.py
Exit status is non-zero if any assembly, address check or test
fails.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from f00_golden import OPCODES, F00, assemble  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROGRAMS = os.path.join(ROOT, "programs")
IMAGES = os.path.join(PROGRAMS, "images")
MAX_STEPS = 200000
BUDGET_WORDS = 65536 + 65536          # code words + data words
BUDGET_BYTES = BUDGET_WORDS * 2       # 16-bit words


def write_image(path, image):
    """Write addr->word dict as one %04X word per line, span-filled."""
    if not image:
        return 0
    lo, hi = min(image), max(image)
    with open(path, "w") as f:
        for addr in range(lo, hi + 1):
            f.write(f"{image.get(addr, 0) & 0xFFFF:04X}\n")
    return hi - lo + 1


def halted(cpu):
    instr = cpu.imem[cpu.pc & 0xFFFF]
    return instr >> 10 == OPCODES["JUMPRIMM"] and (instr & 0x3FF) == 0


def run_test(imem, dmem, unified, test_input):
    cpu = F00(imem, dmem)
    if unified:
        shared = [0] * 65536
        for addr, word in imem.items():
            shared[addr & 0xFFFF] = word & 0xFFFF
        for addr, word in dmem.items():
            shared[addr & 0xFFFF] = word & 0xFFFF
        cpu.imem = cpu.dmem = shared
    cpu.uart_in = list(test_input.encode("latin1"))
    steps = cpu.run(max_steps=MAX_STEPS)
    return steps, bytes(cpu.uart_out).decode("latin1"), halted(cpu)


def main():
    with open(os.path.join(PROGRAMS, "manifest.json")) as f:
        manifest = json.load(f)
    os.makedirs(IMAGES, exist_ok=True)
    failures = 0
    print(f"{'program':<10} {'code':>6} {'data':>6} {'words':>6} "
          f"{'bytes':>7} {'% budget':>9}  tests")
    print(f"{'':<10} {'words':>6} {'words':>6} {'total':>6} "
          f"{'total':>7} {'128K wds':>9}")
    for prog in manifest["programs"]:
        name = prog["name"]
        source_path = os.path.join(ROOT, prog["source"])
        with open(source_path) as f:
            imem, dmem, symbols = assemble(f.read())

        code_words = write_image(os.path.join(IMAGES, name + ".hex"), imem)
        data_words = 0
        data_path = os.path.join(IMAGES, name + ".data.hex")
        if dmem:
            data_words = write_image(data_path, dmem)
        elif os.path.exists(data_path):
            os.remove(data_path)

        # Address checks against the symbol table / image extents.
        checks = []
        if "entry" in prog:
            checks.append(("entry", prog["entry"], min(imem) if imem else None))
        if "data_org" in prog and dmem:
            checks.append(("data_org", prog["data_org"], min(dmem)))
        for key in ("reentry", "load_address"):
            symbol = prog.get(key + "_symbol")
            if symbol:
                checks.append((key, prog[key], symbols.get(symbol)))
        for label, want, got in checks:
            if want != got:
                failures += 1
                print(f"FAIL {name}: manifest {label}={want} but "
                      f"assembled value is {got}")

        results = []
        for test in prog["tests"]:
            steps, output, did_halt = run_test(
                imem, dmem, prog.get("unified_memory", False), test["input"])
            ok = output == test["expected_output"] and did_halt
            if not ok:
                failures += 1
            results.append(f"{test['name']}:{'PASS' if ok else 'FAIL'}"
                           f"({steps} steps)")
            if not ok:
                print(f"FAIL {name}/{test['name']}: halted={did_halt}")
                print(f"  input:    {test['input']!r}")
                print(f"  expected: {test['expected_output']!r}")
                print(f"  actual:   {output!r}")

        total_words = code_words + data_words
        print(f"{name:<10} {code_words:>6} {data_words:>6} "
              f"{total_words:>6} {total_words * 2:>7} "
              f"{100.0 * total_words / BUDGET_WORDS:>8.3f}%  "
              + " ".join(results))

    print(f"budget: 65536 code + 65536 data = {BUDGET_WORDS} words "
          f"({BUDGET_BYTES} bytes); sizes above are image spans "
          f"(gaps included), data loaded at data_org")
    if failures:
        print(f"{failures} failure(s)")
        return 1
    print("all programs assembled, images written, tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
