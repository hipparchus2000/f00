-- f00 HDMI text console: 80x25 character+attribute screen, putc
-- semantics per the fixed MMIO contract (documentation/DOS.md,
-- tools/f00_system.py), 720x480@59.94 video timing and TMDS
-- (DVI) encoding.
--
-- Contract registers (decoded by the SoC wrapper):
--   0x7FF9 CONSOLE    W: putc (see below)   R: keyboard (ps2 entity)
--   0x7FFA SCR_CURSOR R/W cursor 0..1999 (writes clamp to 1999)
--   0x7FFB SCR_CTRL   W: 1=clear, 2=scroll up (3=clear+scroll,
--                        equivalent to clear), R: bit0 present=1
--   0x7FFE SCR_ATTR   R/W attribute, default 0x07
-- putc: '\n' to start of next line, '\r' to start of line, '\b'
-- back one (clamped at 0), '\t' to next multiple-of-8 column
-- (clamped to 1999), other control codes ignored, bytes >= 0x20
-- stored at the cursor with the current attribute and the cursor
-- advances; running off the bottom scrolls up one line (new bottom
-- line blanked with the current attribute). This mirrors the
-- simulator's putc exactly, including tab.
-- Attribute byte: [3:0] foreground, [6:4] background (VGA palette),
-- [7] blink foreground. (The simulator stores the byte opaquely;
-- this is the hardware interpretation.)
--
-- Why 720x480: its pixel clock is exactly 27.000 MHz -- the Tang
-- Nano 9K board oscillator -- so the CPU, console and pixel logic
-- share one clock domain and the only PLL output needed is the
-- 135 MHz (5x) TMDS serialiser clock. 80x25 cells of 8x16 pixels
-- (640x400) sit centred with a 40-pixel border all round. Frame
-- rate 27e6/(858*525) = 59.94 Hz. It is a CEA-861 mode every HDMI
-- sink accepts; a DVI-only monitor that rejects CEA modes would
-- need the 640x480 variant (25.175 MHz pixel clock from a PLL) --
-- the timing constants below are the only change, plus clocking.
--
-- Scroll/clear are queued operations executed by a small FSM over
-- the cell RAM (one 16-bit cell per word, 2000 words). Scroll is
-- a row-offset change plus blanking the new bottom row (~85
-- clocks; it copied 1920 cells, ~5760 clocks, until 24 Dec 2026
-- logic fit): scanout, put and debug addresses translate the
-- logical cell index by scroll_base_r (physical row of logical
-- row 0, in cells) with wrap at 2000, at execute/fetch time, so
-- queued operations stay in logical order. Clear writes 2000
-- cells two per clock (both RAM ports, ~1000 clocks; scanout
-- fetch is overridden meanwhile, the screen is clearing anyway,
-- and DBG reads are invalid during a clear). Cursor and
-- attribute registers update immediately on the CPU write, and
-- queued operations carry their target cell index, so
-- software-visible state is never behind the queue; the queue
-- (64 entries, logic fit) absorbs a clear's worth of unrolled
-- STOREs at CPU putc rate (~24 clocks/char, ~42 during a clear).
-- If it ever fills, the operation is dropped and OVERFLOW sticks
-- (there is no contract status bit for this; it is wired to an LED
-- in the board top). BUSY reports queue/FSM activity for debug.
--
-- The font ROM holds 8x16 glyphs for ASCII 0x20..0x7E plus pound
-- (0xA3) and not-sign (0xAC) -- the two Latin-1 characters the UK
-- keyboard translation can produce; any other byte >= 0x80 renders
-- as a space. Glyphs were rendered from DejaVu Sans Mono (free
-- licence) at 13 px and thresholded to 1 bit; the table below is
-- the embedded result, MSB = leftmost pixel.
--
-- TMDS: f00_tmds_encoder is the standard DVI 8b/10b encoder with
-- running disparity and control tokens. Serialisation and the
-- differential buffers are vendor primitives (Gowin OSER10 +
-- ELVDS_OBUF) and live in f00_tang_top.vhd behind a generic; this
-- file outputs parallel 10-bit symbols per channel.
--
-- Bitmap mode (18 Dec 2026): 224x160, 4bpp, 16-colour RGB444
-- palette, framebuffer 8960 words x 16 (4 pixels/word, nibble 0
-- in bits 3:0 is the leftmost pixel) in BSRAM in this entity
-- (8960x16 = 143,360 bits; 9 explicit Gowin DPB blocks).
-- BSRAM repacking (24 Dec 2026): main RAM (16 DPB) + this
-- framebuffer (9 DPB) already use 25 of the GW1NR-9C's 26
-- BSRAM blocks, so the 2000-cell text RAM overlays the last
-- 2000 framebuffer words (6960..8959, the bottom bitmap rows)
-- instead of taking 2-4 blocks of its own, and the operation
-- queue is distributed RAM (SSRAM). The font ROM is one
-- explicit DPB in the last BSRAM block (26/26 total):
-- syn_romstyle="block_ram" on the FONT constant was ignored
-- by Gowin (no extraction in the 24 Dec 2026 log, font stayed
-- in LUTs), so the primitive is instantiated directly below,
-- packed two glyph rows per 16-bit word (776 words).
-- Text and bitmap are mode-exclusive displays, so the
-- overlay costs simultaneity, not capacity: bitmap writes
-- destroy the text screen, and leaving bitmap mode after any
-- framebuffer write (or clear) blanks the text screen before
-- queued putc operations replay; leaving bitmap mode with no
-- framebuffer writes preserves the text screen. Text queue
-- operations are held (not executed) while bitmap mode is on.
-- GFX_DATA writes in text mode steal framebuffer port B from
-- the text FSM for that cycle (the FSM retries), and GFX_DATA
-- readback is held valid for 32 clocks after any GFX
-- register access (and while BUSY='0').
-- Displayed scaled x3 = 672x480 centred in 720x480 (24-pixel
-- side borders in palette colour 0), hardware scroll with wrap.
-- Single buffer: writes during active video can tear; software
-- should draw in blanking or accept it (GFX_FRAME helps pace).
-- Contract registers (decoded by the SoC wrapper, 0x7FD0..7):
--   0x7FD0 GFX_CTRL     W bit0 enable bitmap, bit1 clear
--                       framebuffer (self-clearing; clear-busy
--                       while the FSM zeroes 8960 words, about
--                       0.33 ms), bit2 reset scroll;
--                       R bit0 enable, bit1 clear-busy
--   0x7FD1 GFX_ADDR     R/W word address 0..8959 (writes taken
--                       modulo 8960), auto-increment with wrap
--                       on GFX_DATA access
--   0x7FD2 GFX_DATA     W/R packed 4 pixels at GFX_ADDR,
--                       auto-increment; accesses while clear is
--                       busy are ignored (no auto-increment,
--                       reads return 0) -- poll clear-busy
--   0x7FD3 GFX_PAL_IDX  R/W palette index 0..15
--   0x7FD4 GFX_PAL_DATA W RGB444 (bits 11:8 R, 7:4 G, 3:0 B),
--                       index auto-increments; R current entry.
--                       Default palette is the VGA 16 colours
--                       as RGB444; nibbles expand by replication
--                       (A -> AA), matching the text palette.
--   0x7FD5 GFX_SCROLL_X R/W modulo 224
--   0x7FD6 GFX_SCROLL_Y R/W modulo 160
--   0x7FD7 GFX_FRAME    R 16-bit frame counter, increments at
--                       each frame start; W clears (a clear in
--                       the same cycle as a frame start wins)
-- Text mode is untouched when enable=0; the bitmap mux sits in
-- the pixel pipeline before the TMDS encoders, and HDMI audio
-- data islands are unaffected. DBG_RGB exposes the registered
-- pixel colour aligned with DE, for testbenches.
--
-- HDMI audio (18 Dec 2026): f00_hdmi_audio inserts data islands
-- (audio sample packets, ACR, AVI/Audio InfoFrames) into
-- horizontal blanking and video preamble/guard bands before
-- active video, so the stream is true HDMI, not DVI. Feed
-- 48 kHz stereo samples on AUDIO_L/R with AUDIO_VALID pulses
-- (from f00_ay8910); with no samples the islands carry null
-- packets and the ACR/infoframes still go out once per frame.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_tmds_encoder is
    port (
        CLK   : in  std_logic;
        RESET_N : in std_logic;
        DATA  : in  std_logic_vector(7 downto 0);
        CTRL  : in  std_logic_vector(1 downto 0);
        DE    : in  std_logic;
        TMDS  : out std_logic_vector(9 downto 0)
    );
end entity f00_tmds_encoder;

architecture rtl of f00_tmds_encoder is
    signal disparity : integer range -16 to 16 := 0;
begin
    process(CLK, RESET_N)
        variable ones_d : natural range 0 to 8;
        variable use_xnor : boolean;
        variable q_m : std_logic_vector(8 downto 0);
        variable ones_q, zeros_q : natural range 0 to 8;
        variable disp : integer range -16 to 16;
    begin
        if RESET_N = '0' then
            TMDS <= (others => '0');
            disparity <= 0;
        elsif rising_edge(CLK) then
            if DE = '0' then
                disparity <= 0;
                case CTRL is
                    when "00"   => TMDS <= "1101010100";
                    when "01"   => TMDS <= "0010101011";
                    when "10"   => TMDS <= "0101010100";
                    when others => TMDS <= "1010101011";
                end case;
            else
                -- stage 1: transition minimisation
                ones_d := 0;
                for i in 0 to 7 loop
                    if DATA(i) = '1' then
                        ones_d := ones_d + 1;
                    end if;
                end loop;
                use_xnor := ones_d > 4 or
                            (ones_d = 4 and DATA(0) = '0');
                q_m(0) := DATA(0);
                for i in 1 to 7 loop
                    if use_xnor then
                        q_m(i) := not (q_m(i - 1) xor DATA(i));
                    else
                        q_m(i) := q_m(i - 1) xor DATA(i);
                    end if;
                end loop;
                if use_xnor then
                    q_m(8) := '0';
                else
                    q_m(8) := '1';
                end if;
                ones_q := 0;
                for i in 0 to 7 loop
                    if q_m(i) = '1' then
                        ones_q := ones_q + 1;
                    end if;
                end loop;
                zeros_q := 8 - ones_q;
                -- stage 2: DC balance
                disp := disparity;
                if disp = 0 or ones_q = zeros_q then
                    TMDS(9) <= not q_m(8);
                    TMDS(8) <= q_m(8);
                    if q_m(8) = '1' then
                        TMDS(7 downto 0) <= q_m(7 downto 0);
                        disp := disp + ones_q - zeros_q;
                    else
                        TMDS(7 downto 0) <= not q_m(7 downto 0);
                        disp := disp + zeros_q - ones_q;
                    end if;
                elsif (disp > 0 and ones_q > zeros_q) or
                      (disp < 0 and zeros_q > ones_q) then
                    TMDS(9) <= '1';
                    TMDS(8) <= q_m(8);
                    TMDS(7 downto 0) <= not q_m(7 downto 0);
                    if q_m(8) = '1' then
                        disp := disp + 2 + zeros_q - ones_q;
                    else
                        disp := disp + zeros_q - ones_q;
                    end if;
                else
                    TMDS(9) <= '0';
                    TMDS(8) <= q_m(8);
                    TMDS(7 downto 0) <= q_m(7 downto 0);
                    if q_m(8) = '0' then
                        disp := disp - 2 + ones_q - zeros_q;
                    else
                        disp := disp + ones_q - zeros_q;
                    end if;
                end if;
                disparity <= disp;
            end if;
        end if;
    end process;
end architecture rtl;

library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_video_text is
    generic (
        -- true: cell/queue/framebuffer RAMs are explicit
        -- Gowin DPB primitives (f00_dp_ram16); false:
        -- behavioural RAMs for simulation. The board top
        -- passes true; testbenches use the default.
        USE_GOWIN_PRIMITIVES : boolean := false
    );
    port (
        CLK       : in  std_logic;  -- pixel clock = system clock, 27 MHz
        RESET_N   : in  std_logic;
        -- CPU/MMIO side (pulses, decoded by the SoC wrapper)
        PUTC_WE   : in  std_logic;
        PUTC_DATA : in  std_logic_vector(7 downto 0);
        CURSOR_WE : in  std_logic;
        CURSOR_WDATA : in  std_logic_vector(15 downto 0);
        CURSOR_RDATA : out std_logic_vector(15 downto 0);
        CTRL_WE   : in  std_logic;
        CTRL_WDATA : in  std_logic_vector(15 downto 0);
        ATTR_WE   : in  std_logic;
        ATTR_WDATA : in  std_logic_vector(7 downto 0);
        ATTR_RDATA : out std_logic_vector(7 downto 0);
        BUSY      : out std_logic;
        OVERFLOW  : out std_logic;
        -- debug cell read (steals the display read port for a cycle;
        -- for testbenches, not software)
        DBG_ADDR  : in  std_logic_vector(10 downto 0);
        DBG_REQ   : in  std_logic;
        DBG_DATA  : out std_logic_vector(15 downto 0);
        -- video side: parallel TMDS symbols + timing
        TMDS_R    : out std_logic_vector(9 downto 0);
        TMDS_G    : out std_logic_vector(9 downto 0);
        TMDS_B    : out std_logic_vector(9 downto 0);
        HSYNC     : out std_logic;
        VSYNC     : out std_logic;
        DE        : out std_logic;
        FRAME     : out std_logic; -- pulse at start of active video
        -- HDMI audio sample input (48 kHz stereo)
        AUDIO_L   : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        AUDIO_R   : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        AUDIO_VALID : in std_logic := '0';
        AUDIO_OVERFLOW : out std_logic;
        -- bitmap mode CPU/MMIO side (pulses, decoded by wrapper;
        -- defaults keep text-only instantiations working)
        GFX_CTRL_WE     : in  std_logic := '0';
        GFX_CTRL_WDATA  : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_CTRL_RDATA  : out std_logic_vector(15 downto 0);
        GFX_ADDR_WE     : in  std_logic := '0';
        GFX_ADDR_WDATA  : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_ADDR_RDATA  : out std_logic_vector(15 downto 0);
        GFX_DATA_WE     : in  std_logic := '0';
        GFX_DATA_WDATA  : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_DATA_RE     : in  std_logic := '0';
        GFX_DATA_RDATA  : out std_logic_vector(15 downto 0);
        GFX_PAL_IDX_WE  : in  std_logic := '0';
        GFX_PAL_IDX_WDATA : in std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_PAL_IDX_RDATA : out std_logic_vector(15 downto 0);
        GFX_PAL_DATA_WE : in  std_logic := '0';
        GFX_PAL_DATA_WDATA : in std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_PAL_DATA_RDATA : out std_logic_vector(15 downto 0);
        GFX_SCROLL_X_WE : in  std_logic := '0';
        GFX_SCROLL_X_WDATA : in std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_SCROLL_X_RDATA : out std_logic_vector(15 downto 0);
        GFX_SCROLL_Y_WE : in  std_logic := '0';
        GFX_SCROLL_Y_WDATA : in std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_SCROLL_Y_RDATA : out std_logic_vector(15 downto 0);
        GFX_FRAME_WE    : in  std_logic := '0';
        GFX_FRAME_RDATA : out std_logic_vector(15 downto 0);
        -- registered pixel colour, aligned with DE (test/debug)
        DBG_RGB         : out std_logic_vector(23 downto 0)
    );
end entity f00_video_text;

architecture rtl of f00_video_text is
    -- 720x480@59.94 timing (CEA-861), negative sync polarity
    constant H_ACTIVE : natural := 720;
    constant H_FP     : natural := 16;
    constant H_SYNC   : natural := 62;
    constant H_TOTAL  : natural := 858;  -- + 60 back porch
    constant V_ACTIVE : natural := 480;
    constant V_FP     : natural := 9;
    constant V_SYNC   : natural := 6;
    constant V_TOTAL  : natural := 525;  -- + 30 back porch
    constant X_OFF    : natural := 40;   -- (720-640)/2
    constant Y_OFF    : natural := 40;   -- (480-400)/2

    -- font ROM: 97 glyphs x 16 rows x 8 bits. On the board
    -- this table is the INIT_RAM contents of one explicit
    -- Gowin DPB (the last BSRAM block, 26/26), packed two
    -- rows per 16-bit word: word glyph*8+row/2, low byte =
    -- even row. In simulation the same constant is read
    -- behaviourally. (syn_romstyle="block_ram" on this
    -- constant was ignored by Gowin, 24 Dec 2026.)
    type font_t is array (0 to 97 * 16 - 1)
        of std_logic_vector(7 downto 0);
    constant FONT : font_t := (
        -- glyph 0 ' '
        x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 1 '!'
        x"00", x"00", x"18", x"18", x"18", x"18", x"18", x"18", x"00", x"18", x"18", x"00", x"00", x"00", x"00", x"00",
        -- glyph 2 '"'
        x"00", x"00", x"2C", x"2C", x"2C", x"2C", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 3 '#'
        x"00", x"12", x"16", x"14", x"7F", x"24", x"2C", x"FE", x"68", x"48", x"48", x"00", x"00", x"00", x"00", x"00",
        -- glyph 4 '$'
        x"00", x"00", x"00", x"3C", x"6A", x"60", x"38", x"1E", x"02", x"4E", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 5 '%'
        x"00", x"00", x"70", x"90", x"90", x"76", x"18", x"6E", x"0B", x"0B", x"0E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 6 '&'
        x"00", x"00", x"3C", x"60", x"20", x"30", x"5B", x"CB", x"C6", x"46", x"3B", x"00", x"00", x"00", x"00", x"00",
        -- glyph 7 "'"
        x"00", x"00", x"18", x"18", x"18", x"18", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 8 '('
        x"08", x"08", x"18", x"10", x"10", x"10", x"10", x"10", x"10", x"18", x"08", x"08", x"00", x"00", x"00", x"00",
        -- glyph 9 ')'
        x"30", x"10", x"18", x"18", x"08", x"08", x"08", x"08", x"18", x"18", x"10", x"30", x"00", x"00", x"00", x"00",
        -- glyph 10 '*'
        x"00", x"00", x"10", x"56", x"3C", x"3C", x"56", x"10", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 11 '+'
        x"00", x"00", x"00", x"18", x"18", x"18", x"FE", x"18", x"18", x"18", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 12 ','
        x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"18", x"18", x"10", x"10", x"00", x"00", x"00",
        -- glyph 13 '-'
        x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"3C", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 14 '.'
        x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"18", x"18", x"00", x"00", x"00", x"00", x"00",
        -- glyph 15 '/'
        x"00", x"00", x"06", x"04", x"0C", x"08", x"18", x"10", x"10", x"30", x"20", x"60", x"40", x"00", x"00", x"00",
        -- glyph 16 '0'
        x"00", x"00", x"3C", x"64", x"46", x"42", x"5A", x"42", x"46", x"64", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 17 '1'
        x"00", x"00", x"78", x"08", x"08", x"08", x"08", x"08", x"08", x"08", x"3E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 18 '2'
        x"00", x"00", x"3C", x"44", x"06", x"06", x"0C", x"18", x"30", x"60", x"7E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 19 '3'
        x"00", x"00", x"3C", x"44", x"06", x"04", x"3C", x"06", x"06", x"46", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 20 '4'
        x"00", x"00", x"0C", x"1C", x"14", x"24", x"64", x"44", x"7E", x"04", x"04", x"00", x"00", x"00", x"00", x"00",
        -- glyph 21 '5'
        x"00", x"00", x"7C", x"60", x"60", x"7C", x"04", x"06", x"06", x"44", x"7C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 22 '6'
        x"00", x"00", x"3C", x"60", x"40", x"7C", x"66", x"42", x"42", x"66", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 23 '7'
        x"00", x"00", x"7E", x"06", x"04", x"0C", x"08", x"18", x"18", x"10", x"30", x"00", x"00", x"00", x"00", x"00",
        -- glyph 24 '8'
        x"00", x"00", x"3C", x"66", x"46", x"66", x"3C", x"66", x"42", x"66", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 25 '9'
        x"00", x"00", x"3C", x"64", x"46", x"46", x"66", x"3E", x"06", x"04", x"38", x"00", x"00", x"00", x"00", x"00",
        -- glyph 26 ':'
        x"00", x"00", x"00", x"00", x"18", x"18", x"00", x"00", x"00", x"18", x"18", x"00", x"00", x"00", x"00", x"00",
        -- glyph 27 ';'
        x"00", x"00", x"00", x"00", x"18", x"18", x"00", x"00", x"00", x"18", x"18", x"10", x"10", x"00", x"00", x"00",
        -- glyph 28 '<'
        x"00", x"00", x"00", x"00", x"02", x"1C", x"70", x"70", x"1C", x"02", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 29 '='
        x"00", x"00", x"00", x"00", x"00", x"FE", x"00", x"00", x"FE", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 30 '>'
        x"00", x"00", x"00", x"00", x"C0", x"78", x"0E", x"0E", x"78", x"C0", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 31 '?'
        x"00", x"00", x"3C", x"26", x"06", x"0C", x"18", x"10", x"00", x"10", x"10", x"00", x"00", x"00", x"00", x"00",
        -- glyph 32 '@'
        x"00", x"00", x"3C", x"62", x"42", x"DF", x"93", x"93", x"93", x"DF", x"40", x"60", x"1C", x"00", x"00", x"00",
        -- glyph 33 'A'
        x"00", x"00", x"18", x"18", x"3C", x"2C", x"24", x"66", x"7E", x"42", x"C3", x"00", x"00", x"00", x"00", x"00",
        -- glyph 34 'B'
        x"00", x"00", x"7C", x"46", x"46", x"46", x"7C", x"46", x"42", x"46", x"7C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 35 'C'
        x"00", x"00", x"1C", x"22", x"60", x"40", x"40", x"40", x"60", x"22", x"1C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 36 'D'
        x"00", x"00", x"78", x"4C", x"46", x"46", x"42", x"42", x"46", x"4C", x"78", x"00", x"00", x"00", x"00", x"00",
        -- glyph 37 'E'
        x"00", x"00", x"7E", x"60", x"60", x"60", x"7E", x"60", x"60", x"60", x"7E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 38 'F'
        x"00", x"00", x"7E", x"60", x"60", x"60", x"7E", x"60", x"60", x"60", x"60", x"00", x"00", x"00", x"00", x"00",
        -- glyph 39 'G'
        x"00", x"00", x"3C", x"62", x"40", x"40", x"4E", x"42", x"42", x"62", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 40 'H'
        x"00", x"00", x"42", x"42", x"42", x"42", x"7E", x"42", x"42", x"42", x"42", x"00", x"00", x"00", x"00", x"00",
        -- glyph 41 'I'
        x"00", x"00", x"7E", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"7E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 42 'J'
        x"00", x"00", x"3C", x"04", x"04", x"04", x"04", x"04", x"04", x"4C", x"78", x"00", x"00", x"00", x"00", x"00",
        -- glyph 43 'K'
        x"00", x"00", x"42", x"44", x"48", x"70", x"78", x"48", x"4C", x"46", x"43", x"00", x"00", x"00", x"00", x"00",
        -- glyph 44 'L'
        x"00", x"00", x"60", x"60", x"60", x"60", x"60", x"60", x"60", x"60", x"7E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 45 'M'
        x"00", x"00", x"E6", x"E6", x"E6", x"FA", x"DA", x"DA", x"C2", x"C2", x"C2", x"00", x"00", x"00", x"00", x"00",
        -- glyph 46 'N'
        x"00", x"00", x"62", x"62", x"72", x"52", x"5A", x"4A", x"4E", x"46", x"46", x"00", x"00", x"00", x"00", x"00",
        -- glyph 47 'O'
        x"00", x"00", x"3C", x"66", x"46", x"42", x"42", x"42", x"46", x"66", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 48 'P'
        x"00", x"00", x"7C", x"66", x"62", x"62", x"66", x"7C", x"60", x"60", x"60", x"00", x"00", x"00", x"00", x"00",
        -- glyph 49 'Q'
        x"00", x"00", x"3C", x"66", x"46", x"42", x"42", x"42", x"46", x"66", x"3C", x"0C", x"04", x"00", x"00", x"00",
        -- glyph 50 'R'
        x"00", x"00", x"7C", x"46", x"46", x"46", x"7C", x"4C", x"46", x"42", x"43", x"00", x"00", x"00", x"00", x"00",
        -- glyph 51 'S'
        x"00", x"00", x"3C", x"64", x"40", x"60", x"3C", x"06", x"02", x"46", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 52 'T'
        x"00", x"00", x"FF", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"00", x"00", x"00", x"00", x"00",
        -- glyph 53 'U'
        x"00", x"00", x"42", x"42", x"42", x"42", x"42", x"42", x"46", x"66", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 54 'V'
        x"00", x"00", x"C2", x"42", x"46", x"64", x"24", x"2C", x"3C", x"18", x"18", x"00", x"00", x"00", x"00", x"00",
        -- glyph 55 'W'
        x"00", x"00", x"83", x"C3", x"C3", x"DA", x"5A", x"5A", x"6E", x"66", x"66", x"00", x"00", x"00", x"00", x"00",
        -- glyph 56 'X'
        x"00", x"00", x"42", x"66", x"3C", x"18", x"18", x"3C", x"24", x"66", x"C2", x"00", x"00", x"00", x"00", x"00",
        -- glyph 57 'Y'
        x"00", x"00", x"C2", x"66", x"24", x"3C", x"18", x"18", x"18", x"18", x"18", x"00", x"00", x"00", x"00", x"00",
        -- glyph 58 'Z'
        x"00", x"00", x"7E", x"06", x"04", x"0C", x"18", x"10", x"20", x"60", x"7F", x"00", x"00", x"00", x"00", x"00",
        -- glyph 59 '['
        x"1C", x"10", x"10", x"10", x"10", x"10", x"10", x"10", x"10", x"10", x"10", x"1C", x"00", x"00", x"00", x"00",
        -- glyph 60 '\\'
        x"00", x"00", x"40", x"60", x"20", x"30", x"10", x"10", x"18", x"08", x"0C", x"04", x"06", x"00", x"00", x"00",
        -- glyph 61 ']'
        x"38", x"08", x"08", x"08", x"08", x"08", x"08", x"08", x"08", x"08", x"08", x"38", x"00", x"00", x"00", x"00",
        -- glyph 62 '^'
        x"00", x"00", x"18", x"3C", x"64", x"42", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 63 '_'
        x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"FF", x"00", x"00",
        -- glyph 64 '`'
        x"00", x"30", x"10", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 65 'a'
        x"00", x"00", x"00", x"00", x"3C", x"46", x"06", x"3E", x"46", x"46", x"7E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 66 'b'
        x"40", x"40", x"40", x"40", x"7C", x"66", x"62", x"62", x"62", x"66", x"7C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 67 'c'
        x"00", x"00", x"00", x"00", x"1C", x"22", x"60", x"60", x"60", x"22", x"1C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 68 'd'
        x"06", x"06", x"06", x"06", x"3E", x"66", x"46", x"46", x"46", x"66", x"3E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 69 'e'
        x"00", x"00", x"00", x"00", x"3C", x"66", x"42", x"7E", x"40", x"62", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 70 'f'
        x"0E", x"18", x"10", x"10", x"7E", x"10", x"10", x"10", x"10", x"10", x"10", x"00", x"00", x"00", x"00", x"00",
        -- glyph 71 'g'
        x"00", x"00", x"00", x"00", x"3E", x"66", x"46", x"46", x"46", x"66", x"3E", x"06", x"04", x"38", x"00", x"00",
        -- glyph 72 'h'
        x"60", x"60", x"60", x"60", x"7C", x"66", x"66", x"66", x"66", x"66", x"66", x"00", x"00", x"00", x"00", x"00",
        -- glyph 73 'i'
        x"18", x"00", x"00", x"00", x"38", x"18", x"18", x"18", x"18", x"18", x"7E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 74 'j'
        x"08", x"00", x"00", x"00", x"38", x"08", x"08", x"08", x"08", x"08", x"08", x"08", x"18", x"70", x"00", x"00",
        -- glyph 75 'k'
        x"60", x"60", x"60", x"60", x"66", x"6C", x"78", x"78", x"6C", x"66", x"62", x"00", x"00", x"00", x"00", x"00",
        -- glyph 76 'l'
        x"70", x"10", x"10", x"10", x"10", x"10", x"10", x"10", x"10", x"18", x"0E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 77 'm'
        x"00", x"00", x"00", x"00", x"7E", x"5A", x"5A", x"5A", x"5A", x"5A", x"5A", x"00", x"00", x"00", x"00", x"00",
        -- glyph 78 'n'
        x"00", x"00", x"00", x"00", x"7C", x"66", x"66", x"66", x"66", x"66", x"66", x"00", x"00", x"00", x"00", x"00",
        -- glyph 79 'o'
        x"00", x"00", x"00", x"00", x"3C", x"66", x"46", x"42", x"46", x"66", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 80 'p'
        x"00", x"00", x"00", x"00", x"7C", x"66", x"62", x"62", x"62", x"66", x"7C", x"40", x"40", x"40", x"00", x"00",
        -- glyph 81 'q'
        x"00", x"00", x"00", x"00", x"3E", x"66", x"46", x"46", x"46", x"66", x"3E", x"06", x"06", x"06", x"00", x"00",
        -- glyph 82 'r'
        x"00", x"00", x"00", x"00", x"3E", x"30", x"30", x"30", x"30", x"30", x"30", x"00", x"00", x"00", x"00", x"00",
        -- glyph 83 's'
        x"00", x"00", x"00", x"00", x"3C", x"64", x"60", x"3C", x"06", x"46", x"3C", x"00", x"00", x"00", x"00", x"00",
        -- glyph 84 't'
        x"00", x"00", x"10", x"10", x"7E", x"10", x"10", x"10", x"10", x"10", x"1E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 85 'u'
        x"00", x"00", x"00", x"00", x"66", x"66", x"66", x"66", x"66", x"66", x"3E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 86 'v'
        x"00", x"00", x"00", x"00", x"42", x"46", x"64", x"24", x"3C", x"18", x"18", x"00", x"00", x"00", x"00", x"00",
        -- glyph 87 'w'
        x"00", x"00", x"00", x"00", x"83", x"C3", x"DA", x"5A", x"7E", x"6E", x"64", x"00", x"00", x"00", x"00", x"00",
        -- glyph 88 'x'
        x"00", x"00", x"00", x"00", x"66", x"24", x"18", x"18", x"3C", x"24", x"42", x"00", x"00", x"00", x"00", x"00",
        -- glyph 89 'y'
        x"00", x"00", x"00", x"00", x"42", x"66", x"24", x"24", x"3C", x"18", x"18", x"18", x"10", x"70", x"00", x"00",
        -- glyph 90 'z'
        x"00", x"00", x"00", x"00", x"7E", x"04", x"0C", x"18", x"30", x"20", x"7E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 91 '{'
        x"0E", x"18", x"18", x"18", x"18", x"70", x"10", x"18", x"18", x"18", x"18", x"0E", x"00", x"00", x"00", x"00",
        -- glyph 92 '|'
        x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"18", x"00", x"00", x"00",
        -- glyph 93 '}'
        x"70", x"10", x"18", x"18", x"18", x"0E", x"18", x"18", x"18", x"18", x"10", x"70", x"00", x"00", x"00", x"00",
        -- glyph 94 '~'
        x"00", x"00", x"00", x"00", x"00", x"00", x"72", x"0E", x"00", x"00", x"00", x"00", x"00", x"00", x"00", x"00",
        -- glyph 95 '£'
        x"00", x"00", x"1C", x"12", x"30", x"30", x"7C", x"30", x"30", x"30", x"7E", x"00", x"00", x"00", x"00", x"00",
        -- glyph 96 '¬'
        x"00", x"00", x"00", x"00", x"00", x"00", x"FE", x"02", x"02", x"00", x"00", x"00", x"00", x"00", x"00", x"00"
    );

    function glyph_index(ch : std_logic_vector(7 downto 0))
        return natural is
    begin
        if ch = x"A3" then
            return 95;                    -- pound
        elsif ch = x"AC" then
            return 96;                    -- not sign
        elsif unsigned(ch) >= 16#20# and unsigned(ch) <= 16#7E# then
            return to_integer(unsigned(ch)) - 16#20#;
        else
            return 0;                     -- space
        end if;
    end function;

    -- VGA palette as a formula, not a 16x24 ROM (two ROM
    -- ports cost ~100 LUT; logic fit, 24 Dec 2026). idx is
    -- I,R,G,B: a set channel is AA (FF with intensity), an
    -- unset channel 00 (55 with intensity), except colour 6
    -- green is 55 (brown). Each channel nibble is therefore
    -- bit,I,bit,I. Exact for all 16 colours.
    function palette(idx : std_logic_vector(3 downto 0))
        return std_logic_vector is  -- RGB888, VGA palette
        variable r, g, b : std_logic_vector(3 downto 0);
    begin
        r := idx(2) & idx(3) & idx(2) & idx(3);
        g := idx(1) & idx(3) & idx(1) & idx(3);
        b := idx(0) & idx(3) & idx(0) & idx(3);
        if idx = x"6" then
            g := x"5";  -- brown, not yellow
        end if;
        return r & r & g & g & b & b;
    end function;

    -- Cell RAM overlay: 2000 cells x 16 bits (attr & char)
    -- in framebuffer words CELL_BASE..8959 (see header). The
    -- signals below are the text FSM / scanout view; the port
    -- muxes further down map them onto the framebuffer RAM.
    constant CELL_BASE : natural := 8960 - 2000;
    signal ram_a_addr : natural range 0 to 1999 := 0;
    signal ram_a_data : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal ram_b_addr : natural range 0 to 1999 := 0;
    signal ram_b_wdata : std_logic_vector(15 downto 0) :=
        x"0720";
    signal ram_b_we : std_logic := '0';

    -- Operation queue: put(27) index(26:16) attr(15:8)
    -- char(7:0), 64 entries x 28 bits in distributed RAM
    -- (28 SSRAM: SSRAM is 16x4, (64/16)*ceil(28/4); 128
    -- deep was 56, repack5 logic fit 24 Dec 2026 -- scroll
    -- is now a row-offset change, so the queue only has to
    -- absorb puts during a ~1000-clock clear, ~42 at CPU
    -- putc rate). Encoding fits because put-at-1999 is the
    -- only put+scroll (index 1999 implies the scroll) and
    -- scroll/clear need no index: put=0 with char 0 =
    -- scroll, char 1 = clear. Overflow drops + sticks
    -- OVERFLOW. Simple dual port: synchronous read at
    -- q_head, write at q_tail. A push to a full queue is
    -- dropped even in the cycle the FSM pops, so head and
    -- tail addresses never collide on a write-while-read.
    type queue_t is array (0 to 63)
        of std_logic_vector(27 downto 0);
    attribute syn_ramstyle : string;
    signal queue_mem : queue_t := (others => (others => '0'));
    attribute syn_ramstyle of queue_mem : signal is
        "distributed_ram";
    signal q_head, q_tail : unsigned(5 downto 0) :=
        (others => '0');
    signal q_count : natural range 0 to 64 := 0;
    signal q_rdata : std_logic_vector(27 downto 0) :=
        (others => '0');
    signal overflow_r : std_logic := '0';

    signal cursor_r : natural range 0 to 1999 := 0;
    -- combinational putc/ctrl decode (queue write port)
    signal push_c : std_logic := '0';
    signal entry_c : std_logic_vector(27 downto 0) :=
        (others => '0');
    signal cursor_next_c : natural range 0 to 1999 := 0;
    signal cursor_we_c : std_logic := '0';
    signal q_wr_en : std_logic := '0';
    signal attr_r : std_logic_vector(7 downto 0) := x"07";

    type fsm_t is (IDLE, QFETCH, EXEC, PUT_COMMIT,
                   SCROLL_BLANK, CLEAR_WR);
    signal fsm : fsm_t := IDLE;
    signal op_r : std_logic_vector(27 downto 0) := (others => '0');
    signal fsm_addr : natural range 0 to 1999 := 0;
    signal blank_cnt : natural range 0 to 79 := 0;
    -- physical cell index of logical row 0 (multiple of 80);
    -- declaration init only, NOT reset: reset preserves the
    -- screen, so it must preserve the row offset too. Clear
    -- operations (queued, overlay, boot) reset it to 0.
    signal scroll_base_r : natural range 0 to 1920 := 0;
    signal blank_word : std_logic_vector(15 downto 0) :=
        x"0720";

    -- timing counters (fetch position; outputs lag by pipeline)
    signal hcnt : natural range 0 to H_TOTAL - 1 := 0;
    signal vcnt : natural range 0 to V_TOTAL - 1 := 0;
    signal frame_cnt : unsigned(5 downto 0) := (others => '0');

    -- pipeline stage 1 (cell fetch result)
    signal p1_charx : natural range 0 to 7 := 0;
    signal p1_row : natural range 0 to 15 := 0;
    signal p1_in_text : std_logic := '0';
    signal p1_cursor : std_logic := '0';
    signal p1_de : std_logic := '0';
    signal p1_hsync, p1_vsync : std_logic := '1';
    signal dbg_pending : std_logic := '0';

    -- pipeline stage 2 (font fetch): font_addr_c is presented
    -- in stage 1 (cell byte + p1_row), font_word is the
    -- synchronous ROM output in stage 2, font_data selects
    -- the row byte by p2_row(0)
    signal font_addr_c : natural range 0 to 775 := 0;
    signal font_word : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal font_data : std_logic_vector(7 downto 0);
    signal p2_charx : natural range 0 to 7 := 0;
    signal p2_attr : std_logic_vector(7 downto 0) := x"07";
    signal p2_in_text : std_logic := '0';
    signal p2_cursor : std_logic := '0';
    signal p2_row : natural range 0 to 15 := 0;
    signal p2_de : std_logic := '0';
    signal p2_hsync, p2_vsync : std_logic := '1';

    signal rgb : std_logic_vector(23 downto 0) := (others => '0');
    signal de_r : std_logic := '0';
    signal hsync_r, vsync_r : std_logic := '1';

    -- pixel position pipeline (for the HDMI audio scheduler)
    signal p1_h : natural range 0 to H_TOTAL - 1 := 0;
    signal p1_v : natural range 0 to V_TOTAL - 1 := 0;
    signal p2_h : natural range 0 to H_TOTAL - 1 := 0;
    signal p2_v : natural range 0 to V_TOTAL - 1 := 0;
    signal sched_mode : std_logic_vector(2 downto 0);
    signal sched_r, sched_g, sched_b :
        std_logic_vector(9 downto 0);
    signal island_mode_r : std_logic_vector(2 downto 0) := "000";
    signal island_mode_d : std_logic_vector(2 downto 0) := "000";
    signal island_r, island_g, island_b :
        std_logic_vector(9 downto 0) := (others => '0');
    signal island_rd, island_gd, island_bd :
        std_logic_vector(9 downto 0) := (others => '0');
    signal enc_r_out, enc_g_out, enc_b_out :
        std_logic_vector(9 downto 0);
    signal ctrl_r, ctrl_g : std_logic_vector(1 downto 0);

    ------------------------------------------------------------------
    -- Bitmap mode: 224x160x4bpp framebuffer, palette, scroll.
    -- Port A of the framebuffer RAM is the scanout read; port B
    -- is the CPU read/write port, borrowed by the clear FSM.
    -- The CPU read address is presented continuously, so the
    -- synchronous port-B read data is valid well before the CPU
    -- samples it at the end of LOAD3; GFX_DATA_RE (asserted in
    -- LOAD3 by the wrapper) then auto-increments the address.
    ------------------------------------------------------------------
    constant BMP_W      : natural := 224;
    constant BMP_H      : natural := 160;
    constant BMP_WORDS  : natural := 8960;  -- 224*160/4
    constant BMP_ROW_W  : natural := 56;    -- words per row
    constant BMP_X_OFF  : natural := 24;    -- (720-672)/2

    type palette444_t is array (0 to 15)
        of std_logic_vector(11 downto 0);
    constant PALETTE_DEFAULT : palette444_t := (
        x"000", x"00A", x"0A0", x"0AA",
        x"A00", x"A0A", x"A50", x"AAA",
        x"555", x"55F", x"5F5", x"5FF",
        x"F55", x"F5F", x"FF5", x"FFF");

    function expand444(c : std_logic_vector(11 downto 0))
        return std_logic_vector is  -- RGB444 -> RGB888
    begin
        return c(11 downto 8) & c(11 downto 8) &
               c(7 downto 4) & c(7 downto 4) &
               c(3 downto 0) & c(3 downto 0);
    end function;

    -- v modulo m for a 16-bit v, by shift-and-subtract: small
    -- and divider-free, used on register writes only.
    function mod_const(v : std_logic_vector(15 downto 0);
                       m : natural) return natural is
        -- r < m after each step and <= 2m-1 before the
        -- subtract; the largest m used is 8960. Ranged so
        -- synthesis does not build 32-bit subtractors
        -- (logic fit, 24 Dec 2026).
        variable r : natural range 0 to 17919 := 0;
    begin
        for i in 15 downto 0 loop
            r := r * 2;
            if v(i) = '1' then
                r := r + 1;
            end if;
            if r >= m then
                r := r - m;
            end if;
        end loop;
        return r;
    end function;

    -- Framebuffer + cell overlay: one 8960x16 f00_dp_ram16
    -- -- nine explicit Gowin DPB blocks on the board. Port A:
    -- bitmap scanout read in bitmap mode, text cell fetch in
    -- text mode. Port B: CPU GFX read/write and clear FSM,
    -- borrowed by the text FSM in text mode (GFX writes and
    -- clear steal it back, FSM retries). Inference fell back
    -- to DFFs for every shape tried (8960x16: 262,144 DFFs;
    -- byte lanes, depth halves and a 1024x16 chunk array
    -- likewise); see f00_dp_ram.vhd.
    signal fb_dirty_r : std_logic := '0';
    signal gfx_steal : std_logic := '0';
    signal boot_clear_done_r : std_logic := '0';
    signal cell_clear_req_r : std_logic := '0';
    signal cell_clear_ack : std_logic;
    signal fb_a_addr : natural range 0 to BMP_WORDS - 1 := 0;
    signal fb_a_wdata : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal fb_a_we : std_logic := '0';
    signal fb_a_data : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal fb_b_addr : natural range 0 to BMP_WORDS - 1 := 0;
    signal fb_b_wdata : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal fb_b_we : std_logic := '0';
    signal fb_b_data : std_logic_vector(15 downto 0) :=
        (others => '0');

    signal gfx_enable_r : std_logic := '0';
    signal gfx_addr_r : natural range 0 to BMP_WORDS - 1 := 0;
    signal gfx_pal_idx_r : natural range 0 to 15 := 0;
    signal gfx_palette_r : palette444_t := PALETTE_DEFAULT;
    signal gfx_scroll_x_r : natural range 0 to BMP_W - 1 := 0;
    signal gfx_scroll_y_r : natural range 0 to BMP_H - 1 := 0;
    signal gfx_frame_r : unsigned(15 downto 0) := (others => '0');
    signal gfx_clear_busy_r : std_logic := '0';
    signal gfx_clear_addr_r : natural range 0 to BMP_WORDS - 1 := 0;
    -- port-B hold after any GFX register access, so GFX_DATA
    -- readback stays valid while the text FSM is frozen out
    signal gfx_hold_r : natural range 0 to 31 := 0;

    -- scanout position counters for the current fetch pixel
    -- (hcnt, vcnt): bitmap column/row and the x3 sub-pixel phase
    signal bmp_col : natural range 0 to BMP_W - 1 := 0;
    signal bmp_row : natural range 0 to BMP_H - 1 := 0;
    signal bmp_subx : natural range 0 to 2 := 0;
    signal bmp_suby : natural range 0 to 2 := 0;
    signal bmp_sx : natural range 0 to BMP_W - 1 := 0;
    signal bmp_in : std_logic := '0';

    -- bitmap pipeline, aligned with the text pipeline stages
    signal p1_bmp_nibble : natural range 0 to 3 := 0;
    signal p1_in_bmp : std_logic := '0';
    signal p1_bmp_en : std_logic := '0';
    signal p2_bmp_word : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal p2_bmp_nibble : natural range 0 to 3 := 0;
    signal p2_in_bmp : std_logic := '0';
    signal p2_bmp_en : std_logic := '0';
begin
    CURSOR_RDATA <= std_logic_vector(to_unsigned(cursor_r, 16));
    ATTR_RDATA <= attr_r;
    BUSY <= '1' when fsm /= IDLE or q_count > 0 else '0';
    OVERFLOW <= overflow_r;
    DE <= de_r;
    HSYNC <= hsync_r;
    VSYNC <= vsync_r;
    FRAME <= '1' when hcnt = 0 and vcnt = 0 else '0';
    DBG_RGB <= rgb;

    -- bitmap register readback
    GFX_CTRL_RDATA <= x"000" & "00" & gfx_clear_busy_r &
                      gfx_enable_r;
    GFX_ADDR_RDATA <= std_logic_vector(
        to_unsigned(gfx_addr_r, 16));
    GFX_DATA_RDATA <= fb_b_data when gfx_clear_busy_r = '0'
                      else (others => '0');
    GFX_PAL_IDX_RDATA <= std_logic_vector(
        to_unsigned(gfx_pal_idx_r, 16));
    GFX_PAL_DATA_RDATA <= x"0" & gfx_palette_r(gfx_pal_idx_r);
    GFX_SCROLL_X_RDATA <= std_logic_vector(
        to_unsigned(gfx_scroll_x_r, 16));
    GFX_SCROLL_Y_RDATA <= std_logic_vector(
        to_unsigned(gfx_scroll_y_r, 16));
    GFX_FRAME_RDATA <= std_logic_vector(gfx_frame_r);

    -- Framebuffer port B arbitration. Priority: clear FSM,
    -- then CPU GFX_DATA write, then the text FSM (cell
    -- overlay, text mode only), else CPU GFX read address
    -- (continuous, so readback is valid while BUSY='0').
    -- gfx_steal freezes the text FSM for a cycle it would
    -- otherwise have used port B; it retries next cycle.
    fb_b_addr <= gfx_clear_addr_r when gfx_clear_busy_r = '1'
                 else gfx_addr_r when GFX_DATA_WE = '1'
                 else gfx_addr_r when gfx_hold_r > 0
                 else CELL_BASE + ram_b_addr
                      when fsm /= IDLE and gfx_enable_r = '0'
                 else gfx_addr_r;
    fb_b_wdata <= (others => '0') when gfx_clear_busy_r = '1'
                  else GFX_DATA_WDATA when GFX_DATA_WE = '1'
                  else ram_b_wdata;
    -- text write only when it actually owns port B: during a
    -- GFX hold the address mux points at gfx_addr_r, and an
    -- ungated ram_b_we would write the cell word there
    fb_b_we <= RESET_N and (gfx_clear_busy_r or GFX_DATA_WE or
               (ram_b_we and not gfx_enable_r and
                not gfx_steal));

    -- scanout fetch address: scrolled column/row with wrap.
    -- During a text clear, port A writes the second half of
    -- the cells (see header), overriding fetch/debug.
    process(hcnt, vcnt, bmp_col, bmp_row,
            gfx_scroll_x_r, gfx_scroll_y_r,
            gfx_enable_r, ram_a_addr, fsm, fsm_addr,
            blank_word, gfx_steal, RESET_N)
        variable sx : natural range 0 to 2 * BMP_W - 2;
        variable sy : natural range 0 to 2 * BMP_H - 2;
    begin
        sx := bmp_col + gfx_scroll_x_r;
        if sx >= BMP_W then
            sx := sx - BMP_W;
        end if;
        sy := bmp_row + gfx_scroll_y_r;
        if sy >= BMP_H then
            sy := sy - BMP_H;
        end if;
        bmp_sx <= sx;
        -- port A: clear second half, bitmap scanout, or
        -- text cell fetch (ram_a_addr includes debug steal
        -- and scroll-base translation)
        fb_a_wdata <= blank_word;
        if fsm = CLEAR_WR and gfx_enable_r = '0' then
            fb_a_addr <= CELL_BASE + fsm_addr + 1000;
            fb_a_we <= RESET_N and not gfx_steal;
        elsif gfx_enable_r = '1' then
            fb_a_addr <= sy * BMP_ROW_W + sx / 4;
            fb_a_we <= '0';
        else
            fb_a_addr <= CELL_BASE + ram_a_addr;
            fb_a_we <= '0';
        end if;
        if hcnt >= BMP_X_OFF and hcnt < BMP_X_OFF + 3 * BMP_W and
           vcnt < V_ACTIVE then
            bmp_in <= '1';
        else
            bmp_in <= '0';
        end if;
    end process;

    -- RAM addresses are combinational from counters/FSM state so
    -- the synchronous RAM read data aligns with the registered
    -- pipeline/FSM stage that consumes it.
    -- logical cell index (scanout or debug) translated by
    -- the scroll row offset to the physical cell index
    process(hcnt, vcnt, DBG_REQ, DBG_ADDR, scroll_base_r)
        variable idx : natural range 0 to 1999;
        variable phys : natural range 0 to 3919;
    begin
        idx := 0;
        if DBG_REQ = '1' then
            if to_integer(unsigned(DBG_ADDR)) > 1999 then
                idx := 1999;
            else
                idx := to_integer(unsigned(DBG_ADDR));
            end if;
        elsif hcnt >= X_OFF and hcnt < X_OFF + 640 and
              vcnt >= Y_OFF and vcnt < Y_OFF + 400 then
            idx := ((vcnt - Y_OFF) / 16) * 80 +
                   (hcnt - X_OFF) / 8;
        end if;
        phys := idx + scroll_base_r;
        if phys >= 2000 then
            phys := phys - 2000;
        end if;
        ram_a_addr <= phys;
    end process;

    process(fsm, op_r, fsm_addr, scroll_base_r)
        variable phys : natural range 0 to 3919;
    begin
        case fsm is
            when EXEC | PUT_COMMIT =>
                -- queued put: logical index translated by
                -- the scroll row offset at execute time
                phys := to_integer(
                    unsigned(op_r(26 downto 16))) +
                    scroll_base_r;
                if phys >= 2000 then
                    phys := phys - 2000;
                end if;
                ram_b_addr <= phys;
            when others =>
                -- SCROLL_BLANK/CLEAR_WR: fsm_addr is already
                -- the physical index
                ram_b_addr <= fsm_addr;
        end case;
        if fsm = PUT_COMMIT or fsm = SCROLL_BLANK or
           fsm = CLEAR_WR then
            ram_b_we <= '1';
        else
            ram_b_we <= '0';
        end if;
    end process;

    -- GFX port-B steal: text FSM freezes this cycle
    gfx_steal <= '1' when gfx_clear_busy_r = '1' or
                 GFX_DATA_WE = '1' or gfx_hold_r > 0 else '0';

    q_wr_en <= push_c when q_count < 64 else '0';

    -- Queue RAM: synchronous read at head, write at tail.
    -- Read-old on a same-address push/pop cannot happen:
    -- pushes to a full queue are dropped above.
    process(CLK)
    begin
        if rising_edge(CLK) then
            if q_wr_en = '1' then
                queue_mem(to_integer(q_tail)) <= entry_c;
            end if;
            q_rdata <= queue_mem(to_integer(q_head));
        end if;
    end process;

    -- putc / screen-control decode, combinational so the queue
    -- RAM write port is a clean synchronous-RAM shape. Cursor and
    -- attribute registers still update on the CPU write edge.
    process(PUTC_WE, PUTC_DATA, CTRL_WE, CTRL_WDATA,
            cursor_r, attr_r)
        variable v_cursor : natural range 0 to 4095;
        variable v_row : natural range 0 to 24;
        variable v_col : natural range 0 to 79;
    begin
        -- one divider for both \n and \r (was /80 and mod 80
        -- as separate circuits; logic fit, 24 Dec 2026)
        v_row := cursor_r / 80;
        v_col := cursor_r - v_row * 80;
        push_c <= '0';
        entry_c <= (others => '0');
        cursor_next_c <= cursor_r;
        cursor_we_c <= '0';
        if CTRL_WE = '1' and CTRL_WDATA(0) = '1' then
            entry_c <= '0' & "00000000000" & attr_r & x"01";
            push_c <= '1';
            cursor_next_c <= 0;
            cursor_we_c <= '1';
        elsif CTRL_WE = '1' and CTRL_WDATA(1) = '1' then
            entry_c <= '0' & "00000000000" & attr_r & x"00";
            push_c <= '1';
        elsif PUTC_WE = '1' then
            if PUTC_DATA = x"0A" then          -- \n
                v_cursor := (v_row + 1) * 80;
                if v_cursor >= 2000 then
                    entry_c <= '0' & "00000000000" & attr_r &
                               x"00";  -- scroll
                    push_c <= '1';
                    v_cursor := v_cursor - 80;
                end if;
                cursor_next_c <= v_cursor;
                cursor_we_c <= '1';
            elsif PUTC_DATA = x"0D" then       -- \r
                cursor_next_c <= cursor_r - v_col;
                cursor_we_c <= '1';
            elsif PUTC_DATA = x"08" then       -- \b
                if cursor_r > 0 then
                    cursor_next_c <= cursor_r - 1;
                    cursor_we_c <= '1';
                end if;
            elsif PUTC_DATA = x"09" then       -- \t
                v_cursor := (cursor_r / 8 + 1) * 8;
                if v_cursor > 1999 then
                    v_cursor := 1999;
                end if;
                cursor_next_c <= v_cursor;
                cursor_we_c <= '1';
            elsif unsigned(PUTC_DATA) >= 16#20# then
                if cursor_r = 1999 then
                    entry_c <= '1' &
                        std_logic_vector(
                            to_unsigned(cursor_r, 11)) &
                        attr_r & PUTC_DATA;
                    cursor_next_c <= 1999 - 80 + 1;
                else
                    entry_c <= '1' &
                        std_logic_vector(
                            to_unsigned(cursor_r, 11)) &
                        attr_r & PUTC_DATA;
                    cursor_next_c <= cursor_r + 1;
                end if;
                push_c <= '1';
                cursor_we_c <= '1';
            end if;
            -- other control codes ignored
        end if;
    end process;

    -- Framebuffer/cell-overlay RAM (see header). Port A data
    -- is bitmap scanout in bitmap mode and the fetched text
    -- cell (or debug cell) in text mode.
    framebuffer : entity work.f00_dp_ram16
        generic map (
            DEPTH => BMP_WORDS, INIT_VALUE => x"0000",
            USE_GOWIN_PRIMITIVES => USE_GOWIN_PRIMITIVES)
        port map (
            CLK => CLK,
            A_ADDR => fb_a_addr, A_WDATA => fb_a_wdata,
            A_WE => fb_a_we, A_RDATA => fb_a_data,
            B_ADDR => fb_b_addr, B_WDATA => fb_b_wdata,
            B_WE => fb_b_we, B_RDATA => fb_b_data);
    ram_a_data <= fb_a_data;

    ------------------------------------------------------------------
    -- Font ROM: one explicit Gowin DPB (776x16 packed, the
    -- 26th BSRAM block) on the board; behavioural read of the
    -- FONT constant in simulation. Same primitive shape and
    -- INIT_RAM row mapping as f00_dp_ram16 (UG285): row r
    -- holds words r*16..r*16+15, word k in bits 16k+15..16k,
    -- word w = FONT(2w+1) & FONT(2w) (odd row high byte).
    ------------------------------------------------------------------
    font_addr_c <= glyph_index(ram_a_data(7 downto 0)) * 8 +
                   p1_row / 2;
    font_data <= font_word(15 downto 8) when p2_row mod 2 = 1
                 else font_word(7 downto 0);

    gen_font_behav : if not USE_GOWIN_PRIMITIVES generate
    begin
        process(CLK)
        begin
            if rising_edge(CLK) then
                font_word <= FONT(font_addr_c * 2 + 1) &
                             FONT(font_addr_c * 2);
            end if;
        end process;
    end generate gen_font_behav;

    gen_font_gowin : if USE_GOWIN_PRIMITIVES generate
        -- Declaration per UG285 section 3.1, as in
        -- f00_dp_ram.vhd; bound by GowinSynthesis.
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

        function font_init_row(row : natural)
            return bit_vector is
            variable r : bit_vector(255 downto 0) :=
                (others => '0');
            variable w : natural;
        begin
            for k in 0 to 15 loop
                w := row * 16 + k;
                if w < 776 then
                    for b in 0 to 7 loop
                        r(k * 16 + b) :=
                            to_bit(FONT(w * 2)(b));
                        r(k * 16 + 8 + b) :=
                            to_bit(FONT(w * 2 + 1)(b));
                    end loop;
                end if;
            end loop;
            return r;
        end function;

        signal font_dob_unused : std_logic_vector(15 downto 0);
    begin
        u_font_dpb : DPB
            generic map (
                BIT_WIDTH_0 => 16, BIT_WIDTH_1 => 16,
                READ_MODE0 => '0', READ_MODE1 => '0',
                WRITE_MODE0 => "00", WRITE_MODE1 => "00",
                BLK_SEL_0 => "000", BLK_SEL_1 => "000",
                RESET_MODE => "SYNC",
                    INIT_RAM_00 => font_init_row(0),
                    INIT_RAM_01 => font_init_row(1),
                    INIT_RAM_02 => font_init_row(2),
                    INIT_RAM_03 => font_init_row(3),
                    INIT_RAM_04 => font_init_row(4),
                    INIT_RAM_05 => font_init_row(5),
                    INIT_RAM_06 => font_init_row(6),
                    INIT_RAM_07 => font_init_row(7),
                    INIT_RAM_08 => font_init_row(8),
                    INIT_RAM_09 => font_init_row(9),
                    INIT_RAM_0A => font_init_row(10),
                    INIT_RAM_0B => font_init_row(11),
                    INIT_RAM_0C => font_init_row(12),
                    INIT_RAM_0D => font_init_row(13),
                    INIT_RAM_0E => font_init_row(14),
                    INIT_RAM_0F => font_init_row(15),
                    INIT_RAM_10 => font_init_row(16),
                    INIT_RAM_11 => font_init_row(17),
                    INIT_RAM_12 => font_init_row(18),
                    INIT_RAM_13 => font_init_row(19),
                    INIT_RAM_14 => font_init_row(20),
                    INIT_RAM_15 => font_init_row(21),
                    INIT_RAM_16 => font_init_row(22),
                    INIT_RAM_17 => font_init_row(23),
                    INIT_RAM_18 => font_init_row(24),
                    INIT_RAM_19 => font_init_row(25),
                    INIT_RAM_1A => font_init_row(26),
                    INIT_RAM_1B => font_init_row(27),
                    INIT_RAM_1C => font_init_row(28),
                    INIT_RAM_1D => font_init_row(29),
                    INIT_RAM_1E => font_init_row(30),
                    INIT_RAM_1F => font_init_row(31),
                    INIT_RAM_20 => font_init_row(32),
                    INIT_RAM_21 => font_init_row(33),
                    INIT_RAM_22 => font_init_row(34),
                    INIT_RAM_23 => font_init_row(35),
                    INIT_RAM_24 => font_init_row(36),
                    INIT_RAM_25 => font_init_row(37),
                    INIT_RAM_26 => font_init_row(38),
                    INIT_RAM_27 => font_init_row(39),
                    INIT_RAM_28 => font_init_row(40),
                    INIT_RAM_29 => font_init_row(41),
                    INIT_RAM_2A => font_init_row(42),
                    INIT_RAM_2B => font_init_row(43),
                    INIT_RAM_2C => font_init_row(44),
                    INIT_RAM_2D => font_init_row(45),
                    INIT_RAM_2E => font_init_row(46),
                    INIT_RAM_2F => font_init_row(47),
                    INIT_RAM_30 => font_init_row(48),
                    INIT_RAM_31 => font_init_row(49),
                    INIT_RAM_32 => font_init_row(50),
                    INIT_RAM_33 => font_init_row(51),
                    INIT_RAM_34 => font_init_row(52),
                    INIT_RAM_35 => font_init_row(53),
                    INIT_RAM_36 => font_init_row(54),
                    INIT_RAM_37 => font_init_row(55),
                    INIT_RAM_38 => font_init_row(56),
                    INIT_RAM_39 => font_init_row(57),
                    INIT_RAM_3A => font_init_row(58),
                    INIT_RAM_3B => font_init_row(59),
                    INIT_RAM_3C => font_init_row(60),
                    INIT_RAM_3D => font_init_row(61),
                    INIT_RAM_3E => font_init_row(62),
                    INIT_RAM_3F => font_init_row(63))
            port map (
                DOA => font_word, DOB => font_dob_unused,
                CLKA => CLK, CLKB => CLK,
                CEA => '1', CEB => '1',
                OCEA => '1', OCEB => '1',
                RESETA => '0', RESETB => '0',
                WREA => '0', WREB => '0',
                ADA => std_logic_vector(
                           to_unsigned(font_addr_c, 10)) &
                       "0000",
                ADB => (others => '0'),
                BLKSELA => "000", BLKSELB => "000",
                DIA => (others => '0'),
                DIB => (others => '0'));
    end generate gen_font_gowin;

    ------------------------------------------------------------------
    -- Bitmap registers + clear FSM. Simultaneous writes to
    -- different registers cannot happen through the MMIO decode
    -- (one register per CPU access); where the order below
    -- matters it is noted.
    ------------------------------------------------------------------
    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            gfx_enable_r <= '0';
            gfx_addr_r <= 0;
            gfx_pal_idx_r <= 0;
            gfx_palette_r <= PALETTE_DEFAULT;
            gfx_scroll_x_r <= 0;
            gfx_scroll_y_r <= 0;
            gfx_frame_r <= (others => '0');
            gfx_clear_busy_r <= '0';
            gfx_clear_addr_r <= 0;
            fb_dirty_r <= '0';
            cell_clear_req_r <= '0';
            gfx_hold_r <= 0;
        elsif rising_edge(CLK) then
            -- frame counter: increments on the transition into
            -- (0,0); an explicit clear in the same cycle wins
            if GFX_FRAME_WE = '1' then
                gfx_frame_r <= (others => '0');
            elsif hcnt = H_TOTAL - 1 and vcnt = V_TOTAL - 1 then
                gfx_frame_r <= gfx_frame_r + 1;
            end if;

            -- clear FSM: one word per clock, 8960 clocks; the
            -- write itself is via framebuffer port B above
            if gfx_clear_busy_r = '1' then
                if gfx_clear_addr_r = BMP_WORDS - 1 then
                    gfx_clear_busy_r <= '0';
                    gfx_clear_addr_r <= 0;
                else
                    gfx_clear_addr_r <= gfx_clear_addr_r + 1;
                end if;
            end if;

            -- framebuffer writes destroy the overlaid text
            -- screen; leaving bitmap mode then requests a
            -- text clear (see header)
            if GFX_DATA_WE = '1' and gfx_clear_busy_r = '0' then
                fb_dirty_r <= '1';
            end if;
            if gfx_clear_busy_r = '1' then
                fb_dirty_r <= '1';
            end if;
            if cell_clear_ack = '1' then
                cell_clear_req_r <= '0';
            end if;
            if GFX_CTRL_WE = '1' or GFX_ADDR_WE = '1' or
               GFX_DATA_WE = '1' or GFX_DATA_RE = '1' then
                gfx_hold_r <= 31;
            elsif gfx_hold_r > 0 then
                gfx_hold_r <= gfx_hold_r - 1;
            end if;
            if GFX_CTRL_WE = '1' then
                gfx_enable_r <= GFX_CTRL_WDATA(0);
                if gfx_enable_r = '1' and
                   GFX_CTRL_WDATA(0) = '0' and
                   fb_dirty_r = '1' then
                    cell_clear_req_r <= '1';
                    fb_dirty_r <= '0';
                end if;
                if GFX_CTRL_WDATA(2) = '1' then
                    gfx_scroll_x_r <= 0;
                    gfx_scroll_y_r <= 0;
                end if;
                if GFX_CTRL_WDATA(1) = '1' and
                   gfx_clear_busy_r = '0' then
                    gfx_clear_busy_r <= '1';
                    gfx_clear_addr_r <= 0;
                end if;
            end if;

            -- data access auto-increment (ignored while clear
            -- is busy); an explicit address write wins over it
            if (GFX_DATA_WE = '1' or GFX_DATA_RE = '1') and
               gfx_clear_busy_r = '0' then
                if gfx_addr_r = BMP_WORDS - 1 then
                    gfx_addr_r <= 0;
                else
                    gfx_addr_r <= gfx_addr_r + 1;
                end if;
            end if;
            if GFX_ADDR_WE = '1' then
                gfx_addr_r <= mod_const(GFX_ADDR_WDATA,
                                        BMP_WORDS);
            end if;

            -- palette write auto-increments the index; an
            -- explicit index write wins over it
            if GFX_PAL_DATA_WE = '1' then
                gfx_palette_r(gfx_pal_idx_r) <=
                    GFX_PAL_DATA_WDATA(11 downto 0);
                if gfx_pal_idx_r = 15 then
                    gfx_pal_idx_r <= 0;
                else
                    gfx_pal_idx_r <= gfx_pal_idx_r + 1;
                end if;
            end if;
            if GFX_PAL_IDX_WE = '1' then
                gfx_pal_idx_r <= to_integer(unsigned(
                    GFX_PAL_IDX_WDATA(3 downto 0)));
            end if;

            -- explicit scroll writes win over reset-scroll
            if GFX_SCROLL_X_WE = '1' then
                gfx_scroll_x_r <= mod_const(
                    GFX_SCROLL_X_WDATA, BMP_W);
            end if;
            if GFX_SCROLL_Y_WE = '1' then
                gfx_scroll_y_r <= mod_const(
                    GFX_SCROLL_Y_WDATA, BMP_H);
            end if;
        end if;
    end process;

    ------------------------------------------------------------------
    -- CPU-side registers + queue push + operation FSM.
    -- The FSM holds while bitmap mode is on (cell overlay is
    -- framebuffer then) and freezes for a cycle when a GFX
    -- write / framebuffer clear steals port B.
    cell_clear_ack <= '1' when fsm = IDLE and
                      cell_clear_req_r = '1' and
                      gfx_enable_r = '0' else '0';
    process(CLK, RESET_N)
    begin
        if RESET_N = '0' then
            cursor_r <= 0;
            attr_r <= x"07";
            q_head <= (others => '0');
            q_tail <= (others => '0');
            q_count <= 0;
            overflow_r <= '0';
            -- fsm/fsm_addr/boot_clear_done_r are reset
            -- synchronously in the FSM process below: reading
            -- boot_clear_done_r in this async branch made a
            -- logical loop fsm -> boot_clear_done_r -> fsm
            -- (Gowin AG0100/AG0101, EX4749/EX4387 sensitivity
            -- warnings, 24 Dec 2026).
        elsif rising_edge(CLK) then
            if ATTR_WE = '1' then
                attr_r <= ATTR_WDATA;
            end if;
            if CURSOR_WE = '1' then
                if unsigned(CURSOR_WDATA) > 1999 then
                    cursor_r <= 1999;
                else
                    cursor_r <= to_integer(unsigned(CURSOR_WDATA));
                end if;
            elsif cursor_we_c = '1' then
                cursor_r <= cursor_next_c;
            end if;

            -- queue push/pop accounting (FSM pops in IDLE,
            -- text mode, no pending overlay clear; the RAM
            -- write itself is via q_wr_en). Pushes to a full
            -- queue drop even when a pop frees a slot that
            -- cycle (see queue declaration).
            if push_c = '1' and fsm = IDLE and q_count > 0 and
               gfx_enable_r = '0' and cell_clear_req_r = '0' then
                if q_count < 64 then
                    q_tail <= q_tail + 1;
                    q_head <= q_head + 1;
                    -- count unchanged
                else
                    q_head <= q_head + 1;
                    q_count <= q_count - 1;
                    overflow_r <= '1';
                end if;
            elsif push_c = '1' then
                if q_count < 64 then
                    q_tail <= q_tail + 1;
                    q_count <= q_count + 1;
                else
                    overflow_r <= '1';  -- operation dropped
                end if;
            elsif fsm = IDLE and q_count > 0 and
                  gfx_enable_r = '0' and
                  cell_clear_req_r = '0' then
                q_head <= q_head + 1;
                q_count <= q_count - 1;
            end if;

        end if;
    end process;

    -- Operation FSM, synchronous reset (see above): reset
    -- restarts the boot clear only if it never finished;
    -- later resets preserve the screen. fb_b_we is gated by
    -- RESET_N, so the one-cycle reset latency writes nothing.
    -- blank_word/ram_b_wdata keep declaration init x"0720"
    -- (async-reset assignment warned DI0002); no queued op
    -- can change them before boot clear finishes, and later
    -- clears preload them.
    process(CLK)
    begin
        if rising_edge(CLK) then
            if RESET_N = '0' then
                fsm_addr <= 0;
                if boot_clear_done_r = '0' then
                    -- framebuffer init is zero, not blank
                    -- cells: clear the overlay once at
                    -- configuration
                    fsm <= CLEAR_WR;
                else
                    fsm <= IDLE;
                end if;
            else
            ------------------------------------------------------
            -- operation FSM. q_rdata is the synchronous queue
            -- read of q_head, valid while IDLE with q_count > 0
            -- (head only moves when an operation is taken).
            ------------------------------------------------------
            if gfx_enable_r = '0' then
            case fsm is
                when IDLE =>
                    if cell_clear_req_r = '1' then
                        fsm_addr <= 0;
                        scroll_base_r <= 0;
                        blank_word <= attr_r & x"20";
                        ram_b_wdata <= attr_r & x"20";
                        fsm <= CLEAR_WR;
                    elsif q_count > 0 then
                        fsm <= QFETCH;
                    end if;
                when QFETCH =>
                    -- q_rdata now holds the popped entry
                    op_r <= q_rdata;
                    blank_word <= q_rdata(15 downto 8) & x"20";
                    fsm <= EXEC;
                when EXEC =>
                    if gfx_steal = '0' then
                        if op_r(27) = '1' then  -- put
                            ram_b_wdata <= op_r(15 downto 0);
                            fsm <= PUT_COMMIT;
                        elsif op_r(0) = '0' then  -- scroll
                            -- row-offset scroll: advance the
                            -- base, blank the new bottom row
                            -- (physical start below)
                            -- new bottom row is the old top
                            -- row: physical start = old base
                            fsm_addr <= scroll_base_r;
                            if scroll_base_r = 1920 then
                                scroll_base_r <= 0;
                            else
                                scroll_base_r <=
                                    scroll_base_r + 80;
                            end if;
                            blank_cnt <= 0;
                            ram_b_wdata <= blank_word;
                            fsm <= SCROLL_BLANK;
                        else                      -- clear
                            fsm_addr <= 0;
                            scroll_base_r <= 0;
                            ram_b_wdata <= blank_word;
                            fsm <= CLEAR_WR;
                        end if;
                    end if;
                when PUT_COMMIT =>
                    if gfx_steal = '0' then
                        if op_r(26 downto 16) =
                           std_logic_vector(
                               to_unsigned(1999, 11)) then
                            -- put at last cell: then scroll
                            -- (the put itself wrote with the
                            -- old base this cycle)
                            -- new bottom row is the old top
                            -- row: physical start = old base
                            fsm_addr <= scroll_base_r;
                            if scroll_base_r = 1920 then
                                scroll_base_r <= 0;
                            else
                                scroll_base_r <=
                                    scroll_base_r + 80;
                            end if;
                            blank_cnt <= 0;
                            ram_b_wdata <= blank_word;
                            fsm <= SCROLL_BLANK;
                        else
                            fsm <= IDLE;
                        end if;
                    end if;
                when SCROLL_BLANK =>
                    ram_b_wdata <= blank_word;
                    if gfx_steal = '0' then
                        if blank_cnt = 79 then
                            fsm <= IDLE;
                        else
                            fsm_addr <= fsm_addr + 1;
                            blank_cnt <= blank_cnt + 1;
                        end if;
                    end if;
                when CLEAR_WR =>
                    -- two cells per clock: port B writes
                    -- fsm_addr, port A fsm_addr + 1000
                    ram_b_wdata <= blank_word;
                    if gfx_steal = '0' then
                        if fsm_addr = 999 then
                            boot_clear_done_r <= '1';
                            fsm <= IDLE;
                        else
                            fsm_addr <= fsm_addr + 1;
                        end if;
                    end if;
                end case;
            end if;
            end if;
        end if;
    end process;

    ------------------------------------------------------------------
    -- Video timing + fetch pipeline
    ------------------------------------------------------------------
    process(CLK, RESET_N)
        variable in_text : boolean;
        variable cell_idx : natural range 0 to 1999;
        variable cell : std_logic_vector(15 downto 0);
        variable fg, bg : std_logic_vector(23 downto 0);
        variable pixel_on : std_logic;
        variable bmp_idx : std_logic_vector(3 downto 0);
    begin
        if RESET_N = '0' then
            hcnt <= 0;
            vcnt <= 0;
            frame_cnt <= (others => '0');
            p1_de <= '0'; p2_de <= '0'; de_r <= '0';
            p1_hsync <= '1'; p2_hsync <= '1'; hsync_r <= '1';
            p1_vsync <= '1'; p2_vsync <= '1'; vsync_r <= '1';
            rgb <= (others => '0');
            bmp_col <= 0;
            bmp_row <= 0;
            bmp_subx <= 0;
            bmp_suby <= 0;
            p1_in_bmp <= '0';
            p1_bmp_en <= '0';
            p2_in_bmp <= '0';
            p2_bmp_en <= '0';
            dbg_pending <= '0';
            DBG_DATA <= (others => '0');
        elsif rising_edge(CLK) then
            -- counters
            if hcnt = H_TOTAL - 1 then
                hcnt <= 0;
                if vcnt = V_TOTAL - 1 then
                    vcnt <= 0;
                    frame_cnt <= frame_cnt + 1;
                else
                    vcnt <= vcnt + 1;
                end if;
            else
                hcnt <= hcnt + 1;
            end if;

            -- bitmap column/row counters advance to the next
            -- fetch pixel (x3 scaling: one bitmap pixel per
            -- three screen pixels / lines)
            if hcnt = BMP_X_OFF - 1 then
                bmp_col <= 0;
                bmp_subx <= 0;
            elsif hcnt >= BMP_X_OFF and
                  hcnt < BMP_X_OFF + 3 * BMP_W - 1 then
                if bmp_subx = 2 then
                    bmp_subx <= 0;
                    bmp_col <= bmp_col + 1;
                else
                    bmp_subx <= bmp_subx + 1;
                end if;
            end if;
            if hcnt = H_TOTAL - 1 then
                if vcnt = V_TOTAL - 1 then
                    bmp_row <= 0;
                    bmp_suby <= 0;
                elsif vcnt < V_ACTIVE - 1 then
                    if bmp_suby = 2 then
                        bmp_suby <= 0;
                        bmp_row <= bmp_row + 1;
                    else
                        bmp_suby <= bmp_suby + 1;
                    end if;
                end if;
            end if;

            -- stage 0: fetch address for pixel (hcnt, vcnt)
            in_text := hcnt >= X_OFF and hcnt < X_OFF + 640 and
                       vcnt >= Y_OFF and vcnt < Y_OFF + 400;
            if in_text then
                cell_idx := ((vcnt - Y_OFF) / 16) * 80 +
                            (hcnt - X_OFF) / 8;
            else
                cell_idx := 0;
            end if;
            if DBG_REQ = '1' then
                dbg_pending <= '1';
            else
                dbg_pending <= '0';
            end if;
            p1_h <= hcnt;
            p1_v <= vcnt;
            p1_bmp_nibble <= bmp_sx mod 4;
            p1_in_bmp <= bmp_in;
            p1_bmp_en <= gfx_enable_r;
            if in_text then
                p1_charx <= (hcnt - X_OFF) mod 8;
                p1_row <= (vcnt - Y_OFF) mod 16;
                p1_in_text <= '1';
                if cell_idx = cursor_r then
                    p1_cursor <= '1';
                else
                    p1_cursor <= '0';
                end if;
            else
                p1_in_text <= '0';
                p1_cursor <= '0';
            end if;
            if hcnt < H_ACTIVE and vcnt < V_ACTIVE then
                p1_de <= '1';
            else
                p1_de <= '0';
            end if;
            if hcnt >= H_ACTIVE + H_FP and
               hcnt < H_ACTIVE + H_FP + H_SYNC then
                p1_hsync <= '0';
            else
                p1_hsync <= '1';
            end if;
            if vcnt >= V_ACTIVE + V_FP and
               vcnt < V_ACTIVE + V_FP + V_SYNC then
                p1_vsync <= '0';
            else
                p1_vsync <= '1';
            end if;

            -- stage 1: cell data arrived; start font fetch
            cell := ram_a_data;
            if dbg_pending = '1' then
                DBG_DATA <= ram_a_data;
            end if;
            -- font ROM address is combinational from
            -- ram_a_data/p1_row (font_addr_c below); its
            -- synchronous output lands in this stage
            p2_attr <= cell(15 downto 8);
            p2_charx <= p1_charx;
            p2_row <= p1_row;
            p2_in_text <= p1_in_text;
            p2_cursor <= p1_cursor;
            p2_h <= p1_h;
            p2_v <= p1_v;
            p2_de <= p1_de;
            p2_hsync <= p1_hsync;
            p2_vsync <= p1_vsync;
            p2_bmp_word <= fb_a_data;
            p2_bmp_nibble <= p1_bmp_nibble;
            p2_in_bmp <= p1_in_bmp;
            p2_bmp_en <= p1_bmp_en;

            -- stage 2: font byte arrived; compose pixel
            fg := palette(p2_attr(3 downto 0));
            bg := palette('0' & p2_attr(6 downto 4));
            pixel_on := font_data(7 - p2_charx);
            if p2_attr(7) = '1' and frame_cnt(5) = '1' then
                pixel_on := '0';  -- blink phase: foreground hidden
            end if;
            if p2_cursor = '1' and p2_row >= 14 then
                pixel_on := '1';  -- cursor underline
            end if;
            bmp_idx := p2_bmp_word(p2_bmp_nibble * 4 + 3 downto
                                   p2_bmp_nibble * 4);
            if p2_bmp_en = '1' then
                if p2_in_bmp = '1' then
                    rgb <= expand444(gfx_palette_r(
                        to_integer(unsigned(bmp_idx))));
                else
                    -- side borders: palette colour 0
                    rgb <= expand444(gfx_palette_r(0));
                end if;
            elsif p2_in_text = '0' then
                rgb <= x"101018";  -- border
            elsif pixel_on = '1' then
                rgb <= fg;
            else
                rgb <= bg;
            end if;
            de_r <= p2_de;
            hsync_r <= p2_hsync;
            vsync_r <= p2_vsync;
            -- HDMI island symbols for this pixel; delayed one
            -- more cycle below to align with encoder outputs
            island_mode_r <= sched_mode;
            island_r <= sched_r;
            island_g <= sched_g;
            island_b <= sched_b;
            island_mode_d <= island_mode_r;
            island_rd <= island_r;
            island_gd <= island_g;
            island_bd <= island_b;
        end if;
    end process;

    hdmi_audio : entity work.f00_hdmi_audio
        port map (CLK => CLK, RESET_N => RESET_N,
                  POS_H => p2_h, POS_V => p2_v,
                  HSYNC => p2_hsync, VSYNC => p2_vsync,
                  SAMPLE_L => AUDIO_L, SAMPLE_R => AUDIO_R,
                  SAMPLE_VALID => AUDIO_VALID,
                  MODE => sched_mode,
                  SYM_R => sched_r, SYM_G => sched_g,
                  SYM_B => sched_b,
                  FIFO_OVERFLOW => AUDIO_OVERFLOW);

    -- preamble control tokens: data island CTL=0101 (CTL0 and
    -- CTL2 set), video preamble CTL=0001 (CTL0 only)
    ctrl_g <= "01" when island_mode_r = "001" or
                        island_mode_r = "010" else "00";
    ctrl_r <= "01" when island_mode_r = "001" else "00";

    -- guard band / packet symbols bypass the TMDS encoders
    TMDS_R <= island_rd when island_mode_d = "011" or
                             island_mode_d = "100" or
                             island_mode_d = "101"
              else enc_r_out;
    TMDS_G <= island_gd when island_mode_d = "011" or
                             island_mode_d = "100" or
                             island_mode_d = "101"
              else enc_g_out;
    TMDS_B <= island_bd when island_mode_d = "011" or
                             island_mode_d = "100" or
                             island_mode_d = "101"
              else enc_b_out;

    enc_r : entity work.f00_tmds_encoder
        port map (CLK => CLK, RESET_N => RESET_N,
                  DATA => rgb(23 downto 16), CTRL => ctrl_r,
                  DE => de_r, TMDS => enc_r_out);
    enc_g : entity work.f00_tmds_encoder
        port map (CLK => CLK, RESET_N => RESET_N,
                  DATA => rgb(15 downto 8), CTRL => ctrl_g,
                  DE => de_r, TMDS => enc_g_out);
    enc_b : entity work.f00_tmds_encoder
        port map (CLK => CLK, RESET_N => RESET_N,
                  DATA => rgb(7 downto 0),
                  CTRL => vsync_r & hsync_r,
                  DE => de_r, TMDS => enc_b_out);
end architecture rtl;
