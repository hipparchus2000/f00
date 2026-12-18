-- Synchronous single-port RAM, block-RAM friendly, portable VHDL.
-- Address wraps within WORDS (must be a power of two). Read data is
-- valid the cycle after the address is presented; the f00 core's
-- fetch/load sequencing is designed for exactly this timing.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_bram is
    generic (WORDS : natural := 8192);
    port (
        CLK   : in  std_logic;
        ADDR  : in  std_logic_vector(15 downto 0);
        WDATA : in  std_logic_vector(15 downto 0);
        WE    : in  std_logic;
        RDATA : out std_logic_vector(15 downto 0)
    );
end entity f00_bram;

architecture rtl of f00_bram is
    type mem_t is array (0 to WORDS - 1) of std_logic_vector(15 downto 0);
    signal mem : mem_t := (others => (others => '0'));
    signal idx : natural range 0 to WORDS - 1;
begin
    idx <= to_integer(unsigned(ADDR)) mod WORDS;
    process(CLK)
    begin
        if rising_edge(CLK) then
            if WE = '1' then
                mem(idx) <= WDATA;
            end if;
            RDATA <= mem(idx);
        end if;
    end process;
end architecture rtl;
