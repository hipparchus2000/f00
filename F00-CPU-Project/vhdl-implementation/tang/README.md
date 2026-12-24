# f00 Tang Nano 9K hardware configuration

Complete bitstream **source** for running f00 on a Sipeed Tang
Nano 9K (Gowin GW1NR-LV9QN88PC6/I5, GW1NR-9C: 8,640 LUT4,
468 Kbit BSRAM, 64 Mbit die-stacked PSRAM): CPU + unified RAM +
SD/TF storage + UART + HDMI text console + PS/2 keyboard +
banked PSRAM window, wired to board pins with constraints.

Honest status up front: everything portable is simulated and
passing (below). Gowin trial synthesis (24 Dec 2026) showed
inference maps **none** of the true-dual-port RAMs (two read
ports + one write) to BSRAM -- framebuffer, byte-lane/depth-half
splits, a 1024×16 chunk array and a 500×16 cell lane all fell
back to DFFs -- so every dual-port RAM is now an explicit Gowin
DPB primitive via `f00_dp_ram16` (`f00_dp_ram.vhd`). BSRAM
repacking (24 Dec 2026) plus the font ROM as an explicit DPB
bring the explicit count to 26 of 26 blocks: see "BSRAM
block count" below. Logic then overflowed (11200/8640 at
repack3); the measured hog was the MMU (4100 LUT in context
-- async-reset tables blocked SSRAM inference), fixed by
no-reset tables + separate valid bits (see "Logic fit").
Repack4 then hit the SSRAM cap instead (ERROR RP0002:
272 SSRAM vs 270 max). Repack5 (HDMI audio FIFO single
read port, video queue entry 32->28 bits) measured
**8841/8640 logic (6737 LUT + 484 ALU + 270 SSRAM)**,
ERROR RP0006: SSRAM exactly at the 270 cap, not the
240 expected -- an unaccounted +30 SSRAM the mapper
fills in when there is room (see "Logic fit"). Repack6
structural shave (queue 64, row-offset scroll, MMU
valid-in-RAM, serialised HDMI packet build, ranged
arithmetic; see "Logic fit") **synthesis PASSED in Gowin:
7518/8640 logic (5626 LUT + 416 ALU + 246 SSRAM), BSRAM
26/26, SSRAM 246/270, registers 2192.** Repack7 synthesis
then also passed with the repack6 `hdr_r[3]` latch gone, and
place-and-route was attempted for the first time: it failed
**ERROR PA2014 — Pin(OB) of
`gen_gowin.buf_clk/buf_b/buf_g/buf_r` (ELVDS_OBUF) does not
connect to port.** Cause: only the TMDS P sides were
top-level ports; each ELVDS_OBUF OB drove an internal signal,
relying on `.cst` pair syntax (`IO_LOC "TMDS_CLK_P" 69,68`)
to claim the N pin. Fix (in tree, awaiting PnR rerun): both
sides are now explicit top-level ports end to end —
`f00_tmds_out` OB → `TMDS_CLK_N`/`TMDS_D_N[0..2]` →
`f00_tang_top` → `f00_tang_trial_top`, no intermediate
signals — and `f00_tang.cst` constrains each P and N port to
its own pin (clock 69/68, blue 71/70, green 73/72, red
75/74). The simulation serialiser drives N as the exact
complement of P, checked in `f00_tang_tb`; GHDL
`f00_tang_tb` + `f00_video_tb` pass with the fix. Repack8
(24 Dec 2026) then cleared PA2014 but PnR stopped on
CT1109: `IO_TYPE=LVCMOS33` is illegal on the ELVDS TMDS
pins. `LVCMOS33D` on both sides stopped on CT1000 (N
constraint defined again); the working form is P-side-only
`IO_PORT ... IO_TYPE=LVCMOS33D` with individual `IO_LOC`
for both P and N. With that, **place-and-route PASSED and
a bitstream was generated** (faster PnR 0/0/0, trial top,
PSRAM stubbed): logic 7600/8640 (88%), LUT/ALU/ROM16
6124 (5618/506/0), SSRAM 246, registers 2192/6693,
BSRAM 26/26, DSP 4/10, `.fs` 3,558,476 bytes, not
programmed. **Timing FAILED at 27 MHz CPU**: CLK27 Fmax
10.185 MHz vs 27 MHz constraint, 2694 setup-violated
endpoints, TNS -85928.766 ns, hold clean. Worst path
100.5 ns: IR -> regfile async read -> MMU SSRAM -> RAM
chunk decode / MMIO mux -> regfile write (LOAD3). Non-CPU
paths (video/AY/keyboard) had +0.55 ns slack. **Accepted
caveat (Jeff, 24 Dec 2026): CPU clock divided by 3 to
9 MHz** (`CPU_CLK_DIV` generic, default 3; gated clock,
phase counter freezes on PSRAM stall; SoC side-effect
strobes gated to the CPU edge so MMIO writes/FIFO pops
fire exactly once). Video/AY/UART/SD stay at 27 MHz.
`f00_tang.sdc` declares the generated CPUCLK (divide_by
3, must match the generic) plus 3-cycle multicycle
crossings both ways, plus a false path from the async
reset net (reset-release launch paths otherwise dominate
CLK27 TNS). **Timing CLOSED (repack10, 24 Dec 2026)**:
CLK27 Fmax 27.222 MHz vs 27 constraint, CPUCLK Fmax
11.290 MHz vs 9 constraint, setup/hold TNS 0.000, zero
violated endpoints, bitstream generated, not programmed;
no real-hardware run yet. Release package (bitstream +
DOS SD image + PS/2 wiring instructions) prepared
24 Dec 2026. Pipelining the LOAD path (register MMU/DMEM data)
is the route back towards a faster CPU clock. The other
vendor-specific parts (rPLL wrappers, OSER10/ELVDS
serialisers, PSRAM IP adapter) are written from Gowin
documentation and marked
UNVERIFIED in the source. The bring-up checklist at the end is
the path from here to a working board; do not skip the PSRAM
and clock items.

Existing code is untouched: `soc/f00_soc.vhd` and its testbenches
are unchanged. The Tang SoC is a new variant in this directory
(`f00_tang_soc`, inside `f00_tang_top.vhd`) that extends the same
architecture with the console/keyboard/PSRAM contract. The cost
is some duplicated SD/UART glue; merging the two SoCs behind
generics is a sensible later cleanup.

## Files

| File | Contents |
|---|---|
| `f00_dp_ram.vhd` | `f00_dp_ram16`: reusable dual-port RAM (generic depth × 16, init value or sparse boot image); behavioural architecture for simulation, explicit Gowin DPB primitives (one per 1024-word chunk, registered chunk select) when `USE_GOWIN_PRIMITIVES` is true. Used for framebuffer/cell overlay, main RAM and behavioural PSRAM |
| `f00_tang_trial_top.vhd` | Gowin fit-trial wrapper: primitives on, PSRAM window stubbed (`PSRAM_ENABLE=false`), PSRAM ports omitted. Not for programming as-is |
| `f00_video_text.vhd` | `f00_tmds_encoder` (DVI 8b/10b + disparity + control tokens) and `f00_video_text`: 80×25 char+attr buffer, 8×16 font ROM, putc/scroll/clear queue+FSM, 720×480@59.94 timing, parallel TMDS symbols |
| `f00_ps2_kbd.vhd` | PS/2 receiver (start/parity/stop, timeout), 32-byte scancode FIFO, background UK-layout ASCII translator sharing the FIFO |
| `f00_psram.vhd` | PSRAM window adapter, two architectures: `behavioural` (small RAM, testbenches/synth check) and `gowin_ip` (UNVERIFIED adapter skeleton to Gowin's PSRAM Memory Interface HS IP) |
| `f00_boot_init.vhd` | GENERATED by `dos/gen_dos.py` from `dos/boot_tang.f00`: sparse BSRAM-init words for the DOS boot ROM (stub at `0x0000`, boot code at `0x2000`, variables at `0x2C00`) |
| `f00_tang_top.vhd` | `f00_tang_ram` (unified RAM + DOS boot-ROM init from `f00_boot_init`), `f00_tang_soc` (CPU+RAM+SD+UART+video+keyboard+PSRAM, MMIO decode, CPU clock-stall for PSRAM), `f00_tang_clocks` (rPLL wrapper / sim model), `f00_tmds_out` (OSER10+ELVDS wrapper / sim serialiser), `f00_tang_top` (board entity: debounce/reset, buttons, LEDs) |
| `f00_tang.cst` | Pin constraints (see Pin sources) |
| `f00_tang.sdc` | Timing constraints starting point (board clock) |
| `f00_dp_ram_tb.vhd` | RAM wrapper (behavioural): init fill, chunk-boundary write/read, read-old collision, boot-image words |
| `f00_video_tb.vhd` | TMDS known values; putc/cursor/attr/scroll/clear; frame timing counts |
| `f00_ps2_tb.vhd` | Bit-banged frames, UK translation, caps/shift, parity error, overflow |
| `f00_boot_tb.vhd` | Boot ROM against an image-backed SD model (`f00_boot_image_pkg.vhd`, generated by `tools/gen_boot_image_pkg.py` from the standard f00fs boot image): bad BPB and missing `DOS.SYS` print `NO DOS`; good card loads `DOS.SYS`, banner + `A>` prompt, `DIR` over UART RX |
| `f00_tang_tb.vhd` | DOS boot ROM with no card (`NO DOS` + halt), PSRAM banks, KB_DATA, CONSOLE getc, board-top smoke |
| `run-tests.sh` | GHDL: the TBs above + existing SoC TBs + ISM directed (`f00_boot_tb` is slow under GHDL mcode, ~10 min) |

## Architecture

```
 CLK27 (52) ──┬─ system/pixel clock 27 MHz ─────────────────────┐
              ├─ rPLL x5 -> 135 MHz -> OSER10 FCLK (TMDS DDR)   │
              └─ rPLL x3 -> 81 MHz  -> PSRAM IP memory_clk      │
                                                                v
 BTN_RESET_N (4) -> sync+debounce+PLL-lock -> reset      f00_tang_soc
 BTN_USER_N (3)  -> interrupt pulse                ┌──────────────────┐
 UART 17/18 <--> BL702 USB-C                       │ f00_cpu_top      │
 TF slot 36-39 <--> SD SPI (soc/f00_sd_card)       │  (clock gated    │
 PS/2 25/26 <--- keyboard (level-shifted)          │   for PSRAM)     │
 HDMI 68-75 <--- OSER10+ELVDS <- TMDS symbols      │ unified RAM 16K  │
 LEDs 10-16 <--- status (active low)               │  words + boot ROM│
 PSRAM (in-package, no pins) <- Gowin IP adapter   │ SD + UART + FIFO │
                                                   │ video 80x25      │
                                                   │ PS/2 + UK xlate  │
                                                   │ PSRAM window     │
                                                   └──────────────────┘
```

### Memory map (physical, after the MMU)

As `soc/README.md`, extended with the fixed DOS/simulator
contract (`documentation/DOS.md`):

| Addr | Name | Meaning |
|---|---|---|
| `0x0000`–`0x7FEF` | RAM | Unified RAM, wraps modulo 16K words |
| `0x7FF0`–`0x7FF7` | SD/UART | As `soc/README.md` (STATUS/CONTROL, LBA, DATA_PTR/BYTE, ERROR, UART_STATUS, ID `0xF001`) |
| `0x7FF8` | BANK | R/W, low 8 bits stored (256 banks) |
| `0x7FF9` | CONSOLE | W putc to 80×25 screen; R ASCII getc from PS/2 queue (UK), 0 = none |
| `0x7FFA` | SCR_CURSOR | R/W 0–1999, writes clamp |
| `0x7FFB` | SCR_CTRL | W 1=clear, 2=scroll up (3 = clear+scroll ≡ clear); R bit0 = present |
| `0x7FFC` | KB_DATA | R pop set-2 scancode (0 = none); W clear queue/overflow/shift (caps retained) |
| `0x7FFD` | KB_STATUS | R bit0 ready, bit1 overflow, [15:8] queued count (max 32 in hardware) |
| `0x7FFE` | SCR_ATTR | R/W attribute, default `0x07`: [3:0] fg, [6:4] bg (VGA palette), [7] blink |
| `0x7FFF` | UART | W transmit, R received byte |
| `0x8000`–`0xBFFF` | PSRAM window | 16K words/bank × 256 banks = 8 MB. Data only; no instruction fetch (as simulator) |

Never point SR1 (trap return-PC stack) into `0x7FF0`–`0xBFFF`.

### Video

720×480@59.94 (CEA-861, negative syncs, totals 858×525) because
its pixel clock is exactly 27.000 MHz — the board oscillator — so
CPU, console and pixel logic share one domain and the only PLL
output the video needs is 135 MHz (5×) for the OSER10 DDR
serialisers (270 Mbit/s per TMDS pair). 80×25 cells of 8×16
(640×400) are centred with a 40-pixel border. A DVI-only monitor
that rejects CEA modes would need 640×480 (25.175 MHz pixel clock
from a PLL); that is a timing-constants + clocking change, not
done here.

putc semantics match the simulator exactly (`\n \r \b \t`,
controls ignored, scroll at bottom, new line blanked with current
attribute, clear fills with current attribute and homes the
cursor). Scroll/clear execute as queued operations over the
cell RAM: scroll is a row-offset change (scanout/put/debug
addresses translate by the physical row of logical row 0)
plus blanking the new bottom row, ≈85 clocks (it copied
1920 cells, ≈5760 clocks, until 24 Dec 2026); clear writes
2000 cells two per clock over both RAM ports, ≈1000 clocks
(scanout fetch overridden meanwhile; DBG reads invalid
during a clear). Cursor/attribute registers update
immediately and queued ops carry their logical target
index, translated at execute time, so software-visible
state is never behind the queue; the 64-entry queue
(logic fit, 24 Dec 2026) absorbs the ~42 puts a clear's
worth of unrolled STOREs generates at CPU putc rate
(~24 clocks/char); overflow drops ops and sticks
OVERFLOW (LED4; no contract status bit exists for it).
Reset preserves the screen and the row offset.

Font: 8×16 glyphs for ASCII `0x20`–`0x7E` plus £ (`0xA3`) and ¬
(`0xAC`), the two Latin-1 characters UK translation can produce;
other bytes ≥ `0x80` render as space. Glyphs rendered from DejaVu
Sans Mono (free licence) at 13 px, thresholded to 1 bit, embedded
as VHDL constants.

### Keyboard

Device-to-host PS/2 only (no host-to-device LED commands; pins
are inputs). Frames checked for start/odd-parity/stop; bad frames
discarded, abandoned frames timed out. One 32-byte FIFO shared by
KB_DATA and CONSOLE exactly as in the simulator (simulator queues
256 — count saturates at 32 in hardware). Translation (UK layout:
shift-2 `"`, shift-3 £, `'`/`@`, `#`/`~` key, `\`/`|` key, caps
affecting letters only, E0 keypad enter/slash, arrows/function
keys producing no ASCII) runs in a background scanner that walks
the queue one byte per clock and records the first character, its
raw-byte consumption and the resulting shift/caps/pending state.
A CONSOLE read landing mid-scan returns 0 and consumes nothing —
the one deliberate deviation from the simulator's instant
translation; polling software recovers on the next read, and in
practice the scan (≤32 clocks) finishes long before software
looks, since keyboard bytes arrive milliseconds apart. The
FIFO has one read port shared by KB_DATA and the scanner
(24 Dec 2026 logic fit): the SoC asserts RAW_REQ while
KB_DATA is addressed, pausing the scanner, so KB_DATA reads
are exact; RAW_DATA is only guaranteed under RAW_REQ.

Electrically PS/2 is 5 V open-collector and the FPGA pins are
3.3 V: use a level shifter, or pull-ups to 3.3 V only (most
keyboards tolerate it). Never pull up to 5 V into the FPGA.
Keyboard power (+5 V) must come from somewhere other than an
FPGA pin.

### PSRAM

The GW1NR-9's 64 Mbit PSRAM is die-stacked inside the package
(Winbond W955D8MBYA-class HyperRAM, two 4 MB dies, 8-bit DDR per
die: CK/CK#, CS#, RWDS, DQ[7:0]). It has **no package pins**; the
`O_psram_*`/`IO_psram_*` top-level ports connect inside the
package through Gowin's PSRAM Memory Interface HS IP (IPUG943).
That IP is the intended route — a hand-rolled HyperRAM DDR
controller with calibration is not attempted here, and faking
one would be worse than an honest adapter skeleton.

`f00_psram` therefore has two architectures behind one req/done
handshake:

- `behavioural` — small synchronous RAM (default 8192 words,
  indexed bank[1:0]&offset[10:0], so banks alias every 4 and
  offsets every 2048 words), completing in 2 clocks. Verified by
  the testbenches; used for the GHDL synthesis shape check.
  **Never build this for the board** — the physical ports would
  be unconnected top-level pins looking for GPIO assignment.
- `gowin_ip` — adapter FSM + toggle-synchroniser clock crossing
  (27 MHz system ↔ IP user clock `clk_out` = 81/2 = 40.5 MHz) to
  a component declaration transcribed from the IP user guide.
  **UNVERIFIED**: generated entity name, port widths, address
  units and burst/data-mask semantics depend on the IP
  configuration and have not been checked against a generated
  core. The adapter assumes a 32-bit burst base address and that
  masking the unwanted half-word makes a 16-bit write safe; a
  read-modify-write of the full burst may be required. Reconcile
  against IPUG943 for the configured burst length at bring-up.

CPU wait states: the core has no stall input, so `f00_tang_soc`
gates the CPU clock (enable latched on the falling edge) from
LOAD1/STORE1 of a window access until the adapter pulses DONE.
Verified in simulation against the behavioural architecture
(including that the loaded value is the banked word). Clock
gating a fabric clock is a Gowin routing/timing risk; the clean
fix is a clock-enable input on `f00_cpu`, recommended before
relying on this at speed.

### Boot ROM (DOS)

Unified RAM is BSRAM-initialised (generic `BOOT_ENABLE`, default
on) with the DOS boot ROM image from the generated package
`f00_boot_init.vhd` — sparse `(address, word)` pairs, everything
else zero. The image is generated by `dos/gen_dos.py` from
`dos/boot_tang.f00` (the same boot ROM as the simulator's
`dos/boot.f00` at org `0x6000`, relocated); rerun the generator
rather than editing either file. Hardware boot is:

1. Stub at `0x0000` (3 words): `LOADIMM R29,0x2000; JUMPABS R29`.
2. Boot ROM at `0x2000`–`0x2476` (1143 words), buffers/vars/stack
   at `0x2800` (below `0x2C5B`) — clear of the DOS image
   (`<0x2000`) and of the boot code. This needs the full
   16K-word RAM; a smaller `RAM_WORDS` truncates the image.
3. The boot ROM initialises the TF card through the SD MMIO
   block, parses the FAT16 BPB, scans the root directory for
   `DOS.SYS`, follows its cluster chain loading the file bytes
   packed little-endian into RAM from `0x0000`, and jumps there.
   Any failure — no card, bad BPB, no `DOS.SYS`, oversized file,
   broken chain — prints `NO DOS` to screen and UART and halts
   in a self-jump.

Once the DOS is running the boot area is ordinary program-area
RAM (a program loaded at `0x2000` overwrites the boot ROM; that
is fine, booting is done). BSRAM init happens at configuration,
not at reset: after a successful boot, reset re-enters the DOS
at `0x0000` (the stub was overwritten by the DOS image); after a
failed boot the stub/boot ROM are intact, so reset retries the
card. See `dos/README.md` for the DOS itself, commands and the
`DOS.SYS` image format.

The phase-2 test program in `f00_tang_tb.vhd` (loaded over
the stub via the LOAD_* port) is: clear, `X` to CONSOLE, BANK 0 store `0x1234` at `0x8000`, BANK 1
store `0x5678`, read both back to UART, poll KB_STATUS, pop
KB_DATA to UART, CONSOLE getc echo, halt loop.

LEDs (active low on board): LED0 SD ready, LED1 SD busy, LED2 SD
error, LED3 keyboard ready, LED4 video busy/overflow, LED5
heartbeat. User button S1 (pin 3) pulses the CPU INTERRUPT input
(int-enable is off at reset; DOS may enable it). Reset button S2
(pin 4, also JTAG_SEL) is synchronised, debounced 10 ms, and
release waits for PLL lock.

## Pin sources

Cross-checked 18 Dec 2026. "Verified" = agreed by the schematic
net names and at least one independent constraint file/example.

| Signal | Pin(s) | Status / source |
|---|---|---|
| CLK27 | 52 | Verified — Sipeed examples, schematic |
| BTN_RESET_N | 4 | Verified — Sipeed LED example `sys_rst_n`; schematic PIN4 JTAG_SEL/S2 (holding it enables JTAG) |
| BTN_USER_N | 3 | Verified — schematic PIN3 BUTTON_S1, 1.8 V |
| UART_TXD / RXD | 17 / 18 | Verified — BL702 bridge, multiple examples |
| SD_SCLK/MOSI/CS_N/MISO | 36/37/38/39 | Verified — schematic PIN36_TF_SCLK, PIN37_TF_MOSI, PIN38_TF_CS, PIN39_TF_MISO |
| TMDS clock/blue/green/red P,N (`TMDS_CLK_P/N`, `TMDS_D_P/N[0..2]`) | 69,68 / 71,70 / 73,72 / 75,74 | Verified — Sipeed HDMI example `hdmi.cst`, schematic HDMI_D0/D1/D2/CK. Both P and N are explicit top-level ports constrained pin-by-pin; P-only ports + `.cst` pair syntax failed PnR PA2014 at repack7 |
| LED_N[0..5] | 10,11,13,14,15,16 | Verified — Sipeed LED example; active low; 1.8 V bank |
| PS2_CLK / PS2_DATA | 25 / 26 | **Chosen** GPIO-header pins, verified only as 3.3 V header GPIO (shared with USB D−/D+ header function in some designs — don't combine). Not a board function. Level-shift (see Keyboard) |
| PSRAM | — | No pins: die-stacked, via Gowin IP. Any GPIO assignment in the pin report means the wrong architecture was built |

Sources:

- Sipeed wiki, Tang Nano 9K:
  https://wiki.sipeed.com/hardware/en/tang/Tang-Nano-9K/Nano-9K.html
- Tang Nano 9K schematic (Tang_Nano_9K_3672):
  https://learn.lushaylabs.com/content/files/2022/08/Tang_Nano_9K_3672_schematic.pdf
- Sipeed TangNano-9K-example (HDMI/LED constraint files, via
  DeepWiki index):
  https://deepwiki.com/sipeed/TangNano-9K-example/5-hdmi-output-example
  and
  https://deepwiki.com/sipeed/TangNano-9K-example/2.2-led-pin-constraints-and-project-configuration
- Gowin FPGA Primitive User Guide (OSER10, ELVDS_OBUF, rPLL):
  https://www.gowinsemi.com/upload/database_doc/39/document/5bfcff2ce0b72.pdf
- Gowin PSRAM Memory Interface HS IP User Guide IPUG943
  (secondary copy; get the original from Gowin):
  https://manuals.plus/m/af09fa4d34637abbe4c303319421f07e873d1c6d717c6993cdd7b6665a9d629d
- Element14 community walkthrough of the PSRAM IP on a Tang
  Nano 9K (in-package ports, 81 MHz memory clock, two 32 Mbit
  channels, `clk_out` user clock):
  https://community.element14.com/technologies/fpga-group/b/blog/posts/tang-nano-9k-using-internal-psram-in-gowin-fpgas

No pin in the `.cst` is invented; the only chosen (not
board-defined) assignment is PS/2, marked as such above and in
the constraint file. I/O standards for buttons/LEDs (LVCMOS18)
follow the schematic `_1V8` net suffixes; if P&R disagrees with
the bank voltage, believe P&R and fix the `.cst`.

## Building with Gowin IDE

1. New FPGA Design Project; device **GW1NR-9C**,
   part **GW1NR-LV9QN88PC6/I5** (check the marking on your board —
   some are C7/I6).
2. Add sources: `ism.vhd`, `f00_alu.vhd`, `f00_regfile.vhd`,
   `f00_mmu.vhd`, `f00_bram.vhd`, `f00_cpu.vhd`,
   `f00_cpu_top.vhd` (from `vhdl-implementation/`),
   `soc/f00_spi_master.vhd`, `soc/f00_uart.vhd`,
   `soc/f00_sd_card.vhd`, and `tang/f00_boot_init.vhd`
   (generated boot-ROM init package), `tang/f00_dp_ram.vhd`,
   `tang/f00_video_text.vhd`, `tang/f00_ps2_kbd.vhd`,
   `tang/f00_psram.vhd`, `tang/f00_tang_top.vhd` (plus
   `tang/f00_ay8910.vhd` and `tang/f00_hdmi_audio.vhd`).
   Do **not** add the testbenches (`*_tb.vhd`,
   `f00_boot_image_pkg.vhd`).
   Top entity: `f00_tang_top` (generics default to the board
   configuration: Gowin primitives -- including explicit DPB
   RAMs -- + PSRAM IP). If synthesising `f00_tang_soc`
   directly instead, set its `USE_GOWIN_PRIMITIVES => true`
   generic or the RAMs are behavioural arrays again.
3. Generate the PSRAM IP: Tools → IP Core Generator → PSRAM
   Memory Interface HS. Two channels (32 Mbit each), memory
   clock 81 MHz. Add the generated files to the project, then
   reconcile the component declaration and burst/mask handling in
   `f00_psram.vhd` (`gowin_ip` architecture) with the generated
   entity and IPUG943. This step is expected to need edits.
4. PLLs: either reconcile the `rPLL` component declaration in
   `f00_tang_clocks` with the IDE primitive library, or generate
   two rPLL IP cores (27→135 MHz, 27→81 MHz) and replace the
   wrapper bodies with the generated instantiations.
5. Add `tang/f00_tang.cst` and `tang/f00_tang.sdc` as constraint
   files. If P&R reports PR2017 (dual-purpose pin), enable the
   needed options under Project → Configuration → Place & Route
   → Dual-Purpose Pin (Sipeed's examples need this; pin 4 is
   JTAG_SEL).
6. Synthesise, place & route, check the reports (below), generate
   the bitstream (`.fs`), program via the onboard BL702
   (SRAM for bring-up, embedded flash once it works).

## Test results (GHDL 4.1.0, `--std=08`)

`tang/run-tests.sh` — all passing, 18 Dec 2026:

- `f00_video_tb` — TMDS control tokens + disparity sequences
  (00×4, 55 AA 12 34) match independently computed DVI values;
  putc/cursor/attr/`\r`/`\b`/`\t`/clamp/wrap-scroll/explicit
  scroll/clear/newline-scroll cell contents verified; frame =
  858×525 clocks, DE = 720×480, hsync low 62×525, vsync low
  6×858.
- `f00_ps2_tb` — raw pop order/count; ASCII plain/shift/UK
  specifics (£, ¬ path, `@`, `#`)/caps/keypad-enter/arrow/F-key
  skipping; break codes remain queued after getc (simulator
  semantics); parity-error frame dropped + recovery; overflow
  saturates at 32 and sticks; clear resets queue/overflow/shift.
- `f00_tang_tb` — DOS boot ROM with no SD response: `NO DOS`
  on screen cells + UART (`NO DOS\r\n`), PC halted in the
  self-jump, no further output; loaded program: `X` on screen,
  PSRAM bank 0/1 write/read distinguished (`0x34`/`0x78` low
  bytes on UART, CPU clock-stall path), KB_STATUS/KB_DATA raw
  `0x1C`, CONSOLE getc `b` echoed; board top (sim clock/serialiser
  models): `NO DOS` on UART pins after debounce+lock and the
  failed SD INIT, TMDS clock pair toggling.
- `f00_boot_tb` — image-backed SD model (standard f00fs FAT16
  boot image, sparse-generated package): bad BPB signature and
  renamed-away `DOS.SYS` both print `NO DOS` with no banner;
  good card: boot ROM follows the FAT chain (68 CMD17 reads),
  DOS banner + `A>` prompt on UART, no `DISK ERROR`, `DIR`
  typed over UART RX lists the programs and DOS, prompt
  returns. Successful `DOS.SYS` load is now VHDL-verified, not
  only in the Python simulator.
- Existing `f00_spi_uart_tb`, `f00_sd_card_tb`, `f00_soc_tb`,
  `ism_directed_tb` — still passing, unmodified.
- Eight `NUMERIC_STD` metavalue warnings at `@0ms` in
  `f00_tang_tb` (two CPU instances, uninitialised internals
  before first clock) — same harmless class as `f00_soc_tb`.

## Synthesis shape check

GHDL `--synth` on `f00_tang_soc` (largest fully portable subset;
board top excluded because its simulation clock model is
non-synthesizable and the Gowin branch needs vendor libraries):
**passes** (pre-DPB; re-check after the wrapper change).
Inferred RAM/ROM then: unified RAM 16×16384, SD buffer 8×512,
cell RAM 64×500, video queue 32×256, font ROM 8×1552,
keyboard FIFO 8×32, behavioural PSRAM 16×8192.

Gowin trial synthesis (24 Dec 2026) proved inference does
**not** map the dual-read RAMs to BSRAM in this design
(framebuffer shapes: 262,144 / 131,072 / 65,536 DFFs; chunk
array not extracted; cell lane 32,768 DFFs). All dual-port
RAMs are therefore explicit DPB primitives now
(`f00_dp_ram16`, UG285 configuration: 16-bit ports, bypass
read, normal write, `INIT_RAM_00..3F` built from the init
value / sparse boot package). A Gowin re-run must confirm
26 DPB and no RAM-shaped DFF fallback.

### BSRAM block count -- 26 of 26

One DPB is 1024×16 (16 Kbit used of the 18 Kbit block).
Main RAM (16) + framebuffer (9) + font ROM (1) use all
**26 BSRAM blocks (468 Kbit)**, so everything else must
stay out of BSRAM (small FIFOs/tables carry
`syn_ramstyle="distributed_ram"`; PS/2 took a BSRAM block
in standalone synthesis before that was forced):

| RAM | Shape | BSRAM |
|---|---|---:|
| Main RAM | 16384×16 explicit DPB | 16 |
| Framebuffer + cell overlay | 8960×16 explicit DPB | 9 |
| Font ROM | 776×16 explicit DPB (2 glyph rows/word) | 1 |
| Text cells | 2000×16 in framebuffer words 6960..8959 | 0 |
| Video queue | 64×28 distributed RAM (`syn_ramstyle`) | 0 |
| SD block buffer | 512×8 distributed RAM (`syn_ramstyle`) | 0 |
| MMU tables | 2×256×10 distributed RAM (16 banks × 16) | 0 |
| **Total explicit** | | **26** |

The cell overlay is the price: text and bitmap are
mode-exclusive, bitmap writes destroy the text screen, and
leaving bitmap mode after any framebuffer write (or clear)
blanks the text screen before queued putc operations
replay. A bitmap peek with no framebuffer writes preserves
the text screen. Text queue operations are held while
bitmap mode is on; GFX_DATA writes in text mode steal
framebuffer port B from the text FSM for a cycle (it
retries; any GFX register access holds port B for
32 clocks so GFX_DATA readback stays valid). Scroll is a
row-offset change + bottom-row blank (~85 clocks) and clear
writes two cells per clock over both ports (~1000 clocks),
both 24 Dec 2026 logic fit.
No BSRAM block is spare: any inference surprise taking a
block (register file, FIFOs) overflows BSRAM, which is why
the small RAMs are pinned to distributed RAM above; only a
Gowin run proves none takes a block. The font DPB is
explicit because `syn_romstyle="block_ram"` on the FONT
constant was ignored (no extraction in the synthesis log,
font stayed in LUTs).
Behavioural PSRAM would add 8 DPB and is never for the
board; the fit trial stubs the PSRAM window
(`f00_tang_trial_top`, `PSRAM_ENABLE=false`) because the
Gowin PSRAM IP is not generated yet. A future 18-bit
packed framebuffer (8 DPB) plus a separate 2000×16 cell
RAM (2 DPB) would restore simultaneous text+bitmap, but
with the font DPB that is now 27/26 -- something else
would have to give.

### Logic fit -- measured components (24 Dec 2026)

Gowin logic total = LUT + ALU + 6×SSRAM. Repack3 trial:
**11200/8640** (9485 LUT + 479 ALU + 206 SSRAM), error
RP0006. Measured components (standalone/variant synthesis;
`tang/f00_fit_variants.vhd` holds the video and no-video
SoC tops for re-measurement):

| Component | LUT | ALU | SSRAM | Logic |
|---|---:|---:|---:|---:|
| CPU top (incl. MMU) | 5191 | 64 | 36 | 5471 |
| — of which MMU in context | 4100 | — | — | ~4100 |
| — MMU standalone | 389 | — | 192 | 1541 |
| SD card | 718 | — | 64 | 1102 |
| HDMI audio | 790 | 12 | 32 | 994 |
| AY synth | 602 | 136 | — | 738 |
| PS/2 keyboard | 267 | 25 | 8 | 340 |
| UART | 69 | — | — | 69 |
| Video + SoC glue + serialisers | unmeasured | | | rest |

The MMU was the hog: async-reset page tables mapped to
registers+muxes in context (2560 regs) while standalone
they inferred SSRAM. Fix (in `f00_mmu.vhd`): page/perm
bits in no-reset distributed RAM, valid bits in separate
async-reset vectors (reset still invalidates all entries),
and ENTRY_RDATA shares the translation read ports instead
of replicating the tables for a third port (192→96 SSRAM
expected). Expected MMU ≈ 96 SSRAM (576 logic) + valid
muxes, saving roughly 3300 logic; font ROM to explicit
DPB saves its LUT ROM on top. Target ≤8000 logic with
margin; only the Gowin re-run proves it. PSRAM IP
(~1004 LUT per Gowin's guide for 16-bit HS) is **not** in
the trial total and will need its own headroom.

Repack4 (that fix) instead overflowed **SSRAM: 272 vs
270 max** (RP0002, before any logic total). SSRAM is
16×4, so one read port costs (depth/16)×ceil(width/4),
and extra async read ports replicate the RAM. The 272
reconciles exactly:

| RAM | Shape × read ports | SSRAM |
|---|---|---:|
| MMU tables | 2× 256×9 ×1 | 96 |
| SD block buffer | 512×8 ×1 | 64 |
| Video queue | 128×32 ×1 | 64 |
| HDMI audio FIFO | 16×32 ×4 (head..head+3 in one cycle) | 32 |
| PS/2 FIFO | 32×8 ×2 (raw + scanner) | 8 |
| UART TX FIFO | 64×8 ×1 | 8 |
| **Total** | | **272** |

(Register file and AY regs have async reset, so they map
to registers+muxes, not SSRAM.) Two no-depth-loss fixes,
expected **-32 → ~240/270** (logic equivalent -192):

- HDMI audio FIFO: prefetch the ≤4 packet samples one
  per clock at H=724..727 into registers, latch the
  packet at H=728 (symbols start 734; invisible on the
  wire) -- one read port, 32→8 SSRAM. Take decision
  still snapshot at H=724; a push into a full FIFO at
  H=724..727 now drops where it was accepted against
  the same-cycle pop at H=724 (full needs sustained
  over-supply; drain is ~2.6× the 48 kHz supply).
- Video queue entry 32→28 bits, 64→56 SSRAM (width
  29..32 all cost 8 SSRAM per 16 entries, 28 costs 7).
  Encoding: put bit + index + attr + char; put-at-1999
  is the only put+scroll so the index implies it, and
  scroll/clear need no index (put=0, char 0/1 selects).

Next candidates if SSRAM still binds: PS/2 raw/scanner
port sharing (-4), UART TX FIFO 64→32 (-4), queue
128→96/64 (-14/-28 at 28 bits).

Repack5 measured **8841/8640 logic: 6737 LUT + 484 ALU +
270 SSRAM** (RP0006). SSRAM was exactly at cap, not the
expected 240: the +30 is mapper-chosen conversion of
register+mux structures to SSRAM when room allows. It
was already present at repack3 (206 = 176 named + 30),
absent at repack4 (272 = named exactly; dropped when
over cap), and back at repack5 (240 named + 30). The
likely composition is the register file (24: CPU-top
standalone measured 36 SSRAM with its 3 read ports
including debug, so ~12/port, 2 ports in context) plus
the bitmap palette (16×12, 2 read ports = 6). Either
way it is the mapper trading LUT muxes for SSRAM at
6 logic each, which helps the logic total; SSRAM will
tend to refill towards the cap whenever named SSRAM
shrinks, so logic, not SSRAM, is the binding number.

Repack6 structural shave (24 Dec 2026), target ≤8000
logic with margin, SSRAM ≤250 named+mystery:

- Video queue 128→64 entries: -28 SSRAM (-168 logic).
  Scroll is now a row-offset change (~85 clocks, was
  ~5760 copying cells) and clear writes two cells per
  clock over both framebuffer ports (~1000 clocks), so
  queue pressure is the ~42 puts during a clear at CPU
  putc rate; 64 absorbs that. Overflow still drops +
  sticks OVERFLOW.
- PS/2 FIFO one shared read port (RAW_REQ claims it
  while KB_DATA is addressed, scanner pauses): -4 SSRAM.
  UART TX FIFO stays 64: DOS does not poll TX, and
  halving would halve the unpolled burst threshold
  (64→32 chars) for only -24 logic.
- MMU valid bit into the table entry (9→10 bits, same
  SSRAM width group), tables banked 16×16 so the reset
  clear walk zeroes all banks in 16 clocks; valid reads
  0 during the walk and a 1-deep pending register
  protects an in-walk entry write (at most one can land:
  earliest valid write is LOADIMM+SUPERSWAP = 12 clocks
  after reset release, writes ≥12 clocks apart). Removes
  512 valid DFFs, two 256:1 muxes and their write decode.
- HDMI audio packet build serialised over H=728..732
  (one subpacket BCH circuit reused, was four parallel
  plus header) and packet shift registers instead of
  64:1 symbol muxes. Wire timing/contents unchanged.
- Ranged arithmetic where unbounded `natural`/`integer`
  built 32-bit circuits: SD retry/timeout counters, AY
  mix/amp/envelope variables, video `mod_const`.
- Text palette as a formula (nibble = bit,I,bit,I, brown
  special case) instead of two 16×24 ROM ports; one
  cursor /80 divider shared by `\n` and `\r`; GFX/KB
  decode from page select + low nibble instead of nine
  16-bit compares; ALU ADD/SUB share one adder.

Named SSRAM is now MMU 96 + SD 64 + queue 28 + HDMI 8 +
PS/2 4 + UART 8 = 208, +30 mystery = **~238 expected**
(mapper refill could push it back towards 270 while
converting more muxes; that trades against LUT).
GHDL-synth + Yosys generic-cell count for the whole SoC
(primitives on, PSRAM stubbed, RAMs as $mem) fell
56,825 → 49,756 cells (-12.4%); applying that ratio to
LUT+ALU (7221 → ~6330) plus 238×6 SSRAM gives
**~7750 logic estimated, ±250. Measured repack6 Gowin
synthesis: PASSED, 7518/8640 logic (5626 LUT + 416 ALU +
246 SSRAM), BSRAM 26/26, SSRAM 246/270, registers 2192**
(mapper refill +38 over 208 named). One new warning,
EX4160 latch hdr_r[3] (dead 4th header byte), fixed by
shrinking header_t to 3 bytes. Repack7 synthesis passed
with that latch gone; PnR then stopped on ERROR PA2014
(ELVDS_OBUF OB not connected to a top-level port — see the
status summary at the top for the fix, awaiting PnR rerun).
PSRAM IP (~1004 LUT) is still
not in the trial total and will need its own headroom
or further cuts.

## Bring-up checklist

1. Gowin project as above; first build with PSRAM IP generated
   and declarations reconciled. Check synthesis warnings for
   inferred latches and unbound components, and that the RAMs
   are explicit DPB (26 for the full design of 26
   available, see block count above; video 10 incl. font,
   main RAM 16) with
   no RAM-shaped DFF fallback. Confirm the boot image landed
   in main-RAM INIT_RAM (stub at word 0) -- a wrong INIT_RAM
   row order boots to garbage, not NO DOS.
2. Pin report: every `.cst` pin assigned as intended; PSRAM
   ports **not** assigned to GPIO; HDMI pairs P/N correct —
   specifically `TMDS_CLK_N`=68, `TMDS_D_N`=70/72/74 assigned
   (the repack7 PA2014 blocker: ELVDS_OBUF OB must reach
   these top-level ports; if PA2014 recurs, the OB wiring or
   the `.cst` regressed to P-only/pair syntax);
   button/LED bank voltage accepted.
3. Timing report: 27 MHz system, 135 MHz serialiser FCLK,
   81/40.5 MHz PSRAM domains; gated CPU clock path analysed or
   explicitly constrained; PSRAM CDC paths false-pathed as
   designed.
4. Program SRAM, watch LEDs: heartbeat toggling, LED4 mostly
   off. With no TF card (or no `DOS.SYS` on it), UART 115200 8N1
   on the BL702 port and HDMI should both show `NO DOS` — that
   alone proves CPU, BSRAM boot init, SD INIT failure path,
   console and UART. With a FAT16 card carrying `DOS.SYS`, the
   DOS banner and `A>` prompt should appear instead.
   If UART works but HDMI doesn't: check monitor accepts
   720×480@59.94, then OSER10 PCLK/FCLK phase and ELVDS pair
   polarity. If neither: clock/reset/PLL lock first.
5. PS/2: level shifter wired, keyboard powered, type at the
   DOS prompt — characters echo on screen and UART. Check UK
   keys (`"`, £, `@`, `#`).
6. PSRAM: run a memory test program through the window (write
   pattern per bank, read back, all 256 banks) before trusting
   DOS to it. Expect adapter edits (burst/mask/address units).
7. SD/DOS boot: FAT16 card with `DOS.SYS` in the TF slot;
   power-cycle (BSRAM init is at configuration) and check the
   DOS banner/prompt, `DIR`, `RUN` a program. Check DAT1/DAT2
   pull-up behaviour on your board revision if init is flaky.
8. Only then: embedded-flash bitstream.

## What is NOT verified

- **Gowin PnR/bitstream done, timing failed, no board
  bring-up.** Repack8 (24 Dec 2026, faster PnR 0/0/0):
  synthesis passed (7518/8640 logic), PnR passed after the
  TMDS constraint fix (P-side-only `LVCMOS33D`; CT1109/
  CT1000 otherwise), logic 7600/8640, BSRAM 26/26,
  `.fs` 3,558,476 bytes generated, not programmed.
  Timing: CLK27 Fmax 10.185 MHz vs 27 MHz, 2694 setup-
  violated endpoints, TNS -85928.766 ns, hold clean. Trial synthesis proved inference
  fails for the dual-read RAMs; the DPB wrapper (including
  INIT_RAM row order and function-built INIT_RAM generics) is
  written from UG285 and awaits its Gowin run. LUT and timing
  figures are estimates; pin I/O standards for the 1.8 V bank
  follow schematic net names, not a P&R report.
- **BSRAM repacking**: 26 explicit DPB vs 26 blocks
  (above), cell RAM overlaid on the framebuffer tail,
  font ROM in the last block. Repack6 synthesis confirms
  queue/SD/MMU/register-file/FIFOs stay out of BSRAM
  (26/26) and logic 7518 ≤8000.
- **DPB same-address read/write** is not guaranteed by UG285
  (simulation is read-old). Audited collisions: display
  scanout vs write (one cell/pixel glitch), CPU fetch vs store
  to the fetch address (collision data discarded, re-read
  before latch), queue head/tail (pushes to a full queue drop,
  so head/tail never collide on a pop). See `f00_dp_ram.vhd` header.
- **rPLL/OSER10/ELVDS declarations** are from documentation,
  unreconciled with the installed IDE libraries; PLL divider
  encodings (FBDIV/ODIV) in particular must be checked or
  replaced with IP-generated wrappers.
- **PSRAM `gowin_ip` architecture** is an adapter skeleton:
  entity name/ports, address units, burst length and data-mask
  semantics, write-completion timing and channel mapping are
  all UNVERIFIED. The behavioural architecture proves the
  window/bank/stall contract, not the memory.
- **CPU clock gating** for PSRAM wait states is simulation-
  verified only; fabric clock gating may need a clock-enable
  refactor of `f00_cpu` for clean Gowin timing.
- **HDMI electricals**: emulated-LVDS levels through the board's
  AC coupling, +5 V/HPD/EDID handling (none — DVI-style video
  only, no EDID read; HDMI audio data islands are now
  generated — see below — but sink compatibility beyond
  "CEA mode" are unproven. Some TVs are known to reject
  Tang Nano HDMI output that monitors accept.
- **PS/2 electricals** and keyboard tolerance of 3.3 V pull-ups;
  no host-to-device commands (keyboard LEDs not driven).
- **SD on real cards** — inherited from `soc/` (behavioural
  model only); TF slot pull-ups/DAT1/DAT2 state to confirm.
- **DOS boot on hardware**: the boot ROM is integrated in the
  bitstream source (BSRAM init stub -> `0x2000` -> `DOS.SYS`
  from TF -> `0x0000`); no-card, bad-BPB and missing-`DOS.SYS`
  `NO DOS` paths and a successful load + `DIR` are
  GHDL-verified against an image-backed SD model
  (`f00_boot_tb`), but not yet against a real card. Screen contents survive reset (RAM init only at
  configuration); software must clear.
- Deviations from the simulator, by design: keyboard FIFO 32
  (not 256), CONSOLE read mid-scan returns 0 once, BANK stores
  8 bits, attribute byte gains fg/bg/blink meaning, RAM wraps
  at 16K words outside the window.


## HDMI audio (18 Dec 2026)

`f00_ay8910.vhd` is an AY-3-8910-style synth (3 square
channels, noise LFSR, mixer, 16-level log volume, 16-shape
envelope) at MMIO `0x7FE0`–`0x7FEF`, producing 48 kHz stereo
samples (ABC spread, DC-blocked) plus a sigma-delta PWM
fallback output (not pinned out in the board top).
`f00_hdmi_audio.vhd` inserts HDMI data islands into
horizontal blanking: audio sample packets every line, ACR
(N=6144, CTS=27000 — exact for 48 kHz at the 27 MHz pixel
clock, both derived from the same oscillator), AVI
InfoFrame (VIC 3) and Audio InfoFrame (2ch L-PCM 48 kHz
16-bit) once per frame in vertical blanking, with TERC4
coding, BCH ECC, guard bands and video/data preambles.
`f00_hdmi_audio_tb.vhd` captures the TMDS stream, decodes
the islands independently and verifies ECC, ACR values,
InfoFrame checksums and the audio sample sequence;
`f00_ay8910_tb.vhd` checks register masking, tone period,
noise, envelope shapes and the 48 kHz sample rate.

Honest limits: unverified on a real TV/Tang until the board
arrives. Some sinks are picky about ACR and InfoFrames; if a
TV stays silent, check ACR acceptance first. Envelope timing
runs twice as fast as a real AY for the same EP (halve EP
for AY-identical), the volume curve is a ~3 dB/step
approximation, and there are no AY I/O ports.
