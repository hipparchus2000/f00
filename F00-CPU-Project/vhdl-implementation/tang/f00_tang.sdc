# f00 Tang Nano 9K timing constraints.
# Board/pixel clock 27 MHz. The CPU runs on a divide-by-3 gated
# clock (9 MHz, 111 ns): worst CPU path measured 100.5 ns in
# Gowin PnR 24 Dec 2026 (IR -> regfile -> MMU -> RAM/MMIO mux
# -> regfile write), so 27 MHz CPU operation does not close.
# Video/AY/UART/SD remain at 27 MHz (measured slack +0.55 ns).
# PLL outputs (135 MHz TMDS, 81 MHz PSRAM) are derived by Gowin
# from the rPLL configuration.
create_clock -name CLK27 -period 37.037 -waveform {0 18.518} [get_ports {CLK27}]
create_generated_clock -name CPUCLK -source [get_ports {CLK27}] -divide_by 3 [get_nets {top/soc/cpu_clk}]
# CPU outputs are sampled by 27 MHz SoC registers only on the
# cpu_strobe cycle (the CPU edge), and SoC/RAM data presented
# to the CPU is stable across the 3-cycle CPU period: both
# crossings are 3-cycle multicycle paths.
set_multicycle_path -setup 3 -from [get_clocks {CPUCLK}] -to [get_clocks {CLK27}]
set_multicycle_path -hold 2 -from [get_clocks {CPUCLK}] -to [get_clocks {CLK27}]
set_multicycle_path -setup 3 -from [get_clocks {CLK27}] -to [get_clocks {CPUCLK}]
set_multicycle_path -hold 2 -from [get_clocks {CLK27}] -to [get_clocks {CPUCLK}]
# Async reset release is not a timed launch: reset synchroniser
# output feeds async clear/preset pins across CPU and SoC, and
# STA otherwise times reset->decode->SoC-register paths at
# 27 MHz (worst -25.7 ns, 2522 endpoints, repack10). First CPU
# fetch/strobe is many cycles after release.
set_false_path -from [get_nets {top/reset_n}]
