#!/usr/bin/env node
// Headless end-to-end test of F00 Unix in the web IDE simulator:
// boot the embedded kernel + V6 disk (tools/build_ide_unix.py),
// log in as root, and drive /bin/sh with PS/2 scancodes through
// a session covering ls, cat, redirection, pipes, mkdir/cd/pwd,
// ps and exit back to a fresh login: prompt.
//
// Same extraction approach as tools/test_web_ide.js: pull the
// script out of web-ide/f00-web-ide.html, stub the DOM bits the
// simulator touches, evaluate up to the global instances.
//
// Run: node tools/test_unix.js
// Until unix/kernel.f00 + unix/userbin/ land and
// tools/build_ide_unix.py has embedded them, this fails with a
// clear "kernel not embedded" message (after checking the disk
// image and bootUnix plumbing), not an obscure crash.
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const html = fs.readFileSync(
  path.join(root, 'web-ide', 'f00-web-ide.html'), 'utf8');
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)]
  .map(m => m[1]);
const src = scripts.sort((a, b) => b.length - a.length)[0];

global.document = {
  getElementById: () => ({ textContent: '', scrollTop: 0,
                           scrollHeight: 0, value: '',
                           addEventListener: () => {} }),
  addEventListener: () => {},
};
global.window = { addEventListener: () => {} };
global.localStorage = { getItem: () => null, setItem: () => {} };

const cut = src.indexOf('// Global instances');
eval(src.slice(0, cut) +
     '\nglobal.__F00Simulator = F00Simulator;' +
     '\nglobal.__OPCODES = OPCODES;' +
     '\nglobal.__UNIX_IMAGE = (typeof UNIX_IMAGE !== "undefined")' +
     ' ? UNIX_IMAGE : null;' +
     '\nglobal.__createUnixDiskImage =' +
     ' (typeof createUnixDiskImage !== "undefined")' +
     ' ? createUnixDiskImage : null;');

let fails = 0;
function check(cond, msg) {
  if (!cond) { console.log('FAIL:', msg); fails++; }
  else console.log('PASS:', msg);
  return cond;
}

// --- Embedded image / boot plumbing (works before kernel) -----
const img = global.__UNIX_IMAGE;
if (!check(img !== null,
           'UNIX_IMAGE section embedded (run ' +
           'tools/build_ide_unix.py)')) {
  console.log('UNIX TESTS: cannot continue without UNIX_IMAGE');
  process.exit(1);
}
check(img.diskSize === 1024 * 512 && img.sectors.length > 0,
      `embedded V6 disk: ${img.diskSize} bytes, ` +
      `${img.sectors.length} nonzero sectors`);
{
  const disk = global.__createUnixDiskImage();
  const u16 = (off) => disk[off] | (disk[off + 1] << 8);
  check(disk.length === 1024 * 512 &&
        u16(512) === 16 && u16(514) === 1024,
        'createUnixDiskImage: 512 KiB, superblock ' +
        's_isize=16 s_fsize=1024');
  const sim = new global.__F00Simulator();
  sim.bootUnix();
  check(sim.pc === 0 && sim.unixMode && !sim.dosMode &&
        sim.diskImage.length === 1024 * 512 &&
        (sim.sr[0] & 0x10) !== 0,
        'bootUnix: pc=0, supervisor, unixMode, fresh V6 disk');
  sim.bootDos();
  check(sim.dosMode && !sim.unixMode && sim.pc === 0x6000,
        'bootDos after bootUnix: dosMode, unixMode cleared');
}

if (img.kernelWords.length === 0) {
  console.log('FAIL: UNIX KERNEL NOT EMBEDDED YET: ' +
              'UNIX_IMAGE.kernelWords is empty. Build ' +
              'unix/kernel.f00 + unix/userbin/ (gen_kernel.py / ' +
              'gen_user.py), then run tools/build_ide_unix.py ' +
              'and rerun this test.');
  console.log('UNIX TESTS: 1 FAILURE (kernel not embedded)');
  process.exit(1);
}
console.log(`kernel embedded: ${img.kernelWords.length} code ` +
            `words, ${img.kernelData.length} data words`);

// --- Interactive session ---------------------------------------
const sim = new global.__F00Simulator();
sim.bootUnix();

// Output since a mark: the kernel mirrors console output to the
// UART (sim.output), which never scrolls away; fall back to the
// screen when a build does not mirror.
let mark = 0;
function outputSinceMark() {
  const delta = sim.output.slice(mark);
  return delta.length > 0 ? delta : sim.screenText();
}
function takeMark() { mark = sim.output.length; }

function dump(label) {
  console.log(`--- screen at ${label} ---\n${sim.screenText()}`);
  console.log(`--- UART tail at ${label} ---\n` +
              sim.output.slice(-2000));
}

// Step until predicate(outputSinceMark, screenText) holds, the
// CPU halts/freezes, or maxSteps is exhausted.  A supervisor
// self-jump is a kernel halt; user-mode loops are not (pc is
// virtual there), matching the IDE run loop.
function waitFor(pred, label, maxSteps = 20000000) {
  let steps = 0;
  while (steps < maxSteps) {
    if (pred(outputSinceMark(), sim.screenText())) return true;
    for (let i = 0; i < 50000 && steps < maxSteps; i++, steps++) {
      const instr = sim.rom[sim.pc];
      if ((sim.sr[0] & 0x10) &&
          (instr >> 10) === global.__OPCODES.JUMPRIMM &&
          (instr & 0x3FF) === 0) {
        console.log(`kernel halted (supervisor self-jump at ` +
                    `pc=${sim.pc}) waiting for ${label}`);
        dump(label);
        return false;
      }
      if (!sim.step()) {
        console.log(`CPU stopped (frozen/halted) waiting ` +
                    `for ${label}`);
        dump(label);
        return false;
      }
    }
    sim.gfxAdvanceFrame();   // ~60 Hz frame counter for sleepers
  }
  console.log(`timeout (${maxSteps} steps) waiting for ${label}`);
  dump(label);
  return pred(outputSinceMark(), sim.screenText());
}

// Step unconditionally (letting the shell echo a typed command
// and clear the old prompt off the last screen line).
function stepN(n) {
  for (let i = 0; i < n; i++) {
    if (!sim.step()) return false;
  }
  sim.gfxAdvanceFrame();
  return true;
}

const waitForText = (text, label, maxSteps) =>
  waitFor((out) => out.includes(text), label || JSON.stringify(text),
          maxSteps);

// Shell prompt: last non-empty screen line ends in # or $
// (root / ordinary user), optionally followed by a space.  The
// screen is used rather than the UART delta because the prompt
// may not end with a newline.
function atPrompt(_out, screen) {
  const lines = screen.split('\n').filter(l => l.trim() !== '');
  return lines.length > 0 && /[#$] ?$/.test(lines[lines.length - 1]);
}
const waitForPrompt = (label) => waitFor(atPrompt, label);

// Type a command, wait for the next prompt, return its output
// (UART delta where available, else the screen).  Aborts the
// session on timeout/halt so failures stay readable.
function command(cmd) {
  takeMark();
  sim.typeText(cmd + '\n');
  // The old prompt is still on screen until the shell echoes/
  // processes the command, so step a bounded chunk first
  // before accepting a prompt as the new one.
  stepN(200000);
  if (!waitForPrompt(`prompt after ${JSON.stringify(cmd)}`)) {
    throw new Error(`no prompt after ${JSON.stringify(cmd)}`);
  }
  return outputSinceMark();
}

// Output lines excluding the echoed command line itself.
function outputLines(cmd, out) {
  return out.split('\n')
    .map(l => l.replace(/\r$/, ''))
    .filter(l => l.trim() !== '' && !l.includes(cmd) &&
                 !/[#$] ?$/.test(l.trim()));
}

try {
  takeMark();
  check(waitForText('login:', 'login: prompt after boot'),
        'boots to login: prompt');
  check(outputSinceMark().includes('F00 Unix') ||
        sim.screenText().includes('F00 Unix'),
        '/etc/motd printed before login');

  takeMark();
  sim.typeText('root\n');
  stepN(200000);
  check(waitForPrompt('shell prompt after root login'),
        'root login reaches shell prompt');

  let out = command('ls /');
  check(['bin', 'dev', 'etc', 'home', 'tmp', 'usr']
          .every(name => out.includes(name)),
        'ls / lists bin dev etc home tmp usr');

  out = command('cat /etc/motd');
  check(out.includes('F00 Unix'), 'cat /etc/motd prints motd');

  command('echo hello > /tmp/x');
  out = command('cat /tmp/x');
  check(outputLines('cat /tmp/x', out)
          .some(l => l.trim() === 'hello'),
        'echo hello > /tmp/x then cat /tmp/x prints hello');

  out = command('ls /bin | wc');
  const counts = outputLines('ls /bin | wc', out)
    .join(' ').match(/\d+/g);
  check(counts !== null && counts.some(n => parseInt(n, 10) > 0),
        `ls /bin | wc prints a positive count (${out.trim()})`);

  command('mkdir /tmp/d');
  command('cd /tmp/d');
  out = command('pwd');
  check(out.includes('/tmp/d'),
        'mkdir /tmp/d, cd /tmp/d, pwd prints /tmp/d');

  out = command('ps');
  check(/init|sh/.test(out),
        'ps lists init/sh processes');

  takeMark();
  sim.typeText('exit\n');
  check(waitForText('login:', 'login: prompt after exit'),
        'exit returns to login: prompt');

  takeMark();
  sim.typeText('root\n');
  stepN(200000);
  check(waitForPrompt('shell prompt after second login'),
        'second root login reaches shell prompt');
  out = command('echo back');
  check(outputLines('echo back', out)
          .some(l => l.trim() === 'back'),
        'shell works after second login (echo back)');
} catch (e) {
  check(false, `session aborted: ${e.message}`);
  dump('abort');
}

console.log(fails === 0 ? 'UNIX TESTS: ALL PASS'
                        : `UNIX TESTS: ${fails} FAILURES`);
process.exit(fails === 0 ? 0 : 1);
