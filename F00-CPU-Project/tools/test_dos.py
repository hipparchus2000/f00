#!/usr/bin/env python3
"""End-to-end DOS integration test (simulator-first system).

Builds a bootable 10 MB FAT16 image (DOS.SYS + program library),
boots it through the boot ROM in the system simulator, and drives
the DOS with scripted PS/2 scancodes: DIR, TYPE, hangman win from
A:, COPY to the RAM disk, hangman lose from R:, DEL, DIR, QUIT.
Screen text is asserted at each stage.

Run: python3 tools/test_dos.py
"""
import os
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
        self.assertIn('HANGMAN.F00', names)
        self.sys = F00System(disk_path=self.img)
        self.sys.load_boot_rom(f00fs.boot_rom_words())
        for addr, word in f00fs.boot_rom_data().items():
            self.sys.load_words(addr, [word])

    def tearDown(self):
        self.sys.close()
        self.tmp.cleanup()

    def screen(self):
        return '\n'.join(self.sys.text())

    def run_to_prompt(self, chunks=60):
        for _ in range(chunks):
            result = self.sys.run(max_steps=100000)
            if result.reason == 'halt':
                return result
            if self.screen().rstrip().endswith('A>'):
                return result
        self.fail(f'no prompt; screen:\n{self.screen()}')

    def cmd(self, text):
        self.sys.type_text(text)
        return self.run_to_prompt()

    def test_boot_dir_type_hangman_ramdisk_del_quit(self):
        self.run_to_prompt()
        self.assertIn('F00 DOS 1.0', self.screen())

        self.cmd('DIR\n')
        for name in ('HANGMAN', 'GUESS', 'WUMPUS', 'QUIZ', 'BANNER',
                     'MONITOR', 'README', 'DOS'):
            self.assertIn(name, self.screen())

        self.cmd('TYPE README.TXT\n')
        self.assertIn('F00 DOS DISK', self.screen())

        self.cmd('RUN HANGMAN\nXAPLE')
        self.assertIn('YOU WIN', self.screen())
        self.assertIn('WORD WAS APPLE', self.screen())

        self.cmd('COPY HANGMAN\n')
        self.cmd('DIR R:\n')
        self.assertIn('HANGMAN', self.screen())

        self.cmd('RUN R:HANGMAN\nBCDFGH')
        self.assertIn('YOU LOSE', self.screen())

        self.cmd('DEL QUIZ.F00\n')
        self.cmd('DIR\n')
        listing = self.screen().rsplit('A> DIR', 1)[-1]
        self.assertNotIn('QUIZ', listing)
        self.assertIn('HANGMAN', listing)

        self.sys.type_text('QUIT\n')
        result = self.run_to_prompt()
        self.assertEqual(result.reason, 'halt')
        self.assertIn('BYE', self.screen())

    def test_missing_file_and_bad_command(self):
        self.run_to_prompt()
        self.cmd('RUN NOSUCH\n')
        self.assertIn('NO FILE', self.screen())
        self.cmd('FROBNICATE\n')
        # Unknown bare name is treated as a program name.
        self.assertIn('NO FILE', self.screen())


if __name__ == '__main__':
    unittest.main(verbosity=2)
