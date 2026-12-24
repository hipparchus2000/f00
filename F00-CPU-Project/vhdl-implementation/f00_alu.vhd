-- f00 ALU: combinational, portable VHDL (no vendor primitives).
-- Operation encoding is local to the CPU core (f00_cpu.vhd):
--   0 ADD   1 SUB   2 AND    3 OR     4 NOT    5 SHIFTL  6 SHIFTR
--   7 ROTATEL 8 ROTATER 9 SHIFTLC 10 SHIFTRC 11 ROTATELC 12 ROTATERC
--  13 PASS_A (MOVE)
-- SUB carry output is borrow (1 when A < B), matching the golden model.
-- SHIFTLC/ROTATELC and SHIFTRC/ROTATERC are the same 17-bit
-- rotate-through-carry operation under two mnemonics.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_alu is
    port (
        A        : in  std_logic_vector(15 downto 0);
        B        : in  std_logic_vector(15 downto 0);
        OP       : in  std_logic_vector(3 downto 0);
        CARRY_IN : in  std_logic;
        RESULT   : out std_logic_vector(15 downto 0);
        CARRY    : out std_logic;
        ZERO     : out std_logic;
        OVERFLOW : out std_logic
    );
end entity f00_alu;

architecture rtl of f00_alu is
    signal res : std_logic_vector(15 downto 0);
    signal cry : std_logic;
    signal ovf : std_logic;
begin
    process(A, B, OP, CARRY_IN)
        variable wide : unsigned(16 downto 0);
        variable b_x  : std_logic_vector(15 downto 0);
    begin
        res <= A;
        cry <= '0';
        ovf <= '0';
        -- one adder for ADD and SUB (SUB is A + ~B + 1;
        -- borrow is the inverted carry-out). Two separate
        -- 17-bit add/subtract circuits cost a second ALU
        -- chain (logic fit, 24 Dec 2026).
        if OP = x"1" then
            b_x := not B;
        else
            b_x := B;
        end if;
        wide := ('0' & unsigned(A)) + ('0' & unsigned(b_x));
        if OP = x"1" then
            wide := wide + 1;
        end if;
        case OP is
            when x"0" =>  -- ADD
                res <= std_logic_vector(wide(15 downto 0));
                cry <= wide(16);
                ovf <= (A(15) xnor B(15)) and (wide(15) xor A(15));
            when x"1" =>  -- SUB: A - B, carry = borrow
                res <= std_logic_vector(wide(15 downto 0));
                cry <= not wide(16);
                ovf <= (A(15) xor B(15)) and (wide(15) xor A(15));
            when x"2" => res <= A and B;
            when x"3" => res <= A or B;
            when x"4" => res <= not A;
            when x"5" => res <= A(14 downto 0) & '0';       cry <= A(15);
            when x"6" => res <= '0' & A(15 downto 1);       cry <= A(0);
            when x"7" => res <= A(14 downto 0) & A(15);     cry <= A(15);
            when x"8" => res <= A(0) & A(15 downto 1);      cry <= A(0);
            when x"9" | x"B" =>
                res <= A(14 downto 0) & CARRY_IN;           cry <= A(15);
            when x"A" | x"C" =>
                res <= CARRY_IN & A(15 downto 1);           cry <= A(0);
            when others => res <= A;  -- PASS_A / MOVE
        end case;
    end process;

    RESULT   <= res;
    CARRY    <= cry;
    OVERFLOW <= ovf;
    ZERO     <= '1' when res = x"0000" else '0';
end architecture rtl;
