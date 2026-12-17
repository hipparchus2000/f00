# f00 → 64-bit out-of-order: a proposal

*17 December 2026. Jeff's framing: "a bit silly, but why not."*
*Status note: f00's repo contents could not be inspected in the run
that produced this (GitHub connector rate-limited, HTTP 429), so
this is written from Jeff's description — a 16-bit CPU in VHDL,
previously checked in an online EDA tool — plus general practice.
Stage 0 below fixes that. GHDL 4.1.0 is now installed locally and
smoke-tested; see README.md in this folder.*

## The honest headline

Going from a 16-bit in-order core to a 64-bit out-of-order (OOO)
speculative core with FP SIMD and supervisor/user modes is not an
"improvement" to f00, it is a new processor that happens to share
ancestry — roughly the jump from a 68000 to a Pentium Pro, done by
one person plus an AI. It is absolutely doable as a staged hobby
programme, and each stage is independently satisfying and
demonstrable. It will never be commercially sensible against a
£5 ARM chip, and that does not matter: the value is learning,
portfolio, and — the genuinely interesting bit — a machine whose
entire stack Jeff owns, potentially running LenaOS on Jeff's own
silicon-in-FPGA. That last point is the real prize and should
shape decisions: design the ISA so a small OS can live on it.

Effort below is in "Jeff+Muse sessions" — evenings of directed
work with verification — not person-years of solo hand-coding,
because that is how LenaOS got built. Even so, OOO is where
verification, not typing, eats the time.

## Stage 0 — Verify f00 as-is (days)

1. Fetch the repo, inventory: entities, packages, testbenches,
   assembler, target board if any, licence.
2. Analyse/elaborate/run under local GHDL (`--std=08`, fall back
   to 93/02 if needed). Fix portability nits the online tool
   forgave (uninitialised signals, `std_logic_arith` vs
   `numeric_std`, file I/O in testbenches).
3. If no self-checking testbench: write one — reset state, every
   ALU op, branches taken/not, load/store, stack/call if present,
   interrupt entry/return if present — asserting architectural
   state, not eyeballing waveforms. Waveforms (VCD) for debug.
4. Golden model: a ~300-line Python ISA simulator executing the
   same programs; diff final registers/memory against VHDL.
   This artefact pays for itself at every later stage.
5. Synthesis sanity: GHDL `--synth` or Yosys+GHDL plugin; confirm
   it is synthesisable RTL, note LUT/FF/BRAM and Fmax estimate.

Exit criterion: green self-checking tests + golden-model match,
committed (with Jeff's approval) so f00 is a known-good base.

## ISA design for the 64-bit descendant ("f64")

Decide once, write down, freeze early — ISA churn is the classic
hobby-CPU killer.

- **Registers:** 32 × 64-bit GPRs, r0 = zero (RISC-V style) or
  r0 = stack pointer convention; separate FP/vector register file
  32 × 256-bit (see SIMD). PC 64-bit. Little-endian.
- **Encoding:** fixed 32-bit instructions (decode simplicity beats
  density; optional 16-bit compressed subset later, à la RVC,
  only if code size ever matters). Load/store architecture,
  3-operand ALU, register+immediate forms, PC-relative branches
  ±1 MB, jump-and-link, `AUIPC`-style PC-relative address build.
- **Addressing:** base+12/16-bit signed offset for loads/stores;
  byte/half/word/doubleword, sign/zero extend; unaligned access
  either traps (simpler, OS fixes) or handled in LSQ (later).
- **Atomics:** LR/SC or AMO subset eventually — needed for any
  SMP/OS lock; can defer to supervisor stage.
- **FP scalar:** IEEE 754 binary32 + binary64, FMA, fused
  multiply-add, round-to-nearest first, other modes + flags
  (invalid/div0/overflow/underflow/inexact) in an FCSR. Subnormals:
  flush-to-zero option for FPGA sanity, documented honestly.
- **SIMD ("FP SSX"):** 128-bit vectors first (4×f32, 2×f64,
  16×i8 … 2×i64), widen datapath to 256-bit later without ISA
  change if encoding reserves it. Ops: add/mul/FMA, shuffle/
  permute, load/store vector, broadcast, compare+mask, integer
  saturating adds (media), dot-product (ML-ish). Mask registers
  (AVX-512 style, simplified) beat predication flags.
  Honest note: SIMD is the easiest part to bolt on and the
  hardest to feed — it wants cache bandwidth.
- **System:** CSRs (status, cause, EPC, trap vector, timer,
  cycle/instret counters), `ECALL`/`EBREAK`, `MRET`/`SRET`-style
  returns, WFI, fence instructions (`FENCE`, `FENCE.I`).

Alternatively — and worth one honest paragraph — adopt **RISC-V
RV64GC + V** encoding and skip ISA design entirely, gaining GCC/
LLVM, Linux, and test suites for free. The cost is it stops
being *Jeff's* ISA. Given LenaOS already targets x86_64/ARM64, a
RISC-V f64 could one day run a LenaOS port with a real compiler;
a bespoke ISA needs a compiler backend (LLVM target: weeks) or
hand-written assembly forever. Recommendation: bespoke if the
fun is the ISA; RISC-V encoding if the fun is the machine + OS.
A hybrid — RISC-V-compatible subset, Jeff's extensions in custom
opcode space — gets most of both.

## Microarchitecture stages

### Stage 1 — 64-bit in-order pipelined (weeks)

Classic 5-stage (IF/ID/EX/MEM/WB), later 7-stage splitting cache
access. Forwarding, hazard interlocks, branch resolved in EX
(2-bubble penalty), static predict-not-taken then 2-bit counters.
I/D caches: 8–16 KB, 2-way, 64 B lines, BRAM-backed. This stage
alone is a respectable CPU and the right place to freeze the ISA.
Est. 8–15k LUTs on Artix-7, 50–80 MHz FPGA.

### Stage 2 — Superscalar in-order (weeks)

2-wide fetch/decode/issue, dual ALU, one load/store port (later
two), simple scoreboard. Mostly an exercise in decode bandwidth
and bypass networks. Est. 15–25k LUTs, 50–70 MHz.

### Stage 3 — Out-of-order (the big one; months of evenings)

- **Rename:** RAT mapping 32 architectural → 96–128 physical
  registers, free list, checkpointed RAT for branch recovery
  (or ROB-head walk-back; checkpoints are cleaner).
- **ROB:** 96–128 entries; commit 2/cycle in order; precise
  exceptions fall out of in-order commit — this is the whole
  reason OOO + virtual memory is tractable.
- **Issue:** unified 32–48-entry issue queue or split ALU/AGU/FP
  queues; wakeup/select is the timing-critical loop and the
  usual Fmax limiter on FPGA.
- **Execution:** 2× ALU/branch, 1–2× AGU+LSQ, 1× mul/div
  (pipelined multiplier, iterative divider), FP/SIMD unit added
  stage 4.
- **LSQ:** 24–32 entries, store-to-load forwarding, memory
  disambiguation: loads speculate past stores with unknown
  addresses, replay on violation (or conservative stall first,
  speculate later — recommended order).
- **Branch prediction:** BTB (512–1k entries) + gshare (8–10-bit
  history) first; TAGE-lite later if mispredict rate offends.
  Return-address stack (16 deep). Fetch redirect + checkpoint
  recovery on mispredict; ~12–16 cycle penalty, so prediction
  quality *is* performance.
- **Speculation rules:** nothing architectural changes before
  commit; caches may be polluted speculatively (fine), stores
  never visible before commit (non-negotiable), MMIO loads never
  speculative.
- Est. 35–60k LUTs, 40–60 MHz on Artix-7 100T; IPC 1.2–1.8 on
  integer code vs ~0.8 in-order. That IPC/Fmax product vs the
  5-stage core is the honest scoreboard.

### Stage 4 — FP + SIMD (weeks–months)

Pipelined FMA (4–5 cycles), FP divide/sqrt iterative or Newton,
vector unit 128-bit wide sharing the FP pipeline, separate
physical register file with its own rename (or unified — decide
at stage 3, retrofitting is pain). IEEE corner cases (NaN
payloads, signed zero, rounding) are where the test budget goes;
use Berkeley TestFloat vectors. Est. +15–30k LUTs, DSP blocks
for multipliers (Artix-7 DSP48E1s are free real estate).

### Stage 5 — Supervisor/user + MMU (weeks)

- Two privilege modes minimum (U + S; add M/machine as firmware
  layer if RISC-V-flavoured). Mode bit gates CSRs, TLB ops,
  interrupt masking.
- **MMU:** Sv39-style 3-level page tables (or simpler 2-level,
  4 KB + 2 MB pages), split I/D TLBs 16–32 entries, hardware
  page-table walker (software refill is simpler and fine at this
  scale — a TLB-miss exception to a tiny handler).
- Interrupts: timer, external (UART/Ethernet), software; precise
  delivery at commit; delegation to supervisor.
- This is the stage that makes LenaOS-on-f64 conceivable:
  user processes, page faults, timer preemption (note: LenaOS
  itself is single-address-space by design — the MMU would serve
  app sandboxing, which LenaOS already wants, rather than
  classic process isolation).

### Stage 6 — SoC + coherence (as far as silliness permits)

L2 cache (256 KB–1 MB, BRAM or DDR-backed), DDR3 controller,
UART, SD/SPI, Ethernet MAC, VGA/HDMI framebuffer, PS/2 or USB
HID (USB host is a project in itself — PS/2 first), RTC, GPIO.
SMP (2 cores) + MESI coherence is a further mountain; single
core + atomics first, coherence only if bored. (He will not be
bored.)

## Verification strategy (the real work)

1. **Golden ISA simulator** (Python first, Rust if speed needed)
   — the spec, executable. Every stage diffs against it.
2. **Random instruction tests:** constrained-random programs,
   run on golden model and RTL (GHDL), compare committed state
   via a commit-trace port (PC, rd, value) — the single most
   valuable debug feature in an OOO core; build it in from day 1.
3. **Directed tests** per feature; TestFloat for FP; page-table
   and privilege tests for MMU.
4. **Formal:** GHDL+Yosys+SymbiYosys properties for small units
   (FIFO, rename free-list, LSQ forwarding) — not whole-core.
5. **Coverage:** opcode × operand-class bins; branch predictor
   mispredict rate on real programs (CoreMark/Dhrystone ports,
   then LenaOS userland snippets).
6. **FPGA-in-the-loop:** same tests on hardware via UART loader;
   discrepancies = timing/CDC bugs, the final boss.

## FPGA hardware route

Jeff has no Mac; Windows/Linux host assumed, Pi 5 available as
host/controller. Prices are approximate GBP, Dec 2026, labelled
estimates — check before any purchase; none made here.

| Board | FPGA | Toolchain | ~Price | Notes |
|---|---|---|---|---|
| Tang Nano 9K | Gowin GW1NR-9 | Gowin IDE (free) / open apicula | £15–25 | 8.6k LUTs: f00 16-bit + peripherals only; HDMI out; cheapest way to touch hardware |
| Tang Primer 25K / Mega 138K | Gowin GW5A | Gowin IDE / open | £40–120 | Mega 138K could host in-order f64; Gowin tools Windows/Linux, licence-free tier |
| ULX3S | Lattice ECP5-85F | **Fully open**: Yosys+nextpnr+GHDL plugin | $275 + shipping (~£210–230 before shipping/VAT; corrected 17 Dec) | 84k LUTs, 32 MB SDRAM, HDMI, SD, ESP32 Wi-Fi; best open-toolchain board; OOO would be tight/slow |
| Digilent Arty A7-100T | Xilinx Artix-7 100T | Vivado (free WebPACK) | £247.55 DigiKey / £308 ex-VAT Farnell (~£300–370 all-in) | 101k LUTs, 256 MB DDR3, Ethernet, PMODs; the comfortable f64 in-order → OOO board |
| Digilent Nexys A7-100T | Artix-7 100T | Vivado | £250–350 | Arty + VGA, switches/7-seg, more IO; teaching-board luxury |
| Terasic DE10-Nano | Cyclone V SoC | Quartus (free Lite) | £110–160 | FPGA + dual ARM HPS running Linux: ARM hosts LenaOS/tools, FPGA is the f64 — lovely hybrid, but Quartus is heavy and Intel/Altera churn |
| Pi 5 + FPGA HAT (e.g. iCE40/ECP5) | small | open | £40–90 | Pi as host via SPI/GPIO; small LUTs, f00-scale only |

Resource/clock expectations (Artix-7-class, honest ranges):

- **f00 16-bit as-is:** likely 1–4k LUTs, 50–100+ MHz, fits
  everything above including Tang Nano 9K. BRAM for program/data.
- **f64 in-order 5-stage + caches:** 8–15k LUTs, 50–80 MHz,
  BRAM caches, DDR optional.
- **f64 OOO + FP/SIMD + MMU:** 50–90k LUTs, 40–60 MHz, needs
  100T/ECP5-85 class minimum, DDR3 for main memory (controller
  IP: Xilinx MIG free; open LiteDRAM for ECP5/Gowin), BRAM for
  caches/TLB/ROB structures.

Memory plan: BRAM-only first (64–256 KB total — plenty for
tests and a monitor), then DDR via vendor/open controller with
a simple AXI-ish or Wishbone bridge. Peripherals in order:
UART (debug/loader, day 1) → GPIO/LEDs → SD (SPI mode) →
VGA/HDMI framebuffer → Ethernet (RMII PHY on Arty) → PS/2
keyboard. Each is a weekend, none blocks the core.

Bring-up steps: (1) GHDL green; (2) synthesis + timing closure
in vendor/open tools, fix CDC/reset issues simulation forgave;
(3) bitstream with UART bootloader, load programs from Pi/host;
(4) run golden-model test suite on hardware, compare traces;
(5) peripherals; (6) boot a monitor, then a tiny OS kernel,
then — the silly glorious goal — LenaOS.

**Recommendation:** start with the **ULX3S** if the open
toolchain appeals (Yosys+nextpnr+GHDL plugin means the whole
flow is scriptable by Muse on Linux, no 30 GB Vivado), or the
**Arty A7-100T** if headroom for OOO matters more than openness
(Vivado WebPACK is free and the DDR/Ethernet are painless).
Cheapest sensible first touch: Tang Nano 9K for f00 as-is while
f64 is designed — but it cannot grow with the project, so only
if £20 of immediacy is worth it. My pick for Jeff: ULX3S now,
Arty 100T when OOO starts to bite. Pi 5 makes a fine host for
either (bitstream loading, UART console, test harness).

## Implementation ladder: FPGA → gate array → ASIC → full-custom

*Added 17 Dec 2026 from Jeff's discussion that night. Jeff's
ordering — FPGA < ASIC < custom silicon — is right in spirit,
with one terminology clarification: in modern industry usage
"ASIC" (application-specific integrated circuit) means custom
silicon generally. Jeff was using it in the older, narrower
sense below. Both usages are legitimate; this section uses the
modern broad term and names the rungs explicitly.*

Slowest/cheapest to fastest/most expensive:

1. **FPGA.** Logic mapped onto lookup tables (LUTs) connected
   by programmable routing switches. Most flexible — a bug is
   a recompile — but every signal path pays for that
   generality in delay, area and power. This is our
   demonstrator route (~£330–450 all-in, costed below).
2. **Gate array / structured ASIC (metallisation-only).**
   Jeff's "ASIC": a prefabricated base wafer of uncommitted
   transistors/logic cells, stockpiled in bulk, with the
   design implemented only in the final metallisation layers
   wiring those transistors together. Only a few metal masks
   are custom, so it was historically much cheaper and faster
   to turn around than a full ASIC — hence its popularity in
   the 1980s–90s. The price: transistors sit where the base
   wafer put them, not where the design wants them, routing
   is constrained, unused silicon is wasted. Largely
   unavailable commercially now: standard-cell MPW shuttles
   got cheap enough, and FPGAs good enough, to squeeze gate
   arrays from both sides. A historical rung, fondly
   remembered by people who were there.
3. **Standard-cell ASIC (all layers custom).** RTL synthesised
   into a library of pre-designed cells, placed, sized and
   routed for this specific circuit; every mask layer is
   ours. This is the modern default for custom silicon and
   the MPW route costed below (~£140–350k at 65/28 nm). A bug
   here is a respin: five-to-six figures and months.
4. **Full-custom advanced-node silicon.** Hand-drawn
   transistors/datapaths, circuit-level optimisation, 7 nm
   and below — Apple/AMD/NVIDIA territory, mask sets in the
   tens of millions of dollars, total NRE in the hundreds of
   millions. Not a place a one-person project goes, however
   good the AI tooling gets.

Why each rung is faster: each step removes generality we were
paying for. FPGA pays for reprogrammability with LUTs and
routing switches on every path. Gate array removes the
switches but keeps constrained placement. Standard-cell places
and sizes every transistor for the circuit and wires it
directly, so signals travel shorter paths through devices
chosen for the job. Full-custom hand-tunes even the
transistor-level circuits. Each removal buys speed, density
and power efficiency, and costs design effort, verification
effort, mask money and risk — the less programmable it is,
the more expensive a mistake becomes. Hence the industry
sequence, and ours: simulate (GHDL), prototype on FPGA, tape
out only when proven and justified by volume or performance.

### Likely clock speeds for f00/64 (estimates)

Engineering estimates from comparable open-source cores, not
measurements; actuals depend on pipeline depth, cache design
and timing-closure effort. Critical paths in the OOO core are
the wakeup/select loop and cache access. Power efficiency
improves alongside clock at each rung (ASIC roughly 10–20×
better than FPGA for the same work, rule of thumb).

| Implementation | Est. clock for f00/64 OOO | Notes |
|---|---|---|
| FPGA (Arty A7-100T / ULX3S class) | **40–60 MHz** | Simpler in-order version 80–120 MHz (50–80 MHz with caches, per stage 1); OOO wakeup/select limits Fmax |
| Gate array (metallisation-only) | **200–500 MHz** | Historical estimate; largely unavailable commercially now |
| Standard-cell ASIC, 65 nm | **500 MHz–1 GHz** | MPW route costed below |
| Standard-cell ASIC, 28 nm | **1–2 GHz** | Cache access + wakeup/select are the critical paths |
| Full-custom, 7 nm and below | **3–5 GHz** | Apple/AMD/NVIDIA class; not reachable one-person — speed comes from hand-tuning every critical path, not just the node |

Each rung is roughly a 5–10× clock improvement. FPGA runs
LenaOS as a demonstrator; standard-cell ASIC would run it as
a real computer; full-custom would compete with bought ARM
silicon, at a cost that makes the comparison academic. Note
the honest comparison class: a bought Pi 5-class ARM SoC
(2.4 GHz, wide OOO, mature node) still beats a 65/28 nm
f00/64 ASIC comfortably. Custom silicon closes most of the
gap between our FPGA prototype and a real product; it does
not leapfrog the industry.

## Staged plan summary

| Stage | Deliverable | Effort (sessions) |
|---|---|---|
| 0 | f00 verified locally, golden model | 2–5 |
| 1 | f64 ISA spec + in-order 5-stage + caches | 10–20 |
| 2 | 2-wide superscalar in-order | 5–10 |
| 3 | OOO: rename/ROB/LSQ/predictor | 20–40 |
| 4 | FP scalar + 128-bit SIMD | 10–20 |
| 5 | Supervisor/user, MMU/TLB, interrupts | 5–10 |
| 6 | SoC peripherals, DDR, boot OS | 10–20 |

Total: a winter or two of evenings, which in Jeff+Muse terms
is roughly how long LenaOS took to become an OS. Silly? Yes.
Pointless? No — it is the one computer where every layer, from
transistors-in-FPGA to browser, would be Jeff's. Nobody else
gets to say that about their machine.

## End goal: LenaOS on f00/64

*Added 17 Dec 2026 at Jeff's direction: "i would be wanting to
port lenaOS to f00/64". This is now the stated end goal, and it
shapes the ISA/SoC decisions above.*

### Why the port is tractable

LenaOS already targets x86_64 and ARM64, so the bulk of it —
filesystem, networking stack, TLS, browser engine, desktop,
office/games apps, inference engine — is architecture-independent
Rust. The port is not "rewrite LenaOS"; it is three bounded
projects stacked:

1. **The CPU** (stages 0–5 above).
2. **The FPGA SoC around it**: memory controller (DDR3 on Arty,
   SDRAM on ULX3S), bus fabric (simple AXI-ish/Wishbone bridge),
   UART, framebuffer/HDMI, SD (SPI first), Ethernet MAC/PHY,
   PS/2 or USB HID, timer/RTC, GPIO.
3. **The LenaOS board-support package (BSP)**: boot code,
   interrupt entry/return, timer, cache maintenance
   (invalidate/flush for DMA and self-modifying/JIT-free code
   loads), context switch if/when preemption is wanted, and
   drivers for the SoC peripherals above.

### What LenaOS does and does not demand of the CPU

LenaOS is a single-address-space appliance OS by design: no
preemption, no user mode, no syscalls in the traditional sense,
curated apps only. That lowers the bar for first boot
considerably:

- **Not required day 1:** full virtual memory, process
  isolation, syscall ABI, SMP/coherence, atomics beyond a
  simple lock primitive.
- **Required day 1:** 64-bit addressing with plenty of RAM
  (browser + inference are the hungry parts; 256 MB DDR3 on
  Arty is comfortable, 32 MB SDRAM on ULX3S is a squeeze),
  timer interrupt, precise exceptions (OOO in-order commit
  gives this), unaligned-access trap or handling, byte/half/
  word/doubleword loads/stores, and a compiler backend (below).
- **Supervisor/user:** wanted not for classic processes but
  for LenaOS app sandboxing — HTML apps confined to their own
  folder, Android-style permission prompts. A two-mode design
  (S/U) with either a flat physical map + protection regions
  (PMP-style, simpler) or Sv39-style page tables (more general,
  TLB + walker/refill handler) both serve this. Recommendation:
  PMP-style regions first for boot, page tables in stage 5 if
  sandboxing granularity demands it; do not let the MMU block
  first boot.
- **FP/SIMD shaped for LenaOS:** scalar IEEE FP for browser/
  office; SIMD integer dot-product (int8×int8→int32 accumulate,
  à la ARM UDOT/SDOT) is gold for quantised inference — a
  128-bit unit doing 16 int8 MACs/cycle at 50 MHz is
  ~800 MMAC/s, enough for a small-model demonstration.
  Saturating adds and shuffle/permute help media (WebM/Opus).
- **Cache/DMA coherence:** keep it simple — write-through or
  software-managed flush/invalidate around DMA (SD/Ethernet/
  framebuffer), documented in the BSP; hardware coherence is
  an SMP problem we do not have.

### Compiler: LLVM vs Cranelift backend

We do not fork rustc and we do not write a Rust front-end.
rustc does the language work and hands off to a code generator:

- **LLVM backend:** describe registers/encodings/calling
  convention/instruction patterns in TableGen; LLVM provides
  instruction selection, register allocation, scheduling,
  optimisation. Both Clang (C) and rustc (Rust) then target
  f00/64. Best code quality; larger, C++-based, slower to
  bring up. Effort: weeks of sessions to correct code,
  longer to good code.
- **Cranelift backend:** written in Rust, designed for
  retargeting (Wasmtime; rustc has a Cranelift codegen
  backend). Likely less work to bring up, keeps the toolchain
  in Rust (suits the LenaOS aesthetic), decent rather than
  excellent optimisation — acceptable at FPGA clock speeds
  where correctness/bring-up dominate.
- Either way the runtime work is the same: linker script,
  startup code, Rust `core` + `alloc` (portable), and LenaOS
  itself as the bare-metal environment — no hosted `std`
  needed. Assembler + golden ISA simulator come first
  regardless (needed to verify the CPU).
- Recommendation: assembler/simulator → Cranelift backend for
  first LenaOS boot (speed of bring-up) → LLVM backend later
  only if performance or C ecosystem matters. If RISC-V
  encoding were chosen instead, all of this exists off the
  shelf — the honest counter-argument, recorded above.

Three levels of ambition, very different in effort:

- **Level 1 — assembler + small compiler of our own** (written
  in Rust, targeting the bespoke ISA directly; C-like or
  Rust-subset language): a few thousand lines, perfect for
  test programs, bootloaders and exercising hardware. But it
  would not compile real Rust with generics/traits/std — a
  toy language in Rust-ish syntax. Useful, not the prize.
- **Level 2 — a real code-generator backend** (Cranelift
  first, LLVM later; see above): rustc does the language
  work — borrow checking, generics, traits, optimisation —
  and hands off to the backend for instruction selection,
  register allocation, calling convention, stack frames,
  relocations, object format. This is how LenaOS's actual
  Rust gets onto f00/64. Bounded project: weeks of sessions
  to correct code.
- **Level 3 — fork rustc or write a Rust front-end: avoid.**
  Rust is large and fast-moving; a fork needs constant
  rebasing and a from-scratch front-end would never keep up
  with the real language. Nobody sensible does this when
  Cranelift/LLVM exist.

Staged toolchain plan: (1) assembler + golden ISA simulator
(needed to verify the CPU regardless); (2) small compiler or
Cranelift backend for bare-metal test programs; (3) Rust
`core`/`alloc` running on FPGA; (4) LenaOS BSP + kernel boot;
(5) LLVM backend later only if code quality or the C
ecosystem matters. If RISC-V encoding were chosen instead,
all of this exists off the shelf — GCC, LLVM, rustc, Linux —
which is the honest counter-argument (see bespoke comparison
below).

### Performance expectations on FPGA

At 40–60 MHz OOO with DDR3: LenaOS will run, with an
early-2000s-desktop feel in the browser; office/games fine;
inference a demonstration (small quantised model, int8 SIMD)
rather than a daily tool. The Pi 5-class ARM hardware plan
remains the practical appliance; f00/64 is the cathedral —
the one machine where ISA, CPU, compiler backend and OS are
all Jeff's.

### Porting milestones

1. **Hello UART:** f64 core + UART bootloader on FPGA, load
   programs from Pi/host, golden-model test suite on hardware.
2. **Bare-metal Rust:** `core`/`alloc` test programs via
   Cranelift/LLVM backend; timer interrupt; SD read.
3. **LenaOS kernel boot:** BSP, framebuffer console, filesystem
   on SD, desktop up.
4. **Desktop/browser:** Ethernet, TLS, browser rendering real
   pages; office apps; app sandboxing via S/U modes.
5. **Inference demo:** int8 SIMD dot-product path, small
   quantised model answering on Jeff's own silicon-in-FPGA.

## Costing: LenaOS-capable f00/64, FPGA vs ASIC

*Added 17 Dec 2026. Board prices are list/search prices checked
that night (labelled); ASIC figures are estimates from published
MPW/mask ranges, not quotes. GBP conversions at approx
£1 = $1.28 (17 Dec 2026 rate ~1.279). No purchases made.*

### FPGA route

| Item | Cost | Notes |
|---|---|---|
| Tang Nano 9K | ~£22 list | f00 16-bit only; cannot host LenaOS/f64 OOO |
| ULX3S ECP5-85F | $275 + shipping (~£210–230 before shipping/VAT; ~£275–300 landed est.) | Open toolchain; 84k LUTs, 32 MB SDRAM — OOO tight, RAM squeezes LenaOS |
| Arty A7-100T | £247.55 DigiKey / £308 ex-VAT Farnell (~£300–370 all-in) | **Recommended demonstrator**: 101k LUTs, 256 MB DDR3, Ethernet |
| Ancillaries | ~£30–80 est. | microSD card, PSU/cables, PMODs if needed (e.g. extra IO); monitor/keyboard assumed owned; logic analyser optional (+£50–150) |
| **Total, LenaOS-on-FPGA demonstrator** | **~£330–450** (Arty route) | One board + bits; tools free (Vivado WebPACK / open flow) |
| Custom FPGA board, first small batch | ~£500–2,000 est. | Own PCB (FPGA+DDR+Ethernet+HDMI+SD), fab+assembly, likely one respin; only if an appliance board is wanted |

### ASIC route: die area first (SRAM dominates)

Assumed LenaOS-capable design: OOO core + FP/SIMD + MMU,
~2–3M gates logic, L1 I/D 32+32 KB, L2 512 KB–1 MB
(~0.6–1.1 MB SRAM total). SRAM bitcell areas (published):
28 nm ~0.127 µm², 65 nm ~0.5 µm², 180 nm ~4–5 µm²
(extrapolated); array efficiency ~65% assumed. Hence SRAM
alone is roughly **1.6 mm²/MB at 28 nm, 6.5 mm²/MB at 65 nm,
~58 mm²/MB at 180 nm** — SRAM, not logic, sizes the die at
mature nodes.

| Node | Est. die area | Comment |
|---|---|---|
| 180 nm | 40 mm²+ for full design | Impractical: SRAM + logic huge, clock low; only a cut-down in-order core with tiny caches fits sensibly |
| 65 nm | ~12–25 mm² | Feasible; SRAM ~4–7 mm² of it |
| 28 nm | ~5–9 mm² | Comfortable; logic ~2–4 mm², SRAM ~1–2 mm², IO/PHY the rest |

### ASIC route: costs

Generic published MPW shuttle estimates (small die): 180 nm
$5–15k, 65 nm $15–50k, 28 nm $50–150k. **But our die is not
small**: per-mm² MPW reference pricing (~€3–5k/mm² at 180 nm,
€5–9k at 65 nm, €12–14k at 28 nm, EUROPRACTICE-derived
estimates) scales the shuttle slot alone to roughly
€70–200k at 65 nm (12–25 mm²) and €60–125k at 28 nm
(5–9 mm²). On top of the slot:

- **Backend/physical design + sign-off:** est. $30–80k at
  28 nm if bought from a broker/design house; less cash,
  more Jeff+Muse time, with open flows at mature nodes.
  Commercial EDA licences extra unless open-source flow
  (OpenROAD etc.) is used.
- **IP:** SRAM compiler, IO pads, PLL — often bundled via
  foundry/MPW programme at mature nodes, licence fees
  otherwise. **DDR PHY is the killer**: analogue hard IP,
  pricing not public (NDA/quote only, upfront fee + often
  royalty), easily five-to-six figures and a schedule risk.
  Avoidance: external PSRAM/SRAM over a simple parallel/SPI
  interface, or on-chip SRAM only with LenaOS trimmed —
  slower, but removes the PHY licence entirely.
- **Packaging/test/board:** prototype packaging est.
  $4.5–8k for ~50 units (open-cavity QFN/ceramic PGA,
  $2–3k setup + $50–100/chip); test programme development
  $10k+ if formal ATE test is wanted (bench-test on own
  board is the hobby route); bring-up PCB est. £1–5k.
- **Tiny Tapeout:** ~€70/tile + ~€100 board, but ~1,000
  gates/tile — three orders of magnitude too small for this
  core; learning exercise for a small block only.
- **Full mask set (dedicated run):** est. $100–300k at
  180 nm, $500k–1M at 65 nm, $1–3M at 28 nm, before wafers,
  packaging, test and engineering.
- **Respin risk:** budget for at least one respin; on MPW
  that means another slot + months of shuttle schedule.
  First-silicon bugs in an OOO core are likely, not shameful.

Realistic all-in ranges to first working LenaOS-capable
silicon (MPW, bench test, no DDR PHY licence — PSRAM/SRAM
route; add five-to-six figures if DDR PHY IP is bought):

| Node | All-in estimate | GBP approx. |
|---|---|---|
| 180 nm (cut-down only; full design impractical) | $100–250k | £80–195k |
| 65 nm | $180–400k | £140–315k |
| 28 nm | $200–450k | £155–350k |
| Full mask, any node | $0.5M–several $M | — |

### Bottom line

FPGA demonstrator running LenaOS on f00/64: **~£330–450**
all-in. ASIC of the same design: **~£140–350k** via MPW at
65/28 nm if everything goes well, millions for a dedicated
mask set — roughly a thousand times the FPGA cost, for a
chip that would be faster and truly Jeff's silicon, but
fixed forever at tape-out. FPGA first, by a mile; ASIC only
with a sponsor, a grant, or a very good reason.

## Bespoke f00/64 vs ARM vs RISC-V (FPGA and ASIC)

*Added 17 Dec 2026. Honest headline first: in performance,
cost, ecosystem and time-to-working-system, bespoke f00/64
has no advantage over ARM or RISC-V, on FPGA or as an ASIC.
A Pi 5-class ARM core is perhaps 20–50× faster than our FPGA
core, costs less than the FPGA board, and comes with
compilers, OSes and decades of verification. RISC-V gives an
open ISA with GCC/LLVM/rustc/Linux already working, on FPGA
or taped out. If the goal were simply "run LenaOS well on
hardware Jeff controls", RISC-V wins on practical measures
and ARM wins on performance per pound. The bespoke advantages
are real but of a different kind.*

### Where bespoke genuinely wins

- **Fit.** Shape the ISA around LenaOS and Jeff's workloads
  rather than a general-purpose market: int8 dot-product for
  quantised inference, instructions helping the JS engine or
  TLS crypto, a clean interrupt/protection model designed
  for a single-address-space appliance instead of inherited
  x86/ARM complexity, deterministic timing if wanted, no
  legacy baggage (no condition codes, no 32-bit compat mode,
  no errata-shaped corners). RISC-V reserves custom opcode
  space for extensions, but bespoke means the whole design
  is coherent around one purpose.
- **Ownership and auditability.** A core we wrote in VHDL,
  verified in GHDL against a golden model, no licensed IP:
  understandable completely, publishable completely,
  licensable however Jeff likes, no royalties, no vendor can
  withdraw it, deprecate the platform or EOL the chip. ARM
  is licensed and opaque — internals cannot be inspected or
  modified, and licence fees/royalties/restrictions apply
  if an ARM core goes into our own chip. RISC-V is open at
  ISA level, but a competitive RISC-V core is still someone
  else's implementation unless we write our own — most of
  the same work as bespoke, with a borrowed encoding.
- **Differentiation and story.** "An OS written by LLMs,
  running on a processor designed by its author, with its
  own browser and inference engine" is a claim no ARM or
  RISC-V port can make. For a project whose value is partly
  demonstrative — what one person plus AI tooling can now
  build end to end, from 1977 hand-assembled hex to a 64-bit
  OOO core running his own OS — that matters. Assembling a
  computer versus authoring one.
- **Learning and roadmap control.** ISA design, pipelining,
  OOO, branch prediction, caches, compiler backend: knowledge
  owned afterwards, roadmap owned outright. Mirror image:
  every bug is ours forever, no errata sheet from anyone.

### Where bespoke loses

No existing software, no compiler until we build the backend
(compiler section above), no Linux, no drivers, verification
burden entirely ours, FPGA performance ceiling (40–60 MHz
OOO, ladder above). RISC-V in particular removes much of the
bespoke justification: openness, custom extensions and a
free toolchain already; the main thing it does not give is
authorship of the ISA itself.

### ASIC economics specifically

Silicon cost is dominated by die area, SRAM, IO and memory
interfaces (costed above: SRAM sizes the die; ~£140–350k
all-in via MPW at 65/28 nm; DDR PHY IP avoided via
PSRAM/SRAM). Those costs are essentially identical whether
the encoding is bespoke or RISC-V — so as an ASIC
proposition RISC-V strictly dominates bespoke on risk and
time for identical silicon cost, while bespoke's only gain
is ISA authorship. Versus buying an ARM SoC: single-digit
to tens of pounds per unit, 1.5–2.4 GHz, GPU/DDR/USB/
Ethernet/Wi-Fi integrated and verified, zero NRE. Our own
ASIC only repays its tapeout at large volume, and at our
performance level the per-unit saving versus a big foundry's
ARM chip at volume would be small or negative. ASIC
economics work at volume, or when the chip itself is the
product.

The genuine technical case for our own ASIC (bespoke or
RISC-V) over a bought ARM SoC is integration and fit:
exactly what LenaOS needs on one die — CPU, int8 inference
accelerator sized for our models, building-control sensor
interfaces, deterministic real-time logic, security elements
— no unused GPU, no vendor firmware blobs, no opaque boot
ROM, power envelope for an always-on appliance. Plus supply
control: cannot be EOL'd, allocation-managed or repriced by
a vendor (partial independence at MPW volumes — shuttle
schedules and a foundry relationship still apply). Note
this argument works just as well for a RISC-V core with
custom accelerators; it is not unique to a bespoke ISA.
That is how the big players justify custom silicon, and the
speed ladder above is what it buys: FPGA tens of MHz,
standard-cell ASIC hundreds of MHz to low GHz, full-custom
low single-digit GHz at academic cost.

### Recommendation recorded

Pragmatic route to LenaOS on Jeff's own silicon, if silicon
ever becomes real (sponsor, product, partnership): **RISC-V
core + custom LenaOS/inference extensions/accelerators**,
free toolchain, identical silicon cost. Fully bespoke
f00/64 is the **cathedral project**: worth doing because it
is Jeff's — ownership, fit, story, learning — not because it
beats ARM or RISC-V on any engineering metric. FPGA first
either way (~£330–450); the ISA decision can be revisited at
stage 1 with the golden model in hand, and a hybrid
(RISC-V-compatible subset + Jeff's extensions in custom
opcode space) gets most of both.
