#!/usr/bin/env python3
"""End-to-end DOS integration test (simulator-first system).

Builds a bootable 10 MB FAT16 image (DOS.SYS + shell overlays +
APPS/GAMES program library), boots it through the boot ROM in the
system simulator, and drives the DOS with scripted PS/2 scancodes:
DIR with [APPS]/[GAMES] and free-space footer, CD, TYPE, hangman
by bare name through PATH, COPY to the RAM disk, hangman from R:,
MD/COPY wildcards/DEL/RD, batch + AUTOEXEC, DATE/TIME/PATH/MEM,
QUIT.  Screen text is asserted at each stage.

Run: python3 tools/test_dos.py
"""
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import f00fs  # noqa: E402
from f00_system import F00System  # noqa: E402


class DosEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.img = os.path.join(self.tmp.name, 'disk.img')
        names = f00fs.make_boot_image(self.img, 10 * 1024 * 1024)
        self.assertIn('DOS.SYS', names)
        self.assertIn('COMMAND.F00', names)
        self.assertIn('GAMES/HANGMAN.F00', names)
        self.sys = F00System(disk_path=self.img)
        self.sys.load_boot_rom(f00fs.boot_rom_words())
        for addr, word in f00fs.boot_rom_data().items():
            self.sys.load_words(addr, [word])

    def tearDown(self):
        self.sys.close()
        self.tmp.cleanup()

    def screen(self):
        return '\n'.join(self.sys.text())

    def run_to_prompt(self, chunks=220):
        for _ in range(chunks):
            result = self.sys.run(max_steps=100000)
            if result.reason == 'halt':
                return result
            lines = [line.rstrip() for line in
                     self.screen().split('\n') if line.strip()]
            if lines and re.match(r'^[AR]:\\[^>]*>$', lines[-1]):
                return result
        self.fail(f'no prompt pc={self.sys.pc:#x} regs={self.sys.regs}; '
                  f'screen:\n{self.screen()}')

    def cmd(self, text):
        self.sys.type_text(text)
        return self.run_to_prompt()

    def test_boot_dir_type_hangman_ramdisk_del_quit(self):
        self.run_to_prompt()
        self.assertIn('F00 DOS 1.0', self.screen())
        self.assertIn('A:\\>', self.screen())

        self.cmd('DIR\n')
        for name in ('[APPS]', '[GAMES]', 'COMMAND.F00',
                     'README.TXT', 'bytes free'):
            self.assertIn(name, self.screen())

        self.cmd('CD GAMES\n')
        self.assertIn('A:\\GAMES>', self.screen())
        self.cmd('DIR\n')
        self.assertIn('HANGMAN.F00', self.screen())
        self.cmd('CD ..\n')
        self.assertIn('A:\\>', self.screen())

        self.cmd('TYPE README.TXT\n')
        self.assertIn('F00 DOS DISK', self.screen())

        # Bare name through PATH=\\APPS;\\GAMES, case-insensitive.
        self.cmd('hangman\nXAPLE')
        self.assertIn('YOU WIN', self.screen())
        self.assertIn('WORD WAS APPLE', self.screen())

        self.cmd('COPY GAMES\\HANGMAN.F00 R:\\\n')
        self.cmd('DIR R:\n')
        self.assertIn('HANGMAN', self.screen())

        self.cmd('RUN R:HANGMAN\nBCDFGH')
        self.assertIn('YOU LOSE', self.screen())

        self.cmd('MD WORK\n')
        self.cmd('COPY README.TXT WORK\n')
        self.cmd('DIR WORK\n')
        self.assertIn('README.TXT', self.screen())
        self.cmd('DEL WORK\\*.TXT\n')
        self.cmd('RD WORK\n')
        self.cmd('DIR\n')
        listing = self.screen().rsplit('DIR', 1)[-1]
        self.assertNotIn('[WORK]', listing)

        self.cmd('FREE\n')
        self.assertIn('bytes free', self.screen())
        self.cmd('MEM\n')
        self.assertIn('R: 4MB', self.screen())
        self.cmd('PATH\n')
        self.assertIn('APPS', self.screen())
        self.cmd('DATE 19/12/2026\n')
        self.cmd('DATE\n')
        self.assertIn('19/12/2026', self.screen())

        self.sys.type_text('QUIT\n')
        result = self.run_to_prompt()
        self.assertEqual(result.reason, 'halt')
        self.assertIn('BYE', self.screen())

    def test_batch_and_autoexec(self):
        # AUTOEXEC.BAT added before boot runs on first prompt;
        # TEST.BAT exercises %1/%2, GOTO label and ECHO OFF.
        f00fs.add_file(self.img, 'AUTOEXEC.BAT',
                       b'@ECHO OFF\r\nECHO AUTOEXEC RAN\r\n')
        f00fs.add_file(
            self.img, 'TEST.BAT',
            b'@ECHO OFF\r\nECHO HELLO %1\r\nGOTO SKIP\r\n'
            b'ECHO BAD\r\n:SKIP\r\nECHO DONE %2\r\n')
        self.run_to_prompt()
        self.assertIn('AUTOEXEC RAN', self.screen())
        self.cmd('TEST WORLD AGAIN\n')
        self.assertIn('HELLO WORLD', self.screen())
        self.assertIn('DONE AGAIN', self.screen())
        self.assertNotIn('BAD', self.screen().rsplit('TEST', 1)[-1])

    def test_dos_api(self):
        # A test program using the SYSCALL DOS API (R1=0xF001..):
        # getargs, write/read/delete file on R:, getkey with
        # Ctrl-O (15) and ArrowUp (256), exit with R1=0.
        def packed(label, text, addr):
            bs = list(text.encode()) + [0]
            if len(bs) % 2:
                bs.append(0)
            words = [bs[i] | bs[i + 1] << 8
                     for i in range(0, len(bs), 2)]
            lines = [f'CODEORG {addr}', f'{label}: WORD {words[0]}']
            lines += [f'        WORD {w}' for w in words[1:]]
            return '\n'.join(lines), addr + len(words)

        data, addr = ['DATAORG 4096'], 4096
        for label, text in (('S_ARGS', 'ARGS:'), ('S_NAME', 'R:API.TXT'),
                            ('S_DATA', 'HELLO API\n'), ('S_NL', '\n')):
            chunk, addr = packed(label, text, addr)
            data.append(chunk)
        data.append(f'CODEORG {addr}\nARGBUF: WORD 0')
        addr += 32
        data.append(f'CODEORG {addr}\nBUF: WORD 0')
        source = '\n'.join(data) + r'''
CODEORG 0
START:  LOADIMM R0,32767
        LOADIMM R10,S_ARGS
        LOADIMM R30,RET1
        JUMPRIMM PRINTS
RET1:   LOADIMM R1,0xF006
        LOADIMM R2,ARGBUF
        LOADIMM R3,32
        SYSCALL
        LOADIMM R10,ARGBUF
        LOADIMM R30,RET2
        JUMPRIMM PRINTS
RET2:   LOADIMM R10,S_NL
        LOADIMM R30,RET3
        JUMPRIMM PRINTS
RET3:   LOADIMM R1,0xF004
        LOADIMM R2,S_NAME
        LOADIMM R3,S_DATA
        LOADIMM R4,10
        SYSCALL
        LOADIMM R10,87
        STORE R10,R0
        LOADIMM R10,48
        ADD R1,R10
        STORE R10,R0
        LOADIMM R1,0xF003
        LOADIMM R2,S_NAME
        LOADIMM R3,BUF
        LOADIMM R4,64
        SYSCALL
        LOADIMM R10,82
        STORE R10,R0
        LOADIMM R30,RET4
        JUMPRIMM PRINTU
RET4:   LOADIMM R10,BUF
        LOADIMM R30,RET5
        JUMPRIMM PRINTS
RET5:   LOADIMM R1,0xF001
        SYSCALL
        LOADIMM R10,75
        STORE R10,R0
        LOADIMM R30,RET6
        JUMPRIMM PRINTU
RET6:   LOADIMM R1,0xF001
        SYSCALL
        LOADIMM R10,75
        STORE R10,R0
        LOADIMM R30,RET7
        JUMPRIMM PRINTU
RET7:   LOADIMM R1,0xF005
        LOADIMM R2,S_NAME
        SYSCALL
        LOADIMM R10,68
        STORE R10,R0
        LOADIMM R10,48
        ADD R1,R10
        STORE R10,R0
        LOADIMM R1,0xF003
        LOADIMM R2,S_NAME
        LOADIMM R3,BUF
        LOADIMM R4,64
        SYSCALL
        LOADIMM R10,0xFFFF
        SUB R1,R10
        JUMPRIMMZ API_OK
        LOADIMM R10,63
        STORE R10,R0
        JUMPRIMM HALT
API_OK: LOADIMM R10,69
        STORE R10,R0
HALT:   JUMPRIMM HALT
PRINTS: LOAD R10,R11
        MOVE R11,R12
        LOADIMM R26,255
        AND R26,R12
        LOADIMM R26,0
        SUB R12,R26
        JUMPRIMMZ PRINTS_DONE
        STORE R12,R0
        MOVE R11,R12
        SHIFTR R12,R12
        SHIFTR R12,R12
        SHIFTR R12,R12
        SHIFTR R12,R12
        SHIFTR R12,R12
        SHIFTR R12,R12
        SHIFTR R12,R12
        SHIFTR R12,R12
        LOADIMM R26,0
        SUB R12,R26
        JUMPRIMMZ PRINTS_DONE
        STORE R12,R0
        LOADIMM R26,1
        ADD R26,R10
        JUMPRIMM PRINTS
PRINTS_DONE:
        JUMPABS R30
PRINTU: MOVE R30,R28
        MOVE R1,R20
        LOADIMM R21,100
        LOADIMM R30,PU_RET1
        JUMPRIMM PU_DIGIT
PU_RET1: LOADIMM R21,10
        LOADIMM R30,PU_RET2
        JUMPRIMM PU_DIGIT
PU_RET2: LOADIMM R10,48
        ADD R20,R10
        STORE R10,R0
        LOADIMM R10,10
        STORE R10,R0
        JUMPABS R28
PU_DIGIT:
        LOADIMM R22,0
PU_SUB: MOVE R21,R26
        SUB R20,R26
        JUMPRIMMC PU_DONE
        MOVE R26,R20
        LOADIMM R26,1
        ADD R26,R22
        JUMPRIMM PU_SUB
PU_DONE:
        LOADIMM R26,0
        SUB R22,R26
        JUMPRIMMZ PU_SKIP
        LOADIMM R10,48
        ADD R22,R10
        STORE R10,R0
PU_SKIP:
        JUMPABS R30
'''
        blob = f00fs.build_program(source)
        f00fs.add_file(self.img, 'APITEST.F00', blob)
        self.run_to_prompt()
        self.sys.type_text('APITEST FOO BAR\n')
        # Ctrl-O, then ArrowUp.
        self.sys.inject_scancodes(
            [0x14, 0x44, 0xF0, 0x44, 0xF0, 0x14,
             0xE0, 0x75, 0xE0, 0xF0, 0x75])
        self.run_to_prompt()
        screen = self.screen()
        self.assertIn('ARGS:FOO BAR', screen)
        self.assertIn('W0R10\nHELLO API', screen)
        self.assertIn('K15', screen)
        self.assertIn('K256', screen)
        self.assertIn('D0E', screen)

    def test_missing_file_and_bad_command(self):
        self.run_to_prompt()
        self.cmd('RUN NOSUCH\n')
        self.assertIn('NO FILE', self.screen())
        self.cmd('FROBNICATE\n')
        # Unknown bare name is treated as a program name.
        self.assertIn('NO FILE', self.screen())


if __name__ == '__main__':
    unittest.main(verbosity=2)
