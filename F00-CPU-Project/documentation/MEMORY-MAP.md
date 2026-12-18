# f00 Memory Map and Boot Sequence (Tang Nano 9K)

Jeff's direction, 18 December 2026: *"in harvard design you can map
both code and data address to the same memory so its like von
neumann. we should do this for the dos to work. what could we use
the 8 meg for? huge overkill lol"*

So: the CPU core keeps Harvard instruction/data ports, but the SoC
maps **both ports to the same physical memory**. Von Neumann
behaviour over Harvard ports: the monitor/DOS loads a program into
RAM and jumps to it, and self-modifying code works. One 64K-word
(128 KiB) logical address space; code, data, stack and loaded
programs all live in it. The web IDE simulator models the same
unified memory (`rom` and `ram` are one array), and the GHDL
harness runs the program library the same way, so DOS and games run
identically in simulator and VHDL.

## Target board

Tang Nano 9K: GW1NR-9 (8,640 LUT4), 468 Kbit BSRAM, 64 Mbit
(8 MB) PSRAM, 32 Mbit SPI flash, TF/microSD slot, HDMI, USB-C
BL702 JTAG/UART, RGB/SPI display FPC, 2x24 GPIO. Pin assignments
must be taken from the board schematic at bring-up; nothing here
invents pin numbers.

## Logical address space (16-bit words)

| Range | Use |
|---|---|
| `0x0000`–`0x0FFF` | Monitor/DOS (boot image lands here; re-entry `0x0010`) |
| `0x1000`–`0x1FFF` | Program data / workspace (program library data at `0x1000`) |
| `0x2000`–`0x3FFF` | Loaded program area (monitor `L`/`R` at `0x2000`, inside 16K-word BSRAM) |
| `0x4000`–`0x7FEF` | Expansion (PSRAM window / larger RAM builds) |
| `0x7FF0`–`0x7FF7` | SD-card controller MMIO (see `vhdl-implementation/soc/README.md`) |
| `0x7FF8` | PSRAM bank register (reserved; PSRAM controller is stretch) |
| `0x7FF9`–`0x7FFE` | Reserved MMIO (HDMI console / PS/2 keyboard, stretch) |
| `0x7FFF` | UART: store = transmit byte, load = received byte |
| `0x8000`–`0xBFFF` | PSRAM bank window (16K words per bank, stretch) |
| `0xC000`–`0xFFFF` | Expansion / framebuffer window (stretch) |

MMIO stores are suppressed from RAM. The monitor contract: entry
`0x2000` with R0 = `0x7FFF`, return by jumping to `0x0010`, do not
write below `0x2000` except the UART.

## Physical memory

* **BSRAM (468 Kbit)** is main memory. It cannot hold the full
  64Kx16 unified space (that is 1 Mbit), so the SoC RAM is a
  generic-sized window at the bottom of the space: 16K words
  (256 Kbit) leaves room for the MMU tables (512x16), SD sector
  buffer and HDMI text buffer; 24K words (384 Kbit) is the likely
  ceiling. The monitor, games and loaded programs all fit easily —
  the largest program is the monitor at 520 words total.
* **PSRAM (8 MB)** is the huge overkill, and that is the point:
  banked expansion through the `0x8000` window (256 banks of
  16K words = 4M words), a RAM disk for the DOS, and/or an HDMI
  framebuffer (640x480x8bpp is 300 KiB — trivial in 8 MB). A PSRAM
  controller is **not yet implemented**; the bank register and
  window are reserved in the map so software can be written
  against them.
* **SPI flash (32 Mbit)** holds the FPGA bitstream and can hold a
  fallback monitor image.
* **TF/microSD** is the DOS disk: SD over SPI
  (`vhdl-implementation/soc/f00_sd_card.vhd`, CMD17/CMD24 block
  read/write, simulated against a behavioural card model).

## Boot sequence (design; boot ROM not yet implemented)

1. FPGA configures from SPI flash; BSRAM is initialised with a
   small boot ROM at `0x0000` (BSRAM init contents).
2. Boot ROM initialises the SD card over SPI (CMD0/CMD8/ACMD41).
3. Boot ROM reads the DOS image from a fixed sector (or, stretch,
   a FAT file) into RAM at `0x0000` and jumps to it.
4. If no card or no image: fall back to the monitor image in
   SPI flash/BSRAM, banner + `F00> ` prompt on the UART
   (USB-C BL702 bridge) so the board is usable with just a cable.
5. Monitor `L` loads hex over UART today; loading from SD is the
   same code path once the boot ROM exists.

## Peripherals (documented, stretch)

* **HDMI text console**: 80x25 character buffer (2,000 words) in
  BSRAM or PSRAM, font ROM in BSRAM, TMDS output. Registers
  reserved at `0x7FF9`–`0x7FFE`. Not implemented.
* **PS/2 keyboard via GPIO**: two GPIO pins (clock/data), shift
  register + scancode FIFO, interrupt on keypress. Not
  implemented; UART input covers bring-up.

## What is implemented vs documented

Implemented and simulated: unified-memory SoC (CPU + RAM + UART +
SD/SPI) in `vhdl-implementation/soc/`, monitor/DOS with load/run,
program library, simulator parity. Documented only: boot ROM,
PSRAM controller/banking, HDMI console, PS/2 keyboard, FAT.
Synthesis and real-board bring-up have not been run yet.
