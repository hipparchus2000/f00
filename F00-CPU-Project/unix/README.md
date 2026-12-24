# F00 Unix

A Unix kernel written natively for the F00, modelled on PDP-11
Unix Sixth Edition (V6): genuine V6 filesystem format, V6
syscall numbers/semantics where implemented, fork/exec/wait,
pipes, redirection, tty line discipline, init/login/sh and 23
utilities (ls cat echo pwd mkdir rm cp mv wc grep head ps kill
date whoami chmod ln touch sleep true false, plus init and sh).

Honesty boundary: this is a V6-style reimplementation for F00,
not Bell Labs source code. There is no C compiler for F00 yet,
so kernel and userland are generated F00 assembly
(`gen_kernel.py`, `gen_user.py`, same generator style as
`dos/gen_dos.py`). A literal V6 source port is future work
gated on an F00 C compiler. See `SPEC.md` for the contract.

## Boot it in the web IDE

Open `web-ide/f00-web-ide.html` and press **Boot Unix** (beside
Boot DOS). It boots a fresh embedded 512 KiB V6 disk image,
prints `/etc/motd` and prompts `login:`. Type `root` (uid 0,
home `/`) or `jeff` (uid 10, home `/home/jeff`); no password.
Try `ls /`, `cat /etc/motd`, `echo hello > /tmp/x`,
`ls /bin | wc`, `mkdir /tmp/d`, `ps`, `exit` (back to login).
**Download Disk** saves the current disk image; **Reset**
reboots the same disk, so files you create survive a reset
but not a fresh Boot Unix.

## SD image release

`f00-unix.img` is the 512 KiB V6 root filesystem image
(1024 blocks, s_isize=16, 256 inodes), suitable for writing to
an SD card / uploading as a disk image. `kernel.f00` is the
kernel source (generated assembly); the kernel is loaded at
physical 0 in the IDE, it is not on the disk image.

Hardware limit, stated plainly: Unix needs the simulator's
64K-word memory (kernel to 0x4F00, user pages 0x50-0x7E and
0xC0-0xFE). The fitted Tang Nano 9K design has 16K words of
main RAM and PSRAM stubbed, so **Unix does not boot on Tang
hardware yet** — that needs a PSRAM controller / larger RAM
and a boot loader. The SD image is for the IDE/simulator and
the future hardware path.

## Limits

- Cooperative scheduling at syscall/blocking boundaries (no
  clock IRQ in the current contract): a compute-bound user
  loop does not yield.
- Max 8 processes, 16 code + 16 data pages (4K words each
  space) per process.
- signal() supports ignore/default only; no handlers.
- Login accepts any name, no password; root/jeff mapping only.

## Build and test

```
python3 unix/gen_user.py        # userland -> unix/userbin/
python3 unix/gen_kernel.py      # kernel   -> unix/kernel.f00
python3 unix/mkfs.py /tmp/f00-unix.img
python3 unix/mkfs.py --check /tmp/f00-unix.img   # fsck
python3 tools/build_ide_unix.py # embed kernel+disk in IDE
node tools/test_unix.js         # headless boot + session test
node tools/test_web_ide.js      # DOS/IDE regression
```

The headless test boots the embedded image, logs in as root,
and runs ls, cat, redirection, a pipe, mkdir/cd/pwd, ps, exit
to a fresh login, and a second login session.
