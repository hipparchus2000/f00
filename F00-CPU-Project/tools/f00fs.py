#!/usr/bin/env python3
"""FAT16 disk-image host tools + .F00 program-file builder for f00 DOS.

The DOS disk is a plain FAT16 volume (no partition table): standard
BPB, 2 FATs, 512 root-directory entries, cluster size scaled with
volume size so the cluster count stays in the FAT16 range
(4085..65524).  Images are sparse host files, 10 MB by default and
flexible up to 32 GB; a FAT16 volume caps at 2 GB, so on a larger
image the filesystem occupies the first 2 GB and the rest is unused
(stated honestly rather than pretending FAT16 stretches to 32 GB).
Subdirectories and 8.3 names are supported; paths may use
/ or backslash separators (for example APPS/EDIT.F00).  The image should mount as FAT16 on a PC;
that interchange is by construction (standard BPB/FAT/root layout),
verified here by independent re-parsing in the tests.

.F00 program file format (16-byte header, then little-endian words):

    0  magic b'F00P'      4  entry u16 LE      (0x2000)
    6  code_words u16     8  data_addr u16 LE  (0x3000)
    10 data_words u16     12 reserved, 4 zero bytes
    16 code words LE, then data words LE

Library programs are reassembled for the DOS layout by
build_program(): every CODEORG/DATAORG address moves up 8192 words
(code 0 -> 0x2000 entry, data 0x1000 -> 0x3000, monitor load area
0x2000 -> 0x4000 and its re-entry 16 -> 8208), R0 points at CONSOLE
(0x7FF9 = 32761) instead of UART (0x7FFF = 32767), and the halt
self-jump becomes LOADIMM R1,0 / SYSCALL (exit to the DOS trap
handler; R1=0xF001..0xF006 is a DOS API call).  For the
monitor, hardcoded load-area immediates (LOADIMM ..,8192) also move
to 16384, matching its shifted LOADAREA marker.

CLI:
    f00fs.py mkfs IMAGE [--size-mb N | --size-bytes N]
    f00fs.py add IMAGE FILE [--name NAME]
    f00fs.py ls IMAGE [DIRECTORY]
    f00fs.py mkdir IMAGE NAME
    f00fs.py extract IMAGE NAME [OUTPUT|-]
    f00fs.py install IMAGE [--programs-dir DIR] [--size-mb N]
    f00fs.py info IMAGE
    f00fs.py bootimage IMAGE [--size-mb N]
"""
import argparse
import os
import re
import struct
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from f00_golden import assemble  # noqa: E402

SECTOR = 512
ROOT_ENTRIES = 512
NFATS = 2
DEFAULT_SIZE = 10 * 1024 * 1024
MAX_IMAGE_SIZE = 32 * 1024 ** 3
VOLUME_CAP = 2_000_000_000          # FAT16 volume cap: 2 GB
FAT16_MIN_CLUSTERS = 4085
FAT16_MAX_CLUSTERS = 65524
ENTRY_ADDR = 0x2000
DATA_ADDR = 0x3000
PROGRAMS = ('hangman', 'guess', 'wumpus', 'quiz', 'banner', 'monitor',
            'edit', 'vi', 'calc', 'wordpro', 'basic', 'forth', 'eliza', 'advent', 'trek', 'robots', 'snake', 'blocks', 'hex', 'grep', 'sort', 'wc', 'term',
            'cal', 'rpn', 'disasm', 'music', 'galaxian', 'pacman',
            'gridfire', 'kip', 'june')
GAMES = ('hangman', 'guess', 'wumpus', 'quiz', 'banner', 'eliza',
         'advent', 'trek', 'robots', 'snake', 'blocks', 'galaxian',
         'pacman', 'gridfire', 'kip', 'june')
APPS = tuple(p for p in PROGRAMS if p not in GAMES)
SHELL = ('command', 'cmdio', 'cmdutil', 'cmdbat')

_NAME_RE = re.compile(r"^[A-Z0-9$%'\-_@~`!(){}^#&]{1,8}"
                      r"(\.[A-Z0-9$%'\-_@~`!(){}^#&]{1,3})?$")
_RESERVED = {'CON', 'PRN', 'AUX', 'NUL'} | \
    {f'COM{i}' for i in range(1, 10)} | {f'LPT{i}' for i in range(1, 10)}


def _geometry(total_sectors):
    """(sectors_per_cluster, fat_sectors, cluster_count)."""
    root_sectors = ROOT_ENTRIES * 32 // SECTOR
    for spc in (1, 2, 4, 8, 16, 32, 64):
        fat_sectors = 1
        for _ in range(16):                      # converge FAT size
            data = total_sectors - 1 - root_sectors - NFATS * fat_sectors
            clusters = data // spc
            need = -(-(clusters + 2) * 2 // SECTOR)
            if need == fat_sectors:
                break
            fat_sectors = need
        if clusters <= FAT16_MAX_CLUSTERS:
            if clusters < FAT16_MIN_CLUSTERS:
                raise ValueError(
                    f'volume too small for FAT16 ({clusters} clusters '
                    f'< {FAT16_MIN_CLUSTERS}); use at least ~4 MB')
            return spc, fat_sectors, clusters
    raise ValueError('volume too large for FAT16 even at 64-sector '
                     'clusters (cap is 2 GB)')


def mkfs(path, size_bytes=DEFAULT_SIZE):
    """Create a sparse FAT16 image at path.  Returns info dict.

    The file is truncated to size_bytes (sparse); the BPB volume is
    min(size_bytes, 2 GB).  Only the boot sector, FAT heads and
    (zeroed) root directory are actually written.
    """
    if not 0 < size_bytes <= MAX_IMAGE_SIZE:
        raise ValueError(f'image size {size_bytes} out of range '
                         f'(max 32 GB)')
    volume = min(size_bytes, VOLUME_CAP)
    total_sectors = volume // SECTOR
    spc, fat_sectors, clusters = _geometry(total_sectors)

    boot = bytearray(SECTOR)
    boot[0:3] = b'\xeb\x3c\x90'
    boot[3:11] = b'F00DOS  '
    struct.pack_into('<H', boot, 11, SECTOR)     # bytes/sector
    boot[13] = spc
    struct.pack_into('<H', boot, 14, 1)          # reserved sectors
    boot[16] = NFATS
    struct.pack_into('<H', boot, 17, ROOT_ENTRIES)
    struct.pack_into('<H', boot, 19,
                     total_sectors if total_sectors < 65536 else 0)
    boot[21] = 0xF8                              # media
    struct.pack_into('<H', boot, 22, fat_sectors)
    struct.pack_into('<H', boot, 24, 63)         # sectors/track
    struct.pack_into('<H', boot, 26, 255)        # heads
    struct.pack_into('<I', boot, 28, 0)          # hidden
    struct.pack_into('<I', boot, 32,
                     total_sectors if total_sectors >= 65536 else 0)
    boot[36] = 0x80                              # drive number
    boot[38] = 0x29                              # extended boot sig
    struct.pack_into('<I', boot, 39, 0xF00D0516)  # volume id
    boot[43:54] = b'F00DOS     '
    boot[54:62] = b'FAT16   '
    boot[510:512] = b'\x55\xaa'

    fat_head = struct.pack('<HH', 0xFFF8, 0xFFFF)
    with open(path, 'w+b') as f:
        f.truncate(size_bytes)                   # sparse
        f.seek(0)
        f.write(boot)
        for i in range(NFATS):
            f.seek((1 + i * fat_sectors) * SECTOR)
            f.write(fat_head)                    # rest stays zero
        root_off = (1 + NFATS * fat_sectors) * SECTOR
        f.seek(root_off)
        f.write(bytes(ROOT_ENTRIES * 32))        # zeroed root dir
    return info(path)


def _parse_bpb(f):
    f.seek(0)
    boot = f.read(SECTOR)
    if len(boot) < SECTOR or boot[510:512] != b'\x55\xaa':
        raise ValueError('not a FAT image (no 0x55AA boot signature)')
    bps, = struct.unpack_from('<H', boot, 11)
    spc = boot[13]
    reserved, = struct.unpack_from('<H', boot, 14)
    nfats = boot[16]
    root_entries, = struct.unpack_from('<H', boot, 17)
    total16, = struct.unpack_from('<H', boot, 19)
    fat_sectors, = struct.unpack_from('<H', boot, 22)
    total32, = struct.unpack_from('<I', boot, 32)
    if bps != SECTOR or spc == 0 or nfats == 0 or fat_sectors == 0:
        raise ValueError('not a FAT16 image (bad BPB)')
    total = total16 or total32
    root_sectors = root_entries * 32 // SECTOR
    first_root = reserved + nfats * fat_sectors
    first_data = first_root + root_sectors
    clusters = (total - first_data) // spc
    return {
        'bytes_per_sector': bps, 'sectors_per_cluster': spc,
        'reserved_sectors': reserved, 'nfats': nfats,
        'root_entries': root_entries, 'total_sectors': total,
        'fat_sectors': fat_sectors, 'media': boot[21],
        'label': boot[43:54].decode('ascii', 'replace').strip(),
        'fstype': boot[54:62].decode('ascii', 'replace').strip(),
        'first_fat_sector': reserved,
        'first_root_sector': first_root,
        'first_data_sector': first_data,
        'cluster_count': clusters,
        'cluster_bytes': spc * SECTOR,
        'volume_bytes': total * SECTOR,
    }


def info(path):
    """BPB / geometry information for an image."""
    with open(path, 'rb') as f:
        result = _parse_bpb(f)
        result['image_bytes'] = os.fstat(f.fileno()).st_size
    result['path'] = str(path)
    return result


def _check_name(name):
    name = str(name).upper()
    if not _NAME_RE.match(name) or name.split('.')[0] in _RESERVED:
        raise ValueError(f'not a valid 8.3 file name: {name!r}')
    return name


def _split_path(path):
    parts = [x for x in str(path).replace('\\', '/').split('/')
             if x not in ('', '.')]
    if not parts:
        raise ValueError(f'empty path: {path!r}')
    out = []
    for part in parts:
        if part == '..':
            if out:
                out.pop()
        else:
            out.append(_check_name(part))
    if not out:
        raise ValueError(f'empty path: {path!r}')
    return out


def _raw_name(name):
    base, _, ext = name.partition('.')
    return base.ljust(8).encode() + ext.ljust(3).encode()


def _display_name(raw):
    base = raw[:8].decode('ascii', 'replace').strip()
    ext = raw[8:11].decode('ascii', 'replace').strip()
    return f'{base}.{ext}' if ext else base


def _dos_datetime(when=None):
    when = when or datetime.now()
    date = ((max(when.year, 1980) - 1980) << 9) | (when.month << 5) \
        | when.day
    time = (when.hour << 11) | (when.minute << 5) | (when.second // 2)
    return date, time


class _Fat16:
    """Open image with FAT + root directory cached; flush on close."""

    def __init__(self, path):
        self.path = path
        self.f = open(path, 'r+b')
        self.geo = _parse_bpb(self.f)
        g = self.geo
        self.f.seek(g['first_fat_sector'] * SECTOR)
        fat_bytes = self.f.read(g['fat_sectors'] * SECTOR)
        self.fat = list(struct.unpack(
            f'<{len(fat_bytes) // 2}H', fat_bytes))
        self.f.seek(g['first_root_sector'] * SECTOR)
        self.root = bytearray(self.f.read(g['root_entries'] * 32))
        self.dirty = False

    def close(self):
        if self.dirty:
            g = self.geo
            fat_bytes = struct.pack(f'<{len(self.fat)}H', *self.fat)
            for i in range(g['nfats']):
                self.f.seek((g['first_fat_sector']
                             + i * g['fat_sectors']) * SECTOR)
                self.f.write(fat_bytes)
            self.f.seek(g['first_root_sector'] * SECTOR)
            self.f.write(self.root)
            self.f.flush()
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- directory --------------------------------------------------
    def dir_bytes(self, cluster=0):
        if cluster == 0:
            return bytearray(self.root)
        size = len(self.chain(cluster)) * self.geo['cluster_bytes']
        return bytearray(self.read_chain(cluster, size))

    def write_dir(self, cluster, data):
        if cluster == 0:
            self.root = bytearray(data)
        else:
            self.write_chain(self.chain(cluster), bytes(data))
        self.dirty = True

    def entries_in(self, cluster=0):
        """(index, entry-dict) for live files/directories in a dir."""
        raw = self.dir_bytes(cluster)
        for i in range(len(raw) // 32):
            e = raw[i * 32:(i + 1) * 32]
            if e[0] == 0x00:
                break
            if e[0] == 0xE5 or e[11] == 0x0F or e[11] & 0x08:
                continue                 # deleted / LFN / volume
            first, = struct.unpack_from('<H', e, 26)
            size, = struct.unpack_from('<I', e, 28)
            yield i, {'name': _display_name(e[:11]), 'size': size,
                      'first_cluster': first, 'attr': e[11]}

    def entries(self):
        return self.entries_in(0)

    def find_in(self, cluster, name):
        for i, entry in self.entries_in(cluster):
            if entry['name'] == name:
                return i, entry
        return None, None

    def find(self, name):
        return self.find_in(0, name)

    def resolve_dir(self, parts):
        cluster = 0
        for part in parts:
            _i, entry = self.find_in(cluster, part)
            if entry is None or not entry['attr'] & 0x10:
                raise FileNotFoundError(
                    f"directory {'/'.join(parts)} not found")
            cluster = entry['first_cluster']
        return cluster

    def find_path(self, path):
        parts = _split_path(path)
        parent = self.resolve_dir(parts[:-1])
        index, entry = self.find_in(parent, parts[-1])
        return parent, index, entry

    # -- clusters ---------------------------------------------------
    def _cluster_off(self, cluster):
        g = self.geo
        return (g['first_data_sector']
                + (cluster - 2) * g['sectors_per_cluster']) * SECTOR

    def chain(self, first):
        out, seen = [], set()
        cluster = first
        while 2 <= cluster < 0xFFF8:
            if cluster in seen or cluster >= len(self.fat):
                raise ValueError('corrupt FAT chain')
            seen.add(cluster)
            out.append(cluster)
            cluster = self.fat[cluster]
        return out

    def free_chain(self, first):
        for cluster in self.chain(first):
            self.fat[cluster] = 0
        self.dirty = True

    def alloc_chain(self, count):
        free = [c for c in range(2, self.geo['cluster_count'] + 2)
                if self.fat[c] == 0]
        if len(free) < count:
            raise ValueError('disk full')
        chain = free[:count]
        for a, b in zip(chain, chain[1:]):
            self.fat[a] = b
        if chain:
            self.fat[chain[-1]] = 0xFFFF
        self.dirty = True
        return chain

    def read_chain(self, first, size):
        data = bytearray()
        for cluster in self.chain(first):
            self.f.seek(self._cluster_off(cluster))
            data += self.f.read(self.geo['cluster_bytes'])
        return bytes(data[:size])

    def write_chain(self, chain, data):
        cb = self.geo['cluster_bytes']
        for i, cluster in enumerate(chain):
            chunk = data[i * cb:(i + 1) * cb].ljust(cb, b'\0')
            self.f.seek(self._cluster_off(cluster))
            self.f.write(chunk)


def list_files(path, directory=''):
    """Entries in root, or in a subdirectory path such as APPS."""
    with _Fat16(path) as fs:
        cluster = 0
        if directory:
            cluster = fs.resolve_dir(_split_path(directory))
        return [entry for _i, entry in fs.entries_in(cluster)]


def _entry_bytes(name, attr, first_cluster, size):
    date, time = _dos_datetime()
    entry = bytearray(32)
    entry[:11] = _raw_name(name)
    entry[11] = attr
    struct.pack_into('<H', entry, 14, time)
    struct.pack_into('<H', entry, 16, date)
    struct.pack_into('<H', entry, 18, date)
    struct.pack_into('<H', entry, 22, time)
    struct.pack_into('<H', entry, 24, date)
    struct.pack_into('<H', entry, 26, first_cluster)
    struct.pack_into('<I', entry, 28, size)
    return entry


def _free_slot(fs, parent):
    raw = fs.dir_bytes(parent)
    for i in range(len(raw) // 32):
        if raw[i * 32] in (0x00, 0xE5):
            return raw, i
    if parent == 0:
        raise ValueError('root directory full')
    # Extend subdirectory by one zeroed cluster.
    chain = fs.chain(parent)
    new = fs.alloc_chain(1)[0]
    fs.fat[chain[-1]] = new
    fs.write_chain([new], b'\0' * fs.geo['cluster_bytes'])
    raw = fs.dir_bytes(parent)
    return raw, len(raw) // 32 - fs.geo['cluster_bytes'] // 32


def mkdir(path, name):
    """Create a subdirectory (parents must exist)."""
    parts = _split_path(name)
    with _Fat16(path) as fs:
        parent = fs.resolve_dir(parts[:-1])
        _i, old = fs.find_in(parent, parts[-1])
        if old is not None:
            if old['attr'] & 0x10:
                return {'name': '/'.join(parts), 'size': 0}
            raise ValueError(f"{parts[-1]} exists and is not a directory")
        cluster = fs.alloc_chain(1)[0]
        raw = bytearray(fs.geo['cluster_bytes'])
        raw[0:32] = _entry_bytes('.', 0x10, cluster, 0)
        # _raw_name('.') is not valid 8.3; patch dot entries directly.
        raw[0:11] = b'.          '
        raw[32:64] = _entry_bytes('..', 0x10, parent, 0)
        raw[32:43] = b'..         '
        fs.write_chain([cluster], bytes(raw))
        raw, index = _free_slot(fs, parent)
        raw[index * 32:(index + 1) * 32] = _entry_bytes(
            parts[-1], 0x10, cluster, 0)
        fs.write_dir(parent, raw)
    return {'name': '/'.join(parts), 'size': 0}


def add_file(path, name, data):
    """Add (or replace) a file; name may be APPS/EDIT.F00."""
    parts = _split_path(name)
    leaf = parts[-1]
    data = bytes(data)
    with _Fat16(path) as fs:
        parent = fs.resolve_dir(parts[:-1])
        index, old = fs.find_in(parent, leaf)
        if old is not None and old['attr'] & 0x10:
            raise ValueError(f'{name} is a directory')
        raw = None
        if old is None:
            raw, index = _free_slot(fs, parent)
        cb = fs.geo['cluster_bytes']
        needed = -(-len(data) // cb) if data else 0
        free = sum(1 for c in range(2, fs.geo['cluster_count'] + 2)
                   if fs.fat[c] == 0)
        reusable = len(fs.chain(old['first_cluster'])) if old else 0
        if free + reusable < needed:
            raise ValueError('disk full')
        if old is not None:
            fs.free_chain(old['first_cluster'])
            raw = fs.dir_bytes(parent)
        chain = fs.alloc_chain(needed) if data else []
        fs.write_chain(chain, data)
        raw[index * 32:(index + 1) * 32] = _entry_bytes(
            leaf, 0x20, chain[0] if chain else 0, len(data))
        fs.write_dir(parent, raw)
    return {'name': '/'.join(parts), 'size': len(data)}


def extract_file(path, name):
    """Bytes of a file; name may include subdirectories."""
    with _Fat16(path) as fs:
        _parent, _i, entry = fs.find_path(name)
        if entry is None:
            raise FileNotFoundError(f'{name} not in {path}')
        if entry['attr'] & 0x10:
            raise ValueError(f'{name} is a directory')
        return fs.read_chain(entry['first_cluster'], entry['size'])


read_file = extract_file


def delete_file(path, name):
    """Delete a file (not a directory); True if it existed."""
    with _Fat16(path) as fs:
        parent, index, entry = fs.find_path(name)
        if entry is None:
            return False
        if entry['attr'] & 0x10:
            raise ValueError(f'{name} is a directory')
        fs.free_chain(entry['first_cluster'])
        raw = fs.dir_bytes(parent)
        raw[index * 32] = 0xE5
        fs.write_dir(parent, raw)
        return True


# ------------------------------------------------------------------
# .F00 program files
def transform_source(source_text, monitor=None):
    """Rewrite a library program source for the DOS layout.

    monitor=None auto-detects the monitor (LOADAREA/REENTRY labels).
    """
    if monitor is None:
        monitor = bool(re.search(r'^\s*(LOADAREA|REENTRY)\s*:',
                                 source_text, re.M))
    out = []
    for line in source_text.splitlines():
        code, sep, comment = line.partition(';')
        # CODEORG/DATAORG: code 0->0x2000, data 0x1000->0x3000,
        # monitor re-entry 16->8208, load area 0x2000->0x4000.
        code = re.sub(
            r'\b(CODEORG|DATAORG)\s+(0x[0-9A-Fa-f]+|\d+)',
            lambda m: f'{m.group(1)} {int(m.group(2), 0) + 8192}',
            code)
        # R0: UART 0x7FFF -> CONSOLE 0x7FF9
        code = re.sub(r'\bLOADIMM\s+R0\s*,\s*(?:32767|0x7FFF)\b',
                      'LOADIMM R0,32761', code, flags=re.I)
        if monitor:
            # Hardcoded load-area address follows LOADAREA to 0x4000;
            # a hardcoded re-entry reference follows REENTRY.
            code = re.sub(r'\b(LOADIMM\s+R\d+\s*,\s*)8192\b',
                          r'\g<1>16384', code, flags=re.I)
            code = re.sub(r'\b(LOADIMM\s+R\d+\s*,\s*)16\b',
                          r'\g<1>8208', code, flags=re.I)
        # Halt self-jump -> exit to DOS (SYSCALL with R1=0; R1 in
        # 0xF001..0xF006 is a DOS API call, see dos/README.md).
        code = re.sub(r'\bJUMPRIMM\s+HALT\b',
                      'LOADIMM R1,0\n        SYSCALL', code,
                      flags=re.I)
        out.append(code + sep + comment if sep else code)
    return '\n'.join(out) + '\n'


def build_program(source_text, monitor=None):
    """Assemble library source into .F00 program-file bytes."""
    imem, dmem, _symbols = assemble(
        transform_source(source_text, monitor=monitor))
    if not imem or min(imem) != ENTRY_ADDR:
        raise ValueError(f'program code must start at {ENTRY_ADDR:#x}, '
                         f'got {min(imem) if imem else None}')
    code_words = max(imem) - ENTRY_ADDR + 1
    if code_words > 0x1000:
        raise ValueError('program code exceeds 0x2000-0x2FFF')
    if dmem:
        if min(dmem) != DATA_ADDR:
            raise ValueError(f'program data must start at '
                             f'{DATA_ADDR:#x}, got {min(dmem):#x}')
        data_words = max(dmem) - DATA_ADDR + 1
        if data_words > 0x1000:
            raise ValueError('program data exceeds 0x3000-0x3FFF')
    else:
        data_words = 0
    header = struct.pack('<4sHHHH4s', b'F00P', ENTRY_ADDR, code_words,
                         DATA_ADDR, data_words, b'\0' * 4)
    code = struct.pack(f'<{code_words}H',
                       *(imem.get(ENTRY_ADDR + i, 0)
                         for i in range(code_words)))
    data = struct.pack(f'<{data_words}H',
                       *(dmem.get(DATA_ADDR + i, 0)
                         for i in range(data_words)))
    return header + code + data


def parse_program(data):
    """Header dict + code/data word lists from .F00 bytes."""
    if len(data) < 16 or data[:4] != b'F00P':
        raise ValueError('not a .F00 program file (bad magic)')
    entry, code_words, data_addr, data_words = struct.unpack(
        '<HHHH', data[4:12])
    need = 16 + (code_words + data_words) * 2
    if len(data) < need:
        raise ValueError('.F00 file truncated')
    words = struct.unpack(f'<{code_words + data_words}H',
                          data[16:need])
    return {'entry': entry, 'code_words': code_words,
            'data_addr': data_addr, 'data_words': data_words,
            'code': list(words[:code_words]),
            'data': list(words[code_words:])}


README_TXT = (
    'F00 DOS DISK\r\n'
    '============\r\n'
    'Prompt shows drive and folder, e.g. A:\\> or A:\\GAMES>\r\n'
    'Programs live in APPS and GAMES; PATH finds them by bare name,\r\n'
    'e.g. EDIT NOTE.TXT or KIP.  CD APPS, CD .., DIR, TYPE file.\r\n'
    'Editors: EDIT (nano-like) VI WORDPRO CALC (spreadsheet)\r\n'
    'Languages: BASIC FORTH\r\n'
    'Games: HANGMAN GUESS WUMPUS QUIZ ADVENT TREK ROBOTS ELIZA\r\n'
    '       SNAKE BLOCKS BANNER GALAXIAN PACMAN GRIDFIRE\r\n'
    'Bitmap: KIP (Commander Kip) JUNE (June of the Jungle)\r\n'
    'Sound: MUSIC (AY 3-channel demo, HDMI/WebAudio)\r\n'
    'Utilities: HEX GREP SORT WC TERM CAL RPN DISASM MONITOR\r\n'
    'MD/RD make/remove folders. COPY/DEL/DIR take wildcards.\r\n'
    'Batch files: NAME.BAT, %1-%4, GOTO, CALL, ECHO, SHIFT.\r\n'
    'A:\\AUTOEXEC.BAT runs at boot. TAB completes, up-arrow recalls.\r\n'
    'Files on A: (SD) or R: (RAM disk), 8.3 names.\r\n'
    '.F00 format: 16-byte F00P header, code at 2000 hex,\r\n'
    'data at 3000 hex, R0 = CONSOLE (7FF9 hex).\r\n'
)


def install_programs(image_path, programs_dir=None,
                     size_bytes=DEFAULT_SIZE):
    """Put shell overlays, APPS/GAMES library + README.TXT on image.

    Creates the image (mkfs, size_bytes) if it does not exist.
    Returns installed paths (for example APPS/EDIT.F00).
    """
    if programs_dir is None:
        programs_dir = os.path.join(
            os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))), 'programs')
    if not os.path.exists(image_path):
        mkfs(image_path, size_bytes)
    mkdir(image_path, 'APPS')
    mkdir(image_path, 'GAMES')
    names = []
    for prog in SHELL:
        with open(os.path.join(programs_dir, prog + '.f00')) as f:
            blob = build_program(f.read())
        name = prog.upper() + '.F00'
        add_file(image_path, name, blob)
        names.append(name)
    for prog in PROGRAMS:
        with open(os.path.join(programs_dir, prog + '.f00')) as f:
            blob = build_program(f.read(), monitor=(prog == 'monitor'))
        folder = 'GAMES' if prog in GAMES else 'APPS'
        name = f'{folder}/{prog.upper()}.F00'
        add_file(image_path, name, blob)
        names.append(name)
    add_file(image_path, 'README.TXT', README_TXT.encode('ascii'))
    names.append('README.TXT')
    return names


def build_dos_sys(dos_path=None):
    """Assemble dos/dos.f00 into the DOS.SYS memory image (words
    0x0000..0x1FFF little-endian, gaps zero-filled)."""
    if dos_path is None:
        dos_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'dos', 'dos.f00')
    with open(dos_path) as f:
        imem, dmem, _ = assemble(f.read())
    words = [0] * 0x2000
    for addr, word in list(imem.items()) + list(dmem.items()):
        if addr >= 0x2000:
            raise ValueError(f'DOS image word at {addr:#x} beyond 0x2000')
        words[addr] = word & 0xFFFF
    return struct.pack('<' + 'H' * len(words), *words)


def boot_rom_words(boot_path=None):
    """Assemble dos/boot.f00, return words to load at 0x6000."""
    if boot_path is None:
        boot_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'dos', 'boot.f00')
    with open(boot_path) as f:
        imem, dmem, _ = assemble(f.read())
    lo, hi = min(imem), max(imem)
    if lo != 0x6000:
        raise ValueError(f'boot ROM org {lo:#x}, expected 0x6000')
    return [imem.get(a, 0) for a in range(lo, hi + 1)]


def boot_rom_data(boot_path=None):
    """Boot ROM data words (strings) as addr->word dict."""
    if boot_path is None:
        boot_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'dos', 'boot.f00')
    with open(boot_path) as f:
        _, dmem, _ = assemble(f.read())
    return dmem


def make_boot_image(image_path, size_bytes=DEFAULT_SIZE):
    """Create a bootable DOS disk image: mkfs + program library +
    DOS.SYS.  Returns installed file names."""
    mkfs(image_path, size_bytes)
    # DOS.SYS first: low clusters + first root entry, so the
    # boot ROM finds and loads it with the fewest SD reads
    add_file(image_path, 'DOS.SYS', build_dos_sys())
    names = ['DOS.SYS'] + install_programs(image_path)
    return names


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog='f00fs.py', description='FAT16 image tools for f00 DOS')
    sub = parser.add_subparsers(dest='cmd', required=True)

    def size_args(p):
        p.add_argument('--size-mb', type=float, default=10,
                       help='image size in MiB (default 10)')
        p.add_argument('--size-bytes', type=int, default=None,
                       help='image size in bytes (overrides --size-mb)')

    p = sub.add_parser('mkfs', help='create a FAT16 image')
    p.add_argument('image')
    size_args(p)
    p = sub.add_parser('add', help='add a host file to the image')
    p.add_argument('image')
    p.add_argument('file')
    p.add_argument('--name', default=None, help='8.3 name in image')
    p = sub.add_parser('ls', help='list directory')
    p.add_argument('image')
    p.add_argument('directory', nargs='?', default='')
    p = sub.add_parser('mkdir', help='create a subdirectory')
    p.add_argument('image')
    p.add_argument('name')
    p = sub.add_parser('extract', help='extract a file from the image')
    p.add_argument('image')
    p.add_argument('name')
    p.add_argument('output', nargs='?', default=None,
                   help='output path (default: NAME in cwd, - stdout)')
    p = sub.add_parser('install', help='install program library')
    p.add_argument('image')
    p.add_argument('--programs-dir', default=None)
    size_args(p)
    p = sub.add_parser('info', help='show BPB geometry')
    p.add_argument('image')
    p = sub.add_parser('bootimage', help='bootable DOS disk image')
    p.add_argument('image')
    size_args(p)

    args = parser.parse_args(argv)
    try:
        if args.cmd in ('mkfs', 'install', 'bootimage'):
            size = args.size_bytes or int(args.size_mb * 1024 * 1024)
        if args.cmd == 'mkfs':
            result = mkfs(args.image, size)
            print(f"{args.image}: FAT16 volume "
                  f"{result['volume_bytes']} bytes, "
                  f"{result['cluster_count']} clusters of "
                  f"{result['cluster_bytes']} bytes, image "
                  f"{result['image_bytes']} bytes")
        elif args.cmd == 'add':
            with open(args.file, 'rb') as f:
                data = f.read()
            name = args.name or os.path.basename(args.file)
            add_file(args.image, name, data)
            print(f"{'/'.join(_split_path(name))} {len(data)} bytes")
        elif args.cmd == 'ls':
            for entry in list_files(args.image, args.directory):
                mark = '/' if entry['attr'] & 0x10 else ''
                print(f"{entry['name'] + mark:<12} {entry['size']:>10}")
        elif args.cmd == 'mkdir':
            print(mkdir(args.image, args.name)['name'])
        elif args.cmd == 'extract':
            data = extract_file(args.image, args.name)
            output = args.output or _split_path(args.name)[-1]
            if output == '-':
                sys.stdout.buffer.write(data)
            else:
                with open(output, 'wb') as f:
                    f.write(data)
                print(f'{output} {len(data)} bytes')
        elif args.cmd == 'install':
            for name in install_programs(args.image,
                                         args.programs_dir, size):
                print(name)
        elif args.cmd == 'bootimage':
            for name in make_boot_image(args.image, size):
                print(name)
        elif args.cmd == 'info':
            for key, value in info(args.image).items():
                print(f'{key}: {value}')
    except (OSError, ValueError) as exc:
        print(f'f00fs: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
