-- Testbench: f00_sd_card against a behavioral SD card model
-- (SPI mode). The model entity below is also used by f00_soc_tb,
-- so compile this file before f00_soc_tb.vhd.
--
-- Model behaviour: CMD0 -> R1=0x01; CMD8 -> R1=0x01 + R7
-- 00 00 01 AA; CMD55/ACMD41 -> R1=0x01 twice then 0x00; CMD58 ->
-- R1=0x00 + OCR with CCS per generic; CMD16 -> 0x00; CMD17 ->
-- 0x00, filler, 0xFE token, 512 pattern bytes, 2 CRC bytes;
-- CMD24 -> 0x00, captures token+512 bytes+CRC, replies data
-- response 0xE5 then busy 0x00 0x00 then 0xFF. Read pattern:
-- byte i = (i mod 256) xor 0x5A.
--
-- Run: ghdl -a --std=08 f00_spi_master.vhd f00_sd_card.vhd \
--        f00_sd_card_tb.vhd && ghdl -e --std=08 f00_sd_card_tb \
--        && ghdl -r --std=08 f00_sd_card_tb
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_sd_card_model is
    generic (
        CCS_VALUE       : std_logic := '1';  -- 1 = SDHC, 0 = SDSC
        ACMD41_BUSY_N   : natural   := 2     -- busy replies first
    );
    port (
        SCLK        : in  std_logic;
        MOSI        : in  std_logic;
        MISO        : out std_logic;
        CS_N        : in  std_logic;
        -- observation for testbenches
        LAST_CMD    : out std_logic_vector(5 downto 0);
        LAST_ARG    : out std_logic_vector(31 downto 0);
        CMD0_CRC_OK : out std_logic;
        CMD8_CRC_OK : out std_logic;
        N_CMD0      : out natural;
        N_CMD8      : out natural;
        N_CMD55     : out natural;
        N_ACMD41    : out natural;
        N_CMD16     : out natural;
        N_CMD17     : out natural;
        N_CMD24     : out natural;
        -- captured CMD24 block, combinational read
        CAP_ADDR    : in  std_logic_vector(8 downto 0);
        CAP_DATA    : out std_logic_vector(7 downto 0)
    );
end entity f00_sd_card_model;

architecture behavioral of f00_sd_card_model is
    type mem_t is array (0 to 511) of std_logic_vector(7 downto 0);
    signal cap_mem : mem_t := (others => (others => '0'));
    signal miso_r  : std_logic := '1';
begin
    MISO <= miso_r;
    CAP_DATA <= cap_mem(to_integer(unsigned(CAP_ADDR)));

    card : process(CS_N, SCLK)
        type queue_t is array (0 to 1023) of std_logic_vector(7 downto 0);
        variable queue    : queue_t := (others => x"FF");
        variable q_head   : natural := 0;
        variable q_tail   : natural := 0;
        variable tx_shift : std_logic_vector(7 downto 0) := x"FF";
        variable rx_shift : std_logic_vector(7 downto 0) := x"00";
        variable bits     : natural := 0;
        -- command parser
        type cmd_buf_t is array (0 to 5) of std_logic_vector(7 downto 0);
        variable cmd_buf  : cmd_buf_t := (others => x"FF");
        variable cmd_idx  : natural := 0;
        variable app_cmd  : boolean := false;
        variable ready    : boolean := false;
        variable acmd41_n : natural := 0;
        -- write-data capture: 0 none, 1 want token, 2 data, 3 crc
        variable wr_state : natural := 0;
        variable wr_idx   : natural := 0;
        variable wr_crc_n : natural := 0;
        -- response under construction
        type resp_t is array (0 to 600) of std_logic_vector(7 downto 0);
        variable resp     : resp_t := (others => x"FF");
        variable resp_n   : natural := 0;
        variable b        : std_logic_vector(7 downto 0);
        variable cmd      : std_logic_vector(5 downto 0);
        variable arg      : std_logic_vector(31 downto 0);
    begin
        if CS_N'event and CS_N = '1' then
            -- CS rise aborts: drop queued output, reset parser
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
                -- byte boundary: load next output byte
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
                if wr_state = 1 then          -- want data token
                    if b = x"FE" then
                        wr_state := 2;
                        wr_idx   := 0;
                    end if;                   -- 0xFF gap: ignore
                elsif wr_state = 2 then       -- block data
                    cap_mem(wr_idx) <= b;
                    wr_idx := wr_idx + 1;
                    if wr_idx = 512 then
                        wr_state := 3;
                        wr_crc_n := 0;
                    end if;
                elsif wr_state = 3 then       -- CRC bytes
                    wr_crc_n := wr_crc_n + 1;
                    if wr_crc_n = 2 then
                        wr_state := 0;
                        resp(0) := x"E5";     -- data accepted
                        resp(1) := x"00";     -- busy
                        resp(2) := x"00";
                        resp(3) := x"FF";     -- ready again
                        resp_n  := 4;
                    end if;
                elsif cmd_idx = 0 then
                    if b(7 downto 6) = "01" then
                        cmd_buf(0) := b;
                        cmd_idx := 1;
                    end if;                   -- 0xFF filler: ignore
                else
                    cmd_buf(cmd_idx) := b;
                    cmd_idx := cmd_idx + 1;
                    if cmd_idx = 6 then
                        cmd_idx := 0;
                        cmd := cmd_buf(0)(5 downto 0);
                        arg := cmd_buf(1) & cmd_buf(2) &
                               cmd_buf(3) & cmd_buf(4);
                        LAST_CMD <= cmd;
                        LAST_ARG <= arg;
                        resp(0) := x"FF";     -- NCR filler
                        case cmd is
                            when "000000" =>  -- CMD0
                                N_CMD0 <= N_CMD0 + 1;
                                if cmd_buf(5) = x"95" then
                                    CMD0_CRC_OK <= '1';
                                else
                                    CMD0_CRC_OK <= '0';
                                end if;
                                ready := false;
                                app_cmd := false;
                                acmd41_n := 0;
                                resp(1) := x"01";
                                resp_n := 2;
                            when "001000" =>  -- CMD8
                                N_CMD8 <= N_CMD8 + 1;
                                if cmd_buf(5) = x"87" then
                                    CMD8_CRC_OK <= '1';
                                else
                                    CMD8_CRC_OK <= '0';
                                end if;
                                resp(1) := x"01";
                                resp(2) := x"00";
                                resp(3) := x"00";
                                resp(4) := x"01";
                                resp(5) := x"AA";
                                resp_n := 6;
                            when "110111" =>  -- CMD55
                                N_CMD55 <= N_CMD55 + 1;
                                app_cmd := true;
                                if ready then
                                    resp(1) := x"00";
                                else
                                    resp(1) := x"01";
                                end if;
                                resp_n := 2;
                            when "101001" =>  -- ACMD41
                                N_ACMD41 <= N_ACMD41 + 1;
                                if not app_cmd then
                                    resp(1) := x"05";
                                else
                                    acmd41_n := acmd41_n + 1;
                                    if acmd41_n <= ACMD41_BUSY_N then
                                        resp(1) := x"01";
                                    else
                                        ready := true;
                                        resp(1) := x"00";
                                    end if;
                                end if;
                                app_cmd := false;
                                resp_n := 2;
                            when "111010" =>  -- CMD58 OCR
                                resp(1) := x"00";
                                if CCS_VALUE = '1' then
                                    resp(2) := x"C0";  -- CCS=1
                                else
                                    resp(2) := x"80";  -- CCS=0
                                end if;
                                resp(3) := x"FF";
                                resp(4) := x"80";
                                resp(5) := x"00";
                                resp_n := 6;
                            when "010000" =>  -- CMD16
                                N_CMD16 <= N_CMD16 + 1;
                                resp(1) := x"00";
                                resp_n := 2;
                            when "010001" =>  -- CMD17 read block
                                N_CMD17 <= N_CMD17 + 1;
                                resp(1) := x"00";
                                resp(2) := x"FF";
                                resp(3) := x"FF";
                                resp(4) := x"FE";
                                for i in 0 to 511 loop
                                    resp(5 + i) :=
                                        std_logic_vector(
                                            to_unsigned(i mod 256, 8))
                                        xor x"5A";
                                end loop;
                                resp(517) := x"FF";  -- CRC
                                resp(518) := x"FF";
                                resp_n := 519;
                            when "011000" =>  -- CMD24 write block
                                N_CMD24 <= N_CMD24 + 1;
                                resp(1) := x"00";
                                resp_n := 2;
                                wr_state := 1;
                            when others =>
                                resp(1) := x"05";  -- illegal command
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

entity f00_sd_card_tb is
end entity;

architecture sim of f00_sd_card_tb is
    signal clk     : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal init_start, read_start, write_start : std_logic := '0';
    signal block_addr : std_logic_vector(31 downto 0) := (others => '0');
    signal busy, ready, sd_error, ccs : std_logic;
    signal err_code, r1 : std_logic_vector(7 downto 0);
    signal buf_addr  : std_logic_vector(8 downto 0) := (others => '0');
    signal buf_wdata : std_logic_vector(7 downto 0) := (others => '0');
    signal buf_we    : std_logic := '0';
    signal buf_rdata : std_logic_vector(7 downto 0);
    signal sclk, mosi, miso, cs_n : std_logic;
    -- model observation
    signal last_cmd : std_logic_vector(5 downto 0);
    signal last_arg : std_logic_vector(31 downto 0);
    signal cmd0_crc_ok, cmd8_crc_ok : std_logic;
    signal n_cmd0, n_cmd8, n_cmd55, n_acmd41 : natural := 0;
    signal n_cmd16, n_cmd17, n_cmd24 : natural := 0;
    signal cap_addr : std_logic_vector(8 downto 0) := (others => '0');
    signal cap_data : std_logic_vector(7 downto 0);

    -- second pair: SDSC card (CCS=0, byte addressing + CMD16)
    signal init2, read2, write2 : std_logic := '0';
    signal block2 : std_logic_vector(31 downto 0) := (others => '0');
    signal busy2, ready2, error2, ccs2 : std_logic;
    signal err2, r12 : std_logic_vector(7 downto 0);
    signal buf_addr2  : std_logic_vector(8 downto 0) := (others => '0');
    signal buf_rdata2 : std_logic_vector(7 downto 0);
    signal sclk2, mosi2, miso2, cs_n2 : std_logic;
    signal last_cmd2 : std_logic_vector(5 downto 0);
    signal last_arg2 : std_logic_vector(31 downto 0);
    signal crc_ok2a, crc_ok2b : std_logic;
    signal m_cmd0, m_cmd8, m_cmd55, m_acmd41 : natural := 0;
    signal m_cmd16, m_cmd17, m_cmd24 : natural := 0;
    signal cap_addr2 : std_logic_vector(8 downto 0) := (others => '0');
    signal cap_data2 : std_logic_vector(7 downto 0);

    function pattern(i : natural) return std_logic_vector is
    begin
        return std_logic_vector(to_unsigned(i mod 256, 8)) xor x"5A";
    end function;
    function pattern2(i : natural) return std_logic_vector is
    begin
        return std_logic_vector(to_unsigned((i * 7 + 3) mod 256, 8));
    end function;
begin
    clk <= not clk after 5 ns;

    dut : entity work.f00_sd_card
        generic map (INIT_CLK_DIV => 2, RUN_CLK_DIV => 1,
                     ACMD41_RETRIES => 100)
        port map (CLK => clk, RESET_N => reset_n,
                  INIT_START => init_start,
                  READ_START => read_start,
                  WRITE_START => write_start,
                  BLOCK_ADDR => block_addr,
                  BUSY => busy, READY => ready, ERROR => sd_error,
                  ERROR_CODE => err_code, CCS => ccs, R1_OUT => r1,
                  BUF_ADDR => buf_addr, BUF_WDATA => buf_wdata,
                  BUF_WE => buf_we, BUF_RDATA => buf_rdata,
                  SD_SCLK => sclk, SD_MOSI => mosi,
                  SD_MISO => miso, SD_CS_N => cs_n);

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

    dut2 : entity work.f00_sd_card
        generic map (INIT_CLK_DIV => 2, RUN_CLK_DIV => 1,
                     ACMD41_RETRIES => 100)
        port map (CLK => clk, RESET_N => reset_n,
                  INIT_START => init2, READ_START => read2,
                  WRITE_START => write2, BLOCK_ADDR => block2,
                  BUSY => busy2, READY => ready2, ERROR => error2,
                  ERROR_CODE => err2, CCS => ccs2, R1_OUT => r12,
                  BUF_ADDR => buf_addr2, BUF_WDATA => x"00",
                  BUF_WE => '0', BUF_RDATA => buf_rdata2,
                  SD_SCLK => sclk2, SD_MOSI => mosi2,
                  SD_MISO => miso2, SD_CS_N => cs_n2);

    card2 : entity work.f00_sd_card_model
        generic map (CCS_VALUE => '0', ACMD41_BUSY_N => 1)
        port map (SCLK => sclk2, MOSI => mosi2, MISO => miso2,
                  CS_N => cs_n2,
                  LAST_CMD => last_cmd2, LAST_ARG => last_arg2,
                  CMD0_CRC_OK => crc_ok2a, CMD8_CRC_OK => crc_ok2b,
                  N_CMD0 => m_cmd0, N_CMD8 => m_cmd8,
                  N_CMD55 => m_cmd55, N_ACMD41 => m_acmd41,
                  N_CMD16 => m_cmd16, N_CMD17 => m_cmd17,
                  N_CMD24 => m_cmd24,
                  CAP_ADDR => cap_addr2, CAP_DATA => cap_data2);

    stim : process
        variable fails : natural := 0;

        procedure check(cond : boolean; msg : string) is
        begin
            if not cond then
                report "FAIL: " & msg severity error;
                fails := fails + 1;
            end if;
        end procedure;

        procedure pulse(signal s : out std_logic) is
        begin
            wait until rising_edge(clk);
            s <= '1';
            wait until rising_edge(clk);
            s <= '0';
        end procedure;

        procedure wait_idle(msg : string) is
        begin
            wait until busy = '0' for 2 ms;
            check(busy = '0', msg & ": busy timeout");
            wait until rising_edge(clk);
        end procedure;
    begin
        reset_n <= '0';
        wait for 55 ns;
        reset_n <= '1';
        wait until rising_edge(clk);

        -- Read before init must be refused with error 11
        block_addr <= x"00000000";
        pulse(read_start);
        wait for 100 ns;
        check(busy = '0', "pre-init read: busy asserted");
        check(sd_error = '1' and err_code = x"0B",
              "pre-init read: error code not 11");
        check(ready = '0', "pre-init: ready asserted");

        -- Initialisation
        pulse(init_start);
        wait until busy = '1' for 1 us;
        check(busy = '1', "init: busy never rose");
        wait_idle("init");
        check(ready = '1', "init: ready not set");
        check(sd_error = '0', "init: error set, code=" &
              integer'image(to_integer(unsigned(err_code))));
        check(ccs = '1', "init: CCS not 1 for SDHC model");
        check(n_cmd0 >= 1 and cmd0_crc_ok = '1',
              "init: CMD0 missing or CRC wrong");
        check(n_cmd8 = 1 and cmd8_crc_ok = '1',
              "init: CMD8 missing or CRC wrong");
        check(n_cmd55 = 3 and n_acmd41 = 3,
              "init: ACMD41 loop count wrong (55=" &
              integer'image(n_cmd55) & " 41=" &
              integer'image(n_acmd41) & ")");
        check(n_cmd16 = 0, "init: CMD16 sent to SDHC card");

        -- Block read, LBA 0x123 (block addressing for SDHC)
        block_addr <= x"00000123";
        pulse(read_start);
        wait_idle("read");
        check(sd_error = '0', "read: error set, code=" &
              integer'image(to_integer(unsigned(err_code))));
        check(n_cmd17 = 1, "read: CMD17 not sent once");
        check(last_arg = x"00000123",
              "read: CMD17 arg not block address");
        for i in 0 to 511 loop
            buf_addr <= std_logic_vector(to_unsigned(i, 9));
            wait until rising_edge(clk);
            wait for 1 ns;
            if buf_rdata /= pattern(i) then
                check(false, "read: buffer byte " &
                      integer'image(i) & " mismatch");
                exit;
            end if;
        end loop;

        -- Block write, LBA 0x45, different pattern
        for i in 0 to 511 loop
            buf_addr  <= std_logic_vector(to_unsigned(i, 9));
            buf_wdata <= pattern2(i);
            buf_we    <= '1';
            wait until rising_edge(clk);
        end loop;
        buf_we <= '0';
        block_addr <= x"00000045";
        pulse(write_start);
        wait_idle("write");
        check(sd_error = '0', "write: error set, code=" &
              integer'image(to_integer(unsigned(err_code))));
        check(n_cmd24 = 1, "write: CMD24 not sent once");
        check(last_arg = x"00000045",
              "write: CMD24 arg not block address");
        for i in 0 to 511 loop
            cap_addr <= std_logic_vector(to_unsigned(i, 9));
            wait for 1 ns;
            if cap_data /= pattern2(i) then
                check(false, "write: captured byte " &
                      integer'image(i) & " mismatch");
                exit;
            end if;
        end loop;

        -- Re-read to prove the buffer is overwritten cleanly
        block_addr <= x"00000124";
        pulse(read_start);
        wait_idle("re-read");
        check(sd_error = '0', "re-read: error set");
        buf_addr <= std_logic_vector(to_unsigned(511, 9));
        wait until rising_edge(clk);
        wait for 1 ns;
        check(buf_rdata = pattern(511), "re-read: last byte wrong");
        buf_addr <= (others => '0');
        wait until rising_edge(clk);
        wait for 1 ns;
        check(buf_rdata = pattern(0), "re-read: first byte wrong");

        -- SDSC path: CCS=0 -> CMD16 in init, byte addressing
        pulse(init2);
        wait until busy2 = '0' for 2 ms;
        check(busy2 = '0' and ready2 = '1' and error2 = '0',
              "sdsc init: not ready / error");
        check(ccs2 = '0', "sdsc init: CCS not 0");
        check(m_cmd16 = 1, "sdsc init: CMD16 not sent once");
        block2 <= x"00000003";
        pulse(read2);
        wait until busy2 = '0' for 2 ms;
        check(error2 = '0', "sdsc read: error set");
        check(last_arg2 = x"00000600",
              "sdsc read: CMD17 arg not byte address 3*512");
        buf_addr2 <= std_logic_vector(to_unsigned(100, 9));
        wait until rising_edge(clk);
        wait for 1 ns;
        check(buf_rdata2 = pattern(100), "sdsc read: byte 100 wrong");
        block2 <= x"00000002";
        pulse(write2);
        wait until busy2 = '0' for 2 ms;
        check(error2 = '0', "sdsc write: error set");
        check(last_arg2 = x"00000400",
              "sdsc write: CMD24 arg not byte address 2*512");
        cap_addr2 <= std_logic_vector(to_unsigned(100, 9));
        wait for 1 ns;
        check(cap_data2 = pattern(100),
              "sdsc write: captured byte 100 wrong");

        if fails = 0 then
            report "f00_sd_card_tb: ALL TESTS PASSED" severity note;
        else
            report "f00_sd_card_tb: " & integer'image(fails) &
                   " FAILURES" severity failure;
        end if;
        std.env.stop;
        wait;
    end process;
end architecture;
