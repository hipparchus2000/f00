# F00 Unix - implementation spec (24 Dec 2026)

A Unix kernel written natively for the F00, modelled on PDP-11
Unix Sixth Edition (V6): same filesystem format, same syscall
numbers/semantics where implemented, same process model
(fork/exec/wait, pipes, redirection, init/login/sh).  It is a
reimplementation for F00 hardware, not Bell Labs source code:
there is no C compiler for F00 yet, so the kernel and userland
are generated F00 assembly (unix/gen_kernel.py, unix/gen_user.py,
same generator style as dos/gen_dos.py).  A literal V6 source
port remains future work gated on an F00 C compiler.

## Machine contract
- Supervisor kernel at physical 0x0000-0x4EFF (code from 0,
  data/buffers to 0x4EDC at last build, trampoline page 0x4F00).
- User processes in user mode, MMU code+data tables, virtual
  code from 0, virtual data from 0, separate physical pages
  (256-word pages) from the pool 0x50-0x7E plus expansion RAM
  0xC0-0xFE (110 pages; 0x7F is MMIO, 0x80-0xBF is the banked
  PSRAM window).  Max 16 code pages + 16 data pages per
  process, max 8 processes.  This needs the simulator's 64K-word
  memory: the fitted Tang Nano 9K design has 16K words and
  PSRAM stubbed, so Unix does not boot on Tang hardware yet.
- Byte pointers in user space are byte addresses into the data
  space (word = ptr>>1, low byte first).  Strings packed.
- Return-to-user trampoline at physical 0x4F00, mapped at its
  own virtual page 0x4F00 in every process (SUPERSWAP SR0,R27 /
  JUMPABS R29; R27=0, R29=pc).  R25 is reserved by the kernel
  trap handler; R27/R31 are clobbered across syscalls.
- Trap entry SR2=kernel handler, SR1=current proc trap slot.
  SYSCALL sets softint; illegal/MMU fault sets illegal bit.
- No clock IRQ in the current contract: scheduling is
  cooperative at syscall/blocking boundaries, kernel idle loop
  polls keyboard/UART and the 60 Hz frame counter for sleepers.
  A compute-bound user loop does not yield.  Documented limit.
- Disk: SD MMIO sector device (same as DOS), 512-byte blocks.
  Console: screen MMIO + UART mirror out, PS/2 scancodes
  (UK layout) + UART RX in, line discipline in kernel.

## Syscalls (R1=number, args R2,R3,R4, result R1;
## error R1=0xFFFF, R2=errno; flags clobbered)
 1 exit(status)        2 fork() -> pid in parent, 0 in child
 3 read(fd,buf,n)      4 write(fd,buf,n)
 5 open(path,mode)     6 close(fd)
 7 wait() -> pid, R2=status   8 creat(path,mode)
 9 link(old,new)      10 unlink(path)
11 exec(path,argv)    argv = user array of byte ptrs, 0-ended
12 chdir(path)        13 time() -> R1=sec lo, R2=sec hi
14 mknod(path,mode,dev) 15 chmod(path,mode)
18 stat(path,buf)     19 lseek(fd,off16,whence)
20 getpid()           23 setuid(uid)   24 getuid()
25 setgid(gid)        26 getgid()
28 fstat(fd,buf)      33 access(path,mode)
35 sleep(seconds)     36 sync()
37 kill(pid,sig)      41 dup(fd)
42 pipe(fdsptr)       48 signal(sig,0=default/1=ignore)
49 getcwd(buf,n)      50 yield()
51 proclist(buf,n) -> count; entries 16 bytes:
   pid,ppid,state,uid (u16 each), name 8 bytes
Errnos: 1 EPERM 2 ENOENT 5 EIO 9 EBADF 11 EAGAIN 12 ENOMEM
13 EACCES 17 EEXIST 20 ENOTDIR 21 EISDIR 22 EINVAL 24 EMFILE
26 ETXTBSY 28 ENOSPC 36 ENAMETOOLONG

Stat buf (16 bytes): u16 mode, u16 nlink, u8 uid, u8 gid,
u32 size, u16 ino, u16 pad, u32 mtime -> layout words:
[mode][nlink][uid|gid<<8][size_lo][size_hi][ino][mtime_lo][mtime_hi]
(8 words; mtime words after ino, no pad word.)

## Exec format F00X (16-byte header, little-endian)
bytes 0-3 'F00X', u16 code_words, u16 data_words,
u16 bss_words, u16 entry (0), u16 reserved, u16 reserved.
Then code words, then data words.
Entry: R1=argc, R2=argv byte ptr, R28=stack ptr (word addr,
grows up), R30=0.  Programs exit via syscall 1.

## Filesystem: genuine V6 format
512-byte blocks; block 0 boot (unused), block 1 superblock
(s_isize, s_fsize, s_nfree, s_free[100], s_ninode, s_inode[100],
s_flock, s_ilock, s_fmod, s_ronly, s_time[2]); inode blocks
from block 2, 16 inodes/block, 32-byte inodes:
u16 mode, u8 nlink, u8 uid, u8 gid, u8 size0, u16 size1,
u16 addr[8], u32 actime, u32 modtime.
Mode bits (octal): 0100000 allocated, 040000 directory,
020000 char device, 060000 block device, 010000 large file
(addr[] are single-indirect blocks), 0777 permissions.
Directory entries 16 bytes: u16 inode, 14-byte name.
Free-block list chained V6-style through free blocks.
Disk image 1024 blocks (512 KiB), s_isize=16 (256 inodes).
Devices: char major 0 = console/tty, major 1 = null.

## Boot
IDE Boot Unix button: fresh embedded disk image + kernel words
at 0, PC=0.  Kernel mounts root, creates proc 1 running
/etc/init, which opens /dev/console, prints /etc/motd,
prompts login:, sets uid/home, execs /bin/sh, respawns on exit.
Download Disk saves current image; Reset reboots same disk.
