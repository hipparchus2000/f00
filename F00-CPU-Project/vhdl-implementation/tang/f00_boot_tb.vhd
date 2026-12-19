-- Testbench: f00 boot ROM successful DOS.SYS load path.
--   Phase 1 (bad BPB): boot signature zeroed -> NO DOS.
--   Phase 2 (no DOS.SYS): root entry renamed -> NO DOS.
--   Phase 3 (good card): image-backed SD model holding the
--     standard f00fs FAT16 boot image; boot ROM must load
--     DOS.SYS, DOS banner + A:\> prompt appear on UART, DIR
--     (typed over UART RX fallback) lists DOS.SYS.
-- Failed boots leave stub+boot ROM intact, so one SoC is
-- reset between phases with the card image reloaded.
-- The SD model is SDHC (CCS=1, block addressing), writable
-- (CMD24 stored), sectors beyond the sparse image read zero.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use work.f00_boot_image_pkg.all;

entity f00_sd_image_model is
    port (
        MODE : in  natural;  -- 0 good, 1 no DOS.SYS, 2 bad BPB
        RELOAD : in std_logic;  -- pulse: restore image per MODE
        SCLK : in  std_logic;
        MOSI : in  std_logic;
        MISO : out std_logic;
        CS_N : in  std_logic;
        N_CMD17 : out integer;
        N_CMD24 : out integer
    );
end entity f00_sd_image_model;

architecture behavioral of f00_sd_image_model is
    -- writable store for LBAs 0..1023 (image highest LBA 774
    -- at 19 Dec 2026 with the full program library; headroom
    -- so DOS/library growth does not break this bound again --
    -- if the generated package reports a highest LBA >= 1024,
    -- raise this)
    type store_t is array (0 to 1023) of f00_sector_t;
    function init_store(mode_v : natural) return store_t is
        variable s : store_t := (others => (others => x"00"));
    begin
        for i in F00_BOOT_IMAGE'range loop
            s(F00_BOOT_IMAGE(i).lba) := F00_BOOT_IMAGE(i).data;
        end loop;
        if mode_v = 1 then
            -- rename DOS.SYS root entry (root dir from sector
            -- 161; with 28 files DOS.SYS is in sector 162, so
            -- scan three root sectors for "DOS     SYS")
            for sec in 161 to 163 loop
                for e in 0 to 15 loop
                    if s(sec)(e * 32) = x"44" and
                       s(sec)(e * 32 + 1) = x"4F" and
                       s(sec)(e * 32 + 8) = x"53" then
                        s(sec)(e * 32) := x"58";  -- 'X'
                    end if;
                end loop;
            end loop;
        elsif mode_v = 2 then
            s(0)(510) := x"00";
            s(0)(511) := x"00";
        end if;
        return s;
    end function;
    signal miso_r : std_logic := '1';
begin
    MISO <= miso_r;


    card : process(CS_N, SCLK, RELOAD)
        type queue_t is array (0 to 1023) of std_logic_vector(7 downto 0);
        variable queue    : queue_t := (others => x"FF");
        variable q_head   : natural := 0;
        variable q_tail   : natural := 0;
        variable tx_shift : std_logic_vector(7 downto 0) := x"FF";
        variable rx_shift : std_logic_vector(7 downto 0) := x"00";
        variable bits     : natural := 0;
        type cmd_buf_t is array (0 to 5) of std_logic_vector(7 downto 0);
        variable cmd_buf  : cmd_buf_t := (others => x"FF");
        variable cmd_idx  : natural := 0;
        variable app_cmd  : boolean := false;
        variable ready    : boolean := false;
        variable acmd41_n : natural := 0;
        variable wr_state : natural := 0;
        variable wr_idx   : natural := 0;
        variable wr_crc_n : natural := 0;
        variable wr_lba   : natural := 0;
        type resp_t is array (0 to 600) of std_logic_vector(7 downto 0);
        variable resp     : resp_t := (others => x"FF");
        variable resp_n   : natural := 0;
        variable b        : std_logic_vector(7 downto 0);
        variable cmd      : std_logic_vector(5 downto 0);
        variable arg      : std_logic_vector(31 downto 0);
        variable lba      : natural;
        variable store    : store_t := init_store(2);
        variable n17      : integer := 0;
        variable n24      : integer := 0;
    begin
        if RELOAD'event and RELOAD = '1' then
            store := init_store(MODE);
        elsif CS_N'event and CS_N = '1' then
            miso_r   <= '1';
            q_head   := q_tail;
            cmd_idx  := 0;
            wr_state := 0;
            bits     := 0;
        elsif CS_N'event and CS_N = '0' then
            bits     := 0;
            rx_shift := x"00";
            if q_head /= q_tail then
                tx_shift := queue(q_head);
                q_head   := (q_head + 1) mod 1024;
            else
                tx_shift := x"FF";
            end if;
            miso_r <= tx_shift(7);
        elsif CS_N = '0' and falling_edge(SCLK) then
            if bits = 8 then
                bits := 0;
                if q_head /= q_tail then
                    tx_shift := queue(q_head);
                    q_head   := (q_head + 1) mod 1024;
                else
                    tx_shift := x"FF";
                end if;
                miso_r <= tx_shift(7);
            else
                tx_shift := tx_shift(6 downto 0) & '1';
                miso_r   <= tx_shift(7);
            end if;
        elsif CS_N = '0' and rising_edge(SCLK) then
            rx_shift := rx_shift(6 downto 0) & MOSI;
            bits := bits + 1;
            if bits = 8 then
                b := rx_shift;
                resp_n := 0;
                if wr_state = 1 then
                    if b = x"FE" then
                        wr_state := 2;
                        wr_idx   := 0;
                    end if;
                elsif wr_state = 2 then
                    if wr_lba <= 703 then
                        store(wr_lba)(wr_idx) := b;
                    end if;
                    wr_idx := wr_idx + 1;
                    if wr_idx = 512 then
                        wr_state := 3;
                        wr_crc_n := 0;
                    end if;
                elsif wr_state = 3 then
                    wr_crc_n := wr_crc_n + 1;
                    if wr_crc_n = 2 then
                        wr_state := 0;
                        resp(0) := x"E5";
                        resp(1) := x"00";
                        resp(2) := x"00";
                        resp(3) := x"FF";
                        resp_n  := 4;
                    end if;
                elsif cmd_idx = 0 then
                    if b(7 downto 6) = "01" then
                        cmd_buf(0) := b;
                        cmd_idx := 1;
                    end if;
                else
                    cmd_buf(cmd_idx) := b;
                    cmd_idx := cmd_idx + 1;
                    if cmd_idx = 6 then
                        cmd_idx := 0;
                        cmd := cmd_buf(0)(5 downto 0);
                        arg := cmd_buf(1) & cmd_buf(2) &
                               cmd_buf(3) & cmd_buf(4);
                        lba := to_integer(unsigned(arg(15 downto 0)));
                        resp(0) := x"FF";
                        case cmd is
                            when "000000" =>  -- CMD0
                                ready := false;
                                app_cmd := false;
                                acmd41_n := 0;
                                resp(1) := x"01";
                                resp_n := 2;
                            when "001000" =>  -- CMD8
                                resp(1) := x"01";
                                resp(2) := x"00";
                                resp(3) := x"00";
                                resp(4) := x"01";
                                resp(5) := x"AA";
                                resp_n := 6;
                            when "110111" =>  -- CMD55
                                app_cmd := true;
                                if ready then
                                    resp(1) := x"00";
                                else
                                    resp(1) := x"01";
                                end if;
                                resp_n := 2;
                            when "101001" =>  -- ACMD41
                                if not app_cmd then
                                    resp(1) := x"05";
                                else
                                    acmd41_n := acmd41_n + 1;
                                    if acmd41_n <= 2 then
                                        resp(1) := x"01";
                                    else
                                        ready := true;
                                        resp(1) := x"00";
                                    end if;
                                end if;
                                app_cmd := false;
                                resp_n := 2;
                            when "111010" =>  -- CMD58 OCR, CCS=1
                                resp(1) := x"00";
                                resp(2) := x"C0";
                                resp(3) := x"FF";
                                resp(4) := x"80";
                                resp(5) := x"00";
                                resp_n := 6;
                            when "010000" =>  -- CMD16
                                resp(1) := x"00";
                                resp_n := 2;
                            when "010001" =>  -- CMD17 read block
                                n17 := n17 + 1; N_CMD17 <= n17;
                                resp(1) := x"00";
                                resp(2) := x"FF";
                                resp(3) := x"FF";
                                resp(4) := x"FE";
                                for i in 0 to 511 loop
                                    if lba <= 703 then
                                        resp(5 + i) := store(lba)(i);
                                    else
                                        resp(5 + i) := x"00";
                                    end if;
                                end loop;
                                resp(517) := x"FF";
                                resp(518) := x"FF";
                                resp_n := 519;
                            when "011000" =>  -- CMD24 write block
                                n24 := n24 + 1; N_CMD24 <= n24;
                                wr_lba := lba;
                                resp(1) := x"00";
                                resp_n := 2;
                                wr_state := 1;
                            when others =>
                                resp(1) := x"05";
                                resp_n := 2;
                        end case;
                    end if;
                end if;
                for i in 0 to 600 loop
                    if i < resp_n then
                        queue(q_tail) := resp(i);
                        q_tail := (q_tail + 1) mod 1024;
                    end if;
                end loop;
            end if;
        end if;
    end process;
end architecture behavioral;

library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use std.env.all;

entity f00_boot_tb is
end entity f00_boot_tb;

architecture sim of f00_boot_tb is
    signal clk     : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal errors  : natural := 0;
    signal mode    : natural := 2;
    signal reload  : std_logic := '0';

    type byte_buf_t is array (0 to 2047)
        of std_logic_vector(7 downto 0);
    signal uart_rxd : std_logic := '1';
    signal uart_txd : std_logic;
    signal sd_sclk, sd_mosi, sd_miso, sd_cs_n : std_logic;
    signal n_cmd17, n_cmd24 : integer := 0;
    signal uart_buf : byte_buf_t := (others => (others => '0'));
    signal uart_n : natural := 0;
    signal uart_base : natural := 0;

    function contains(buf : byte_buf_t; base : natural;
                      n : natural; s : string) return boolean is
        variable ok : boolean;
    begin
        if n < base + s'length then
            return false;
        end if;
        for i in base to n - s'length loop
            ok := true;
            for j in s'range loop
                if buf(i + j - s'low) /=
                   std_logic_vector(to_unsigned(
                       character'pos(s(j)), 8)) then
                    ok := false;
                end if;
            end loop;
            if ok then
                return true;
            end if;
        end loop;
        return false;
    end function;
begin
    clk <= not clk after 5 ns;

    soc : entity work.f00_tang_soc
        generic map (RAM_WORDS => 16384,
                     CLK_HZ => 1_000_000, BAUD => 100_000,
                     SD_INIT_DIV => 2, SD_RUN_DIV => 1,
                     BOOT_ENABLE => true,
                     -- full 8 MB behavioural PSRAM: the DOS
                     -- formats the R: RAM disk and keeps shell
                     -- state in bank 255 before the prompt, which
                     -- the small aliased model cannot represent
                     -- (boot hung before the prompt, 19 Dec 2026)
                     PSRAM_BEHAV_WORDS => 4194304,
                     PSRAM_GOWIN_IP => false, VIDEO_ENABLE => false)
        port map (CLK => clk, RESET_N => reset_n,
                  INTERRUPT => '0', INT_ACK => open,
                  UART_RXD => uart_rxd, UART_TXD => uart_txd,
                  SD_SCLK => sd_sclk, SD_MOSI => sd_mosi,
                  SD_MISO => sd_miso, SD_CS_N => sd_cs_n,
                  PS2_CLK => '1', PS2_DATA => '1',
                  TMDS_R => open, TMDS_G => open, TMDS_B => open,
                  VIDEO_DE => open, VIDEO_HSYNC => open,
                  VIDEO_VSYNC => open,
                  LED => open,
                  PSRAM_MEM_CLK => '0', PSRAM_PLL_LOCK => '1',
                  O_psram_ck => open, O_psram_ck_n => open,
                  O_psram_cs_n => open, O_psram_reset_n => open,
                  IO_psram_dq => open, IO_psram_rwds => open,
                  LOAD_ADDR => (others => '0'),
                  LOAD_DATA => (others => '0'), LOAD_WE => '0',
                  DEBUG_PC => open, DEBUG_STATE => open,
                  DEBUG_REG_ADDR => "00000", DEBUG_REG_DATA => open,
                  DBG_CELL_ADDR => (others => '0'),
                  DBG_CELL_REQ => '0', DBG_CELL_DATA => open,
                  VIDEO_BUSY => open);

    card : entity work.f00_sd_image_model
        port map (MODE => mode, RELOAD => reload,
                  SCLK => sd_sclk, MOSI => sd_mosi,
                  MISO => sd_miso, CS_N => sd_cs_n,
                  N_CMD17 => n_cmd17, N_CMD24 => n_cmd24);

    -- UART decoder, 100 ns/bit
    process
        variable b : std_logic_vector(7 downto 0);
    begin
        wait until falling_edge(uart_txd);
        wait for 150 ns;
        for k in 0 to 7 loop
            b(k) := uart_txd;
            wait for 100 ns;
        end loop;
        uart_buf(uart_n) <= b;
        uart_n <= uart_n + 1;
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

        procedure wait_contains(s : string;
                                guard_cycles : natural;
                                msg : string) is
            variable waited : natural := 0;
        begin
            while not contains(uart_buf, uart_base, uart_n, s)
                  and waited < guard_cycles loop
                tick(1000);
                waited := waited + 1000;
                if waited mod 1000000 = 0 then
                    report msg & " progress waited=" &
                           integer'image(waited) & " uart_n=" &
                           integer'image(uart_n) & " cmd17=" &
                           integer'image(n_cmd17) severity note;
                end if;
            end loop;
            report msg & ": uart_n=" & integer'image(uart_n) &
                   " cmd17=" & integer'image(n_cmd17) &
                   " waited=" & integer'image(waited)
                severity note;
            check(contains(uart_buf, uart_base, uart_n, s), msg);
        end procedure;

        -- reset with a freshly loaded card image; failed boots
        -- leave stub+boot ROM intact so reset retries the card
        procedure reboot(m : natural) is
        begin
            reset_n <= '0';
            mode <= m;
            tick(10);
            reload <= '1';
            tick(2);
            reload <= '0';
            uart_base <= uart_n;
            tick(10);
            reset_n <= '1';
        end procedure;

        procedure uart_send(b : std_logic_vector(7 downto 0)) is
        begin
            uart_rxd <= '0';
            wait for 100 ns;
            for k in 0 to 7 loop
                uart_rxd <= b(k);
                wait for 100 ns;
            end loop;
            uart_rxd <= '1';
            wait for 200 ns;
        end procedure;

        -- Type slowly, waiting for each character's echo: the
        -- UART RX holds one byte (no FIFO) and the shell's
        -- app-VM line editor takes far longer than the old
        -- 2000-cycle gap to consume a character, so fast typing
        -- overran RX, lost the CR, and hung the test at DIR
        -- (19 Dec 2026). Echo is putc mirrored to UART.
        procedure uart_send_str(s : string) is
            variable before : natural;
            variable waited : natural;
        begin
            for j in s'range loop
                before := uart_n;
                uart_send(std_logic_vector(to_unsigned(
                    character'pos(s(j)), 8)));
                waited := 0;
                while uart_n = before and waited < 5_000_000 loop
                    tick(1000);
                    waited := waited + 1000;
                end loop;
                check(uart_n > before,
                      "echo for typed char " & s(j));
            end loop;
        end procedure;
    begin
        -- Phase 1: bad BPB signature -> NO DOS, no banner
        reboot(2);
        wait_contains("NO DOS", 5_000_000, "bad-BPB NO DOS");
        check(not contains(uart_buf, uart_base, uart_n, "F00 DOS"),
              "bad-BPB printed banner");

        -- Phase 2: DOS.SYS renamed away -> NO DOS, no banner
        reboot(1);
        wait_contains("NO DOS", 5_000_000, "no-DOS.SYS NO DOS");
        check(not contains(uart_buf, uart_base, uart_n, "F00 DOS"),
              "no-DOS.SYS printed banner");

        -- Phase 3: good card -> DOS.SYS loads, banner, prompt
        reboot(0);
        wait_contains("F00 DOS 1.0", 60_000_000, "banner");
        -- prompt measured 48.0M cycles after banner 19 Dec 2026
        -- (shell overlay load + R: format in the app VM; ~1.8 s
        -- at 27 MHz on hardware, far slower under GHDL)
        wait_contains("A:\> ", 90_000_000, "prompt");
        check(not contains(uart_buf, uart_base, uart_n, "NO DOS"),
              "good card printed NO DOS");
        check(not contains(uart_buf, uart_base, uart_n,
                           "DISK ERROR"),
              "good card DISK ERROR on mount");
        check(n_cmd17 >= 34,
              "boot read sectors cmd17=" & integer'image(n_cmd17));

        -- DIR over UART RX fallback lists folders; DIR GAMES lists programs
        -- (names print space-padded, no dot: "DOS     SYS")
        uart_base <= uart_n;
        -- let the line editor reach its first getkey poll before
        -- typing into the one-byte UART RX holding register
        tick(2_000_000);
        uart_send_str("DIR GAMES");
        uart_send(x"0D");
        wait_contains("HANGMAN", 60_000_000, "DIR GAMES lists HANGMAN");
        -- footer/prompt guards sized from simulator step counts
        -- (DIR footer ~2.1M steps after HANGMAN, prompt return
        -- ~0.9M steps; ~6.5 cycles/step in VHDL, 19 Dec 2026)
        wait_contains("bytes free", 30_000_000, "DIR free-space footer");
        wait_contains("A:\> ", 30_000_000, "prompt returns");

        tick(2);
        if errors = 0 then
            report "f00_boot_tb: ALL TESTS PASSED" severity note;
        else
            report "f00_boot_tb: " & integer'image(errors) &
                   " FAILURES" severity failure;
        end if;
        finish;
    end process;
end architecture sim;
