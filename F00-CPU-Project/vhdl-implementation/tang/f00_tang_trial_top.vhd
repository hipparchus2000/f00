-- F00 Tang Nano 9K Gowin TRIAL wrapper (prove-the-method /
-- fit run only). Instantiates f00_tang_top with Gowin
-- primitives ON (rPLL/OSER10/ELVDS/DPB genuinely tested)
-- and the PSRAM window stubbed out (PSRAM_ENABLE=false:
-- reads 0, writes ignored), omitting the PSRAM top-level
-- ports so they do not become stray GPIO. The behavioural
-- PSRAM RAM would eat 8 BSRAM blocks and the Gowin PSRAM IP
-- is not generated yet, so neither belongs in a fit trial.
-- NOT for programming a board as-is: no PSRAM window.
-- TMDS P *and* N are top-level ports here exactly as in
-- f00_tang_top (same names, so f00_tang.cst applies unchanged):
-- the ELVDS_OBUF OB outputs must reach top-level ports or
-- Gowin PnR fails ERROR PA2014 (repack7).
library ieee;
use ieee.std_logic_1164.all;

entity f00_tang_trial_top is
    port (
        CLK27       : in  std_logic;
        BTN_RESET_N : in  std_logic;
        BTN_USER_N  : in  std_logic;
        UART_RXD    : in  std_logic;
        UART_TXD    : out std_logic;
        SD_SCLK     : out std_logic;
        SD_MOSI     : out std_logic;
        SD_CS_N     : out std_logic;
        SD_MISO     : in  std_logic;
        PS2_CLK     : in  std_logic;
        PS2_DATA    : in  std_logic;
        TMDS_CLK_P  : out std_logic;
        TMDS_CLK_N  : out std_logic;
        TMDS_D_P    : out std_logic_vector(2 downto 0);
        TMDS_D_N    : out std_logic_vector(2 downto 0);
        LED_N       : out std_logic_vector(5 downto 0)
    );
end entity f00_tang_trial_top;

architecture rtl of f00_tang_trial_top is
begin
    top : entity work.f00_tang_top
        generic map (
            USE_GOWIN_PRIMITIVES => true,
            PSRAM_GOWIN_IP       => false,
            PSRAM_ENABLE         => false
        )
        port map (
            CLK27           => CLK27,
            BTN_RESET_N     => BTN_RESET_N,
            BTN_USER_N      => BTN_USER_N,
            UART_RXD        => UART_RXD,
            UART_TXD        => UART_TXD,
            SD_SCLK         => SD_SCLK,
            SD_MOSI         => SD_MOSI,
            SD_CS_N         => SD_CS_N,
            SD_MISO         => SD_MISO,
            PS2_CLK         => PS2_CLK,
            PS2_DATA        => PS2_DATA,
            TMDS_CLK_P      => TMDS_CLK_P,
            TMDS_CLK_N      => TMDS_CLK_N,
            TMDS_D_P        => TMDS_D_P,
            TMDS_D_N        => TMDS_D_N,
            LED_N           => LED_N,
            O_psram_ck      => open,
            O_psram_ck_n    => open,
            O_psram_cs_n    => open,
            O_psram_reset_n => open,
            IO_psram_dq     => open,
            IO_psram_rwds   => open
        );
end architecture rtl;
