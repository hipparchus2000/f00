#!/usr/bin/env python3
"""Tests for tools/f00_system.py + tools/f00fs.py + the golden-model
MMIO hook.  Run:  python3 tools/test_f00_system.py
(or python3 -m unittest tools.test_f00_system from the repo root
with tools/ on sys.path -- the direct path above is the contract.)

FAT16 readability is checked by re-parsing the image with raw
struct offsets in this file, independent of f00fs internals.
mtools/dosfstools are not assumed to exist.
"""
import os
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import f00fs                                    # noqa: E402
from f00_golden import F00, assemble            # noqa: E402
from f00_system import (                        # noqa: E402
    BANK, CONSOLE, GFX_ADDR, GFX_CTRL, GFX_DATA, GFX_DEFAULT_PALETTE,
    GFX_FB_WORDS, GFX_FRAME, GFX_PAL_DATA, GFX_PAL_IDX, GFX_SCROLL_X,
    GFX_SCROLL_Y, GFX_STEPS_PER_FRAME, KB_DATA, KB_STATUS, SCR_ATTR,
    SCR_CTRL, SCR_CURSOR, SD_CONTROL, SD_ERROR, SD_STATUS, UART,
    UART_STATUS, F00System, text_to_scancodes)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def program_source(name):
    with open(os.path.join(ROOT, 'programs', name + '.f00')) as f:
        return f.read()


class Fat16Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.img = os.path.join(self.tmp.name, 'disk.img')

    def tearDown(self):
        self.tmp.cleanup()

    def test_mkfs_10mb_geometry_independent_parse(self):
        info = f00fs.mkfs(self.img, 10 * 1024 * 1024)
        self.assertEqual(os.path.getsize(self.img), 10 * 1024 * 1024)
        with open(self.img, 'rb') as f:
            boot = f.read(512)
        self.assertEqual(boot[510:512], b'\x55\xaa')
        bps, = struct.unpack_from('<H', boot, 11)
        spc = boot[13]
        reserved, = struct.unpack_from('<H', boot, 14)
        nfats = boot[16]
        root_entries, = struct.unpack_from('<H', boot, 17)
        fat_sectors, = struct.unpack_from('<H', boot, 22)
        total16, = struct.unpack_from('<H', boot, 19)
        total32, = struct.unpack_from('<I', boot, 32)
        total32 = total16 or total32
        self.assertEqual((bps, reserved, nfats, root_entries),
                         (512, 1, 2, 512))
        self.assertEqual(boot[54:62], b'FAT16   ')
        root_sectors = root_entries * 32 // 512
        clusters = (total32 - reserved - nfats * fat_sectors
                    - root_sectors) // spc
        self.assertTrue(4085 <= clusters <= 65524, clusters)
        self.assertEqual(info['cluster_count'], clusters)
        # Both FATs start with media descriptor + EOC marker.
        with open(self.img, 'rb') as f:
            for i in range(2):
                f.seek((reserved + i * fat_sectors) * 512)
                self.assertEqual(struct.unpack('<HH', f.read(4)),
                                 (0xFFF8, 0xFFFF))

    def test_sparse_32gb_image_volume_capped_2gb(self):
        size = 32 * 1024 ** 3
        info = f00fs.mkfs(self.img, size)
        st = os.stat(self.img)
        self.assertEqual(st.st_size, size)               # logical
        self.assertLess(st.st_blocks * 512, 64 * 1024 * 1024,
                        'image is not sparse on this filesystem')
        self.assertLessEqual(info['volume_bytes'], 2_000_000_000)
        self.assertTrue(4085 <= info['cluster_count'] <= 65524)
        f00fs.add_file(self.img, 'HELLO.TXT', b'hello sparse disk')
        self.assertEqual(f00fs.extract_file(self.img, 'HELLO.TXT'),
                         b'hello sparse disk')

    def test_add_list_extract_delete_roundtrip(self):
        f00fs.mkfs(self.img, 10 * 1024 * 1024)
        big = bytes(i % 251 for i in range(100_000))     # many clusters
        f00fs.add_file(self.img, 'BIG.BIN', big)
        f00fs.add_file(self.img, 'EMPTY.TXT', b'')
        f00fs.add_file(self.img, 'small.txt', b'abc')    # case folded
        names = {e['name']: e['size'] for e in f00fs.list_files(self.img)}
        self.assertEqual(names, {'BIG.BIN': 100_000, 'EMPTY.TXT': 0,
                                 'SMALL.TXT': 3})
        self.assertEqual(f00fs.extract_file(self.img, 'BIG.BIN'), big)
        self.assertEqual(f00fs.extract_file(self.img, 'EMPTY.TXT'), b'')
        # Independent raw re-parse: find BIG.BIN in the root directory
        # and walk its FAT chain by hand.
        info = f00fs.info(self.img)
        with open(self.img, 'rb') as f:
            f.seek(info['first_root_sector'] * 512)
            root = f.read(512 * 32)
            entry = next(root[i:i + 32] for i in range(0, len(root), 32)
                         if root[i:i + 11] == b'BIG     BIN')
            first, = struct.unpack_from('<H', entry, 26)
            size, = struct.unpack_from('<I', entry, 28)
            f.seek(info['first_fat_sector'] * 512)
            fat = struct.unpack(
                f"<{info['fat_sectors'] * 256}H",
                f.read(info['fat_sectors'] * 512))
            data, cluster = bytearray(), first
            while cluster < 0xFFF8:
                off = (info['first_data_sector'] + (cluster - 2)
                       * info['sectors_per_cluster']) * 512
                f.seek(off)
                data += f.read(info['cluster_bytes'])
                cluster = fat[cluster]
        self.assertEqual(bytes(data[:size]), big)
        # Replace, then delete; freed space is reusable.
        f00fs.add_file(self.img, 'BIG.BIN', b'shorter')
        self.assertEqual(f00fs.extract_file(self.img, 'BIG.BIN'),
                         b'shorter')
        self.assertTrue(f00fs.delete_file(self.img, 'BIG.BIN'))
        self.assertFalse(f00fs.delete_file(self.img, 'BIG.BIN'))
        self.assertNotIn('BIG.BIN',
                         [e['name'] for e in f00fs.list_files(self.img)])
        with self.assertRaises(FileNotFoundError):
            f00fs.extract_file(self.img, 'BIG.BIN')
        with self.assertRaises(ValueError):
            f00fs.add_file(self.img, 'toolongname.txt', b'x')
        with self.assertRaises(ValueError):
            f00fs.add_file(self.img, 'BAD NAME.TXT', b'x')

    def test_both_fats_identical_after_writes(self):
        f00fs.mkfs(self.img, 10 * 1024 * 1024)
        f00fs.add_file(self.img, 'A.BIN', b'x' * 5000)
        info = f00fs.info(self.img)
        with open(self.img, 'rb') as f:
            fats = []
            for i in range(2):
                f.seek((info['first_fat_sector']
                        + i * info['fat_sectors']) * 512)
                fats.append(f.read(info['fat_sectors'] * 512))
        self.assertEqual(fats[0], fats[1])

    def test_program_build_hangman_and_monitor(self):
        blob = f00fs.build_program(program_source('hangman'))
        self.assertEqual(blob[:4], b'F00P')
        prog = f00fs.parse_program(blob)
        self.assertEqual(prog['entry'], 0x2000)
        self.assertEqual(prog['data_addr'], 0x3000)
        self.assertGreater(prog['code_words'], 0)
        self.assertGreater(prog['data_words'], 0)
        self.assertEqual(len(blob),
                         16 + (prog['code_words']
                               + prog['data_words']) * 2)
        self.assertIn(32761, prog['code'])       # R0 = CONSOLE
        self.assertNotIn(32767, prog['code'])    # not UART
        # SYSCALL opcode (48 << 10) present as the exit.
        self.assertIn(48 << 10, prog['code'])
        # Data image is the hangman strings, shifted to 0x3000.
        self.assertEqual(''.join(chr(w) for w in prog['data'][:7]),
                         'HANGMAN')

        mon = f00fs.parse_program(
            f00fs.build_program(program_source('monitor')))
        self.assertEqual(mon['entry'], 0x2000)
        self.assertIn(16384, mon['code'])        # load area 0x4000
        self.assertNotIn(8192, mon['code'])      # no stale 0x2000
        # Re-entry slot at 8208 = code offset 16: LOADIMM R0,32761.
        self.assertEqual(mon['code'][16], 16 << 10)   # LOADIMM R0
        self.assertEqual(mon['code'][17], 32761)

    def test_install_programs_and_cli(self):
        names = f00fs.install_programs(self.img)  # creates 10 MB image
        self.assertEqual(names[:5], ['COMMAND.F00', 'CMDIO.F00',
                                     'CMDUTIL.F00', 'CMDBAT.F00',
                                     'GAMES/HANGMAN.F00'])
        self.assertIn('APPS/EDIT.F00', names)
        self.assertIn('GAMES/KIP.F00', names)
        self.assertEqual(names[-1], 'README.TXT')
        root = [e['name'] for e in f00fs.list_files(self.img)]
        self.assertEqual(sorted(root),
                         sorted(['APPS', 'GAMES', 'COMMAND.F00',
                                 'CMDIO.F00', 'CMDUTIL.F00',
                                 'CMDBAT.F00', 'README.TXT']))
        apps = [e['name'] for e in f00fs.list_files(self.img, 'APPS')]
        games = [e['name'] for e in f00fs.list_files(self.img, 'GAMES')]
        self.assertIn('EDIT.F00', apps)
        self.assertIn('HANGMAN.F00', games)
        for name in names[:-1]:
            self.assertEqual(
                f00fs.parse_program(
                    f00fs.extract_file(self.img, name))['entry'],
                0x2000, name)
        self.assertIn(b'HANGMAN',
                      f00fs.extract_file(self.img, 'README.TXT'))
        # Subdirectory add/extract/delete by path.
        f00fs.mkdir(self.img, 'APPS/WORK')
        f00fs.add_file(self.img, 'APPS/WORK/NOTE.TXT', b'hello')
        self.assertEqual(
            f00fs.extract_file(self.img, 'apps\\work\\note.txt'),
            b'hello')
        self.assertTrue(f00fs.delete_file(self.img, 'APPS/WORK/NOTE.TXT'))
        # CLI smoke test.
        cli = [sys.executable, os.path.join(ROOT, 'tools', 'f00fs.py')]
        out = subprocess.run(cli + ['ls', self.img, 'GAMES'],
                             capture_output=True, text=True, check=True)
        self.assertIn('HANGMAN.F00', out.stdout)
        extracted = os.path.join(self.tmp.name, 'out.txt')
        subprocess.run(cli + ['extract', self.img, 'README.TXT',
                              extracted], check=True,
                       capture_output=True)
        with open(extracted, 'rb') as f:
            self.assertIn(b'F00 DOS', f.read())

class SystemTest(unittest.TestCase):
    def test_screen_putc_scroll_cursor_attr(self):
        with F00System() as s:
            for ch in 'HELLO\nWORLD\rXZ\bY':
                s.write(CONSOLE, ord(ch))
            lines = s.text()
            self.assertEqual(len(lines), 25)
            self.assertEqual(lines[0], 'HELLO')
            self.assertEqual(lines[1], 'XYRLD')   # \r, then \b overwrite
            # Attribute + cursor registers.
            s.write(SCR_ATTR, 0x1F)
            s.write(SCR_CURSOR, 80 + 5)
            s.write(CONSOLE, ord('Z'))
            self.assertEqual(s.cell(1, 5), ('Z', 0x1F))
            self.assertEqual(s.read(SCR_CURSOR), 86)
            self.assertEqual(s.read(SCR_ATTR), 0x1F)
            self.assertEqual(s.read(SCR_CTRL) & 1, 1)
            # Scroll: 26 numbered lines push line 0 off the top.
            s.write(SCR_CTRL, 1)                  # clear
            self.assertEqual(s.read(SCR_CURSOR), 0)
            for i in range(26):
                for ch in f'LINE{i:02d}\n':
                    s.write(CONSOLE, ord(ch))
            lines = [ln for ln in s.text() if ln]
            self.assertEqual(lines[0], 'LINE02')
            self.assertEqual(lines[-1], 'LINE25')
            s.write(SCR_CTRL, 2)                  # scroll up one
            self.assertEqual([ln for ln in s.text() if ln][0], 'LINE03')
            # Wrap at column 80.
            s.write(SCR_CTRL, 1)
            for ch in 'A' * 81:
                s.write(CONSOLE, ord(ch))
            self.assertEqual(s.text()[0], 'A' * 80)
            self.assertEqual(s.text()[1], 'A')

    def test_keyboard_scancodes_and_console_ascii(self):
        with F00System() as s:
            self.assertEqual(s.read(CONSOLE), 0)
            self.assertEqual(s.read(KB_STATUS), 0)
            s.inject_scancodes([0x1C, 0xF0, 0x1C])   # 'a' make/break
            self.assertEqual(s.read(KB_STATUS) & 1, 1)
            self.assertEqual(s.read(KB_STATUS) >> 8, 3)
            self.assertEqual(s.read(KB_DATA), 0x1C)   # raw pop
            s.write(KB_DATA, 0)                       # clear queue
            self.assertEqual(s.read(KB_DATA), 0)
            # UK layout incl. shift: A b ! " pound # ~ \ | @
            s.type_text('Ab!"£#~\\|@')
            got = ''.join(chr(s.read(CONSOLE)) for _ in range(10))
            self.assertEqual(got, 'Ab!"£#~\\|@')
            self.assertEqual(s.read(CONSOLE), 0)
            # Enter / backspace / tab translate to control codes.
            s.type_text('\n\b\t')
            self.assertEqual([s.read(CONSOLE) for _ in range(3)],
                             [10, 8, 9])
            # text_to_scancodes uses make/break with shift wrapping.
            self.assertEqual(text_to_scancodes('A'),
                             [0x12, 0x1C, 0xF0, 0x1C, 0xF0, 0x12])
            with self.assertRaises(ValueError):
                s.type_text('€')

    def test_sd_sector_read_write_via_assembled_program(self):
        src = """
        CODEORG 0
START:  LOADIMM R1,0x7FF0
        LOADIMM R2,1
        STORE R2,R1
        LOAD R1,R3
        LOADIMM R4,0x4100
        STORE R3,R4
        LOADIMM R5,0x7FF4
        LOADIMM R6,0x7FF3
        LOADIMM R2,0
        STORE R2,R6
        LOADIMM R10,0
FILL:   MOVE R10,R11
        LOADIMM R12,255
        AND R12,R11
        STORE R11,R5
        LOADIMM R12,1
        ADD R12,R10
        LOADIMM R12,512
        SUB R10,R12
        JUMPRIMMZ FILLED
        JUMPRIMM FILL
FILLED: LOADIMM R6,0x7FF1
        LOADIMM R2,200
        STORE R2,R6
        LOADIMM R6,0x7FF2
        LOADIMM R2,0
        STORE R2,R6
        LOADIMM R2,4
        STORE R2,R1
        LOAD R1,R3
        LOADIMM R4,0x4101
        STORE R3,R4
        LOADIMM R2,16
        STORE R2,R1
        LOADIMM R2,0xEE
        STORE R2,R5
        LOADIMM R2,2
        STORE R2,R1
        LOADIMM R2,16
        STORE R2,R1
        LOADIMM R10,0x4000
        LOADIMM R13,0
COPY:   LOAD R5,R14
        STORE R14,R10
        LOADIMM R12,1
        ADD R12,R10
        ADD R12,R13
        LOADIMM R12,32
        SUB R13,R12
        JUMPRIMMZ DONE
        JUMPRIMM COPY
DONE:   LOADIMM R6,0x7FF7
        LOAD R6,R15
        LOADIMM R4,0x4102
        STORE R15,R4
HALT:   JUMPRIMM HALT
"""
        with tempfile.TemporaryDirectory() as tmp:
            img = os.path.join(tmp, 'disk.img')
            f00fs.mkfs(img, 10 * 1024 * 1024)
            with F00System(disk_path=img) as s:
                # READ before INIT reports error 11 (not initialised).
                s.write(SD_CONTROL, 2)
                self.assertEqual(s.read(SD_ERROR) & 0xFF, 11)
                self.assertTrue(s.read(SD_STATUS) & 4)
                s.load_source(src)
                result = s.run(max_steps=100000)
                self.assertEqual(result.reason, 'halt')
                # Status after INIT/WRITE: ready + CCS, no error.
                for addr in (0x4100, 0x4101):
                    self.assertEqual(s.ram[addr] & 0b1111, 0b1001)
                self.assertEqual(s.ram[0x4102], 0xF001)   # ID register
                self.assertEqual([s.ram[0x4000 + i] for i in range(32)],
                                 list(range(32)))
                sector = s.disk.read_sector(200)
                self.assertEqual(sector, bytes(i % 256
                                               for i in range(512)))
                # Out-of-range LBA: error, ready survives.
                s.write(0x7FF1, 0xFFFF)
                s.write(0x7FF2, 0xFFFF)
                s.write(SD_CONTROL, 2)
                self.assertEqual(s.read(SD_ERROR) & 0xFF, 6)
                self.assertTrue(s.read(SD_STATUS) & 1)

    def test_psram_bank_window(self):
        with F00System() as s:
            s.write(BANK, 0)
            s.write(0x8000, 0xBEEF)
            s.write(0xBFFF, 0x1234)
            s.write(BANK, 1)
            self.assertEqual(s.read(BANK), 1)
            self.assertEqual(s.read(0x8000), 0)
            s.write(0x8000, 0xCAFE)
            s.write(BANK, 255)
            s.write(0x8000, 0x0D15)
            s.write(BANK, 0)
            self.assertEqual(s.read(0x8000), 0xBEEF)
            self.assertEqual(s.read(0xBFFF), 0x1234)
            s.write(BANK, 1)
            self.assertEqual(s.read(0x8000), 0xCAFE)
            # Word is little-endian in the bytearray.
            self.assertEqual(s.psram[16384 * 2:16384 * 2 + 2],
                             b'\xfe\xca')
            self.assertEqual(len(s.psram), 8 * 1024 * 1024)
            # MMIO/PSRAM writes do not leak into RAM.
            self.assertEqual(s.ram[0x8000], 0)

    def test_uart_still_works_and_status(self):
        src = """
        LOADIMM R0,32767
        LOADIMM R1,72
        STORE R1,R0
        LOADIMM R1,105
        STORE R1,R0
        LOAD R0,R2
        STORE R2,R0
HALT:   JUMPRIMM HALT
"""
        with F00System() as s:
            s.feed_uart('!')
            self.assertTrue(s.read(UART_STATUS) & 1)      # RX valid
            self.assertTrue(s.read(SD_STATUS) & 32)
            s.load_source(src)
            self.assertEqual(s.run().reason, 'halt')
            self.assertEqual(s.uart_text, 'Hi!')
            self.assertEqual(s.read(UART), 0)             # drained
            status = s.read(UART_STATUS)
            self.assertTrue(status & 4)                   # TX empty
            self.assertEqual(status >> 8, 0)              # none queued

    def test_boot_rom_and_dos_binary_helpers(self):
        src = """
        CODEORG 0x6000
        LOADIMM R0,0x7FF9
        LOADIMM R1,66
        STORE R1,R0
HALT:   JUMPRIMM HALT
"""
        imem, _dmem, _sym = assemble(src)
        with F00System() as s:
            s.load_boot_rom(imem)
            self.assertEqual(s.pc, 0x6000)
            self.assertEqual(s.run().reason, 'halt')
            self.assertEqual(s.text()[0], 'B')
        with F00System() as s:
            words = [imem[a] for a in range(0x6000, max(imem) + 1)]
            s.load_dos_binary(struct.pack(f'<{len(words)}H', *words))
            self.assertEqual(s.pc, 0)
            self.assertEqual(s.run().reason, 'halt')
            self.assertEqual(s.text()[0], 'B')

    def test_run_stop_conditions(self):
        with F00System() as s:
            s.load_source('LOOP: LOADIMM R1,1\nJUMPRIMM LOOP\n')
            self.assertEqual(s.run(max_steps=50).reason, 'step-limit')
            s.load_source('SYSCALL\nHALT: JUMPRIMM HALT\n')
            result = s.run(stop_on_syscall=True)
            self.assertEqual((result.reason, result.pc), ('syscall', 0))
            s.load_source('LOADIMM R1,1\nHALT: JUMPRIMM HALT\n')
            self.assertEqual(s.run(stop_pcs={2}).reason, 'stop-pc')

    def test_hangman_and_monitor_as_dos_programs(self):
        with F00System() as s:
            s.load_program(f00fs.build_program(
                program_source('hangman')))
            s.type_text('XAPLE')
            result = s.run(max_steps=500000, stop_on_syscall=True)
            self.assertEqual(result.reason, 'syscall')
            screen = '\n'.join(s.text())
            self.assertIn('YOU WIN', screen)
            self.assertIn('WORD WAS APPLE', screen)
        with F00System() as s:
            s.load_program(f00fs.build_program(
                program_source('monitor')))
            s.type_text('H\nQ\n')
            result = s.run(max_steps=500000, stop_on_syscall=True)
            self.assertEqual(result.reason, 'syscall')
            screen = '\n'.join(s.text())
            self.assertIn('F00 MONITOR', screen)
            self.assertIn('BYE', screen)
        # Every other library program, manifest input via keyboard,
        # expected output on screen, exit via SYSCALL.
        cases = {
            'guess': ('50\n30\n42\n', 'CORRECT'),
            'wumpus': ('RRSR', 'YOU SHOT THE WUMPUS - YOU WIN'),
            'quiz': ('12\n05\n42\n', 'SCORE 3/3'),
            'banner': ('', 'FFFFF  0000   0000'),
        }
        for name, (keys, expect) in cases.items():
            with F00System() as s:
                s.load_program(f00fs.build_program(program_source(name)))
                s.type_text(keys)
                result = s.run(max_steps=500000, stop_on_syscall=True)
                self.assertEqual(result.reason, 'syscall', name)
                self.assertIn(expect, '\n'.join(s.text()), name)


class GoldenRegressionTest(unittest.TestCase):
    def test_existing_uart_behaviour_unchanged(self):
        imem, dmem, _ = assemble("""
            LOADIMM R0,32767
            LOADIMM R1,65
            STORE R1,R0
            LOAD R0,R2
        HALT: JUMPRIMM HALT
        """)
        cpu = F00(imem, dmem)
        self.assertIsNone(cpu.mmio)
        cpu.uart_in = [66]
        cpu.run()
        self.assertEqual(cpu.uart_out, [65])
        self.assertEqual(cpu.regs[2], 66)
        self.assertIsNot(cpu.imem, cpu.dmem)      # Harvard default

    def test_unified_option_shares_memory(self):
        cpu = F00({0: 0x1234}, {0x100: 0x5678}, unified=True)
        self.assertIs(cpu.imem, cpu.dmem)
        self.assertEqual(cpu.dmem[0], 0x1234)
        self.assertEqual(cpu.imem[0x100], 0x5678)


class BitmapTest(unittest.TestCase):
    def test_ctrl_enable_clear_reset_scroll_readback(self):
        with F00System() as s:
            self.assertEqual(s.read(GFX_CTRL), 0)      # text mode
            self.assertFalse(s.gfx_enabled)
            s.write(GFX_DATA, 0xFFFF)                  # addr 0
            s.write(GFX_SCROLL_X, 10)
            s.write(GFX_SCROLL_Y, 20)
            # Enable + clear + reset scroll in one write.
            s.write(GFX_CTRL, 0b111)
            self.assertTrue(s.gfx_enabled)
            # bit0 enable, bit1 clear-busy always 0 (instant).
            self.assertEqual(s.read(GFX_CTRL), 0b01)
            self.assertEqual(s.gfx_fb, [0] * GFX_FB_WORDS)
            self.assertEqual((s.read(GFX_SCROLL_X),
                              s.read(GFX_SCROLL_Y)), (0, 0))
            # Clear/reset without bit0 disables (literal contract).
            s.write(GFX_CTRL, 0b110)
            self.assertEqual(s.read(GFX_CTRL), 0)
            # GFX writes do not land in RAM.
            self.assertEqual(s.ram[GFX_CTRL], 0)
            self.assertEqual(s.ram[GFX_DATA], 0)

    def test_write_read_pixels_packing_and_addr_wrap(self):
        with F00System() as s:
            self.assertEqual(GFX_FB_WORDS, 8960)
            self.assertEqual(len(s.gfx_fb), 8960)
            s.write(GFX_ADDR, 0)
            s.write(GFX_DATA, 0x3210)   # nibble0 leftmost: 0,1,2,3
            s.write(GFX_DATA, 0x7654)
            self.assertEqual(s.read(GFX_ADDR), 2)   # auto-inc
            self.assertEqual([s.gfx_pixel(x, 0) for x in range(8)],
                             [0, 1, 2, 3, 4, 5, 6, 7])
            # Read back through DATA, auto-incrementing.
            s.write(GFX_ADDR, 0)
            self.assertEqual(s.read(GFX_DATA), 0x3210)
            self.assertEqual(s.read(GFX_DATA), 0x7654)
            self.assertEqual(s.read(GFX_ADDR), 2)
            # Last word = bottom-right 4 pixels; addr wraps to 0.
            s.write(GFX_ADDR, 8959)
            s.write(GFX_DATA, 0xF000)
            self.assertEqual(s.read(GFX_ADDR), 0)
            self.assertEqual(s.gfx_pixel(223, 159), 0xF)
            self.assertEqual(s.gfx_pixel(220, 159), 0)
            # Out-of-range address write wraps modulo 8960.
            s.write(GFX_ADDR, 8960 + 5)
            self.assertEqual(s.read(GFX_ADDR), 5)
            with self.assertRaises(ValueError):
                s.gfx_pixel(224, 0)

    def test_palette_default_write_readback_autoinc(self):
        with F00System() as s:
            self.assertEqual(s.gfx_palette,
                             list(GFX_DEFAULT_PALETTE))
            # VGA defaults expanded: brown, bright white, blue.
            s.write(GFX_ADDR, 0)
            s.write(GFX_DATA, 0xF610)
            self.assertEqual(s.gfx_rgb(0, 0), (0, 0, 0))
            self.assertEqual(s.gfx_rgb(1, 0), (0, 0, 170))
            self.assertEqual(s.gfx_rgb(2, 0), (170, 85, 0))
            self.assertEqual(s.gfx_rgb(3, 0), (255, 255, 255))
            # Write two entries; index auto-increments on write.
            s.write(GFX_PAL_IDX, 1)
            s.write(GFX_PAL_DATA, 0x123)
            self.assertEqual(s.read(GFX_PAL_IDX), 2)
            s.write(GFX_PAL_DATA, 0x1ABC)      # masked to RGB444
            self.assertEqual(s.gfx_palette[1], 0x123)
            self.assertEqual(s.gfx_palette[2], 0xABC)
            self.assertEqual(s.gfx_rgb(1, 0), (17, 34, 51))
            # Read does not auto-increment; index wraps mod 16.
            s.write(GFX_PAL_IDX, 15)
            self.assertEqual(s.read(GFX_PAL_DATA), 0xFFF)
            self.assertEqual(s.read(GFX_PAL_IDX), 15)
            s.write(GFX_PAL_DATA, 0x000)
            self.assertEqual(s.read(GFX_PAL_IDX), 0)
            s.write(GFX_PAL_IDX, 0x1F)
            self.assertEqual(s.read(GFX_PAL_IDX), 15)

    def test_scroll_wrap(self):
        with F00System() as s:
            # Distinct pixels at (0,0) and the far corner.
            s.write(GFX_ADDR, 0)
            s.write(GFX_DATA, 0x0001)          # (0,0) = 1
            s.write(GFX_ADDR, 8959)
            s.write(GFX_DATA, 0x2000)          # (223,159) = 2
            s.write(GFX_SCROLL_X, 223)
            s.write(GFX_SCROLL_Y, 159)
            self.assertEqual(s.gfx_pixel(0, 0), 2)   # wrapped corner
            self.assertEqual(s.gfx_pixel(1, 1), 1)   # wraps to (0,0)
            # Scroll writes are taken modulo the dimension.
            s.write(GFX_SCROLL_X, 224 + 223)
            s.write(GFX_SCROLL_Y, 160 + 159)
            self.assertEqual((s.read(GFX_SCROLL_X),
                              s.read(GFX_SCROLL_Y)), (223, 159))
            # Reset-scroll bit, keeping bitmap enabled.
            s.write(GFX_CTRL, 0b101)
            self.assertEqual((s.gfx_scroll_x, s.gfx_scroll_y), (0, 0))
            self.assertEqual(s.gfx_pixel(0, 0), 1)

    def test_frame_advances_with_steps_and_clears(self):
        with F00System() as s:
            self.assertEqual(s.read(GFX_FRAME), 0)
            # Host-side reads alone do not advance it; executed
            # steps do, every GFX_STEPS_PER_FRAME (60 Hz at the
            # assumed 3M instructions/second).
            # Two-instruction loop (a bare self-jump is halt).
            s.load_source('LOOP: LOADIMM R1,1\nJUMPRIMM LOOP\n')
            s.run(max_steps=GFX_STEPS_PER_FRAME - 1)
            self.assertEqual(s.read(GFX_FRAME), 0)
            s.run(max_steps=1)
            self.assertEqual(s.read(GFX_FRAME), 1)
            s.write(GFX_FRAME, 0)              # W clears
            self.assertEqual(s.read(GFX_FRAME), 0)
            s.run(max_steps=GFX_STEPS_PER_FRAME)
            self.assertEqual(s.read(GFX_FRAME), 1)

    def test_assembled_program_vsync_poll_terminates(self):
        # The gfx_vsync shape: enable bitmap, wait for the frame
        # counter to change, read CTRL back.  Also proves CPU
        # LOAD/STORE reach 0x7FD0-0x7FD7 (not RAM).
        src = """
        LOADIMM R1,0x7FD0
        LOADIMM R2,7
        STORE R2,R1
        LOADIMM R1,0x7FD7
        LOAD R1,R2
WAIT:   LOAD R1,R3
        SUB R2,R3
        JUMPRIMMZ WAIT
        LOADIMM R1,0x7FD0
        LOAD R1,R4
HALT:   JUMPRIMM HALT
"""
        with F00System() as s:
            s.load_source(src)
            result = s.run(max_steps=GFX_STEPS_PER_FRAME * 3)
            self.assertEqual(result.reason, 'halt')
            self.assertTrue(s.gfx_enabled)
            self.assertEqual(s.regs[4], 1)     # CTRL readback
            self.assertNotEqual(s.regs[2], s.regs[3])

    def test_dump_ppm(self):
        with F00System() as s:
            s.write(GFX_ADDR, 0)
            s.write(GFX_DATA, 0x000F)          # (0,0) white
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, 'gfx.ppm')
                self.assertEqual(s.gfx_dump_ppm(path), path)
                with open(path, 'rb') as f:
                    data = f.read()
            header = b'P6\n224 160\n255\n'
            self.assertTrue(data.startswith(header))
            self.assertEqual(len(data),
                             len(header) + 224 * 160 * 3)
            self.assertEqual(data[len(header):len(header) + 3],
                             b'\xff\xff\xff')


class AySoundTest(unittest.TestCase):
    def test_register_masking_and_log(self):
        with F00System() as s:
            self.assertEqual(s.read(0x7FE7), 0x3F)   # reset: off
            s.write(0x7FE1, 0xFF)
            self.assertEqual(s.read(0x7FE1), 0x0F)
            s.write(0x7FE6, 0xFF)
            self.assertEqual(s.read(0x7FE6), 0x1F)
            s.write(0x7FE8, 0xFF)
            self.assertEqual(s.read(0x7FE8), 0x1F)
            self.assertEqual(len(s.ay_log), 3)
            # AY writes do not land in RAM
            self.assertEqual(s.ram[0x7FE1], 0)

    def test_tone_frequency(self):
        with F00System() as s:
            s.write(0x7FE0, 240)                     # period 240
            self.assertAlmostEqual(s.ay_tone_hz(0), 439.45, places=2)

    def test_render_tone_and_silence(self):
        with F00System() as s:
            s.write(0x7FE0, 240)
            s.write(0x7FE7, 0x3E)                    # tone A on
            s.write(0x7FE8, 15)
            samples = s.ay_render(4800)
            left = [a for a, _b in samples]
            self.assertGreater(max(left), 1000)
            self.assertLess(min(left), -1000)
            s.write(0x7FE7, 0x3F)
            s.write(0x7FE8, 0)
            tail = s.ay_render(48000)[-1]
            self.assertEqual(tail, (0, 0))           # DC settled

    def test_envelope_decay(self):
        with F00System() as s:
            s.write(0x7FE0, 240)
            s.write(0x7FE7, 0x3E)
            s.write(0x7FEB, 50)                      # EP = 50
            s.write(0x7FEC, 0)
            s.write(0x7FE8, 0x10)                    # envelope amp
            s.write(0x7FED, 0)                       # shape 0 decay
            early = max(abs(a) for a, _b in s.ay_render(2400))
            s.ay_render(48000)
            late = max(abs(a) for a, _b in s.ay_render(2400))
            self.assertGreater(early, 1000)
            self.assertLess(late, early // 4)

    def test_noise_render(self):
        with F00System() as s:
            s.write(0x7FE6, 4)                       # noise period
            s.write(0x7FE7, 0x37)                    # noise A on
            s.write(0x7FE8, 15)
            samples = s.ay_render(4800)
            left = [a for a, _b in samples]
            self.assertGreater(max(left) - min(left), 2000)


if __name__ == '__main__':
    unittest.main(verbosity=2)
