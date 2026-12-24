#!/bin/sh
# f00 Tang Nano 9K package tests (GHDL, --std=08):
#   f00_dp_ram_tb dual-port RAM wrapper (behavioural branch):
#                 init fill, chunk boundary, read-old, boot image
#   f00_video_tb  TMDS encoder, putc/scroll/clear, 720x480 timing
#   f00_bitmap_tb bitmap mode: GFX registers, scanout pixels,
#                 scroll wrap, clear, frame counter, SoC MMIO
#   f00_ps2_tb    PS/2 frames, UK translation, overflow/clear
#   f00_boot_tb   boot ROM DOS.SYS load from modelled SD image
#                 (banner/prompt/DIR), no-DOS.SYS, bad BPB
#   f00_ay8910_tb AY synth: masking, tone period, mixer, noise,
#                 envelope shapes, 48 kHz samples, DC blocker
#   f00_hdmi_audio_tb HDMI data islands decoded from the TMDS
#                 stream: BCH ECC, ACR N/CTS, InfoFrame
#                 checksums, audio sample sequence
#   f00_tang_tb   SoC DOS boot ROM (NO DOS, no card), PSRAM
#                 banks, KB_DATA, CONSOLE getc, board-top smoke
# plus the existing SoC testbenches and ISM directed test, to
# prove the Tang package did not break them.
# Needs ghdl (GHDL=/path/to/ghdl to override).
set -e
# GHDL needs a large stack for the boot-image testbench
ulimit -s unlimited 2>/dev/null || true
cd "$(dirname "$0")/.."
GHDL="${GHDL:-ghdl}"
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT
cd "$BUILD"
V="$OLDPWD"
"$GHDL" -a --std=08 \
    "$V/ism.vhd" "$V/f00_alu.vhd" "$V/f00_regfile.vhd" \
    "$V/f00_mmu.vhd" "$V/f00_bram.vhd" "$V/f00_cpu.vhd" \
    "$V/f00_cpu_top.vhd" "$V/control.vhd" \
    "$V/soc/f00_spi_master.vhd" "$V/soc/f00_uart.vhd" \
    "$V/soc/f00_sd_card.vhd" "$V/soc/f00_soc.vhd" \
    "$V/tang/f00_ay8910.vhd" "$V/tang/f00_hdmi_audio.vhd" \
    "$V/tang/f00_boot_init.vhd" "$V/tang/f00_dp_ram.vhd" \
    "$V/tang/f00_video_text.vhd" "$V/tang/f00_ps2_kbd.vhd" \
    "$V/tang/f00_psram.vhd" \
    "$V/tang/f00_boot_image_pkg.vhd" \
    "$V/tang/f00_tang_top.vhd" "$V/tang/f00_tang_trial_top.vhd" \
    "$V/tang/f00_fit_variants.vhd" \
    "$V/tang/f00_dp_ram_tb.vhd" \
    "$V/tang/f00_video_tb.vhd" "$V/tang/f00_bitmap_tb.vhd" "$V/tang/f00_ps2_tb.vhd" \
    "$V/tang/f00_ay8910_tb.vhd" "$V/tang/f00_hdmi_audio_tb.vhd" \
    "$V/tang/f00_boot_tb.vhd" \
    "$V/tang/f00_tang_tb.vhd" \
    "$V/soc/f00_spi_uart_tb.vhd" "$V/soc/f00_sd_card_tb.vhd" \
    "$V/soc/f00_soc_tb.vhd" "$V/ism_directed_tb.vhd"
for tb in f00_dp_ram_tb f00_video_tb f00_bitmap_tb f00_ps2_tb f00_ay8910_tb \
          f00_hdmi_audio_tb f00_boot_tb f00_tang_tb \
          f00_spi_uart_tb f00_sd_card_tb f00_soc_tb \
          ism_directed_tb; do
    echo "== $tb"
    "$GHDL" -e --std=08 "$tb"
    "$GHDL" -r --std=08 "$tb"
done
echo "tang/run-tests.sh: ALL TESTBENCHES PASSED"
