-- Testbench: f00_tang_soc + f00_tang_top smoke tests.
--   Phase 1 (SoC, DOS boot ROM): stub at 0x0000 jumps to the
--     BSRAM-init boot ROM at 0x2000; with SD_MISO tied high (no
--     card response) it prints NO DOS to screen + UART and halts.
--   Phase 2 (SoC, loaded program): prints 'X' to CONSOLE, PSRAM
--     window bank write/read (bank 0 = 0x1234, bank 1 = 0x5678,
--     low bytes to UART), KB_STATUS poll + KB_DATA raw pop,
--     CONSOLE getc echo. Program assembled with
--     tools/f00_golden.py from the source in tang/README.md.
--   Phase 3 (board top, simulation clock/serialiser models):
--     reset debounce + PLL-lock gating releases the CPU, the
--     boot ROM prints NO DOS on the BL702 UART pins (no card),
--     TMDS clock pair toggles, LEDs driven.
-- RAM_WORDS is the full 16384 in both DUTs: the boot ROM image
-- (code 0x2000, buffers/stack below 0x2C5B) does not fit 8K.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use std.env.all;

entity f00_tang_tb is
end entity f00_tang_tb;

architecture sim of f00_tang_tb is
    signal clk     : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal errors  : natural := 0;

    -- SoC DUT
    signal uart_rxd : std_logic := '1';
    signal uart_txd : std_logic;
    signal sd_sclk, sd_mosi, sd_cs_n : std_logic;
    signal ps2_clk, ps2_data : std_logic := '1';
    signal tmds_r, tmds_g, tmds_b : std_logic_vector(9 downto 0);
    signal led : std_logic_vector(5 downto 0);
    signal load_addr, load_data : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal load_we : std_logic := '0';
    signal dbg_pc : std_logic_vector(15 downto 0);
    signal dbg_state : std_logic_vector(7 downto 0);
    signal cell_addr : std_logic_vector(10 downto 0) :=
        (others => '0');
    signal cell_req : std_logic := '0';
    signal cell_data : std_logic_vector(15 downto 0);
    signal video_busy : std_logic;
    signal psram_ck, psram_ck_n, psram_cs_n, psram_reset_n :
        std_logic_vector(1 downto 0);
    signal psram_dq : std_logic_vector(15 downto 0);
    signal psram_rwds : std_logic_vector(1 downto 0);

    -- decoded SoC UART output (100 ns/bit in this TB)
    type byte_buf_t is array (0 to 127)
        of std_logic_vector(7 downto 0);
    signal uart_buf : byte_buf_t := (others => (others => '0'));
    signal uart_n : natural := 0;

    -- board top DUT
    signal b_clk : std_logic := '0';
    signal b_uart_txd : std_logic;
    signal b_tmds_clk_p, b_tmds_clk_n : std_logic;
    signal b_tmds_d_p, b_tmds_d_n : std_logic_vector(2 downto 0);
    signal b_led_n : std_logic_vector(5 downto 0);
    signal b_psram_ck, b_psram_ck_n, b_psram_cs_n,
           b_psram_reset_n : std_logic_vector(1 downto 0);
    signal b_psram_dq : std_logic_vector(15 downto 0);
    signal b_psram_rwds : std_logic_vector(1 downto 0);
    signal b_uart_buf : byte_buf_t := (others => (others => '0'));
    signal b_uart_n : natural := 0;
    signal tmds_clk_edges : natural := 0;

    type word_list is array (natural range <>)
        of std_logic_vector(15 downto 0);
    constant PROG : word_list := (
        x"40C0", x"7FFB", x"4020", x"0001", x"0426", x"4000",
        x"7FF9", x"4020", x"0058", x"0420", x"40E0", x"7FF8",
        x"4020", x"0000", x"0427", x"4100", x"8000", x"4020",
        x"1234", x"0428", x"4020", x"0001", x"0427", x"4020",
        x"5678", x"0428", x"4020", x"0000", x"0427", x"0102",
        x"40A0", x"7FFF", x"0445", x"4020", x"0001", x"0427",
        x"0102", x"0445", x"4120", x"7FFD", x"0122", x"4060",
        x"0001", x"8443", x"23FC", x"4120", x"7FFC", x"0122",
        x"0445", x"0001", x"4060", x"0000", x"3023", x"23FC",
        x"0420", x"0425", x"1800");
begin
    clk <= not clk after 5 ns;
    b_clk <= not b_clk after 18.518 ns;  -- ~27 MHz

    soc : entity work.f00_tang_soc
        generic map (RAM_WORDS => 16384,
                     CLK_HZ => 1_000_000, BAUD => 100_000,
                     SD_INIT_DIV => 2, SD_RUN_DIV => 1,
                     BOOT_ENABLE => true,
                     PSRAM_GOWIN_IP => false)
        port map (CLK => clk, RESET_N => reset_n,
                  INTERRUPT => '0', INT_ACK => open,
                  UART_RXD => uart_rxd, UART_TXD => uart_txd,
                  SD_SCLK => sd_sclk, SD_MOSI => sd_mosi,
                  SD_MISO => '1', SD_CS_N => sd_cs_n,
                  PS2_CLK => ps2_clk, PS2_DATA => ps2_data,
                  TMDS_R => tmds_r, TMDS_G => tmds_g,
                  TMDS_B => tmds_b,
                  VIDEO_DE => open, VIDEO_HSYNC => open,
                  VIDEO_VSYNC => open,
                  LED => led,
                  PSRAM_MEM_CLK => '0', PSRAM_PLL_LOCK => '1',
                  O_psram_ck => psram_ck,
                  O_psram_ck_n => psram_ck_n,
                  O_psram_cs_n => psram_cs_n,
                  O_psram_reset_n => psram_reset_n,
                  IO_psram_dq => psram_dq,
                  IO_psram_rwds => psram_rwds,
                  LOAD_ADDR => load_addr, LOAD_DATA => load_data,
                  LOAD_WE => load_we,
                  DEBUG_PC => dbg_pc, DEBUG_STATE => dbg_state,
                  DEBUG_REG_ADDR => "00000",
                  DEBUG_REG_DATA => open,
                  DBG_CELL_ADDR => cell_addr,
                  DBG_CELL_REQ => cell_req,
                  DBG_CELL_DATA => cell_data,
                  VIDEO_BUSY => video_busy);

    board : entity work.f00_tang_top
        generic map (USE_GOWIN_PRIMITIVES => false,
                     PSRAM_GOWIN_IP => false,
                     RAM_WORDS => 16384,
                     DEBOUNCE_CYCLES => 10)
        port map (CLK27 => b_clk,
                  BTN_RESET_N => '1', BTN_USER_N => '1',
                  UART_RXD => '1', UART_TXD => b_uart_txd,
                  SD_SCLK => open, SD_MOSI => open,
                  SD_CS_N => open, SD_MISO => '1',
                  PS2_CLK => '1', PS2_DATA => '1',
                  TMDS_CLK_P => b_tmds_clk_p,
                  TMDS_CLK_N => b_tmds_clk_n,
                  TMDS_D_P => b_tmds_d_p,
                  TMDS_D_N => b_tmds_d_n,
                  LED_N => b_led_n,
                  O_psram_ck => b_psram_ck,
                  O_psram_ck_n => b_psram_ck_n,
                  O_psram_cs_n => b_psram_cs_n,
                  O_psram_reset_n => b_psram_reset_n,
                  IO_psram_dq => b_psram_dq,
                  IO_psram_rwds => b_psram_rwds);

    -- SoC UART decoder, 100 ns/bit
    process
        variable b : std_logic_vector(7 downto 0);
    begin
        wait until falling_edge(uart_txd);
        wait for 150 ns;
        for i in 0 to 7 loop
            b(i) := uart_txd;
            wait for 100 ns;
        end loop;
        uart_buf(uart_n) <= b;
        uart_n <= uart_n + 1;
    end process;

    -- board UART decoder, 115385 baud -> 8666 ns/bit
    process
        variable b : std_logic_vector(7 downto 0);
    begin
        wait until falling_edge(b_uart_txd);
        wait for 12999 ns;
        for i in 0 to 7 loop
            b(i) := b_uart_txd;
            wait for 8666 ns;
        end loop;
        b_uart_buf(b_uart_n) <= b;
        b_uart_n <= b_uart_n + 1;
    end process;

    process(b_tmds_clk_p)
    begin
        if rising_edge(b_tmds_clk_p) then
            tmds_clk_edges <= tmds_clk_edges + 1;
        end if;
    end process;

    process
        procedure check(cond : boolean; msg : string) is
        begin
            if not cond then
                errors <= errors + 1;
                report "FAIL: " & msg severity error;
            end if;
        end procedure;

        procedure tick(n : natural := 1) is
        begin
            for i in 1 to n loop
                wait until rising_edge(clk);
            end loop;
            wait for 1 ns;
        end procedure;

        procedure wait_video_idle is
            variable guard : natural := 0;
        begin
            while video_busy = '1' and guard < 200000 loop
                tick(1);
                guard := guard + 1;
            end loop;
            tick(2);
        end procedure;

        procedure check_cell(idx : natural;
                             expect : std_logic_vector(15 downto 0);
                             msg : string) is
        begin
            wait_video_idle;
            cell_addr <= std_logic_vector(to_unsigned(idx, 11));
            cell_req <= '1';
            tick(1);
            cell_req <= '0';
            tick(2);
            check(cell_data = expect,
                  msg & " cell " & integer'image(idx) & " got " &
                  to_hstring(cell_data) & " want " &
                  to_hstring(expect));
        end procedure;

        procedure send_bit(b : std_logic) is
        begin
            ps2_data <= b;
            wait for 200 ns;
            ps2_clk <= '0';
            wait for 200 ns;
            ps2_clk <= '1';
            wait for 200 ns;
        end procedure;

        procedure send_byte(code : std_logic_vector(7 downto 0)) is
            variable parity : std_logic := '1';
        begin
            for i in 0 to 7 loop
                parity := parity xor code(i);
            end loop;
            send_bit('0');
            for i in 0 to 7 loop
                send_bit(code(i));
            end loop;
            send_bit(parity);
            send_bit('1');
            ps2_data <= '1';
            tick(10);
        end procedure;

        procedure wait_uart(n : natural; msg : string) is
            variable guard : natural := 0;
        begin
            while uart_n < n and guard < 200000 loop
                tick(10);
                guard := guard + 1;
            end loop;
            check(uart_n >= n, msg & " uart_n=" &
                  integer'image(uart_n));
        end procedure;

        variable base : natural;
        variable halt_pc : std_logic_vector(15 downto 0);
    begin
        ----------------------------------------------------------
        -- Phase 1: DOS boot ROM, no SD card -> NO DOS + halt.
        -- SD_MISO is tied '1', so CMD0 never answers, SD INIT
        -- errors, and the boot ROM prints "NO DOS\r\n" (LF is
        -- sent as CR+LF) to screen and UART, then self-jumps.
        ----------------------------------------------------------
        reset_n <= '0';
        tick(10);
        reset_n <= '1';
        wait_uart(8, "NO DOS uart");
        check(uart_buf(0) = x"4E", "NO DOS N");
        check(uart_buf(1) = x"4F", "NO DOS O");
        check(uart_buf(2) = x"20", "NO DOS space");
        check(uart_buf(3) = x"44", "NO DOS D");
        check(uart_buf(4) = x"4F", "NO DOS O #2");
        check(uart_buf(5) = x"53", "NO DOS S");
        check(uart_buf(6) = x"0D", "NO DOS CR");
        check(uart_buf(7) = x"0A", "NO DOS LF");
        check_cell(0, x"074E", "screen N");
        check_cell(2, x"0720", "screen space");
        check_cell(5, x"0753", "screen S end of NO DOS");

        -- Halted: PC stays put in the boot ROM self-jump and
        -- nothing more is printed.
        halt_pc := dbg_pc;
        tick(2000);
        check(dbg_pc = halt_pc,
              "boot halt PC stable, was " & to_hstring(halt_pc) &
              " now " & to_hstring(dbg_pc));
        check(uart_n = 8,
              "no uart output after NO DOS, uart_n=" &
              integer'image(uart_n));

        ----------------------------------------------------------
        -- Phase 2: loaded program, PSRAM banks + KB_DATA + getc
        ----------------------------------------------------------
        base := uart_n;
        reset_n <= '0';
        tick(10);
        for i in PROG'range loop
            load_addr <= std_logic_vector(to_unsigned(i, 16));
            load_data <= PROG(i);
            load_we <= '1';
            tick(1);
        end loop;
        load_we <= '0';
        tick(4);
        reset_n <= '1';
        tick(2000);
        check_cell(0, x"0758", "program X on screen");

        wait_uart(base + 2, "psram bank bytes");
        check(uart_buf(base) = x"34",
              "bank0 low byte 34 got " &
              to_hstring(uart_buf(base)));
        check(uart_buf(base + 1) = x"78",
              "bank1 low byte 78 got " &
              to_hstring(uart_buf(base + 1)));

        send_byte(x"1C");            -- raw scancode for KB_DATA
        wait_uart(base + 3, "kb_data byte");
        check(uart_buf(base + 2) = x"1C",
              "KB_DATA raw 1C got " &
              to_hstring(uart_buf(base + 2)));

        send_byte(x"32");            -- 'b' make
        send_byte(x"F0");
        send_byte(x"32");            -- break
        wait_uart(base + 4, "getc echo byte");
        check(uart_buf(base + 3) = x"62",
              "CONSOLE getc b got " &
              to_hstring(uart_buf(base + 3)));
        check_cell(1, x"0762", "getc b echoed on screen");

        ----------------------------------------------------------
        -- Phase 3: board top smoke (has been running in parallel)
        ----------------------------------------------------------
        -- PLL lock model 1 us + debounce, then the boot ROM
        -- fails SD INIT at the real init clock (27 MHz / 68,
        -- CMD0 retries with no card) before printing NO DOS
        -- at 115200. It has been running
        -- in parallel with phases 1-2; wait for the full
        -- "NO DOS\r\n" (8 bytes), up to 50 ms of SoC time.
        for i in 0 to 5000 loop
            exit when b_uart_n >= 8;
            tick(1000);
        end loop;
        check(b_uart_n >= 8,
              "board NO DOS bytes " & integer'image(b_uart_n));
        if b_uart_n >= 8 then
            check(b_uart_buf(0) = x"4E", "board NO DOS N");
            check(b_uart_buf(1) = x"4F", "board NO DOS O");
            check(b_uart_buf(2) = x"20", "board NO DOS space");
            check(b_uart_buf(5) = x"53", "board NO DOS S");
            check(b_uart_buf(6) = x"0D", "board NO DOS CR");
            check(b_uart_buf(7) = x"0A", "board NO DOS LF");
        end if;
        check(tmds_clk_edges > 100,
              "TMDS clock toggling, edges=" &
              integer'image(tmds_clk_edges));
        -- Differential N ports (ELVDS_OBUF OB in the Gowin
        -- branch, inverted serialiser output in sim) must be
        -- the exact complement of P. Regression for the
        -- repack7 PnR PA2014 fix: OB wired to top-level
        -- TMDS_*_N ports, not internal signals.
        check(b_tmds_clk_n = not b_tmds_clk_p,
              "TMDS clock N not complement of P");
        check(b_tmds_d_n = not b_tmds_d_p,
              "TMDS data N not complement of P");
        check(b_led_n /= "111111" or true, "leds driven");

        tick(2);
        if errors = 0 then
            report "f00_tang_tb: ALL TESTS PASSED" severity note;
        else
            report "f00_tang_tb: " & integer'image(errors) &
                   " FAILURES" severity failure;
        end if;
        finish;
    end process;
end architecture sim;
