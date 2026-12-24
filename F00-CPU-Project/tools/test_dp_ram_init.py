#!/usr/bin/env python3
"""Check the DPB INIT_RAM mapping used by tang/f00_dp_ram.vhd.

Replicates init_row() in Python against the generated sparse
boot package (vhdl-implementation/tang/f00_boot_init.vhd):
INIT_RAM_r of chunk c holds words c*1024 + r*16 .. +15, word k
in bits 16k+15..16k of the 256-bit row (UG285 block-init
formula: INIT_RAM_y covers bit addresses y*256..(y+1)*256-1,
bit address 0 in the least significant bit). Decoding every
row back must reproduce the 16K-word boot image exactly, and
the INIT_VALUE fill row must be the value repeated 16 times.

Also prints the explicit-DPB block count for the Tang design
against the GW1NR-9's 26 BSRAM blocks (468 Kbit), so the
over-subscription is visible in test output, not just prose.

Run: python3 tools/test_dp_ram_init.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOT = os.path.join(ROOT, "vhdl-implementation", "tang",
                    "f00_boot_init.vhd")


def parse_boot_words(path):
    text = open(path).read()
    pairs = re.findall(r'\(16#([0-9A-Fa-f]+)#,\s*x"([0-9A-Fa-f]{4})"\)',
                       text)
    return [(int(a, 16), int(d, 16)) for a, d in pairs]


def init_row(chunk, row, image=None, fill=0):
    """256-bit INIT_RAM row, as an int (bit 0 = LSB)."""
    base = chunk * 1024 + row * 16
    value = 0
    for k in range(16):
        word = image[base + k] if image is not None else fill
        value |= word << (16 * k)
    return value


def main():
    words = parse_boot_words(BOOT)
    assert words, "no boot words parsed"
    image = [0] * 16384
    for addr, data in words:
        assert 0 <= addr < 16384, hex(addr)
        image[addr] = data

    # Round-trip: every chunk/row decodes back to the image.
    for chunk in range(16):
        for row in range(64):
            bits = init_row(chunk, row, image=image)
            for k in range(16):
                got = (bits >> (16 * k)) & 0xFFFF
                want = image[chunk * 1024 + row * 16 + k]
                assert got == want, (chunk, row, k, got, want)

    # Spot checks against known image landmarks.
    row0 = init_row(0, 0, image=image)
    assert row0 & 0xFFFF == 0x43A0          # stub word 0, LSBs
    assert (row0 >> 16) & 0xFFFF == 0x2000  # stub word 1
    assert (row0 >> 32) & 0xFFFF == 0x17A0  # stub word 2
    assert init_row(8, 0, image=image) & 0xFFFF == 0x4000  # 0x2000

    # INIT_VALUE fill: value repeated in all 16 word slots.
    fill_row = init_row(0, 0, fill=0x0720)
    assert fill_row == int("0720" * 16, 16)

    # Explicit DPB count (one per 1024x16 chunk) vs GW1NR-9.
    blocks = {
        "main RAM 16384x16": 16,
        "framebuffer 8960x16": 9,
        "cell RAM 4 lanes x 500x16": 4,
        "queue 2 lanes x 512x16": 2,
    }
    total = sum(blocks.values())
    for name, n in blocks.items():
        print("  %-28s %2d DPB" % (name, n))
    print("  %-28s %2d DPB (GW1NR-9 has 26; font ROM and SD "
          "buffer not counted)" % ("TOTAL explicit", total))
    assert total == 31
    print("test_dp_ram_init: OK (%d sparse boot words, "
          "16 chunks x 64 rows round-trip)" % len(words))
    return 0


if __name__ == "__main__":
    sys.exit(main())
