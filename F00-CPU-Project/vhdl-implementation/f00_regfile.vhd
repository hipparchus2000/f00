-- f00 register file: 32 x 16-bit, two asynchronous read ports,
-- one synchronous write port. Portable VHDL; on FPGA this maps to
-- distributed RAM / registers (32x16 is small). R0 is a normal
-- register (no hard-wired zero), per the Programmer's Reference.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_regfile is
    port (
        CLK       : in  std_logic;
        RESET_N   : in  std_logic;
        READ_A    : in  std_logic_vector(4 downto 0);
        READ_B    : in  std_logic_vector(4 downto 0);
        DATA_A    : out std_logic_vector(15 downto 0);
        DATA_B    : out std_logic_vector(15 downto 0);
        READ_C    : in  std_logic_vector(4 downto 0) := (others => '0');
        DATA_C    : out std_logic_vector(15 downto 0);
        WRITE_EN  : in  std_logic;
        WRITE_REG : in  std_logic_vector(4 downto 0);
        WRITE_DATA: in  std_logic_vector(15 downto 0)
    );
end entity f00_regfile;

architecture rtl of f00_regfile is
    type reg_array is array (0 to 31) of std_logic_vector(15 downto 0);
    signal regs : reg_array := (others => (others => '0'));
begin
    DATA_A <= regs(to_integer(unsigned(READ_A)));
    DATA_B <= regs(to_integer(unsigned(READ_B)));
    DATA_C <= regs(to_integer(unsigned(READ_C)));

    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            regs <= (others => (others => '0'));
        elsif rising_edge(CLK) then
            if WRITE_EN = '1' then
                regs(to_integer(unsigned(WRITE_REG))) <= WRITE_DATA;
            end if;
        end if;
    end process;
end architecture rtl;
