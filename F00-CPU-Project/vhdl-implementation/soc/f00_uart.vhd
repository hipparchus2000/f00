-- f00 UART: 8N1, LSB first, idle high. Portable synthesizable VHDL.
--
-- BAUD_DIV is system clocks per bit (27 MHz / 115200 = 234.375, so
-- 234 gives 115385 baud, +0.16% error -- well inside UART tolerance;
-- the receiver re-synchronises on every start bit and samples near
-- mid-bit, so a few percent of rate mismatch is harmless).
--
-- TX: TX_READY='1' when idle. Present TX_DATA with TX_VALID='1' for
-- one clock while TX_READY='1' to send. TX_READY falls while the
-- frame (start, 8 data, stop) is shifted out.
--
-- RX: RXD is double-flop synchronised. A received byte is held on
-- RX_DATA with RX_VALID='1' until the consumer pulses RX_ACK for one
-- clock. If a further byte completes while RX_VALID is still set,
-- the new byte is dropped and RX_OVERRUN sticks (the held byte is
-- kept, so the consumer always sees data in order); RX_ACK clears
-- both RX_VALID and RX_OVERRUN. A stop bit sampled low sets the
-- sticky RX_FRAMING flag and the byte is discarded; RX_ACK clears
-- it too. There is no FIFO here by design -- the SoC adds a TX FIFO
-- in front of the CPU's fire-and-forget store pulse, and software
-- polls RX_VALID (or takes an interrupt) for RX.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_uart is
    generic (
        BAUD_DIV : natural := 234  -- clocks per bit, >= 4
    );
    port (
        CLK         : in  std_logic;
        RESET_N     : in  std_logic;
        -- transmit
        TX_DATA     : in  std_logic_vector(7 downto 0);
        TX_VALID    : in  std_logic;
        TX_READY    : out std_logic;
        TXD         : out std_logic;
        -- receive
        RXD         : in  std_logic;
        RX_DATA     : out std_logic_vector(7 downto 0);
        RX_VALID    : out std_logic;
        RX_ACK      : in  std_logic;
        RX_OVERRUN  : out std_logic;
        RX_FRAMING  : out std_logic
    );
end entity f00_uart;

architecture rtl of f00_uart is
    -- TX state
    signal tx_shift : std_logic_vector(9 downto 0) := (others => '1');
    signal tx_bits  : natural range 0 to 10 := 0;  -- bits left to send
    signal tx_cnt   : natural range 0 to BAUD_DIV - 1 := 0;
    signal txd_r    : std_logic := '1';

    -- RX state
    signal rxd_meta : std_logic := '1';
    signal rxd_sync : std_logic := '1';
    type rx_state_t is (RX_IDLE, RX_START, RX_DATA_BITS, RX_STOP);
    signal rx_state : rx_state_t := RX_IDLE;
    signal rx_cnt   : natural range 0 to BAUD_DIV - 1 := 0;
    signal rx_bits  : natural range 0 to 7 := 0;
    signal rx_shift : std_logic_vector(7 downto 0) := (others => '0');
    signal rx_data_r  : std_logic_vector(7 downto 0) := (others => '0');
    signal rx_valid_r : std_logic := '0';
    signal overrun_r  : std_logic := '0';
    signal framing_r  : std_logic := '0';
begin
    TXD        <= txd_r;
    TX_READY   <= '1' when tx_bits = 0 else '0';
    RX_DATA    <= rx_data_r;
    RX_VALID   <= rx_valid_r;
    RX_OVERRUN <= overrun_r;
    RX_FRAMING <= framing_r;

    -- Transmitter -------------------------------------------------
    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            tx_shift <= (others => '1');
            tx_bits  <= 0;
            tx_cnt   <= 0;
            txd_r    <= '1';
        elsif rising_edge(CLK) then
            if tx_bits = 0 then
                txd_r  <= '1';
                tx_cnt <= 0;
                if TX_VALID = '1' then
                    -- frame: stop & data & start, shifted out LSB first
                    tx_shift <= '1' & TX_DATA & '0';
                    tx_bits  <= 10;
                    txd_r    <= '0';  -- start bit begins immediately
                end if;
            elsif tx_cnt = BAUD_DIV - 1 then
                tx_cnt   <= 0;
                tx_shift <= '1' & tx_shift(9 downto 1);
                tx_bits  <= tx_bits - 1;
                if tx_bits > 1 then
                    txd_r <= tx_shift(1);
                else
                    txd_r <= '1';
                end if;
            else
                tx_cnt <= tx_cnt + 1;
            end if;
        end if;
    end process;

    -- Receiver ----------------------------------------------------
    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            rxd_meta   <= '1';
            rxd_sync   <= '1';
            rx_state   <= RX_IDLE;
            rx_cnt     <= 0;
            rx_bits    <= 0;
            rx_shift   <= (others => '0');
            rx_data_r  <= (others => '0');
            rx_valid_r <= '0';
            overrun_r  <= '0';
            framing_r  <= '0';
        elsif rising_edge(CLK) then
            rxd_meta <= RXD;
            rxd_sync <= rxd_meta;

            if RX_ACK = '1' then
                rx_valid_r <= '0';
                overrun_r  <= '0';
                framing_r  <= '0';
            end if;

            case rx_state is
                when RX_IDLE =>
                    rx_cnt <= 0;
                    if rxd_sync = '0' then
                        rx_state <= RX_START;
                    end if;

                when RX_START =>
                    -- re-check at mid start-bit; reject glitches
                    if rx_cnt = BAUD_DIV / 2 - 1 then
                        rx_cnt <= 0;
                        if rxd_sync = '0' then
                            rx_bits  <= 0;
                            rx_state <= RX_DATA_BITS;
                        else
                            rx_state <= RX_IDLE;
                        end if;
                    else
                        rx_cnt <= rx_cnt + 1;
                    end if;

                when RX_DATA_BITS =>
                    if rx_cnt = BAUD_DIV - 1 then
                        rx_cnt   <= 0;
                        rx_shift <= rxd_sync & rx_shift(7 downto 1);
                        if rx_bits = 7 then
                            rx_state <= RX_STOP;
                        else
                            rx_bits <= rx_bits + 1;
                        end if;
                    else
                        rx_cnt <= rx_cnt + 1;
                    end if;

                when RX_STOP =>
                    if rx_cnt = BAUD_DIV - 1 then
                        rx_cnt   <= 0;
                        rx_state <= RX_IDLE;
                        if rxd_sync = '0' then
                            framing_r <= '1';
                        elsif rx_valid_r = '1' and RX_ACK = '0' then
                            overrun_r <= '1';  -- drop new byte
                        else
                            rx_data_r  <= rx_shift;
                            rx_valid_r <= '1';
                        end if;
                    else
                        rx_cnt <= rx_cnt + 1;
                    end if;
            end case;
        end if;
    end process;
end architecture rtl;
