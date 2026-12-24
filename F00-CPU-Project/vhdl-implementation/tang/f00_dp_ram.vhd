-- f00 dual-port RAM wrapper for the Tang Nano 9K (GW1NR-9).
--
-- Why this exists: Gowin synthesis inference would not map any
-- of the Tang design's true-dual-port RAMs (two synchronous
-- read ports + one write port on port B) to BSRAM -- the
-- 8960x16 framebuffer, its byte-lane and depth-half splits and
-- a 1024x16 chunk array all fell back to tens/hundreds of
-- thousands of DFFs, as did a 500x16 cell-RAM lane. So the
-- board build instantiates the BSRAM primitive explicitly:
-- one Gowin DPB (true dual port, 16Kbit) per 1024x16 chunk,
-- per UG285 (Gowin BSRAM & SSRAM User Guide), with a
-- registered chunk select alongside the synchronous read
-- data. Simulation uses the behavioural branch of the same
-- entity, so testbenches need no vendor library and the
-- semantics below are identical in both branches except for
-- the same-address collision caveat.
--
-- Contract (both branches):
--   * DEPTH words x 16 bits, addresses 0..DEPTH-1.
--   * Port A: synchronous read, optional write (A_WE,
--     default off; used by the video clear FSM to write
--     two cells per clock, 24 Dec 2026). Port B:
--     synchronous read + write (B_WE). Read data is valid
--     the cycle after the
--     address is presented (1-cycle latency), every cycle,
--     no enables.
--   * A write and a read of the same address in the same
--     cycle return the OLD word in simulation (read-old).
--     On hardware the DPB is in normal write mode
--     (WRITE_MODE="00", not write-through), which is the
--     closest primitive mode, but UG285 states that
--     simultaneous read and write of the same address is
--     "not allowed" in dual-port mode, so the vendor does
--     not guarantee read-old there. Call sites are audited
--     for this (see tang/README.md): the only collisions
--     possible are display scanout vs a write (one cell /
--     pixel glitch, corrected next frame), CPU fetch vs a
--     store to the fetch address (the fetched word is
--     re-read before it is latched, so the collision-cycle
--     data is discarded), and the video queue, whose depth
--     was widened to 512 so head and tail cannot collide
--     while an entry is being popped.
--   * Initial contents, at configuration (not reset):
--     INIT_BOOT=false fills every word with INIT_VALUE;
--     INIT_BOOT=true loads the sparse DOS boot image from
--     the generated f00_boot_init package (words not listed
--     are zero; entries at or above DEPTH are dropped, so a
--     smaller DEPTH truncates the image). INIT_VALUE is
--     ignored when INIT_BOOT is true.
--
-- DPB configuration (UG285 section 3.1): BIT_WIDTH_0/1=16
-- (1024 deep), READ_MODE0/1='0' bypass (address registered
-- in the block, output register bypassed = 1-cycle read),
-- WRITE_MODE0/1="00" normal, BLK_SEL_0/1="000" with
-- BLKSELA/B tied to "000" (chunking is done here, not by
-- block-select cascading), RESET_MODE="SYNC" with RESETA/B
-- tied low (contents and outputs are never reset), CEA/B
-- and OCEA/B tied high. The 14-bit primitive address is the
-- 10-bit chunk-local address shifted left 4 (ADA/ADB =
-- local & "0000"), as UG285's width/address table requires.
--
-- INIT_RAM_00..3F mapping: each is 256 bits of the block's
-- 16Kbit space in bit-address order, INIT_RAM_00 holding
-- bit addresses 0..255 with bit address 0 in the least
-- significant bit (UG285 block-initialisation formula:
-- INIT_RAM_y covers bit addresses y*256..(y+1)*256-1).
-- At 16-bit width that means INIT_RAM_r of chunk c holds
-- words c*1024 + r*16 .. c*1024 + r*16 + 15, word k of the
-- row in bits 16k+15..16k. init_row() below builds exactly
-- that from INIT_VALUE / the boot package, so there is no
-- second generated copy of the boot image to drift.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use work.f00_boot_init.all;

entity f00_dp_ram16 is
    generic (
        DEPTH                : natural := 1024;
        INIT_VALUE           : std_logic_vector(15 downto 0) :=
            (others => '0');
        INIT_BOOT            : boolean := false;
        USE_GOWIN_PRIMITIVES : boolean := false
    );
    port (
        CLK     : in  std_logic;
        A_ADDR  : in  natural range 0 to DEPTH - 1;
        A_WDATA : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        A_WE    : in  std_logic := '0';
        A_RDATA : out std_logic_vector(15 downto 0);
        B_ADDR  : in  natural range 0 to DEPTH - 1;
        B_WDATA : in  std_logic_vector(15 downto 0);
        B_WE    : in  std_logic;
        B_RDATA : out std_logic_vector(15 downto 0)
    );
end entity f00_dp_ram16;

architecture rtl of f00_dp_ram16 is
    constant CHUNK_WORDS : natural := 1024;  -- one DPB at x16
    constant NCHUNK : natural :=
        (DEPTH + CHUNK_WORDS - 1) / CHUNK_WORDS;

    signal a_rdata_i : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal b_rdata_i : std_logic_vector(15 downto 0) :=
        (others => '0');

    -- INIT_RAM row r of chunk c: words c*1024+r*16 .. +15,
    -- word k in bits 16k+15..16k (see header). Built by
    -- scanning the sparse boot list once per row rather
    -- than once per word.
    function init_row(chunk : natural; row : natural)
        return bit_vector is
        variable r    : bit_vector(255 downto 0) :=
            (others => '0');
        variable base : natural := chunk * CHUNK_WORDS +
                                   row * 16;
        variable w    : std_logic_vector(15 downto 0);
    begin
        if INIT_BOOT then
            for i in F00_BOOT_INIT_WORDS'range loop
                if F00_BOOT_INIT_WORDS(i).addr >= base and
                   F00_BOOT_INIT_WORDS(i).addr < base + 16 then
                    w := F00_BOOT_INIT_WORDS(i).data;
                    for b in 0 to 15 loop
                        r((F00_BOOT_INIT_WORDS(i).addr - base)
                          * 16 + b) := to_bit(w(b));
                    end loop;
                end if;
            end loop;
        else
            for k in 0 to 15 loop
                for b in 0 to 15 loop
                    r(k * 16 + b) := to_bit(INIT_VALUE(b));
                end loop;
            end loop;
        end if;
        return r;
    end function;
begin
    A_RDATA <= a_rdata_i;
    B_RDATA <= b_rdata_i;

    ----------------------------------------------------------------
    -- Behavioural branch: simulation (and any non-Gowin
    -- synthesis shape check). Read-old on a same-address
    -- write falls out of signal semantics: the reads below
    -- see mem before this edge's write is applied.
    ----------------------------------------------------------------
    gen_behav : if not USE_GOWIN_PRIMITIVES generate
        type mem_t is array (0 to DEPTH - 1)
            of std_logic_vector(15 downto 0);
        function init_mem return mem_t is
            variable m : mem_t;
        begin
            if INIT_BOOT then
                m := (others => (others => '0'));
                for i in F00_BOOT_INIT_WORDS'range loop
                    if F00_BOOT_INIT_WORDS(i).addr < DEPTH then
                        m(F00_BOOT_INIT_WORDS(i).addr) :=
                            F00_BOOT_INIT_WORDS(i).data;
                    end if;
                end loop;
            else
                m := (others => INIT_VALUE);
            end if;
            return m;
        end function;
        signal mem : mem_t := init_mem;
    begin
        process(CLK)
        begin
            if rising_edge(CLK) then
                if B_WE = '1' then
                    mem(B_ADDR) <= B_WDATA;
                end if;
                if A_WE = '1' then
                    mem(A_ADDR) <= A_WDATA;
                end if;
                a_rdata_i <= mem(A_ADDR);
                b_rdata_i <= mem(B_ADDR);
            end if;
        end process;
    end generate gen_behav;

    ----------------------------------------------------------------
    -- Gowin branch: one explicit DPB per 1024-word chunk.
    -- Every chunk sees the chunk-local address; only the
    -- addressed chunk gets B_WE, and the chunk selects are
    -- registered with the read data so latency is unchanged.
    ----------------------------------------------------------------
    gen_gowin : if USE_GOWIN_PRIMITIVES generate
        -- Declaration per UG285 section 3.1 (VHDL instantiation
        -- example); bound by GowinSynthesis to the primitive.
        component DPB is
            generic (
                BIT_WIDTH_0 : integer := 16;
                BIT_WIDTH_1 : integer := 16;
                READ_MODE0  : bit := '0';
                READ_MODE1  : bit := '0';
                WRITE_MODE0 : bit_vector := "00";
                WRITE_MODE1 : bit_vector := "00";
                BLK_SEL_0   : bit_vector := "000";
                BLK_SEL_1   : bit_vector := "000";
                RESET_MODE  : string := "SYNC";
                INIT_RAM_00 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_01 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_02 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_03 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_04 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_05 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_06 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_07 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_08 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_09 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_0A : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_0B : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_0C : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_0D : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_0E : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_0F : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_10 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_11 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_12 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_13 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_14 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_15 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_16 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_17 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_18 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_19 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_1A : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_1B : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_1C : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_1D : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_1E : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_1F : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_20 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_21 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_22 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_23 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_24 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_25 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_26 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_27 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_28 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_29 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_2A : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_2B : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_2C : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_2D : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_2E : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_2F : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_30 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_31 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_32 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_33 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_34 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_35 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_36 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_37 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_38 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_39 : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_3A : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_3B : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_3C : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_3D : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_3E : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000";
                INIT_RAM_3F : bit_vector := X"0000000000000000000000000000000000000000000000000000000000000000"
            );
            port (
                DOA, DOB : out std_logic_vector(15 downto 0);
                CLKA, CLKB, CEA, CEB, OCEA, OCEB,
                RESETA, RESETB, WREA, WREB : in std_logic;
                ADA, ADB   : in std_logic_vector(13 downto 0);
                BLKSELA    : in std_logic_vector(2 downto 0);
                BLKSELB    : in std_logic_vector(2 downto 0);
                DIA, DIB   : in std_logic_vector(15 downto 0)
            );
        end component;

        type chunk_data_t is array (0 to NCHUNK - 1)
            of std_logic_vector(15 downto 0);
        signal a_chunk_data : chunk_data_t :=
            (others => (others => '0'));
        signal b_chunk_data : chunk_data_t :=
            (others => (others => '0'));
        signal b_we_chunk : std_logic_vector(NCHUNK - 1 downto 0);
        signal a_we_chunk : std_logic_vector(NCHUNK - 1 downto 0);
        signal a_sel_r : natural range 0 to NCHUNK - 1 := 0;
        signal b_sel_r : natural range 0 to NCHUNK - 1 := 0;
    begin
        a_rdata_i <= a_chunk_data(a_sel_r);
        b_rdata_i <= b_chunk_data(b_sel_r);

        -- chunk selects, registered alongside the DPB read data
        process(CLK)
        begin
            if rising_edge(CLK) then
                if A_ADDR / CHUNK_WORDS < NCHUNK then
                    a_sel_r <= A_ADDR / CHUNK_WORDS;
                else
                    a_sel_r <= 0;
                end if;
                if B_ADDR / CHUNK_WORDS < NCHUNK then
                    b_sel_r <= B_ADDR / CHUNK_WORDS;
                else
                    b_sel_r <= 0;
                end if;
            end if;
        end process;

        gen_chunks : for i in 0 to NCHUNK - 1 generate
            b_we_chunk(i) <= B_WE when
                B_ADDR / CHUNK_WORDS = i else '0';
            a_we_chunk(i) <= A_WE when
                A_ADDR / CHUNK_WORDS = i else '0';
            u_dpb : DPB
                generic map (
                    BIT_WIDTH_0 => 16, BIT_WIDTH_1 => 16,
                    READ_MODE0 => '0', READ_MODE1 => '0',
                    WRITE_MODE0 => "00", WRITE_MODE1 => "00",
                    BLK_SEL_0 => "000", BLK_SEL_1 => "000",
                    RESET_MODE => "SYNC",
                    INIT_RAM_00 => init_row(i, 0),
                    INIT_RAM_01 => init_row(i, 1),
                    INIT_RAM_02 => init_row(i, 2),
                    INIT_RAM_03 => init_row(i, 3),
                    INIT_RAM_04 => init_row(i, 4),
                    INIT_RAM_05 => init_row(i, 5),
                    INIT_RAM_06 => init_row(i, 6),
                    INIT_RAM_07 => init_row(i, 7),
                    INIT_RAM_08 => init_row(i, 8),
                    INIT_RAM_09 => init_row(i, 9),
                    INIT_RAM_0A => init_row(i, 10),
                    INIT_RAM_0B => init_row(i, 11),
                    INIT_RAM_0C => init_row(i, 12),
                    INIT_RAM_0D => init_row(i, 13),
                    INIT_RAM_0E => init_row(i, 14),
                    INIT_RAM_0F => init_row(i, 15),
                    INIT_RAM_10 => init_row(i, 16),
                    INIT_RAM_11 => init_row(i, 17),
                    INIT_RAM_12 => init_row(i, 18),
                    INIT_RAM_13 => init_row(i, 19),
                    INIT_RAM_14 => init_row(i, 20),
                    INIT_RAM_15 => init_row(i, 21),
                    INIT_RAM_16 => init_row(i, 22),
                    INIT_RAM_17 => init_row(i, 23),
                    INIT_RAM_18 => init_row(i, 24),
                    INIT_RAM_19 => init_row(i, 25),
                    INIT_RAM_1A => init_row(i, 26),
                    INIT_RAM_1B => init_row(i, 27),
                    INIT_RAM_1C => init_row(i, 28),
                    INIT_RAM_1D => init_row(i, 29),
                    INIT_RAM_1E => init_row(i, 30),
                    INIT_RAM_1F => init_row(i, 31),
                    INIT_RAM_20 => init_row(i, 32),
                    INIT_RAM_21 => init_row(i, 33),
                    INIT_RAM_22 => init_row(i, 34),
                    INIT_RAM_23 => init_row(i, 35),
                    INIT_RAM_24 => init_row(i, 36),
                    INIT_RAM_25 => init_row(i, 37),
                    INIT_RAM_26 => init_row(i, 38),
                    INIT_RAM_27 => init_row(i, 39),
                    INIT_RAM_28 => init_row(i, 40),
                    INIT_RAM_29 => init_row(i, 41),
                    INIT_RAM_2A => init_row(i, 42),
                    INIT_RAM_2B => init_row(i, 43),
                    INIT_RAM_2C => init_row(i, 44),
                    INIT_RAM_2D => init_row(i, 45),
                    INIT_RAM_2E => init_row(i, 46),
                    INIT_RAM_2F => init_row(i, 47),
                    INIT_RAM_30 => init_row(i, 48),
                    INIT_RAM_31 => init_row(i, 49),
                    INIT_RAM_32 => init_row(i, 50),
                    INIT_RAM_33 => init_row(i, 51),
                    INIT_RAM_34 => init_row(i, 52),
                    INIT_RAM_35 => init_row(i, 53),
                    INIT_RAM_36 => init_row(i, 54),
                    INIT_RAM_37 => init_row(i, 55),
                    INIT_RAM_38 => init_row(i, 56),
                    INIT_RAM_39 => init_row(i, 57),
                    INIT_RAM_3A => init_row(i, 58),
                    INIT_RAM_3B => init_row(i, 59),
                    INIT_RAM_3C => init_row(i, 60),
                    INIT_RAM_3D => init_row(i, 61),
                    INIT_RAM_3E => init_row(i, 62),
                    INIT_RAM_3F => init_row(i, 63))
                port map (
                    DOA => a_chunk_data(i),
                    DOB => b_chunk_data(i),
                    CLKA => CLK, CLKB => CLK,
                    CEA => '1', CEB => '1',
                    OCEA => '1', OCEB => '1',
                    RESETA => '0', RESETB => '0',
                    WREA => a_we_chunk(i),
                    WREB => b_we_chunk(i),
                    ADA => std_logic_vector(to_unsigned(
                               A_ADDR mod CHUNK_WORDS, 10)) &
                           "0000",
                    ADB => std_logic_vector(to_unsigned(
                               B_ADDR mod CHUNK_WORDS, 10)) &
                           "0000",
                    BLKSELA => "000", BLKSELB => "000",
                    DIA => A_WDATA, DIB => B_WDATA);
        end generate gen_chunks;
    end generate gen_gowin;
end architecture rtl;
