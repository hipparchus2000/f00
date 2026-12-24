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
-- a packed cell RAM (4 cells per 64-bit word, 500 words): scroll
-- copies 480 words + blanks 20 (~1000 clocks), clear writes 500
-- words. Cursor and attribute registers update immediately on the
-- CPU write, and queued operations carry their target cell index,
-- so software-visible state is never behind the queue; the queue
-- (256 entries) absorbs a full scroll's worth of unrolled STOREs.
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
-- (8960x16 = 143,360 bits; expect 9 Gowin 18Kbit BSRAM blocks).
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

    -- font ROM: 97 glyphs x 16 rows x 8 bits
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

    function palette(idx : std_logic_vector(3 downto 0))
        return std_logic_vector is  -- RGB888, VGA palette
    begin
        case idx is
            when x"0" => return x"000000";
            when x"1" => return x"0000AA";
            when x"2" => return x"00AA00";
            when x"3" => return x"00AAAA";
            when x"4" => return x"AA0000";
            when x"5" => return x"AA00AA";
            when x"6" => return x"AA5500";
            when x"7" => return x"AAAAAA";
            when x"8" => return x"555555";
            when x"9" => return x"5555FF";
            when x"A" => return x"55FF55";
            when x"B" => return x"55FFFF";
            when x"C" => return x"FF5555";
            when x"D" => return x"FF55FF";
            when x"E" => return x"FFFF55";
            when others => return x"FFFFFF";
        end case;
    end function;

    -- packed cell RAM: 500 words x 64 bits, 4 cells per word,
    -- cell = attr(15:8) & char(7:0), lane i at bits 16i+15..16i.
    -- Port A: display/debug read. Port B: FSM read/write.
    -- Split into 16-bit lanes: a single 64-bit array is wider
    -- than a Gowin BSRAM port and synthesis falls back to
    -- 32,768 DFFs instead of inferring block RAM.
    type cell_lane_t is array (0 to 499)
        of std_logic_vector(15 downto 0);
    signal cell_ram0 : cell_lane_t := (others => x"0720");
    signal cell_ram1 : cell_lane_t := (others => x"0720");
    signal cell_ram2 : cell_lane_t := (others => x"0720");
    signal cell_ram3 : cell_lane_t := (others => x"0720");
    signal ram_a_addr : natural range 0 to 499 := 0;
    signal ram_a_data : std_logic_vector(63 downto 0) :=
        (others => '0');
    signal ram_b_addr : natural range 0 to 499 := 0;
    signal ram_b_wdata : std_logic_vector(63 downto 0) :=
        (others => '0');
    signal ram_b_we : std_logic := '0';
    signal ram_b_data : std_logic_vector(63 downto 0) :=
        (others => '0');

    -- operation queue: op(31:30) index(29:19) attr(18:11) char(10:3)
    -- op: 00 put, 01 put+scroll, 10 scroll, 11 clear
    type queue_t is array (0 to 255) of std_logic_vector(31 downto 0);
    signal queue_ram : queue_t := (others => (others => '0'));
    signal q_head, q_tail : unsigned(7 downto 0) := (others => '0');
    signal q_count : natural range 0 to 256 := 0;
    signal q_rdata : std_logic_vector(31 downto 0) := (others => '0');
    signal overflow_r : std_logic := '0';

    signal cursor_r : natural range 0 to 1999 := 0;
    -- combinational putc/ctrl decode (queue write port)
    signal push_c : std_logic := '0';
    signal entry_c : std_logic_vector(31 downto 0) :=
        (others => '0');
    signal cursor_next_c : natural range 0 to 1999 := 0;
    signal cursor_we_c : std_logic := '0';
    signal q_wr_en : std_logic := '0';
    signal attr_r : std_logic_vector(7 downto 0) := x"07";

    type fsm_t is (IDLE, QFETCH, EXEC, PUT_WR, PUT_COMMIT,
                   SCROLL_RD, SCROLL_WR, SCROLL_COMMIT,
                   SCROLL_BLANK, CLEAR_WR);
    signal fsm : fsm_t := IDLE;
    signal op_r : std_logic_vector(31 downto 0) := (others => '0');
    signal fsm_addr : natural range 0 to 499 := 0;
    signal blank_word : std_logic_vector(63 downto 0) :=
        (others => '0');

    -- timing counters (fetch position; outputs lag by pipeline)
    signal hcnt : natural range 0 to H_TOTAL - 1 := 0;
    signal vcnt : natural range 0 to V_TOTAL - 1 := 0;
    signal frame_cnt : unsigned(5 downto 0) := (others => '0');

    -- pipeline stage 1 (cell fetch result)
    signal p1_lane : natural range 0 to 3 := 0;
    signal p1_charx : natural range 0 to 7 := 0;
    signal p1_row : natural range 0 to 15 := 0;
    signal p1_in_text : std_logic := '0';
    signal p1_cursor : std_logic := '0';
    signal p1_de, p1_hsync, p1_vsync : std_logic := '0';
    signal dbg_lane : natural range 0 to 3 := 0;
    signal dbg_pending : std_logic := '0';

    -- pipeline stage 2 (font fetch)
    signal font_data : std_logic_vector(7 downto 0) := (others => '0');
    signal p2_charx : natural range 0 to 7 := 0;
    signal p2_attr : std_logic_vector(7 downto 0) := x"07";
    signal p2_in_text : std_logic := '0';
    signal p2_cursor : std_logic := '0';
    signal p2_row : natural range 0 to 15 := 0;
    signal p2_de, p2_hsync, p2_vsync : std_logic := '0';

    signal rgb : std_logic_vector(23 downto 0) := (others => '0');
    signal de_r, hsync_r, vsync_r : std_logic := '0';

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
        variable r : natural := 0;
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

    -- Byte lanes split into depth halves for Gowin BSRAM
    -- inference: 8960-deep arrays fell back to DFFs (a single
    -- 8960x16 array used 262,144 DFFs; 8960x8 lanes still
    -- used 131,072 DFFs each, beyond one BSRAM depth config).
    -- Four 4480x8 arrays infer as BSRAM like cell_ram.
    constant FB_HALF : natural := BMP_WORDS / 2;  -- 4480
    type fb_lane_t is array (0 to FB_HALF - 1)
        of std_logic_vector(7 downto 0);
    signal fb_ram0_lo : fb_lane_t := (others => (others => '0'));
    signal fb_ram1_lo : fb_lane_t := (others => (others => '0'));
    signal fb_ram0_hi : fb_lane_t := (others => (others => '0'));
    signal fb_ram1_hi : fb_lane_t := (others => (others => '0'));
    signal fb_a_local : natural range 0 to FB_HALF - 1 := 0;
    signal fb_b_local : natural range 0 to FB_HALF - 1 := 0;
    signal fb_a_hi_r : std_logic := '0';
    signal fb_b_hi_r : std_logic := '0';
    signal fb_a_lo_data : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal fb_a_hi_data : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal fb_b_lo_data : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal fb_b_hi_data : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal fb_a_addr : natural range 0 to BMP_WORDS - 1 := 0;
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

    -- scanout position counters for the current fetch pixel
    -- (hcnt, vcnt): bitmap column/row and the x3 sub-pixel phase
    signal bmp_col : natural range 0 to BMP_W - 1 := 0;
    signal bmp_row : natural range 0 to BMP_H - 1 := 0;
    signal bmp_subx : natural range 0 to 2 := 0;
    signal bmp_suby : natural range 0 to 2 := 0;
    signal bmp_sx : natural range 0 to BMP_W - 1 := 0;
    signal bmp_sy : natural range 0 to BMP_H - 1 := 0;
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

    -- framebuffer port B: CPU access, borrowed by clear FSM
    fb_b_addr <= gfx_clear_addr_r when gfx_clear_busy_r = '1'
                 else gfx_addr_r;
    fb_b_wdata <= (others => '0') when gfx_clear_busy_r = '1'
                  else GFX_DATA_WDATA;
    fb_b_we <= RESET_N and (gfx_clear_busy_r or GFX_DATA_WE);
    fb_a_local <= fb_a_addr - FB_HALF when fb_a_addr >= FB_HALF
                  else fb_a_addr;
    fb_b_local <= fb_b_addr - FB_HALF when fb_b_addr >= FB_HALF
                  else fb_b_addr;
    fb_a_data <= fb_a_hi_data when fb_a_hi_r = '1'
                 else fb_a_lo_data;
    fb_b_data <= fb_b_hi_data when fb_b_hi_r = '1'
                 else fb_b_lo_data;

    -- scanout fetch address: scrolled column/row with wrap
    process(hcnt, vcnt, bmp_col, bmp_row,
            gfx_scroll_x_r, gfx_scroll_y_r)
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
        bmp_sy <= sy;
        fb_a_addr <= sy * BMP_ROW_W + sx / 4;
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
    process(hcnt, vcnt, DBG_REQ, DBG_ADDR)
        variable idx : natural range 0 to 1999;
    begin
        if DBG_REQ = '1' then
            ram_a_addr <= to_integer(unsigned(DBG_ADDR)) / 4;
        else
            if hcnt >= X_OFF and hcnt < X_OFF + 640 and
               vcnt >= Y_OFF and vcnt < Y_OFF + 400 then
                idx := ((vcnt - Y_OFF) / 16) * 80 +
                       (hcnt - X_OFF) / 8;
            else
                idx := 0;
            end if;
            ram_a_addr <= idx / 4;
        end if;
    end process;

    process(fsm, op_r, fsm_addr)
    begin
        case fsm is
            when EXEC | PUT_WR | PUT_COMMIT =>
                ram_b_addr <= to_integer(
                    unsigned(op_r(29 downto 19))) / 4;
            when SCROLL_RD =>
                ram_b_addr <= fsm_addr + 20;
            when others =>
                ram_b_addr <= fsm_addr;
        end case;
        if fsm = PUT_COMMIT or fsm = SCROLL_COMMIT or
           fsm = SCROLL_BLANK or fsm = CLEAR_WR then
            ram_b_we <= '1';
        else
            ram_b_we <= '0';
        end if;
    end process;

    q_wr_en <= push_c when (q_count < 256 or
                            (fsm = IDLE and q_count > 0))
               else '0';

    -- putc / screen-control decode, combinational so the queue
    -- RAM write port is a clean synchronous-RAM shape. Cursor and
    -- attribute registers still update on the CPU write edge.
    process(PUTC_WE, PUTC_DATA, CTRL_WE, CTRL_WDATA,
            cursor_r, attr_r)
        variable v_cursor : natural range 0 to 4095;
    begin
        push_c <= '0';
        entry_c <= (others => '0');
        cursor_next_c <= cursor_r;
        cursor_we_c <= '0';
        if CTRL_WE = '1' and CTRL_WDATA(0) = '1' then
            entry_c <= "11" & "00000000000" & attr_r &
                       x"00" & "000";
            push_c <= '1';
            cursor_next_c <= 0;
            cursor_we_c <= '1';
        elsif CTRL_WE = '1' and CTRL_WDATA(1) = '1' then
            entry_c <= "10" & "00000000000" & attr_r &
                       x"00" & "000";
            push_c <= '1';
        elsif PUTC_WE = '1' then
            if PUTC_DATA = x"0A" then          -- \n
                v_cursor := (cursor_r / 80 + 1) * 80;
                if v_cursor >= 2000 then
                    entry_c <= "10" & "00000000000" & attr_r &
                               x"00" & "000";
                    push_c <= '1';
                    v_cursor := v_cursor - 80;
                end if;
                cursor_next_c <= v_cursor;
                cursor_we_c <= '1';
            elsif PUTC_DATA = x"0D" then       -- \r
                cursor_next_c <= cursor_r - (cursor_r mod 80);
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
                    entry_c <= "01" &
                        std_logic_vector(
                            to_unsigned(cursor_r, 11)) &
                        attr_r & PUTC_DATA & "000";
                    cursor_next_c <= 1999 - 80 + 1;
                else
                    entry_c <= "00" &
                        std_logic_vector(
                            to_unsigned(cursor_r, 11)) &
                        attr_r & PUTC_DATA & "000";
                    cursor_next_c <= cursor_r + 1;
                end if;
                push_c <= '1';
                cursor_we_c <= '1';
            end if;
            -- other control codes ignored
        end if;
    end process;

    -- cell RAM ports (synchronous read both ports)
    process(CLK)
    begin
        if rising_edge(CLK) then
            ram_a_data <= cell_ram3(ram_a_addr) &
                          cell_ram2(ram_a_addr) &
                          cell_ram1(ram_a_addr) &
                          cell_ram0(ram_a_addr);
            if ram_b_we = '1' then
                cell_ram0(ram_b_addr) <= ram_b_wdata(15 downto 0);
                cell_ram1(ram_b_addr) <= ram_b_wdata(31 downto 16);
                cell_ram2(ram_b_addr) <= ram_b_wdata(47 downto 32);
                cell_ram3(ram_b_addr) <= ram_b_wdata(63 downto 48);
            end if;
            ram_b_data <= cell_ram3(ram_b_addr) &
                          cell_ram2(ram_b_addr) &
                          cell_ram1(ram_b_addr) &
                          cell_ram0(ram_b_addr);
            if q_wr_en = '1' then
                queue_ram(to_integer(q_tail)) <= entry_c;
            end if;
            q_rdata <= queue_ram(to_integer(q_head));
            -- framebuffer: port A scanout read, port B CPU /
            -- clear read-write (read-old on a same-address
            -- write; the address auto-increments after a data
            -- write, so readback goes via a fresh GFX_ADDR)
            fb_a_lo_data <= fb_ram1_lo(fb_a_local) &
                            fb_ram0_lo(fb_a_local);
            fb_a_hi_data <= fb_ram1_hi(fb_a_local) &
                            fb_ram0_hi(fb_a_local);
            if fb_a_addr >= FB_HALF then
                fb_a_hi_r <= '1';
            else
                fb_a_hi_r <= '0';
            end if;
            if fb_b_we = '1' then
                if fb_b_addr >= FB_HALF then
                    fb_ram0_hi(fb_b_local) <=
                        fb_b_wdata(7 downto 0);
                    fb_ram1_hi(fb_b_local) <=
                        fb_b_wdata(15 downto 8);
                else
                    fb_ram0_lo(fb_b_local) <=
                        fb_b_wdata(7 downto 0);
                    fb_ram1_lo(fb_b_local) <=
                        fb_b_wdata(15 downto 8);
                end if;
            end if;
            fb_b_lo_data <= fb_ram1_lo(fb_b_local) &
                            fb_ram0_lo(fb_b_local);
            fb_b_hi_data <= fb_ram1_hi(fb_b_local) &
                            fb_ram0_hi(fb_b_local);
            if fb_b_addr >= FB_HALF then
                fb_b_hi_r <= '1';
            else
                fb_b_hi_r <= '0';
            end if;
        end if;
    end process;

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

            if GFX_CTRL_WE = '1' then
                gfx_enable_r <= GFX_CTRL_WDATA(0);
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
    -- CPU-side registers + queue push + operation FSM
    ------------------------------------------------------------------
    process(CLK, RESET_N)
        variable cell16 : std_logic_vector(15 downto 0);
        variable word : std_logic_vector(63 downto 0);
        variable lane : natural range 0 to 3;
    begin
        if RESET_N = '0' then
            cursor_r <= 0;
            attr_r <= x"07";
            q_head <= (others => '0');
            q_tail <= (others => '0');
            q_count <= 0;
            overflow_r <= '0';
            fsm <= IDLE;
            fsm_addr <= 0;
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

            -- queue push/pop accounting (FSM pops in IDLE; the
            -- RAM write itself is in the RAM process via q_wr_en)
            if push_c = '1' and fsm = IDLE and q_count > 0 then
                q_tail <= q_tail + 1;
                q_head <= q_head + 1;
                -- count unchanged
            elsif push_c = '1' then
                if q_count < 256 then
                    q_tail <= q_tail + 1;
                    q_count <= q_count + 1;
                else
                    overflow_r <= '1';  -- operation dropped
                end if;
            elsif fsm = IDLE and q_count > 0 then
                q_head <= q_head + 1;
                q_count <= q_count - 1;
            end if;

            ------------------------------------------------------
            -- operation FSM. q_rdata is the synchronous queue
            -- read of q_head, valid while IDLE with q_count > 0
            -- (head only moves when an operation is taken).
            ------------------------------------------------------
            case fsm is
                when IDLE =>
                    if q_count > 0 then
                        fsm <= QFETCH;
                    end if;
                when QFETCH =>
                    -- q_rdata now holds the popped entry
                    if true then
                        op_r <= q_rdata;
                        blank_word <=
                            (q_rdata(18 downto 11) & x"20") &
                            (q_rdata(18 downto 11) & x"20") &
                            (q_rdata(18 downto 11) & x"20") &
                            (q_rdata(18 downto 11) & x"20");
                        fsm <= EXEC;
                    end if;
                when EXEC =>
                    case op_r(31 downto 30) is
                        when "00" | "01" =>  -- put [then scroll]
                            -- ram_b_addr already presents the word
                            fsm <= PUT_WR;
                        when "10" =>         -- scroll
                            fsm_addr <= 0;
                            ram_b_wdata <= blank_word;
                            fsm <= SCROLL_RD;
                        when others =>       -- clear
                            fsm_addr <= 0;
                            ram_b_wdata <= blank_word;
                            fsm <= CLEAR_WR;
                    end case;
                when PUT_WR =>
                    -- ram_b_data now holds the packed word
                    word := ram_b_data;
                    lane := to_integer(
                        unsigned(op_r(29 downto 19))) mod 4;
                    cell16 := op_r(18 downto 11) &
                              op_r(10 downto 3);
                    word(lane * 16 + 15 downto lane * 16) := cell16;
                    ram_b_wdata <= word;
                    fsm <= PUT_COMMIT;
                when PUT_COMMIT =>
                    if op_r(31 downto 30) = "01" then
                        fsm_addr <= 0;
                        fsm <= SCROLL_RD;
                    else
                        fsm <= IDLE;
                    end if;
                when SCROLL_RD =>
                    -- ram_b_addr presents fsm_addr + 20 (one row)
                    fsm <= SCROLL_WR;
                when SCROLL_WR =>
                    ram_b_wdata <= ram_b_data;
                    fsm <= SCROLL_COMMIT;
                when SCROLL_COMMIT =>
                    if fsm_addr = 479 then
                        fsm_addr <= 480;
                        ram_b_wdata <= blank_word;
                        fsm <= SCROLL_BLANK;
                    else
                        fsm_addr <= fsm_addr + 1;
                        fsm <= SCROLL_RD;
                    end if;
                when SCROLL_BLANK =>
                    ram_b_wdata <= blank_word;
                    if fsm_addr = 499 then
                        fsm <= IDLE;
                    else
                        fsm_addr <= fsm_addr + 1;
                    end if;
                when CLEAR_WR =>
                    ram_b_wdata <= blank_word;
                    if fsm_addr = 499 then
                        fsm <= IDLE;
                    else
                        fsm_addr <= fsm_addr + 1;
                    end if;
            end case;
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
                dbg_lane <= to_integer(unsigned(DBG_ADDR)) mod 4;
                dbg_pending <= '1';
            else
                dbg_pending <= '0';
            end if;
            p1_h <= hcnt;
            p1_v <= vcnt;
            p1_bmp_nibble <= bmp_sx mod 4;
            p1_in_bmp <= bmp_in;
            p1_bmp_en <= gfx_enable_r;
            p1_lane <= cell_idx mod 4;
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
            cell := ram_a_data(p1_lane * 16 + 15 downto
                               p1_lane * 16);
            if dbg_pending = '1' then
                DBG_DATA <= ram_a_data(dbg_lane * 16 + 15 downto
                                       dbg_lane * 16);
            end if;
            font_data <= FONT(glyph_index(cell(7 downto 0)) * 16 +
                              p1_row);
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
