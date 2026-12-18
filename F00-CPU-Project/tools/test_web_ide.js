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
     '\nglobal.__F00Simulator = F00Simulator; global.__OPCODES = OPCODES;');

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

console.log(fails === 0 ? 'WEB IDE TESTS: ALL PASS'
                        : `WEB IDE TESTS: ${fails} FAILURES`);
process.exit(fails === 0 ? 0 : 1);
