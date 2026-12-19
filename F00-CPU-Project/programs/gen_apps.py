#!/usr/bin/env python3
"""Generate the f00 DOS application library (EDIT, VI, CALC, ...).

Each app is written below in a small Python subset, compiled to
stack bytecode, and emitted as a checked-in programs/<name>.f00
assembly source: a shared native bytecode VM runtime (generated
assembly, same in every app) plus the app bytecode and data in
the data segment.  The .f00 sources assemble with the project
assembler, run standalone on the UART console, and are
transformed by tools/f00fs.py for DOS (code 0x2000, data 0x3000,
R0=CONSOLE).  Bytecode operands are offsets, never absolute
addresses, so the transform cannot break them.

Language subset: module globals (`x = 0`, `buf = bytearray(N)`
packed-byte buffer, `arr = [0]*N` word array, `s = "text"`
packed string), functions with params/locals/recursion, if /
while / for-in-range, break/continue/return, arithmetic and
signed comparisons, subscript byte/word access, string literals
(packed, NUL-terminated), ord()/chr(), and the builtins in
BUILTINS below.  Values are 16-bit; division/modulo are signed
truncating.  Regenerate with:  python3 programs/gen_apps.py

Bitmap graphics builtins (gfx_*) drive the 224x160 4bpp
palette-16 framebuffer at MMIO 0x7FD0-0x7FD7; see the handler
comments below and programs/README.md.  Their opcodes are
appended after the original set and their native handlers are
only emitted into apps that call them, so non-graphics apps
are unchanged.
"""
import ast
import os
import sys

# ------------------------------------------------------------------
# Bytecode opcodes.  Handler table order must match VM_RUNTIME.
OPS = [
    'EXIT', 'PUSH8', 'PUSH16', 'PUSH0', 'LOADG', 'STOREG',
    'LOADL', 'STOREL', 'ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'AND',
    'OR', 'XOR', 'SHL', 'SHR', 'NEG', 'NOT', 'LNOT', 'EQ', 'NE',
    'LT', 'LE', 'GT', 'GE', 'JMP', 'JZ', 'JNZ', 'CALL', 'RET',
    'POP', 'DUP', 'SWAP', 'LOADB', 'STOREB', 'LOADW', 'STOREW',
    'PEEK', 'POKE', 'PUTC', 'PUTS', 'PUTSN', 'PUTN', 'PUTU',
    'PUTX', 'GETKEY', 'GETKEY_NB', 'CLS', 'CURSOR', 'ATTR',
    'FREAD', 'FWRITE', 'FDEL', 'GETARGS', 'READLINE', 'RAND',
    'DELAY', 'UART_PUTC', 'UART_GETC_NB', 'MEMSETB', 'MEMCPYB',
    'STRLENB', 'PUTREP', 'TICK', 'PUSHADDR',
]
BASE_OPS = len(OPS)      # opcodes below are appended, never moved
OPS += [
    'GFX_MODE', 'GFX_CLEAR', 'GFX_PIXEL', 'GFX_RECT', 'GFX_BLIT',
    'GFX_MASK', 'GFX_SCROLL', 'GFX_PALETTE', 'GFX_FRAME',
    'GFX_VSYNC', 'DOSCALL',
]
OP = {name: i for i, name in enumerate(OPS)}

# builtin name -> (opcode, nargs, returns_value)
BUILTINS = {
    'putc': ('PUTC', 1, False), 'puts': ('PUTS', 1, False),
    'putsn': ('PUTSN', 3, False), 'putn': ('PUTN', 1, False),
    'putu': ('PUTU', 1, False), 'putx': ('PUTX', 1, False),
    'getkey': ('GETKEY', 0, True),
    'getkey_nb': ('GETKEY_NB', 0, True),
    'cls': ('CLS', 0, False), 'cursor': ('CURSOR', 2, False),
    'attr': ('ATTR', 1, False),
    'file_read': ('FREAD', 3, True),
    'file_write': ('FWRITE', 3, True),
    'file_del': ('FDEL', 1, True),
    'getargs': ('GETARGS', 2, True),
    'readline': ('READLINE', 2, True),
    'rand': ('RAND', 1, True), 'delay': ('DELAY', 1, False),
    'uart_putc': ('UART_PUTC', 1, False),
    'uart_getc_nb': ('UART_GETC_NB', 0, True),
    'memsetb': ('MEMSETB', 4, False),  # buf, offset, val, n
    'memcpyb': ('MEMCPYB', 5, False),  # dst,doff,src,soff,n
    'strlenb': ('STRLENB', 1, True),
    'putrep': ('PUTREP', 2, False), 'tick': ('TICK', 0, True),
    'peek': ('PEEK', 1, True), 'exit': ('EXIT', 0, False),
    # Bitmap graphics (224x160, 4bpp, palette 16; MMIO 0x7FD0).
    # gfx_blit src: packed nibbles, 2px/byte, low nibble = left
    # pixel, row stride (w+1)//2 bytes; trans is a colour index
    # to skip, or 16 (or more) for opaque.  gfx_mask src: 1bpp,
    # MSB first, row stride (w+7)//8 bytes.  Both clip, including
    # negative x/y.  gfx_palette rgb is RGB444 (0xRGB).
    'gfx_mode': ('GFX_MODE', 1, False),
    'gfx_clear': ('GFX_CLEAR', 1, False),
    'gfx_pixel': ('GFX_PIXEL', 3, False),
    'gfx_rect': ('GFX_RECT', 5, False),
    'gfx_blit': ('GFX_BLIT', 6, False),
    'gfx_mask': ('GFX_MASK', 6, False),
    'gfx_scroll': ('GFX_SCROLL', 2, False),
    'gfx_palette': ('GFX_PALETTE', 2, False),
    'gfx_frame': ('GFX_FRAME', 0, True),
    'gfx_vsync': ('GFX_VSYNC', 0, False),
    # Generic DOS SYSCALL (COMMAND shell): fn, R2, R3, R4 -> R1.
    'doscall': ('DOSCALL', 4, True),
}

KEYS = {'KEY_UP': 256, 'KEY_DOWN': 257, 'KEY_RIGHT': 258,
        'KEY_LEFT': 259, 'KEY_HOME': 260, 'KEY_END': 261,
        'KEY_PGUP': 262, 'KEY_PGDN': 263, 'KEY_DEL': 264}


class CompileError(Exception):
    pass


class App:
    def __init__(self, name, title, source):
        self.name = name
        self.title = title
        self.source = source
        self.globals = []          # scalar global names
        self.ginit = {}            # name -> int or ('str', text)
        self.buffers = {}          # name -> byte size
        self.arrays = {}           # name -> word count
        self.strings = []          # string constants (deduped)
        self.functions = {}        # name -> ast.FunctionDef
        self.code = bytearray()
        self.fixups = []           # (pos, label)
        self.labels = {}
        self.label_seq = 0
        self.uses_gfx = False   # set by compile_app from the AST
        self.uses_dos = False

    # -- data layout (word offsets in data segment) ----------------
    def layout(self):
        # File region first (globals, strings, bytecode, jump
        # table, VM vars); buffers/arrays/stacks after that are
        # zeroed by the VM entry code, not stored in the .F00 file.
        off = 0
        self.g_off = {}
        for g in self.globals:
            self.g_off[g] = off
            off += 1
        self.s_off = {}
        for s in self.strings:
            self.s_off[s] = off
            off += (len(s.encode('latin-1')) + 2) // 2
        self.bc_off = off
        off += (len(self.code) + 1) // 2
        self.jmptab_off = off
        # Apps keep the smallest jump table covering their opcodes:
        # base, +gfx, or +gfx+doscall (COMMAND only).
        off += len(OPS) if self.uses_dos else \
            (len(OPS) - 1 if self.uses_gfx else BASE_OPS)
        self.vars_off = off
        off += 16
        self.buffers_off = off
        self.b_off = {}
        for name, size in self.buffers.items():
            self.b_off[name] = off
            off += (size + 1) // 2
        self.a_off = {}
        for name, count in self.arrays.items():
            self.a_off[name] = off
            off += count
        self.vstack_off = off
        off += 256
        self.natstack_off = off
        off += 192
        self.data_words = off + 1
        return off

    def string_id(self, text):
        if text not in self.strings:
            self.strings.append(text)
        return text

    # -- bytecode emission -----------------------------------------
    def emit(self, op, *operands):
        self.code.append(OP[op])
        for o in operands:
            if isinstance(o, (str, tuple)):  # label fixup
                self.fixups.append((len(self.code), o))
                self.code += b'\0\0'
            elif o > 255 or o < 0:
                self.code += bytes((o & 255, (o >> 8) & 255))
            else:
                self.code.append(o)

    def emit16(self, op, value):
        self.code.append(OP[op])
        if isinstance(value, (str, tuple)):
            self.fixups.append((len(self.code), value))
            self.code += b'\0\0'
        else:
            self.code += bytes((value & 255, (value >> 8) & 255))

    def new_label(self):
        self.label_seq += 1
        return f'L{self.label_seq}'

    def mark(self, label):
        self.labels[label] = len(self.code)

    def finish_code(self):
        for pos, label in self.fixups:
            target = self.labels[label]
            self.code[pos] = target & 255
            self.code[pos + 1] = (target >> 8) & 255

    def push_const(self, value):
        value &= 0xFFFF
        if value == 0:
            self.emit('PUSH0')
        elif value < 256:
            self.emit('PUSH8', value)
        else:
            self.emit16('PUSH16', value)


class FnCompiler:
    def __init__(self, app, node):
        self.app = app
        self.node = node
        self.params = [a.arg for a in node.args.args]
        self.locals = list(self.params)
        self.global_names = set()
        self.loops = []            # (break_label, continue_label)
        self.collect(node.body)
        # For-loop variables and hidden limit slots are locals too;
        # allocate them now so CALL nlocals is right.
        seq = 0
        for sub in ast.walk(node):
            if isinstance(sub, ast.For):
                seq += 1
                sub.limit_name = f'$limit{seq}'
                for nm in (sub.target.id, sub.limit_name):
                    if nm not in self.locals and \
                            nm not in self.global_names:
                        self.locals.append(nm)

    def collect(self, stmts):
        for st in stmts:
            if isinstance(st, ast.Global):
                self.global_names.update(st.names)
            elif isinstance(st, (ast.Assign, ast.AugAssign)):
                targets = (st.targets if isinstance(st, ast.Assign)
                           else [st.target])
                for t in targets:
                    if isinstance(t, ast.Name) and \
                            t.id not in self.global_names and \
                            t.id not in self.locals:
                        self.locals.append(t.id)
            for child in ast.iter_child_nodes(st):
                if isinstance(child, ast.stmt):
                    self.collect([child])

    def is_local(self, name):
        return name in self.locals and name not in self.global_names

    def load_name(self, name):
        app = self.app
        if self.is_local(name):
            app.emit('LOADL', self.locals.index(name))
        elif name in app.buffers:
            app.emit16('PUSHADDR', ('buf', name))
        elif name in app.arrays:
            app.emit16('PUSHADDR', ('arr', name))
        elif name in app.globals:
            app.emit('LOADG', app.globals.index(name))
        elif name in KEYS:
            app.push_const(KEYS[name])
        else:
            raise CompileError(f'unknown name {name}')

    def store_name(self, name):
        app = self.app
        if self.is_local(name):
            app.emit('STOREL', self.locals.index(name))
        elif name in app.globals:
            app.emit('STOREG', app.globals.index(name))
        else:
            raise CompileError(f'cannot assign to {name}')

    # -- expressions ------------------------------------------------
    def expr(self, node):
        app = self.app
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                app.string_id(node.value)
                app.emit16('PUSHADDR', ('str', node.value))
            elif isinstance(node.value, bool):
                app.push_const(1 if node.value else 0)
            elif isinstance(node.value, int):
                app.push_const(node.value)
            else:
                raise CompileError(f'bad constant {node.value!r}')
        elif isinstance(node, ast.Name):
            self.load_name(node.id)
        elif isinstance(node, ast.BinOp):
            # Strength reduction: MUL/DIVMOD handlers are software
            # loops (~200 steps), so x * 2**k becomes x << k and
            # x % 2**k becomes x & (2**k - 1).  Both preserve
            # 16-bit/Python semantics exactly (mod by a positive
            # power of two is the low bits, even for negatives).
            def const_int(n):
                if isinstance(n, ast.Constant) and \
                        isinstance(n.value, int):
                    return n.value
                if isinstance(n, ast.UnaryOp) and \
                        isinstance(n.op, ast.USub):
                    v = const_int(n.operand)
                    return -v if v is not None else None
                return None
            if isinstance(node.op, ast.Mult):
                for side, other in ((node.right, node.left),
                                    (node.left, node.right)):
                    k = const_int(side)
                    if k is not None and 2 <= abs(k) <= 32768 and \
                            abs(k) & (abs(k) - 1) == 0:
                        self.expr(other)
                        app.push_const(abs(k).bit_length() - 1)
                        app.emit('SHL')
                        if k < 0:
                            app.emit('NEG')
                        return
            if isinstance(node.op, ast.Mod):
                k = const_int(node.right)
                if k is not None and 2 <= k <= 32768 and \
                        k & (k - 1) == 0:
                    self.expr(node.left)
                    app.push_const(k - 1)
                    app.emit('AND')
                    return
            self.expr(node.left)
            self.expr(node.right)
            op = {ast.Add: 'ADD', ast.Sub: 'SUB', ast.Mult: 'MUL',
                  ast.FloorDiv: 'DIV', ast.Mod: 'MOD',
                  ast.BitAnd: 'AND', ast.BitOr: 'OR',
                  ast.BitXor: 'XOR', ast.LShift: 'SHL',
                  ast.RShift: 'SHR'}.get(type(node.op))
            if not op:
                raise CompileError(f'bad operator {node.op}')
            app.emit(op)
        elif isinstance(node, ast.UnaryOp):
            self.expr(node.operand)
            op = {ast.USub: 'NEG', ast.Invert: 'NOT',
                  ast.Not: 'LNOT', ast.UAdd: None}.get(type(node.op))
            if op:
                app.emit(op)
        elif isinstance(node, ast.BoolOp):
            # Short-circuit, result 0/1.
            end = app.new_label()
            if isinstance(node.op, ast.And):
                false = app.new_label()
                for v in node.values:
                    self.expr(v)
                    app.emit16('JZ', false)
                app.push_const(1)
                app.emit16('JMP', end)
                app.mark(false)
                app.push_const(0)
            else:
                true = app.new_label()
                for v in node.values:
                    self.expr(v)
                    app.emit16('JNZ', true)
                app.push_const(0)
                app.emit16('JMP', end)
                app.mark(true)
                app.push_const(1)
            app.mark(end)
        elif isinstance(node, ast.Compare):
            if len(node.ops) != 1:
                raise CompileError('chained comparisons unsupported')
            self.expr(node.left)
            self.expr(node.comparators[0])
            op = {ast.Eq: 'EQ', ast.NotEq: 'NE', ast.Lt: 'LT',
                  ast.LtE: 'LE', ast.Gt: 'GT',
                  ast.GtE: 'GE'}[type(node.ops[0])]
            app.emit(op)
        elif isinstance(node, ast.Subscript):
            self.subscript_base(node)
            self.expr(node.slice)
            app.emit('LOADW' if self.is_word_array(node) else 'LOADB')
        elif isinstance(node, ast.Call):
            self.call(node)
        elif isinstance(node, ast.IfExp):
            els, end = app.new_label(), app.new_label()
            self.jump_if_false(node.test, els)
            self.expr(node.body)
            app.emit16('JMP', end)
            app.mark(els)
            self.expr(node.orelse)
            app.mark(end)
        else:
            raise CompileError(f'unsupported expression {node!r}')

    def is_word_array(self, node):
        return isinstance(node.value, ast.Name) and \
            node.value.id in self.app.arrays

    def subscript_base(self, node):
        self.expr(node.value)

    def call(self, node):
        app = self.app
        if not isinstance(node.func, ast.Name):
            raise CompileError('only direct calls supported')
        name = node.func.id
        if name == 'ord':
            arg = node.args[0]
            if not (isinstance(arg, ast.Constant) and
                    isinstance(arg.value, str) and len(arg.value) == 1):
                raise CompileError('ord() needs a 1-char literal')
            app.push_const(ord(arg.value))
            return
        if name == 'chr':
            self.expr(node.args[0])
            return
        if name == 'poke':
            self.expr(node.args[0])
            self.expr(node.args[1])
            app.emit('POKE')
            app.push_const(0)
            return
        if name in BUILTINS:
            op, nargs, returns = BUILTINS[name]
            if len(node.args) != nargs:
                raise CompileError(f'{name} takes {nargs} args')
            for a in node.args:
                self.expr(a)
            app.emit(op)
            if not returns:
                app.push_const(0)
            return
        if name in app.functions:
            fn = app.functions[name]
            for a in node.args:
                self.expr(a)
            app.code.append(OP['CALL'])
            app.fixups.append((len(app.code), f'fn:{name}'))
            app.code += b'\0\0'
            app.code.append(len(node.args))
            app.code.append(fn.nlocals)
            return
        raise CompileError(f'unknown function {name}')

    # -- conditions -------------------------------------------------
    # Compile a test as jumps instead of materialising 0/1:
    # and/or short-circuit directly, ==0/!=0/not need no CMPS
    # call.  Saves bytecode (data-segment space) and frame cost
    # in the games' per-frame tests.  Truthiness only, exactly
    # as Python condition context; side effects and
    # short-circuit order are preserved.
    def _cmp_zero(self, node):
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and \
                isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
            for side, other in ((node.comparators[0], node.left),
                                (node.left, node.comparators[0])):
                if isinstance(side, ast.Constant) and side.value == 0:
                    return other, isinstance(node.ops[0], ast.Eq)
        return None

    def jump_if_false(self, node, label):
        app = self.app
        if isinstance(node, ast.BoolOp) and \
                isinstance(node.op, ast.And):
            for v in node.values:
                self.jump_if_false(v, label)
        elif isinstance(node, ast.BoolOp):      # Or
            true = app.new_label()
            for v in node.values[:-1]:
                self.jump_if_true(v, true)
            self.jump_if_false(node.values[-1], label)
            app.mark(true)
        elif isinstance(node, ast.UnaryOp) and \
                isinstance(node.op, ast.Not):
            self.jump_if_true(node.operand, label)
        elif self._cmp_zero(node):
            other, is_eq = self._cmp_zero(node)
            self.expr(other)
            app.emit16('JNZ' if is_eq else 'JZ', label)
        else:
            self.expr(node)
            app.emit16('JZ', label)

    def jump_if_true(self, node, label):
        app = self.app
        if isinstance(node, ast.BoolOp) and \
                isinstance(node.op, ast.Or):
            for v in node.values:
                self.jump_if_true(v, label)
        elif isinstance(node, ast.BoolOp):      # And
            end = app.new_label()
            for v in node.values[:-1]:
                self.jump_if_false(v, end)
            self.jump_if_true(node.values[-1], label)
            app.mark(end)
        elif isinstance(node, ast.UnaryOp) and \
                isinstance(node.op, ast.Not):
            self.jump_if_false(node.operand, label)
        elif self._cmp_zero(node):
            other, is_eq = self._cmp_zero(node)
            self.expr(other)
            app.emit16('JZ' if is_eq else 'JNZ', label)
        else:
            self.expr(node)
            app.emit16('JNZ', label)

    # -- statements -------------------------------------------------
    def stmt(self, node):
        app = self.app
        if isinstance(node, ast.Expr):
            self.expr(node.value)
            app.emit('POP')
        elif isinstance(node, ast.Assign):
            if len(node.targets) != 1:
                raise CompileError('multiple targets unsupported')
            self.assign(node.targets[0], node.value)
        elif isinstance(node, ast.AugAssign):
            # x op= e  ==  x = x op e (base/index re-evaluated)
            fake = ast.BinOp(left=node.target, op=node.op,
                             right=node.value)
            self.assign(node.target, fake, already=True)
        elif isinstance(node, ast.If):
            els, end = app.new_label(), app.new_label()
            self.jump_if_false(node.test, els)
            self.block(node.body)
            app.emit16('JMP', end)
            app.mark(els)
            self.block(node.orelse)
            app.mark(end)
        elif isinstance(node, ast.While):
            top, end = app.new_label(), app.new_label()
            app.mark(top)
            self.jump_if_false(node.test, end)
            self.loops.append((end, top))
            self.block(node.body)
            self.loops.pop()
            app.emit16('JMP', top)
            app.mark(end)
        elif isinstance(node, ast.For):
            self.for_loop(node)
        elif isinstance(node, ast.Break):
            app.emit16('JMP', self.loops[-1][0])
        elif isinstance(node, ast.Continue):
            app.emit16('JMP', self.loops[-1][1])
        elif isinstance(node, ast.Return):
            if node.value is not None:
                self.expr(node.value)
            else:
                app.push_const(0)
            app.emit('RET')
        elif isinstance(node, (ast.Pass, ast.Global)):
            pass
        else:
            raise CompileError(f'unsupported statement {node!r}')

    def assign(self, target, value, already=False):
        app = self.app
        if isinstance(target, ast.Name):
            self.expr(value)
            self.store_name(target.id)
        elif isinstance(target, ast.Subscript):
            self.subscript_base(target)
            self.expr(target.slice)
            self.expr(value)
            app.emit('STOREW' if self.is_word_array(target)
                     else 'STOREB')
        else:
            raise CompileError(f'bad assignment target {target!r}')

    def for_loop(self, node):
        app = self.app
        if not (isinstance(node.iter, ast.Call) and
                isinstance(node.iter.func, ast.Name) and
                node.iter.func.id == 'range'):
            raise CompileError('for loops need range()')
        if not isinstance(node.target, ast.Name):
            raise CompileError('for target must be a name')
        args = node.iter.args
        if len(args) == 1:
            start, stop, step = None, args[0], None
        elif len(args) == 2:
            start, stop, step = args[0], args[1], None
        else:
            start, stop, step = args
        var = node.target.id
        limit = node.limit_name
        if start is not None:
            self.expr(start)
        else:
            app.push_const(0)
        self.store_name(var)
        self.expr(stop)
        app.emit('STOREL', self.locals.index(limit))
        top, end, cont = (app.new_label(), app.new_label(),
                          app.new_label())
        app.mark(top)
        self.load_name(var)
        app.emit('LOADL', self.locals.index(limit))
        # step sign known only for literal steps; default ascending
        descending = isinstance(step, ast.UnaryOp) and \
            isinstance(step.op, ast.USub)
        app.emit('GT' if descending else 'LT')
        app.emit16('JZ', end)
        self.loops.append((end, cont))
        self.block(node.body)
        self.loops.pop()
        app.mark(cont)
        self.load_name(var)
        if step is not None:
            self.expr(step)
        else:
            app.push_const(1)
        app.emit('ADD')
        self.store_name(var)
        app.emit16('JMP', top)
        app.mark(end)

    def block(self, stmts):
        for st in stmts:
            self.stmt(st)


def compile_app(app):
    tree = ast.parse(app.source)
    app.uses_gfx = any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        and n.func.id.startswith('gfx_')
        for n in ast.walk(tree))
    app.uses_dos = any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        and n.func.id == 'doscall'
        for n in ast.walk(tree))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            app.functions[node.name] = node
        elif isinstance(node, ast.Assign) and \
                isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            v = node.value
            if isinstance(v, ast.Call) and \
                    isinstance(v.func, ast.Name) and \
                    v.func.id == 'bytearray':
                app.buffers[name] = v.args[0].value
            elif isinstance(v, ast.BinOp) and \
                    isinstance(v.op, ast.Mult) and \
                    isinstance(v.left, ast.List):
                app.arrays[name] = v.right.value
            elif isinstance(v, ast.Constant) and \
                    isinstance(v.value, str):
                app.globals.append(name)
                app.ginit[name] = ('str', v.value)
                app.string_id(v.value)
            elif isinstance(v, ast.Constant) and \
                    isinstance(v.value, int):
                app.globals.append(name)
                app.ginit[name] = v.value
            elif isinstance(v, ast.UnaryOp) and \
                    isinstance(v.op, ast.USub):
                app.globals.append(name)
                app.ginit[name] = -v.operand.value
            else:
                raise CompileError(f'bad global declaration {name}')
        else:
            raise CompileError(f'bad module statement {node!r}')
    if 'main' not in app.functions:
        raise CompileError('app needs main()')
    # Dead-code elimination: keep only functions reachable from
    # main (lets COMMAND overlays share one shell_common.py).
    reachable = {'main'}
    work = ['main']
    while work:
        node = app.functions[work.pop()]
        for n in ast.walk(node):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) \
                    and n.func.id in app.functions \
                    and n.func.id not in reachable:
                reachable.add(n.func.id)
                work.append(n.func.id)
    app.functions = {k: v for k, v in app.functions.items()
                     if k in reachable}
    if len(app.globals) > 255:
        raise CompileError('too many globals')
    # First pass: locals counts (CALL needs callee nlocals).
    compilers = {}
    for name, node in app.functions.items():
        fc = FnCompiler(app, node)
        compilers[name] = fc
        node.nlocals = len(fc.locals) - len(fc.params)
        if len(fc.locals) > 255:
            raise CompileError(f'{name}: too many locals')
    # Init globals, call main, exit.
    for name in app.globals:
        init = app.ginit.get(name, 0)
        if isinstance(init, tuple):
            app.emit16('PUSHADDR', ('str', init[1]))
        elif init:
            app.push_const(init)
        else:
            continue
        app.emit('STOREG', app.globals.index(name))
    main = app.functions['main']
    app.code.append(OP['CALL'])
    app.fixups.append((len(app.code), 'fn:main'))
    app.code += b'\0\0'
    app.code.append(0)
    app.code.append(main.nlocals)
    app.emit('EXIT')
    for name, node in app.functions.items():
        app.mark(f'fn:{name}')
        fc = compilers[name]
        fc.block(node.body)
        app.push_const(0)
        app.emit('RET')
    # Resolve PUSHADDR fixups now that strings are all known;
    # layout needs final code size, offsets need layout: two-pass
    # by fixing code size first (PUSHADDR is fixed 3 bytes).
    app.layout()
    addr_fixups = []
    for pos, label in app.fixups:
        if isinstance(label, tuple):
            kind, key = label
            off = {'str': app.s_off, 'buf': app.b_off,
                   'arr': app.a_off}[kind][key]
            app.code[pos] = off & 255
            app.code[pos + 1] = (off >> 8) & 255
        else:
            addr_fixups.append((pos, label))
    app.fixups = addr_fixups
    app.finish_code()
    app.layout()
    if app.data_words > 4096:
        raise CompileError(
            f'{app.name}: data {app.data_words} words > 4096')
    return app

# ------------------------------------------------------------------
# Native bytecode VM runtime (generated assembly, shared by apps).
# Registers: R0 console, R18 bytecode parity, R19 bytecode base,
# R20 bytecode word ptr, R21 value stack ptr, R22 frame ptr,
# R23 globals base, R24 data base, R25 UART, R28 native stack,
# R29 DISPATCH address, R30 return address.  R26/R27 scratch
# (the andi/tst macros use R26 for the mask: never target R26).

class Asm:
    def __init__(self):
        self.lines = []
        self.seq = 0

    def uniq(self, base):
        self.seq += 1
        return f'{base}_{self.seq}'

    def label(self, name):
        self.lines.append(f'{name}:')

    def emit(self, text):
        self.lines.append(f'        {text}')

    def comment(self, text):
        self.lines.append(f'; {text}')

    def li(self, reg, value):
        self.emit(f'LOADIMM {reg},{value}')

    def mov(self, src, dst):
        if src != dst:
            self.emit(f'MOVE {src},{dst}')

    def inc(self, reg):
        self.li('R26', 1)
        self.emit(f'ADD R26,{reg}')

    def dec(self, reg):
        self.li('R26', 1)
        self.emit(f'SUB {reg},R26')      # R26 = reg - 1
        self.mov('R26', reg)

    def andi(self, reg, mask):
        assert reg != 'R26'
        self.li('R26', mask)
        self.emit(f'AND R26,{reg}')

    def tst(self, reg):
        self.li('R26', 0)
        self.emit(f'SUB {reg},R26')      # flags from reg - 0

    def cmpi(self, reg, value):
        self.li('R26', value)
        self.emit(f'SUB {reg},R26')      # C if reg < value

    def cmpr(self, a, b):
        self.mov(b, 'R26')
        self.emit(f'SUB {a},R26')        # C if a < b

    def shr(self, reg, n):
        for _ in range(n):
            self.emit(f'SHIFTR {reg},{reg}')

    def shl(self, reg, n):
        for _ in range(n):
            self.emit(f'SHIFTL {reg},{reg}')

    def push(self, reg):                  # native stack R28
        self.dec('R28')
        self.emit(f'STORE {reg},R28')

    def pop(self, reg):
        self.emit(f'LOAD R28,{reg}')
        self.inc('R28')

    def jmp(self, label):
        # Near jump; assembler errors if out of +/-512 range,
        # in which case use jmp_far at that site.
        self.emit(f'JUMPRIMM {label}')

    def jmp_far(self, label):
        self.li('R27', label)
        self.emit('JUMPABS R27')

    def jz(self, label):
        self.emit(f'JUMPRIMMZ {label}')

    def jnz(self, label):
        skip = self.uniq('SKIP')
        self.emit(f'JUMPRIMMZ {skip}')
        self.emit(f'JUMPRIMM {label}')
        self.label(skip)

    def jc(self, label):
        self.emit(f'JUMPRIMMC {label}')

    def jnc(self, label):
        skip = self.uniq('SKIP')
        self.emit(f'JUMPRIMMC {skip}')
        self.emit(f'JUMPRIMM {label}')
        self.label(skip)

    def call(self, label):
        ret = self.uniq('RET')
        self.li('R30', ret)
        self.jmp_far(label)
        self.label(ret)

    def ret(self):
        self.emit('JUMPABS R30')

    def dispatch(self):
        self.emit('JUMPABS R29')

    def fetch(self):
        """Next bytecode byte -> R12, advance R20/R18.
        R17 caches the current bytecode word."""
        odd, done = self.uniq('FODD'), self.uniq('FDONE')
        self.tst('R18')
        self.jnz(odd)
        self.emit('LOAD R20,R17')
        self.mov('R17', 'R12')
        self.andi('R12', 255)
        self.li('R18', 1)
        self.jmp(done)
        self.label(odd)
        self.mov('R17', 'R12')
        self.shr('R12', 8)
        self.andi('R12', 255)
        self.li('R18', 0)
        self.inc('R20')
        self.label(done)

    def fetch16(self, dst):
        """Next two bytecode bytes (LE) -> dst."""
        self.fetch()
        self.mov('R12', dst)
        self.fetch()
        self.shl('R12', 8)
        self.emit(f'OR R12,{dst}')

    def pushv(self, reg='R12'):
        self.emit(f'STORE {reg},R21')
        self.inc('R21')

    def popv(self, reg='R12'):
        self.dec('R21')
        self.emit(f'LOAD R21,{reg}')

    def set_bc(self, reg):
        """Jump bytecode to offset in reg."""
        self.mov(reg, 'R18')
        self.andi('R18', 1)
        self.mov(reg, 'R20')
        self.shr('R20', 1)
        self.emit('ADD R19,R20')         # R20 = base + off/2
        self.emit('LOAD R20,R17')        # refresh bytecode cache


# ------------------------------------------------------------------
# Bitmap graphics handlers (only emitted for apps calling gfx_*).
# Framebuffer 224x160, 4bpp, palette 16, MMIO:
#   0x7FD0 CTRL   bit0 enable, bit1 clear, bit2 scroll reset
#   0x7FD1 ADDR   framebuffer word address, auto-increments
#                 (56 words/row, 8960 words; word = row*56 + x/4)
#   0x7FD2 DATA   4 pixels/word, nibble 0 = leftmost; a read
#                 returns the word at ADDR (needed for the
#                 read-modify-write a single pixel or a
#                 transparent blit requires).  Handlers re-set
#                 ADDR before every read and write, so whether
#                 reads auto-increment does not matter.
#   0x7FD3 PAL_IDX, 0x7FD4 PAL_DATA (RGB444)
#   0x7FD5 SCROLL_X, 0x7FD6 SCROLL_Y (hardware wrap)
#   0x7FD7 FRAME  frame counter
# VMVARS+14 remembers the enable bit so gfx_clear can pulse the
# clear bit without changing the mode.  Handler state lives in
# R1-R9/R16; R26/R27 are scratch (andi/tst/dec use R26).

GFX_CTRL = 0x7FD0
GFX_ADDR = 0x7FD1
GFX_DATA = 0x7FD2
GFX_W = 224
GFX_H = 160
GFX_WORDS = 56 * 160


def _gfx_sign_jump(a, reg, label):
    """Jump to label if reg is negative (sign bit set)."""
    a.mov(reg, 'R27')
    a.andi('R27', 0x8000)
    a.tst('R27')
    a.jnz(label)


def _gfx_clip_pixel(a, skip):
    """Skip if R10/R11 (x/y) is outside 224x160.  Preserves
    R10/R11/R12; clobbers R26/R27."""
    _gfx_sign_jump(a, 'R10', skip)
    a.cmpi('R10', GFX_W)
    a.jnc(skip)                          # x >= 224
    _gfx_sign_jump(a, 'R11', skip)
    a.cmpi('R11', GFX_H)
    a.jnc(skip)                          # y >= 160


def _gfx_colword(a, col='R5', out='R6'):
    """out = col replicated into all four nibbles (col & 15)."""
    a.andi(col, 15)
    a.mov(col, out)
    a.shl(out, 4)
    a.emit(f'OR {col},{out}')
    a.mov(out, 'R12')
    a.shl('R12', 8)
    a.emit(f'OR R12,{out}')


def _gfx_mask_bits(a, n_reg, shift_reg=None):
    """R15 = ((1 << (4*n)) - 1) << shift, n in n_reg (1..4),
    shift in shift_reg or 0.  Clobbers R12/R16 and shift_reg;
    preserves n_reg."""
    a.li('R15', 1)
    a.mov(n_reg, 'R12')
    a.shl('R12', 2)                      # 4n
    loop, done = a.uniq('GMSK'), a.uniq('GMSKD')
    a.label(loop)
    a.tst('R12')
    a.jz(done)
    a.shl('R15', 1)
    a.dec('R12')
    a.jmp(loop)
    a.label(done)
    a.dec('R15')
    if shift_reg:
        loop, done = a.uniq('GMSH'), a.uniq('GMSHD')
        a.label(loop)
        a.tst(shift_reg)
        a.jz(done)
        a.shl('R15', 1)
        a.dec(shift_reg)
        a.jmp(loop)
        a.label(done)


def gfx_handlers(a):
    a.comment('Bitmap graphics handlers (gfx_* builtins).')

    a.label('H_GFX_MODE')
    a.popv()
    a.tst('R12')
    a.jz('GFX_MODE_OFF')
    a.li('R12', 1)
    a.li('R26', 'VMVARS+14')
    a.emit('STORE R12,R26')
    a.li('R26', GFX_CTRL)
    a.li('R27', 5)                       # enable + scroll reset
    a.emit('STORE R27,R26')
    a.dispatch()
    a.label('GFX_MODE_OFF')
    a.li('R12', 0)
    a.li('R26', 'VMVARS+14')
    a.emit('STORE R12,R26')
    a.li('R26', GFX_CTRL)
    a.emit('STORE R12,R26')
    a.dispatch()

    a.label('H_GFX_CLEAR')
    a.popv('R5')                         # colour
    a.andi('R5', 15)
    a.tst('R5')
    a.jnz('GFX_CLEAR_FILL')
    # Colour 0: pulse the hardware clear bit, keep enable.
    a.li('R26', 'VMVARS+14')
    a.emit('LOAD R26,R12')
    a.li('R26', 2)
    a.emit('OR R26,R12')
    a.li('R26', GFX_CTRL)
    a.emit('STORE R12,R26')
    a.dispatch()
    a.label('GFX_CLEAR_FILL')
    _gfx_colword(a)
    a.li('R26', GFX_ADDR)
    a.li('R27', 0)
    a.emit('STORE R27,R26')
    a.li('R7', GFX_DATA)
    a.li('R1', GFX_WORDS // 8)
    a.label('GFX_CLEAR_LOOP')
    for _ in range(8):                   # unrolled: DATA auto-inc
        a.emit('STORE R6,R7')
    a.dec('R1')
    a.tst('R1')
    a.jnz('GFX_CLEAR_LOOP')
    a.dispatch()

    a.label('H_GFX_PIXEL')
    a.popv()                             # colour -> R12
    a.popv('R11')                        # y
    a.popv('R10')                        # x
    _gfx_clip_pixel(a, 'GFX_PIXEL_DONE')
    a.call('GFX_PLOT')
    a.label('GFX_PIXEL_DONE')
    a.dispatch()

    a.label('H_GFX_SCROLL')
    a.popv('R13')                        # y
    a.popv('R12')                        # x
    a.li('R26', 0x7FD5)
    a.emit('STORE R12,R26')
    a.li('R26', 0x7FD6)
    a.emit('STORE R13,R26')
    a.dispatch()

    a.label('H_GFX_PALETTE')
    a.popv('R13')                        # RGB444
    a.popv('R12')                        # index
    a.andi('R12', 15)
    a.andi('R13', 0xFFF)
    a.li('R26', 0x7FD3)
    a.emit('STORE R12,R26')
    a.li('R26', 0x7FD4)
    a.emit('STORE R13,R26')
    a.dispatch()

    a.label('H_GFX_FRAME')
    a.li('R26', 0x7FD7)
    a.emit('LOAD R26,R12')
    a.pushv()
    a.dispatch()

    a.label('H_GFX_VSYNC')
    # Wait for FRAME to change, but give up after 65536 polls
    # so a simulator (or hardware) whose counter is not
    # advancing cannot hang the app.
    a.li('R7', 0x7FD7)
    a.emit('LOAD R7,R1')
    a.li('R2', 0)
    a.label('GFX_VSYNC_LOOP')
    a.emit('LOAD R7,R12')
    a.cmpr('R12', 'R1')
    a.jnz('GFX_VSYNC_DONE')
    a.dec('R2')
    a.tst('R2')
    a.jnz('GFX_VSYNC_LOOP')
    a.label('GFX_VSYNC_DONE')
    a.dispatch()

    # gfx_rect(x, y, w, h, col): clipped; each row is a partial
    # head word (read-modify-write), a run of whole words via
    # ADDR auto-increment, and a partial tail word.
    # R1 x, R2 y, R3 w, R4 rows, R5 col, R6 colword,
    # R7 word addr, R8 pixels left in row, R9 current x.
    a.label('H_GFX_RECT')
    a.popv('R5')
    a.popv('R4')
    a.popv('R3')
    a.popv('R2')
    a.popv('R1')
    for reg in ('R3', 'R4'):
        a.tst(reg)
        a.jz('GFX_RECT_DONE')
        _gfx_sign_jump(a, reg, 'GFX_RECT_DONE')
    _gfx_sign_jump(a, 'R1', 'GFX_RECT_XNEG')
    a.jmp('GFX_RECT_XOK')
    a.label('GFX_RECT_XNEG')
    a.emit('ADD R1,R3')                  # w += x (x negative)
    a.li('R1', 0)
    a.label('GFX_RECT_XOK')
    _gfx_sign_jump(a, 'R2', 'GFX_RECT_YNEG')
    a.jmp('GFX_RECT_YOK')
    a.label('GFX_RECT_YNEG')
    a.emit('ADD R2,R4')                  # h += y
    a.li('R2', 0)
    a.label('GFX_RECT_YOK')
    a.cmpi('R1', GFX_W)
    a.jnc('GFX_RECT_DONE')
    a.cmpi('R2', GFX_H)
    a.jnc('GFX_RECT_DONE')
    for reg, pos, limit in (('R3', 'R1', GFX_W), ('R4', 'R2', GFX_H)):
        a.li('R12', limit)
        a.mov(pos, 'R26')
        a.emit('SUB R12,R26')            # R26 = limit - pos
        a.mov('R26', 'R12')
        a.cmpr(reg, 'R12')
        a.jc(f'GFX_RECT_{reg}_OK')       # size < available
        a.mov('R12', reg)
        a.label(f'GFX_RECT_{reg}_OK')
        a.tst(reg)
        a.jz('GFX_RECT_DONE')
        _gfx_sign_jump(a, reg, 'GFX_RECT_DONE')
    _gfx_colword(a)
    # Fast path: word-aligned x and w (tile fills, HUD bar):
    # per row just set ADDR and store the whole words.
    a.mov('R1', 'R12')
    a.andi('R12', 3)
    a.tst('R12')
    a.jnz('GFX_RECT_ROW')
    a.mov('R3', 'R12')
    a.andi('R12', 3)
    a.tst('R12')
    a.jnz('GFX_RECT_ROW')
    a.mov('R2', 'R12')
    a.shl('R12', 6)
    a.mov('R2', 'R13')
    a.shl('R13', 3)
    a.emit('SUB R12,R13')                # R13 = y*56
    a.mov('R1', 'R12')
    a.shr('R12', 2)
    a.emit('ADD R12,R13')
    a.mov('R13', 'R7')                   # word address
    a.mov('R3', 'R8')
    a.shr('R8', 2)                       # words per row
    a.li('R14', GFX_DATA)
    a.label('GFX_RECT_FAST_ROW')
    a.li('R26', GFX_ADDR)
    a.emit('STORE R7,R26')
    a.mov('R8', 'R13')
    a.label('GFX_RECT_FAST_WORDS')
    a.emit('STORE R6,R14')
    a.dec('R13')
    a.tst('R13')
    a.jnz('GFX_RECT_FAST_WORDS')
    a.li('R26', 56)
    a.emit('ADD R26,R7')
    a.dec('R4')
    a.tst('R4')
    a.jnz('GFX_RECT_FAST_ROW')
    a.dispatch()
    a.label('GFX_RECT_ROW')
    a.mov('R2', 'R12')
    a.shl('R12', 6)
    a.mov('R2', 'R13')
    a.shl('R13', 3)
    a.emit('SUB R12,R13')                # R13 = y*56
    a.mov('R1', 'R12')
    a.shr('R12', 2)
    a.emit('ADD R12,R13')
    a.mov('R13', 'R7')                   # word address
    a.mov('R3', 'R8')
    a.mov('R1', 'R9')
    # Head partial word if x is not word-aligned.
    a.mov('R9', 'R12')
    a.andi('R12', 3)
    a.tst('R12')
    a.jz('GFX_RECT_FULL')
    a.li('R13', 4)
    a.emit('SUB R13,R12')                # R12 = 4 - (x & 3)
    a.mov('R12', 'R13')                  # n = pixels in head word
    a.cmpr('R8', 'R13')
    a.jnc('GFX_RECT_HEAD_N')
    a.mov('R8', 'R13')                   # n = min(n, w)
    a.label('GFX_RECT_HEAD_N')
    a.mov('R9', 'R16')
    a.andi('R16', 3)
    a.shl('R16', 2)                      # nibble shift
    _gfx_mask_bits(a, 'R13', 'R16')      # R15 = mask
    a.mov('R13', 'R16')                  # save n (RMW clobbers R13)
    a.mov('R6', 'R12')
    a.emit('AND R15,R12')                # bits
    a.mov('R7', 'R14')
    a.call('GFX_RMW')
    a.inc('R7')
    a.emit('ADD R16,R9')                 # cx += n
    a.mov('R16', 'R26')
    a.emit('SUB R8,R26')                 # R26 = rem - n
    a.mov('R26', 'R8')
    a.label('GFX_RECT_FULL')
    a.mov('R8', 'R13')
    a.shr('R13', 2)                      # whole words
    a.tst('R13')
    a.jz('GFX_RECT_TAIL')
    a.li('R26', GFX_ADDR)
    a.emit('STORE R7,R26')
    a.li('R14', GFX_DATA)
    a.label('GFX_RECT_WORDS')
    a.emit('STORE R6,R14')
    a.dec('R13')
    a.tst('R13')
    a.jnz('GFX_RECT_WORDS')
    a.mov('R8', 'R13')
    a.shr('R13', 2)
    a.emit('ADD R13,R7')                 # addr += words
    a.shl('R13', 2)
    a.emit('ADD R13,R9')                 # cx += words*4
    a.mov('R13', 'R26')
    a.emit('SUB R8,R26')
    a.mov('R26', 'R8')                   # rem -= words*4
    a.label('GFX_RECT_TAIL')
    a.tst('R8')
    a.jz('GFX_RECT_NEXT')
    _gfx_mask_bits(a, 'R8')              # R15 = mask
    a.mov('R6', 'R12')
    a.emit('AND R15,R12')
    a.mov('R7', 'R14')
    a.call('GFX_RMW')
    a.label('GFX_RECT_NEXT')
    a.inc('R2')
    a.dec('R4')
    a.tst('R4')
    a.jnz('GFX_RECT_ROW')
    a.label('GFX_RECT_DONE')
    a.dispatch()

    # gfx_blit / gfx_mask share the loop shape:
    # R1 x, R2 y, R3 w, R4 h, R5 src, R6 trans (blit) or col
    # (mask), R7 dx, R8 dy, R9 row stride bytes, R16 cached
    # source byte.  Row byte offset is kept in VMVARS+15 and a
    # fully-on-screen flag in VMVARS+13 (both free outside
    # API_CALL, which is the only other user of VMVARS+2..13);
    # the flag lets the common case skip per-pixel clipping.
    for name in ('BLIT', 'MASK'):
        a.label(f'H_GFX_{name}')
        a.popv('R6')
        a.popv('R5')
        a.popv('R4')
        a.popv('R3')
        a.popv('R2')
        a.popv('R1')
        for reg in ('R3', 'R4'):
            a.tst(reg)
            a.jz(f'GFX_{name}_DONE')
            _gfx_sign_jump(a, reg, f'GFX_{name}_DONE')
        a.mov('R3', 'R9')
        if name == 'BLIT':
            a.inc('R9')
            a.shr('R9', 1)               # stride (w+1)//2
        else:
            a.li('R26', 7)
            a.emit('ADD R26,R9')
            a.shr('R9', 3)               # stride (w+7)//8
        # Fully on screen?  x>=0, y>=0, x+w<=224, y+h<=160.
        a.li('R12', 0)
        a.li('R26', 'VMVARS+13')
        a.emit('STORE R12,R26')
        _gfx_sign_jump(a, 'R1', f'GFX_{name}_CLIP')
        _gfx_sign_jump(a, 'R2', f'GFX_{name}_CLIP')
        a.mov('R1', 'R12')
        a.emit('ADD R3,R12')
        a.cmpi('R12', GFX_W + 1)
        a.jnc(f'GFX_{name}_CLIP')        # x+w > 224
        a.mov('R2', 'R12')
        a.emit('ADD R4,R12')
        a.cmpi('R12', GFX_H + 1)
        a.jnc(f'GFX_{name}_CLIP')        # y+h > 160
        a.li('R12', 1)
        a.li('R26', 'VMVARS+13')
        a.emit('STORE R12,R26')
        a.label(f'GFX_{name}_CLIP')
        a.li('R8', 0)                    # dy
        a.li('R16', 0)                   # row offset
        a.label(f'GFX_{name}_ROW')
        a.li('R26', 'VMVARS+15')
        a.emit('STORE R16,R26')
        a.li('R7', 0)                    # dx
        a.label(f'GFX_{name}_COL')
        if name == 'BLIT':
            # Fetch a fresh source byte on even dx, reuse it
            # (high nibble) on odd dx.
            a.mov('R7', 'R27')
            a.andi('R27', 1)
            a.tst('R27')
            a.jnz(f'GFX_{name}_ODD')
            a.li('R26', 'VMVARS+15')
            a.emit('LOAD R26,R11')
            a.mov('R7', 'R12')
            a.shr('R12', 1)
            a.emit('ADD R12,R11')        # index = row + dx/2
            a.mov('R5', 'R10')
            a.call('BFETCH')
            a.mov('R12', 'R16')
            a.andi('R12', 15)            # low nibble = left px
            a.jmp(f'GFX_{name}_HAVE')
            a.label(f'GFX_{name}_ODD')
            a.mov('R16', 'R12')
            a.shr('R12', 4)
            a.andi('R12', 15)            # high nibble
            a.label(f'GFX_{name}_HAVE')
            a.cmpr('R12', 'R6')
            a.jz(f'GFX_{name}_NEXT')     # transparent colour
        else:
            # Fetch a fresh source byte every 8 pixels, then
            # shift it left so the next bit is always bit 7.
            a.mov('R7', 'R27')
            a.andi('R27', 7)
            a.tst('R27')
            a.jnz(f'GFX_{name}_BIT')
            a.li('R26', 'VMVARS+15')
            a.emit('LOAD R26,R11')
            a.mov('R7', 'R12')
            a.shr('R12', 3)
            a.emit('ADD R12,R11')        # index = row + dx/8
            a.mov('R5', 'R10')
            a.call('BFETCH')
            a.mov('R12', 'R16')
            a.label(f'GFX_{name}_BIT')
            a.mov('R16', 'R12')
            a.shl('R16', 1)
            a.andi('R12', 0x80)
            a.tst('R12')
            a.jz(f'GFX_{name}_NEXT')     # clear bit: skip
            a.mov('R6', 'R12')           # colour
        a.mov('R1', 'R10')
        a.emit('ADD R7,R10')             # px = x + dx
        a.mov('R2', 'R11')
        a.emit('ADD R8,R11')             # py = y + dy
        a.li('R26', 'VMVARS+13')
        a.emit('LOAD R26,R27')
        a.tst('R27')
        a.jnz(f'GFX_{name}_PLOT')        # fully on screen
        _gfx_clip_pixel(a, f'GFX_{name}_NEXT')
        a.label(f'GFX_{name}_PLOT')
        a.call('GFX_PLOT')
        a.label(f'GFX_{name}_NEXT')
        a.inc('R7')
        a.cmpr('R7', 'R3')
        a.jc(f'GFX_{name}_COL')
        a.li('R26', 'VMVARS+15')
        a.emit('LOAD R26,R16')
        a.emit('ADD R9,R16')             # row offset += stride
        a.inc('R8')
        a.cmpr('R8', 'R4')
        a.jc(f'GFX_{name}_ROW')
        a.label(f'GFX_{name}_DONE')
        a.dispatch()

def gfx_subroutines(a):
    # GFX_RMW: R14 word address, R15 nibble mask, R12 bits ->
    # framebuffer word = (old & ~mask) | bits.  Clobbers
    # R13/R26/R27; preserves R12/R14/R15.
    a.label('GFX_RMW')
    a.li('R26', GFX_ADDR)
    a.emit('STORE R14,R26')
    a.li('R26', GFX_DATA)
    a.emit('LOAD R26,R13')               # current word
    a.mov('R15', 'R26')
    a.li('R27', 0xFFFF)
    a.emit('SUB R27,R26')                # R26 = ~mask
    a.emit('AND R26,R13')
    a.emit('OR R12,R13')
    a.li('R26', GFX_ADDR)
    a.emit('STORE R14,R26')
    a.li('R26', GFX_DATA)
    a.emit('STORE R13,R26')
    a.ret()

    # GFX_PLOT: R10 x, R11 y (both in bounds), R12 colour.
    # Clobbers R12-R15/R26/R27; preserves R10/R11.
    a.label('GFX_PLOT')
    a.mov('R10', 'R13')
    a.andi('R13', 3)                     # nibble position
    a.andi('R12', 15)
    a.tst('R13')
    a.jz('GFX_PLOT_P0')
    a.cmpi('R13', 1)
    a.jz('GFX_PLOT_P1')
    a.cmpi('R13', 2)
    a.jz('GFX_PLOT_P2')
    a.li('R15', 0xF000)
    a.shl('R12', 12)
    a.jmp('GFX_PLOT_ADDR')
    a.label('GFX_PLOT_P2')
    a.li('R15', 0x0F00)
    a.shl('R12', 8)
    a.jmp('GFX_PLOT_ADDR')
    a.label('GFX_PLOT_P1')
    a.li('R15', 0x00F0)
    a.shl('R12', 4)
    a.jmp('GFX_PLOT_ADDR')
    a.label('GFX_PLOT_P0')
    a.li('R15', 0x000F)
    a.label('GFX_PLOT_ADDR')
    a.mov('R11', 'R14')
    a.shl('R14', 6)
    a.mov('R11', 'R13')
    a.shl('R13', 3)
    a.emit('SUB R14,R13')                # R13 = y*56
    a.mov('R10', 'R14')
    a.shr('R14', 2)
    a.emit('ADD R14,R13')                # R13 = word address
    a.mov('R13', 'R14')
    a.push('R30')
    a.call('GFX_RMW')
    a.pop('R30')
    a.ret()


def vm_runtime(app):
    a = Asm()
    a.comment('Bytecode VM runtime (generated by gen_apps.py).')
    a.label('START')
    a.li('R0', 32767)                     # UART; DOS: CONSOLE
    a.li('R25', 32767)                    # UART
    a.li('R23', 'DATA_START')
    a.li('R24', 'DATA_START')
    a.li('R19', 'BYTECODE')
    a.mov('R19', 'R20')
    a.li('R18', 0)
    # Zero buffers/arrays/stacks (not stored in the file).
    a.li('R10', 'BUFFERS_START')
    a.li('R11', app.data_words - app.buffers_off)
    a.li('R12', 0)
    a.label('ZERO_LOOP')
    a.tst('R11')
    a.jz('ZERO_DONE')
    a.emit('STORE R12,R10')
    a.inc('R10')
    a.dec('R11')
    a.jmp('ZERO_LOOP')
    a.label('ZERO_DONE')
    a.li('R21', f'BUFFERS_START+{app.vstack_off - app.buffers_off}')
    a.mov('R21', 'R22')
    a.li('R28', f'BUFFERS_START+{app.natstack_off + 192 - app.buffers_off}')
    a.li('R29', 'DISPATCH')
    a.emit('LOAD R20,R17')
    a.jmp('DISPATCH')

    a.label('DISPATCH')
    a.fetch()
    a.li('R27', 'JMPTAB')
    a.emit('ADD R12,R27')
    a.emit('LOAD R27,R27')
    a.emit('JUMPABS R27')

    # ---- stack / constants ----
    a.label('H_EXIT')
    a.li('R1', 0)
    a.emit('SYSCALL')
    a.label('HALT')
    a.emit('JUMPRIMM HALT')
    a.label('H_PUSH8')
    a.fetch()
    a.pushv()
    a.dispatch()
    a.label('H_PUSH16')
    a.fetch16('R14')
    a.pushv('R14')
    a.dispatch()
    a.label('H_PUSH0')
    a.li('R12', 0)
    a.pushv()
    a.dispatch()
    a.label('H_PUSHADDR')
    a.fetch16('R14')
    a.emit('ADD R24,R14')
    a.pushv('R14')
    a.dispatch()
    for name, base in (('LOADG', 'R23'), ('LOADL', 'R22')):
        a.label(f'H_{name}')
        a.fetch()
        a.emit(f'ADD {base},R12')
        a.emit('LOAD R12,R12')
        a.pushv()
        a.dispatch()
    for name, base in (('STOREG', 'R23'), ('STOREL', 'R22')):
        a.label(f'H_{name}')
        a.fetch()
        a.mov('R12', 'R14')
        a.popv()
        a.emit(f'ADD {base},R14')
        a.emit('STORE R12,R14')
        a.dispatch()
    a.label('H_POP')
    a.popv()
    a.dispatch()
    a.label('H_DUP')
    a.dec('R21')
    a.emit('LOAD R21,R12')
    a.inc('R21')
    a.pushv()
    a.dispatch()
    a.label('H_SWAP')
    a.popv('R13')
    a.popv('R12')
    a.pushv('R13')
    a.pushv('R12')
    a.dispatch()

    # ---- arithmetic ----
    def binop(name, body):
        a.label(f'H_{name}')
        a.popv('R13')
        a.popv('R12')
        body()
        a.pushv()
        a.dispatch()
    binop('ADD', lambda: a.emit('ADD R13,R12'))
    def sub_body():
        a.emit('SUB R12,R13')            # R13 = a - b
        a.mov('R13', 'R12')
    binop('SUB', sub_body)
    binop('AND', lambda: a.emit('AND R13,R12'))
    binop('OR', lambda: a.emit('OR R13,R12'))
    def xor_body():
        # a xor b = (a or b) - (a and b)
        a.mov('R12', 'R14')
        a.emit('OR R13,R14')
        a.emit('AND R13,R12')
        a.emit('SUB R14,R12')            # R12 = (a|b) - (a&b)
    binop('XOR', xor_body)
    def mul_body():
        a.call('MUL16')
    binop('MUL', mul_body)
    def div_body():
        a.call('DIVMOD')
    binop('DIV', div_body)
    def mod_body():
        a.call('DIVMOD')
        a.mov('R13', 'R12')
    binop('MOD', mod_body)
    def shift_body(left):
        loop, done = a.uniq('SHL'), a.uniq('SHD')
        a.andi('R13', 15)
        a.label(loop)
        a.tst('R13')
        a.jz(done)
        a.emit(f'{"SHIFTL" if left else "SHIFTR"} R12,R12')
        a.dec('R13')
        a.jmp(loop)
        a.label(done)
    binop('SHL', lambda: shift_body(True))
    binop('SHR', lambda: shift_body(False))
    a.label('H_NEG')
    a.popv()
    a.li('R26', 0)
    a.emit('SUB R26,R12')                # R12 = 0 - a
    a.pushv()
    a.dispatch()
    a.label('H_NOT')
    a.popv()
    a.li('R26', 0xFFFF)
    a.emit('SUB R26,R12')                # R12 = 0xFFFF - a = ~a
    a.pushv()
    a.dispatch()
    a.label('H_LNOT')
    a.popv()
    a.tst('R12')
    a.jz('LNOT_ONE')
    a.li('R12', 0)
    a.jmp('LNOT_DONE')
    a.label('LNOT_ONE')
    a.li('R12', 1)
    a.label('LNOT_DONE')
    a.pushv()
    a.dispatch()
    for name, cond in (('EQ', 'Z'), ('NE', 'NZ'), ('LT', 'C'),
                       ('LE', 'NC'), ('GT', 'C'), ('GE', 'NC')):
        # CMPS gives -1/0/1 in R12; test against 0 per operator.
        a.label(f'H_{name}')
        a.popv('R13')
        a.popv('R12')
        a.call('CMPS')
        if name in ('EQ', 'NE'):
            a.tst('R12')
            a.jz(f'CMP_TRUE_{name}') if name == 'EQ' else a.jnz(f'CMP_TRUE_{name}')
        elif name in ('LT', 'GE'):
            a.cmpi('R12', 0xFFFF)        # C if R12 < FFFF (i.e. -1)
            a.jnc(f'CMP_TRUE_{name}') if name == 'LT' else a.jc(f'CMP_TRUE_{name}')
        else:                            # GT: R12==1, LE: R12!=1
            a.cmpi('R12', 1)
            a.jz(f'CMP_TRUE_{name}') if name == 'GT' else a.jnz(f'CMP_TRUE_{name}')
        a.li('R12', 0)
        a.jmp(f'CMP_DONE_{name}')
        a.label(f'CMP_TRUE_{name}')
        a.li('R12', 1)
        a.label(f'CMP_DONE_{name}')
        a.pushv()
        a.dispatch()

    # ---- control flow ----
    a.label('H_JMP')
    a.fetch16('R14')
    a.set_bc('R14')
    a.dispatch()
    for name, cond in (('JZ', 'Z'), ('JNZ', 'NZ')):
        a.label(f'H_{name}')
        a.fetch16('R14')
        a.popv()
        a.tst('R12')
        skip = a.uniq('SKIP')
        if cond == 'Z':
            a.jnz(skip)
        else:
            a.jz(skip)
        a.set_bc('R14')
        a.label(skip)
        a.dispatch()
    a.label('H_CALL')
    a.fetch16('R14')                     # target offset
    a.fetch()
    a.mov('R12', 'R15')                  # nargs
    a.fetch()
    a.mov('R12', 'R16')                  # nlocals
    a.push('R22')
    a.push('R20')
    a.push('R18')
    a.mov('R21', 'R22')
    a.emit('SUB R22,R15')                # R15 = vstack - nargs
    a.mov('R15', 'R22')                  # frame = first arg
    loop, done = a.uniq('CZ'), a.uniq('CZD')
    a.label(loop)
    a.tst('R16')
    a.jz(done)
    a.li('R12', 0)
    a.pushv()
    a.dec('R16')
    a.jmp(loop)
    a.label(done)
    a.set_bc('R14')
    a.dispatch()
    a.label('H_RET')
    a.popv()                             # result
    a.mov('R22', 'R21')
    a.pop('R18')
    a.pop('R20')
    a.pop('R22')
    a.emit('LOAD R20,R17')               # refresh bytecode cache
    a.pushv()
    a.dispatch()

    # ---- memory ----
    a.label('H_LOADB')
    a.popv('R11')
    a.popv('R10')
    a.call('BFETCH')
    a.pushv()
    a.dispatch()
    a.label('H_STOREB')
    a.popv('R14')                        # val (BSTORE clobbers R14:
    a.mov('R14', 'R15')                  # keep val in R15)
    a.popv('R11')
    a.popv('R10')
    a.mov('R15', 'R12')
    a.call('BSTORE')
    a.dispatch()
    a.label('H_LOADW')
    a.popv('R13')
    a.popv('R12')
    a.emit('ADD R13,R12')
    a.emit('LOAD R12,R12')
    a.pushv()
    a.dispatch()
    a.label('H_STOREW')
    a.popv('R14')
    a.popv('R13')
    a.popv('R12')
    a.emit('ADD R13,R12')
    a.emit('STORE R14,R12')
    a.dispatch()
    a.label('H_PEEK')
    a.popv()
    a.emit('LOAD R12,R12')
    a.pushv()
    a.dispatch()
    a.label('H_POKE')
    a.popv('R13')
    a.popv('R12')
    a.emit('STORE R13,R12')
    a.dispatch()

    # ---- console / builtins ----
    a.label('H_PUTC')
    a.popv()
    a.emit('STORE R12,R0')
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.dispatch()
    a.label('H_PUTS')
    a.popv('R10')
    a.call('PUTS_SUB')
    a.dispatch()
    a.label('H_PUTSN')
    a.popv('R13')
    a.popv('R11')
    a.popv('R10')
    a.call('PUTSN_SUB')
    a.dispatch()
    a.label('H_PUTN')
    a.popv()
    a.call('PUTN_SUB')
    a.dispatch()
    a.label('H_PUTU')
    a.popv()
    a.call('PUTU_SUB')
    a.dispatch()
    a.label('H_PUTX')
    a.popv()
    a.call('PUTX_SUB')
    a.dispatch()
    a.label('H_PUTREP')
    a.popv('R13')
    a.popv('R12')
    loop, done = a.uniq('PR'), a.uniq('PRD')
    a.label(loop)
    a.tst('R13')
    a.jz(done)
    a.emit('STORE R12,R0')
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.dec('R13')
    a.jmp(loop)
    a.label(done)
    a.dispatch()
    a.label('H_CLS')
    a.li('R26', 0x7FFB)
    a.li('R27', 1)
    a.emit('STORE R27,R26')
    a.li('R26', 0x7FFA)
    a.li('R27', 0)
    a.emit('STORE R27,R26')
    a.dispatch()
    a.label('H_CURSOR')
    a.popv('R13')                        # y
    a.popv('R12')                        # x
    a.mov('R13', 'R14')
    a.shl('R14', 6)
    a.mov('R13', 'R15')
    a.shl('R15', 4)
    a.emit('ADD R14,R15')
    a.emit('ADD R12,R15')
    a.li('R26', 0x7FFA)
    a.emit('STORE R15,R26')
    a.dispatch()
    a.label('H_ATTR')
    a.popv()
    a.li('R26', 0x7FFE)
    a.emit('STORE R12,R26')
    a.dispatch()
    a.label('H_GETKEY')
    a.li('R1', 0xF001)
    a.call('API_CALL')
    a.mov('R1', 'R12')
    a.pushv()
    a.dispatch()
    a.label('H_GETKEY_NB')
    a.li('R26', 'VMVARS+1')
    a.emit('LOAD R26,R12')
    a.inc('R12')
    a.emit('STORE R12,R26')
    a.li('R1', 0xF002)
    a.call('API_CALL')
    a.mov('R1', 'R12')
    a.pushv()
    a.dispatch()
    a.label('H_TICK')
    a.li('R26', 'VMVARS+1')
    a.emit('LOAD R26,R12')
    a.pushv()
    a.dispatch()
    for name, fn, nargs in (('FREAD', 0xF003, 3),
                            ('FWRITE', 0xF004, 3),
                            ('FDEL', 0xF005, 1),
                            ('GETARGS', 0xF006, 2)):
        a.label(f'H_{name}')
        if nargs == 3:
            a.popv('R4')
            a.popv('R3')
            a.popv('R2')
        elif nargs == 2:
            a.popv('R3')
            a.popv('R2')
        else:
            a.popv('R2')
        a.li('R1', fn)
        a.call('API_CALL')
        a.mov('R1', 'R12')
        a.pushv()
        a.dispatch()
    a.label('H_READLINE')
    a.popv('R11')
    a.popv('R10')
    a.call('READLINE_SUB')
    a.pushv()
    a.dispatch()
    a.label('H_RAND')
    a.popv()
    a.call('RAND_SUB')
    a.pushv()
    a.dispatch()
    a.label('H_DELAY')
    a.popv('R13')
    loop, inner, done = a.uniq('DL'), a.uniq('DLI'), a.uniq('DLD')
    a.label(loop)
    a.tst('R13')
    a.jz(done)
    a.li('R14', 200)
    a.label(inner)
    a.dec('R14')
    a.tst('R14')
    a.jnz(inner)
    a.dec('R13')
    a.jmp(loop)
    a.label(done)
    a.dispatch()
    a.label('H_UART_PUTC')
    a.popv()
    a.emit('STORE R12,R25')
    a.dispatch()
    a.label('H_UART_GETC_NB')
    a.li('R26', 0x7FF6)
    a.emit('LOAD R26,R12')
    a.andi('R12', 1)
    a.tst('R12')
    a.jz('UG_NONE')
    a.emit('LOAD R25,R12')
    a.andi('R12', 255)
    a.jmp('UG_DONE')
    a.label('UG_NONE')
    a.li('R12', 0)
    a.label('UG_DONE')
    a.pushv()
    a.dispatch()
    a.label('H_MEMSETB')
    a.popv('R13')
    a.popv('R12')
    a.popv('R11')
    a.popv('R10')
    a.call('MEMSETB_SUB')
    a.dispatch()
    a.label('H_MEMCPYB')
    a.popv('R15')
    a.popv('R14')
    a.popv('R12')
    a.popv('R11')
    a.popv('R10')
    a.call('MEMCPYB_SUB')
    a.dispatch()
    a.label('H_STRLENB')
    a.popv('R10')
    a.call('STRLENB_SUB')
    a.pushv()
    a.dispatch()
    if app.uses_gfx:
        gfx_handlers(a)
    if app.uses_dos:
        a.label('H_DOSCALL')
        a.popv('R4')
        a.popv('R3')
        a.popv('R2')
        a.popv('R1')
        a.call('API_CALL')
        a.mov('R1', 'R12')
        a.pushv()
        a.dispatch()
    return a

def vm_subroutines(a, app=None):
    # MUL16: R12 * R13 -> R12 (low 16 bits). Clobbers R13-R15.
    a.label('MUL16')
    a.li('R14', 0)
    a.li('R15', 16)
    a.label('MUL_LOOP')
    a.mov('R13', 'R27')
    a.andi('R27', 1)
    a.tst('R27')
    a.jz('MUL_SKIP')
    a.emit('ADD R12,R14')
    a.label('MUL_SKIP')
    a.shl('R12', 1)
    a.shr('R13', 1)
    a.dec('R15')
    a.tst('R15')
    a.jnz('MUL_LOOP')
    a.mov('R14', 'R12')
    a.ret()

    # DIVMOD: R12 / R13 -> R12 quotient, R13 remainder, signed
    # truncating; divide by zero gives quotient 0, remainder a.
    a.label('DIVMOD')
    a.tst('R13')
    a.jnz('DIV_OK')
    a.li('R13', 0)
    a.emit('ADD R12,R13')                # remainder = a
    a.li('R12', 0)
    a.ret()
    a.label('DIV_OK')
    a.mov('R12', 'R10')
    a.shr('R10', 15)                     # sign of a
    a.mov('R13', 'R11')
    a.shr('R11', 15)                     # sign of b
    a.mov('R10', 'R14')
    a.emit('ADD R11,R14')
    a.andi('R14', 1)                     # quotient sign
    a.tst('R10')
    a.jz('DIV_A_POS')
    a.li('R26', 0)
    a.emit('SUB R26,R12')                # a = -a
    a.label('DIV_A_POS')
    a.tst('R11')
    a.jz('DIV_B_POS')
    a.li('R26', 0)
    a.emit('SUB R26,R13')                # b = -b
    a.label('DIV_B_POS')
    a.li('R16', 0)                       # quotient
    a.li('R9', 0)                        # remainder
    a.li('R15', 16)
    a.label('DIV_LOOP')
    a.mov('R12', 'R27')
    a.shr('R27', 15)                     # next dividend bit
    a.shl('R9', 1)
    a.emit('ADD R27,R9')
    a.shl('R12', 1)
    a.mov('R13', 'R26')
    a.emit('SUB R9,R26')                 # R26 = rem - b, C if rem<b
    a.jc('DIV_NO_SUB')
    a.mov('R26', 'R9')
    a.shl('R16', 1)
    a.inc('R16')
    a.jmp('DIV_NEXT')
    a.label('DIV_NO_SUB')
    a.shl('R16', 1)
    a.label('DIV_NEXT')
    a.dec('R15')
    a.tst('R15')
    a.jnz('DIV_LOOP')
    a.tst('R14')
    a.jz('DIV_Q_POS')
    a.li('R26', 0)
    a.emit('SUB R26,R16')
    a.label('DIV_Q_POS')
    a.tst('R10')
    a.jz('DIV_R_POS')
    a.li('R26', 0)
    a.emit('SUB R26,R9')
    a.label('DIV_R_POS')
    a.mov('R16', 'R12')
    a.mov('R9', 'R13')
    a.ret()

    # CMPS: signed compare R12 vs R13 -> R12 = -1/0/1.
    a.label('CMPS')
    a.cmpr('R12', 'R13')
    a.jnz('CMPS_NE')
    a.li('R12', 0)
    a.ret()
    a.label('CMPS_NE')
    a.mov('R12', 'R10')
    a.shr('R10', 15)
    a.mov('R13', 'R11')
    a.shr('R11', 15)
    a.cmpr('R10', 'R11')
    a.jz('CMPS_SAME_SIGN')
    a.tst('R10')                         # a negative -> a < b
    a.jnz('CMPS_LT')
    a.jmp('CMPS_GT')
    a.label('CMPS_SAME_SIGN')
    a.mov('R13', 'R26')
    a.emit('SUB R12,R26')                # R26 = a - b
    a.mov('R26', 'R27')
    a.shr('R27', 15)
    a.tst('R27')
    a.jnz('CMPS_LT')
    a.label('CMPS_GT')
    a.li('R12', 1)
    a.ret()
    a.label('CMPS_LT')
    a.li('R12', 0xFFFF)
    a.ret()

    # BFETCH: R10 base, R11 index -> R12 packed byte.
    # Preserves R10/R11.  Clobbers R26/R27.
    a.label('BFETCH')
    a.mov('R11', 'R12')
    a.shr('R12', 1)
    a.emit('ADD R10,R12')
    a.emit('LOAD R12,R12')
    a.mov('R11', 'R27')
    a.andi('R27', 1)
    a.tst('R27')
    a.jz('BF_LOW')
    a.shr('R12', 8)
    a.label('BF_LOW')
    a.andi('R12', 255)
    a.ret()

    # BSTORE: R10 base, R11 index, R12 value -> packed byte.
    # Preserves R10/R11/R12.  Clobbers R14/R26/R27.
    a.label('BSTORE')
    a.mov('R11', 'R27')
    a.shr('R27', 1)
    a.emit('ADD R10,R27')                # R27 = word address
    a.mov('R11', 'R14')
    a.andi('R14', 1)
    a.push('R27')                        # jump clobbers R27;
    a.tst('R14')                         # push would clobber flags
    a.jnz('BS_ODD')
    a.pop('R27')
    a.emit('LOAD R27,R14')               # preserve high byte
    a.andi('R14', 0xFF00)
    a.emit('OR R12,R14')
    a.emit('STORE R14,R27')
    a.ret()
    a.label('BS_ODD')
    a.pop('R27')
    a.emit('LOAD R27,R14')               # preserve low byte
    a.andi('R14', 255)
    a.mov('R12', 'R26')
    a.shl('R26', 8)
    a.emit('OR R26,R14')
    a.emit('STORE R14,R27')
    a.ret()

    # PUTS_SUB: R10 packed NUL-terminated string -> console.
    a.label('PUTS_SUB')
    a.push('R30')
    a.li('R11', 0)
    a.label('PUTS_LOOP')
    a.call('BFETCH')
    a.tst('R12')
    a.jz('PUTS_DONE')
    a.emit('STORE R12,R0')
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.inc('R11')
    a.jmp('PUTS_LOOP')
    a.label('PUTS_DONE')
    a.pop('R30')
    a.ret()

    # PUTSN_SUB: R10 packed bytes, R11 start, R13 count.
    a.label('PUTSN_SUB')
    a.push('R30')
    a.mov('R11', 'R14')
    a.emit('ADD R13,R14')                # end index
    a.label('PUTSN_LOOP')
    a.cmpr('R11', 'R14')
    a.jnc('PUTSN_DONE')
    a.call('BFETCH')
    a.emit('STORE R12,R0')
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.inc('R11')
    a.jmp('PUTSN_LOOP')
    a.label('PUTSN_DONE')
    a.pop('R30')
    a.ret()

    # PUTU_SUB: R12 unsigned decimal -> console (no newline).
    a.label('PUTU_SUB')
    a.mov('R12', 'R10')
    a.li('R11', 0)                       # started flag
    for power in (10000, 1000, 100, 10):
        a.li('R13', 0)                   # digit
        a.label(f'PUTU_SUB_{power}')
        a.cmpi('R10', power)
        a.jc(f'PUTU_OUT_{power}')        # value < power
        a.li('R26', power)
        a.emit('SUB R10,R26')            # R26 = value - power
        a.mov('R26', 'R10')
        a.inc('R13')
        a.jmp(f'PUTU_SUB_{power}')
        a.label(f'PUTU_OUT_{power}')
        a.tst('R13')
        a.jnz(f'PUTU_PRINT_{power}')
        a.tst('R11')
        a.jz(f'PUTU_SKIP_{power}')
        a.label(f'PUTU_PRINT_{power}')
        a.li('R11', 1)
        a.li('R26', 48)
        a.emit('ADD R26,R13')
        a.emit('STORE R13,R0')
        if app.uses_dos:
            a.emit('STORE R13,R25')  # UART mirror (shell)
        a.label(f'PUTU_SKIP_{power}')
    a.li('R26', 48)
    a.emit('ADD R26,R10')
    a.emit('STORE R10,R0')
    if app.uses_dos:
        a.emit('STORE R10,R25')  # UART mirror (shell)
    a.ret()

    # PUTN_SUB: R12 signed decimal -> console.
    a.label('PUTN_SUB')
    a.push('R30')
    a.mov('R12', 'R27')
    a.shr('R27', 15)
    a.tst('R27')
    a.jz('PUTN_POS')
    a.li('R27', 45)
    a.emit('STORE R27,R0')
    if app.uses_dos:
        a.emit('STORE R27,R25')  # UART mirror (shell)
    a.li('R26', 0)
    a.emit('SUB R26,R12')
    a.label('PUTN_POS')
    a.call('PUTU_SUB')
    a.pop('R30')
    a.ret()

    # PUTX_SUB: R12 as 4 hex digits -> console.
    a.label('PUTX_SUB')
    a.mov('R12', 'R10')
    for shift in (12, 8, 4, 0):
        a.mov('R10', 'R12')
        if shift:
            a.shr('R12', shift)
        a.andi('R12', 15)
        a.cmpi('R12', 10)
        a.jc(f'PUTX_DIG_{shift}')
        a.li('R26', 55)
        a.emit('ADD R26,R12')
        a.jmp(f'PUTX_OUT_{shift}')
        a.label(f'PUTX_DIG_{shift}')
        a.li('R26', 48)
        a.emit('ADD R26,R12')
        a.label(f'PUTX_OUT_{shift}')
        a.emit('STORE R12,R0')
        if app.uses_dos:
            a.emit('STORE R12,R25')  # UART mirror (shell)
    a.ret()

    # READLINE_SUB: R10 buffer, R11 max -> R12 length.
    # Echoes input, backspace edits, Enter ends (echoes newline),
    # packed bytes NUL-terminated.  Special keys ignored.
    a.label('READLINE_SUB')
    a.push('R30')
    a.mov('R10', 'R13')                  # buffer
    a.mov('R11', 'R15')                  # max
    a.li('R14', 0)                       # length
    a.label('RL_LOOP')
    a.push('R13')
    a.push('R14')
    a.push('R15')
    a.li('R1', 0xF001)
    a.call('API_CALL')
    a.pop('R15')
    a.pop('R14')
    a.pop('R13')
    a.mov('R1', 'R12')
    a.cmpi('R12', 256)
    a.jnc('RL_LOOP')                     # special key: ignore
    a.cmpi('R12', 13)
    a.jz('RL_DONE')
    a.cmpi('R12', 10)
    a.jz('RL_DONE')
    a.cmpi('R12', 8)
    a.jz('RL_BS')
    a.cmpi('R12', 127)
    a.jz('RL_BS')
    a.cmpi('R12', 32)
    a.jc('RL_LOOP')                      # control chars ignored
    a.mov('R15', 'R27')
    a.dec('R27')                         # max - 1
    a.cmpr('R14', 'R27')
    a.jnc('RL_LOOP')                     # full
    a.mov('R13', 'R10')
    a.mov('R14', 'R11')
    a.push('R13')
    a.push('R14')
    a.push('R15')
    a.call('BSTORE')
    a.pop('R15')
    a.pop('R14')
    a.pop('R13')
    a.emit('STORE R12,R0')               # echo (R12 preserved)
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.inc('R14')
    a.jmp('RL_LOOP')
    a.label('RL_BS')
    a.tst('R14')
    a.jz('RL_LOOP')
    a.dec('R14')
    a.li('R12', 8)
    a.emit('STORE R12,R0')
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.li('R12', 32)
    a.emit('STORE R12,R0')
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.li('R12', 8)
    a.emit('STORE R12,R0')
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.jmp('RL_LOOP')
    a.label('RL_DONE')
    a.mov('R13', 'R10')
    a.mov('R14', 'R11')
    a.li('R12', 0)
    a.push('R14')                        # BSTORE clobbers R14
    a.call('BSTORE')
    a.pop('R14')
    a.li('R12', 10)
    a.emit('STORE R12,R0')
    if app.uses_dos:
        a.emit('STORE R12,R25')  # UART mirror (shell)
    a.mov('R14', 'R12')
    a.pop('R30')
    a.ret()

    # RAND_SUB: R12 n -> R12 in [0,n), or raw byte if n=0.
    a.label('RAND_SUB')
    a.push('R30')
    a.mov('R12', 'R15')
    a.li('R26', 'VMVARS')
    a.emit('LOAD R26,R12')               # state
    a.li('R13', 25173)
    a.call('MUL16')
    a.li('R26', 13849)
    a.emit('ADD R26,R12')
    a.li('R26', 'VMVARS')
    a.emit('STORE R12,R26')
    a.shr('R12', 8)
    a.tst('R15')
    a.jz('RAND_DONE')
    a.mov('R15', 'R13')
    a.call('DIVMOD')
    a.mov('R13', 'R12')                  # remainder
    a.label('RAND_DONE')
    a.pop('R30')
    a.ret()

    # MEMSETB_SUB: R10 buf, R11 offset, R12 value, R13 count.
    a.label('MEMSETB_SUB')
    a.push('R30')
    a.mov('R12', 'R15')                  # value
    a.mov('R11', 'R9')                   # index
    a.mov('R13', 'R16')
    a.emit('ADD R9,R16')                 # end index
    a.label('MS_LOOP')
    a.cmpr('R9', 'R16')
    a.jnc('MS_DONE')
    a.mov('R9', 'R11')
    a.mov('R15', 'R12')
    a.call('BSTORE')
    a.inc('R9')
    a.jmp('MS_LOOP')
    a.label('MS_DONE')
    a.pop('R30')
    a.ret()

    # MEMCPYB_SUB: R10 dst, R11 doff, R12 src, R14 soff,
    # R15 count (overlap-safe).  R6 doff, R7 soff, R8 value,
    # R9 src base, R13 dst base, R16 index.
    a.label('MEMCPYB_SUB')
    a.push('R30')
    a.mov('R10', 'R13')
    a.mov('R11', 'R6')
    a.mov('R12', 'R9')
    a.mov('R14', 'R7')
    a.mov('R13', 'R10')
    a.shl('R10', 1)
    a.emit('ADD R6,R10')                 # dst byte position
    a.mov('R9', 'R12')
    a.shl('R12', 1)
    a.emit('ADD R7,R12')                 # src byte position
    a.cmpr('R12', 'R10')
    a.jnc('MC_FORWARD')                  # src >= dst: forward
    a.mov('R12', 'R26')
    a.emit('ADD R15,R26')
    a.cmpr('R10', 'R26')
    a.jnc('MC_FORWARD')                  # dst >= src+count
    a.mov('R15', 'R16')                  # backward
    a.label('MC_BACK')
    a.tst('R16')
    a.jz('MC_DONE')
    a.dec('R16')
    a.mov('R9', 'R10')
    a.mov('R7', 'R11')
    a.emit('ADD R16,R11')
    a.call('BFETCH')
    a.mov('R12', 'R8')
    a.mov('R13', 'R10')
    a.mov('R6', 'R11')
    a.emit('ADD R16,R11')
    a.mov('R8', 'R12')
    a.call('BSTORE')
    a.jmp('MC_BACK')
    a.label('MC_FORWARD')
    a.li('R16', 0)
    a.label('MC_FWD')
    a.cmpr('R16', 'R15')
    a.jnc('MC_DONE')
    a.mov('R9', 'R10')
    a.mov('R7', 'R11')
    a.emit('ADD R16,R11')
    a.call('BFETCH')
    a.mov('R12', 'R8')
    a.mov('R13', 'R10')
    a.mov('R6', 'R11')
    a.emit('ADD R16,R11')
    a.mov('R8', 'R12')
    a.call('BSTORE')
    a.inc('R16')
    a.jmp('MC_FWD')
    a.label('MC_DONE')
    a.pop('R30')
    a.ret()

    # STRLENB_SUB: R10 packed string -> R12 length.
    a.label('STRLENB_SUB')
    a.push('R30')
    a.li('R11', 0)
    a.label('SL_LOOP')
    a.call('BFETCH')
    a.tst('R12')
    a.jz('SL_DONE')
    a.inc('R11')
    a.jmp('SL_LOOP')
    a.label('SL_DONE')
    a.mov('R11', 'R12')
    a.pop('R30')
    a.ret()

    if app is not None and app.uses_gfx:
        gfx_subroutines(a)

    # API_CALL: SYSCALL with R1=fn, R2..R4 args; preserves VM
    # registers R18-R25, R28, R29, R30; result in R1.
    a.label('API_CALL')
    for i, reg in enumerate(
            ('R17', 'R18', 'R19', 'R20', 'R21', 'R22', 'R23', 'R24',
             'R25', 'R28', 'R29', 'R30')):
        a.li('R26', f'VMVARS+{2 + i}')
        a.emit(f'STORE {reg},R26')
    a.emit('SYSCALL')
    for i, reg in enumerate(
            ('R17', 'R18', 'R19', 'R20', 'R21', 'R22', 'R23', 'R24',
             'R25', 'R28', 'R29', 'R30')):
        a.li('R26', f'VMVARS+{2 + i}')
        a.emit(f'LOAD R26,{reg}')
    a.li('R0', 32767)
    a.ret()
    return a


def packed_words(data):
    if len(data) % 2:
        data += b'\0'
    return [data[i] | data[i + 1] << 8
            for i in range(0, len(data), 2)]


def emit_source(app):
    lines = [
        f'; {app.name} - {app.title}',
        '; Generated by programs/gen_apps.py from '
        f'programs/src/{app.name.lower()}.py - do not edit.',
        '; Shared bytecode VM runtime + app bytecode in data.',
        f'; Bytecode {len(app.code)} bytes, data '
        f'{app.data_words} words.',
        'DATAORG 4096',
    ]
    def data_region(off, label, words):
        lines.append(f'DATAORG {4096 + off}')
        if words:
            lines.append(f'{label}: WORD {words[0]}')
            lines.extend(f'        WORD {w}' for w in words[1:])
        else:
            lines.append(f'{label}: WORD 0')
    data_region(0, 'DATA_START', [0] * max(1, len(app.globals)))
    for s in app.strings:
        data_region(app.s_off[s], f'STR_{app.s_off[s]}',
                    packed_words(s.encode('latin-1') + b'\0'))
    data_region(app.bc_off, 'BYTECODE',
                packed_words(bytes(app.code)))
    if app.uses_dos and not app.uses_gfx:
        # DOSCALL sits after the gfx opcodes; pad those slots.
        table = OPS[:BASE_OPS] + ['EXIT'] * (len(OPS) - BASE_OPS - 1) \
            + ['DOSCALL']
    elif app.uses_dos:
        table = OPS
    elif app.uses_gfx:
        table = OPS[:-1]
    else:
        table = OPS[:BASE_OPS]
    data_region(app.jmptab_off, 'JMPTAB', [f'H_{op}' for op in table])
    data_region(app.vars_off, 'VMVARS', [12345, 0])
    # Buffers/arrays/stacks live from here; zeroed at entry.
    data_region(app.buffers_off, 'BUFFERS_START', [0])
    lines.append('CODEORG 0')
    asm = vm_subroutines(vm_runtime(app), app)
    lines.extend(asm.lines)
    return '\n'.join(lines) + '\n'


# name -> title; source in programs/src/<name.lower()>.py
APPS = {}


def register(name, title):
    APPS[name] = title


def build_app(name):
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, 'src', name.lower() + '.py')) as f:
        source = f.read()
    # '# include file.py' lines splice a shared source file in.
    out = []
    for ln in source.splitlines(True):
        if ln.startswith('# include '):
            inc = ln.split()[2]
            with open(os.path.join(here, 'src', inc)) as f:
                out.append(f.read())
        else:
            out.append(ln)
    source = ''.join(out)
    app = App(name, APPS[name], source)
    compile_app(app)
    return app


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    only = sys.argv[1:] or list(APPS)
    for name in only:
        app = build_app(name)
        out = os.path.join(here, name.lower() + '.f00')
        with open(out, 'w') as f:
            f.write(emit_source(app))
        print(f'{name}: bytecode {len(app.code)} bytes, '
              f'data {app.data_words} words -> {out}')


register('EDIT', 'nano-like editor')
register('TESTVM', 'VM exerciser')
register('VI', 'vi-like modal editor')
register('CALC', 'SuperCalc-style spreadsheet')
register('WORDPRO', 'WordPro-lite word processor')
register('BASIC', 'BASIC interpreter')
register('FORTH', 'Forth system')
register('ELIZA', 'DOCTOR-style conversation program')
register('ADVENT', 'Colossal Cave adventure')
register('BLOCKS', 'falling blocks game')
register('DISASM', 'disassembler')
register('RPN', 'RPN calculator')
register('CAL', 'calendar')
register('TERM', 'UART terminal + XMODEM')
register('WC', 'word count')
register('SORT', 'sort lines')
register('GREP', 'grep')
register('HEX', 'hex editor')
register('SNAKE', 'snake game')
register('MUSIC', 'AY 3-channel music demo')
register('ROBOTS', 'robots game')
register('TREK', 'Star Trek game')
register('GALAXIAN', 'colour formation shooter')
register('PACMAN', 'colour maze chase')
register('GRIDFIRE', 'colour grid shooter')
register('KIP', 'Commander Kip bitmap platformer')
register('JUNE', 'June of the Jungle bitmap platformer')
register('COMMAND', 'DOS shell overlay')
register('CMDIO', 'DOS shell DIR/TYPE/DEL/FREE overlay')
register('CMDUTIL', 'DOS shell COPY/MD/RD/FORMAT overlay')
register('CMDBAT', 'DOS shell batch overlay')

if __name__ == '__main__':
    main()
