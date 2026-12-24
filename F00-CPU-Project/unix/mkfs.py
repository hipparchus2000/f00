#!/usr/bin/env python3
"""Build (and check) the F00 Unix root filesystem image.

Genuine Unix Sixth Edition (V6) format, per unix/SPEC.md:

* 1024 blocks of 512 bytes (512 KiB).  Block 0 is the (unused)
  boot block, block 1 the superblock, blocks 2..17 the inode
  list (s_isize=16 blocks, 16 inodes/block, inodes 1..256;
  inode 0 is never allocated).  Data blocks therefore start at
  block 2 + s_isize = 18.  Inode i lives in block 2+(i-1)//16
  at slot (i-1)%16, i.e. block (i+31)//16 as in V6 iget.
* Superblock (block 1, little-endian): u16 s_isize, u16 s_fsize,
  u16 s_nfree, u16 s_free[100], u16 s_ninode, u16 s_inode[100],
  u8 s_flock, u8 s_ilock, u8 s_fmod, u8 s_ronly, u32 s_time,
  zero padding to 512.  s_ninode is left 0 (empty free-inode
  cache, as V6 mkfs leaves it); the kernel's ialloc scans the
  inode list to refill it, exactly as it must whenever the
  cache empties in normal use.
* Inodes are 32 bytes: u16 mode, u8 nlink, u8 uid, u8 gid,
  u8 size0, u16 size1, u16 addr[8], u32 actime, u32 modtime.
  Size is (size0 << 16) | size1.  Mode bits (octal): 0100000
  allocated, 040000 directory, 020000 char device, 060000
  block device, 010000 large file, 0777 permissions.  A device
  inode's addr[0] is the device number, major<<8 | minor
  (char major 0 = console/tty, major 1 = null).
* Directory entries are 16 bytes: u16 inode, 14-byte name,
  NUL-padded.  Every directory starts with "." and ".."
  (root's ".." is root itself); nlink is 2 + subdirectory count
  for directories, 1 for everything else here.
* Files of up to 8 blocks (4096 bytes) are "small": addr[0..7]
  are the data blocks.  Larger files set the 010000 large bit
  and addr[0..7] are single-indirect blocks, each holding 256
  little-endian u16 data block numbers.
* The free-block list is chained V6-style, matching the
  kernel's balloc/bfree (V6 alloc.c) exactly: bfree(b) writes
  block b as a chain block (word0 = s_nfree, words1..100 =
  s_free[0..99]) and resets s_nfree to 0 when s_nfree >= 100,
  then pushes s_free[s_nfree++] = b.  balloc pops
  s_free[--s_nfree] and, if that empties the stack, reads the
  chain out of the popped block before returning it zeroed.
  mkfs starts from s_nfree=0 and bfree()s every free data
  block in descending block order, so balloc hands blocks out
  in ascending order.  Chain blocks are themselves free blocks
  (they are on the list they head).
* All timestamps (s_time, inode actime/modtime) are pinned to
  a fixed epoch, 2026-12-24 00:00:00 UTC, so the same userbin
  always produces a byte-identical image.

Contents: root directory with /bin (every regular file in
unix/userbin/, mode 0755; a README placeholder if there are
none yet), /dev/console + /dev/tty (char 0,0), /dev/null
(char 1,0), /etc/init (a copy of userbin/init, placeholder
text if absent), /etc/passwd, /etc/motd, /home/jeff/hello.txt,
/usr/src/README and /tmp.

CLI:
    python3 unix/mkfs.py [out.img] [--userbin DIR]
    python3 unix/mkfs.py --check IMAGE
"""
import argparse
import calendar
import os
import struct
import sys

BLOCK = 512
NBLOCKS = 1024
S_ISIZE = 16                      # inode-list blocks
NINODES = S_ISIZE * 16            # 256, numbered 1..256
FIRST_DATA = 2 + S_ISIZE          # 18
NICFREE = 100
NICINOD = 100
EPOCH = calendar.timegm((2026, 12, 24, 0, 0, 0, 0, 0, 0))

IALLOC = 0o100000
IFDIR = 0o040000
IFCHR = 0o020000
IFBLK = 0o060000
ILARG = 0o010000
IFMT = 0o060000

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_USERBIN = os.path.join(HERE, 'userbin')

PASSWD = (b'root::0:0:root:/:/bin/sh\n'
          b'jeff::10:10:Jeff:/home/jeff:/bin/sh\n')
MOTD = (b'F00 Unix -- a Sixth Edition style system for the F00\n'
        b'Type a user name at the login: prompt (try root).\n')
HELLO = (b'Hello from /home/jeff/hello.txt\n'
         b'This file was put here by unix/mkfs.py.\n')
SRC_README = (b'F00 Unix sources\n'
              b'\n'
              b'The kernel and userland are generated F00 assembly\n'
              b'(unix/gen_kernel.py, unix/gen_user.py); see\n'
              b'unix/SPEC.md for the machine, syscall, exec and\n'
              b'filesystem contracts.  This directory is a\n'
              b'placeholder for sources on the running system.\n')
BIN_PLACEHOLDER = (b'No userland programs were present in\n'
                   b'unix/userbin/ when this image was built.\n'
                   b'Build the userland, then rerun mkfs.py (or\n'
                   b'tools/build_ide_unix.py) to populate /bin.\n')
INIT_PLACEHOLDER = (b'Placeholder /etc/init: unix/userbin/init was\n'
                    b'not present when this image was built.\n')


def _u16(data, off):
    return struct.unpack_from('<H', data, off)[0]


def _put_u16(data, off, value):
    struct.pack_into('<H', data, off, value & 0xFFFF)


class _Node:
    """One file/directory/device in the tree being built."""

    def __init__(self, name, mode, uid=0, gid=0, content=b'',
                 children=None, dev=None):
        self.name = name
        self.mode = mode          # type bits + permissions
        self.uid = uid
        self.gid = gid
        self.content = content    # files; dirs built later
        self.children = children  # list[_Node] for dirs
        self.dev = dev            # (major, minor) for devices
        self.ino = 0
        self.parent = None
        self.nlink = 1

    @property
    def is_dir(self):
        return self.mode & IFMT == IFDIR


def _dir(name, children, mode=0o755, uid=0, gid=0):
    return _Node(name, IFDIR | mode, uid, gid, children=children)


def _file(name, content, mode=0o644, uid=0, gid=0):
    return _Node(name, mode, uid, gid, content=content)


def _chardev(name, major, minor, mode=0o666):
    return _Node(name, IFCHR | mode, dev=(major, minor))


def _userbin_files(userbin_dir, warnings):
    """{name: bytes} for regular files in userbin_dir, sorted."""
    files = {}
    if not os.path.isdir(userbin_dir):
        warnings.append(f'no userbin directory at {userbin_dir}; '
                        f'/bin and /etc/init get placeholders')
        return files
    for name in sorted(os.listdir(userbin_dir)):
        if name.endswith('.f00'):
            continue    # readable sources stay in the repo
        path = os.path.join(userbin_dir, name)
        if not os.path.isfile(path):
            warnings.append(f'skipping non-regular userbin entry '
                            f'{name!r}')
            continue
        if len(name.encode()) > 14 or '/' in name or \
                name in ('.', '..'):
            warnings.append(f'skipping userbin file with name '
                            f'over the 14-byte V6 limit: {name!r}')
            continue
        with open(path, 'rb') as f:
            files[name] = f.read()
    if not files:
        warnings.append(f'userbin directory {userbin_dir} is '
                        f'empty; /bin and /etc/init get '
                        f'placeholders')
    return files


def _tree(userbin_dir, warnings):
    programs = _userbin_files(userbin_dir, warnings)
    if programs:
        bin_children = [_file(name, data, mode=0o755)
                        for name, data in programs.items()]
    else:
        bin_children = [_file('README', BIN_PLACEHOLDER)]
    if 'init' in programs:
        init = _file('init', programs['init'], mode=0o755)
    else:
        if programs:
            warnings.append('userbin has no init; /etc/init '
                            'gets placeholder text')
        init = _file('init', INIT_PLACEHOLDER, mode=0o755)
    return _dir('', [
        _dir('bin', bin_children),
        _dir('dev', [
            _chardev('console', 0, 0),
            _chardev('null', 1, 0),
            _chardev('tty', 0, 0),
        ]),
        _dir('etc', [
            init,
            _file('passwd', PASSWD),
            _file('motd', MOTD),
        ]),
        _dir('home', [
            _dir('jeff', [
                _file('hello.txt', HELLO, uid=10, gid=10),
            ], uid=10, gid=10),
        ]),
        _dir('tmp', [], mode=0o777),
        _dir('usr', [
            _dir('src', [
                _file('README', SRC_README),
            ]),
        ]),
    ])


class _Builder:
    def __init__(self, root):
        self.image = bytearray(NBLOCKS * BLOCK)
        self.root = root
        self.next_ino = 1
        self.next_block = FIRST_DATA
        self.nodes = []           # preorder, root first

    def _alloc_block(self):
        if self.next_block >= NBLOCKS:
            raise ValueError('filesystem image full: out of '
                             'data blocks')
        block = self.next_block
        self.next_block += 1
        return block

    def _assign_inodes(self, node, parent):
        if self.next_ino > NINODES:
            raise ValueError('filesystem image full: out of '
                             'inodes')
        node.ino = self.next_ino
        self.next_ino += 1
        node.parent = parent
        self.nodes.append(node)
        if node.is_dir:
            subdirs = 0
            for child in node.children:
                self._assign_inodes(child, node)
                if child.is_dir:
                    subdirs += 1
            node.nlink = 2 + subdirs

    def _dir_content(self, node):
        parent = node.parent if node.parent is not None else node
        entries = [('.', node.ino), ('..', parent.ino)]
        entries += [(c.name, c.ino) for c in node.children]
        out = bytearray()
        for name, ino in entries:
            raw = name.encode()
            assert len(raw) <= 14
            out += struct.pack('<H', ino)
            out += raw + b'\x00' * (14 - len(raw))
        return bytes(out)

    def _write_file_data(self, node):
        """Write content blocks; return (addr list, large?)."""
        content = node.content
        nblocks = -(-len(content) // BLOCK)
        if nblocks <= 8:
            addr = [0] * 8
            for i in range(nblocks):
                addr[i] = self._alloc_block()
                chunk = content[i * BLOCK:(i + 1) * BLOCK]
                start = addr[i] * BLOCK
                self.image[start:start + len(chunk)] = chunk
            return addr, False
        # Large file: addr[] are single-indirect blocks.
        addr = [0] * 8
        for ind in range(-(-nblocks // 256)):
            indirect = self._alloc_block()
            addr[ind] = indirect
            for slot in range(256):
                i = ind * 256 + slot
                if i >= nblocks:
                    break
                block = self._alloc_block()
                _put_u16(self.image, indirect * BLOCK + slot * 2,
                         block)
                chunk = content[i * BLOCK:(i + 1) * BLOCK]
                start = block * BLOCK
                self.image[start:start + len(chunk)] = chunk
        return addr, True

    def _write_inode(self, node):
        if node.dev is not None:
            major, minor = node.dev
            addr = [((major & 0xFF) << 8) | (minor & 0xFF)] + \
                [0] * 7
            mode = node.mode
            size = 0
        else:
            if node.is_dir:
                node.content = self._dir_content(node)
            addr, large = self._write_file_data(node)
            mode = node.mode | (ILARG if large else 0)
            size = len(node.content)
        off = (2 + (node.ino - 1) // 16) * BLOCK + \
            ((node.ino - 1) % 16) * 32
        struct.pack_into(
            '<HBBBBH8HII', self.image, off,
            IALLOC | mode, node.nlink, node.uid, node.gid,
            (size >> 16) & 0xFF, size & 0xFFFF,
            *addr, EPOCH, EPOCH)

    def _bfree_all(self, s_free):
        """bfree() every unallocated data block, descending.

        Mirrors the kernel's bfree exactly (see module docstring);
        returns the final s_nfree.  s_free is mutated in place.
        """
        nfree = 0
        for block in range(NBLOCKS - 1, self.next_block - 1, -1):
            if nfree >= NICFREE:
                base = block * BLOCK
                _put_u16(self.image, base, nfree)
                for i in range(NICFREE):
                    _put_u16(self.image, base + 2 + i * 2,
                             s_free[i])
                nfree = 0
            s_free[nfree] = block
            nfree += 1
        return nfree

    def build(self):
        self._assign_inodes(self.root, None)
        for node in self.nodes:   # preorder: blocks ascend
            self._write_inode(node)
        s_free = [0] * NICFREE
        nfree = self._bfree_all(s_free)
        # Superblock.  s_ninode/s_inode stay zero (see docstring).
        base = BLOCK
        _put_u16(self.image, base + 0, S_ISIZE)
        _put_u16(self.image, base + 2, NBLOCKS)
        _put_u16(self.image, base + 4, nfree)
        for i in range(NICFREE):
            _put_u16(self.image, base + 6 + i * 2, s_free[i])
        _put_u16(self.image, base + 206, 0)        # s_ninode
        # s_flock/s_ilock/s_fmod/s_ronly at 408..411 stay zero.
        struct.pack_into('<I', self.image, base + 412, EPOCH)
        return bytes(self.image)


def build_image(userbin_dir=DEFAULT_USERBIN):
    """Return (image bytes, warnings list)."""
    warnings = []
    root = _tree(userbin_dir, warnings)
    return _Builder(root).build(), warnings


def make_image(path, userbin_dir=DEFAULT_USERBIN):
    """Build, verify and write an image; return (warnings, stats)."""
    image, warnings = build_image(userbin_dir)
    report = check_image(image)
    if report['errors']:
        raise ValueError('built image failed its own check: ' +
                         '; '.join(report['errors']))
    with open(path, 'wb') as f:
        f.write(image)
    return warnings, report['stats']


# ------------------------------------------------------------------
# fsck / verify
# ------------------------------------------------------------------

def _parse_inode(data, ino):
    off = (2 + (ino - 1) // 16) * BLOCK + ((ino - 1) % 16) * 32
    (mode, nlink, uid, gid, size0, size1, *rest) = \
        struct.unpack_from('<HBBBBH8HII', data, off)
    return {
        'ino': ino, 'mode': mode, 'nlink': nlink, 'uid': uid,
        'gid': gid, 'size': (size0 << 16) | size1,
        'addr': rest[:8], 'actime': rest[8], 'modtime': rest[9],
    }


def _inode_blocks(data, inode, errors):
    """(data blocks, indirect blocks) owned by an inode.

    Zero addr entries within the file size are holes (legal in
    V6, never created by mkfs) and own nothing.
    """
    ino, mode, size = inode['ino'], inode['mode'], inode['size']
    if mode & IFMT in (IFCHR, IFBLK):
        return [], []
    nblocks = -(-size // BLOCK)
    if nblocks > 8 * 256:
        errors.append(f'inode {ino}: size {size} exceeds '
                      f'single-indirect maximum')
        return [], []
    if nblocks > 8 and not mode & ILARG:
        errors.append(f'inode {ino}: {nblocks} blocks but large '
                      f'bit (010000) not set')
    data_blocks, indirect_blocks = [], []
    if mode & ILARG:
        for ind in range(8):
            indirect = inode['addr'][ind]
            if ind * 256 >= nblocks:
                if indirect:
                    errors.append(
                        f'inode {ino}: addr[{ind}]={indirect} '
                        f'beyond end of file')
                continue
            if not indirect:
                continue          # whole-indirect hole
            indirect_blocks.append(indirect)
            for slot in range(256):
                i = ind * 256 + slot
                block = _u16(data, indirect * BLOCK + slot * 2) \
                    if indirect * BLOCK + slot * 2 + 2 <= len(data) \
                    else 0
                if i < nblocks:
                    if block:
                        data_blocks.append(block)
                elif block:
                    errors.append(
                        f'inode {ino}: indirect entry {i}={block} '
                        f'beyond end of file')
    else:
        for i in range(8):
            block = inode['addr'][i]
            if i < nblocks:
                if block:
                    data_blocks.append(block)
            elif block:
                errors.append(f'inode {ino}: addr[{i}]={block} '
                              f'beyond end of file')
    return data_blocks, indirect_blocks


def _read_inode_bytes(data, inode):
    """File content via addr[]/indirect, holes as zeros."""
    size = inode['size']
    out = bytearray(size)
    nblocks = -(-size // BLOCK)
    blocks = [0] * nblocks
    if inode['mode'] & ILARG:
        for ind in range(8):
            indirect = inode['addr'][ind]
            if not indirect:
                continue
            for slot in range(256):
                i = ind * 256 + slot
                if i < nblocks:
                    blocks[i] = _u16(data, indirect * BLOCK +
                                     slot * 2)
    else:
        for i in range(min(8, nblocks)):
            blocks[i] = inode['addr'][i]
    for i, block in enumerate(blocks):
        if block:
            chunk = data[block * BLOCK:(block + 1) * BLOCK]
            out[i * BLOCK:i * BLOCK + len(chunk)] = chunk[:max(
                0, min(BLOCK, size - i * BLOCK))]
    return bytes(out)


def check_image(data):
    """Verify a V6 image; return {errors, warnings, stats, tree}.

    Walks the directory tree from root, checks inode/block
    allocation consistency (every data block allocated exactly
    once or on the free list, never both, none lost), link
    counts, and the chained free list by simulating balloc on a
    copy of the superblock state.
    """
    errors, warnings, tree = [], [], []
    stats = {}
    if len(data) % BLOCK or not data:
        return {'errors': [f'image size {len(data)} is not a '
                           f'whole number of 512-byte blocks'],
                'warnings': warnings, 'stats': stats, 'tree': tree}
    nblocks_total = len(data) // BLOCK
    if nblocks_total < 3:
        errors.append('image too small for boot+super+inodes')
        return {'errors': errors, 'warnings': warnings,
                'stats': stats, 'tree': tree}
    s_isize = _u16(data, BLOCK)
    s_fsize = _u16(data, BLOCK + 2)
    s_nfree = _u16(data, BLOCK + 4)
    s_free = [_u16(data, BLOCK + 6 + i * 2) for i in range(NICFREE)]
    s_ninode = _u16(data, BLOCK + 206)
    s_inode = [_u16(data, BLOCK + 208 + i * 2)
               for i in range(NICINOD)]
    first_data = 2 + s_isize
    ninodes = s_isize * 16
    stats.update(blocks=nblocks_total, s_isize=s_isize,
                 s_fsize=s_fsize, first_data=first_data,
                 ninodes=ninodes)
    if s_fsize != nblocks_total:
        errors.append(f's_fsize {s_fsize} != image blocks '
                      f'{nblocks_total}')
    if first_data >= nblocks_total:
        errors.append(f's_isize {s_isize} leaves no data blocks')
        return {'errors': errors, 'warnings': warnings,
                'stats': stats, 'tree': tree}
    if s_nfree > NICFREE:
        errors.append(f's_nfree {s_nfree} > {NICFREE}')
    if s_ninode > NICINOD:
        errors.append(f's_ninode {s_ninode} > {NICINOD}')

    inodes = {ino: _parse_inode(data, ino)
              for ino in range(1, ninodes + 1)}
    allocated = {ino: i for ino, i in inodes.items()
                 if i['mode'] & IALLOC}
    if inodes[1]['mode'] & IALLOC == 0 or \
            inodes[1]['mode'] & IFMT != IFDIR:
        errors.append('root inode 1 is not an allocated directory')

    # Block ownership from inodes.
    owner = {}
    for ino, inode in sorted(allocated.items()):
        if inode['nlink'] == 0:
            errors.append(f'inode {ino}: allocated but nlink 0')
        dblocks, iblocks = _inode_blocks(data, inode, errors)
        for block in dblocks + iblocks:
            if not first_data <= block < nblocks_total:
                errors.append(f'inode {ino}: block {block} '
                              f'outside data area '
                              f'{first_data}..{nblocks_total - 1}')
            elif block in owner:
                errors.append(f'block {block} owned by both '
                              f'{owner[block]} and inode {ino}')
            else:
                owner[block] = f'inode {ino}'
        if inode['mode'] & IFMT in (IFCHR, IFBLK):
            if any(inode['addr'][1:]):
                errors.append(f'device inode {ino}: addr[1:] '
                              f'nonzero')
            if inode['size']:
                warnings.append(f'device inode {ino}: size '
                                f'{inode["size"]} nonzero')

    # Free list: simulate balloc popping until the chain ends.
    free_blocks = []
    nfree, stack = s_nfree, list(s_free)
    for _ in range(nblocks_total + 1):
        if nfree == 0:
            break
        if nfree > NICFREE:
            errors.append(f'free-list chain count {nfree} > '
                          f'{NICFREE}')
            break
        block = stack[nfree - 1]
        nfree -= 1
        free_blocks.append(block)
        if nfree == 0:
            if not first_data <= block < nblocks_total:
                break             # range error reported below
            count = _u16(data, block * BLOCK)
            if count > NICFREE:
                errors.append(f'free-list chain block {block}: '
                              f'count {count} > {NICFREE}')
                break
            stack = [_u16(data, block * BLOCK + 2 + i * 2)
                     for i in range(NICFREE)]
            nfree = count
    else:
        errors.append('free list does not terminate')
    seen = set()
    for block in free_blocks:
        if not first_data <= block < nblocks_total:
            errors.append(f'free block {block} outside data area '
                          f'{first_data}..{nblocks_total - 1}')
        elif block in seen:
            errors.append(f'block {block} twice on free list')
        elif block in owner:
            errors.append(f'block {block} both allocated '
                          f'({owner[block]}) and free')
        seen.add(block)
    lost = [b for b in range(first_data, nblocks_total)
            if b not in owner and b not in seen]
    if lost:
        errors.append(f'{len(lost)} data blocks neither allocated '
                      f'nor free (first: {lost[:8]})')

    # Free-inode cache entries must be free, unique, in range.
    cache = s_inode[:s_ninode] if s_ninode <= NICINOD else []
    if len(set(cache)) != len(cache):
        errors.append('duplicate inodes in s_inode cache')
    for ino in cache:
        if not 1 <= ino <= ninodes:
            errors.append(f's_inode cache entry {ino} out of range')
        elif ino in allocated:
            errors.append(f's_inode cache entry {ino} is allocated')

    # Directory walk: names, ./.., link counts, reachability.
    refs = {}
    visited_dirs = set()

    def walk(ino, path, parent_ino, depth):
        inode = inodes[ino]
        kind = {IFDIR: 'dir', IFCHR: 'char', IFBLK: 'block'}.get(
            inode['mode'] & IFMT, 'file')
        extra = ''
        if kind in ('char', 'block'):
            dev = inode['addr'][0]
            extra = f' {dev >> 8},{dev & 0xFF}'
        tree.append(f'{"  " * depth}{path or "/"}  '
                    f'[{kind}{extra} ino {ino} '
                    f'mode {inode["mode"] & 0o7777:04o} '
                    f'uid {inode["uid"]} size {inode["size"]}]')
        if kind != 'dir':
            return
        if ino in visited_dirs:
            errors.append(f'directory inode {ino} reached twice '
                          f'(cycle or hard-linked directory)')
            return
        visited_dirs.add(ino)
        if inode['size'] % 16:
            errors.append(f'directory {path or "/"}: size '
                          f'{inode["size"]} not a multiple of 16')
        content = _read_inode_bytes(data, inode)
        names = {}
        for off in range(0, len(content) - 15, 16):
            entry_ino = _u16(content, off)
            raw = content[off + 2:off + 16]
            name = raw.split(b'\x00')[0]
            if entry_ino == 0:
                continue          # deleted entry slot
            if b'\x00' in raw and any(raw.split(b'\x00', 1)[1]):
                errors.append(f'{path or "/"}: name {name!r} not '
                              f'NUL-padded')
            try:
                name = name.decode('ascii')
            except UnicodeDecodeError:
                errors.append(f'{path or "/"}: non-ASCII name '
                              f'{name!r}')
                continue
            if not name or '/' in name:
                errors.append(f'{path or "/"}: bad name {name!r}')
                continue
            if name in names:
                errors.append(f'{path or "/"}: duplicate name '
                              f'{name!r}')
            names[name] = entry_ino
            if not 1 <= entry_ino <= ninodes:
                errors.append(f'{path or "/"}/{name}: inode '
                              f'{entry_ino} out of range')
                continue
            if entry_ino not in allocated:
                errors.append(f'{path or "/"}/{name}: inode '
                              f'{entry_ino} not allocated')
                continue
            refs[entry_ino] = refs.get(entry_ino, 0) + 1
        if names.get('.') != ino:
            errors.append(f'directory {path or "/"}: "." is '
                          f'{names.get(".")}, expected {ino}')
        if names.get('..') != parent_ino:
            errors.append(f'directory {path or "/"}: ".." is '
                          f'{names.get("..")}, expected '
                          f'{parent_ino}')
        for name, entry_ino in names.items():
            if name in ('.', '..'):
                continue
            if 1 <= entry_ino <= ninodes and \
                    entry_ino in allocated:
                walk(entry_ino, f'{path}/{name}', ino, depth + 1)

    if 1 in allocated:
        walk(1, '', 1, 0)
    for ino, inode in sorted(allocated.items()):
        if refs.get(ino, 0) != inode['nlink']:
            errors.append(f'inode {ino}: nlink {inode["nlink"]} '
                          f'but {refs.get(ino, 0)} directory '
                          f'references')
        if ino not in refs:
            errors.append(f'inode {ino}: allocated but '
                          f'unreachable from root')

    stats.update(
        inodes_used=len(allocated),
        inodes_free=ninodes - len(allocated),
        blocks_allocated=len(owner),
        blocks_free=len(free_blocks),
        dirs=sum(1 for i in allocated.values()
                 if i['mode'] & IFMT == IFDIR),
        files=sum(1 for i in allocated.values()
                  if i['mode'] & IFMT == 0),
        devices=sum(1 for i in allocated.values()
                    if i['mode'] & IFMT in (IFCHR, IFBLK)),
        s_nfree=s_nfree, s_ninode=s_ninode)
    return {'errors': errors, 'warnings': warnings,
            'stats': stats, 'tree': tree}


def _print_report(report, show_tree=True):
    stats = report['stats']
    if show_tree:
        for line in report['tree']:
            print(line)
    if stats:
        print(f"{stats['blocks']} blocks "
              f"(s_isize={stats['s_isize']}, data from block "
              f"{stats['first_data']}): "
              f"{stats.get('blocks_allocated', '?')} allocated, "
              f"{stats.get('blocks_free', '?')} free; "
              f"inodes {stats.get('inodes_used', '?')}/"
              f"{stats['ninodes']} used "
              f"({stats.get('dirs', '?')} dirs, "
              f"{stats.get('files', '?')} files, "
              f"{stats.get('devices', '?')} devices); "
              f"s_nfree={stats.get('s_nfree', '?')}, "
              f"s_ninode={stats.get('s_ninode', '?')}")
    for warning in report['warnings']:
        print(f'warning: {warning}')
    for error in report['errors']:
        print(f'error: {error}', file=sys.stderr)
    print('fsck: ' + ('OK' if not report['errors']
                      else f"{len(report['errors'])} ERRORS"))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Build/check the F00 Unix V6 root filesystem')
    parser.add_argument('output', nargs='?', default='unix.img',
                        help='image to write (default unix.img)')
    parser.add_argument('--check', metavar='IMAGE',
                        help='verify IMAGE instead of building')
    parser.add_argument('--userbin', default=DEFAULT_USERBIN,
                        help='directory of /bin programs '
                             '(default unix/userbin)')
    args = parser.parse_args(argv)

    if args.check:
        with open(args.check, 'rb') as f:
            data = f.read()
        report = check_image(data)
        print(f'{args.check}: {len(data)} bytes')
        _print_report(report)
        return 1 if report['errors'] else 0

    warnings, stats = make_image(args.output, args.userbin)
    for warning in warnings:
        print(f'warning: {warning}', file=sys.stderr)
    with open(args.output, 'rb') as f:
        report = check_image(f.read())
    print(f'wrote {args.output}: {NBLOCKS * BLOCK} bytes')
    _print_report(report)
    return 0


if __name__ == '__main__':
    sys.exit(main())
