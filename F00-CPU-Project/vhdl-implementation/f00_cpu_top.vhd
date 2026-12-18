-- f00 CPU top level: complete CPU (f00_cpu core) with Harvard
-- external memory ports and the memory-mapped virtual UART at data
-- physical address 0x7FFF. Portable VHDL, no vendor IP: attach
-- synchronous block RAMs (f00_bram.vhd) or external SRAM to the
-- memory ports. A store to 0x7FFF pulses UART_TX_VALID with the low
-- byte on UART_TX_DATA and does not write data memory; a load from
-- 0x7FFF returns UART_RX_DATA (zero-extended).
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_cpu_top is
    port (
        CLK            : in  std_logic;
        RESET_N        : in  std_logic;
        INTERRUPT      : in  std_logic;
        INT_ACK        : out std_logic;
        -- instruction memory
        IMEM_ADDR      : out std_logic_vector(15 downto 0);
        IMEM_DATA      : in  std_logic_vector(15 downto 0);
        IMEM_EN        : out std_logic;
        -- data memory
        DMEM_ADDR      : out std_logic_vector(15 downto 0);
        DMEM_DATA_IN   : in  std_logic_vector(15 downto 0);
        DMEM_DATA_OUT  : out std_logic_vector(15 downto 0);
        DMEM_WE        : out std_logic;
        DMEM_EN        : out std_logic;
        -- virtual UART at data address 0x7FFF
        UART_TX_DATA   : out std_logic_vector(7 downto 0);
        UART_TX_VALID  : out std_logic;
        UART_RX_DATA   : in  std_logic_vector(7 downto 0);
        -- debug / verification
        DEBUG_PC       : out std_logic_vector(15 downto 0);
        DEBUG_STATE    : out std_logic_vector(7 downto 0);
        DEBUG_USR      : out std_logic_vector(15 downto 0);
        DEBUG_SR0      : out std_logic_vector(15 downto 0);
        DEBUG_REG_ADDR : in  std_logic_vector(4 downto 0);
        DEBUG_REG_DATA : out std_logic_vector(15 downto 0)
    );
end entity f00_cpu_top;

architecture rtl of f00_cpu_top is
    signal cpu_dmem_addr : std_logic_vector(15 downto 0);
    signal cpu_dmem_wdata: std_logic_vector(15 downto 0);
    signal cpu_dmem_we   : std_logic;
    signal uart_sel      : std_logic;
    signal cpu_dmem_rdata: std_logic_vector(15 downto 0);
begin
    core : entity work.f00_cpu
        port map (
            CLK => CLK, RESET_N => RESET_N,
            INTERRUPT => INTERRUPT, INT_ACK => INT_ACK,
            IMEM_ADDR => IMEM_ADDR, IMEM_DATA => IMEM_DATA,
            IMEM_EN => IMEM_EN,
            DMEM_ADDR => cpu_dmem_addr,
            DMEM_DATA_IN => cpu_dmem_rdata,
            DMEM_DATA_OUT => cpu_dmem_wdata,
            DMEM_WE => cpu_dmem_we, DMEM_EN => DMEM_EN,
            DEBUG_PC => DEBUG_PC, DEBUG_STATE => DEBUG_STATE,
            DEBUG_USR => DEBUG_USR, DEBUG_SR0 => DEBUG_SR0,
            DEBUG_REG_ADDR => DEBUG_REG_ADDR,
            DEBUG_REG_DATA => DEBUG_REG_DATA);

    cpu_dmem_rdata <= x"00" & UART_RX_DATA when uart_sel = '1'
                      else DMEM_DATA_IN;
    uart_sel <= '1' when cpu_dmem_addr = x"7FFF" else '0';
    DMEM_ADDR <= cpu_dmem_addr;
    DMEM_DATA_OUT <= cpu_dmem_wdata;
    DMEM_WE <= cpu_dmem_we and not uart_sel;
    UART_TX_DATA <= cpu_dmem_wdata(7 downto 0);
    UART_TX_VALID <= cpu_dmem_we and uart_sel;
end architecture rtl;
