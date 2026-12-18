-- f00 SoC: f00_cpu_top + unified RAM + serial UART + SD card (SPI),
-- aimed at a Tang Nano 9K (Gowin GW1NR-9, 27 MHz board clock assumed)
-- but portable VHDL throughout: no vendor primitives, no pin
-- assignments in here. A board wrapper instantiates f00_soc and
-- maps these ports to pins (see soc/README.md for the signal list
-- and the assumptions to check against the board schematic).
--
-- RAM: one synchronous dual-port array (f00_soc_ram below) serves
-- both CPU ports, so code and data share one address space and a
-- monitor can LOAD a program and RUN it. Port A is the instruction
-- fetch read port; port B is the data read/write port. Both reads
-- are synchronous (address in cycle N, data in cycle N+1), matching
-- the core's fetch/load sequencing. A data write and an instruction
-- fetch of the same address in the same cycle return the old word
-- on the fetch port. Addresses wrap modulo RAM_WORDS (power of two):
-- with the default 16384 words (32 KiB) the Tang Nano 9K's ~468 Kbit
-- of block RAM is comfortably sufficient (256 Kbit used); the full
-- 64K-word space (1 Mbit) does not fit in BRAM and would need the
-- board's 8 MB PSRAM -- see README "PSRAM stretch".
--
-- UART: the CPU's virtual UART at data physical 0x7FFF is wired to
-- a real 8N1 UART. Stores to 0x7FFF push the low byte into a
-- 64-byte TX FIFO (the CPU store is fire-and-forget and far faster
-- than the baud rate; a full FIFO drops the byte and sticks the
-- overflow flag in the status register rather than stalling the
-- CPU, which has no wait-state input). Loads from 0x7FFF return the
-- held RX byte and acknowledge it, clearing RX_VALID/overrun.
-- Poll UART status at 0x7FF6 (or the SD status register) before
-- printing long strings if drops matter.
--
-- SD card: memory-mapped at data physical 0x7FF0..0x7FF7 (decode is
-- on the physical address after the MMU; in supervisor mode that is
-- the virtual address, in user mode map physical page 0x7F).
-- RAM writes to the MMIO range are suppressed. Register map
-- (16-bit words; byte-wide fields in the low byte):
--   0x7FF0  STATUS (R) / CONTROL (W)
--           R: [0] SD ready  [1] SD busy  [2] SD error
--              [3] CCS (1=SDHC/SDXC)  [4] UART TX FIFO overflow
--              (sticky)  [5] UART RX valid  [6] UART RX overrun
--              [15:8] SD error code (see f00_sd_card.vhd)
--           W: [0] start INIT  [1] start block READ
--              [2] start block WRITE  [3] clear TX overflow flag
--              [4] reset data pointer to 0
--              (write one action bit at a time; if several are set,
--              priority is INIT > READ > WRITE)
--   0x7FF1  BLOCK_ADDR_LO (R/W)  block number bits 15:0
--   0x7FF2  BLOCK_ADDR_HI (R/W)  block number bits 31:16
--   0x7FF3  DATA_PTR (R/W)       buffer index 0..511
--   0x7FF4  DATA_BYTE (R/W)      buffer[DATA_PTR]; the pointer
--                                auto-increments (mod 512) after
--                                every load or store of this
--                                address, so a block is drained /
--                                filled by 512 accesses here
--   0x7FF5  ERROR_CODE (R)       [7:0] SD error code,
--                                [15:8] last SD R1 response
--   0x7FF6  UART_STATUS (R)      [0] RX valid  [1] RX overrun
--                                [2] TX FIFO empty  [3] TX FIFO full
--                                [15:8] TX FIFO bytes queued
--   0x7FF7  ID (R)               constant 0xF001 (presence check)
--   0x7FF8  BANK (R/W)           PSRAM expansion bank register,
--                                RESERVED: stored and read back, but
--                                no PSRAM controller/window exists
--                                yet (stretch: 8 MB PSRAM window at
--                                0x8000..0xBFFF as RAM disk /
--                                framebuffer; see README). Software
--                                may write it harmlessly today.
--   0x7FF9..0x7FFE               reserved (RAM-backed for now:
--                                accesses go to wrapped RAM; do not
--                                rely on that)
-- Typical sequence: CONTROL=1 (INIT), poll STATUS until ready=1 and
-- busy=0; BLOCK_ADDR_LO/HI = LBA; CONTROL=2 (READ), poll busy=0 and
-- error=0; DATA_PTR=0; load DATA_BYTE 512 times. Writing is the
-- mirror image. NOTE: trap/interrupt return-PC pushes use physical
-- SR1 directly -- do not point SR1 into 0x7FF0..0x7FFF.
--
-- Boot load port: while RESET_N='0' (CPU held), a host/testbench can
-- write RAM through LOAD_ADDR/LOAD_DATA/LOAD_WE, one word per clock.
-- It shares RAM port B with the data port and has priority; do not
-- use it while the CPU runs. Tie LOAD_WE='0' if unused. This is the
-- hook a future UART bootloader would drive.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

-- Unified synchronous dual-port RAM: port A read-only (fetch),
-- port B read/write (data + boot load). Inference-friendly shape
-- for Gowin BSRAM / Xilinx BRAM true-dual-port.
entity f00_soc_ram is
    generic (WORDS : natural := 8192);  -- power of two
    port (
        CLK     : in  std_logic;
        A_ADDR  : in  std_logic_vector(15 downto 0);
        A_RDATA : out std_logic_vector(15 downto 0);
        B_ADDR  : in  std_logic_vector(15 downto 0);
        B_WDATA : in  std_logic_vector(15 downto 0);
        B_WE    : in  std_logic;
        B_RDATA : out std_logic_vector(15 downto 0)
    );
end entity f00_soc_ram;

architecture rtl of f00_soc_ram is
    function clog2(n : natural) return natural is
        variable r : natural := 0;
        variable v : natural := 1;
    begin
        while v < n loop
            v := v * 2;
            r := r + 1;
        end loop;
        return r;
    end function;
    constant AW : natural := clog2(WORDS);
    type mem_t is array (0 to WORDS - 1) of std_logic_vector(15 downto 0);
    signal mem : mem_t := (others => (others => '0'));
begin
    -- synthesis translate_off
    assert WORDS = 2 ** AW
        report "f00_soc_ram: WORDS must be a power of two"
        severity failure;
    -- synthesis translate_on
    process(CLK)
    begin
        if rising_edge(CLK) then
            if B_WE = '1' then
                mem(to_integer(unsigned(B_ADDR(AW - 1 downto 0)))) <=
                    B_WDATA;
            end if;
            A_RDATA <= mem(to_integer(unsigned(A_ADDR(AW - 1 downto 0))));
            B_RDATA <= mem(to_integer(unsigned(B_ADDR(AW - 1 downto 0))));
        end if;
    end process;
end architecture rtl;

library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_soc is
    generic (
        RAM_WORDS   : natural := 16384;      -- 32 KiB unified RAM
        CLK_HZ      : natural := 27_000_000; -- board clock
        BAUD        : natural := 115_200;
        SD_INIT_DIV : natural := 34;  -- SPI half-period div, init
        SD_RUN_DIV  : natural := 2    -- SPI half-period div, run
    );
    port (
        CLK         : in  std_logic;
        RESET_N     : in  std_logic;
        INTERRUPT   : in  std_logic;
        INT_ACK     : out std_logic;
        -- serial UART pins
        UART_RXD    : in  std_logic;
        UART_TXD    : out std_logic;
        -- SD card SPI pins
        SD_SCLK     : out std_logic;
        SD_MOSI     : out std_logic;
        SD_MISO     : in  std_logic;
        SD_CS_N     : out std_logic;
        -- status LEDs: [0] SD ready [1] SD busy [2] SD error
        -- [3] UART RX valid [4] TX FIFO non-empty [5] heartbeat
        LED         : out std_logic_vector(5 downto 0);
        -- boot/test load port (use only while RESET_N='0')
        LOAD_ADDR   : in  std_logic_vector(15 downto 0);
        LOAD_DATA   : in  std_logic_vector(15 downto 0);
        LOAD_WE     : in  std_logic;
        -- debug / verification passthrough
        DEBUG_PC       : out std_logic_vector(15 downto 0);
        DEBUG_STATE    : out std_logic_vector(7 downto 0);
        DEBUG_REG_ADDR : in  std_logic_vector(4 downto 0);
        DEBUG_REG_DATA : out std_logic_vector(15 downto 0)
    );
end entity f00_soc;

architecture rtl of f00_soc is
    constant BAUD_DIV : natural := CLK_HZ / BAUD;

    -- CPU <-> SoC
    signal imem_addr, imem_data   : std_logic_vector(15 downto 0);
    signal dmem_addr, dmem_rdata  : std_logic_vector(15 downto 0);
    signal dmem_wdata             : std_logic_vector(15 downto 0);
    signal dmem_we, dmem_en       : std_logic;
    signal cpu_tx_data            : std_logic_vector(7 downto 0);
    signal cpu_tx_valid           : std_logic;

    -- RAM port B mux (data port vs boot load)
    signal ram_b_addr, ram_b_wdata, ram_b_rdata :
        std_logic_vector(15 downto 0);
    signal ram_b_we : std_logic;

    -- MMIO decode
    signal mmio_sel : std_logic;
    signal mmio_reg : std_logic_vector(3 downto 0);
    signal bank_reg : std_logic_vector(15 downto 0) := (others => '0');
    signal mmio_rdata : std_logic_vector(15 downto 0);
    signal mmio_we : std_logic;  -- CPU store to MMIO this cycle

    -- SD controller
    signal sd_init_start, sd_read_start, sd_write_start : std_logic;
    signal sd_busy, sd_ready, sd_error, sd_ccs : std_logic;
    signal sd_err_code, sd_r1 : std_logic_vector(7 downto 0);
    signal block_lo, block_hi : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal data_ptr : unsigned(8 downto 0) := (others => '0');
    signal sd_buf_rdata : std_logic_vector(7 downto 0);
    signal sd_buf_we : std_logic;

    -- UART + TX FIFO
    signal uart_tx_data  : std_logic_vector(7 downto 0);
    signal uart_tx_valid : std_logic;
    signal uart_tx_ready : std_logic;
    signal uart_rx_data  : std_logic_vector(7 downto 0);
    signal uart_rx_valid : std_logic;
    signal uart_rx_ack   : std_logic;
    signal uart_overrun  : std_logic;
    signal uart_framing  : std_logic;

    constant FIFO_DEPTH : natural := 64;
    type fifo_t is array (0 to FIFO_DEPTH - 1)
        of std_logic_vector(7 downto 0);
    signal fifo_mem : fifo_t := (others => (others => '0'));
    signal fifo_head, fifo_tail : natural range 0 to FIFO_DEPTH - 1 := 0;
    signal fifo_count : natural range 0 to FIFO_DEPTH := 0;
    signal fifo_overflow : std_logic := '0';
    signal fifo_push, fifo_pop : std_logic;

    signal heartbeat : unsigned(24 downto 0) := (others => '0');
begin
    ----------------------------------------------------------------
    cpu : entity work.f00_cpu_top
        port map (
            CLK => CLK, RESET_N => RESET_N,
            INTERRUPT => INTERRUPT, INT_ACK => INT_ACK,
            IMEM_ADDR => imem_addr, IMEM_DATA => imem_data,
            IMEM_EN => open,
            DMEM_ADDR => dmem_addr, DMEM_DATA_IN => dmem_rdata,
            DMEM_DATA_OUT => dmem_wdata,
            DMEM_WE => dmem_we, DMEM_EN => dmem_en,
            UART_TX_DATA => cpu_tx_data,
            UART_TX_VALID => cpu_tx_valid,
            UART_RX_DATA => uart_rx_data,
            DEBUG_PC => DEBUG_PC, DEBUG_STATE => DEBUG_STATE,
            DEBUG_USR => open, DEBUG_SR0 => open,
            DEBUG_REG_ADDR => DEBUG_REG_ADDR,
            DEBUG_REG_DATA => DEBUG_REG_DATA);

    ram : entity work.f00_soc_ram
        generic map (WORDS => RAM_WORDS)
        port map (
            CLK => CLK,
            A_ADDR => imem_addr, A_RDATA => imem_data,
            B_ADDR => ram_b_addr, B_WDATA => ram_b_wdata,
            B_WE => ram_b_we, B_RDATA => ram_b_rdata);

    -- MMIO range 0x7FF0..0x7FF8 (SD/UART regs + reserved PSRAM
    -- bank register): RAM write suppressed, read muxed.
    -- (0x7FFF UART is already decoded inside f00_cpu_top.)
    mmio_sel <= '1' when dmem_addr(15 downto 4) = x"7FF" and
                         (dmem_addr(3) = '0' or
                          dmem_addr(3 downto 0) = "1000")
                else '0';
    mmio_reg <= dmem_addr(3 downto 0);
    mmio_we  <= dmem_we and mmio_sel;

    ram_b_addr  <= LOAD_ADDR when LOAD_WE = '1' else dmem_addr;
    ram_b_wdata <= LOAD_DATA when LOAD_WE = '1' else dmem_wdata;
    ram_b_we    <= LOAD_WE or (dmem_we and not mmio_sel);
    dmem_rdata  <= mmio_rdata when mmio_sel = '1' else ram_b_rdata;

    ----------------------------------------------------------------
    sd : entity work.f00_sd_card
        generic map (INIT_CLK_DIV => SD_INIT_DIV,
                     RUN_CLK_DIV  => SD_RUN_DIV)
        port map (
            CLK => CLK, RESET_N => RESET_N,
            INIT_START => sd_init_start,
            READ_START => sd_read_start,
            WRITE_START => sd_write_start,
            BLOCK_ADDR => block_hi & block_lo,
            BUSY => sd_busy, READY => sd_ready,
            ERROR => sd_error, ERROR_CODE => sd_err_code,
            CCS => sd_ccs, R1_OUT => sd_r1,
            BUF_ADDR => std_logic_vector(data_ptr),
            BUF_WDATA => dmem_wdata(7 downto 0),
            BUF_WE => sd_buf_we,
            BUF_RDATA => sd_buf_rdata,
            SD_SCLK => SD_SCLK, SD_MOSI => SD_MOSI,
            SD_MISO => SD_MISO, SD_CS_N => SD_CS_N);

    -- CONTROL write action pulses (one clock, during STORE3)
    sd_init_start  <= mmio_we when mmio_reg = "0000" and
                      dmem_wdata(0) = '1' else '0';
    sd_read_start  <= mmio_we when mmio_reg = "0000" and
                      dmem_wdata(0) = '0' and dmem_wdata(1) = '1'
                      else '0';
    sd_write_start <= mmio_we when mmio_reg = "0000" and
                      dmem_wdata(0) = '0' and dmem_wdata(1) = '0' and
                      dmem_wdata(2) = '1' else '0';
    sd_buf_we <= mmio_we when mmio_reg = "0100" else '0';

    -- MMIO read mux (combinational; address is stable from LOAD1
    -- to LOAD3, and the buffer RAM read is registered off the
    -- continuously-presented data_ptr, so DATA_BYTE is settled
    -- long before the CPU samples it at the end of LOAD3)
    process(mmio_reg, sd_ready, sd_busy, sd_error, sd_ccs,
            fifo_overflow, uart_rx_valid, uart_overrun, sd_err_code,
            block_lo, block_hi, data_ptr, sd_buf_rdata, sd_r1,
            fifo_count, bank_reg)
        variable status : std_logic_vector(15 downto 0);
    begin
        status := sd_err_code & '0' & uart_overrun & uart_rx_valid &
                  fifo_overflow & sd_ccs & sd_error & sd_busy & sd_ready;
        case mmio_reg is
            when "0000"  => mmio_rdata <= status;
            when "0001"  => mmio_rdata <= block_lo;
            when "0010"  => mmio_rdata <= block_hi;
            when "0011"  => mmio_rdata <= "0000000" &
                                         std_logic_vector(data_ptr);
            when "0100"  => mmio_rdata <= x"00" & sd_buf_rdata;
            when "0101"  => mmio_rdata <= sd_r1 & sd_err_code;
            when "0110"  =>
                status := std_logic_vector(
                              to_unsigned(fifo_count, 8)) & x"00";
                if fifo_count = FIFO_DEPTH then
                    status(3) := '1';
                end if;
                if fifo_count = 0 then
                    status(2) := '1';
                end if;
                status(1) := uart_overrun;
                status(0) := uart_rx_valid;
                mmio_rdata <= status;
            when "0111" => mmio_rdata <= x"F001";  -- ID
            when "1000" => mmio_rdata <= bank_reg; -- PSRAM bank (reserved)
            when others => mmio_rdata <= x"0000";
        end case;
    end process;

    -- MMIO register writes + data pointer auto-increment
    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            block_lo <= (others => '0');
            block_hi <= (others => '0');
            data_ptr <= (others => '0');
            bank_reg <= (others => '0');
        elsif rising_edge(CLK) then
            if mmio_we = '1' then
                case mmio_reg is
                    when "0000" =>
                        if dmem_wdata(4) = '1' then
                            data_ptr <= (others => '0');
                        end if;
                    when "0001" => block_lo <= dmem_wdata;
                    when "0010" => block_hi <= dmem_wdata;
                    when "0011" =>
                        data_ptr <= unsigned(dmem_wdata(8 downto 0));
                    when "0100" => data_ptr <= data_ptr + 1;
                    when "1000" => bank_reg <= dmem_wdata;
                    when others => null;
                end case;
            elsif dmem_en = '1' and mmio_sel = '1' and
                  mmio_reg = "0100" and cpu_tx_valid = '0' then
                -- CPU load of DATA_BYTE completes this cycle
                -- (DMEM_EN is only asserted in LOAD3/STORE3; a
                -- store would have mmio_we='1' instead)
                data_ptr <= data_ptr + 1;
            end if;
        end if;
    end process;

    ----------------------------------------------------------------
    uart : entity work.f00_uart
        generic map (BAUD_DIV => BAUD_DIV)
        port map (
            CLK => CLK, RESET_N => RESET_N,
            TX_DATA => uart_tx_data, TX_VALID => uart_tx_valid,
            TX_READY => uart_tx_ready, TXD => UART_TXD,
            RXD => UART_RXD, RX_DATA => uart_rx_data,
            RX_VALID => uart_rx_valid, RX_ACK => uart_rx_ack,
            RX_OVERRUN => uart_overrun, RX_FRAMING => uart_framing);

    -- CPU load from 0x7FFF acknowledges the RX byte. DMEM_EN marks
    -- LOAD3/STORE3; a store to 0x7FFF pulses cpu_tx_valid instead,
    -- which distinguishes the two. The byte is sampled by the CPU
    -- on this same edge, before the ack clears RX_VALID.
    uart_rx_ack <= '1' when dmem_en = '1' and dmem_addr = x"7FFF"
                        and cpu_tx_valid = '0' else '0';

    -- TX FIFO between CPU store pulse and UART
    fifo_push <= cpu_tx_valid;
    fifo_pop  <= uart_tx_valid and uart_tx_ready;
    uart_tx_data  <= fifo_mem(fifo_head);
    uart_tx_valid <= '1' when fifo_count > 0 else '0';

    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            fifo_head <= 0;
            fifo_tail <= 0;
            fifo_count <= 0;
            fifo_overflow <= '0';
            heartbeat <= (others => '0');
        elsif rising_edge(CLK) then
            heartbeat <= heartbeat + 1;

            if mmio_we = '1' and mmio_reg = "0000" and
               dmem_wdata(3) = '1' then
                fifo_overflow <= '0';
            end if;

            if fifo_push = '1' and fifo_pop = '1' then
                fifo_mem(fifo_tail) <= cpu_tx_data;
                fifo_tail <= (fifo_tail + 1) mod FIFO_DEPTH;
                fifo_head <= (fifo_head + 1) mod FIFO_DEPTH;
            elsif fifo_push = '1' then
                if fifo_count < FIFO_DEPTH then
                    fifo_mem(fifo_tail) <= cpu_tx_data;
                    fifo_tail <= (fifo_tail + 1) mod FIFO_DEPTH;
                    fifo_count <= fifo_count + 1;
                else
                    fifo_overflow <= '1';  -- byte dropped
                end if;
            elsif fifo_pop = '1' then
                fifo_head <= (fifo_head + 1) mod FIFO_DEPTH;
                fifo_count <= fifo_count - 1;
            end if;
        end if;
    end process;

    LED(5) <= heartbeat(24);
    LED(4) <= '1' when fifo_count > 0 else '0';
    LED(3 downto 0) <= uart_rx_valid & sd_error & sd_busy & sd_ready;
end architecture rtl;
