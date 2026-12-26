# F00 RTOS subset (FreeRTOS-style) — not FreeRTOS

A preemptive real-time kernel for the F00, written from scratch in
generated F00 assembly (`gen_rtos.py` → `rtos.f00`, house style as
`dos/gen_dos.py` / `unix/gen_kernel.py`), implementing the core
semantics of a minimal FreeRTOS configuration:

- fixed-priority preemptive scheduling, round-robin time slicing
  among equal priorities, idle task;
- tick delays (`RTOS_DELAY`), yield, task create/exit (8 tasks,
  static TCBs and stacks, stack canary + bounds check on switch);
- blocking queues (4 queues, up to 16 words, send/receive with
  poll / timeout / wait-forever, highest-priority waiter woken,
  yield if a higher-priority task is woken);
- binary/counting semaphores (4) and mutexes (2) with priority
  inheritance;
- nested critical sections (interrupt masking with a per-task
  nesting count, restored correctly across blocking calls);
- full context save/restore including the C/Z/V flags (see below).

## Honesty boundary: this is not FreeRTOS

No FreeRTOS source code is used, ported or translated, and the API
names are `RTOS_*`, not `xTaskCreate` etc.  The actual FreeRTOS
kernel cannot be built for the F00 today, for reasons that are
about the toolchain, not memory:

1. **There is no C compiler for the F00** (the same gate stated in
   `unix/README.md` for a literal V6 port).  FreeRTOS is C
   (`tasks.c`, `queue.c`, `list.c`, a heap, plus a port layer);
   without a compiler there is nothing to port *with*.  Writing a
   C compiler good enough for unmodified FreeRTOS — structs,
   function pointers, 32-bit `TickType_t`, varargs-free but
   macro-heavy headers, `memcpy`/`memset` — is a project in its
   own right, far larger than this kernel.
2. **The F00 is word-addressed with no byte load/store.**  A C port
   would need `char` = 16 bits (there is precedent: TI C28x DSP
   ports do this), with all the string/queue item-size consequences
   that follow.  Possible, but it is compiler ABI work.
3. **No multiply/divide and only 1-bit shifts**, so compiled C
   would be several times larger than on a Cortex-M, where a
   minimal FreeRTOS is roughly 5–10 KB of ROM and ~1 KB of RAM
   plus task stacks (FreeRTOS FAQ figures).  Extrapolating to F00
   code density (every constant is a 2-word `LOADIMM`, 32-bit
   arithmetic is multi-instruction), a real port would plausibly
   land at 6–12K words of code: comfortable in the simulator's
   64K words, but most or all of the Tang Nano 9K's 16K-word RAM
   before the application.  That is an estimate, labelled as such;
   this subset is the measured baseline: **3,220 words** of
   boot+kernel+API code (706 more for the demo), data/stack area
   0x1000–0x1BFF, everything inside the Tang 16K-word window.
4. **The Tang design has no periodic timer interrupt yet** — the
   only IRQ source wired up is the user button
   (`vhdl-implementation/tang/f00_tang_top.vhd`).  A tick needs a
   small timer counter added to the VHDL.  In the simulator the
   test harness injects the tick IRQ, which is what the evidence
   below covers.  Nothing here has run on hardware.

If an F00 C compiler appears, a real FreeRTOS port becomes a
conventional port-layer job (initial stack frame, yield, tick ISR,
critical sections) and this kernel's frame layout and flag
handling are the reference for it.  Until then, calling this
"FreeRTOS" would be false, so it isn't.

## The flag problem

The USR flag register (C/Z/V) cannot be read or written by any
instruction: `SUPERSWAP` reaches SR0–SR4 only, and the VHDL ISM's
`ENABLE_USR_TO_BUS/FROM_BUS` signals are tied off.  A naive
preemptive kernel corrupts any task interrupted between e.g. `SUB`
and `JUMPRIMMZ`.  This kernel captures C/Z/V at trap entry with an
8-way branch tree of `JUMPRIMMC/Z/O` before any flag-modifying
instruction executes, and restores them on resume by synthesising
C,V with one `ADD`/`SUB` and fixing Z with an `AND` (which
preserves C,V).  The demo flag task verifies all eight C/Z/V
combinations survive tick preemption.  Exposing USR as
`SUPERSWAP SR5` in a future ISA revision would delete ~90 words
and a chunk of switch latency; recommended.

Two further traps found while building this, both now handled and
worth knowing for any F00 interrupt code:

- Reading SR0 by swapping it with 0 clears the supervisor bit and
  the next `SUPERSWAP` traps as illegal.  Swap with `SR_SUPER`.
- The context frame must not be written at SP: a tick can land
  mid-push (after `STORE`, before SP increments) or mid-pop
  (after SP decrements, before `LOAD`), when the word at SP is
  live.  The frame goes at SP+1..SP+32 and resume restores
  SP = frame_base−1.

Register taken from tasks: **R29 is kernel-reserved** (the
trap/resume path's one scratch register).  R28 is the stack
pointer (grows up, as in the DOS), R30 return address, R31 call
target.  Tasks run in supervisor mode with the MMU bypassed, like
DOS programs; there is no memory protection between tasks.

## Measured behaviour (simulator)

```
$ python3 freertos-subset/gen_rtos.py     # regenerates rtos.f00
$ python3 freertos-subset/test_rtos.py
tick every 1000 instr: steps=391964 tick=345 switches=204 code=3926 words
  uart: 'F00RTOS subset (not FreeRTOS)\n1P12P23P34P45P5DONE\nM'
  DONE=1 FLAGOK=1 SEMOK=1 TIMEOUTOK=1 CONSUMED=5 RRA=5000 RRB=5000
  INHERITED=1 FAULTS=0
tick every 733 instr: steps=773928 tick=964 switches=559 ...
PASS: RTOS subset demo (2 tick periods)
```

The demo is a producer (prio 3) queueing 1..5 to a consumer
(prio 4), a semaphore waiter (prio 2) holding a mutex the producer
then blocks on (priority inheritance fires, `INHERITED=1`), two
equal-priority spinners round-robining to 5000 each, a
queue-receive timeout, and the flag-preservation task.  Stack
high-water marks are ~100/256 words per task (the 32-word context
frame plus call depth; stacks could shrink to 128 words).

Context-switch cost, measured trap-entry to resume-tail over the
demo: **~580 instructions average** (includes tick wake scans
when tasks are sleeping).  At the Tang 9 MHz clock and 5–8 cycles
per instruction that is roughly 320–520 µs — this CPU is slow and
the kernel scans TCBs linearly.  A 1 kHz tick would spend a third
to a half of the CPU switching; **100–250 Hz is the sensible tick
rate** on Tang hardware unless the switch path is optimised or
the ISA gains USR access / register-save assist.  A tick period
shorter than the switch path livelocks (pending IRQ re-traps
before the task runs), as it would any kernel.

## BSD TCP/IP stack: assessment

Not feasible on the F00 as it stands, and not close:

- A BSD-derived stack (4.4BSD `netinet` + sockets + mbufs) is
  tens of thousands of lines of C.  Even lwIP — the small
  embedded stack, not BSD — needs around 40 KB of code ROM and
  tens of kilobytes of RAM on a 32-bit MCU; uIP gets to ~5 KB /
  ~200 B only by giving up most of TCP.  The Tang has 32 KiB of
  main RAM total (16K words) shared by code, data and stacks,
  and there is no Ethernet MAC on the Tang Nano 9K.
- The same blockers as FreeRTOS apply first: no C compiler,
  word-addressed memory, no byte operations, checksums and
  32-bit sequence arithmetic in 1-bit-shift assembly.
- Realistic routes if networking is wanted: (a) offload to a
  companion chip (ESP32 over UART/SPI, AT commands or SLIP) with
  a small F00-side shim task — the RTOS subset above is enough to
  host that; (b) after a C compiler exists, uIP-class stack over
  SLIP in the simulator's 64K words.  A literal BSD stack port
  should not be promised.

## DOS on top of the RTOS: assessment

Feasible in the simulator with adaptation; not unmodified, and
not on Tang RAM alongside a loaded program:

- The DOS owns the trap vector (SYSCALL exit/API), uses R28 as
  its stack and R29/R30 for calls, polls console/SD, and runs
  programs in supervisor mode.  As an RTOS task it would need:
  the kernel to multiplex the trap vector and forward DOS
  syscalls, R29 given up (kernel-reserved here), and yields in
  its polling loops (getkey/SD wait) or it starves lower
  priorities — it would still preempt correctly on tick, but a
  polling DOS at high priority makes the RTOS pointless.
- Memory: DOS occupies 0x0000–0x1FFF and its loaded program
  0x2000–0x3FFF, i.e. the whole Tang 16K words.  Kernel (3.2K
  words) + TCBs/stacks (~3K words) do not fit alongside without
  PSRAM execution or overlays.  In the simulator's 64K words
  there is room to spare.
- The reverse layering (RTOS programs as DOS `.F00` files, one at
  a time) works today in principle: the kernel+demo image is
  self-contained below 0x2000.

## Limits, stated plainly

- Simulator-verified only; no hardware run, no timer VHDL, no
  Gowin fit attempted for a timer addition.
- 8 tasks, 4 queues, 4 semaphores, 2 mutexes, static allocation
  only (no heap), 16-bit tick (wraps; delay/timeout comparisons
  are wrap-safe within 32767 ticks).
- No software timers, event groups, task notifications, stream
  buffers, tickless idle, or ISR-safe API variants — a minimal
  subset, deliberately.
- Mutex priority inheritance restores the owner to base priority
  on unlock and re-raises for a remaining waiter; chained
  inheritance through multiple mutexes is not tracked.
- Illegal instruction kills the offending task (prints `!`);
  stack canary/bounds failure halts with `S`.  No recovery.
- API routines clobber R4–R27 (caller-saved); R25–R27 are
  preserved across preemption but not across API calls.
