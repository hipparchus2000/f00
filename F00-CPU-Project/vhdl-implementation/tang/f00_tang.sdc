# f00 Tang Nano 9K timing constraints (starting point).
# The PLL outputs (135 MHz TMDS serialiser, 81 MHz PSRAM memory
# clock) are generated inside the design; Gowin derives their
# constraints from the rPLL/IP configuration, so only the board
# clock is constrained here. Reconcile clock names with the
# generated PLL wrappers at bring-up and add generated-clock /
# false-path constraints for the PSRAM clock-domain crossing and
# the gated CPU clock as the timing report demands.
create_clock -name CLK27 -period 37.037 -waveform {0 18.518} [get_ports {CLK27}]
