# f00 Tang Nano 9K: scripted Gowin project creation + build.
#
# Run from this directory (vhdl-implementation/tang/) with the
# Gowin command-line shell:
#
#     gw_sh build_gowin.tcl
#
# Creates a project in ./gowin-build/, adds the synthesis source
# list and constraints, sets the top entity, and runs synthesis
# and place-and-route, producing impl/pnr/f00_tang_top.fs under
# the project directory. Programming is separate (program.sh, or
# the Gowin Programmer); this script never touches hardware.
#
# UNVERIFIED: written from the Gowin Software Tcl Commands guide
# (SUG1220) and the manual steps in README.md ("Building with
# Gowin IDE"); not yet run against a real Gowin installation.
# If a command differs in your IDE version, follow the README
# steps by hand and fix this script to match.
#
# Before running, two things are still manual, by design:
#   1. PSRAM IP: generate the PSRAM Memory Interface HS core
#      (two 32 Mbit channels, 81 MHz memory clock) in the IDE,
#      reconcile f00_psram.vhd (gowin_ip architecture) with the
#      generated entity, and add the generated files below
#      (marked TODO). Without it, synthesis will report the
#      PSRAM IP component unbound -- that is expected, not a
#      script bug.
#   2. PLLs: reconcile the rPLL declarations in f00_tang_top.vhd
#      with the IDE primitive library, or generate rPLL IP cores
#      (27->135 MHz, 27->81 MHz) and replace the wrapper bodies.
#
# Device: GW1NR-LV9QN88PC6/I5 (GW1NR-9C). Check the marking on
# your board -- some are C7/I6; change PART below, not the pins.

set PART "GW1NR-LV9QN88PC6/I5"
set PROJ_DIR "gowin-build"
set PROJ_NAME "f00_tang"

create_project -name $PROJ_NAME -dir $PROJ_DIR -pn $PART -force

# Synthesis sources. Paths are relative to where gw_sh was
# launched (this directory). Testbenches are deliberately absent.
# f00_ay8910.vhd and f00_hdmi_audio.vhd are required: the SoC
# instantiates the AY synth and f00_video_text instantiates the
# HDMI audio island generator.
add_file ../ism.vhd
add_file ../f00_alu.vhd
add_file ../f00_regfile.vhd
add_file ../f00_mmu.vhd
add_file ../f00_bram.vhd
add_file ../f00_cpu.vhd
add_file ../control.vhd
add_file ../f00_cpu_top.vhd
add_file ../soc/f00_spi_master.vhd
add_file ../soc/f00_uart.vhd
add_file ../soc/f00_sd_card.vhd
add_file f00_ay8910.vhd
add_file f00_hdmi_audio.vhd
add_file f00_video_text.vhd
add_file f00_ps2_kbd.vhd
add_file f00_psram.vhd
add_file f00_boot_init.vhd
add_file f00_tang_top.vhd

# TODO(bring-up): add the generated PSRAM IP files here, e.g.
# add_file <generated-psram-ip>.vhd   (or .v / .ipc as generated)

# Constraints: pin assignments + timing starting point.
add_file f00_tang.cst
add_file f00_tang.sdc

set_option -top_module f00_tang_top
set_option -vhdl_std vhd2008
set_option -output_base_name f00_tang_top

# NOTE: if P&R reports PR2017 (dual-purpose pin; reset is pin 4,
# also JTAG_SEL), enable the needed options under
# Project -> Configuration -> Place & Route -> Dual-Purpose Pin
# in the IDE. The Tcl option name for that is not confirmed
# against SUG1220, so it is not guessed here.

run all

puts "build_gowin.tcl: done -- bitstream should be at"
puts "  $PROJ_DIR/impl/pnr/f00_tang_top.fs"
puts "Check the synthesis/P&R reports (BSRAM inference, pin"
puts "report, timing) before programming; see"
puts "documentation/TANG-BRINGUP.md stage 1."
