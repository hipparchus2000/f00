#!/bin/sh
# f00 VHDL tests:
#  1. ISM directed testbench (37 checks)
#  2. Golden-model verification: example + directed + randomised
#     programs on the full CPU vs tools/f00_golden.py
# Needs ghdl (GHDL=/path/to/ghdl to override) and python3.
set -e
cd "$(dirname "$0")"
GHDL="${GHDL:-ghdl}"
"$GHDL" -a --std=08 ism.vhd f00_alu.vhd f00_regfile.vhd f00_mmu.vhd \
    f00_bram.vhd f00_cpu.vhd f00_cpu_top.vhd control.vhd ism_directed_tb.vhd
"$GHDL" -e --std=08 ism_directed_tb
"$GHDL" -r --std=08 ism_directed_tb
python3 verify/run_golden.py --ghdl "$GHDL"
