#!/bin/sh
# f00 Tang Nano 9K programmer wrapper (openFPGALoader).
#
# Usage:
#   ./program.sh sram  [bitstream.fs]   # volatile, bring-up default
#   ./program.sh flash [bitstream.fs]   # embedded flash, boots standalone
#
# Default bitstream: gowin-build/impl/pnr/f00_tang_top.fs
# (where build_gowin.tcl leaves it).
#
# SRAM first, always: a bad bitstream in SRAM costs a power
# cycle; in flash it costs a recovery session (holding S2 /
# JTAG_SEL while connecting is the board's recovery path).
# Only write flash once the SRAM build boots DOS from the card
# (documentation/TANG-BRINGUP.md stages 3-4).
#
# UNVERIFIED until run against a real board. Board name
# "tangnano9k" is openFPGALoader's Tang Nano 9K profile
# (GW1NR-9C QN88, internal flash); if your version differs,
# check: openFPGALoader --list-boards | grep tang
# Sipeed's Linux flashing guide is the reference:
# https://wiki.sipeed.com/hardware/en/tang/Tang-Nano-Doc/flash-in-linux.html
set -eu
cd "$(dirname "$0")"

MODE="${1:-}"
BITSTREAM="${2:-gowin-build/impl/pnr/f00_tang_top.fs}"

case "$MODE" in
    sram)  FLASH_FLAG="" ;;
    flash) FLASH_FLAG="-f" ;;
    *)
        echo "usage: $0 sram|flash [bitstream.fs]" >&2
        echo "  sram  = volatile, lost at power-off (bring-up)" >&2
        echo "  flash = embedded flash, boots standalone" >&2
        exit 2
        ;;
esac

if [ ! -f "$BITSTREAM" ]; then
    echo "program.sh: bitstream not found: $BITSTREAM" >&2
    echo "Build it first (gw_sh build_gowin.tcl) or pass the .fs path." >&2
    exit 1
fi

echo "openFPGALoader -b tangnano9k $FLASH_FLAG $BITSTREAM"
# shellcheck disable=SC2086
exec openFPGALoader -b tangnano9k $FLASH_FLAG "$BITSTREAM"
