# f00 Tang Nano 9K bring-up checklist

Same-day bring-up path for the f00 Tang Nano 9K bitstream source
(`vhdl-implementation/tang/`). Status, honestly: everything
portable is GHDL-simulated and passing; **nothing has been through
Gowin synthesis, place-and-route, or real hardware yet**. The
vendor-specific parts (rPLL wrappers, OSER10/ELVDS serialisers,
PSRAM IP adapter) are written from Gowin documentation and marked
UNVERIFIED in the source. Work through this in order; each stage
proves one layer before the next depends on it. Detail behind
every claim here is in `vhdl-implementation/tang/README.md`
(architecture, pin sources, resource estimates, what is not
verified) and `documentation/MEMORY-MAP.md` (memory map, boot
sequence).

## 0. Before the board arrives (source only)

- [ ] `vhdl-implementation/tang/run-tests.sh` passes (GHDL,
      `--std=08`). Note `f00_boot_tb` is very slow under GHDL
      mcode (the DOS boot-to-prompt alone is ~55M cycles;
      measured 19 Dec 2026, tens of minutes under load, much
      faster with the GHDL LLVM backend); the rest are quicker.
- [ ] Gowin IDE installed, licence sorted, and the project builds
      as far as it can without the board (stage 1). Synthesis and
      P&R do not need the board — do them early, they are where
      the UNVERIFIED declarations will bite.
- [ ] TF/microSD card prepared (stage 2). Any card works; the
      filesystem uses at most the first 2 GB (FAT16 cap).
- [ ] HDMI cable + a monitor/TV that accepts 720×480@59.94
      (CEA-861). A DVI-only monitor that rejects CEA modes will
      stay blank even when everything else works — that is a
      known limitation, not a fault to chase on day one.
- [ ] PS/2 keyboard + level shifting if you want keyboard input:
      PS/2 is 5 V open-collector, the FPGA pins are 3.3 V. Use a
      level shifter, or pull-ups to 3.3 V only (most keyboards
      tolerate it). **Never pull up to 5 V into the FPGA.**
      Keyboard +5 V power must come from somewhere other than an
      FPGA pin. UART input works without any of this, so the
      keyboard is not on the critical path.
- [ ] Serial terminal ready for the BL702 USB-C port:
      115200 8N1, no flow control.

## 1. Build the bitstream (Gowin IDE)

Either follow "Building with Gowin IDE" in
`vhdl-implementation/tang/README.md` by hand, or use the scripted
project creation in `vhdl-implementation/tang/build_gowin.tcl`
(from the clone root:
`cd F00-CPU-Project/vhdl-implementation/tang && gw_sh build_gowin.tcl`;
it creates the project, adds the sources and constraints, sets the top
entity and runs synthesis + P&R). The script is UNVERIFIED
against a real Gowin install — if a command differs in your IDE
version, the manual steps in the README are the fallback, and
the fix belongs in the script.

Check the marking on your board's chip before building: the
constraints target **GW1NR-LV9QN88PC6/I5** (GW1NR-9C); some
boards are C7/I6 speed grades. Change the part in the project,
not the pins.

Two steps are expected to need edits, by design:

1. **PSRAM IP.** Tools → IP Core Generator → PSRAM Memory
   Interface HS: two channels (32 Mbit each), memory clock
   81 MHz. Add the generated files, then reconcile the component
   declaration and burst/mask handling in `f00_psram.vhd`
   (`gowin_ip` architecture) with the generated entity and the
   IP user guide (IPUG943). Entity name, port widths, address
   units and data-mask semantics all depend on the IP
   configuration. Do not build the `behavioural` architecture
   for the board: its PSRAM ports would be unconnected top-level
   pins looking for GPIO assignment.
2. **PLLs.** Either reconcile the `rPLL` component declaration in
   `f00_tang_clocks` (`f00_tang_top.vhd`) with the IDE primitive
   library, or generate two rPLL IP cores (27→135 MHz for the
   TMDS serialisers, 27→81 MHz for the PSRAM) and replace the
   wrapper bodies with the generated instantiations. Check the
   FBDIV/ODIV encodings in particular.

Then check the reports before programming anything:

- [ ] Synthesis warnings: no inferred latches, no unbound
      components, and every RAM inferred as BSRAM — unified RAM
      16K×16, SD buffer 512×8, cell RAM 500×64, video queue
      256×32, font ROM, keyboard FIFO 32×8, bitmap framebuffer
      8960×16. If cell RAM or the video queue became registers,
      stop and fix that first.
- [ ] Pin report: every `.cst` pin assigned as intended; PSRAM
      ports **not** assigned to GPIO (that means the wrong PSRAM
      architecture was built); HDMI pairs P/N correct (clock
      69/68, blue 71/70, green 73/72, red 75/74) — all **8**
      TMDS pins present, not just the 4 P pins (the ELVDS_OBUF
      `OB` outputs go to internal signals; whether the `.cst`
      pair syntax alone routes the N side is UNVERIFIED until
      this report shows it); button/LED 1.8 V bank accepted;
      `.cst` electrical choices accepted as-is (TMDS pairs
      `IO_TYPE=LVCMOS33` although ELVDS-driven — Gowin may want
      a differential IO type — and `PULL_MODE=UP` on the driven
      CLK27 input). If P&R reports PR2017 (dual-purpose
      pin — reset is pin 4, also JTAG_SEL), enable the needed
      options under Project → Configuration → Place & Route →
      Dual-Purpose Pin.
- [ ] Timing report: 27 MHz system/pixel, 135 MHz serialiser
      FCLK, 81/40.5 MHz PSRAM domains; the gated CPU clock path
      (PSRAM wait states) analysed or explicitly constrained;
      PSRAM clock-domain-crossing paths false-pathed as designed.
      `f00_tang.sdc` is a starting point (board clock only —
      no generated-clock, clock-group or false-path constraints
      yet), so expect SDC work before the first timing numbers
      mean anything; the fabric-gated CPU clock in particular
      may be treated as an unconstrained derived clock.
      Reconcile generated-clock names with the PLL wrappers.
- [ ] Resource use in the expected ballpark (estimate, not a
      promise: roughly 3.5k–5.5k of 8,640 LUT4, ~312 Kbit of
      468 Kbit BSRAM before the bitmap framebuffer's ~143 Kbit —
      if the bitmap pushes BSRAM over, that is the first thing
      to shrink or move).

## 2. Prepare the TF card

The boot ROM reads a plain FAT16 volume starting at sector 0 —
**no partition table**. A normally partitioned/formatted card
has an MBR at sector 0, the BPB check fails, and you get
`NO DOS`. So the card is written as a raw image:

From the clone root (the paths below are relative to it):

```
python3 F00-CPU-Project/tools/f00fs.py bootimage f00-dos.img
python3 F00-CPU-Project/tools/f00fs.py ls f00-dos.img
python3 F00-CPU-Project/tools/f00fs.py info f00-dos.img
```

`bootimage` makes the FAT16 volume with `DOS.SYS` first in the
root, then the shell overlays (`COMMAND.F00` etc.), `APPS/`,
`GAMES/` and `README.TXT`. Default image size is 10 MB; the rest
of the card is simply unused. Then write the image raw to the
card (this destroys whatever was on it — check the device name
twice):

```
# Linux example; /dev/sdX is the WHOLE card, not a partition
sudo dd if=f00-dos.img of=/dev/sdX bs=4M conv=fsync status=progress
```

On Windows/macOS, balenaEtcher or Raspberry Pi Imager (custom
image) do the same raw write. Afterwards the card will look
unformatted or oddly small to the OS — that is expected; do not
let the OS "fix" or reformat it.

## 3. First power-on (no card, SRAM only)

Program the **SRAM** first (volatile, lost at power-off — that
is what you want while iterating), with no TF card inserted.
Either the Gowin Programmer over the BL702 USB-C, or
openFPGALoader:

From `F00-CPU-Project/vhdl-implementation/tang/`:

```
./program.sh sram    # SRAM; ./program.sh flash only at stage 6
# equivalent by hand:
openFPGALoader -b tangnano9k gowin-build/impl/pnr/f00_tang_top.fs
# later, once it works:  add -f to write embedded flash
```

(`program.sh` wraps this with the SRAM/flash choice made
explicit, and its default bitstream path is the one above.
UNVERIFIED until run against a real board — including whether
`create_project -name f00_tang -dir gowin-build` puts `impl/`
directly under `gowin-build/` or under `gowin-build/f00_tang/`;
record the real `.fs` path at first build and fix the
`program.sh` default if it differs. Check
`openFPGALoader --list-boards | grep tang` if the board name
differs in your version.)

Expected, in order:

1. LED5 (heartbeat) toggling — proves the 27 MHz clock, reset
   release and PLL lock path. LEDs are active low; LED0 SD
   ready, LED1 SD busy, LED2 SD error, LED3 keyboard ready,
   LED4 video busy/overflow, LED5 heartbeat.
2. `NO DOS` on the UART (115200 8N1) **and** on the HDMI screen,
   then halt. With no card this is success, not failure: it
   proves CPU, BSRAM boot-ROM init, the SD-init failure path,
   the text console and the UART in one shot.
3. Reset button S2 (pin 4): after a failed boot the boot ROM is
   intact, so reset retries the card — `NO DOS` again. User
   button S1 (pin 3) pulses the CPU interrupt (disabled at
   reset; nothing visible expected yet).

If neither UART nor HDMI shows anything: clock/reset/PLL lock
first, then check the bitstream actually configured (SRAM vs
flash, JTAG_SEL held?). If UART works but HDMI doesn't: check
the sink accepts 720×480@59.94, then OSER10 PCLK/FCLK phase and
ELVDS pair polarity. If HDMI works but UART doesn't: BL702
port/baud, then pins 17/18.

## 4. Boot DOS from the card

Insert the prepared card and power-cycle (BSRAM init happens at
configuration, not at reset — a reset after a successful boot
re-enters the DOS at `0x0000` rather than re-running the boot
ROM, which is fine but is not a cold boot test).

Expected: DOS banner and `A:\>` prompt on screen and UART.
The prompt is not instant: in GHDL simulation the banner
appears ~6.6M cycles after reset and the prompt ~48M cycles
after the banner (shell overlay load + R: RAM-disk format in
the app VM), i.e. roughly **2 seconds total at 27 MHz** on
hardware. Give it a few seconds before deciding it has hung.
Then, in order:

- [ ] `DIR` — root listing with `[APPS]`, `[GAMES]`, `DOS.SYS`,
      shell overlays, `README.TXT`.
- [ ] Type over UART first (known-good path), then PS/2
      keyboard: characters echo on screen and UART. Check the
      UK keys: shift-2 `"`, shift-3 (DOS maps it to `#` — ASCII
      has no £), `@`, `#`/`~` key, `\`/`|` key.
- [ ] Run something small from each folder, e.g. `BASIC` (APPS)
      and a text game from GAMES; exit back to the prompt
      (shell reloads after every program).
- [ ] `COPY` a file to `R:` and back, `DIR R:` — first real
      exercise of the PSRAM window through the RAM disk. If
      this corrupts or hangs, suspect the PSRAM adapter
      (burst/mask/address units) before the DOS: the same code
      is simulation-verified against the behavioural PSRAM.
- [ ] A bitmap game (`KIP` or `JUNE`) and `MUSIC` for HDMI
      audio — last, because they depend on everything else.
      Silent TV with working picture: check ACR/InfoFrame
      acceptance on that sink before touching the design; some
      TVs reject Tang Nano HDMI output that monitors accept.

## 5. Failure triage

| Symptom | Likely layer | First check |
|---|---|---|
| No heartbeat LED | Clock/reset/PLL | Bitstream configured? PLL lock reaching reset release? Pin 52 clock, pin 4 reset. Note the rPLLs' reset is tied off (`RESET_N => '1'` in the board top), so a PLL that never locks from power-on is never reset by the button — power-cycle and suspect lock first |
| Heartbeat, no UART, no HDMI | CPU/boot ROM | BSRAM init present in synthesis report? Top generics are the board configuration (Gowin primitives + PSRAM IP), not simulation models |
| UART `NO DOS`, HDMI blank | Video sink/serialiser | Sink accepts 720×480@59.94? OSER10 phase, ELVDS polarity, pair pins |
| HDMI `NO DOS`, UART blank | UART path | BL702 port, 115200 8N1, pins 17/18 |
| `NO DOS` with card inserted | Card/boot ROM | Card written raw (no partition table)? `DOS.SYS` in root (`f00fs.py ls` on the image)? TF pins 36–39, DAT1/DAT2 pull-ups on your board revision |
| Banner, then hang/corruption on `DIR` or `COPY R:` | PSRAM adapter | Burst length, data-mask vs read-modify-write, address units vs generated IP; CPU clock-gating timing |
| DOS fine, keyboard dead/garbled | PS/2 electricals | Level shifting, 3.3 V pull-ups only, keyboard +5 V supply, pins 25/26 (chosen GPIO, not a board function) |
| Picture fine, no HDMI audio | Sink/ACR | Try another sink; ACR N=6144/CTS=27000 acceptance |
| Works in SRAM, not after power cycle | Flash programming | Program embedded flash (`-f`), not SRAM; check boot mode |

## 6. Only then

- [ ] Write the bitstream to embedded flash so the board boots
      standalone; power-cycle and repeat stage 4 cold.
- [ ] PSRAM soak: write/read pattern across all 256 banks
      through the window before trusting the RAM disk with
      anything that matters.
- [ ] Record what the reports actually said (LUT/BSRAM, timing
      margins, the real `.fs` output path, any `.cst`/SDC
      changes) back into
      `vhdl-implementation/tang/README.md`, replacing the
      estimates, and strike the UNVERIFIED marks that the board
      has now verified — and only those.
