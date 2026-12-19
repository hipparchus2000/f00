# f00 programs

Assembly test programs and a small monitor/DOS for the f00 CPU,
written against the canonical semantics in
`documentation/F00-CPU-Programmers-Reference.md` (destination is the
second operand; UART at data address `0x7FFF`; code and data are
separate 64K-word memories except where the monitor says otherwise).

Everything here is verified on the golden model:
`python3 tools/build_programs.py` assembles each program, writes
`programs/images/<name>.hex` (code image, one 4-hex-digit word per
line, gaps filled with `0000`) and `<name>.data.hex` (data image,
load at `0x1000`), then runs every test in `programs/manifest.json`
and compares the UART output byte-for-byte. A test must also halt
(reach a `JUMPRIMM` self-loop), so a program stuck polling for
input fails rather than passing on a matching prefix.

## Catalogue

| program | what it does | input |
|---|---|---|
| `hangman.f00` | Hangman, word APPLE. Prints the pattern with underscores and the wrong count, reads one letter per turn (whitespace skipped, lower case accepted, echoed), reveals every match. Six wrong guesses lose; repeating a correct letter is free, repeating a wrong one counts again. | letters, e.g. `XAPLE` |
| `guess.f00` | Guess the number, secret 42. Prints `HIGH` / `LOW` / `CORRECT`, loops until correct. | two-digit decimal + newline, e.g. `50` Enter (leading zero below 10) |
| `wumpus.f00` | Wumpus-lite: rooms 1-5 in a line, player starts in room 1, wumpus in room 4, pit in room 5, 3 arrows. `L`/`R` move, `S` shoots into an adjacent room then asks direction `L`/`R`. Smell warning in room 3. Entering the wumpus room or pit loses, shooting the wumpus wins, out of arrows loses. Deterministic layout, no randomness. | `L` `R` `S` letters, e.g. `RRSR` wins |
| `quiz.f00` | Arithmetic quiz: 7+5, 9-4, 6*7. Prints `CORRECT`/`WRONG` each time, then `SCORE n/3`. | two-digit decimal + newline, e.g. `12`, `05`, `42` |
| `banner.f00` | Prints a big F00 banner and halts. The simplest smoke test. | none |
| `monitor.f00` | Monitor/DOS, see below. | command lines, see below |

## DOS applications (generated)

The DOS application library is written in a Python subset in
`programs/src/*.py` and compiled by `programs/gen_apps.py` to
stack bytecode plus a shared native VM runtime, emitted as the
checked-in `programs/<name>.f00` assembly sources.  Regenerate
with `python3 programs/gen_apps.py`.  They run under DOS (file
and keyboard services via the DOS SYSCALL API, see
`dos/README.md`) and are tested end-to-end in
`tools/test_apps.py`.  On the DOS disk they live in `APPS`/`GAMES`
(found by bare name through `PATH`); `command.f00`, `cmdio.f00`,
`cmdutil.f00` and `cmdbat.f00` in the root are the DOS shell
overlays (sources `src/command.py`, `src/cmdio.py`,
`src/cmdutil.py`, `src/cmdbat.py`, shared `src/shell_common.py`,
using the `doscall()` builtin for EXEC/SERVICE).  The compiler
keeps only functions reachable from `main`, so overlays can share
one common source; `# include file.py` splices shared source in.

| program | what it does |
|---|---|
| `edit.f00` | Nano-like editor: Ctrl-O save, Ctrl-X exit, Ctrl-W search, Ctrl-K cut line, 4K text |
| `vi.f00` | Vi-like modal editor: hjkl, i/a/A/I/o/O, x, dd, yy, p/P, /search, :w :q :wq |
| `calc.f00` | SuperCalc-style spreadsheet: 6x16, formulas, SUM/AVG/MIN/MAX, save/load |
| `wordpro.f00` | WordPro-lite: word wrap, margins, bold/underline, print to file |
| `basic.f00` | BASIC interpreter: line numbers, FOR/NEXT, GOSUB, LOAD/SAVE |
| `forth.f00` | Forth: stack words, definitions, DO/LOOP, VARIABLE |
| `eliza.f00` | ELIZA: DOCTOR-style conversation, keyword pattern-matching with pronoun reflection; QUIT to leave |
| `advent.f00` | Colossal Cave style adventure: lamp, key, gold, dragon |
| `trek.f00` | Star Trek: Klingons, phasers, torpedoes, starbases |
| `robots.f00` | bsdgames robots: scrap heaps, teleport, levels |
| `snake.f00` | Snake, arrows/WASD, AY blips |
| `blocks.f00` | Falling blocks, line clears, AY blips |
| `music.f00` | AY-3-8910-style 3-channel music demo (Ode to Joy, envelope + noise) |
| `snake.f00` | Snake, arrows/WASD |
| `blocks.f00` | Falling blocks, line clears |
| `galaxian.f00` | Colour formation shooter: swooping attackers, lives/score/waves, arrows + SPACE |
| `pacman.f00` | Colour maze chase (original maze): dots, four ghosts, corner pellets, arrows/WASD |
| `gridfire.f00` | Llamasoft-inspired colour grid shooter (original): lane enemies, cycling grid, arrows + SPACE |
| `kip.f00` | Commander Kip: bitmap side-scrolling platformer (original), 2 tile levels, stomping, springs, stars, exit doors, AY effects |
| `june.f00` | June of the Jungle: bitmap jungle platformer (original), 2 levels, vine climbing, knife throwing, gems, temple doors, AY effects |
| `hex.f00` | Hex editor/dump |
| `grep.f00` / `sort.f00` / `wc.f00` | Text utilities |
| `term.f00` | UART terminal with XMODEM send/receive |
| `cal.f00` | Calendar for a given year/month (no RTC) |
| `rpn.f00` | RPN calculator |
| `disasm.f00` | .F00 disassembler |

Primary test transcripts (exact expected outputs for all tests,
including hangman-lose and wumpus-eaten, are in `manifest.json`):

- hangman, input `XAPLE`: `MISS` for X, then `HIT` for A, P, L, E
  with the pattern filling in `A P P L _`, ending `YOU WIN`.
- guess, input `50` `30` `42`: `HIGH`, `LOW`, `CORRECT`.
- wumpus, input `RRSR`: rooms 2, 3 (smell warning), shoot right,
  `YOU SHOT THE WUMPUS - YOU WIN`.
- quiz, input `12` `05` `41`: `CORRECT`, `CORRECT`, `WRONG`,
  `SCORE 2/3`.

## Sizes

Image spans (code span includes the monitor's 11-word gap before
its fixed re-entry slot), against the full memory budget of
65536 code words + 65536 data words = 131072 words (256 KiB):

| program | code words | data words | total words | total bytes | % of budget |
|---|---:|---:|---:|---:|---:|
| hangman | 243 | 90 | 333 | 666 | 0.254% |
| guess | 142 | 51 | 193 | 386 | 0.147% |
| wumpus | 268 | 218 | 486 | 972 | 0.371% |
| quiz | 227 | 58 | 285 | 570 | 0.217% |
| banner | 49 | 103 | 152 | 304 | 0.116% |
| monitor | 335 | 185 | 520 | 1040 | 0.397% |

Data images are mostly message strings: one byte per 16-bit word,
zero-terminated, at data address `0x1000`.

## Running

Golden model, no input needed:

```
python3 tools/f00_golden.py programs/banner.f00
```

Golden model with UART input (from the repo root):

```python
import sys; sys.path.insert(0, "tools")
from f00_golden import assemble, F00
imem, dmem, symbols = assemble(open("programs/hangman.f00").read())
cpu = F00(imem, dmem)
cpu.uart_in = list(b"XAPLE")
cpu.run()
print(bytes(cpu.uart_out).decode())
```

Or just `python3 tools/build_programs.py`, which runs all the
manifest tests and prints sizes and step counts.

In a simulator / on hardware: load `<name>.hex` into code memory
at address 0 and `<name>.data.hex` into data memory at `0x1000`,
start at PC 0, and connect a terminal to the UART at data address
`0x7FFF` (write a byte there to output it; read it for an input
byte, 0 means none yet, so programs poll). Programs halt by
jumping to themselves.

## Monitor

Boot prints `F00 MONITOR` and the prompt `F00> `. Each input line
is echoed; the command is the first non-space letter of the line
(lower case accepted), the rest of the line is ignored. An empty
line just re-prompts.

| command | action |
|---|---|
| `H` | help |
| `D` | dir: lists the built-in program names (names only — they are not in ROM to run) |
| `L` | load hex words from the UART into memory at `0x2000` |
| `R` | run the loaded program (jump to `0x2000`); `NO PROGRAM` if nothing loaded |
| `Q` | quit (halt) |
| anything else | prints `?` |

### Load format

After `L`, send whitespace-separated hex words (upper or lower
case), terminated by `.`. Input is echoed; the monitor prints
`LOADED` and re-prompts. Words wrap modulo `0x10000`;
non-hex, non-space characters other than the terminating `.` are
ignored. Pressing Enter after the `.` gives one empty line and a
fresh prompt, which is harmless.

Example — an 8-word program that prints `K` and returns:

```
F00> L
SEND HEX WORDS, . ENDS
4000 7FFF 4020 004B 0420 43A0 0010 17A0 .
LOADED
F00> R
K
F00> Q
BYE
```

That is `LOADIMM R0,0x7FFF / LOADIMM R1,'K' / STORE R1,R0 /
LOADIMM R29,16 / JUMPABS R29`.

### Loaded-program contract

- Entry at **`0x2000`**, with `R0 = 0x7FFF` (UART); other registers
  unspecified.
- Return to the monitor by jumping to the **re-entry address
  `0x0010`** (16 decimal): `LOADIMM R29,16` / `JUMPABS R29`.
  Re-entry restores `R0`, prints a newline and the prompt. The
  re-entry slot is fixed by a `CODEORG 16` in `monitor.f00` and
  checked against the symbol table by `build_programs.py`.
- `L`/`R` assume a **unified code/data backing memory** (the SoC
  provides it): words `STORE`d by `L` must be fetchable as code by
  `R`. The golden-model monitor test runs exactly that way (one
  shared list for `imem` and `dmem`, containing the monitor code
  and data images). On a strict Harvard build with separate
  memories, `L` still stores and `R` still jumps, but the loaded
  words will not be what is fetched — that needs SoC support.
- Do not write below `0x2000` except the UART at `0x7FFF`: monitor
  code occupies `0x0000`–`0x0FFF`, its strings and variables
  `0x1000`+. Loaded code lives at `0x2000`; use `0x3000`+ for its
  data. The loaded-flag/count are kept in monitor data memory, so
  `R` still works after a loaded program that only clobbered
  registers.

## Conventions used in these sources

- `R0 = 0x7FFF` UART, always. `R26`/`R27` scratch, `R29` call/goto
  target, `R30` return address, `R28`/`R25` saved return addresses
  for the one level of nesting (`GETCMD`/`READ2` calling `GETC`).
  Program state lives in `R10`–`R24`. There is no stack and no
  `CALL`: a call is `LOADIMM R30,return / LOADIMM R29,sub /
  JUMPABS R29`, return is `JUMPABS R30`.
- `PRINT` (R1 = address of zero-terminated byte string in data
  memory) and `GETC` (poll UART, byte in R1) are leaf subroutines,
  copied into each program that needs them — there is no linker.
- Strings are `WORD` byte values in data memory from `0x1000`.
  The assembler gives a label before `WORD` the current *code* PC,
  so each data item is preceded by `CODEORG <its data address>` to
  make the label usable with `LOADIMM`; `WORD` itself writes to
  data memory via the `DATAORG` pointer. Each source header
  repeats this where it matters.

## Honest limits

- Input is polled and unbuffered in the programs themselves; they
  assume a terminal (or the golden model's byte list) on the UART.
  Numeric input must be exactly two digits plus newline — a
  one-digit answer waits for the second digit, and non-digit
  characters are not validated.
- No randomness anywhere: hangman's word, the guessing secret,
  the quiz questions and the wumpus layout are fixed in the
  sources, which is what makes the exact-output tests possible.
- The monitor is a monitor, not an OS: no filesystem (`D` lists
  names only), no editing, no disassembly, no protection — a
  loaded program can overwrite the monitor if it writes below
  `0x2000`, and `R` with a half-loaded program jumps into whatever
  is there. Loading more than `0x2000` words wraps the load pointer
  into the UART address and beyond; don't.
- Verified on the golden model only. Nothing here has been run on
  the VHDL CPU or hardware yet; the monitor's unified-memory
  assumption in particular needs the SoC to back it.

## Colour games and graphics modes

GALAXIAN, PACMAN and GRIDFIRE use character-cell colour on the
existing 80x25 VGA-attribute screen (`attr()` in the app VM,
simulator `SCR_ATTR`, web IDE attribute rendering, Tang HDMI
text char+attr cells) -- no VHDL change and no new MMIO.

KIP and JUNE use the bitmap graphics mode: 224x160 pixels,
4 bits per pixel, palette of 16 RGB444 colours, MMIO at
`0x7FD0`-`0x7FD7` (CTRL enable/clear/scroll-reset, ADDR
framebuffer word address with auto-increment, DATA 4
pixels/word with nibble 0 leftmost and read-back for
read-modify-write, PAL_IDX/PAL_DATA, SCROLL_X/SCROLL_Y with
hardware wrap, FRAME counter).  The app VM exposes it as
builtins in `gen_apps.py`:

| builtin | meaning |
|---|---|
| `gfx_mode(on)` | enable bitmap (and reset scroll) or return to text |
| `gfx_clear(col)` | fill the framebuffer (colour 0 pulses the CTRL clear bit) |
| `gfx_pixel(x, y, col)` | plot one pixel, clipped |
| `gfx_rect(x, y, w, h, col)` | filled rectangle, clipped, word-wide fills |
| `gfx_blit(x, y, w, h, src, trans)` | packed-nibble sprite (2px/byte, low nibble = left pixel, row stride `(w+1)//2`); `trans` is a colour index to skip, 16 = opaque; clipped, negative x/y allowed |
| `gfx_mask(x, y, w, h, src, col)` | 1bpp mask (MSB first, row stride `(w+7)//8`) in one colour; clipped |
| `gfx_scroll(x, y)` | hardware scroll registers (wrap) |
| `gfx_palette(i, rgb444)` | set palette entry |
| `gfx_frame()` | frame counter |
| `gfx_vsync()` | wait for the frame counter to change, with a poll timeout so a non-advancing counter cannot hang the app |

The gfx opcodes are appended after the original opcode set
(numbers unchanged) and the native handlers are only emitted
into apps that call `gfx_*`.  A graphics app's VM runtime is
4034 code words of the 4096-word DOS code segment; app data
(code segment aside) must still fit the 4096-word data
segment, which is the binding limit for the two games
(KIP 4025 words, JUNE 4080 words, including bytecode, packed
sprites/maps and stacks).  The compiler strength-reduces
`x * 2**k` to a shift and `x % 2**k` to a mask, and compiles
conditions (`and`/`or`/`not`/`== 0`/`!= 0`) as jumps instead
of materialising 0/1 through the software compare -- both
save data-segment space and per-frame steps in every app.

Both games are original platformers with two tile levels
each, a title screen, HUD (score/level/lives), AY sound
effects, game-over/win screens and Q quitting back to text
mode (`gfx_mode(0)`, clear, message).  The camera follows the
player pixel-smoothly: visible tiles are fully redrawn when
the camera tile changes (or score/lives change), the hardware
scroll register carries the sub-tile offset (0..15), and
between tile steps only sprites are erased by redrawing the
tiles under them and redrawn through the native blit/mask
loops, plus the HUD repainted at the scroll offset (mask
glyphs, not rect-per-pixel text) so it stays stationary.  The
scroll wrap strip at the right edge (up to 15px) shows the
leftmost tile column, mostly sky/ground.  This replaced a
tile-step camera whose 16px snap every ~5 frames was the
visible jerk; a full redraw every frame is still not
affordable (one game frame measures ~97k VM steps idle /
~110k moving for KIP, ~113k / ~128k for JUNE, against a
50k-step 60Hz frame budget at the assumed 3MHz -- down from
~112k/~161k and ~131k/~183k before the smoothness work, but
the VM dispatch/fetch cost dominates, so the web IDE paces
completed frames rather than rendering partial ones).
Background is sky plus tile decorations, so tile
redraw exactly restores what a sprite covered.  Level maps and sprite patterns are kept as readable
comments in `programs/src/kip.py` / `june.py` next to the
packed data actually stored (4 bits/tile, packed nibbles /
1bpp masks), because unpacked strings would not fit the data
segment.  Controls: KIP arrows/WASD move, SPACE/W/UP jump,
S/DOWN stop; JUNE arrows/WASD move and climb vines,
W/UP jumps off a vine or from the ground, SPACE throws the
knife.  Q or ESC quits either game.
