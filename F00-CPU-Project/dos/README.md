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
| Resident DOS code | `0x0000`–`0x1D3F` | 7219 words (limit 0x1D40) |
| Resident DOS data/strings/vars/buffers/stack | `0x1D40`–`0x1FFF` | 697 words (limit 0x2C0) |
| Program code / data | `0x2000` / `0x3000` | per .F00 header |
| Boot ROM (simulator, `boot.f00`) | `0x6000` | 1095 words |
| Boot buffers/vars/stack (simulator) | `0x2000`–`0x24FF` | program area, clear of the DOS image |
| Boot ROM (Tang, `boot_tang.f00`) | `0x2000`–`0x2446` | 1095 words, BSRAM init |
| Boot buffers/vars/stack (Tang) | `0x2800`–`0x2CFF` | clear of the DOS image and boot code |
| Boot stub (Tang) | `0x0000` | 3 words: `LOADIMM R29,0x2000; JUMPABS R29` |

Resident DOS data holds one packed 256-word sector buffer (`BUF`,
shared with the FAT-sector cache), path/name buffers, the software
stack and the trap stack.  Buffers are reserved zero space in the
assembly, not emitted words.  The resident core is deliberately
only the kernel: mount/FAT/sector I/O, path parsing, directory
scan, program loading and the SYSCALL/service API.  The shell is
`COMMAND.F00` (with `CMDIO.F00`, `CMDUTIL.F00` and `CMDBAT.F00`
overlays), loaded from the root of `A:` (else `R:`) at boot and
reloaded after every program exit, COMMAND.COM-style.  That split
is what makes subdirectories/batch/history fit: a resident-only
shell measured 7,873 code words before it was even complete,
against the 7,488-word resident limit, and expanding into program
space would break large apps.

`DOS.SYS` on the SD image is the DOS memory image: code words from
`0x0000` followed by data words at `0x1D40`, little-endian, gaps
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

On entry the resident DOS clears the screen, prints a banner,
mounts `A:` (the SD FAT16 volume) and `R:` (the 4 MB PSRAM RAM
disk), initialises shell state in PSRAM bank 255 (cwd per drive,
`PATH=\APPS;\GAMES`, history, batch state, software date/time),
then loads `COMMAND.F00`.  On first load the shell formats `R:` if
it does not mount, runs `A:\AUTOEXEC.BAT` if present, and prompts
with drive and cwd, e.g. `A:\> ` or `A:\GAMES> `.  If no
`COMMAND.F00` can be loaded the resident prints `NO COMMAND.F00`
and halts.

Output goes to the screen console (`0x7FF9`) mirrored to the UART
(`0x7FFF`); LF is sent as CR+LF on both.  Input is raw PS/2 set-2
scancodes from `KB_DATA`, translated in the DOS with a UK layout
(shift and caps-lock state, `F0` break codes, `E0` extended codes
ignored except keypad enter; shift-2 is `"`, shift-' is `@`, the
`0x5D` key is `#/~`, the extra UK key is `\/|`, and shift-3 maps
to `#` because ASCII has no pound sign).  UART RX is polled as a
fallback whenever no scancode is queued.  The shell line editor
echoes, supports backspace, tab completion (command names at the
start of the line, file names in the current directory after that)
and up/down-arrow history (four lines, kept in bank-255 scratch so
it survives programs).  `CONSOLE` read is deliberately not used,
so the keyboard has exactly one input path.

## Commands

Case-insensitive, 8.3 names, subdirectories with `\` or `/`
separators, `.`/`..`, drive prefixes `A:`/`R:`.  Programs are in
`APPS` and `GAMES` on the shipped disk; the default
`PATH=\APPS;\GAMES` finds them by bare name.

| Command | Meaning |
|---|---|
| `HELP` | list commands |
| `DIR [path]` | paged listing; directories as `[APPS]`, exact byte sizes, file-count/byte footer and free space. `*`/`?` wildcards |
| `CD path` / `CHDIR` | change directory; bare `CD` shows prompt path; `A:`/`R:` alone switch drive |
| `MD path` / `MKDIR`, `RD path` / `RMDIR` | make/remove an empty directory |
| `RUN name` or bare `name` | run `.F00` (default extension) or `.BAT`; searches cwd then `PATH` |
| `TYPE name` | paged file display (ESC stops) |
| `DEL name` / `ERASE` | delete file(s), wildcards allowed |
| `COPY src [dst]` | copy file(s), wildcards allowed; no destination means other drive root; destination may be a directory; refuses overwrite |
| `FORMAT R:` | reformat the RAM disk (A: is never formatted) |
| `PATH [dirs]` | show/set search path (`;`-separated) |
| `FREE [drive]`, `MEM` | free bytes; memory summary |
| `DATE [DD/MM/YYYY]`, `TIME [HH:MM:SS]` | software clock state (no RTC hardware, so it does not tick) |
| `ECHO [ON/OFF/text]`, `REM`, `PAUSE` | batch/output helpers |
| `CLS`, `VER`, `QUIT` | clear screen (ANSI clear to UART too), version, print `BYE` and halt |

Batch files (`.BAT`, including `A:\AUTOEXEC.BAT` at boot) support
`%1`–`%4`, `%%`, leading `@`, `ECHO ON/OFF`, `:label` + `GOTO`,
`CALL` nesting (four levels), `SHIFT`, `REM` and `PAUSE`.  `%0`
and `IF`/`FOR` are not implemented — deliberately not too fancy.

Errors print `NO FILE`, `DISK ERROR`, `BAD NAME`, `EXISTS`,
`NO SPACE` or `NOT EMPTY` and return to the prompt; a missing file
never hangs the DOS.

`R:` format parameters: 8192 sectors, 1 sector/cluster, 1 reserved
sector, 2 FATs of 32 sectors, 512 root entries (32 sectors), data
starting at sector 97.  The PSRAM window is banked by `0x7FF8`:
sector `s` is bank `s>>6`, word offset `(s&63)*256` in
`0x8000`–`0xBFFF`, bytes packed little-endian pairs.  Shell state
uses bank 255, clear of the RAM disk banks 0–63.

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

A program exits with `SYSCALL` and `R1 = 0` (or `R1 = 0xF007`):
the trap handler sees the softint bit (SR0 bit3), prints a newline
and reloads `COMMAND.F00`.  Any other trap (illegal instruction)
prints `TRAP ERROR` and reloads the shell.  The handler resets
`R0`, the UART pointer, the stack and the trap vector, so a
program may clobber registers freely.

### DOS API (SYSCALL services for programs)

`SYSCALL` with `R1` in `0xF001`–`0xF00F` is a DOS service call,
not an exit: the handler performs the service and returns to the
instruction after the `SYSCALL`, with the result in `R1`.  All
other registers except `R0` (console, restored) may be clobbered;
`SR1`/`SR2` are reset for the next call.  Names and buffers are
packed bytes (two per word, little-endian, zero-terminated names,
paths with optional drive/directories, 8.3 components):

| R1 | Service | Arguments | Result in R1 |
|---|---|---|---|
| `0xF001` | getkey (blocking) | — | key: ASCII/control, or 256+special (256 up, 257 down, 258 right, 259 left, 260 home, 261 end, 262 PgUp, 263 PgDn, 264 Delete) |
| `0xF002` | getkey (non-blocking) | — | key as above, or 0 if none queued |
| `0xF003` | read file | R2=name, R3=dest, R4=max bytes | bytes read (truncated at max), or `0xFFFF` on error |
| `0xF004` | write file (create/truncate) | R2=name, R3=src, R4=length | 0 ok, `0xFFFF` on error |
| `0xF005` | delete file | R2=name | 0 ok, `0xFFFF` on error |
| `0xF006` | get command-line args | R2=dest, R3=max bytes | length copied (zero-terminated, text after the program name) |
| `0xF007` | exit | — | (does not return; shell reloads) |
| `0xF008` | exec | R2=path, R3=args (packed) | jumps to program; returns `0xFFFF` only on failure |
| `0xF009` | service | R2=parameter block (op, ptr1, ptr2, arg1, arg2, arg3, …) | op result, or `0xFFFF`/`0xFFFE`/`0xFFFD` |

Service ops (`0xF009`, used by the shell overlays): 1 list
(path/pattern, dest, max → count of 18-byte entries: name11, attr,
size lo/hi, cluster lo/hi), 2 stat, 3 alloc cluster, 4 delete
entry (any type), 5 cd, 6 getcwd, 7 create entry, 8 delete file,
9 read-at-offset, 10 geometry, 11 write sector, 12 set drive,
13 mount, 14 read sector, 15 set FAT entry, 16 free clusters, 17 halt.  App-VM programs call
these through the `doscall(fn, r2, r3, r4)` builtin in
`programs/gen_apps.py`.

Keyboard translation (DOS `GETKEY`, used by the line editor and
the API): UK layout, shift/caps, Ctrl+letter gives control codes
1–26, arrows/Home/End/PgUp/PgDn/Delete give 256–264 above, UART
RX is the fallback when no scancode is queued.

## Filesystem

FAT16 with subdirectories, 8.3 names (no long filenames;
volume-label and LFN entries are skipped).  Both drives'
BPB parameters are kept in memory; switching drive reloads the
current-parameter block.  Sector I/O is 32-bit LBA throughout:
`A:` through the SD MMIO block (LBA registers, control command,
poll busy/error, `DATA_PTR` reset, 512 `DATA_BYTE` transfers),
`R:` through the banked PSRAM window.  File reading is a
byte-stream over the cluster chain with FAT sectors cached in
`BUF` (invalidated when a non-FAT sector is read into `BUF`).
Directory scan reloads its sector per entry, so callers may use
`BUF` between entries.  The shell implements `COPY`/`MD`/`RD`/
`FORMAT`/`FREE` from the service primitives; `DEL` marks the entry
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
