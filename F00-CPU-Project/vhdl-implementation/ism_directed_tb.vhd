-- Directed ISM tests for f00, written 18 Dec 2026, updated for the
-- polished ism.vhd: opcode=IBUS(15 downto 10), operand1=IBUS(9 downto 5),
-- operand2=IBUS(4 downto 0). Run: see README.md in this directory.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use std.env.all;

entity ism_directed_tb is
end entity;

architecture sim of ism_directed_tb is
  signal clk : std_logic := '0';
  signal reset_n : std_logic := '0';
  signal ibus : std_logic_vector(15 downto 0) := (others => '0');
  signal state : std_logic_vector(7 downto 0);
  signal opcode : std_logic_vector(5 downto 0);
  signal op1, op2 : std_logic_vector(4 downto 0);
  signal memreq, memrnw, codebus, superset_not_bus : std_logic;
  signal superset : std_logic_vector(4 downto 0);
  signal reg2bus, write_regs, clock_pc, ext2int : std_logic;
  signal load_dal, en_dataaddr, down_regaddr : std_logic;
  signal uc_superbit, uc_softint : std_logic;
  signal flag_c, flag_z, flag_o, intr : std_logic := '0';
  signal load_pc, uc_illegal, superreg_read : std_logic;
  signal fails : integer := 0;
begin
  dut : entity work.ism
    port map (
      CLOCK => clk, RESET_N => reset_n, IBUS => ibus, INTERRUPT => intr,
      FLAG_CARRY => flag_c, FLAG_ZERO => flag_z, FLAG_OVERFLOW => flag_o,
      ALU_ADD => open, ALU_CARRY_IN => open, BUS_NOT_SIGNEXTEND_TO_TEMP => open,
      CLOCK_INSTRUCTION_LATCH => open, CLOCK_PC => clock_pc,
      EN_DATAADDR_TO_INTERNALBUS => en_dataaddr, ENABLE_ADDER_TO_RESULT => open,
      ENABLE_AND_TO_RESULT => open, ENABLE_BUS_TO_ALU => open,
      ENABLE_CARRY_FROM_ALU => open, ENABLE_CARRY_OUT_TO_SHIFT_IN => open,
      ENABLE_CODEBUS_TO_LOGICAL => codebus, ENABLE_DATABUS_TO_LOGICAL => open,
      ENABLE_DOWN_REGADDR_TO_REG => down_regaddr,
      ENABLE_EXTERNAL_TO_INTERNAL => ext2int, ENABLE_GROUND_TO_BUS => open,
      ENABLE_INSTRUCTION_STATE => open, ENABLE_INTERNAL_TO_EXTERNAL => open,
      ENABLE_INVERT_TO_RESULT => open, ENABLE_LOAD_SHIFT => open,
      ENABLE_MMU_PHYS_TO_BUS => open, ENABLE_OR_TO_RESULT => open,
      ENABLE_OVERFLOW_FROM_ALU => open, ENABLE_PC_TO_BUS => open,
      ENABLE_REGISTERS_TO_BUS => reg2bus, ENABLE_RESULT_TO_BUS => open,
      ENABLE_SHIFT_OUT_TO_CARRY_IN => open, ENABLE_SHIFT_OUT_TO_SHIFT_IN => open,
      ENABLE_SHIFTER_TO_RESULT => open, ENABLE_SUPERREG_READ => superreg_read,
      ENABLE_SUPERREG_WRITE => open, ENABLE_USR_FROM_BUS => open,
      ENABLE_USR_TO_BUS => open, ENABLE_ZERO_TO_USR => open,
      LOAD_CARRY_BIT => open, LOAD_DATA_ADDRESS_LATCH => load_dal,
      LOAD_OPERAND => open, LOAD_OVERFLOW_BIT => open, LOAD_PC => load_pc,
      LOAD_RESULT_LATCH => open, LOAD_SHIFT => open, LOAD_ZERO_BIT => open,
      MEM_READ_NOT_WRITE => memrnw, MEMREQ => memreq, READ_MMU => open,
      SHIFT_LEFT_NOT_RIGHT => open, SHIFT_OUT_BIT => open,
      SREGADDR_FROM_IWORD_NOT_UCODE => open, SUPERREG_ADDR_FROM_UCODE => open,
      SUPERSET => superset, SUPERSET_NOT_BUS => superset_not_bus,
      UC_LOAD_FREEZE => open, UC_LOAD_ILLEGAL => uc_illegal,
      UC_LOAD_INTENABLE => open, UC_LOAD_SOFTINT => uc_softint,
      UC_LOAD_SUPERBIT => uc_superbit, WRITE_ENABLE_REGISTERS => open,
      WRITE_MMU => open, WRITE_TO_REGISTERS => write_regs,
      ENABLE_UP_REGADDR_TO_REG => open, ENABLE_TEMP_TO_ALU => open,
      INCREMENT_PC => open, UPDATE_FLAGS => open,
      CURRENT_STATE_OUT => state, INSTRUCTION_OPCODE => opcode,
      OPERAND1 => op1, OPERAND2 => op2);

  clk <= not clk after 5 ns;

  stim : process
    procedure check(cond : boolean; msg : string) is
    begin
      if cond then
        report "PASS: " & msg severity note;
      else
        report "FAIL: " & msg & " state=" & to_hstring(state) severity error;
        fails <= fails + 1;
      end if;
    end procedure;
    procedure step is
    begin
      wait until rising_edge(clk); wait for 1 ns;
    end procedure;
  begin
    -- RESET: hold reset, expect RESET_STATE (00) + supervisor init outputs
    ibus <= "000010" & "00100" & "00010"; -- MOVE-ish word
    wait for 12 ns;
    check(state = x"00", "reset holds RESET_STATE");
    check(codebus = '1' and memrnw = '1', "reset: codebus+read asserted");
    check(superset_not_bus = '1' and superset = "00001",
          "reset: SUPERSET=00001 supervisor init");
    reset_n <= '1';
    step; check(state = x"02", "fetch: RESET->IFETCH2");
    check(memreq = '1', "IFETCH2: MEMREQ=1");
    step; check(state = x"03", "fetch: IFETCH2->IFETCH3");
    check(opcode = "000010", "decode: opcode field = MOVE (000010)");
    -- MOVE sequence MOVE1..5 = 10..14, then IFETCH1=01
    step; check(state = x"10", "MOVE1 entered");
    check(reg2bus = '1', "MOVE1: registers to bus");
    step; check(state = x"11" and load_dal = '1', "MOVE2: load data addr latch");
    step; check(state = x"12" and down_regaddr = '1' and en_dataaddr = '1',
                "MOVE3: down regaddr + dataaddr to internal bus");
    step; check(state = x"13", "MOVE4 entered");
    step; check(state = x"14" and write_regs = '1', "MOVE5: write to registers");
    step; check(state = x"01" and clock_pc = '1' and ext2int = '1',
                "MOVE done -> IFETCH1, clock PC");
    -- Unknown opcode recovery: 111111 illegal
    ibus <= "111111" & "00100" & "00010";
    step; check(state = x"02", "unknown: IFETCH1->IFETCH2");
    step; check(state = x"03" and uc_illegal = '1', "unknown: IFETCH3 asserts UC_LOAD_ILLEGAL");
    step; check(state = x"01", "unknown opcode recovers to IFETCH1");
    -- SYSCALL: opcode 110000 -> SYSCALL1=C0 superbit+softint, SYSCALL2=C1
    ibus <= "110000" & "00100" & "00010";
    step; step;
    check(state = x"03", "syscall: at IFETCH3");
    step; check(state = x"C0" and uc_superbit = '1' and uc_softint = '1',
                "SYSCALL1: superbit+softint asserted");
    step; check(state = x"C1", "SYSCALL2 entered");
    step; check(state = x"01", "SYSCALL done -> IFETCH1");
    -- SUPERSWAP (100000): states C2,C3,C4 but no output case (others branch)
    ibus <= "100000" & "00100" & "00010";
    step; step; step;
    check(state = x"C2", "SUPERSWAP1 entered");
    check(superreg_read = '1' and codebus = '0',
          "SUPERSWAP1: superreg read, no RESET-like outputs");
    step; step; step;
    check(state = x"01", "SUPERSWAP done -> IFETCH1");
    -- ADD (001011): ADD1..3 = 50,51,52
    ibus <= "001011" & "00100" & "00010";
    step; step; step;
    check(state = x"50", "ADD1 entered");
    step; check(state = x"51", "ADD2 entered");
    step; check(state = x"52" and write_regs = '1', "ADD3: write registers");
    step; check(state = x"01", "ADD done -> IFETCH1");
    -- Conditional jump gating: JUMPRIMMC (000111) without carry
    flag_c <= '0';
    ibus <= "000111" & "00100" & "00010";
    step; step; step;
    check(state = x"B7", "JUMPRIMMC1 entered");
    step; step;
    check(state = x"B9" and load_pc = '0', "JUMPRIMMC3: no LOAD_PC without carry");
    step;
    -- JUMPRIMMC with carry
    flag_c <= '1';
    step; step; step; step; step;
    check(state = x"B9" and load_pc = '1', "JUMPRIMMC3: LOAD_PC with carry");
    step; flag_c <= '0';
    -- JUMPRIMMO (001001) with overflow
    flag_o <= '1';
    ibus <= "001001" & "00100" & "00010";
    step; step; step; step; step;
    check(state = x"BF" and load_pc = '1', "JUMPRIMMO3: LOAD_PC with overflow");
    step; flag_o <= '0';
    -- Hardware interrupt entry from IFETCH1
    ibus <= "000010" & "00100" & "00010";
    intr <= '1';
    step;
    check(state = x"D0", "INTERRUPT1 entered from IFETCH1");
    intr <= '0';
    step; check(state = x"D1" and load_pc = '1', "INTERRUPT2: vector LOAD_PC");
    step; check(state = x"01", "interrupt done -> IFETCH1");
    -- Mid-instruction reset
    ibus <= "000010" & "00100" & "00010";
    step; step; step;
    check(state = x"10", "pre-reset in MOVE1");
    reset_n <= '0'; wait for 2 ns;
    check(state = x"00", "async reset mid-instruction -> RESET_STATE");
    reset_n <= '1';
    wait for 20 ns;
    if fails = 0 then
      report "DIRECTED TESTS: ALL PASS" severity note;
    else
      report "DIRECTED TESTS: " & integer'image(fails) & " FAILURES"
        severity error;
    end if;
    stop;
    wait;
  end process;
end architecture;
