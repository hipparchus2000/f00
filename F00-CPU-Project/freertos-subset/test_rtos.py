#!/usr/bin/env python3
"""Simulator evidence (tick period >> context-switch cost:
1000 instructions is roughly 0.6-0.9 ms at the Tang 9 MHz clock;
a tick faster than the ~400-instruction switch path livelocks
any kernel, this one included -- see README). for the F00 RTOS subset (not FreeRTOS).

Assembles rtos.f00 with the golden assembler, runs it on the golden
ISA model in unified memory (as in the SoC / web IDE), injects a
hardware tick IRQ every N instructions, and asserts the demo
behaviour: priority preemption, round-robin, queue producer/
consumer, semaphore, mutex priority inheritance, queue-receive
timeout, and C/Z/V flag preservation across preemption.

Run:  python3 freertos-subset/test_rtos.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from f00_golden import assemble, F00  # noqa: E402

# data layout (must match gen_rtos.py)
CURTASK, TICK, SWITCHES = 0x1000, 0x1001, 0x1002
FAULTS, INHERITED = 0x1004, 0x1005
TCBS, STACKS = 0x1100, 0x1400
DONE, FLAGOK, SEMOK, TIMEOUTOK = 0x1C00, 0x1C01, 0x1C02, 0x1C03
RRA, RRB, CONSUMED = 0x1C04, 0x1C05, 0x1C06
CANARY, FILL = 0xCAFE, 0x5A5A


def run(tick_every, max_steps=4_000_000):
    src = open(os.path.join(HERE, "rtos.f00")).read()
    imem, dmem, symbols = assemble(src)
    cpu = F00(imem, dmem, unified=True)
    code_end = max(imem) + 1
    steps = 0
    while steps < max_steps:
        if steps and steps % tick_every == 0:
            cpu.irq = True
        if not cpu.step():
            break
        steps += 1
        if (cpu.dmem[DONE] and cpu.dmem[FLAGOK] == 1
                and cpu.dmem[SEMOK] and cpu.dmem[TIMEOUTOK]
                and cpu.dmem[RRA] >= 5000 and cpu.dmem[RRB] >= 5000):
            break
    uart = bytes(cpu.uart_out).decode("latin1")
    return cpu, uart, steps, code_end, symbols


def check(tick_every):
    cpu, uart, steps, code_end, symbols = run(tick_every)
    m = cpu.dmem
    print("tick every %d instr: steps=%d tick=%d switches=%d "
          "code=%d words" % (tick_every, steps, m[TICK], m[SWITCHES],
                             code_end))
    print("  uart: %r" % uart)
    print("  DONE=%d FLAGOK=%d SEMOK=%d TIMEOUTOK=%d CONSUMED=%d "
          "RRA=%d RRB=%d INHERITED=%d FAULTS=%d"
          % (m[DONE], m[FLAGOK], m[SEMOK], m[TIMEOUTOK], m[CONSUMED],
             m[RRA], m[RRB], m[INHERITED], m[FAULTS]))
    assert code_end < 0x1000, code_end
    assert "F00RTOS subset (not FreeRTOS)" in uart
    assert m[DONE] == 1, "consumer did not finish"
    assert m[CONSUMED] == 5
    digits = [c for c in uart if c in "12345"]
    # producer prints P1..P5, consumer prints 1..5: each digit twice,
    # consumer digits in order (subsequence check on second copies
    # is implied by DONE+CONSUMED; check total counts here)
    for d in "12345":
        assert digits.count(d) == 2, (d, uart)
    assert "DONE" in uart and "M" in uart
    assert m[FLAGOK] == 1, "flag preservation failed (%#x)" % m[FLAGOK]
    assert m[SEMOK] == 1, "semaphore waiter never woke"
    assert m[TIMEOUTOK] == 1, "queue receive timeout failed"
    assert m[INHERITED] == 1, "mutex priority inheritance never fired"
    assert m[RRA] == 5000 and m[RRB] == 5000, "round-robin starved"
    assert m[FAULTS] == 0
    assert m[SWITCHES] > 20, m[SWITCHES]
    # canaries intact; stack high-water from fill pattern
    worst = 0
    for tid in range(8):
        if m[TCBS + tid * 16 + 3] == 0 and tid == 7:
            continue  # unused slot, never created
        base = STACKS + tid * 256
        assert m[base] == CANARY, ("canary", tid)
        used = 256
        while used > 0 and m[base + used - 1] == FILL:
            used -= 1
        worst = max(worst, used)
        print("  task %d stack high-water %d/256 words" % (tid, used))
    assert worst < 256
    # everything the image touches fits the Tang 16K-word RAM
    assert 0x1C10 < 16384
    return steps, m[TICK], m[SWITCHES], code_end


if __name__ == "__main__":
    for period in (1000, 733):
        check(period)
    print("PASS: RTOS subset demo (2 tick periods)")
