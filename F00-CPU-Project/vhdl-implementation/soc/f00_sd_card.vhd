-- f00 SD card controller, SPI mode, single-block read/write.
-- Portable synthesizable VHDL, no vendor primitives. Uses
-- f00_spi_master (mode 0) internally and owns the CS line.
--
-- Scope (honest): SDHC/SDXC and SDSC cards in SPI mode, 512-byte
-- blocks only, one block per operation (CMD17/CMD24, no multi-block
-- CMD18/CMD25, no erase, no card-detect/write-protect handling, no
-- CRC checking of read data -- CRC bytes are clocked out and
-- discarded, as is normal in SPI mode where CRC checking is off by
-- default; CMD0/CMD8 carry their mandatory correct CRCs, other
-- commands send 0xFF). CCS from the OCR (CMD58) selects addressing:
-- CCS=1 (SDHC/SDXC) argument is the block number; CCS=0 (SDSC)
-- argument is BLOCK_ADDR*512 and CMD16 sets the block length to
-- 512 during init. SDSC capacity is therefore limited to cards
-- whose byte address fits 32 bits (<4 GiB, always true for SDSC).
--
-- Interface: pulse INIT_START / READ_START / WRITE_START for one
-- clock while BUSY='0' (priority INIT > READ > WRITE if several are
-- pulsed together; pulses while BUSY are ignored). READ/WRITE before
-- a successful INIT set ERROR with code 11 and do not start.
-- BLOCK_ADDR is the 512-byte block number, latched at start.
-- BUSY is high for the whole operation; READY goes high after a
-- successful init and stays high across read/write errors (software
-- may re-INIT if it distrusts the card state). ERROR is sticky from
-- the failing operation until the next start pulse; ERROR_CODE:
--   0 none            1 CMD0 no/bad R1     2 CMD8 echo mismatch
--   3 ACMD41 timeout  4 CMD58 bad R1       5 CMD16 bad R1
--   6 CMD17 bad R1    7 data token timeout/error token
--   8 CMD24 bad R1    9 write data-response rejected
--  10 write busy timeout   11 not initialised   12 CMD55 bad R1
-- R1_OUT holds the last R1 response byte for debugging.
--
-- Block buffer: internal 512x8 RAM. When BUSY='0' the external port
-- (BUF_ADDR/BUF_WDATA/BUF_WE/BUF_RDATA, synchronous read: data valid
-- the clock after the address is presented) owns it: fill it before
-- WRITE_START, drain it after a read completes. While BUSY='1' the
-- controller owns the RAM and external accesses are ignored.
--
-- Clocking: INIT_CLK_DIV / RUN_CLK_DIV are SPI half-period dividers
-- in system clocks (see f00_spi_master), so SCLK = CLK/(2*div).
-- Defaults assume 27 MHz: init 27M/68 = 397 kHz (SD spec: <=400 kHz
-- until initialised), run 27M/4 = 6.75 MHz (conservative for flying
-- leads / a breakout board; div=1 gives 13.5 MHz if wiring is short).
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_sd_card is
    generic (
        INIT_CLK_DIV   : natural := 34;     -- SCLK half-period, init
        RUN_CLK_DIV    : natural := 2;      -- SCLK half-period, run
        ACMD41_RETRIES : natural := 4000;   -- ~1 s at init clock
        RESP_TIMEOUT   : natural := 64;     -- bytes waiting for R1
        DATA_TIMEOUT   : natural := 100000  -- bytes: token / write-busy
    );
    port (
        CLK         : in  std_logic;
        RESET_N     : in  std_logic;
        INIT_START  : in  std_logic;
        READ_START  : in  std_logic;
        WRITE_START : in  std_logic;
        BLOCK_ADDR  : in  std_logic_vector(31 downto 0);
        BUSY        : out std_logic;
        READY       : out std_logic;
        ERROR       : out std_logic;
        ERROR_CODE  : out std_logic_vector(7 downto 0);
        CCS         : out std_logic;  -- 1 = SDHC/SDXC block addressing
        R1_OUT      : out std_logic_vector(7 downto 0);
        -- 512-byte block buffer port (external side, idle only)
        BUF_ADDR    : in  std_logic_vector(8 downto 0);
        BUF_WDATA   : in  std_logic_vector(7 downto 0);
        BUF_WE      : in  std_logic;
        BUF_RDATA   : out std_logic_vector(7 downto 0);
        -- SPI pins
        SD_SCLK     : out std_logic;
        SD_MOSI     : out std_logic;
        SD_MISO     : in  std_logic;
        SD_CS_N     : out std_logic
    );
end entity f00_sd_card;

architecture rtl of f00_sd_card is
    type state_t is (
        S_IDLE,
        S_SEND0, S_SEND1,               -- byte engine
        S_INIT_CLK,                     -- 80 clocks, CS high
        S_FILLER,                       -- one 0xFF byte, CS unchanged
        S_CMD, S_RESP, S_RESP_CHK,      -- command + R1 wait
        S_EXTRA, S_EXTRA_CHK,           -- 4 extra response bytes
        S_SETUP_CMD0,  S_CMD0_CHK,
        S_SETUP_CMD8,  S_CMD8_CHK, S_CMD8_EXTRA_CHK,
        S_SETUP_CMD55, S_CMD55_CHK,
        S_SETUP_ACMD41, S_ACMD41_CHK,
        S_SETUP_CMD58, S_CMD58_CHK, S_CMD58_EXTRA_CHK,
        S_SETUP_CMD16, S_CMD16_CHK,
        S_SETUP_CMD17, S_CMD17_CHK,
        S_TOKEN, S_TOKEN_CHK, S_RD_DATA, S_RD_DATA_CHK, S_RD_CRC,
        S_SETUP_CMD24, S_CMD24_CHK,
        S_WR_GAP, S_WR_TOKEN, S_WR_FETCH, S_WR_LATCH, S_WR_CRC,
        S_WR_RESP, S_WR_RESP_CHK, S_WR_BUSY, S_WR_BUSY_CHK,
        S_FINISH, S_END
    );
    signal state       : state_t := S_IDLE;
    signal after_send  : state_t := S_IDLE;
    signal filler_after: state_t := S_IDLE;
    signal resp_after  : state_t := S_IDLE;
    signal extra_after : state_t := S_IDLE;

    signal busy_r      : std_logic := '0';
    signal ready_r     : std_logic := '0';
    signal error_r     : std_logic := '0';
    signal err_code_r  : std_logic_vector(7 downto 0) := (others => '0');
    signal ccs_r       : std_logic := '0';
    signal v2_r        : std_logic := '0';  -- CMD8 answered: SD v2+
    signal cs_n_r      : std_logic := '1';
    signal r1_r        : std_logic_vector(7 downto 0) := (others => '1');

    type op_t is (OP_INIT, OP_READ, OP_WRITE);
    signal op_r        : op_t := OP_INIT;
    signal lba_r       : std_logic_vector(31 downto 0) := (others => '0');

    -- byte engine / command registers
    signal tx_byte     : std_logic_vector(7 downto 0) := x"FF";
    signal rx_byte     : std_logic_vector(7 downto 0) := (others => '0');
    signal cmd_num     : std_logic_vector(5 downto 0) := (others => '0');
    signal cmd_arg     : std_logic_vector(31 downto 0) := (others => '0');
    signal cmd_crc     : std_logic_vector(7 downto 0) := x"FF";
    signal cmd_idx     : natural range 0 to 6 := 0;
    signal resp_err    : std_logic_vector(7 downto 0) := x"01";
    signal extra_reg   : std_logic_vector(31 downto 0) := (others => '0');
    signal extra_idx   : natural range 0 to 4 := 0;

    signal init_cnt    : natural range 0 to 15 := 0;
    -- ranged, not plain natural: an unbounded natural is a
    -- 32-bit counter/comparator in synthesis (logic fit,
    -- 24 Dec 2026); these bounds are the actual maxima
    signal retry_cnt   : natural range 0 to ACMD41_RETRIES := 0;
    signal timeout_cnt : natural range 0 to DATA_TIMEOUT := 0;
    signal byte_idx    : natural range 0 to 512 := 0;
    signal crc_cnt     : natural range 0 to 2 := 0;

    -- SPI master hookup
    signal spi_start   : std_logic := '0';
    signal spi_done    : std_logic;
    signal spi_rx      : std_logic_vector(7 downto 0);
    signal spi_div     : std_logic_vector(15 downto 0) :=
        std_logic_vector(to_unsigned(INIT_CLK_DIV, 16));

    -- block buffer RAM: distributed RAM (SSRAM/LUT), never
    -- a BSRAM block -- on the Tang Nano 9K BSRAM is fully
    -- committed to main RAM + framebuffer (see tang/README).
    type buf_t is array (0 to 511) of std_logic_vector(7 downto 0);
    attribute syn_ramstyle : string;
    signal buf_mem     : buf_t := (others => (others => '0'));
    attribute syn_ramstyle of buf_mem : signal is
        "distributed_ram";
    signal buf_rdata_c : std_logic_vector(7 downto 0) := (others => '0');
    signal buf_addr_mux  : std_logic_vector(8 downto 0);
    signal buf_wdata_mux : std_logic_vector(7 downto 0);
    signal buf_we_mux    : std_logic;

    function cmd_byte(idx : natural;
                      num : std_logic_vector(5 downto 0);
                      arg : std_logic_vector(31 downto 0);
                      crc : std_logic_vector(7 downto 0))
        return std_logic_vector is
    begin
        case idx is
            when 0      => return "01" & num;
            when 1      => return arg(31 downto 24);
            when 2      => return arg(23 downto 16);
            when 3      => return arg(15 downto 8);
            when 4      => return arg(7 downto 0);
            when others => return crc;
        end case;
    end function;

    -- card argument for a block: block number (SDHC) or byte addr
    function card_arg(lba : std_logic_vector(31 downto 0);
                      ccs_v : std_logic) return std_logic_vector is
    begin
        if ccs_v = '1' then
            return lba;
        else
            return lba(22 downto 0) & "000000000";
        end if;
    end function;
begin
    BUSY       <= busy_r;
    READY      <= ready_r;
    ERROR      <= error_r;
    ERROR_CODE <= err_code_r;
    CCS        <= ccs_r;
    R1_OUT     <= r1_r;
    SD_CS_N    <= cs_n_r;
    BUF_RDATA  <= buf_rdata_c;

    spi : entity work.f00_spi_master
        generic map (CLK_DIV => 1)
        port map (
            CLK => CLK, RESET_N => RESET_N,
            CLK_DIV_IN => spi_div,
            START => spi_start, TX_DATA => tx_byte,
            RX_DATA => spi_rx, BUSY => open, DONE => spi_done,
            SCLK => SD_SCLK, MOSI => SD_MOSI, MISO => SD_MISO);

    -- Buffer RAM: controller owns it while busy, external port when
    -- idle. Synchronous read; a write to the address being read
    -- returns the old byte.
    buf_addr_mux  <= std_logic_vector(to_unsigned(byte_idx mod 512, 9))
                     when busy_r = '1' else BUF_ADDR;
    buf_wdata_mux <= rx_byte when busy_r = '1' else BUF_WDATA;
    buf_we_mux    <= '1' when (busy_r = '1' and state = S_RD_DATA_CHK)
                          or (busy_r = '0' and BUF_WE = '1')
                     else '0';
    process(CLK)
    begin
        if rising_edge(CLK) then
            if buf_we_mux = '1' then
                buf_mem(to_integer(unsigned(buf_addr_mux))) <=
                    buf_wdata_mux;
            end if;
            buf_rdata_c <= buf_mem(to_integer(unsigned(buf_addr_mux)));
        end if;
    end process;

    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            state      <= S_IDLE;
            busy_r     <= '0';
            ready_r    <= '0';
            error_r    <= '0';
            err_code_r <= (others => '0');
            ccs_r      <= '0';
            v2_r       <= '0';
            cs_n_r     <= '1';
            r1_r       <= (others => '1');
            spi_start  <= '0';
            spi_div    <= std_logic_vector(
                              to_unsigned(INIT_CLK_DIV, 16));
        elsif rising_edge(CLK) then
            spi_start <= '0';  -- default: one-clock pulse

            case state is
                --------------------------------------------------
                when S_IDLE =>
                    cs_n_r <= '1';
                    if INIT_START = '1' then
                        busy_r     <= '1';
                        ready_r    <= '0';
                        error_r    <= '0';
                        err_code_r <= (others => '0');
                        op_r       <= OP_INIT;
                        spi_div    <= std_logic_vector(
                                          to_unsigned(INIT_CLK_DIV, 16));
                        init_cnt   <= 0;
                        retry_cnt  <= 0;
                        state      <= S_INIT_CLK;
                    elsif READ_START = '1' or WRITE_START = '1' then
                        if ready_r = '0' then
                            error_r    <= '1';
                            err_code_r <= x"0B";  -- 11 not initialised
                        else
                            busy_r     <= '1';
                            error_r    <= '0';
                            err_code_r <= (others => '0');
                            lba_r      <= BLOCK_ADDR;
                            spi_div    <= std_logic_vector(
                                              to_unsigned(RUN_CLK_DIV, 16));
                            cs_n_r <= '0';
                            if READ_START = '1' then
                                filler_after <= S_SETUP_CMD17;
                                op_r         <= OP_READ;
                            else
                                filler_after <= S_SETUP_CMD24;
                                op_r         <= OP_WRITE;
                            end if;
                            state <= S_FILLER;
                        end if;
                    end if;

                --------------------------------------------------
                -- byte engine: S_SEND0 pulses START, S_SEND1 waits
                when S_SEND0 =>
                    spi_start <= '1';
                    state     <= S_SEND1;
                when S_SEND1 =>
                    if spi_done = '1' then
                        rx_byte <= spi_rx;
                        state   <= after_send;
                    end if;

                when S_FILLER =>
                    tx_byte    <= x"FF";
                    after_send <= filler_after;
                    state      <= S_SEND0;

                --------------------------------------------------
                -- init: 80 clocks with CS high (spec: >=74)
                when S_INIT_CLK =>
                    cs_n_r <= '1';
                    if init_cnt < 10 then
                        init_cnt   <= init_cnt + 1;
                        tx_byte    <= x"FF";
                        after_send <= S_INIT_CLK;
                        state      <= S_SEND0;
                    else
                        cs_n_r       <= '0';
                        retry_cnt    <= 0;
                        filler_after <= S_SETUP_CMD0;
                        state        <= S_FILLER;
                    end if;

                --------------------------------------------------
                -- generic command send + R1 wait
                when S_CMD =>
                    if cmd_idx < 6 then
                        tx_byte    <= cmd_byte(cmd_idx, cmd_num,
                                               cmd_arg, cmd_crc);
                        cmd_idx    <= cmd_idx + 1;
                        after_send <= S_CMD;
                        state      <= S_SEND0;
                    else
                        timeout_cnt <= 0;
                        state       <= S_RESP;
                    end if;
                when S_RESP =>
                    tx_byte    <= x"FF";
                    after_send <= S_RESP_CHK;
                    state      <= S_SEND0;
                when S_RESP_CHK =>
                    if rx_byte(7) = '0' then
                        r1_r  <= rx_byte;
                        state <= resp_after;
                    elsif timeout_cnt >= RESP_TIMEOUT then
                        error_r    <= '1';
                        err_code_r <= resp_err;
                        if op_r = OP_INIT then
                            ready_r <= '0';
                        end if;
                        state <= S_FINISH;
                    else
                        timeout_cnt <= timeout_cnt + 1;
                        state       <= S_RESP;
                    end if;

                -- 4 extra response bytes (R7 / OCR)
                when S_EXTRA =>
                    if extra_idx < 4 then
                        tx_byte    <= x"FF";
                        after_send <= S_EXTRA_CHK;
                        state      <= S_SEND0;
                    else
                        state <= extra_after;
                    end if;
                when S_EXTRA_CHK =>
                    extra_reg <= extra_reg(23 downto 0) & rx_byte;
                    extra_idx <= extra_idx + 1;
                    state     <= S_EXTRA;

                --------------------------------------------------
                -- CMD0: go idle, R1 must be 0x01
                when S_SETUP_CMD0 =>
                    cmd_num <= "000000"; cmd_arg <= (others => '0');
                    cmd_crc <= x"95"; cmd_idx <= 0;
                    resp_after <= S_CMD0_CHK; resp_err <= x"01";
                    state <= S_CMD;
                when S_CMD0_CHK =>
                    if r1_r = x"01" then
                        filler_after <= S_SETUP_CMD8;
                        state <= S_FILLER;
                    elsif retry_cnt < 10 then
                        retry_cnt    <= retry_cnt + 1;
                        filler_after <= S_SETUP_CMD0;
                        state <= S_FILLER;
                    else
                        error_r <= '1'; err_code_r <= x"01";
                        ready_r <= '0';
                        state <= S_FINISH;
                    end if;

                -- CMD8: voltage / pattern check (v2 cards)
                when S_SETUP_CMD8 =>
                    cmd_num <= "001000"; cmd_arg <= x"000001AA";
                    cmd_crc <= x"87"; cmd_idx <= 0;
                    resp_after <= S_CMD8_CHK; resp_err <= x"02";
                    state <= S_CMD;
                when S_CMD8_CHK =>
                    if r1_r = x"01" then
                        v2_r        <= '1';
                        extra_idx   <= 0;
                        extra_after <= S_CMD8_EXTRA_CHK;
                        state       <= S_EXTRA;
                    elsif r1_r = x"05" then
                        -- idle + illegal command: v1 / SDSC card
                        v2_r        <= '0';
                        ccs_r       <= '0';
                        retry_cnt   <= 0;
                        filler_after <= S_SETUP_CMD55;
                        state <= S_FILLER;
                    else
                        error_r <= '1'; err_code_r <= x"02";
                        ready_r <= '0';
                        state <= S_FINISH;
                    end if;
                when S_CMD8_EXTRA_CHK =>
                    if extra_reg(7 downto 0) = x"AA" and
                       extra_reg(11 downto 8) = x"1" then
                        retry_cnt    <= 0;
                        filler_after <= S_SETUP_CMD55;
                        state <= S_FILLER;
                    else
                        error_r <= '1'; err_code_r <= x"02";
                        ready_r <= '0';
                        state <= S_FINISH;
                    end if;

                -- CMD55 + ACMD41 loop until R1 = 0x00 (ready).
                -- CS stays low across the pair (some cards drop the
                -- application-command flag if CS toggles).
                when S_SETUP_CMD55 =>
                    cmd_num <= "110111"; cmd_arg <= (others => '0');
                    cmd_crc <= x"FF"; cmd_idx <= 0;
                    resp_after <= S_CMD55_CHK; resp_err <= x"0C";
                    state <= S_CMD;
                when S_CMD55_CHK =>
                    if r1_r = x"01" or r1_r = x"00" then
                        filler_after <= S_SETUP_ACMD41;
                        state <= S_FILLER;
                    else
                        error_r <= '1'; err_code_r <= x"0C";
                        ready_r <= '0';
                        state <= S_FINISH;
                    end if;
                when S_SETUP_ACMD41 =>
                    cmd_num <= "101001";
                    if v2_r = '1' then
                        cmd_arg <= x"40000000";  -- HCS: host supports SDHC
                    else
                        cmd_arg <= (others => '0');
                    end if;
                    cmd_crc <= x"FF"; cmd_idx <= 0;
                    resp_after <= S_ACMD41_CHK; resp_err <= x"03";
                    state <= S_CMD;
                when S_ACMD41_CHK =>
                    if r1_r = x"00" then
                        filler_after <= S_SETUP_CMD58;
                        state <= S_FILLER;
                    elsif r1_r = x"01" and
                          retry_cnt < ACMD41_RETRIES then
                        retry_cnt    <= retry_cnt + 1;
                        filler_after <= S_SETUP_CMD55;
                        state <= S_FILLER;
                    else
                        error_r <= '1'; err_code_r <= x"03";
                        ready_r <= '0';
                        state <= S_FINISH;
                    end if;

                -- CMD58: read OCR, CCS = OCR bit 30
                when S_SETUP_CMD58 =>
                    cmd_num <= "111010"; cmd_arg <= (others => '0');
                    cmd_crc <= x"FF"; cmd_idx <= 0;
                    resp_after <= S_CMD58_CHK; resp_err <= x"04";
                    state <= S_CMD;
                when S_CMD58_CHK =>
                    if r1_r = x"00" or r1_r = x"01" then
                        extra_idx   <= 0;
                        extra_after <= S_CMD58_EXTRA_CHK;
                        state       <= S_EXTRA;
                    else
                        error_r <= '1'; err_code_r <= x"04";
                        ready_r <= '0';
                        state <= S_FINISH;
                    end if;
                when S_CMD58_EXTRA_CHK =>
                    ccs_r <= extra_reg(30);
                    if extra_reg(30) = '0' then
                        filler_after <= S_SETUP_CMD16;
                        state <= S_FILLER;
                    else
                        ready_r <= '1';
                        state   <= S_FINISH;
                    end if;

                -- CMD16: SDSC only, force 512-byte blocks
                when S_SETUP_CMD16 =>
                    cmd_num <= "010000"; cmd_arg <= x"00000200";
                    cmd_crc <= x"FF"; cmd_idx <= 0;
                    resp_after <= S_CMD16_CHK; resp_err <= x"05";
                    state <= S_CMD;
                when S_CMD16_CHK =>
                    if r1_r = x"00" then
                        ready_r <= '1';
                    else
                        error_r <= '1'; err_code_r <= x"05";
                        ready_r <= '0';
                    end if;
                    state <= S_FINISH;

                --------------------------------------------------
                -- CMD17: single block read
                when S_SETUP_CMD17 =>
                    cmd_num <= "010001";
                    cmd_arg <= card_arg(lba_r, ccs_r);
                    cmd_crc <= x"FF"; cmd_idx <= 0;
                    resp_after <= S_CMD17_CHK; resp_err <= x"06";
                    state <= S_CMD;
                when S_CMD17_CHK =>
                    if r1_r = x"00" then
                        timeout_cnt <= 0;
                        state <= S_TOKEN;
                    else
                        error_r <= '1'; err_code_r <= x"06";
                        state <= S_FINISH;
                    end if;
                when S_TOKEN =>
                    tx_byte    <= x"FF";
                    after_send <= S_TOKEN_CHK;
                    state      <= S_SEND0;
                when S_TOKEN_CHK =>
                    if rx_byte = x"FE" then
                        byte_idx <= 0;
                        state    <= S_RD_DATA;
                    elsif rx_byte = x"FF" and
                          timeout_cnt < DATA_TIMEOUT then
                        timeout_cnt <= timeout_cnt + 1;
                        state <= S_TOKEN;
                    else
                        -- timeout, or data-error token (0000xxxx)
                        error_r <= '1'; err_code_r <= x"07";
                        state <= S_FINISH;
                    end if;
                when S_RD_DATA =>
                    if byte_idx < 512 then
                        tx_byte    <= x"FF";
                        after_send <= S_RD_DATA_CHK;
                        state      <= S_SEND0;
                    else
                        crc_cnt <= 0;
                        state   <= S_RD_CRC;
                    end if;
                when S_RD_DATA_CHK =>
                    -- buffer write happens combinationally this
                    -- cycle (buf_we_mux), addressed by byte_idx
                    byte_idx <= byte_idx + 1;
                    state    <= S_RD_DATA;
                when S_RD_CRC =>
                    if crc_cnt < 2 then
                        crc_cnt    <= crc_cnt + 1;
                        tx_byte    <= x"FF";
                        after_send <= S_RD_CRC;
                        state      <= S_SEND0;
                    else
                        state <= S_FINISH;
                    end if;

                --------------------------------------------------
                -- CMD24: single block write
                when S_SETUP_CMD24 =>
                    cmd_num <= "011000";
                    cmd_arg <= card_arg(lba_r, ccs_r);
                    cmd_crc <= x"FF"; cmd_idx <= 0;
                    resp_after <= S_CMD24_CHK; resp_err <= x"08";
                    state <= S_CMD;
                when S_CMD24_CHK =>
                    if r1_r = x"00" then
                        state <= S_WR_GAP;
                    else
                        error_r <= '1'; err_code_r <= x"08";
                        state <= S_FINISH;
                    end if;
                when S_WR_GAP =>
                    tx_byte    <= x"FF";  -- >=1 byte gap before token
                    after_send <= S_WR_TOKEN;
                    state      <= S_SEND0;
                when S_WR_TOKEN =>
                    tx_byte    <= x"FE";
                    after_send <= S_WR_FETCH;
                    byte_idx   <= 0;
                    state      <= S_SEND0;
                when S_WR_FETCH =>
                    -- buffer address = byte_idx this cycle; the
                    -- synchronous read lands at the next edge
                    if byte_idx < 512 then
                        state <= S_WR_LATCH;
                    else
                        crc_cnt <= 0;
                        state   <= S_WR_CRC;
                    end if;
                when S_WR_LATCH =>
                    tx_byte    <= buf_rdata_c;
                    byte_idx   <= byte_idx + 1;
                    after_send <= S_WR_FETCH;
                    state      <= S_SEND0;
                when S_WR_CRC =>
                    if crc_cnt < 2 then
                        crc_cnt    <= crc_cnt + 1;
                        tx_byte    <= x"FF";  -- dummy CRC
                        after_send <= S_WR_CRC;
                        state      <= S_SEND0;
                    else
                        timeout_cnt <= 0;
                        state <= S_WR_RESP;
                    end if;
                when S_WR_RESP =>
                    tx_byte    <= x"FF";
                    after_send <= S_WR_RESP_CHK;
                    state      <= S_SEND0;
                when S_WR_RESP_CHK =>
                    if (rx_byte and x"1F") = x"05" then
                        timeout_cnt <= 0;
                        state <= S_WR_BUSY;
                    elsif rx_byte = x"FF" and timeout_cnt < 64 then
                        timeout_cnt <= timeout_cnt + 1;
                        state <= S_WR_RESP;
                    else
                        error_r <= '1'; err_code_r <= x"09";
                        state <= S_FINISH;
                    end if;
                when S_WR_BUSY =>
                    tx_byte    <= x"FF";
                    after_send <= S_WR_BUSY_CHK;
                    state      <= S_SEND0;
                when S_WR_BUSY_CHK =>
                    if rx_byte /= x"00" then
                        state <= S_FINISH;
                    elsif timeout_cnt >= DATA_TIMEOUT then
                        error_r <= '1'; err_code_r <= x"0A";
                        state <= S_FINISH;
                    else
                        timeout_cnt <= timeout_cnt + 1;
                        state <= S_WR_BUSY;
                    end if;

                --------------------------------------------------
                -- common finish: CS high, 8 clocks, back to idle
                when S_FINISH =>
                    cs_n_r     <= '1';
                    tx_byte    <= x"FF";
                    after_send <= S_END;
                    state      <= S_SEND0;
                when S_END =>
                    busy_r <= '0';
                    state  <= S_IDLE;
            end case;
        end if;
    end process;
end architecture rtl;
