-- f00 MMU: simplest honest version of the Programmer's Reference
-- design. 512 entries (256 code + 256 data), 256-byte pages:
-- virtual addr[15:8] selects the entry, addr[7:0] is the offset,
-- physical addr = entry[7:0] & addr[7:0]. Supervisor mode bypasses
-- translation entirely. Entry format (defined 18 Dec 2026, the
-- Reference did not specify one):
--   bit 15    valid
--   bit 14    write-enable (data table only; stores fault without it)
--   bits 7..0 physical page number
-- Entries are accessed through SUPERSWAP SR3/SR4: SR3 is the entry
-- index (bit 8 = code table, bits 7..0 = page), SR4 is the entry
-- data. All entries are invalid at reset, so user mode cannot run
-- until supervisor code installs mappings.
--
-- Implementation for the Tang Nano 9K logic budget (24 Dec 2026,
-- measured): with the tables async-reset as one array, Gowin
-- mapped them to registers + muxes in context -- 4100 LUT +
-- 2560 regs of the CPU top's 5191 LUT, the single largest block
-- in the design (logic overflow 11200/8640). Standalone the same
-- MMU inferred SSRAM (389 LUT + 192 SSRAM), so the reset was the
-- poison. First fix: page/perm bits in no-reset distributed RAM,
-- valid bits in separate async-reset 256-bit vectors, ENTRY_RDATA
-- sharing the translation read ports (192 -> 96 SSRAM). Repack5
-- then measured 8841/8640 logic, so the valid vectors go too:
--   * valid is bit 9 of the 10-bit table entry (SSRAM width
--     groups are 4 bits, so 9 -> 10 bits costs no SSRAM);
--   * each table is 16 banks x 16 entries (same SSRAM total:
--     16 banks x (16/16) x ceil(10/4) = 48 per table), so a
--     reset clear walk zeroes one entry index in every bank
--     per clock and finishes in 16 clocks;
--   * while the walk runs, valid reads as 0 (faults and
--     ENTRY_RDATA), so no stale entry is ever usable;
--   * an ENTRY_WRITE during the walk is recorded in a 1-deep
--     pending register and the walk skips that bank entry,
--     so the write survives. One deep is enough for the CPU:
--     the earliest valid entry write is LOADIMM+SUPERSWAP =
--     12 clocks after reset release (6-clock instructions),
--     the walk takes 16 clocks from reset assertion, and
--     entry writes are >= 12 clocks apart, so at most one
--     write can land in the walk. A hypothetical faster
--     writer could lose all but its last in-walk write;
--     ENTRY_RDATA valid also reads 0 until the walk ends.
--   * ENTRY_RDATA shares the code/data translation read ports
--     instead of taking a third read port per table (each extra
--     async read port replicates the SSRAM). ENTRY_RDATA is
--     therefore only meaningful while ENTRY_READ='1', and
--     CODE/DATA translation outputs are not meaningful in that
--     cycle. The CPU asserts ENTRY_READ only in SUPERSWAP3/SR4,
--     where it samples ENTRY_RDATA and neither translation
--     (see f00_cpu.vhd); the RAM read port stealing is
--     invisible architecturally.

-- One 16x10 MMU table bank: simple dual-port distributed
-- RAM (SSRAM). Sixteen of these per table let the reset
-- clear walk zero a whole entry index across all banks in
-- one clock (see f00_mmu header). A banked array signal
-- with a clear loop does not infer RAM in GHDL/Gowin
-- (16 write ports), hence explicit bank entities.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_mmu_bank is
    port (
        CLK    : in  std_logic;
        WR_EN  : in  std_logic;
        WR_IDX : in  std_logic_vector(3 downto 0);
        WR_DATA: in  std_logic_vector(9 downto 0);
        RD_IDX : in  std_logic_vector(3 downto 0);
        RD_DATA: out std_logic_vector(9 downto 0)
    );
end entity f00_mmu_bank;

architecture rtl of f00_mmu_bank is
    type bank_t is array (0 to 15)
        of std_logic_vector(9 downto 0);
    attribute syn_ramstyle : string;
    signal mem : bank_t := (others => (others => '0'));
    attribute syn_ramstyle of mem : signal is
        "distributed_ram";
begin
    RD_DATA <= mem(to_integer(unsigned(RD_IDX)));
    process(CLK)
    begin
        if rising_edge(CLK) then
            if WR_EN = '1' then
                mem(to_integer(unsigned(WR_IDX))) <= WR_DATA;
            end if;
        end if;
    end process;
end architecture rtl;

library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_mmu is
    port (
        CLK         : in  std_logic;
        RESET_N     : in  std_logic;
        SUPER_MODE  : in  std_logic;
        -- code translation
        CODE_VADDR  : in  std_logic_vector(15 downto 0);
        CODE_PADDR  : out std_logic_vector(15 downto 0);
        CODE_FAULT  : out std_logic;
        -- data translation
        DATA_VADDR  : in  std_logic_vector(15 downto 0);
        DATA_WRITE  : in  std_logic;
        DATA_PADDR  : out std_logic_vector(15 downto 0);
        DATA_FAULT  : out std_logic;
        -- entry access via SR3/SR4. ENTRY_RDATA is valid only
        -- while ENTRY_READ='1' (shared read ports, see header);
        -- ENTRY_WRITE writes on the clock edge as before, so a
        -- simultaneous read returns the old entry (swap).
        ENTRY_INDEX : in  std_logic_vector(8 downto 0);
        ENTRY_READ  : in  std_logic;
        ENTRY_WRITE : in  std_logic;
        ENTRY_WDATA : in  std_logic_vector(15 downto 0);
        ENTRY_RDATA : out std_logic_vector(15 downto 0)
    );
end entity f00_mmu;

architecture rtl of f00_mmu is
    -- stored entry: bit 9 = valid, bit 8 = write-enable,
    -- bits 7..0 = page. Entry bits 13..8 read as zero (only
    -- 15, 14, 7..0 are defined). Banked 16x16 for the
    -- 16-clock reset clear walk (see header).
    type bank_out_t is array (0 to 15)
        of std_logic_vector(9 downto 0);
    signal code_bank_out : bank_out_t;
    signal data_bank_out : bank_out_t;
    signal code_bank_we  : std_logic_vector(15 downto 0);
    signal data_bank_we  : std_logic_vector(15 downto 0);
    -- shared bank write port: entry write, or clear walk
    signal bank_wr_idx   : std_logic_vector(3 downto 0);
    signal bank_wr_data  : std_logic_vector(9 downto 0);

    -- reset clear walk state (see header)
    signal clearing_r : std_logic := '1';
    signal clear_idx  : natural range 0 to 15 := 0;
    signal reset_prev_r : std_logic := '0';
    signal pend_valid_r : std_logic := '0';
    signal pend_code_r  : std_logic := '0';
    signal pend_idx_r   : std_logic_vector(7 downto 0) :=
        (others => '0');

    -- read-port addresses: translation normally, entry index
    -- while ENTRY_READ (only the selected table's port is
    -- stolen; the other keeps translating, harmlessly)
    signal code_rd_idx : std_logic_vector(7 downto 0);
    signal data_rd_idx : std_logic_vector(7 downto 0);
    signal code_entry  : std_logic_vector(9 downto 0);
    signal data_entry  : std_logic_vector(9 downto 0);
    signal code_v      : std_logic;
    signal data_v      : std_logic;
begin
    code_rd_idx <= ENTRY_INDEX(7 downto 0)
                   when ENTRY_READ = '1' and
                        ENTRY_INDEX(8) = '1'
                   else CODE_VADDR(15 downto 8);
    data_rd_idx <= ENTRY_INDEX(7 downto 0)
                   when ENTRY_READ = '1' and
                        ENTRY_INDEX(8) = '0'
                   else DATA_VADDR(15 downto 8);

    gen_code_banks : for b in 0 to 15 generate
        bank : entity work.f00_mmu_bank
            port map (
                CLK => CLK, WR_EN => code_bank_we(b),
                WR_IDX => bank_wr_idx,
                WR_DATA => bank_wr_data,
                RD_IDX => code_rd_idx(3 downto 0),
                RD_DATA => code_bank_out(b));
    end generate gen_code_banks;
    gen_data_banks : for b in 0 to 15 generate
        bank : entity work.f00_mmu_bank
            port map (
                CLK => CLK, WR_EN => data_bank_we(b),
                WR_IDX => bank_wr_idx,
                WR_DATA => bank_wr_data,
                RD_IDX => data_rd_idx(3 downto 0),
                RD_DATA => data_bank_out(b));
    end generate gen_data_banks;

    code_entry <= code_bank_out(
        to_integer(unsigned(code_rd_idx(7 downto 4))));
    data_entry <= data_bank_out(
        to_integer(unsigned(data_rd_idx(7 downto 4))));
    -- valid forced 0 while the reset clear walk runs
    code_v <= code_entry(9) and not clearing_r;
    data_v <= data_entry(9) and not clearing_r;

    CODE_PADDR <= CODE_VADDR when SUPER_MODE = '1'
                  else code_entry(7 downto 0) & CODE_VADDR(7 downto 0);
    CODE_FAULT <= '1' when SUPER_MODE = '0' and code_v = '0'
                  else '0';

    DATA_PADDR <= DATA_VADDR when SUPER_MODE = '1'
                  else data_entry(7 downto 0) & DATA_VADDR(7 downto 0);
    DATA_FAULT <= '1' when SUPER_MODE = '0' and
                  (data_v = '0' or
                   (DATA_WRITE = '1' and data_entry(8) = '0'))
                  else '0';

    ENTRY_RDATA <= (code_v & code_entry(8) & "000000" &
                    code_entry(7 downto 0))
                   when ENTRY_INDEX(8) = '1' else
                   (data_v & data_entry(8) & "000000" &
                    data_entry(7 downto 0));

    -- Bank write decode. The walk pauses for an ENTRY_WRITE
    -- cycle (shared write address/data), and skips the
    -- pending entry's bank when it reaches its index, so
    -- an in-walk write survives (see header).
    bank_wr_idx <= ENTRY_INDEX(3 downto 0)
                   when ENTRY_WRITE = '1'
                   else std_logic_vector(
                       to_unsigned(clear_idx, 4));
    bank_wr_data <= ENTRY_WDATA(15) & ENTRY_WDATA(14) &
                    ENTRY_WDATA(7 downto 0)
                    when ENTRY_WRITE = '1'
                    else (others => '0');
    gen_we : for b in 0 to 15 generate
        code_bank_we(b) <= '1' when
            (ENTRY_WRITE = '1' and ENTRY_INDEX(8) = '1' and
             to_integer(unsigned(
                 ENTRY_INDEX(7 downto 4))) = b) or
            (clearing_r = '1' and ENTRY_WRITE = '0' and
             not (pend_valid_r = '1' and pend_code_r = '1' and
                  to_integer(unsigned(
                      pend_idx_r(7 downto 4))) = b and
                  to_integer(unsigned(
                      pend_idx_r(3 downto 0))) = clear_idx))
            else '0';
        data_bank_we(b) <= '1' when
            (ENTRY_WRITE = '1' and ENTRY_INDEX(8) = '0' and
             to_integer(unsigned(
                 ENTRY_INDEX(7 downto 4))) = b) or
            (clearing_r = '1' and ENTRY_WRITE = '0' and
             not (pend_valid_r = '1' and pend_code_r = '0' and
                  to_integer(unsigned(
                      pend_idx_r(7 downto 4))) = b and
                  to_integer(unsigned(
                      pend_idx_r(3 downto 0))) = clear_idx))
            else '0';
    end generate gen_we;

    -- Clear walk control: starts on the falling edge of
    -- RESET_N (sampled synchronously; it also runs once
    -- from configuration via the declaration init) and
    -- advances every clock, reset held or not, pausing for
    -- an ENTRY_WRITE cycle. 16 clocks, +1 per in-walk write.
    process(CLK)
    begin
        if rising_edge(CLK) then
            reset_prev_r <= RESET_N;
            if RESET_N = '0' and reset_prev_r = '1' then
                clearing_r <= '1';
                clear_idx <= 0;
                pend_valid_r <= '0';
            elsif clearing_r = '1' and ENTRY_WRITE = '0' then
                if clear_idx = 15 then
                    clearing_r <= '0';
                    clear_idx <= 0;
                    pend_valid_r <= '0';
                else
                    clear_idx <= clear_idx + 1;
                end if;
            end if;
            if ENTRY_WRITE = '1' and clearing_r = '1' then
                pend_valid_r <= '1';
                pend_code_r <= ENTRY_INDEX(8);
                pend_idx_r <= ENTRY_INDEX(7 downto 0);
            end if;
        end if;
    end process;
end architecture rtl;
