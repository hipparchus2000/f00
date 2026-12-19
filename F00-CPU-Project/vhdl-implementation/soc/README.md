# f00 SoC: SPI, SD card, UART and unified-RAM system

> **Board build? Read `../tang/README.md` first** (and
> `documentation/TANG-BRINGUP.md`). This directory is the
> pre-Tang portable SoC (`f00_soc`); the Tang board top extends
> it with HDMI console/bitmap, PS/2 keyboard, AY sound and the
> banked PSRAM window, and its LED meanings differ from the
> ones below. Statements here like "PSRAM not implemented" and
> "no pin assignments" are about `f00_soc` itself, not the
> board build.

Storage, serial and system-integration VHDL for the f00 CPU,
targeting the **Tang Nano 9K** (Gowin GW1NR-9: 8,640 LUT4,
468 Kbit BSRAM, 64 Mbit / 8 MB PSRAM, 32 Mbit SPI flash, TF card
slot, HDMI, USB-C with BL702 UART bridge). Everything here is
portable, synthesizable VHDL-2008 with **no vendor primitives and
no pin assignments** — a thin board wrapper (not included) maps
`f00_soc` ports to pins once the schematic details below are
confirmed. Existing core files (`ism.vhd`, `f00_cpu.vhd`,
`f00_cpu_top.vhd`, …) are untouched; this directory only adds.

## Files

| File | Contents |
|---|---|
| `f00_spi_master.vhd` | SPI master, mode 0, MSB first, runtime clock divider, caller-owned CS |
| `f00_sd_card.vhd` | SD card controller (SPI mode): init, single-block read/write, 512-byte buffer RAM |
| `f00_uart.vhd` | 8N1 UART TX+RX, overrun/framing flags |
| `f00_soc.vhd` | `f00_soc` (CPU + unified RAM + UART + SD MMIO) and `f00_soc_ram` (dual-port RAM) |
| `f00_spi_uart_tb.vhd` | SPI slave-model test + UART loopback/overrun/framing test |
| `f00_sd_card_tb.vhd` | Behavioral SD card model + controller test (SDHC and SDSC paths) |
| `f00_soc_tb.vhd` | End-to-end: CPU programs print, drive SD via MMIO, echo UART RX |

## Architecture

```
                 +------------------- f00_soc --------------------+
                 |                                                |
   CLK --------> |  f00_cpu_top ---- IMEM ----+                   |
   RESET_N ----> |       |                    v                   |
   INTERRUPT --> |       |             f00_soc_ram (unified,      |
                 |       +---- DMEM -->  dual-port, synchronous)  |
                 |       |                    ^                   |
                 |       |  0x7FF0..0x7FF8    | LOAD_* (boot)     |
                 |       +---- MMIO decode ---+                   |
                 |       |        |                               |
                 |       |        v                               |
                 |       |   f00_sd_card --SPI--> SD_SCLK/MOSI/   |
                 |       |        ^               MISO/CS_N       |
                 |       |  0x7FFF (in cpu_top)                   |
                 |       +--> TX FIFO (64 B) --> f00_uart --> UART_TXD
                 |       <---------------------- f00_uart <-- UART_RXD
                 +------------------------------------------------+
```

### Unified von Neumann memory over the Harvard ports

The core presents separate instruction/data ports, but both are
wired to **one** synchronous dual-port RAM (`f00_soc_ram`): port A
is the fetch read port, port B the data read/write port. Code and
data therefore share one address space — a monitor/DOS can LOAD a
program from SD into RAM and RUN it, self-modifying code works,
and there is no separate instruction store to keep coherent. Both
reads are synchronous (address in cycle N, data in cycle N+1),
matching the core's fetch/load sequencing; a data write and a
fetch of the same address in the same cycle return the old word
on the fetch port. Addresses wrap modulo `RAM_WORDS`.

`RAM_WORDS` defaults to **16384 words (32 KiB = 256 Kbit of BSRAM)**, so monitor code (0x0000), program data (0x1000) and the monitor load/run area (0x2000) are all real RAM with no wrap aliasing.
The board's 468 Kbit BSRAM cannot hold the full 64K-word space
(1 Mbit), but 16,384 words (32 KiB, 256 Kbit) should also fit
alongside the SD buffer; 32,768 words (512 Kbit) does not. The
long-term answer for a full 64K-word space plus expansion is the
board's **8 MB PSRAM** behind a banked window (below), and/or
larger-RAM stretch on other boards — a PSRAM controller is
documented stretch, not implemented here.

### Memory map (physical, after the MMU)

In supervisor mode virtual = physical, so boot/monitor/DOS code
uses these addresses directly; user mode needs a mapping for
physical page `0x7F` to reach the MMIO block.

| Range | Meaning |
|---|---|
| `0x0000`–`0x7FEF` | Unified RAM (wraps modulo `RAM_WORDS`; with the 16K-word default, `0x4000` aliases `0x0000`, etc.) |
| `0x7FF0`–`0x7FF7` | SD card + UART status MMIO (below) |
| `0x7FF8` | **BANK register — reserved** for the PSRAM expansion window. Stored and read back today; no PSRAM controller/window behind it yet |
| `0x7FF9`–`0x7FFE` | Reserved (currently fall through to wrapped RAM — do not rely on that) |
| `0x7FFF` | UART data: store = transmit low byte, load = received byte (acknowledges it) |
| `0x8000`–`0xBFFF` | **Stretch:** PSRAM banked window (16K words × banks via `0x7FF8`) as RAM disk / framebuffer. Currently wraps to RAM — do not rely on that |
| elsewhere | RAM wrap (see above) |

Boot is likewise documented-not-implemented: the intended shape is
a small boot ROM image in BSRAM that initialises the SD card,
loads DOS from the TF card into RAM and jumps to it. Today the
`LOAD_ADDR/LOAD_DATA/LOAD_WE` port (use only while `RESET_N='0'`)
is the hook a bootloader or testbench uses to place a program in
RAM; tie `LOAD_WE='0'` if unused.

### MMIO registers

16-bit words; byte-wide fields in the low byte. RAM writes to the
MMIO range are suppressed. Note the trap/interrupt return-PC push
uses physical SR1 directly — never point SR1 into
`0x7FF0`–`0x7FFF`.

| Addr | Name | Access | Meaning |
|---|---|---|---|
| `0x7FF0` | STATUS / CONTROL | R / W | R: `[0]` SD ready, `[1]` SD busy, `[2]` SD error, `[3]` CCS (1=SDHC/SDXC), `[4]` UART TX FIFO overflow (sticky), `[5]` UART RX valid, `[6]` UART RX overrun, `[15:8]` SD error code. W: `[0]` start INIT, `[1]` start block READ, `[2]` start block WRITE, `[3]` clear TX overflow, `[4]` reset data pointer. Write one action bit at a time (priority INIT > READ > WRITE) |
| `0x7FF1` | BLOCK_ADDR_LO | R/W | Block number bits 15:0 |
| `0x7FF2` | BLOCK_ADDR_HI | R/W | Block number bits 31:16 |
| `0x7FF3` | DATA_PTR | R/W | Buffer index 0–511 |
| `0x7FF4` | DATA_BYTE | R/W | `buffer[DATA_PTR]`; pointer auto-increments (mod 512) after every load/store here |
| `0x7FF5` | ERROR_CODE | R | `[7:0]` SD error code, `[15:8]` last SD R1 |
| `0x7FF6` | UART_STATUS | R | `[0]` RX valid, `[1]` RX overrun, `[2]` TX FIFO empty, `[3]` TX FIFO full, `[15:8]` TX FIFO bytes queued |
| `0x7FF7` | ID | R | Constant `0xF001` (presence check) |
| `0x7FF8` | BANK | R/W | Reserved PSRAM bank register (stored/read back, no window yet) |

Typical SD sequence from f00 code: `CONTROL=1` (INIT), poll
STATUS until ready=1 and busy=0; set BLOCK_ADDR_LO/HI; for a read,
`CONTROL=2`, poll busy=0 and error=0, `DATA_PTR=0`, then load
DATA_BYTE 512 times. Writing mirrors it: fill via DATA_BYTE,
set LBA, `CONTROL=4`, poll. (`f00_soc_tb` program 2 does exactly
this, including polling with `AND` + `JUMPRIMMZ`.)

### UART

8N1, `BAUD_DIV = CLK_HZ/BAUD` clocks per bit (27 MHz / 115200 →
234, i.e. 115385 baud, +0.16%). The CPU store to `0x7FFF` is
fire-and-forget and far faster than the baud rate, so the SoC
puts a **64-byte TX FIFO** in front of the transmitter; if it
fills, bytes are dropped and the sticky overflow flag (STATUS
bit 4) is set rather than stalling the CPU (which has no
wait-state input). Poll UART_STATUS before long prints if drops
matter. RX holds one byte: load `0x7FFF` returns and
acknowledges it; a byte arriving while one is held is dropped
and overrun sticks (STATUS bit 6 / UART_STATUS bit 1).

### SPI master

Mode 0 (SCLK idle low, MOSI changes on falling edges, MISO
sampled on rising), MSB first, 8-bit words. `START` pulse while
not `BUSY`; `DONE` pulses with `RX_DATA`. The divider is a
half-period in system clocks (`SCLK = CLK/(2·div)`), settable at
runtime via `CLK_DIV_IN` (0 = `CLK_DIV` generic) — that is how
the SD controller switches speed after init. CS is deliberately
caller-owned, since SD operations span many bytes under one CS.

### SD card controller

SPI-mode init and single-block transfer:

- **Init:** 80 clocks with CS high (spec ≥74), CMD0 (CRC `0x95`,
  retried), CMD8 (`0x1AA`, CRC `0x87`; illegal-command reply =
  v1 card), CMD55/ACMD41 loop with HCS set for v2 cards (CS held
  low across the pair), CMD58 OCR → **CCS bit**, CMD16 to force
  512-byte blocks on SDSC. Init SCLK defaults to 27 MHz/68 ≈
  **397 kHz** (spec ≤400 kHz until initialised); run SCLK is
  27 MHz/4 = **6.75 MHz** (`SD_RUN_DIV=1` gives 13.5 MHz if
  wiring is short and clean).
- **Read:** CMD17, wait for `0xFE` data token (data-error tokens
  and timeouts reported), 512 bytes into the buffer, CRC bytes
  clocked out and discarded.
- **Write:** CMD24, gap byte, `0xFE` token, 512 buffer bytes,
  dummy CRC, data-response check (`xxxxx101` = accepted), then
  wait out the card's `0x00` busy bytes.
- **Addressing:** CCS=1 (SDHC/SDXC) → argument is the block
  number; CCS=0 (SDSC) → argument is `BLOCK_ADDR·512`.
- **Buffer:** internal 512×8 RAM. In the SoC it is reached
  through DATA_PTR/DATA_BYTE; standalone, through the
  `BUF_ADDR/BUF_WDATA/BUF_WE/BUF_RDATA` port (synchronous read).
  The controller owns the buffer while `BUSY`; external accesses
  then are ignored.
- **Errors:** sticky `ERROR` + code until the next start:
  1 CMD0, 2 CMD8 echo, 3 ACMD41 timeout, 4 CMD58, 5 CMD16,
  6 CMD17 R1, 7 data token, 8 CMD24 R1, 9 write response
  rejected, 10 write-busy timeout, 11 not initialised,
  12 CMD55. READ/WRITE before a successful INIT fail with 11.
  READY survives read/write errors; re-INIT if the card state is
  in doubt.

**Scope limits, honestly:** 512-byte blocks only, one block per
operation (no CMD18/CMD25 multi-block, no erase), no
card-detect/write-protect, no read-CRC checking (normal in SPI
mode, where CRC checking is off by default; only CMD0/CMD8 carry
mandatory CRCs and those are correct), no SDIO 4-bit mode.

## Tang Nano 9K bring-up assumptions — verify before wiring

No pin numbers are baked in anywhere; these are the assumptions a
board wrapper must check against the Tang Nano 9K schematic:

- **Clock:** 27 MHz board oscillator assumed (`CLK_HZ` generic).
  Confirm which pin it lands on and whether a PLL is wanted
  (none is required at these speeds).
- **UART:** assumed to reach the BL702 USB-C UART bridge pins at
  115200 8N1. Confirm the FPGA-side TX/RX pin pair, that the
  bridge is not also driving them during programming, and the
  host-side device/baud.
- **TF slot in SPI mode:** the slot is wired for SDIO; SPI mode
  reuses CLK→SCLK, CMD→MOSI, DAT0→MISO, DAT3→CS_N. Confirm those
  four pins, 3.3 V signalling, and pull-ups (DAT3/CS and DAT0/MISO
  in particular; DAT1/DAT2 should be pulled up / left in a sane
  state per the SD spec). Card power and any power-enable pin
  need checking too.
- **LEDs:** `LED[5:0]` = heartbeat, TX FIFO non-empty, RX valid,
  SD error, SD busy, SD ready. Confirm LED polarity (Tang Nano
  LEDs are typically active-low) and invert in the wrapper if so.
- **Reset:** `RESET_N` is active-low, asynchronous in the core.
  Confirm button polarity and add a synchroniser/debounce in the
  wrapper if a physical button drives it.
- **PSRAM/flash/HDMI pins** are untouched by this design; the
  reserved BANK register and window are the documented stretch
  path for the 8 MB PSRAM (RAM disk / framebuffer), alongside an
  HDMI text console and PS/2 keyboard — all documented stretch
  peripherals, **not implemented** here.
- **Resource fit is unproven:** no synthesis has been run. RAM
  sizing above is arithmetic against the 468 Kbit BSRAM figure;
  LUT/timing fit of CPU + SD + UART in 8,640 LUT4 at 27 MHz needs
  a Gowin synthesis run to confirm (the design is small and the
  clock modest, but that is an expectation, not a result).

## Running the testbenches

GHDL 4.1.0, `--std=08`. From `vhdl-implementation/`:

```sh
GHDL=ghdl   # or GHDL=/path/to/ghdl
V=$PWD      # vhdl-implementation/, before changing directory
mkdir -p /tmp/f00soc && cd /tmp/f00soc
$GHDL -a --std=08 $V/ism.vhd $V/f00_alu.vhd $V/f00_regfile.vhd \
  $V/f00_mmu.vhd $V/f00_bram.vhd $V/f00_cpu.vhd $V/f00_cpu_top.vhd \
  $V/soc/f00_spi_master.vhd $V/soc/f00_uart.vhd $V/soc/f00_sd_card.vhd \
  $V/soc/f00_soc.vhd $V/soc/f00_spi_uart_tb.vhd \
  $V/soc/f00_sd_card_tb.vhd $V/soc/f00_soc_tb.vhd
for tb in f00_spi_uart_tb f00_sd_card_tb f00_soc_tb; do
  $GHDL -e --std=08 $tb && $GHDL -r --std=08 $tb
done
```

Each testbench prints `... ALL TESTS PASSED` and exits 0, or
reports the failing checks and exits non-zero. What they cover:

- **`f00_spi_uart_tb`** — full-duplex byte exchanges against a
  mode-0 slave model (including runtime divider change); UART
  loopback of `00 55 A5 FF 41 0A`; overrun keeps the first byte
  and sticks the flag; bit-banged bad stop bit sets framing,
  discards the byte, receiver recovers.
- **`f00_sd_card_tb`** — behavioral card (CMD0/8/55/41/58/16/17/24,
  NCR filler, data token, write data-response + busy). SDHC path:
  read-before-init refused (error 11), init with ACMD41 busy
  twice, CMD0/CMD8 CRCs verified by the model, block read
  verified byte-for-byte over all 512 bytes, block write captured
  and verified byte-for-byte, re-read. SDSC path (second
  instance, CCS=0): CMD16 issued, byte addressing verified
  (block 3 → argument `0x600`).
- **`f00_soc_tb`** — CPU programs loaded via the boot port into
  unified RAM: prints `OK\n` decoded off the TXD pin; drives the
  SD card entirely through MMIO (INIT, READ block `0x123`, WRITE
  back to `0x46`, first 4 buffer bytes + `D` to UART, written
  block captured and verified); BANK/ID register read-back; UART
  RX poll/echo of a bit-banged `Z`.

Simulation uses small dividers (SD init/run div 2/1, UART
100 ns/bit) so the whole suite runs in seconds; the defaults in
the RTL are the 27 MHz board values. Four `NUMERIC_STD`
metavalue warnings at `@0ms` in `f00_soc_tb` come from
uninitialised core-internal values before the first clock edge
and are harmless.

## What is NOT verified

- **No real SD card** — only the behavioral model. Real cards
  vary in NCR length, ACMD41 ready time, write-busy duration and
  token timing; the timeouts are generous but unproven on
  hardware, as is signal integrity at 6.75/13.5 MHz through the
  TF slot wiring.
- **No Gowin synthesis, place-and-route or timing closure**, and
  no pin constraints. BRAM/LUT fit is estimated, not measured.
  (GHDL's own `--synth` elaboration of `f00_soc` does pass and
  infers both RAMs — 16×8192 unified RAM and 8×512 SD buffer —
  which is a useful shape check, but it is not a Gowin result.)
- **No board bring-up**: clock/UART/TF-slot/LED/reset assumptions
  above are exactly that — assumptions to check against the
  schematic.
- **Stretch items are documented only**: PSRAM controller +
  banked window (BANK register reserved at `0x7FF8`), boot ROM
  loading DOS from TF, HDMI text console, PS/2 keyboard,
  multi-block SD transfers, interrupt-driven I/O (the CPU
  INTERRUPT input is passed through but nothing here drives it).
