#!/usr/bin/env node
// Headless test of the web IDE assembler + simulator against the
// canonical encoding/semantics (tools/f00_golden.py). Extracts the
// script from web-ide/f00-web-ide.html, stubs the DOM bits the
// simulator touches, assembles and runs the example programs plus
// directed encoding checks. Run: node tools/test_web_ide.js
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(root, 'web-ide', 'f00-web-ide.html'), 'utf8');
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
const src = scripts.sort((a, b) => b.length - a.length)[0];

// DOM stubs: only uartOutput is touched by the simulator.
global.document = {
  getElementById: () => ({ textContent: '', scrollTop: 0, scrollHeight: 0,
                           value: '', addEventListener: () => {} }),
  addEventListener: () => {},
};
global.window = { addEventListener: () => {} };
global.localStorage = { getItem: () => null, setItem: () => {} };

// Evaluate only up to the global instances (skip UI wiring below).
const cut = src.indexOf('// Global instances');
eval(src.slice(0, cut) + '\nglobal.__F00Assembler = F00Assembler;' +
     '\nglobal.__F00Simulator = F00Simulator; global.__OPCODES = OPCODES;' +
     '\nglobal.__DOS_IMAGE = DOS_IMAGE;' +
     '\nglobal.__textToScancodes = textToScancodes;' +
     '\nglobal.__AySound = AySound;');

let fails = 0;
function check(cond, msg) {
  if (!cond) { console.log('FAIL:', msg); fails++; }
  else console.log('PASS:', msg);
}

function runProgram(source, maxSteps = 100000) {
  const asm = new global.__F00Assembler();
  const res = asm.assemble(source);
  if (!res.success) throw new Error('assembly failed: ' + res.errors.join('; '));
  const sim = new global.__F00Simulator();
  sim.loadRom(res.rom, res.ram);
  let steps = 0;
  while (steps < maxSteps) {
    const instr = sim.rom[sim.pc];
    if ((instr >> 10) === global.__OPCODES.JUMPRIMM && (instr & 0x3FF) === 0) break;
    if (!sim.step()) break;
    steps++;
  }
  return { sim, res, steps };
}

// Encoding spot checks (canonical 6-bit opcode in bits 15..10)
{
  const asm = new global.__F00Assembler();
  const res = asm.assemble(
    'MOVE R4,R6\nAND R5,R6\nLOADIMM R1,0x1234\nSUPERSWAP SR1,R5\n' +
    'SYSCALL\nLOOP: JUMPRIMM LOOP\n');
  check(res.success, 'encoding program assembles');
  check(res.rom[0] === ((2 << 10) | (4 << 5) | 6), 'MOVE encoding');
  check(res.rom[1] === ((33 << 10) | (5 << 5) | 6), 'AND encoding (opcode>15)');
  check(res.rom[2] === ((16 << 10) | (1 << 5)) && res.rom[3] === 0x1234,
        'LOADIMM encoding + immediate word');
  check(res.rom[4] === ((32 << 10) | (1 << 5) | 5), 'SUPERSWAP encoding');
  check(res.rom[5] === (48 << 10), 'SYSCALL encoding');
  check(res.rom[6] === (6 << 10), 'JUMPRIMM label offset 0 (self)');
}

// Example programs: UART output must match the golden model.
const expected = {
  'hello-world': 'Hello World!\nDone!\n',
  'arithmetic-test': 'Arith: + - & | ~ <> OK\nZ J\n',
  'memory-test': 'Mem: OK\n',
  'fibonacci': 'Fib: 0 1 1 2 3 5 8 \nDone\n',
};
for (const [name, uart] of Object.entries(expected)) {
  const source = fs.readFileSync(path.join(root, 'examples', name + '.f00'), 'utf8');
  const { sim, steps } = runProgram(source);
  check(sim.output === uart,
        `${name} UART ${JSON.stringify(sim.output)} (${steps} steps)`);
}

// Directed semantics: syscall trap + return, MMU user mode.
{
  const { sim } = runProgram(`
        LOADIMM R1,0x8000
        SUPERSWAP SR1,R1
        LOADIMM R1,HANDLER
        SUPERSWAP SR2,R1
        LOADIMM R5,7
        SYSCALL
        LOADIMM R6,99
HALT:   JUMPRIMM HALT
HANDLER:
        LOADIMM R7,0x8000
        LOAD R7,R8
        LOADIMM R9,1
        ADD R9,R5
        JUMPABS R8
  `);
  check(sim.registers[5] === 8 && sim.registers[6] === 99,
        'SYSCALL trap/return semantics');
}
{
  const { sim } = runProgram(`
        LOADIMM R1,0x8000
        SUPERSWAP SR1,R1
        LOADIMM R1,HANDLER
        SUPERSWAP SR2,R1
        LOADIMM R1,0x100
        SUPERSWAP SR3,R1
        LOADIMM R1,0x8000
        SUPERSWAP SR4,R1
        LOADIMM R1,0x000
        SUPERSWAP SR3,R1
        LOADIMM R1,0xC040
        SUPERSWAP SR4,R1
        LOADIMM R1,0
        SUPERSWAP SR0,R1
        LOADIMM R2,0x1234
        LOADIMM R3,0x0010
        STORE R2,R3
        LOAD R3,R4
        SUPERSWAP SR1,R5
        LOADIMM R6,0xBAD
HALT:   JUMPRIMM HALT
HANDLER:
        LOADIMM R7,0x600D
        JUMPRIMM HALT
  `);
  check(sim.registers[4] === 0x1234 && sim.ram[0x4010] === 0x1234 &&
        sim.registers[7] === 0x600D,
        'MMU translation + user SUPERSWAP trap');
}

// Instruction test suite: same programs + expected state as GHDL.
{
  const suiteDir = path.join(root, 'tests', 'instruction');
  const expected = JSON.parse(
    fs.readFileSync(path.join(suiteDir, 'expected.json'), 'utf8'));
  for (const [name, exp] of Object.entries(expected)) {
    const source = fs.readFileSync(path.join(suiteDir, name + '.f00'), 'utf8');
    const asm = new global.__F00Assembler();
    const res = asm.assemble(source);
    if (!res.success) { check(false, `suite-${name} assembles`); continue; }
    if (exp.imem_patch) {
      for (const [addr, word] of Object.entries(exp.imem_patch)) {
        res.rom[parseInt(addr)] = word;
      }
    }
    const sim = new global.__F00Simulator();
    sim.loadRom(res.rom, res.ram);
    let steps = 0;
    while (steps < 100000) {
      if (exp.irq_after_steps !== null && steps === exp.irq_after_steps) {
        sim.irq = true;
      }
      const instr = sim.rom[sim.pc];
      if ((instr >> 10) === global.__OPCODES.JUMPRIMM && (instr & 0x3FF) === 0) break;
      if (!sim.step()) break;
      steps++;
    }
    const regsOk = sim.registers.every((r, i) => r === exp.regs[i]);
    const dmemOk = Object.entries(exp.dmem_nonzero)
      .every(([a, w]) => sim.ram[parseInt(a)] === w);
    check(regsOk && dmemOk && sim.pc === exp.pc && sim.usr === exp.usr &&
          sim.sr[0] === exp.sr0 && sim.output === exp.uart,
          `suite-${name} (${steps} steps)`);
  }
}

// Program library: every manifest test in the simulator (unified
// memory, UART input), exact output match.
{
  const manifest = JSON.parse(fs.readFileSync(
    path.join(root, 'programs', 'manifest.json'), 'utf8'));
  for (const prog of manifest.programs) {
    const source = fs.readFileSync(
      path.join(root, prog.source), 'utf8');
    for (const test of prog.tests) {
      const asm = new global.__F00Assembler();
      const res = asm.assemble(source);
      const sim = new global.__F00Simulator();
      sim.loadRom(res.rom, res.ram);
      sim.inputBuffer = [...test.input].map(c => c.charCodeAt(0));
      let steps = 0;
      while (steps < 200000) {
        const instr = sim.rom[sim.pc];
        if ((instr >> 10) === global.__OPCODES.JUMPRIMM &&
            (instr & 0x3FF) === 0) break;
        if (!sim.step()) break;
        steps++;
      }
      check(sim.output === test.expected_output,
            `program-${prog.name}/${test.name} (${steps} steps)`);
    }
  }
}

// DOS system: MMIO contract spot checks, then boot the embedded
// disk through the boot ROM and drive DOS with PS/2 scancodes:
// DIR, RUN HANGMAN, guess XAPLE, expect YOU WIN.  Chunked stepping,
// injecting each command only after its prompt appears.
{
  const sim = new global.__F00Simulator();
  check(sim.readDataMem(0x7FF7) === 0xF001, 'MMIO ID = 0xF001');
  check(sim.readDataMem(0x7FFB) === 1, 'SCR_CTRL reads screen present');
  check(sim.readDataMem(0x7FFE) === 0x07, 'SCR_ATTR default 0x07');
  // Screen putc / cursor / attr / scroll / clear
  sim.writeDataMem(0x7FFE, 0x1F);
  for (const ch of 'HI\n') sim.writeDataMem(0x7FF9, ch.charCodeAt(0));
  check(sim.screenLines()[0] === 'HI' && sim.screenAttrs[0] === 0x1F &&
        sim.readDataMem(0x7FFA) === 80, 'CONSOLE putc + attr + cursor');
  sim.writeDataMem(0x7FFB, 2);               // scroll up
  check(sim.screenLines()[0] === '' && sim.screenLines()[24] === '',
        'SCR_CTRL scroll');
  sim.writeDataMem(0x7FFB, 1);               // clear
  check(sim.cursor === 0 && sim.screenText().trim() === '',
        'SCR_CTRL clear');
  // Keyboard: raw pop, status, UK shift/caps console translation
  sim.injectScancodes([0x1C, 0xF0, 0x1C]);
  check((sim.readDataMem(0x7FFD) & 0xFF01) === 0x0301,
        'KB_STATUS ready + count');
  check(sim.readDataMem(0x7FFC) === 0x1C, 'KB_DATA pops scancode');
  sim.writeDataMem(0x7FFC, 0);               // clear queue
  check(sim.readDataMem(0x7FFC) === 0, 'KB_DATA write clears queue');
  sim.typeText('A"£');                       // shift paths, UK layout
  check([sim.readDataMem(0x7FF9), sim.readDataMem(0x7FF9),
         sim.readDataMem(0x7FF9)].join(',') === '65,34,163',
        'CONSOLE getc UK shift translation (A " pound)');
  sim.injectScancodes([0x58, 0xF0, 0x58]);   // Caps Lock on
  sim.typeText('a');
  check(sim.readDataMem(0x7FF9) === 65, 'CONSOLE getc caps lock');
  check(global.__textToScancodes('\n').join(',') === '90,240,90',
        'textToScancodes Enter make/break');
  // PSRAM bank window isolation
  sim.writeDataMem(0x7FF8, 0);
  sim.writeDataMem(0x8000, 0x1234);
  sim.writeDataMem(0x7FF8, 1);
  sim.writeDataMem(0x8000, 0x5678);
  sim.writeDataMem(0x7FF8, 0);
  check(sim.readDataMem(0x8000) === 0x1234 &&
        sim.readDataMem(0x7FF8) === 0, 'PSRAM banked window');
  // SD over the embedded disk: INIT/READ sector 0, BPB signature
  sim.bootDos();
  check(sim.pc === 0x6000 && sim.diskImage.length === 10 * 1024 * 1024,
        'bootDos loads boot ROM at 0x6000 + 10 MB disk');
  sim.writeDataMem(0x7FF1, 0);
  sim.writeDataMem(0x7FF2, 0);
  sim.writeDataMem(0x7FF0, 1);               // INIT
  check((sim.readDataMem(0x7FF0) & 0x09) === 0x09,
        'SD INIT ready + CCS');
  sim.writeDataMem(0x7FF0, 2);               // READ
  sim.writeDataMem(0x7FF3, 510);             // DATA_PTR
  check(sim.readDataMem(0x7FF4) === 0x55 &&
        sim.readDataMem(0x7FF4) === 0xAA &&
        sim.readDataMem(0x7FF3) === 0,
        'SD DATA_BYTE sector 0 signature + pointer wrap');
  check(global.__DOS_IMAGE.sectors.length > 0 &&
        global.__DOS_IMAGE.bootWords.length > 0,
        'embedded DOS image present');
}
{
  const sim = new global.__F00Simulator();
  sim.bootDos();
  let halted = false;
  // Step in chunks until predicate(screenText) or halt/limit.
  // minChunks forces stepping first (the A> prompt is already on
  // screen before a typed command is processed).
  function runUntil(pred, label, maxChunks = 200, minChunks = 0) {
    for (let chunk = 0; chunk < maxChunks; chunk++) {
      if (chunk >= minChunks && pred(sim.screenText())) return true;
      for (let i = 0; i < 100000; i++) {
        const instr = sim.rom[sim.pc];
        if ((instr >> 10) === global.__OPCODES.JUMPRIMM &&
            (instr & 0x3FF) === 0) { halted = true; return false; }
        if (!sim.step()) { halted = true; return false; }
      }
    }
    console.log(`DOS screen at timeout (${label}):\n${sim.screenText()}`);
    return pred(sim.screenText());
  }
  const atPrompt = (text) => text.trimEnd().endsWith('A>');
  check(runUntil(atPrompt, 'boot') && !halted, 'DOS boots to A> prompt');
  check(sim.screenText().includes('F00 DOS 1.0'), 'DOS banner on screen');

  sim.typeText('DIR\n');
  check(runUntil(atPrompt, 'DIR', 200, 1), 'DIR returns to prompt');
  // DIR now lists 26 files and scrolls: the top entries
  // (DOS.SYS, HANGMAN) have scrolled off, which is itself the
  // scroll regression check; later entries must be visible.
  check(sim.screenText().includes('GALAXIAN') &&
        sim.screenText().includes('WORDPRO') &&
        sim.screenText().includes('README'),
        'DIR scrolls and lists GALAXIAN/WORDPRO/README');
  // DIR size regression (Jeff, 18 Dec 2026): ceil(bytes/1024)K
  // like DOS; size>>10 showed programs under 1 KB as 0K.
  check(/GALAXIAN\s+F00\s+8K/.test(sim.screenText()) &&
        /README\s+TXT\s+1K/.test(sim.screenText()) &&
        !/\s0K/.test(sim.screenText()),
        'DIR sizes ceil to K (GALAXIAN 7912->8K, README->1K)');

  sim.typeText('RUN HANGMAN\n');
  check(runUntil((t) => t.includes('GUESS:'), 'hangman start'),
        'HANGMAN starts and prompts GUESS:');
  sim.typeText('XAPLE');
  check(runUntil((t) => t.includes('YOU WIN'), 'hangman win'),
        'HANGMAN XAPLE wins (YOU WIN on screen)');
  check(runUntil(atPrompt, 'back to DOS', 200, 1),
        'returns to A> after HANGMAN');

  // Scroll regression (Jeff, 18 Dec 2026): fill past 25 rows with
  // repeated DIR; screen must scroll, latest prompt on last row,
  // banner long gone, cursor on row 24.
  for (let k = 0; k < 5; k++) {
    sim.typeText('DIR\n');
    check(runUntil(atPrompt, 'DIR scroll ' + k, 200, 1),
          'DIR ' + k + ' returns to prompt while scrolling');
  }
  const lines = sim.screenLines();
  check(lines.length === 25 && lines[24] === 'A>' &&
        !sim.screenText().includes('F00 DOS 1.0') &&
        sim.cursor === 24 * 80 + 3,
        'screen scrolled: prompt on last row, banner scrolled off');
  // Presentation regression: renderer must not emit a trailing
  // newline after row 24 (26th blank line clipped the bottom row
  // under the status bar), and CSS must pin exactly 25 rows.
  // Game regression (Jeff, 18 Dec 2026: "in the game it wasn't
  // working"): GUESS with 15 wrong answers fills past 25 rows;
  // program output (R0 patched UART->CONSOLE by the DOS loader)
  // must scroll like DOS output, prompt visible on last row.
  sim.typeText('GUESS\n');
  check(runUntil((t) => t.includes('GUESS:'), 'guess start', 200, 1),
        'GUESS starts and prompts');
  for (let k = 0; k < 15; k++) {
    sim.typeText('50\n');
    runUntil((t) => t.trimEnd().endsWith('GUESS:'), 'guess turn', 200, 1);
  }
  const glines = sim.screenLines();
  check(glines[24] === 'GUESS:' && glines[23] === 'HIGH' &&
        !sim.screenText().includes('GUESS THE NUMBER'),
        'game output scrolled: prompt on last row, banner gone');
  check(html.includes('if (r < SCREEN_H - 1)') &&
        html.includes('height: calc(25 * 1.2em)'),
        'renderer/CSS: exactly 25 rows, no trailing newline');
}

// AY sound: register masking, tone frequency, envelope shapes,
// MMIO routing through the simulator (headless: no AudioContext).
{
  const ay = new global.__AySound();
  check(ay.read(7) === 0x3F, 'AY reset mixer all off');
  ay.write(1, 0xFF);
  check(ay.read(1) === 0x0F, 'AY R1 masked to 4 bits');
  ay.write(0, 240); ay.write(1, 0);
  check(Math.abs(ay.toneHz(0) - 439.45) < 0.1,
        'AY tone period 240 = 439.5 Hz');
  ay.write(11, 100); ay.write(12, 0);
  ay.envStart = 1000;
  ay.write(13, 0); ay.envStart = 1000;   // decay, hold 0
  check(ay.envLevelAt(1000) === 15, 'AY envelope decay starts 15');
  check(ay.envLevelAt(100000) === 0, 'AY envelope shape 0 ends 0');
  ay.write(13, 13); ay.envStart = 1000;  // attack, hold max
  check(ay.envLevelAt(100000) === 15, 'AY envelope shape 13 holds 15');
  const sim = new global.__F00Simulator();
  sim.writeDataMem(0x7FE0, 240);
  sim.writeDataMem(0x7FE7, 0x3E);
  check(sim.readDataMem(0x7FE7) === 0x3E, 'AY MMIO write/read');
  check(sim.ram[0x7FE0] === 0, 'AY MMIO does not land in RAM');
  sim.ay.ensureContext();   // no AudioContext in node: no throw
  check(!sim.ay.ctx, 'AY headless: no AudioContext, silent');
}

// Bitmap graphics: MMIO 0x7FD0-0x7FD7 through the simulator,
// mirroring tools/f00_system.py (224x160 4bpp, palette16 RGB444,
// framebuffer 8960 words, scroll wrap, frame per chunk).
{
  const sim = new global.__F00Simulator();
  check(sim.readDataMem(0x7FD0) === 0 && !sim.gfxEnabled,
        'GFX_CTRL reset: text mode');
  check(sim.gfxFb.length === 8960 && sim.gfxPalette.length === 16,
        'GFX framebuffer 8960 words, palette 16');
  sim.writeDataMem(0x7FD5, 10);              // scroll X
  sim.writeDataMem(0x7FD6, 20);              // scroll Y
  sim.writeDataMem(0x7FD0, 0b111);           // enable+clear+reset
  check(sim.gfxEnabled && sim.readDataMem(0x7FD0) === 1 &&
        sim.gfxScrollX === 0 && sim.gfxScrollY === 0 &&
        sim.screenDirty,
        'GFX_CTRL enable+clear+reset scroll, readback, dirty');
  // Packed pixels, nibble0 leftmost, addr auto-inc + wrap.
  sim.writeDataMem(0x7FD1, 0);
  sim.writeDataMem(0x7FD2, 0x3210);
  sim.writeDataMem(0x7FD2, 0x7654);
  check(sim.readDataMem(0x7FD1) === 2 &&
        [0,1,2,3,4,5,6,7].every((v, x) => sim.gfxPixel(x, 0) === v),
        'GFX_DATA packing nibble0 leftmost + addr auto-inc');
  sim.writeDataMem(0x7FD1, 0);
  check(sim.readDataMem(0x7FD2) === 0x3210 &&
        sim.readDataMem(0x7FD1) === 1,
        'GFX_DATA readback auto-increments addr');
  sim.writeDataMem(0x7FD1, 8959);
  sim.writeDataMem(0x7FD2, 0xF000);
  check(sim.readDataMem(0x7FD1) === 0 &&
        sim.gfxPixel(223, 159) === 0xF,
        'GFX addr wraps 8959 -> 0, corner pixel');
  check(sim.ram[0x7FD0] === 0 && sim.ram[0x7FD2] === 0,
        'GFX MMIO does not land in RAM');
  // Palette: VGA defaults, write auto-inc, read does not.
  check(sim.gfxPalette[6] === 0xA50 && sim.gfxPalette[15] === 0xFFF &&
        sim.gfxRgb(3, 0).join(',') === '0,170,170',
        'GFX default VGA palette RGB444');
  sim.writeDataMem(0x7FD3, 1);
  sim.writeDataMem(0x7FD4, 0x123);
  check(sim.readDataMem(0x7FD3) === 2 &&
        sim.gfxPalette[1] === 0x123 &&
        sim.gfxRgb(1, 0).join(',') === '17,34,51',
        'GFX_PAL_DATA write auto-increments index');
  sim.writeDataMem(0x7FD3, 15);
  check(sim.readDataMem(0x7FD4) === 0xFFF &&
        sim.readDataMem(0x7FD3) === 15,
        'GFX_PAL_DATA read does not auto-increment');
  // Scroll wrap (mod on write, display wraps).
  sim.writeDataMem(0x7FD0, 0b101);           // enable, reset scroll
  sim.writeDataMem(0x7FD1, 0);
  sim.writeDataMem(0x7FD2, 0x0001);          // (0,0) = 1
  sim.writeDataMem(0x7FD1, 8959);
  sim.writeDataMem(0x7FD2, 0x2000);          // (223,159) = 2
  sim.writeDataMem(0x7FD5, 224 + 223);
  sim.writeDataMem(0x7FD6, 160 + 159);
  check(sim.readDataMem(0x7FD5) === 223 &&
        sim.readDataMem(0x7FD6) === 159 &&
        sim.gfxPixel(0, 0) === 2 && sim.gfxPixel(1, 1) === 1,
        'GFX scroll mod 224/160 and display wrap');
  // Clear framebuffer, keeping enabled.
  sim.writeDataMem(0x7FD0, 0b011);
  check(sim.gfxEnabled && sim.gfxFb.every(w => w === 0),
        'GFX_CTRL clear framebuffer');
  // Frame counter: advances per chunk (gfxAdvanceFrame, called
  // by the DOS rAF loop), W clears.
  check(sim.readDataMem(0x7FD7) === 0, 'GFX_FRAME reset 0');
  sim.gfxAdvanceFrame();
  sim.gfxAdvanceFrame();
  check(sim.readDataMem(0x7FD7) === 2, 'GFX_FRAME advances per chunk');
  sim.writeDataMem(0x7FD7, 0);
  check(sim.readDataMem(0x7FD7) === 0, 'GFX_FRAME write clears');
  // Disable restores text mode state.
  sim.writeDataMem(0x7FD0, 0);
  check(!sim.gfxEnabled && sim.readDataMem(0x7FD0) === 0 &&
        sim.screenDirty, 'GFX_CTRL disable -> text mode, dirty');
  // Canvas overlay markup/CSS: inside the focusable dosScreen
  // div, pixelated, no pointer events (focus/typing preserved),
  // text in its own div so text rendering cannot wipe the canvas.
  check(html.includes('id="gfxCanvas" width="224" height="160"') &&
        html.includes('image-rendering: pixelated') &&
        html.includes('pointer-events: none') &&
        html.includes('id="dosText"') &&
        html.includes('textEl.innerHTML = html'),
        'GFX canvas overlay markup/CSS, dosText split');
}
{
  // Assembled program poking the bitmap registers (CPU LOAD/STORE
  // path, not just host writeDataMem).
  const { sim } = runProgram(`
        LOADIMM R1,0x7FD0
        LOADIMM R2,7
        STORE R2,R1
        LOADIMM R1,0x7FD1
        LOADIMM R2,0
        STORE R2,R1
        LOADIMM R1,0x7FD2
        LOADIMM R2,0x3210
        STORE R2,R1
        LOADIMM R1,0x7FD0
        LOAD R1,R3
HALT:   JUMPRIMM HALT
  `);
  check(sim.gfxEnabled && sim.registers[3] === 1 &&
        sim.gfxPixel(0, 0) === 0 && sim.gfxPixel(3, 0) === 3,
        'GFX assembled program enable + pixel + CTRL readback');
}

console.log(fails === 0 ? 'WEB IDE TESTS: ALL PASS'
                        : `WEB IDE TESTS: ${fails} FAILURES`);
process.exit(fails === 0 ? 0 : 1);
