#!/bin/sh
# f00 VHDL tests: analyse ISM + control wrapper, run directed testbench.
set -e
cd "$(dirname "$0")"
GHDL="${GHDL:-ghdl}"
"$GHDL" -a --std=08 ism.vhd control.vhd ism_directed_tb.vhd
"$GHDL" -e --std=08 ism_directed_tb
"$GHDL" -r --std=08 ism_directed_tb
