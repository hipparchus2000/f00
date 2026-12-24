-- f00 PSRAM window adapter for the Tang Nano 9K.
--
-- Contract: physical 0x8000..0xBFFF is a 16K-word window into the
-- board's 64 Mbit (8 MB) PSRAM, banked by the BANK register at
-- 0x7FF8 (256 banks x 16K words x 2 bytes = 8 MB, little-endian
-- words). The SoC wrapper decodes the window, forms the 22-bit
-- word address (bank & offset), stalls the CPU clock while a
-- transaction runs (the CPU has no wait-state input; see
-- f00_tang_top.vhd), and pulses REQ here. DONE pulses with RDATA
-- valid for reads; writes complete on DONE too. Instruction fetch
-- from the window is not supported (matching the simulator).
--
-- What the memory actually is: the GW1NR-9 package contains a
-- die-stacked PSRAM (Winbond W955D8MBYA-class HyperRAM: two 4 MB
-- dies, 8-bit DDR interface per die -- CK/CK#, CS#, RWDS, DQ[7:0]).
-- It is NOT wired to package pins: the O_psram_*/IO_psram_* ports
-- below connect inside the package and take no pin constraints.
-- Gowin's intended route is their "PSRAM Memory Interface HS" IP
-- (IPUG943): generate it in the Gowin IDE (Tools -> IP Core
-- Generator), two channels of 32 Mbit, memory clock 50..160 MHz
-- (81 MHz = 27x3 here), user logic clocked by the IP's clk_out
-- (memory_clk/2), cmd/cmd_en/addr/wr_data/data_mask in,
-- rd_data/rd_data_valid/init_calib out. Sources checked for this
-- design are listed in tang/README.md.
--
-- Two architectures:
--   behavioural -- a small synchronous RAM (f00_dp_ram16, so
--     explicit DPB blocks when USE_GOWIN_PRIMITIVES is true:
--     BEHAV_WORDS/1024 blocks, 8 at the 8192 default -- a
--     synthesis-trial configuration only, never the board)
--     behind the same req/done handshake, completing in
--     2 clocks. This is what the testbenches verify (window decode, banking, CPU stall) and
--     what GHDL synthesis shape-checks. It is NOT the full 8 MB:
--     BEHAV_WORDS words indexed by bank[1:0] & offset[10:0] by
--     default, so banks alias every 4 and offsets every 2048 words.
--     Never build this architecture for the board: the physical
--     ports would be unconnected top-level pins.
--   gowin_ip -- adapter FSM to the generated Gowin IP, crossing
--     from the 27 MHz system clock to the IP user clock with
--     toggle synchronisers. UNVERIFIED: the component declaration
--     below is written from the IP user-guide signal list, but the
--     generated entity name, port widths and burst/mask semantics
--     depend on the IP configuration chosen in the IDE and have
--     not been checked against a generated core or real hardware.
--     Expect to adjust the declaration and the burst handling at
--     bring-up (see tang/README.md checklist). It is deliberately
--     not claimed to work as-is.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_psram is
    generic (
        BEHAV_WORDS : natural := 8192;  -- behavioural arch only
        -- behavioural arch only: explicit Gowin DPB RAM
        USE_GOWIN_PRIMITIVES : boolean := false
    );
    port (
        CLK       : in  std_logic;  -- system clock (27 MHz)
        RESET_N   : in  std_logic;
        -- window transaction interface (SoC side)
        REQ       : in  std_logic;  -- pulse while BUSY='0'
        WE        : in  std_logic;
        ADDR      : in  std_logic_vector(21 downto 0);  -- word addr
        WDATA     : in  std_logic_vector(15 downto 0);
        RDATA     : out std_logic_vector(15 downto 0);
        BUSY      : out std_logic;
        DONE      : out std_logic;  -- pulse, RDATA valid
        INIT_DONE : out std_logic;
        -- Gowin IP clocks (gowin_ip architecture only)
        MEM_CLK   : in  std_logic;  -- 81 MHz to the IP
        PLL_LOCK  : in  std_logic;
        -- in-package PSRAM interface (no pin constraints)
        O_psram_ck      : out std_logic_vector(1 downto 0);
        O_psram_ck_n    : out std_logic_vector(1 downto 0);
        O_psram_cs_n    : out std_logic_vector(1 downto 0);
        O_psram_reset_n : out std_logic_vector(1 downto 0);
        IO_psram_dq     : inout std_logic_vector(15 downto 0);
        IO_psram_rwds   : inout std_logic_vector(1 downto 0)
    );
end entity f00_psram;

----------------------------------------------------------------------
-- Behavioural architecture: handshake + small RAM (simulation and
-- synthesis shape check only; see header for aliasing).
----------------------------------------------------------------------
architecture behavioural of f00_psram is
    signal busy_r, done_r : std_logic := '0';
    signal addr_r : std_logic_vector(21 downto 0) := (others => '0');
    signal we_r : std_logic := '0';
    signal wdata_r : std_logic_vector(15 downto 0) := (others => '0');

    function index_of(a : std_logic_vector(21 downto 0))
        return natural is
        variable idx : natural;
    begin
        -- bank low bits in the high index bits so bank switching
        -- is observable in tests despite the small RAM
        idx := to_integer(unsigned(a(15 downto 14)) &
                          unsigned(a(10 downto 0)));
        return idx mod BEHAV_WORDS;
    end function;

    signal idx_r : natural range 0 to BEHAV_WORDS - 1 := 0;
    signal ram_we : std_logic := '0';
    signal ram_rdata : std_logic_vector(15 downto 0) :=
        (others => '0');
begin
    idx_r <= index_of(addr_r);
    -- The write lands on the edge that ends the busy cycle,
    -- exactly as the old array write did; port A reads the
    -- same index throughout, so ram_rdata is the addressed
    -- word during the DONE cycle and holds while addr_r does.
    ram_we <= busy_r and we_r;
    RDATA <= ram_rdata;
    ram : entity work.f00_dp_ram16
        generic map (
            DEPTH => BEHAV_WORDS, INIT_VALUE => x"0000",
            USE_GOWIN_PRIMITIVES => USE_GOWIN_PRIMITIVES)
        port map (
            CLK => CLK,
            A_ADDR => idx_r, A_RDATA => ram_rdata,
            B_ADDR => idx_r, B_WDATA => wdata_r,
            B_WE => ram_we, B_RDATA => open);
    BUSY <= busy_r;
    DONE <= done_r;
    INIT_DONE <= '1';
    O_psram_ck <= (others => '0');
    O_psram_ck_n <= (others => '1');
    O_psram_cs_n <= (others => '1');
    O_psram_reset_n <= (others => '0');
    IO_psram_dq <= (others => 'Z');
    IO_psram_rwds <= (others => 'Z');

    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            busy_r <= '0';
            done_r <= '0';
        elsif rising_edge(CLK) then
            done_r <= '0';
            if busy_r = '0' then
                if REQ = '1' then
                    addr_r <= ADDR;
                    we_r <= WE;
                    wdata_r <= WDATA;
                    busy_r <= '1';
                end if;
            else
                -- write/read itself is via the RAM above
                busy_r <= '0';
                done_r <= '1';
            end if;
        end if;
    end process;
end architecture behavioural;

----------------------------------------------------------------------
-- Gowin IP architecture: UNVERIFIED adapter skeleton (see header).
-- The generated IP entity must be added to the Gowin project and
-- this declaration reconciled with it before use.
----------------------------------------------------------------------
architecture gowin_ip of f00_psram is
    -- Declaration transcribed from the PSRAM Memory Interface HS
    -- user guide signal list (dual-channel configuration).
    -- UNVERIFIED against a generated core.
    component psram_memory_interface_hs is
        port (
            memory_clk    : in  std_logic;
            pll_lock      : in  std_logic;
            rst_n         : in  std_logic;
            O_psram_ck    : out std_logic_vector(1 downto 0);
            O_psram_ck_n  : out std_logic_vector(1 downto 0);
            O_psram_cs_n  : out std_logic_vector(1 downto 0);
            O_psram_reset_n : out std_logic_vector(1 downto 0);
            IO_psram_dq   : inout std_logic_vector(15 downto 0);
            IO_psram_rwds : inout std_logic_vector(1 downto 0);
            addr          : in  std_logic_vector(20 downto 0);
            cmd           : in  std_logic;  -- 1=write, 0=read
            cmd_en        : in  std_logic;
            wr_data       : in  std_logic_vector(31 downto 0);
            data_mask     : in  std_logic_vector(3 downto 0);
            rd_data       : out std_logic_vector(31 downto 0);
            rd_data_valid : out std_logic;
            clk_out       : out std_logic;
            init_calib    : out std_logic
        );
    end component;

    signal ip_clk_out, ip_init_calib : std_logic;
    signal ip_rd_data : std_logic_vector(31 downto 0);
    signal ip_rd_valid : std_logic;
    signal ip_addr : std_logic_vector(20 downto 0) :=
        (others => '0');
    signal ip_cmd, ip_cmd_en : std_logic := '0';
    signal ip_wr_data : std_logic_vector(31 downto 0) :=
        (others => '0');
    signal ip_mask : std_logic_vector(3 downto 0) := (others => '0');

    -- Clock-domain crossing by toggle handshake. Request payload
    -- registers are written in the system domain and held stable
    -- until the IP domain acknowledges, and vice versa for RDATA.
    signal req_toggle : std_logic := '0';   -- system domain
    signal req_sync : std_logic_vector(2 downto 0) := (others => '0');
    signal ack_toggle : std_logic := '0';   -- IP domain
    signal ack_sync : std_logic_vector(2 downto 0) := (others => '0');
    signal ack_seen : std_logic := '0';
    signal req_seen : std_logic := '0';
    signal busy_r, done_r : std_logic := '0';
    signal p_addr : std_logic_vector(21 downto 0) := (others => '0');
    signal p_we : std_logic := '0';
    signal p_wdata : std_logic_vector(15 downto 0) := (others => '0');
    signal ip_rdata_hold : std_logic_vector(15 downto 0) :=
        (others => '0');
    type ip_state_t is (IP_IDLE, IP_ISSUE, IP_WAIT);
    signal ip_state : ip_state_t := IP_IDLE;
begin
    BUSY <= busy_r;
    DONE <= done_r;
    INIT_DONE <= ip_init_calib;

    ip : psram_memory_interface_hs
        port map (
            memory_clk => MEM_CLK,
            pll_lock => PLL_LOCK,
            rst_n => RESET_N,
            O_psram_ck => O_psram_ck,
            O_psram_ck_n => O_psram_ck_n,
            O_psram_cs_n => O_psram_cs_n,
            O_psram_reset_n => O_psram_reset_n,
            IO_psram_dq => IO_psram_dq,
            IO_psram_rwds => IO_psram_rwds,
            addr => ip_addr,
            cmd => ip_cmd,
            cmd_en => ip_cmd_en,
            wr_data => ip_wr_data,
            data_mask => ip_mask,
            rd_data => ip_rd_data,
            rd_data_valid => ip_rd_valid,
            clk_out => ip_clk_out,
            init_calib => ip_init_calib);

    -- system domain: accept request, wait for ack toggle
    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            busy_r <= '0';
            done_r <= '0';
            req_toggle <= '0';
            ack_sync <= (others => '0');
            ack_seen <= '0';
            RDATA <= (others => '0');
        elsif rising_edge(CLK) then
            done_r <= '0';
            ack_sync <= ack_sync(1 downto 0) & ack_toggle;
            if busy_r = '0' then
                if REQ = '1' then
                    p_addr <= ADDR;
                    p_we <= WE;
                    p_wdata <= WDATA;
                    req_toggle <= not req_toggle;
                    busy_r <= '1';
                end if;
            elsif ack_sync(2) /= ack_seen then
                ack_seen <= ack_sync(2);
                RDATA <= ip_rdata_hold;
                busy_r <= '0';
                done_r <= '1';
            end if;
        end if;
    end process;

    -- IP user-clock domain: issue one burst, capture the word.
    -- UNVERIFIED burst/mask semantics: this assumes addr is a
    -- 32-bit-word burst base, wr_data/data_mask apply to the first
    -- word of the burst, and masking the unwanted half-word makes
    -- a 16-bit write safe. Check against IPUG943 for the burst
    -- length actually configured; a read-modify-write of the full
    -- burst may be required instead.
    process(ip_clk_out, RESET_N)
    begin
        if RESET_N = '0' then
            ip_state <= IP_IDLE;
            ip_cmd_en <= '0';
            ack_toggle <= '0';
            req_sync <= (others => '0');
            req_seen <= '0';
        elsif rising_edge(ip_clk_out) then
            ip_cmd_en <= '0';
            req_sync <= req_sync(1 downto 0) & req_toggle;
            case ip_state is
                when IP_IDLE =>
                    if req_sync(2) /= req_seen and
                       ip_init_calib = '1' then
                        req_seen <= req_sync(2);
                        -- channel/word mapping UNVERIFIED:
                        -- 22-bit word address -> 21-bit IP address
                        ip_addr <= p_addr(21 downto 1);
                        ip_cmd <= p_we;
                        if p_addr(0) = '0' then
                            ip_wr_data <= x"0000" & p_wdata;
                            ip_mask <= "1100";
                        else
                            ip_wr_data <= p_wdata & x"0000";
                            ip_mask <= "0011";
                        end if;
                        ip_state <= IP_ISSUE;
                    end if;
                when IP_ISSUE =>
                    ip_cmd_en <= '1';
                    if p_we = '1' then
                        -- write completion timing UNVERIFIED
                        ack_toggle <= not ack_toggle;
                        ip_state <= IP_IDLE;
                    else
                        ip_state <= IP_WAIT;
                    end if;
                when IP_WAIT =>
                    if ip_rd_valid = '1' then
                        if p_addr(0) = '0' then
                            ip_rdata_hold <= ip_rd_data(15 downto 0);
                        else
                            ip_rdata_hold <= ip_rd_data(31 downto 16);
                        end if;
                        ack_toggle <= not ack_toggle;
                        ip_state <= IP_IDLE;
                    end if;
            end case;
        end if;
    end process;
end architecture gowin_ip;
