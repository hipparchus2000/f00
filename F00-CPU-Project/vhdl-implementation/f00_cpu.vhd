-- f00 CPU core: ISM sequencer (ism.vhd, 1999 Abel design translated
-- to VHDL) driving a portable synthesizable datapath: register file,
-- ALU, PC, flags, supervisor registers and MMU. The ISM sequences
-- each instruction through its micro-states; the datapath performs
-- the architectural action on the instruction's terminal state.
-- Verified against tools/f00_golden.py (see verify/).
--
-- Memory timing: Harvard, synchronous-read friendly. IMEM_ADDR is
-- presented during fetch states and IMEM_DATA is latched at the end
-- of IFETCH2; LOADIMM immediate address (PC+1) is presented in
-- LOADIMM1/2 and latched at the end of LOADIMM2; DMEM_ADDR is
-- presented from LOAD1/STORE1 and load data is sampled at the end of
-- LOAD3; DMEM_WE is asserted during STORE3 (and trap-push states).
-- A synchronous block RAM (f00_bram.vhd) meets this directly.
--
-- Canonical encoding: opcode IR(15:10), operand1 IR(9:5),
-- operand2 IR(4:0); destination is operand2. See
-- documentation/F00-CPU-Programmers-Reference.md and
-- DESIGN-DECISIONS.md.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_cpu is
    port (
        CLK            : in  std_logic;
        RESET_N        : in  std_logic;
        INTERRUPT      : in  std_logic;
        INT_ACK        : out std_logic;
        -- instruction memory (physical address, after MMU)
        IMEM_ADDR      : out std_logic_vector(15 downto 0);
        IMEM_DATA      : in  std_logic_vector(15 downto 0);
        IMEM_EN        : out std_logic;
        -- data memory (physical address, after MMU)
        DMEM_ADDR      : out std_logic_vector(15 downto 0);
        DMEM_DATA_IN   : in  std_logic_vector(15 downto 0);
        DMEM_DATA_OUT  : out std_logic_vector(15 downto 0);
        DMEM_WE        : out std_logic;
        DMEM_EN        : out std_logic;
        -- debug / verification
        DEBUG_PC       : out std_logic_vector(15 downto 0);
        DEBUG_STATE    : out std_logic_vector(7 downto 0);
        DEBUG_USR      : out std_logic_vector(15 downto 0);
        DEBUG_SR0      : out std_logic_vector(15 downto 0);
        DEBUG_REG_ADDR : in  std_logic_vector(4 downto 0);
        DEBUG_REG_DATA : out std_logic_vector(15 downto 0)
    );
end entity f00_cpu;

architecture rtl of f00_cpu is
    -- ISM terminal-state codes (CURRENT_STATE_OUT in ism.vhd)
    constant ST_IFETCH2   : std_logic_vector(7 downto 0) := x"02";
    constant ST_IFETCH3   : std_logic_vector(7 downto 0) := x"03";
    constant ST_MOVE5     : std_logic_vector(7 downto 0) := x"14";
    constant ST_LOAD3     : std_logic_vector(7 downto 0) := x"22";
    constant ST_STORE3    : std_logic_vector(7 downto 0) := x"32";
    constant ST_LOADIMM2  : std_logic_vector(7 downto 0) := x"41";
    constant ST_LOADIMM3  : std_logic_vector(7 downto 0) := x"42";
    constant ST_ADD3      : std_logic_vector(7 downto 0) := x"52";
    constant ST_SUB3      : std_logic_vector(7 downto 0) := x"62";
    constant ST_AND3      : std_logic_vector(7 downto 0) := x"72";
    constant ST_OR3       : std_logic_vector(7 downto 0) := x"82";
    constant ST_NOT3      : std_logic_vector(7 downto 0) := x"92";
    constant ST_SHIFTL3   : std_logic_vector(7 downto 0) := x"A2";
    constant ST_SHIFTR3   : std_logic_vector(7 downto 0) := x"A5";
    constant ST_ROTATEL3  : std_logic_vector(7 downto 0) := x"E2";
    constant ST_ROTATER3  : std_logic_vector(7 downto 0) := x"E5";
    constant ST_SHIFTLC3  : std_logic_vector(7 downto 0) := x"E8";
    constant ST_SHIFTRC3  : std_logic_vector(7 downto 0) := x"EB";
    constant ST_ROTATELC3 : std_logic_vector(7 downto 0) := x"EE";
    constant ST_ROTATERC3 : std_logic_vector(7 downto 0) := x"F1";
    constant ST_JUMPABS2  : std_logic_vector(7 downto 0) := x"B1";
    constant ST_JUMPREL2  : std_logic_vector(7 downto 0) := x"B3";
    constant ST_JUMPRIMM3 : std_logic_vector(7 downto 0) := x"B6";
    constant ST_JUMPRIMMC3: std_logic_vector(7 downto 0) := x"B9";
    constant ST_JUMPRIMMZ3: std_logic_vector(7 downto 0) := x"BC";
    constant ST_JUMPRIMMO3: std_logic_vector(7 downto 0) := x"BF";
    constant ST_SYSCALL2  : std_logic_vector(7 downto 0) := x"C1";
    constant ST_SUPERSWAP3: std_logic_vector(7 downto 0) := x"C4";
    constant ST_INTERRUPT1: std_logic_vector(7 downto 0) := x"D0";
    constant ST_INTERRUPT2: std_logic_vector(7 downto 0) := x"D1";

    signal pc       : std_logic_vector(15 downto 0) := (others => '0');
    signal ir       : std_logic_vector(15 downto 0) := (others => '0');
    signal imm      : std_logic_vector(15 downto 0) := (others => '0');
    signal imm_fault: std_logic := '0';
    -- USR: bit0 carry, bit1 zero, bit2 overflow
    signal usr      : std_logic_vector(15 downto 0) := (others => '0');
    -- SR0: bit0 illegal, bit1 freeze, bit2 int-enable, bit3 softint,
    --      bit4 supervisor
    signal sr0      : std_logic_vector(4 downto 0) := "10000";
    signal sr1      : std_logic_vector(15 downto 0) := (others => '0');
    signal sr2      : std_logic_vector(15 downto 0) := (others => '0');
    signal sr3      : std_logic_vector(15 downto 0) := (others => '0');

    signal state    : std_logic_vector(7 downto 0);
    signal opcode   : std_logic_vector(5 downto 0);
    signal op1      : std_logic_vector(4 downto 0);
    signal op2      : std_logic_vector(4 downto 0);
    signal reg_a    : std_logic_vector(15 downto 0);
    signal reg_b    : std_logic_vector(15 downto 0);
    signal alu_op   : std_logic_vector(3 downto 0);
    signal alu_res  : std_logic_vector(15 downto 0);
    signal alu_c, alu_z, alu_v : std_logic;

    signal code_vaddr, code_paddr : std_logic_vector(15 downto 0);
    signal code_fault : std_logic;
    signal data_vaddr, data_paddr : std_logic_vector(15 downto 0);
    signal data_fault : std_logic;
    signal mmu_rdata  : std_logic_vector(15 downto 0);
    signal sr_old     : std_logic_vector(15 downto 0);

    signal frozen     : std_logic;
    signal illegal_op : std_logic;
    signal swap_trap  : std_logic;
    signal trap_push  : std_logic;
    signal reg_we     : std_logic;
    signal reg_wdata  : std_logic_vector(15 downto 0);
    signal reg_wreg   : std_logic_vector(4 downto 0);
    signal data_write : std_logic;
    signal entry_write: std_logic;
begin
    opcode <= ir(15 downto 10);
    op1    <= ir(9 downto 5);
    op2    <= ir(4 downto 0);
    frozen <= sr0(1);

    ism_inst : entity work.ism
        port map (
            CLOCK => CLK, RESET_N => RESET_N, IBUS => ir,
            INTERRUPT => INTERRUPT and sr0(2),
            FLAG_CARRY => usr(0), FLAG_ZERO => usr(1),
            FLAG_OVERFLOW => usr(2),
            ALU_ADD => open, ALU_CARRY_IN => open,
            BUS_NOT_SIGNEXTEND_TO_TEMP => open,
            CLOCK_INSTRUCTION_LATCH => open, CLOCK_PC => open,
            EN_DATAADDR_TO_INTERNALBUS => open,
            ENABLE_ADDER_TO_RESULT => open, ENABLE_AND_TO_RESULT => open,
            ENABLE_BUS_TO_ALU => open, ENABLE_CARRY_FROM_ALU => open,
            ENABLE_CARRY_OUT_TO_SHIFT_IN => open,
            ENABLE_CODEBUS_TO_LOGICAL => open,
            ENABLE_DATABUS_TO_LOGICAL => open,
            ENABLE_DOWN_REGADDR_TO_REG => open,
            ENABLE_EXTERNAL_TO_INTERNAL => open,
            ENABLE_GROUND_TO_BUS => open, ENABLE_INSTRUCTION_STATE => open,
            ENABLE_INTERNAL_TO_EXTERNAL => open,
            ENABLE_INVERT_TO_RESULT => open, ENABLE_LOAD_SHIFT => open,
            ENABLE_MMU_PHYS_TO_BUS => open, ENABLE_OR_TO_RESULT => open,
            ENABLE_OVERFLOW_FROM_ALU => open, ENABLE_PC_TO_BUS => open,
            ENABLE_REGISTERS_TO_BUS => open, ENABLE_RESULT_TO_BUS => open,
            ENABLE_SHIFT_OUT_TO_CARRY_IN => open,
            ENABLE_SHIFT_OUT_TO_SHIFT_IN => open,
            ENABLE_SHIFTER_TO_RESULT => open, ENABLE_SUPERREG_READ => open,
            ENABLE_SUPERREG_WRITE => open, ENABLE_USR_FROM_BUS => open,
            ENABLE_USR_TO_BUS => open, ENABLE_ZERO_TO_USR => open,
            LOAD_CARRY_BIT => open, LOAD_DATA_ADDRESS_LATCH => open,
            LOAD_OPERAND => open, LOAD_OVERFLOW_BIT => open,
            LOAD_PC => open, LOAD_RESULT_LATCH => open, LOAD_SHIFT => open,
            LOAD_ZERO_BIT => open, MEM_READ_NOT_WRITE => open,
            MEMREQ => open, READ_MMU => open, SHIFT_LEFT_NOT_RIGHT => open,
            SHIFT_OUT_BIT => open, SREGADDR_FROM_IWORD_NOT_UCODE => open,
            SUPERREG_ADDR_FROM_UCODE => open, SUPERSET => open,
            SUPERSET_NOT_BUS => open, UC_LOAD_FREEZE => open,
            UC_LOAD_ILLEGAL => open, UC_LOAD_INTENABLE => open,
            UC_LOAD_SOFTINT => open, UC_LOAD_SUPERBIT => open,
            WRITE_ENABLE_REGISTERS => open, WRITE_MMU => open,
            WRITE_TO_REGISTERS => open, ENABLE_UP_REGADDR_TO_REG => open,
            ENABLE_TEMP_TO_ALU => open, INCREMENT_PC => open,
            UPDATE_FLAGS => open, CURRENT_STATE_OUT => state,
            INSTRUCTION_OPCODE => open, OPERAND1 => open, OPERAND2 => open);

    regfile_inst : entity work.f00_regfile
        port map (
            CLK => CLK, RESET_N => RESET_N,
            READ_A => op1, READ_B => op2, DATA_A => reg_a, DATA_B => reg_b,
            READ_C => DEBUG_REG_ADDR, DATA_C => DEBUG_REG_DATA,
            WRITE_EN => reg_we, WRITE_REG => reg_wreg,
            WRITE_DATA => reg_wdata);

    alu_op <= x"0" when opcode = "001011" else  -- ADD
              x"1" when opcode = "001100" else  -- SUB
              x"2" when opcode = "100001" else  -- AND
              x"3" when opcode = "100010" else  -- OR
              x"4" when opcode = "100011" else  -- NOT
              x"5" when opcode = "000011" else  -- SHIFTL
              x"6" when opcode = "000100" else  -- SHIFTR
              x"7" when opcode = "100101" else  -- ROTATEL
              x"8" when opcode = "100110" else  -- ROTATER
              x"9" when opcode = "100111" else  -- SHIFTLC
              x"A" when opcode = "101000" else  -- SHIFTRC
              x"B" when opcode = "101001" else  -- ROTATELC
              x"C" when opcode = "101010" else  -- ROTATERC
              x"D";                              -- PASS_A (MOVE)

    alu_inst : entity work.f00_alu
        port map (A => reg_a, B => reg_b, OP => alu_op,
                  CARRY_IN => usr(0), RESULT => alu_res,
                  CARRY => alu_c, ZERO => alu_z, OVERFLOW => alu_v);

    -- MMU: code address is PC, or PC+1 while fetching a LOADIMM word
    code_vaddr <= std_logic_vector(unsigned(pc) + 1)
                  when state = x"40" or state = ST_LOADIMM2 else pc;
    data_vaddr <= reg_b when opcode = "000001" else reg_a;  -- STORE addr in Rb

    mmu_inst : entity work.f00_mmu
        port map (
            CLK => CLK, RESET_N => RESET_N, SUPER_MODE => sr0(4),
            CODE_VADDR => code_vaddr, CODE_PADDR => code_paddr,
            CODE_FAULT => code_fault,
            DATA_VADDR => data_vaddr,
            DATA_WRITE => data_write,
            DATA_PADDR => data_paddr, DATA_FAULT => data_fault,
            ENTRY_INDEX => sr3(8 downto 0),
            -- ENTRY_RDATA shares the MMU translation read
            -- ports (see f00_mmu.vhd): it is sampled only in
            -- SUPERSWAP3/SR4, exactly when entry_write is on,
            -- and no translation is sampled that cycle
            -- (code fault latches in IFETCH2/LOADIMM2, data
            -- fault in LOAD3/STORE3, DMEM_WE is off here
            -- unless trap_push, which bypasses via SR1).
            ENTRY_READ => entry_write,
            ENTRY_WRITE => entry_write,
            ENTRY_WDATA => reg_b, ENTRY_RDATA => mmu_rdata);

    data_write <= '1' when state = ST_STORE3 else '0';
    entry_write <= '1' when state = ST_SUPERSWAP3 and op1 = "00100"
                   and sr0(4) = '1' and frozen = '0' else '0';
    sr_old <= "00000000000" & sr0 when op1 = "00000" else
              sr1 when op1 = "00001" else
              sr2 when op1 = "00010" else
              sr3 when op1 = "00011" else
              mmu_rdata;

    illegal_op <= '0' when opcode = "000000" or opcode = "000001" or
                  opcode = "000010" or opcode = "000011" or
                  opcode = "000100" or opcode = "000101" or
                  opcode = "000110" or opcode = "000111" or
                  opcode = "001000" or opcode = "001001" or
                  opcode = "001010" or opcode = "001011" or
                  opcode = "001100" or opcode = "010000" or
                  opcode = "100000" or opcode = "100001" or
                  opcode = "100010" or opcode = "100011" or
                  opcode = "100101" or opcode = "100110" or
                  opcode = "100111" or opcode = "101000" or
                  opcode = "101001" or opcode = "101010" or
                  opcode = "110000" else '1';

    swap_trap <= '1' when state = ST_SUPERSWAP3 and
                 (sr0(4) = '0' or unsigned(op1) > 4) else '0';

    -- Trap return-PC push to Mem[SR1] (physical, MMU bypassed)
    trap_push <= '1' when frozen = '0' and
                 ((state = ST_IFETCH3 and illegal_op = '1') or
                  state = ST_SYSCALL2 or
                  swap_trap = '1' or
                  (state = ST_LOAD3 and data_fault = '1') or
                  (state = ST_STORE3 and data_fault = '1') or
                  (state = ST_LOADIMM3 and imm_fault = '1'))
                 else '1' when state = ST_INTERRUPT2 else '0';

    IMEM_ADDR <= code_paddr;
    IMEM_EN   <= not code_fault;
    DMEM_ADDR <= sr1 when trap_push = '1' else data_paddr;
    DMEM_DATA_OUT <= std_logic_vector(unsigned(pc) + 1)
                     when state = ST_SYSCALL2 else
                     pc when trap_push = '1' else reg_a;
    DMEM_WE <= '1' when trap_push = '1' or
               (state = ST_STORE3 and data_fault = '0' and frozen = '0')
               else '0';
    DMEM_EN <= '1' when trap_push = '1' or state = ST_LOAD3 or
               state = ST_STORE3 else '0';
    INT_ACK <= '1' when state = ST_INTERRUPT1 else '0';

    -- Register writeback on terminal states
    reg_we <= '1' when frozen = '0' and
              (state = ST_MOVE5 or state = ST_ADD3 or state = ST_SUB3 or
               state = ST_AND3 or state = ST_OR3 or state = ST_NOT3 or
               state = ST_SHIFTL3 or state = ST_SHIFTR3 or
               state = ST_ROTATEL3 or state = ST_ROTATER3 or
               state = ST_SHIFTLC3 or state = ST_SHIFTRC3 or
               state = ST_ROTATELC3 or state = ST_ROTATERC3 or
               (state = ST_LOAD3 and data_fault = '0') or
               (state = ST_LOADIMM3 and imm_fault = '0') or
               (state = ST_SUPERSWAP3 and swap_trap = '0'))
              else '0';
    reg_wreg  <= op1 when state = ST_LOADIMM3 else op2;
    reg_wdata <= DMEM_DATA_IN when state = ST_LOAD3 else
                 imm when state = ST_LOADIMM3 else
                 sr_old when state = ST_SUPERSWAP3 else alu_res;

    DEBUG_PC    <= pc;
    DEBUG_STATE <= state;
    DEBUG_USR   <= usr;
    DEBUG_SR0   <= "00000000000" & sr0;

    process(CLK, RESET_N)
        variable imm10 : signed(15 downto 0);
    begin
        if RESET_N = '0' then
            pc <= (others => '0');
            ir <= (others => '0');
            imm <= (others => '0');
            imm_fault <= '0';
            usr <= (others => '0');
            sr0 <= "10000";  -- supervisor mode at reset
            sr1 <= (others => '0');
            sr2 <= (others => '0');
            sr3 <= (others => '0');
        elsif rising_edge(CLK) then
            imm10 := resize(signed(ir(9 downto 0)), 16);

            if state = ST_IFETCH2 and frozen = '0' then
                if code_fault = '1' then
                    ir <= x"FC00";  -- illegal opcode: trap at IFETCH3
                else
                    ir <= IMEM_DATA;
                end if;
            end if;
            if state = ST_LOADIMM2 and frozen = '0' then
                imm <= IMEM_DATA;
                imm_fault <= code_fault;
            end if;

            if state = ST_INTERRUPT2 then
                -- wake from freeze too; push PC, vector via SR2
                sr1 <= std_logic_vector(unsigned(sr1) + 1);
                sr0(4) <= '1'; sr0(2) <= '0'; sr0(1) <= '0';
                pc <= sr2;
            elsif frozen = '0' then
                case state is
                    when ST_IFETCH3 =>
                        if illegal_op = '1' then
                            sr1 <= std_logic_vector(unsigned(sr1) + 1);
                            sr0(4) <= '1'; sr0(2) <= '0'; sr0(0) <= '1';
                            pc <= sr2;
                        end if;
                    when ST_MOVE5 | ST_JUMPABS2 | ST_JUMPREL2 |
                         ST_JUMPRIMM3 | ST_JUMPRIMMC3 | ST_JUMPRIMMZ3 |
                         ST_JUMPRIMMO3 =>
                        if state = ST_JUMPABS2 then
                            pc <= reg_a;
                        elsif state = ST_JUMPREL2 then
                            pc <= std_logic_vector(signed(pc) + signed(reg_a));
                        elsif state = ST_JUMPRIMM3 or
                              (state = ST_JUMPRIMMC3 and usr(0) = '1') or
                              (state = ST_JUMPRIMMZ3 and usr(1) = '1') or
                              (state = ST_JUMPRIMMO3 and usr(2) = '1') then
                            pc <= std_logic_vector(signed(pc) + imm10);
                        else
                            pc <= std_logic_vector(unsigned(pc) + 1);
                        end if;
                    when ST_LOAD3 | ST_STORE3 =>
                        if data_fault = '1' then
                            sr1 <= std_logic_vector(unsigned(sr1) + 1);
                            sr0(4) <= '1'; sr0(2) <= '0'; sr0(0) <= '1';
                            pc <= sr2;
                        else
                            pc <= std_logic_vector(unsigned(pc) + 1);
                        end if;
                    when ST_LOADIMM3 =>
                        if imm_fault = '1' then
                            sr1 <= std_logic_vector(unsigned(sr1) + 1);
                            sr0(4) <= '1'; sr0(2) <= '0'; sr0(0) <= '1';
                            pc <= sr2;
                        else
                            pc <= std_logic_vector(unsigned(pc) + 2);
                        end if;
                    when ST_ADD3 | ST_SUB3 =>
                        usr <= (15 downto 3 => '0') &
                               alu_v & alu_z & alu_c;
                        pc <= std_logic_vector(unsigned(pc) + 1);
                    when ST_AND3 | ST_OR3 | ST_NOT3 =>
                        usr(1) <= alu_z;
                        pc <= std_logic_vector(unsigned(pc) + 1);
                    when ST_SHIFTL3 | ST_SHIFTR3 | ST_ROTATEL3 |
                         ST_ROTATER3 | ST_SHIFTLC3 | ST_SHIFTRC3 |
                         ST_ROTATELC3 | ST_ROTATERC3 =>
                        usr(0) <= alu_c; usr(1) <= alu_z;
                        pc <= std_logic_vector(unsigned(pc) + 1);
                    when ST_SYSCALL2 =>
                        sr1 <= std_logic_vector(unsigned(sr1) + 1);
                        sr0(4) <= '1'; sr0(3) <= '1';
                        sr0(2) <= '0'; sr0(1) <= '0'; sr0(0) <= '0';
                        pc <= sr2;
                    when ST_SUPERSWAP3 =>
                        if swap_trap = '1' then
                            sr1 <= std_logic_vector(unsigned(sr1) + 1);
                            sr0(4) <= '1'; sr0(2) <= '0'; sr0(0) <= '1';
                            pc <= sr2;
                        else
                            case op1 is
                                when "00000" => sr0 <= reg_b(4 downto 0);
                                when "00001" => sr1 <= reg_b;
                                when "00010" => sr2 <= reg_b;
                                when "00011" => sr3 <= reg_b;
                                when others  => null;  -- SR4 = MMU entry
                            end case;
                            pc <= std_logic_vector(unsigned(pc) + 1);
                        end if;
                    when others =>
                        null;
                end case;
            end if;
        end if;
    end process;
end architecture rtl;
