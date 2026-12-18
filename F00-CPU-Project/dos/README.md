# f00 DOS and boot ROM

`dos.f00` is a small DOS in f00 assembly for the proposed Tang
hardware, run first in the simulator; `boot.f00` is the boot ROM
that loads it (simulator placement), and `boot_tang.f00` is the
same boot ROM at the Tang hardware placement, also emitted as the
sparse BSRAM-init VHDL package
`vhdl-implementation/tang/f00_boot_init.vhd`.  All are generated
by `gen_dos.py` in this folder (helper macros for far jumps/calls,
stack push/pop and compares; strings packed two bytes per word;
UK PS/2 tables built in Python).  The generated `.f00` files are
checked in and readable; rerunning the generator reproduces them
(and the VHDL package) deterministically:

    python3 dos/gen_dos.py

It assembles the files with `tools/f00_golden.py`, checks the size
limits below and rewrites this README with the measured sizes.
The register contract is `documentation/DOS.md`; the DOS talks
only to those MMIO registers, never to simulator internals.

## Layout and measured sizes

| Piece | Where | Size |
|---|---|---|
| DOS code | `0x0000`–`0x196F` | 6500 words (limit 0x1970) |
| DOS data/strings/vars/buffers/stack | `0x1970`–`0x1FFF` | 1673 words (limit 0x690) |
| Program code / data | `0x2000` / `0x3000` | per .F00 header |
| Boot ROM (simulator, `boot.f00`) | `0x6000` | 1143 words |
| Boot buffers/vars/stack (simulator) | `0x2000`–`0x24FF` | program area, clear of the DOS image |
| Boot ROM (Tang, `boot_tang.f00`) | `0x2000`–`0x2476` | 1143 words, BSRAM init |
| Boot buffers/vars/stack (Tang) | `0x2800`–`0x2CFF` | clear of the DOS image and boot code |
| Boot stub (Tang) | `0x0000` | 3 words: `LOADIMM R29,0x2000; JUMPABS R29` |

DOS data holds the two 512-word sector buffers (`BUF` for data and
directory sectors, `BUF2` for FAT sectors, byte per word), the
command line and name buffers, the software stack and the trap
stack.  Buffers are reserved zero space in the assembly, not
emitted words.

`DOS.SYS` on the SD image is the DOS memory image: code words from
`0x0000` followed by data words at `0x1970`, little-endian, gaps
zero-filled (16 KiB for the full `0x0000`–`0x1FFF` span; a
trailing-zero-trimmed file also works because the DOS zeroes its
variable area at startup).  The boot ROM loads at most 16 KiB.

## Boot

The boot ROM initialises the SD card through MMIO, parses the
FAT16 BPB (512-byte sectors assumed and checked), computes the
root directory and data LBAs, scans the root for `DOS.SYS`,
follows its FAT16 cluster chain loading the file bytes packed
little-endian into RAM words from `0x0000`, and jumps there.
Any failure — no card, bad BPB, no `DOS.SYS`, oversized file,
broken chain — prints `NO DOS` to screen and UART and halts in a
self-jump.

On Tang hardware the boot ROM is BSRAM-initialised into the
unified RAM at bitstream configuration: a 3-word stub at `0x0000`
(`LOADIMM R29,0x2000; JUMPABS R29`) jumps to the boot ROM at
`0x2000` (`boot_tang.f00`, buffers/vars/stack at `0x2800`, clear
of both the DOS image below `0x2000` and the boot code), which
loads `DOS.SYS` from the TF card to `0x0000` and jumps there, as
above.  The sparse init words (stub plus boot code/data) are the
generated package `vhdl-implementation/tang/f00_boot_init.vhd`,
consumed by `f00_tang_ram` in `f00_tang_top.vhd` (generic
`BOOT_ENABLE`, default on); RAM outside the listed words
initialises to zero, and the image needs the full 16K-word RAM
(boot buffers/stack end below `0x2C5B`).  Once the DOS is running
the boot area is ordinary program-area RAM again — a loaded
program at `0x2000` overwrites the boot ROM, which is fine
because booting is done.  BSRAM init happens at configuration,
not at reset: after a successful boot a reset re-enters the DOS
at `0x0000` (the stub was overwritten by the DOS image), while
after a failed boot the stub and boot ROM are intact, so a reset
retries the TF card.  In the simulator the same boot
ROM runs at org `0x6000` with buffers at `0x2000` (`boot.f00`).

## DOS behaviour

On entry the DOS clears the screen, prints a banner, mounts `A:`
(the SD FAT16 volume; failure prints `DISK ERROR` but the prompt
still appears), checks `R:` (the 4 MB PSRAM RAM disk) and
auto-formats it if the BPB signature is absent or unparseable,
then prompts `A> `.

Output goes to the screen console (`0x7FF9`) mirrored to the UART
(`0x7FFF`); LF is sent as CR+LF on both.  Input is raw PS/2 set-2
scancodes from `KB_DATA`, translated in the DOS with a UK layout
(shift and caps-lock state, `F0` break codes, `E0` extended codes
ignored except keypad enter; shift-2 is `"`, shift-' is `@`, the
`0x5D` key is `#/~`, the extra UK key is `\/|`, and shift-3 maps
to `#` because ASCII has no pound sign).  UART RX is polled as a
fallback whenever no scancode is queued.  The line editor echoes,
supports backspace, and turns tab into space.  `CONSOLE` read is
deliberately not used, so the keyboard has exactly one input path.

## Commands

Case-insensitive, 8.3 names, root directory only:

| Command | Meaning |
|---|---|
| `HELP` | list commands |
| `DIR [A:\|R:]` | list root directory, name and size in KB rounded up (partial KB = 1K) |
| `RUN name` or bare `name` | run a program; `.F00` default extension, `R:` prefix for the RAM disk |
| `TYPE name` | stream a file to the console |
| `DEL name` | delete a file, freeing its cluster chain in both FATs |
| `COPY name` | copy `A:` file to `R:` (`.F00` default; a drive prefix reverses the direction); refuses to overwrite |
| `FORMAT R:` | reformat the RAM disk (A: is never formatted) |
| `CLS` | clear screen (and send ANSI clear to the UART) |
| `VER` | print version |
| `QUIT` | print `BYE` and halt |

Errors print `NO FILE`, `DISK ERROR`, `BAD PROGRAM`, `BAD NAME`,
`EXISTS` or `NO SPACE` and return to the prompt; a missing file
never hangs the DOS.  Successful `DEL`/`COPY`/`FORMAT` are silent
apart from the returning prompt.

`R:` format parameters: 8192 sectors, 1 sector/cluster, 1 reserved
sector, 2 FATs of 32 sectors, 512 root entries (32 sectors), data
starting at sector 97.  The PSRAM window is banked by `0x7FF8`:
sector `s` is bank `s>>6`, word offset `(s&63)*256` in
`0x8000`–`0xBFFF`, bytes packed little-endian pairs.

## Program contract (.F00 files)

16-byte header: magic `F00P`, entry address (u16), code words
(u16), data address (u16), data words (u16), 4 reserved bytes;
then code words and data words, little-endian.  `RUN` verifies the
magic, requires entry and data at or above `0x2000` with ends at or
below `0x7FF0` (so a program cannot overwrite the DOS or MMIO by
loading), loads code to the entry address and data to the data
address, sets `R0 = 0x7FF9` (console), `R28` to the DOS stack,
`SR1` to the trap stack and `SR2` to the DOS trap handler, and
jumps to the entry address.  The conventional layout is code
`0x2000`, data `0x3000`.

A program exits with `SYSCALL` and `R1 = 0`: the trap handler sees
the softint bit (SR0 bit3), prints a newline and re-prompts.  Any
other trap (illegal instruction) prints `TRAP ERROR` and
re-prompts.  The handler resets `R0`, the UART pointer, the stack
and the trap vector, so a program may clobber registers freely.

### DOS API (SYSCALL services for programs)

`SYSCALL` with `R1` in `0xF001`–`0xF00F` is a DOS service call,
not an exit: the handler performs the service and returns to the
instruction after the `SYSCALL`, with the result in `R1`.  All
other registers except `R0` (console, restored) may be clobbered;
`SR1`/`SR2` are reset for the next call.  Names and buffers are
packed bytes (two per word, little-endian, zero-terminated names,
`[A:|R:]NAME.EXT` 8.3, root directory only):

| R1 | Service | Arguments | Result in R1 |
|---|---|---|---|
| `0xF001` | getkey (blocking) | — | key: ASCII/control, or 256+special (256 up, 257 down, 258 right, 259 left, 260 home, 261 end, 262 PgUp, 263 PgDn, 264 Delete) |
| `0xF002` | getkey (non-blocking) | — | key as above, or 0 if none queued |
| `0xF003` | read file | R2=name, R3=dest, R4=max bytes | bytes read (truncated at max), or `0xFFFF` on error |
| `0xF004` | write file (create/truncate) | R2=name, R3=src, R4=length | 0 ok, `0xFFFF` on error |
| `0xF005` | delete file | R2=name | 0 ok, `0xFFFF` on error |
| `0xF006` | get command-line args | R2=dest, R3=max bytes | length copied (zero-terminated, text after the program name) |
| `0xF007` | exit | — | (does not return) |

Keyboard translation (DOS `GETKEY`, used by the line editor and
the API): UK layout, shift/caps, Ctrl+letter gives control codes
1–26, arrows/Home/End/PgUp/PgDn/Delete give 256–264 above, UART
RX is the fallback when no scancode is queued.

## Filesystem

FAT16 only, root directory only, 8.3 names (no long filenames;
volume-label, directory and LFN entries are skipped).  Both drives'
BPB parameters are kept in memory; switching drive reloads the
current-parameter block.  Sector I/O is 32-bit LBA throughout:
`A:` through the SD MMIO block (LBA registers, control command,
poll busy/error, `DATA_PTR` reset, 512 `DATA_BYTE` transfers),
`R:` through the banked PSRAM window.  File reading is a
byte-stream over the cluster chain with FAT sectors cached in
`BUF2`; `COPY` moves sector-at-a-time, allocating destination
clusters, linking the FAT and creating the directory entry, and
frees the partial chain if it fails.  `DEL` marks the entry
`0xE5` and frees the chain.  Both FAT copies are updated on every
FAT write.  Directory timestamps are written as zero.

## Contract assumptions

* SD status: bit0 ready, bit1 busy, bit2 error.  The DOS polls for
  busy to clear (with a 65535-iteration timeout) and then checks
  the error bit; it does not require the ready bit.
* `DATA_PTR` is reset to 0 before every 512-byte `DATA_BYTE`
  transfer, for both reads and writes; writes fill the sector
  buffer first, then issue the WRITE command.
* UART status bit0 means RX valid; keyboard status bit0 means a
  scancode is queued.  Writing 0 to `KB_DATA` clears the queue.
* Bytes/sector is 512 and sectors/cluster is a power of two on
  both volumes (checked/assumed at mount).
* Programs run in supervisor mode: there is no MMU confinement, so
  a program can overwrite the DOS if it tries.  The loader checks
  only the load ranges.
* RAM-disk contents vanish at power-off, as RAM disks do.
