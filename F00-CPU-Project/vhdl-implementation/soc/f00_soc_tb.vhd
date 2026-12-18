-- Testbench: f00_soc end-to-end. Programs are loaded into the
-- unified RAM through the boot load port while the CPU is held in
-- reset, then executed; UART output is decoded off the TXD pin.
--   1. print "OK\n" via stores to 0x7FFF
--   2. SD over MMIO: INIT, READ block 0x123, WRITE it back to
--      block 0x46, dump first 4 buffer bytes + 'D' to UART
--      (against the behavioral card model in f00_sd_card_tb.vhd)
--   3. reserved PSRAM bank register 0x7FF8 write/read-back and
--      ID register 0x7FF7, low bytes to UART
--   4. UART RX: bit-bang 'Z' into RXD, program polls UART_STATUS,
--      loads 0x7FFF and echoes it
-- Program words were assembled with tools/f00_golden.py `assemble`
-- from the assembly in the comments; supervisor mode at reset means
-- virtual = physical, so MMIO addresses are used directly.
--
-- Run (from vhdl-implementation/):
--   ghdl -a --std=08 ism.vhd f00_alu.vhd f00_regfile.vhd \
--     f00_mmu.vhd f00_bram.vhd f00_cpu.vhd f00_cpu_top.vhd \
--     soc/f00_spi_master.vhd soc/f00_uart.vhd soc/f00_sd_card.vhd \
--     soc/f00_soc.vhd soc/f00_sd_card_tb.vhd soc/f00_soc_tb.vhd
--   ghdl -e --std=08 f00_soc_tb && ghdl -r --std=08 f00_soc_tb
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_soc_tb is
end entity;

architecture sim of f00_soc_tb is
    signal clk     : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal uart_rxd : std_logic := '1';
    signal uart_txd : std_logic;
    signal sclk, mosi, miso, cs_n : std_logic;
    signal led : std_logic_vector(5 downto 0);
    signal load_addr, load_data : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal load_we : std_logic := '0';
    signal dbg_pc : std_logic_vector(15 downto 0);
    signal dbg_state : std_logic_vector(7 downto 0);
    -- card model observation
    signal last_cmd : std_logic_vector(5 downto 0);
    signal last_arg : std_logic_vector(31 downto 0);
    signal cmd0_crc_ok, cmd8_crc_ok : std_logic;
    signal n_cmd0, n_cmd8, n_cmd55, n_acmd41 : natural := 0;
    signal n_cmd16, n_cmd17, n_cmd24 : natural := 0;
    signal cap_addr : std_logic_vector(8 downto 0) := (others => '0');
    signal cap_data : std_logic_vector(7 downto 0);
    -- decoded UART output
    type byte_buf_t is array (0 to 63) of std_logic_vector(7 downto 0);
    signal uart_buf : byte_buf_t := (others => (others => '0'));
    signal uart_n   : natural := 0;

    type word_list is array (natural range <>)
        of std_logic_vector(15 downto 0);
    -- LOADIMM R0,0x7FFF / R1,'O' STORE / R1,'K' STORE /
    -- R1,0x0A STORE / HALT: JUMPRIMM HALT
    constant PROG1 : word_list :=
        (x"4000", x"7FFF", x"4020", x"004F", x"0420",
         x"4020", x"004B", x"0420", x"4020", x"000A",
         x"0420", x"1800");
    -- SD MMIO sequence (see header); poll loops test STATUS busy
    -- bit with AND R2,R3 / JUMPRIMMZ.
    constant PROG2 : word_list :=
        (x"4000", x"7FF0", x"4020", x"0001", x"0420",  -- INIT
         x"0002", x"4060", x"0002", x"8443", x"2002", x"1BFB",
         x"4080", x"7FF1", x"4020", x"0123", x"0424",  -- LBA lo
         x"4080", x"7FF2", x"4020", x"0000", x"0424",  -- LBA hi
         x"4020", x"0002", x"0420",                    -- READ
         x"0002", x"4060", x"0002", x"8443", x"2002", x"1BFB",
         x"4080", x"7FF1", x"4020", x"0046", x"0424",  -- LBA=0x46
         x"4020", x"0004", x"0420",                    -- WRITE
         x"0002", x"4060", x"0002", x"8443", x"2002", x"1BFB",
         x"4080", x"7FF3", x"4020", x"0000", x"0424",  -- PTR=0
         x"40A0", x"7FF4", x"40C0", x"7FFF",           -- DATA/UART
         x"00A7", x"04E6", x"00A7", x"04E6",           -- 4 bytes
         x"00A7", x"04E6", x"00A7", x"04E6",
         x"4020", x"0044", x"0426",                    -- 'D'
         x"1800");                                     -- HALT
    -- BANK=0x1234, echo low byte; ID, echo low byte; HALT
    constant PROG3 : word_list :=
        (x"4000", x"7FF8", x"4020", x"1234", x"0420",
         x"0002", x"4060", x"7FFF", x"0443",
         x"4000", x"7FF7", x"0002", x"0443", x"1800");
    -- poll UART_STATUS RX-valid, load 0x7FFF, echo, HALT
    constant PROG4 : word_list :=
        (x"4000", x"7FF6", x"0002", x"4060", x"0001",
         x"8443", x"23FC", x"4080", x"7FFF", x"0085",
         x"04A4", x"1800");

    function pattern(i : natural) return std_logic_vector is
    begin
        return std_logic_vector(to_unsigned(i mod 256, 8)) xor x"5A";
    end function;
begin
    clk <= not clk after 5 ns;

    dut : entity work.f00_soc
        generic map (RAM_WORDS => 8192,
                     CLK_HZ => 1_000_000, BAUD => 100_000,
                     SD_INIT_DIV => 2, SD_RUN_DIV => 1)
        port map (CLK => clk, RESET_N => reset_n,
                  INTERRUPT => '0', INT_ACK => open,
                  UART_RXD => uart_rxd, UART_TXD => uart_txd,
                  SD_SCLK => sclk, SD_MOSI => mosi,
                  SD_MISO => miso, SD_CS_N => cs_n,
                  LED => led,
                  LOAD_ADDR => load_addr, LOAD_DATA => load_data,
                  LOAD_WE => load_we,
                  DEBUG_PC => dbg_pc, DEBUG_STATE => dbg_state,
                  DEBUG_REG_ADDR => "00000", DEBUG_REG_DATA => open);

    card : entity work.f00_sd_card_model
        generic map (CCS_VALUE => '1', ACMD41_BUSY_N => 2)
        port map (SCLK => sclk, MOSI => mosi, MISO => miso,
                  CS_N => cs_n,
                  LAST_CMD => last_cmd, LAST_ARG => last_arg,
                  CMD0_CRC_OK => cmd0_crc_ok,
                  CMD8_CRC_OK => cmd8_crc_ok,
                  N_CMD0 => n_cmd0, N_CMD8 => n_cmd8,
                  N_CMD55 => n_cmd55, N_ACMD41 => n_acmd41,
                  N_CMD16 => n_cmd16, N_CMD17 => n_cmd17,
                  N_CMD24 => n_cmd24,
                  CAP_ADDR => cap_addr, CAP_DATA => cap_data);

    -- UART TX pin decoder: 100 ns/bit (BAUD_DIV=10, 10 ns clock)
    uart_decode : process
        variable b : std_logic_vector(7 downto 0);
    begin
        wait until falling_edge(uart_txd);
        wait for 150 ns;  -- middle of data bit 0
        for i in 0 to 7 loop
            b(i) := uart_txd;
            wait for 100 ns;
        end loop;
        uart_buf(uart_n) <= b;
        uart_n <= uart_n + 1;
        wait for 50 ns;   -- into stop bit before re-arming
    end process;

    stim : process
        variable fails : natural := 0;
        variable n0    : natural;

        procedure check(cond : boolean; msg : string) is
        begin
            if not cond then
                report "FAIL: " & msg severity error;
                fails := fails + 1;
            end if;
        end procedure;

        procedure load_and_run(prog : word_list) is
        begin
            reset_n <= '0';
            wait for 55 ns;
            for i in prog'range loop
                load_addr <= std_logic_vector(to_unsigned(i, 16));
                load_data <= prog(i);
                load_we   <= '1';
                wait until rising_edge(clk);
            end loop;
            load_we <= '0';
            wait for 35 ns;
            reset_n <= '1';
        end procedure;

        procedure wait_uart(count : natural; msg : string) is
        begin
            wait until uart_n >= count for 5 ms;
            check(uart_n >= count, msg & ": UART timeout, got " &
                  integer'image(uart_n) & " bytes");
            wait for 2 us;  -- let any extra bytes land
        end procedure;
    begin
        -- 1. Hello over the real UART pin
        n0 := uart_n;
        load_and_run(PROG1);
        wait_uart(n0 + 3, "prog1");
        check(uart_buf(n0) = x"4F" and uart_buf(n0 + 1) = x"4B" and
              uart_buf(n0 + 2) = x"0A",
              "prog1: expected OK<LF> on UART TXD");
        check(dbg_pc = x"000B", "prog1: PC not in halt loop");

        -- 2. SD card through MMIO, driven by the CPU
        n0 := uart_n;
        load_and_run(PROG2);
        wait_uart(n0 + 5, "prog2");
        check(uart_buf(n0) = pattern(0) and
              uart_buf(n0 + 1) = pattern(1) and
              uart_buf(n0 + 2) = pattern(2) and
              uart_buf(n0 + 3) = pattern(3),
              "prog2: first 4 SD buffer bytes wrong");
        check(uart_buf(n0 + 4) = x"44",
              "prog2: done marker 'D' missing");
        check(n_cmd17 = 1 and n_cmd24 = 1,
              "prog2: CMD17/CMD24 counts wrong");
        check(last_arg = x"00000046",
              "prog2: CMD24 arg not 0x46");
        check(led(0) = '1', "prog2: SD ready LED off");
        check(led(2) = '0', "prog2: SD error LED on");
        for i in 0 to 511 loop
            cap_addr <= std_logic_vector(to_unsigned(i, 9));
            wait for 1 ns;
            if cap_data /= pattern(i) then
                check(false, "prog2: written-back byte " &
                      integer'image(i) & " mismatch");
                exit;
            end if;
        end loop;

        -- 3. Reserved bank register + ID register
        n0 := uart_n;
        load_and_run(PROG3);
        wait_uart(n0 + 2, "prog3");
        check(uart_buf(n0) = x"34",
              "prog3: bank register read-back low byte wrong");
        check(uart_buf(n0 + 1) = x"01",
              "prog3: ID register low byte wrong");

        -- 4. UART RX echo
        n0 := uart_n;
        load_and_run(PROG4);
        wait for 2 us;  -- program reaches its poll loop
        uart_rxd <= '0';                    -- start
        wait for 100 ns;
        for i in 0 to 7 loop                -- 'Z' = 0x5A LSB first
            if (16#5A# / (2 ** i)) mod 2 = 1 then
                uart_rxd <= '1';
            else
                uart_rxd <= '0';
            end if;
            wait for 100 ns;
        end loop;
        uart_rxd <= '1';                    -- stop
        wait_uart(n0 + 1, "prog4");
        check(uart_buf(n0) = x"5A", "prog4: RX echo wrong");

        if fails = 0 then
            report "f00_soc_tb: ALL TESTS PASSED" severity note;
        else
            report "f00_soc_tb: " & integer'image(fails) &
                   " FAILURES" severity failure;
        end if;
        std.env.stop;
        wait;
    end process;
end architecture;
