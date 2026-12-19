#!/usr/bin/env python3
"""End-to-end tests for the f00 DOS application library.

Boots DOS in the system simulator and drives each app with
scripted PS/2 scancodes (typing, Ctrl combos, arrows), asserting
screen text and files written to the disk image.

Run: python3 tools/test_apps.py [TestClass.test_name]
"""
import os
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import f00fs  # noqa: E402
from f00_system import F00System  # noqa: E402

CTRL_CODES = {'a': 0x1C, 'b': 0x32, 'c': 0x21, 'e': 0x24, 'g': 0x34,
              'l': 0x4B, 'p': 0x4D, 'q': 0x15, 's': 0x1B,
              'k': 0x42, 'o': 0x44, 'u': 0x3C, 'w': 0x1D,
              'x': 0x22, 'y': 0x35}
ARROWS = {'up': 0x75, 'down': 0x72, 'right': 0x74, 'left': 0x6B,
          'home': 0x6C, 'end': 0x69, 'pgup': 0x7D, 'pgdn': 0x79,
          'del': 0x71}


class AppTest(unittest.TestCase):
    # Boot DOS once per class (simulator boot is ~1.7M steps);
    # each test must return to the A:\\> prompt and use unique
    # file names, as disk state persists within the class.
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.img = os.path.join(cls.tmp.name, 'disk.img')
        f00fs.make_boot_image(cls.img, 10 * 1024 * 1024)
        cls.sys = F00System(disk_path=cls.img)
        cls.sys.load_boot_rom(f00fs.boot_rom_words())
        for addr, word in f00fs.boot_rom_data().items():
            cls.sys.load_words(addr, [word])
        probe = cls('run')
        probe.run_to_prompt()

    @classmethod
    def tearDownClass(cls):
        cls.sys.close()
        cls.tmp.cleanup()

    def screen(self):
        return '\n'.join(self.sys.text())

    def run_to_prompt(self, chunks=700):
        for _ in range(chunks):
            result = self.sys.run(max_steps=20000)
            if result.reason == 'halt':
                return result
            lines = [line.rstrip() for line in
                     self.screen().split('\n') if line.strip()]
            if lines and re.match(r'^[AR]:\\[^>]*>$', lines[-1]):
                return result
        self.fail(f'no prompt; screen:\n{self.screen()}')

    def run_until(self, text, chunks=700):
        for _ in range(chunks):
            if text in self.screen():
                return
            self.sys.run(max_steps=20000)
        self.fail(f'{text!r} not on screen:\n{self.screen()}')

    def cmd(self, text):
        self.sys.type_text(text)
        return self.run_to_prompt()

    def type(self, text):
        self.sys.type_text(text)

    def ctrl(self, letter):
        code = CTRL_CODES[letter]
        self.sys.inject_scancodes(
            [0x14, code, 0xF0, code, 0xF0, 0x14])

    def arrow(self, name):
        code = ARROWS[name]
        self.sys.inject_scancodes([0xE0, code, 0xE0, 0xF0, code])

    def esc(self):
        self.sys.inject_scancodes([0x76, 0xF0, 0x76])

    def extract(self, name):
        return f00fs.extract_file(self.img, name)

    def add_file(self, name, data):
        f00fs.add_file(self.img, name, data)


class TestEdit(AppTest):
    def test_create_save_reopen(self):
        self.type('EDIT NOTE.TXT\n')
        self.run_until('EDIT')
        self.type('Hello f00\nSecond line')
        self.run_until('Second line')
        self.ctrl('o')                   # save
        self.run_until('Saved')
        self.ctrl('x')                   # exit (unmodified)
        self.run_to_prompt()
        self.assertEqual(self.extract('NOTE.TXT'),
                         b'Hello f00\nSecond line')
        # Reopen, append, save with prompt-free Ctrl-O, exit.
        self.type('EDIT NOTE.TXT\n')
        self.run_until('Second line')
        self.arrow('down')
        self.arrow('end')
        self.type('!')
        self.run_until('Second line!')
        self.ctrl('x')                   # modified: asks Y/N
        self.run_until('Save modified')
        self.type('y')
        self.run_to_prompt()
        self.assertEqual(self.extract('NOTE.TXT'),
                         b'Hello f00\nSecond line!')

    def test_search_and_cut(self):
        self.add_file('SEED.TXT', b'alpha\nbeta\ngamma\n')
        self.type('EDIT SEED.TXT\n')
        self.run_until('gamma')
        self.ctrl('w')
        self.run_until('Search:')
        self.type('beta\n')
        self.run_until('Found')
        self.ctrl('k')                   # cut beta line
        self.run_until('Line cut')
        self.ctrl('o')
        self.run_until('Saved')
        self.ctrl('x')
        self.run_to_prompt()
        self.assertEqual(self.extract('SEED.TXT'),
                         b'alpha\ngamma\n')



class TestVi(AppTest):
    def test_insert_write_quit(self):
        self.type('VI VNOTE.TXT\n')
        self.run_until('VI')
        self.type('iHello vi')
        self.run_until('Hello vi')
        self.esc()
        self.type(':wq\n')
        self.run_to_prompt()
        self.assertEqual(self.extract('VNOTE.TXT'), b'Hello vi')

    def test_dd_yy_p_search(self):
        self.add_file('VSEED.TXT', b'one\ntwo\nthree\n')
        self.type('VI VSEED.TXT\n')
        self.run_until('three')
        self.type('j')                   # down to two
        self.type('yy')                  # yank two
        self.type('p')                   # paste below -> two again
        self.run_until('two')
        self.type('k')                   # up
        self.type('dd')                  # delete a two line
        self.type('/three\n')
        self.run_until('Found')
        self.type(':wq\n')
        self.run_to_prompt()
        self.assertEqual(self.extract('VSEED.TXT'),
                         b'one\ntwo\nthree\n')



class TestCalc(AppTest):
    def test_formula_and_save(self):
        self.type('CALC\n')
        self.run_until('CALC')
        self.type('\n10\n')             # A1 = 10, move to A2
        self.run_until('10')
        self.type('\n20\n')             # A2 = 20, move to A3
        self.type('\n=SUM(A1:A2)\n')    # A3 formula
        self.run_until('30')
        self.arrow('up')
        self.run_until('=SUM(A1:A2)')
        self.ctrl('s')
        self.run_until('File name:')
        self.type('SHEET.CAL\n')
        self.run_until('Saved')
        self.ctrl('q')
        self.run_to_prompt()
        data = self.extract('SHEET.CAL')
        self.assertIn(b'A1 10', data)
        self.assertIn(b'A3 =SUM(A1:A2)', data)

    def test_lowercase_cell_refs(self):
        # SuperCalc-style: a1 is A1, function names too.
        self.type('CALC\n')
        self.run_until('CALC')
        self.type('\n40\n')             # A1 = 40, move to A2
        self.type('\n=a1+5\n')          # A2 lowercase ref
        self.run_until('45')
        self.type('\n=sum(a1:a2)\n')    # A3 lowercase function + range
        self.run_until('85')
        self.ctrl('q')
        self.run_to_prompt()



class TestWordPro(AppTest):
    def test_bold_save_print(self):
        self.type('WORDPRO DOC.TXT\n')
        self.run_until('WORDPRO')
        self.type('Hello ')
        self.ctrl('b')
        self.type('bold')
        self.ctrl('b')
        self.type(' world')
        self.run_until('world')
        self.ctrl('o')
        self.run_until('Saved')
        self.ctrl('p')
        self.run_until('Print to file:')
        self.type('DOC.PRN\n')
        self.run_until('Printed to file')
        self.ctrl('x')
        self.run_to_prompt()
        self.assertEqual(self.extract('DOC.TXT'),
                         b'Hello \x01bold\x01 world')
        prn = self.extract('DOC.PRN')
        self.assertIn(b'Hello bold world', prn)
        self.assertNotIn(b'\x01', prn)



class TestBasic(AppTest):
    def test_goto_gosub_loop(self):
        # Regression: 10 PRINT "hello" / 20 GOTO 10 printed
        # once, then spun - the run loop treated the GOTO
        # target line as leftover syntax and skipped it.
        # Bounded version: loop three times, GOSUB, GOTO over
        # the subroutine, and check each line ran once per pass.
        def count(word):
            return sum(1 for line in self.screen().split('\n')
                       if line.strip() == word)
        before = count('hello')
        self.type('BASIC\n')
        self.run_until('READY')
        # Pace the typing: the PS/2 queue drops scancodes if
        # too many lines are typed ahead of the interpreter.
        for line in ('10 A=A+1', '20 PRINT "hello"',
                     '30 IF A<3 THEN 10', '40 GOSUB 60',
                     '50 GOTO 80', '60 PRINT "sub"',
                     '70 RETURN', '80 PRINT "done"'):
            self.type(line + '\n')
            self.run_until(line)
        self.type('RUN\n')
        self.run_until('\ndone\n')
        self.assertEqual(count('hello'), before + 3)
        self.assertEqual(count('sub'), 1)
        # Also covers two missing-global bugs found with it:
        # expr() had no "global pc" (PRINT 5+1 printed 5) and
        # do_input() had no "global src" (INPUT parsed the
        # program text instead of the typed line).
        for line in ('NEW', '10 INPUT A', '20 PRINT A+1'):
            self.type(line + '\n')
            self.run_until(line)
        self.type('RUN\n')
        self.run_until('?')
        self.type('41\n')
        self.run_until('\n42\n')
        self.type('BYE\n')
        self.run_to_prompt()

    def test_program_run_save(self):
        self.type('BASIC\n')
        self.run_until('READY')
        self.type('10 FOR I=1 TO 3\n')
        self.type('20 PRINT I*I\n')
        self.type('30 NEXT I\n')
        self.type('RUN\n')
        self.run_until('9')
        self.type('SAVE "SQ.BAS"\n')
        self.run_until('SAVED')
        self.type('BYE\n')
        self.run_to_prompt()
        self.assertIn(b'10 FOR I=1 TO 3', self.extract('SQ.BAS'))



class TestForth(AppTest):
    def test_arithmetic_definition_loop(self):
        self.type('FORTH\n')
        self.run_until('F00 FORTH')
        self.type(': SQ DUP * ;\n')
        self.run_until('ok')
        self.type('7 SQ .\n')
        self.run_until('49')
        self.type('5 0 DO I . LOOP\n')
        self.run_until('4')
        self.type('BYE\n')
        self.run_to_prompt()



class TestEliza(AppTest):
    def test_doctor_conversation(self):
        # Keyword priority (mother over my), "*" capture with
        # pronoun reflection (my/me -> your/you), rotating
        # fallbacks, and the one-slot memory recall.
        self.type('ELIZA\n')
        self.run_until('How are you feeling today?')
        for line, reply in [
                ('I feel sad about work',
                 'How long have you felt sad about work?'),
                ('My mother worries me',
                 'Who else in your family comes to mind?'),
                ('I want my dog to like me',
                 'What would it mean to you if you got '
                 'your dog to like you?'),
                ('You are not listening to me',
                 'Does it please you to believe I am '
                 'not listening to you?'),
                ('I remember my childhood home',
                 'Do you often think of your childhood home?'),
                ('xyzzy plugh', 'Please go on.'),
                ('flibberty gibbet',
                 'I see. And what does that suggest to you?'),
                ('wibble wobble',
                 'Earlier you mentioned your childhood home.')]:
            self.type(line + '\n')
            self.run_until(reply)
        self.type('quit\n')
        self.run_until('Goodbye. It was nice talking with you.')
        self.run_to_prompt()


class TestAdvent(AppTest):
    def test_get_lamp_and_key(self):
        self.type('ADVENT\n')
        self.run_until('Colossal Cave')
        self.type('EAST\n')
        self.run_until('well house')
        self.type('TAKE LAMP\n')
        self.run_until('Taken')
        self.type('LIGHT LAMP\n')
        self.run_until('lamp is now on')
        self.type('WEST\n')
        self.type('WEST\n')
        self.run_until('open forest')
        self.type('TAKE KEY\n')
        self.run_until('Taken')
        self.type('QUIT\n')
        self.run_to_prompt()



class TestGames(AppTest):
    def test_trek_scan_quit(self):
        self.type('TREK\n')
        self.run_until('Stardate')
        self.type('SCA\n')
        self.run_until('Klingons')
        self.type('QUIT\n')
        self.run_to_prompt()

    def test_robots_move_quit(self):
        self.type('ROBOTS\n')
        self.run_until('ROBOTS')
        self.type('q')
        self.run_to_prompt()

    def test_snake_quit(self):
        self.type('SNAKE\n')
        self.run_until('SNAKE')
        self.arrow('down')
        self.type('q')
        self.run_to_prompt()

    def test_music_plays_and_stops(self):
        self.type('MUSIC\n')
        self.run_until('Ode to Joy')
        self.type('q')          # any key stops
        self.run_to_prompt()
        self.assertGreater(len(self.sys.ay_log), 10)
        self.assertEqual(self.sys.ay_regs[7], 0x3F)  # silenced

    def test_blocks_quit(self):
        self.type('BLOCKS\n')
        self.run_until('BLOCKS')
        self.arrow('left')
        self.arrow('up')
        self.type('q')
        self.run_to_prompt()

    def test_galaxian_play_quit(self):
        self.type('GALAXIAN\n')
        self.run_until('GALAXIAN')
        self.arrow('left')
        self.type(' ')
        self.run_until('score')
        self.type('q')
        self.run_to_prompt()

    def test_pacman_play_quit(self):
        self.type('PACMAN\n')
        self.run_until('PACMAN')
        self.arrow('up')
        self.run_until('lives', chunks=600)
        self.type('q')
        self.run_to_prompt(chunks=600)

    def test_gridfire_play_quit(self):
        self.type('GRIDFIRE\n')
        self.run_until('GRIDFIRE')
        self.arrow('left')
        self.type(' ')
        self.run_until('score')
        self.type('q')
        self.run_to_prompt()


    def run_gfx_until(self, chunks=600):
        for _ in range(chunks):
            if self.sys.gfx_enabled and any(self.sys.gfx_fb):
                return
            self.sys.run(max_steps=20000)
        self.fail('bitmap mode never drew')

    def test_kip_bitmap_play_quit(self):
        ay_before = len(self.sys.ay_log)
        self.type('KIP\n')
        self.run_gfx_until()
        self.type(' ')            # leave title
        self.arrow('right')
        for _ in range(30):
            self.sys.run(max_steps=20000)
        self.type(' ')            # jump
        for _ in range(30):
            self.sys.run(max_steps=20000)
        self.assertTrue(self.sys.gfx_enabled)
        self.assertTrue(any(self.sys.gfx_fb))
        self.type('q')
        self.run_to_prompt(chunks=600)
        self.assertFalse(self.sys.gfx_enabled)
        self.assertGreater(len(self.sys.ay_log), ay_before)

    def test_kip_smooth_scroll_camera(self):
        # Pixel-smooth camera: holding RIGHT, the hardware
        # scroll register must walk the sub-tile offset
        # (3px/frame mod 16) once the camera unclamps, instead
        # of staying 0 with 16px tile-step camera snaps.
        self.type('KIP\n')
        self.run_gfx_until()
        self.type(' ')            # leave title
        seen = []
        for chunk in range(240):
            self.arrow('right')
            if chunk % 9 == 0:
                self.type(' ')    # hop enemies/pits
            self.sys.run(max_steps=50000)
            if not seen or seen[-1] != self.sys.gfx_scroll_x:
                seen.append(self.sys.gfx_scroll_x)
            if len(set(seen) - {0}) >= 8:
                break
        nonzero = set(seen) - {0}
        self.assertGreaterEqual(
            len(nonzero), 8,
            f'scroll offsets seen: {seen}')
        # Consecutive offsets advance by the 3px/frame player
        # step (mod 16), apart from respawn resets to 0.
        steps = [(b - a) % 16 for a, b in zip(seen, seen[1:])
                 if b != 0]
        # Mostly the full 3px step; less when a wall/enemy
        # backs the player off.  Never a tile-size snap.
        self.assertTrue(
            steps and max(steps) <= 3 and
            steps.count(3) >= len(steps) // 2,
            f'scroll sequence: {seen}')
        self.type('q')
        self.run_to_prompt(chunks=600)
        self.assertFalse(self.sys.gfx_enabled)

    def test_june_bitmap_play_quit(self):
        ay_before = len(self.sys.ay_log)
        self.type('JUNE\n')
        self.run_gfx_until()
        self.type(' ')            # leave title
        self.arrow('right')
        for _ in range(30):
            self.sys.run(max_steps=20000)
        self.type(' ')            # throw knife
        for _ in range(30):
            self.sys.run(max_steps=20000)
        self.assertTrue(self.sys.gfx_enabled)
        self.assertTrue(any(self.sys.gfx_fb))
        self.type('q')
        self.run_to_prompt(chunks=600)
        self.assertFalse(self.sys.gfx_enabled)
        self.assertGreater(len(self.sys.ay_log), ay_before)


class TestUtils(AppTest):
    def test_grep_sort_wc(self):
        self.add_file('WORDS.TXT', b'banana\napple\nbanana split\n')
        self.cmd('GREP banana WORDS.TXT\n')
        self.assertIn('1: banana', self.screen())
        self.assertIn('3: banana split', self.screen())
        self.cmd('SORT WORDS.TXT SORTED.TXT\n')
        self.assertEqual(self.extract('SORTED.TXT'),
                         b'apple\nbanana\nbanana split\n')
        self.cmd('WC WORDS.TXT\n')
        self.assertIn('3 lines', self.screen())
        self.assertIn('4 words', self.screen())

    def test_cal_rpn_disasm(self):
        self.cmd('CAL 2026 12\n')
        self.assertIn('December 2026', self.screen())
        self.type('RPN\n')
        self.run_until('RPN calculator')
        self.type('3 4 + .\n')
        self.run_until('7')
        self.type('q\n')
        self.run_to_prompt()
        self.type('DISASM GAMES\\GUESS.F00\n')
        self.run_until('entry')
        self.type('q')
        self.run_to_prompt()

    def test_hex_edit(self):
        self.add_file('DATA.BIN', b'ABCD')
        self.type('HEX DATA.BIN\n')
        self.run_until('HEX')
        self.type('5a')
        self.ctrl('s')
        self.type('q')
        self.run_to_prompt()
        self.assertEqual(self.extract('DATA.BIN'), b'ZBCD')

    def test_term_exit(self):
        self.type('TERM\n')
        self.run_until('UART terminal')
        self.sys.inject_scancodes([0x14, 0x5B, 0xF0, 0x5B, 0xF0, 0x14])
        self.run_to_prompt()


if __name__ == '__main__':
    unittest.main(verbosity=2)
