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
        -- entry access via SR3/SR4
        ENTRY_INDEX : in  std_logic_vector(8 downto 0);
        ENTRY_WRITE : in  std_logic;
        ENTRY_WDATA : in  std_logic_vector(15 downto 0);
        ENTRY_RDATA : out std_logic_vector(15 downto 0)
    );
end entity f00_mmu;

architecture rtl of f00_mmu is
    type table_t is array (0 to 255) of std_logic_vector(15 downto 0);
    signal code_table : table_t := (others => (others => '0'));
    signal data_table : table_t := (others => (others => '0'));
    signal code_entry : std_logic_vector(15 downto 0);
    signal data_entry : std_logic_vector(15 downto 0);
begin
    code_entry <= code_table(to_integer(unsigned(CODE_VADDR(15 downto 8))));
    data_entry <= data_table(to_integer(unsigned(DATA_VADDR(15 downto 8))));

    CODE_PADDR <= CODE_VADDR when SUPER_MODE = '1'
                  else code_entry(7 downto 0) & CODE_VADDR(7 downto 0);
    CODE_FAULT <= '1' when SUPER_MODE = '0' and code_entry(15) = '0'
                  else '0';

    DATA_PADDR <= DATA_VADDR when SUPER_MODE = '1'
                  else data_entry(7 downto 0) & DATA_VADDR(7 downto 0);
    DATA_FAULT <= '1' when SUPER_MODE = '0' and
                  (data_entry(15) = '0' or
                   (DATA_WRITE = '1' and data_entry(14) = '0'))
                  else '0';

    ENTRY_RDATA <= code_table(to_integer(unsigned(ENTRY_INDEX(7 downto 0))))
                   when ENTRY_INDEX(8) = '1'
                   else data_table(to_integer(unsigned(ENTRY_INDEX(7 downto 0))));

    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            code_table <= (others => (others => '0'));
            data_table <= (others => (others => '0'));
        elsif rising_edge(CLK) then
            if ENTRY_WRITE = '1' then
                if ENTRY_INDEX(8) = '1' then
                    code_table(to_integer(unsigned(ENTRY_INDEX(7 downto 0))))
                        <= ENTRY_WDATA;
                else
                    data_table(to_integer(unsigned(ENTRY_INDEX(7 downto 0))))
                        <= ENTRY_WDATA;
                end if;
            end if;
        end if;
    end process;
end architecture rtl;
