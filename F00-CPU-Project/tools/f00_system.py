#!/usr/bin/env python3
"""f00 system simulator: golden CPU + unified RAM + DOS devices.

Simulator-first, hardware-faithful: every device is the fixed MMIO
register contract the future Tang Nano 9K VHDL must implement
identically (see documentation/DOS.md).  DOS/program assembly talks
only to these registers, never to this module's internals.

Physical MMIO map (supervisor mode, or an MMU mapping of page 0x7F):

    0x7FF0 SD STATUS/CONTROL  R bit0 ready, 1 busy, 2 error, 3 CCS,
                              4 TX overflow, 5 UART RX valid,
                              6 RX overrun, [15:8] error code
                              W 1=INIT 2=READ 4=WRITE 8=clear TX ovf
                                16=reset data pointer
    0x7FF1 LBA_LO   0x7FF2 LBA_HI   0x7FF3 DATA_PTR (0-511)
    0x7FF4 DATA_BYTE  buffer[ptr], pointer auto-inc mod 512
    0x7FF5 ERROR    R error code | last R1 << 8
    0x7FF6 UART_STATUS  bit0 RX valid, 1 overrun, 2 TX empty,
                        3 TX full, [15:8] TX bytes queued
    0x7FF7 ID = 0xF001          0x7FF8 BANK (PSRAM bank, R/W)
    0x7FF9 CONSOLE  W putc to 80x25 screen (\\n \\r \\b, scroll,
                    attribute from SCR_ATTR); R getc ASCII from the
                    PS/2 scancode queue, device-translated UK
                    layout, 0 if none
    0x7FFA SCR_CURSOR R/W 0..1999
    0x7FFB SCR_CTRL   W 1=clear 2=scroll up; R bit0=present (1)
    0x7FFC KB_DATA    R pop PS/2 set-2 scancode (0 none);
                      W clear queue
    0x7FFD KB_STATUS  R bit0 ready, bit1 overflow, [15:8] count
    0x7FFE SCR_ATTR   R/W, default 0x07
    0x7FFF UART       W transmit byte, R received byte (0 none)
    0x7FD0 GFX_CTRL   W bit0 enable bitmap (0 = text),
                      bit1 clear framebuffer, bit2 reset scroll;
                      R bit0 enable, bit1 clear-busy (0 in sim:
                      clear completes instantly)
    0x7FD1 GFX_ADDR   framebuffer word address 0-8959,
                      auto-increments (wrap) on GFX_DATA access
    0x7FD2 GFX_DATA   packed pixels R/W, 4 pixels/word,
                      nibble 0 (bits 3:0) leftmost, auto-inc addr
    0x7FD3 GFX_PAL_IDX palette index 0-15
    0x7FD4 GFX_PAL_DATA RGB444 (11:8 R, 7:4 G, 3:0 B);
                      write auto-increments index (read does not)
    0x7FD5 GFX_SCROLL_X 0-223 (write taken mod 224, display wraps)
    0x7FD6 GFX_SCROLL_Y 0-159 (write taken mod 160, display wraps)
    0x7FD7 GFX_FRAME  R frame counter, W clears it
                  Bitmap is 224x160, 4bpp, 16-colour RGB444
                  palette (default VGA colours), framebuffer
                  8960 words, hardware scroll wrap.  The frame
                  counter is derived from executed steps, not
                  wall time: it advances every
                  GFX_STEPS_PER_FRAME steps, i.e. 60 Hz at an
                  assumed 3,000,000 instructions/second, so a
                  gfx_vsync poll (wait for the counter to
                  change) always terminates deterministically.
    0x7FE0-0x7FEF AY-3-8910-style sound registers R0-R15
                  (tone/noise/mixer/amplitude/envelope; AY
                  clock 1.6875 MHz, tone Hz = 105468.75/period.
                  See vhdl-implementation/tang/f00_ay8910.vhd)
    0x8000-0xBFFF     PSRAM bank window: 16384 words/bank,
                      256 banks, 8 MB, word little-endian in a
                      bytearray, bank from 0x7FF8

Honest simulator simplifications (software must not rely on more
than the contract): bitmap framebuffer clear completes instantly
(so GFX_CTRL clear-busy never reads set) and the frame counter
follows executed steps at the assumed instruction rate above,
not a real 60 Hz clock; SD operations and UART TX complete instantly,
so SD busy is never observed set and the UART TX FIFO always reads
empty with 0 queued; the SD is always CCS=1 (block addressing).
Instruction fetch comes from unified RAM only -- code cannot be
executed from the PSRAM window or MMIO.  CONSOLE getc and KB_DATA
share one scancode queue: reading one consumes bytes the other
would have seen, exactly as one hardware FIFO would.
"""
import os
import struct
from collections import deque

try:  # imported as tools.f00_system or run from tools/
    from f00_golden import F00, OPCODES, assemble
except ImportError:  # pragma: no cover
    from tools.f00_golden import F00, OPCODES, assemble

# MMIO addresses
SD_STATUS = SD_CONTROL = 0x7FF0
LBA_LO, LBA_HI, DATA_PTR, DATA_BYTE = 0x7FF1, 0x7FF2, 0x7FF3, 0x7FF4
SD_ERROR, UART_STATUS, ID_REG, BANK = 0x7FF5, 0x7FF6, 0x7FF7, 0x7FF8
CONSOLE, SCR_CURSOR, SCR_CTRL = 0x7FF9, 0x7FFA, 0x7FFB
KB_DATA, KB_STATUS, SCR_ATTR, UART = 0x7FFC, 0x7FFD, 0x7FFE, 0x7FFF
GFX_CTRL, GFX_ADDR, GFX_DATA = 0x7FD0, 0x7FD1, 0x7FD2
GFX_PAL_IDX, GFX_PAL_DATA = 0x7FD3, 0x7FD4
GFX_SCROLL_X, GFX_SCROLL_Y, GFX_FRAME = 0x7FD5, 0x7FD6, 0x7FD7
GFX_BASE, GFX_END = GFX_CTRL, GFX_FRAME
GFX_W, GFX_H = 224, 160
GFX_WORDS_PER_ROW = GFX_W // 4                    # 56
GFX_FB_WORDS = GFX_WORDS_PER_ROW * GFX_H          # 8960
# Default palette: the VGA 16 colours as RGB444 (each VGA 8-bit
# channel >> 4; expanding a nibble back with *17 reproduces the
# VGA values exactly: 0xA -> 170, 0x5 -> 85).
GFX_DEFAULT_PALETTE = (
    0x000, 0x00A, 0x0A0, 0x0AA, 0xA00, 0xA0A, 0xA50, 0xAAA,
    0x555, 0x55F, 0x5F5, 0x5FF, 0xF55, 0xF5F, 0xFF5, 0xFFF)
# Frame counter pacing: 60 Hz at an assumed instruction rate.
# Deterministic in executed steps (not wall time) so tests and
# vsync polling behave identically on any host speed.
GFX_CPU_HZ = 3_000_000
GFX_FRAME_HZ = 60
GFX_STEPS_PER_FRAME = GFX_CPU_HZ // GFX_FRAME_HZ   # 50000
AY_BASE, AY_END = 0x7FE0, 0x7FEF
AY_CLOCK = 1687500                    # 27 MHz / 16
AY_TONE_HZ = AY_CLOCK / 16            # tone Hz = this / period
_AY_MASKS = [0xFF, 0x0F, 0xFF, 0x0F, 0xFF, 0x0F, 0x1F, 0xFF,
             0x1F, 0x1F, 0x1F, 0xFF, 0xFF, 0x0F, 0xFF, 0xFF]
_AY_VOL = (0, 3, 4, 5, 7, 10, 15, 20, 29, 41, 58, 82, 116,
           163, 231, 255)
PSRAM_BASE, PSRAM_END = 0x8000, 0xBFFF
PSRAM_BANKS, PSRAM_BANK_WORDS = 256, 16384
PSRAM_BYTES = PSRAM_BANKS * PSRAM_BANK_WORDS * 2      # 8 MB
SCREEN_W, SCREEN_H = 80, 25
BOOT_ROM_ADDR = 0x6000
DEFAULT_DISK_SIZE = 10 * 1024 * 1024                  # 10 MB
MAX_DISK_SIZE = 32 * 1024 ** 3                        # 32 GB
SECTOR = 512

# SD error codes, same numbering as vhdl-implementation/soc/README.md
ERR_CMD0, ERR_READ, ERR_WRITE, ERR_NOT_INIT = 1, 6, 8, 11

# ------------------------------------------------------------------
# PS/2 set-2 scancodes, UK layout.
# code -> (unshifted, shifted); None = no ASCII (modifier/function).
# UK specifics: shift-2 is ", shift-3 is pound sign, '#'/'~' is its
# own key (0x5D) left of Enter, '\\'/'|' is 0x61 left of Z, '@' is
# shift-' .  Pound/negation return their Latin-1 codes (0xA3/0xAC);
# everything else CONSOLE returns is ASCII.
_SCAN = {
    0x0E: ('`', '¬'), 0x16: ('1', '!'), 0x1E: ('2', '"'),
    0x26: ('3', '£'), 0x25: ('4', '$'), 0x2E: ('5', '%'),
    0x36: ('6', '^'), 0x3D: ('7', '&'), 0x3E: ('8', '*'),
    0x46: ('9', '('), 0x45: ('0', ')'), 0x4E: ('-', '_'),
    0x55: ('=', '+'), 0x66: ('\b', '\b'),
    0x0D: ('\t', '\t'),
    0x15: ('q', 'Q'), 0x1D: ('w', 'W'), 0x24: ('e', 'E'),
    0x2D: ('r', 'R'), 0x2C: ('t', 'T'), 0x35: ('y', 'Y'),
    0x3C: ('u', 'U'), 0x43: ('i', 'I'), 0x44: ('o', 'O'),
    0x4D: ('p', 'P'), 0x54: ('[', '{'), 0x5B: (']', '}'),
    0x1C: ('a', 'A'), 0x1B: ('s', 'S'), 0x23: ('d', 'D'),
    0x2B: ('f', 'F'), 0x34: ('g', 'G'), 0x33: ('h', 'H'),
    0x3B: ('j', 'J'), 0x42: ('k', 'K'), 0x4B: ('l', 'L'),
    0x4C: (';', ':'), 0x52: ("'", '@'), 0x5D: ('#', '~'),
    0x5A: ('\n', '\n'),
    0x61: ('\\', '|'),
    0x1A: ('z', 'Z'), 0x22: ('x', 'X'), 0x21: ('c', 'C'),
    0x2A: ('v', 'V'), 0x32: ('b', 'B'), 0x31: ('n', 'N'),
    0x3A: ('m', 'M'), 0x41: (',', '<'), 0x49: ('.', '>'),
    0x4A: ('/', '?'),
    0x29: (' ', ' '),
    0x76: ('\x1b', '\x1b'),
    # keypad (assumes NumLock on)
    0x7C: ('*', '*'), 0x7B: ('-', '-'), 0x79: ('+', '+'),
    0x71: ('.', '.'), 0x70: ('0', '0'), 0x69: ('1', '1'),
    0x72: ('2', '2'), 0x7A: ('3', '3'), 0x6B: ('4', '4'),
    0x73: ('5', '5'), 0x74: ('6', '6'), 0x6C: ('7', '7'),
    0x75: ('8', '8'), 0x7D: ('9', '9'),
}
_SHIFT_CODES = (0x12, 0x59)          # left / right shift
_CAPS_CODE = 0x58
# char -> (scancode, needs shift), derived from _SCAN (first wins,
# so digits come from the number row, not the keypad).
_CHAR_TO_SCAN = {}
for _code, (_lo, _hi) in _SCAN.items():
    _CHAR_TO_SCAN.setdefault(_lo, (_code, False))
    _CHAR_TO_SCAN.setdefault(_hi, (_code, True))
_CHAR_TO_SCAN['\r'] = _CHAR_TO_SCAN['\n']


def text_to_scancodes(text):
    """ASCII text -> UK PS/2 set-2 make/break byte sequence."""
    out = []
    for ch in text:
        if ch not in _CHAR_TO_SCAN:
            raise ValueError(f'no UK PS/2 key for {ch!r}')
        code, shift = _CHAR_TO_SCAN[ch]
        if shift:
            out.append(0x12)                     # left shift make
        out += [code, 0xF0, code]                # make, break
        if shift:
            out += [0xF0, 0x12]                  # shift break
    return out


class DiskImage:
    """File-backed (sparse) or in-memory sector device.

    An existing file keeps its size; a new file is created sparse
    at size_bytes (default 10 MB, up to 32 GB).  With no path the
    image is a bytearray in RAM (fine at 10 MB, not at 32 GB --
    pass a path for large images).
    """

    def __init__(self, path=None, size_bytes=DEFAULT_DISK_SIZE):
        if not 0 < size_bytes <= MAX_DISK_SIZE:
            raise ValueError(f'disk size {size_bytes} out of range')
        self.path = path
        self._file = None
        self._mem = None
        if path is None:
            self._mem = bytearray(size_bytes)
            self.size = size_bytes
        elif os.path.exists(path):
            self._file = open(path, 'r+b')
            self.size = os.fstat(self._file.fileno()).st_size
        else:
            self._file = open(path, 'w+b')
            self._file.truncate(size_bytes)      # sparse
            self.size = size_bytes

    @property
    def sectors(self):
        return self.size // SECTOR

    def read_sector(self, lba):
        if not 0 <= lba < self.sectors:
            raise IndexError(f'LBA {lba} outside {self.sectors} sectors')
        if self._mem is not None:
            return bytes(self._mem[lba * SECTOR:(lba + 1) * SECTOR])
        self._file.seek(lba * SECTOR)
        data = self._file.read(SECTOR)
        return data + bytes(SECTOR - len(data))

    def write_sector(self, lba, data):
        if not 0 <= lba < self.sectors:
            raise IndexError(f'LBA {lba} outside {self.sectors} sectors')
        data = bytes(data[:SECTOR]).ljust(SECTOR, b'\0')
        if self._mem is not None:
            self._mem[lba * SECTOR:(lba + 1) * SECTOR] = data
        else:
            self._file.seek(lba * SECTOR)
            self._file.write(data)
            self._file.flush()

    def close(self):
        if self._file is not None:
            self._file.close()
            self._file = None


class RunResult(int):
    """Steps executed (as an int, like F00.run) plus why it stopped:
    halt | frozen | step-limit | stop-pc | syscall, and final PC."""

    def __new__(cls, steps, reason, pc):
        self = super().__new__(cls, steps)
        self.steps, self.reason, self.pc = steps, reason, pc
        return self

    def __repr__(self):
        return (f'RunResult(steps={self.steps}, '
                f'reason={self.reason!r}, pc={self.pc:#06x})')


class F00System(F00):
    """Golden CPU, unified RAM, and the full DOS device set."""

    def __init__(self, disk_path=None, disk_size=DEFAULT_DISK_SIZE,
                 imem=None, dmem=None, disk=None):
        super().__init__(imem, dmem, unified=True)
        self.ram = self.imem                     # == self.dmem
        self.mmio = self                         # golden-model hook
        self.disk = disk if disk is not None else DiskImage(
            disk_path, disk_size)
        # SD controller state
        self.sd_ready = False
        self.sd_error = 0
        self.sd_r1 = 0
        self.lba_lo = self.lba_hi = 0
        self.data_ptr = 0
        self.sector_buffer = bytearray(SECTOR)
        self.tx_overflow = False
        self.uart_overrun = False
        # PSRAM
        self.bank = 0
        self.psram = bytearray(PSRAM_BYTES)
        # Screen: cells are [char, attr]
        self.scr_attr = 0x07
        self.cursor = 0
        self.cells = [[' ', self.scr_attr]
                      for _ in range(SCREEN_W * SCREEN_H)]
        # Keyboard
        self.kb_queue = deque()
        self.kb_overflow = False
        self._shift = set()
        self._caps = False
        self._kb_pending = None                  # 0xE0 / 0xF0 / 'E0F0'
        # AY sound: registers + write log (step, reg, value)
        self.ay_regs = [0] * 16
        self.ay_regs[7] = 0x3F                   # all channels off
        self.ay_log = []
        self._ay_phase = [0.0, 0.0, 0.0]
        self._ay_lfsr = 0x10000
        self._ay_noise_acc = 0.0
        self._ay_env_level = 0
        self._ay_env_up = False
        self._ay_env_hold = True
        self._ay_env_acc = 0.0
        self._ay_dc = [0.0, 0.0]
        # Bitmap graphics: 224x160 4bpp, palette16 RGB444,
        # framebuffer 8960 words (4 px/word, nibble0 leftmost).
        self.gfx_enabled = False
        self.gfx_fb = [0] * GFX_FB_WORDS
        self.gfx_palette = list(GFX_DEFAULT_PALETTE)
        self.gfx_addr = 0
        self.gfx_pal_idx = 0
        self.gfx_scroll_x = 0
        self.gfx_scroll_y = 0
        # Frame counter epoch: gfx_frame (property below) is
        # (steps - epoch) // GFX_STEPS_PER_FRAME, 16-bit wrapped.
        self._gfx_frame_epoch = self.steps

    # -- lifecycle --------------------------------------------------
    def close(self):
        if self.disk is not None:
            self.disk.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- host-side helpers ------------------------------------------
    @property
    def lba(self):
        return self.lba_lo | (self.lba_hi << 16)

    def load_words(self, addr, words):
        """Load words (iterable, or addr->word dict) into RAM."""
        if isinstance(words, dict):
            items = words.items()
        else:
            items = enumerate(words, addr)
        for a, w in items:
            self.ram[a & 0xFFFF] = w & 0xFFFF

    @staticmethod
    def _words_from(data):
        if isinstance(data, (bytes, bytearray)):
            if len(data) % 2:
                data = bytes(data) + b'\0'
            return list(struct.unpack(f'<{len(data) // 2}H', data))
        return list(data)

    def load_boot_rom(self, words, addr=BOOT_ROM_ADDR):
        """Place boot ROM words at 0x6000 and set PC there."""
        self.load_words(addr, self._words_from(words)
                        if not isinstance(words, dict) else words)
        self.pc = addr
        return self

    def load_dos_binary(self, data, addr=0):
        """Load a DOS binary (bytes LE or word list) at 0, PC=0."""
        self.load_words(addr, self._words_from(data)
                        if not isinstance(data, dict) else data)
        self.pc = addr
        return self

    def load_program(self, data):
        """Load a .F00 program file (see tools/f00fs.py) and set PC
        to its entry.  Returns the parsed header dict."""
        if len(data) < 16 or data[:4] != b'F00P':
            raise ValueError('not a .F00 program file (bad magic)')
        entry, code_words, data_addr, data_words = struct.unpack(
            '<HHHH', data[4:12])
        body = data[16:]
        need = (code_words + data_words) * 2
        if len(body) < need:
            raise ValueError('.F00 file truncated')
        words = struct.unpack(f'<{code_words + data_words}H',
                              body[:need])
        self.load_words(entry, words[:code_words])
        self.load_words(data_addr, words[code_words:])
        self.pc = entry
        return {'entry': entry, 'code_words': code_words,
                'data_addr': data_addr, 'data_words': data_words}

    def load_source(self, source, pc=None):
        """Assemble f00 source into unified RAM; PC = lowest code
        address unless pc is given.  Returns the symbol table."""
        imem, dmem, symbols = assemble(source)
        self.load_words(0, imem)
        self.load_words(0, dmem)
        self.pc = min(imem) if pc is None and imem else (pc or 0)
        return symbols

    def run(self, max_steps=100000, stop_pcs=(), stop_on_halt=True,
            stop_on_syscall=False):
        """Run with a step limit and stop conditions.

        Stops on the JUMPRIMM self-jump halt, on freeze, when PC
        reaches a stop_pcs address, optionally before executing a
        SYSCALL (program exit to DOS, for host-side tests), or at
        max_steps (e.g. a program polling for input that never
        comes).  Returns a RunResult.
        """
        stop_pcs = set(stop_pcs)
        n = 0
        while n < max_steps:
            if self.pc in stop_pcs:
                return RunResult(n, 'stop-pc', self.pc)
            phys = self._translate(self.pc, code=True)
            if phys is not None:
                instr = self.imem[phys]
                op = instr >> 10
                if stop_on_halt and op == OPCODES['JUMPRIMM'] \
                        and not instr & 0x3FF:
                    return RunResult(n, 'halt', self.pc)
                if stop_on_syscall and op == OPCODES['SYSCALL']:
                    return RunResult(n, 'syscall', self.pc)
            if not self.step():
                return RunResult(n, 'frozen', self.pc)
            n += 1
        return RunResult(n, 'step-limit', self.pc)

    # -- screen -----------------------------------------------------
    def _scroll_up(self):
        del self.cells[:SCREEN_W]
        self.cells += [[' ', self.scr_attr] for _ in range(SCREEN_W)]

    def clear_screen(self):
        self.cells = [[' ', self.scr_attr]
                      for _ in range(SCREEN_W * SCREEN_H)]
        self.cursor = 0

    def putc(self, ch):
        if isinstance(ch, int):
            ch = chr(ch & 0xFF)
        if ch == '\n':
            self.cursor = (self.cursor // SCREEN_W + 1) * SCREEN_W
        elif ch == '\r':
            self.cursor -= self.cursor % SCREEN_W
        elif ch == '\b':
            self.cursor = max(0, self.cursor - 1)
        elif ch == '\t':
            self.cursor = min(SCREEN_W * SCREEN_H - 1,
                              (self.cursor // 8 + 1) * 8)
        elif ch >= ' ':
            self.cells[self.cursor] = [ch, self.scr_attr]
            self.cursor += 1
        else:
            return                               # other controls: ignore
        while self.cursor >= SCREEN_W * SCREEN_H:
            self._scroll_up()
            self.cursor -= SCREEN_W

    def text(self):
        """The 25 screen lines, trailing spaces stripped."""
        return [''.join(c for c, _a in
                        self.cells[r * SCREEN_W:(r + 1) * SCREEN_W]
                        ).rstrip()
                for r in range(SCREEN_H)]

    def cell(self, row, col):
        """(char, attr) at row, col."""
        return tuple(self.cells[row * SCREEN_W + col])

    # -- bitmap graphics --------------------------------------------
    @property
    def gfx_frame(self):
        """Frame counter (16-bit): advances every
        GFX_STEPS_PER_FRAME executed steps (60 Hz at the assumed
        GFX_CPU_HZ instruction rate), whether or not bitmap mode
        is enabled, as a hardware scanout counter would."""
        return ((self.steps - self._gfx_frame_epoch)
                // GFX_STEPS_PER_FRAME) & 0xFFFF

    @gfx_frame.setter
    def gfx_frame(self, value):
        self._gfx_frame_epoch = (self.steps
                                 - (value & 0xFFFF)
                                 * GFX_STEPS_PER_FRAME)

    def gfx_pixel(self, x, y):
        """Palette index displayed at (x, y), scroll applied with
        wrap.  x in 0..223, y in 0..159 (display coordinates)."""
        if not (0 <= x < GFX_W and 0 <= y < GFX_H):
            raise ValueError(f'gfx pixel ({x}, {y}) outside '
                             f'{GFX_W}x{GFX_H}')
        sx = (x + self.gfx_scroll_x) % GFX_W
        sy = (y + self.gfx_scroll_y) % GFX_H
        word = self.gfx_fb[sy * GFX_WORDS_PER_ROW + sx // 4]
        return (word >> (4 * (sx % 4))) & 0xF

    def gfx_rgb(self, x, y):
        """(r, g, b) 8-bit channels displayed at (x, y): palette
        RGB444 expanded by nibble * 17 (0xA -> 170, 0xF -> 255)."""
        rgb444 = self.gfx_palette[self.gfx_pixel(x, y)]
        return tuple(((rgb444 >> shift) & 0xF) * 17
                     for shift in (8, 4, 0))

    def gfx_dump_ppm(self, path):
        """Write the displayed bitmap (scroll applied) as a binary
        P6 PPM, 224x160.  Evidence/debug helper; returns path."""
        body = bytearray()
        for y in range(GFX_H):
            for x in range(GFX_W):
                body += bytes(self.gfx_rgb(x, y))
        with open(path, 'wb') as f:
            f.write(f'P6\n{GFX_W} {GFX_H}\n255\n'.encode('ascii'))
            f.write(body)
        return path

    def _gfx_read(self, addr):
        if addr == GFX_CTRL:
            # bit0 enable; bit1 clear-busy: clear is instant here.
            return 1 if self.gfx_enabled else 0
        if addr == GFX_ADDR:
            return self.gfx_addr
        if addr == GFX_DATA:
            value = self.gfx_fb[self.gfx_addr]
            self.gfx_addr = (self.gfx_addr + 1) % GFX_FB_WORDS
            return value
        if addr == GFX_PAL_IDX:
            return self.gfx_pal_idx
        if addr == GFX_PAL_DATA:
            return self.gfx_palette[self.gfx_pal_idx]
        if addr == GFX_SCROLL_X:
            return self.gfx_scroll_x
        if addr == GFX_SCROLL_Y:
            return self.gfx_scroll_y
        return self.gfx_frame                    # GFX_FRAME

    def _gfx_write(self, addr, value):
        if addr == GFX_CTRL:
            self.gfx_enabled = bool(value & 1)
            if value & 2:                        # clear framebuffer
                self.gfx_fb = [0] * GFX_FB_WORDS
            if value & 4:                        # reset scroll
                self.gfx_scroll_x = self.gfx_scroll_y = 0
        elif addr == GFX_ADDR:
            self.gfx_addr = value % GFX_FB_WORDS
        elif addr == GFX_DATA:
            self.gfx_fb[self.gfx_addr] = value & 0xFFFF
            self.gfx_addr = (self.gfx_addr + 1) % GFX_FB_WORDS
        elif addr == GFX_PAL_IDX:
            self.gfx_pal_idx = value & 0xF
        elif addr == GFX_PAL_DATA:
            self.gfx_palette[self.gfx_pal_idx] = value & 0xFFF
            self.gfx_pal_idx = (self.gfx_pal_idx + 1) & 0xF
        elif addr == GFX_SCROLL_X:
            self.gfx_scroll_x = value % GFX_W
        elif addr == GFX_SCROLL_Y:
            self.gfx_scroll_y = value % GFX_H
        elif addr == GFX_FRAME:
            self.gfx_frame = 0                   # W clears

    # -- keyboard ---------------------------------------------------
    def inject_scancodes(self, codes):
        for code in codes:
            if len(self.kb_queue) >= 256:
                self.kb_overflow = True
            else:
                self.kb_queue.append(code & 0xFF)

    def type_text(self, text):
        """Queue text as UK PS/2 make/break codes (with shift)."""
        self.inject_scancodes(text_to_scancodes(text))

    def _console_getc(self):
        """Pop scancodes until one translates to a character."""
        while self.kb_queue:
            code = self.kb_queue.popleft()
            if self._kb_pending is None and code in (0xE0, 0xF0):
                self._kb_pending = code
                continue
            if self._kb_pending == 0xE0 and code == 0xF0:
                self._kb_pending = 'E0F0'
                continue
            pending, self._kb_pending = self._kb_pending, None
            if pending in (0xF0, 'E0F0'):        # break code
                self._shift.discard(code)
                continue
            if pending == 0xE0:                  # extended key
                if code == 0x5A:
                    return ord('\n')             # keypad Enter
                if code == 0x4A:
                    return ord('/')              # keypad /
                continue                         # arrows etc: no ASCII
            if code in _SHIFT_CODES:
                self._shift.add(code)
                continue
            if code == _CAPS_CODE:
                self._caps = not self._caps
                continue
            pair = _SCAN.get(code)
            if pair is None:
                continue                         # function keys etc
            lo, hi = pair
            shifted = bool(self._shift)
            if lo.isalpha() and self._caps:
                shifted = not shifted
            return ord(hi if shifted else lo)
        return 0

    # -- UART (host side) -------------------------------------------
    def feed_uart(self, data):
        if isinstance(data, str):
            data = data.encode('latin1')
        for byte in data:
            if len(self.uart_in) >= 4096:
                self.uart_overrun = True
            else:
                self.uart_in.append(byte)

    @property
    def uart_text(self):
        return bytes(self.uart_out).decode('latin1')

    # -- SD ---------------------------------------------------------
    def _sd_control(self, value):
        if value & 8:
            self.tx_overflow = False
        if value & 16:
            self.data_ptr = 0
        if value & 1:                            # INIT (priority)
            if self.disk is None or self.disk.sectors == 0:
                self.sd_ready, self.sd_error, self.sd_r1 = \
                    False, ERR_CMD0, 0xFF
            else:
                self.sd_ready, self.sd_error, self.sd_r1 = True, 0, 0
        elif value & 2:                          # READ
            if not self.sd_ready:
                self.sd_error, self.sd_r1 = ERR_NOT_INIT, 0xFF
            else:
                try:
                    self.sector_buffer[:] = \
                        self.disk.read_sector(self.lba)
                    self.sd_error, self.sd_r1 = 0, 0
                except IndexError:
                    self.sd_error, self.sd_r1 = ERR_READ, 0x20
        elif value & 4:                          # WRITE
            if not self.sd_ready:
                self.sd_error, self.sd_r1 = ERR_NOT_INIT, 0xFF
            else:
                try:
                    self.disk.write_sector(self.lba,
                                           self.sector_buffer)
                    self.sd_error, self.sd_r1 = 0, 0
                except IndexError:
                    self.sd_error, self.sd_r1 = ERR_WRITE, 0x20

    def _sd_status(self):
        status = (self.sd_error & 0xFF) << 8
        if self.sd_ready:
            status |= 1                          # ready
        # bit1 busy: never set, operations complete instantly
        if self.sd_error:
            status |= 4                          # error
        status |= 8                              # CCS: block addressing
        if self.tx_overflow:
            status |= 16
        if self.uart_in:
            status |= 32                         # UART RX valid
        if self.uart_overrun:
            status |= 64
        return status

    # -- AY sound ---------------------------------------------------
    def ay_write(self, reg, value):
        reg &= 0xF
        value &= 0xFF
        self.ay_regs[reg] = value
        self.ay_log.append((self.steps, reg, value))
        if reg == 13:                            # envelope restart
            self._ay_env_acc = 0.0
            self._ay_env_hold = False
            self._ay_env_up = bool(value & 4)    # ATT
            self._ay_env_level = 0 if value & 4 else 15

    def ay_read(self, reg):
        return self.ay_regs[reg & 0xF] & _AY_MASKS[reg & 0xF]

    def ay_tone_period(self, ch):
        return max(1, self.ay_regs[ch * 2] |
                   ((self.ay_regs[ch * 2 + 1] & 0xF) << 8))

    def ay_tone_hz(self, ch):
        return AY_TONE_HZ / self.ay_tone_period(ch)

    def ay_noise_hz(self):
        return AY_TONE_HZ / max(1, self.ay_regs[6] & 0x1F)

    def ay_envelope_period(self):
        return max(1, self.ay_regs[11] | (self.ay_regs[12] << 8))

    def _ay_env_step(self):
        shape = self.ay_regs[13] & 0xF
        cont, att, alt, hold = (shape & 8, shape & 4,
                                shape & 2, shape & 1)
        if self._ay_env_up and self._ay_env_level >= 15:
            if not cont:
                self._ay_env_level, self._ay_env_hold = 0, True
            elif hold:
                if alt:
                    self._ay_env_level = 0
                self._ay_env_hold = True
            elif alt:
                self._ay_env_up = False
            else:
                self._ay_env_level = 0
        elif not self._ay_env_up and self._ay_env_level <= 0:
            if not cont:
                self._ay_env_hold = True
            elif hold:
                if alt:
                    self._ay_env_level = 15
                self._ay_env_hold = True
            elif alt:
                self._ay_env_up = True
            else:
                self._ay_env_level = 15
        elif self._ay_env_up:
            self._ay_env_level += 1
        else:
            self._ay_env_level -= 1

    def ay_render(self, n_samples, sample_rate=48000):
        """Render n stereo samples [(L, R), ...] int16 range,
        advancing synth state. Mirrors f00_ay8910.vhd: ABC
        stereo (L=A+B/2, R=C+B/2), AY volume curve, DC blocker."""
        out = []
        mixer = self.ay_regs[7]
        for _ in range(n_samples):
            # envelope steps at AY_CLOCK/(16*EP)
            if not self._ay_env_hold:
                self._ay_env_acc += (AY_CLOCK / 16 /
                                     self.ay_envelope_period() /
                                     sample_rate)
                while self._ay_env_acc >= 1.0:
                    self._ay_env_acc -= 1.0
                    self._ay_env_step()
                    if self._ay_env_hold:
                        break
            # noise LFSR shifts at AY_TONE_HZ/period
            self._ay_noise_acc += self.ay_noise_hz() / sample_rate
            while self._ay_noise_acc >= 1.0:
                self._ay_noise_acc -= 1.0
                fb = (self._ay_lfsr & 1) ^ ((self._ay_lfsr >> 3) & 1)
                self._ay_lfsr = (self._ay_lfsr >> 1) | (fb << 16)
            noise = self._ay_lfsr & 1
            amps = []
            for ch in range(3):
                self._ay_phase[ch] = (
                    self._ay_phase[ch] +
                    self.ay_tone_hz(ch) / sample_rate) % 1.0
                tone = 1 if self._ay_phase[ch] < 0.5 else 0
                gate = (tone or (mixer >> ch) & 1) and \
                    (noise or (mixer >> (ch + 3)) & 1)
                if not gate:
                    amps.append(0)
                elif self.ay_regs[8 + ch] & 0x10:
                    amps.append(_AY_VOL[self._ay_env_level])
                else:
                    amps.append(_AY_VOL[self.ay_regs[8 + ch] & 0xF])
            mix = [(amps[0] + amps[1] / 2) * 42,
                   (amps[2] + amps[1] / 2) * 42]
            frame = []
            for side in range(2):
                self._ay_dc[side] += (mix[side] -
                                      self._ay_dc[side]) / 256
                frame.append(max(-32768, min(32767, round(
                    mix[side] - self._ay_dc[side]))))
            out.append(tuple(frame))
        return out

    # -- bus (golden-model MMIO hook: read/write) -------------------
    def read(self, addr):
        addr &= 0xFFFF
        if PSRAM_BASE <= addr <= PSRAM_END:
            off = (self.bank * PSRAM_BANK_WORDS
                   + addr - PSRAM_BASE) * 2
            return self.psram[off] | (self.psram[off + 1] << 8)
        if AY_BASE <= addr <= AY_END:
            return self.ay_read(addr - AY_BASE)
        if GFX_BASE <= addr <= GFX_END:
            return self._gfx_read(addr)
        if addr < 0x7FF0 or addr > UART:
            return self.ram[addr]                # expansion RAM
        if addr == SD_STATUS:
            return self._sd_status()
        if addr == LBA_LO:
            return self.lba_lo
        if addr == LBA_HI:
            return self.lba_hi
        if addr == DATA_PTR:
            return self.data_ptr
        if addr == DATA_BYTE:
            value = self.sector_buffer[self.data_ptr]
            self.data_ptr = (self.data_ptr + 1) % SECTOR
            return value
        if addr == SD_ERROR:
            return self.sd_error | (self.sd_r1 << 8)
        if addr == UART_STATUS:
            # TX drains instantly: empty=1, full=0, queued=0
            return (1 if self.uart_in else 0) \
                | (2 if self.uart_overrun else 0) | 4
        if addr == ID_REG:
            return 0xF001
        if addr == BANK:
            return self.bank
        if addr == CONSOLE:
            return self._console_getc()
        if addr == SCR_CURSOR:
            return self.cursor
        if addr == SCR_CTRL:
            return 1                             # screen present
        if addr == KB_DATA:
            return self.kb_queue.popleft() if self.kb_queue else 0
        if addr == KB_STATUS:
            return (1 if self.kb_queue else 0) \
                | (2 if self.kb_overflow else 0) \
                | (min(len(self.kb_queue), 255) << 8)
        if addr == SCR_ATTR:
            return self.scr_attr
        # UART
        return self.uart_in.pop(0) if self.uart_in else 0

    def write(self, addr, value):
        addr &= 0xFFFF
        value &= 0xFFFF
        if PSRAM_BASE <= addr <= PSRAM_END:
            off = (self.bank * PSRAM_BANK_WORDS
                   + addr - PSRAM_BASE) * 2
            self.psram[off] = value & 0xFF
            self.psram[off + 1] = value >> 8
            return
        if AY_BASE <= addr <= AY_END:
            self.ay_write(addr - AY_BASE, value & 0xFF)
            return
        if GFX_BASE <= addr <= GFX_END:
            self._gfx_write(addr, value)
            return
        if addr < 0x7FF0 or addr > UART:
            self.ram[addr] = value
            return
        if addr == SD_CONTROL:
            self._sd_control(value)
        elif addr == LBA_LO:
            self.lba_lo = value
        elif addr == LBA_HI:
            self.lba_hi = value
        elif addr == DATA_PTR:
            self.data_ptr = value % SECTOR
        elif addr == DATA_BYTE:
            self.sector_buffer[self.data_ptr] = value & 0xFF
            self.data_ptr = (self.data_ptr + 1) % SECTOR
        elif addr == BANK:
            self.bank = value & 0xFF
        elif addr == CONSOLE:
            self.putc(value & 0xFF)
        elif addr == SCR_CURSOR:
            self.cursor = min(value, SCREEN_W * SCREEN_H - 1)
        elif addr == SCR_CTRL:
            if value & 1:
                self.clear_screen()
            if value & 2:
                self._scroll_up()
        elif addr == KB_DATA:
            self.kb_queue.clear()
            self.kb_overflow = False
            self._shift.clear()
            self._kb_pending = None
        elif addr == SCR_ATTR:
            self.scr_attr = value & 0xFF
        elif addr == UART:
            self.uart_out.append(value & 0xFF)
        # SD_ERROR / UART_STATUS / ID / KB_STATUS: read-only, ignore

    bus_read, bus_write = read, write
