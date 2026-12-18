-- f00 SPI master: mode 0 (CPOL=0, CPHA=0), MSB first, 8-bit words.
-- Portable synthesizable VHDL, no vendor primitives.
--
-- Timing: SCLK idles low. MOSI is set up before the first rising
-- edge and changes on falling edges; MISO is sampled on rising
-- edges. One SCLK period is 2*divider system clocks, where the
-- divider is CLK_DIV_IN when non-zero, else the CLK_DIV generic
-- (divider is the half-period in system clocks, minimum 1). The
-- runtime divider input lets the SD controller run <=400 kHz during
-- card initialisation and faster afterwards without re-synthesis;
-- it is latched when a byte starts, so changing it mid-byte is safe
-- (takes effect on the next byte).
--
-- Handshake: pulse START for one clock while BUSY='0' with TX_DATA
-- valid. BUSY rises on the next clock and falls when the byte is
-- complete; DONE pulses for one clock at completion, with the
-- received byte on RX_DATA (RX_DATA then holds until the next byte).
-- Chip-select is deliberately NOT driven here: the caller owns CS,
-- because SD commands and data blocks span many bytes under one CS
-- assertion, with CS-high gaps between commands.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_spi_master is
    generic (
        -- Half-period of SCLK in system clocks when CLK_DIV_IN = 0.
        CLK_DIV : natural := 2
    );
    port (
        CLK        : in  std_logic;
        RESET_N    : in  std_logic;
        -- runtime divider override (0 = use CLK_DIV generic)
        CLK_DIV_IN : in  std_logic_vector(15 downto 0);
        START      : in  std_logic;
        TX_DATA    : in  std_logic_vector(7 downto 0);
        RX_DATA    : out std_logic_vector(7 downto 0);
        BUSY       : out std_logic;
        DONE       : out std_logic;
        -- SPI pins (CS owned by caller)
        SCLK       : out std_logic;
        MOSI       : out std_logic;
        MISO       : in  std_logic
    );
end entity f00_spi_master;

architecture rtl of f00_spi_master is
    signal busy_r   : std_logic := '0';
    signal sclk_r   : std_logic := '0';
    signal mosi_r   : std_logic := '1';
    signal tx_shift : std_logic_vector(7 downto 0) := (others => '1');
    signal rx_shift : std_logic_vector(7 downto 0) := (others => '0');
    signal rx_r     : std_logic_vector(7 downto 0) := (others => '0');
    signal done_r   : std_logic := '0';
    -- bits already clocked out on falling edges (0..8)
    signal bit_cnt  : natural range 0 to 8 := 0;
    signal div_cnt  : natural range 0 to 65535 := 0;
    signal div_lat  : natural range 1 to 65535 := 1;
begin
    BUSY    <= busy_r;
    SCLK    <= sclk_r;
    MOSI    <= mosi_r;
    RX_DATA <= rx_r;
    DONE    <= done_r;

    process(CLK, RESET_N)
        variable div_v : natural;
    begin
        if RESET_N = '0' then
            busy_r   <= '0';
            sclk_r   <= '0';
            mosi_r   <= '1';
            tx_shift <= (others => '1');
            rx_shift <= (others => '0');
            rx_r     <= (others => '0');
            done_r   <= '0';
            bit_cnt  <= 0;
            div_cnt  <= 0;
            div_lat  <= 1;
        elsif rising_edge(CLK) then
            done_r <= '0';
            if busy_r = '0' then
                sclk_r <= '0';
                if START = '1' then
                    if CLK_DIV_IN /= x"0000" then
                        div_v := to_integer(unsigned(CLK_DIV_IN));
                    elsif CLK_DIV > 0 then
                        div_v := CLK_DIV;
                    else
                        div_v := 1;
                    end if;
                    div_lat  <= div_v;
                    tx_shift <= TX_DATA;
                    mosi_r   <= TX_DATA(7);
                    rx_shift <= (others => '0');
                    bit_cnt  <= 0;
                    div_cnt  <= 0;
                    busy_r   <= '1';
                end if;
            elsif div_cnt = div_lat - 1 then
                div_cnt <= 0;
                if sclk_r = '0' then
                    -- rising edge: sample MISO
                    sclk_r   <= '1';
                    rx_shift <= rx_shift(6 downto 0) & MISO;
                else
                    -- falling edge: advance MOSI / finish
                    sclk_r <= '0';
                    if bit_cnt = 7 then
                        busy_r  <= '0';
                        done_r  <= '1';
                        rx_r    <= rx_shift;
                        mosi_r  <= '1';
                        bit_cnt <= 0;
                    else
                        bit_cnt  <= bit_cnt + 1;
                        tx_shift <= tx_shift(6 downto 0) & '1';
                        mosi_r   <= tx_shift(6);
                    end if;
                end if;
            else
                div_cnt <= div_cnt + 1;
            end if;
        end if;
    end process;
end architecture rtl;
