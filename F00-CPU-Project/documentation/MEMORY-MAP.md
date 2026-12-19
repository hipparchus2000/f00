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
are in `vhdl-implementation/tang/f00_tang.cst`, each sourced in
the tang README "Pin sources" (schematic net names + Sipeed
examples); the only chosen assignment is PS/2 on GPIO 25/26,
labelled chosen. Nothing here invents pin numbers.

## Logical address space (16-bit words)

| Range | Use |
|---|---|
| `0x0000`–`0x0FFF` | Monitor/DOS (boot image lands here; re-entry `0x0010`) |
| `0x1000`–`0x1FFF` | Program data / workspace (program library data at `0x1000`) |
| `0x2000`–`0x3FFF` | Loaded program area (monitor `L`/`R` at `0x2000`, inside 16K-word BSRAM) |
| `0x4000`–`0x7FEF` | Expansion (PSRAM window / larger RAM builds) |
| `0x7FD0`–`0x7FD7` | Bitmap graphics 224×160×4bpp, palette/scroll/frame (see `documentation/DOS.md`) |
| `0x7FE0`–`0x7FEF` | AY-3-8910-style sound registers R0–R15 (see `documentation/DOS.md`) |
| `0x7FF0`–`0x7FF7` | SD-card controller MMIO (see `vhdl-implementation/soc/README.md`) |
| `0x7FF8` | PSRAM bank register |
| `0x7FF9`–`0x7FFE` | Console/screen/keyboard MMIO (see `documentation/DOS.md`) |
| `0x7FFF` | UART: store = transmit byte, load = received byte |
| `0x8000`–`0xBFFF` | PSRAM bank window (16K words per bank; DOS RAM disk) |
| `0xC000`–`0xFFFF` | Expansion / framebuffer window (stretch) |

**Wrap aliasing on the Tang build:** the physical RAM is 16K
words, so addresses outside the MMIO block and the PSRAM window
wrap modulo 16K — `0x4000`–`0x7FCF` and `0xC000`–`0xFFFF` alias
onto `0x0000`–`0x3FFF`. The two "Expansion" rows above are
logical/stretch space, not physical memory on this board;
writing there corrupts the DOS/program area. The only real
expansion memory is the banked PSRAM through the
`0x8000`–`0xBFFF` window.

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
  framebuffer (640x480x8bpp is 300 KiB — trivial in 8 MB). The
  PSRAM window adapter exists in VHDL (`f00_psram.vhd`:
  behavioural architecture testbench-verified; `gowin_ip`
  adapter skeleton to Gowin's PSRAM Memory Interface HS IP,
  UNVERIFIED until the IP is generated and reconciled at
  bring-up).
* **SPI flash (32 Mbit)** holds the FPGA bitstream. (No fallback
  monitor image is implemented; the boot failure path is
  `NO DOS` + halt, below.)
* **TF/microSD** is the DOS disk: SD over SPI
  (`vhdl-implementation/soc/f00_sd_card.vhd`, CMD17/CMD24 block
  read/write, simulated against a behavioural card model).

## Boot sequence (implemented in simulator; Tang BSRAM init)

1. FPGA configures from embedded/SPI flash; BSRAM init contents
   (`f00_boot_init.vhd`, generated from `dos/boot_tang.f00`) put
   a stub at `0x0000` that jumps to the boot ROM at `0x2000`
   (buffers/vars/stack at `0x2800`). In the simulator the equivalent boot
   ROM (`dos/boot.f00`) sits at `0x6000`.
2. Boot ROM initialises the SD card over SPI (CMD0/CMD8/ACMD41).
   It expects a plain FAT16 volume at sector 0 — **no partition
   table**; write the `f00fs.py bootimage` raw to the card
   (`documentation/TANG-BRINGUP.md` stage 2).
3. Boot ROM parses the FAT16 BPB, finds `DOS.SYS` in the root
   directory, follows its cluster chain loading it into RAM at
   `0x0000`, and jumps to it.
4. If no card, bad BPB, or no `DOS.SYS`: prints `NO DOS` on the
   UART (USB-C BL702 bridge) and the HDMI console, then halts.
   There is no fallback monitor in flash; reset retries the card
   (boot ROM intact in BSRAM until a successful load overwrites
   it — after that, reset re-enters the DOS, and a cold boot
   needs a power cycle so BSRAM re-initialises).

## Peripherals

* **HDMI text console**: 80x25 character+attribute buffer, font
  ROM, TMDS output (`vhdl-implementation/tang/f00_video_text.vhd`,
  testbench-verified; Gowin serialiser primitives unverified).
* **PS/2 keyboard via GPIO**: receiver + scancode FIFO + UK
  translation (`f00_ps2_kbd.vhd`, testbench-verified; level
  shifting needed, see tang README).
* **PSRAM**: banked window + DOS RAM disk; simulator complete,
  VHDL adapter to Gowin PSRAM IP unverified (behavioural
  architecture testbench-verified).

## What is implemented vs documented

Implemented and simulated: unified-memory SoC, DOS + boot ROM
booting from FAT16 storage with screen/keyboard/RAM disk in the
system simulator and web IDE, Tang top-level VHDL package with
video/bitmap/keyboard/AY/HDMI-audio/PSRAM/boot testbenches
passing under GHDL. Not yet: Gowin synthesis/place-and-route
(scripted project creation in `tang/build_gowin.tcl`,
UNVERIFIED), PSRAM IP reconciliation, real-board bring-up.
See `documentation/DOS.md`, `documentation/TANG-BRINGUP.md` and
`vhdl-implementation/tang/README.md`.
