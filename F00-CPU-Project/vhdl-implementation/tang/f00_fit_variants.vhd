-- F00 Tang Nano 9K fit-measurement variant tops (24 Dec 2026).
-- NOT for programming: these exist so Gowin synthesis can
-- report per-component logic (the trial top only gives the
-- whole-design total, and f00_video_text needs its
-- USE_GOWIN_PRIMITIVES generic set, which a bare entity top
-- cannot do). Add this file to the Gowin project and select
-- the variant as top; the board/trial builds do not
-- instantiate any of these, so including the file is inert.
--
-- Measured repack3 components (Gowin, parent run 24 Dec):
--   CPU top 5191 LUT + 64 ALU + 36 SSRAM, of which MMU
--     4100 LUT + 2560 reg in context (standalone MMU:
--     389 LUT + 192 SSRAM + 19 reg -- async-reset tables
--     blocked SSRAM inference in context; fixed by
--     no-reset tables + separate valid bits, f00_mmu.vhd)
--   SD 718 LUT + 64 SSRAM; PS/2 267 + 25 ALU + 8 SSRAM
--     (+1 BSRAM standalone, now forced distributed);
--   AY 602 + 136 ALU; HDMI audio 790 + 12 ALU + 32 SSRAM;
--   UART 69 LUT. Video/SoC glue: use the tops below.
-- Logic total = LUT + ALU + 6*SSRAM (11200 = 9485 + 479 +
-- 206*6 at repack3; budget 8640, target <= 8000).
-- Repack5 whole-design: 8841 = 6737 LUT + 484 ALU +
-- 270 SSRAM (SSRAM at cap, +30 mapper-chosen conversion
-- over the 240 named; see tang/README "Logic fit").
-- Repack6 estimates ~7750 logic / ~238 SSRAM.
library IEEE;
use IEEE.std_logic_1164.all;

-- Video + HDMI audio + TMDS encoders, Gowin primitives on
-- (framebuffer 9 DPB + font 1 DPB; queue SSRAM).
entity f00_fit_video_top is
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
        AUDIO_VALID : in std_logic;
        AUDIO_OVERFLOW : out std_logic;
        -- bitmap mode CPU/MMIO side (pulses, decoded by wrapper;
        -- defaults keep text-only instantiations working)
        GFX_CTRL_WE     : in  std_logic;
        GFX_CTRL_WDATA  : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_CTRL_RDATA  : out std_logic_vector(15 downto 0);
        GFX_ADDR_WE     : in  std_logic;
        GFX_ADDR_WDATA  : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_ADDR_RDATA  : out std_logic_vector(15 downto 0);
        GFX_DATA_WE     : in  std_logic;
        GFX_DATA_WDATA  : in  std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_DATA_RE     : in  std_logic;
        GFX_DATA_RDATA  : out std_logic_vector(15 downto 0);
        GFX_PAL_IDX_WE  : in  std_logic;
        GFX_PAL_IDX_WDATA : in std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_PAL_IDX_RDATA : out std_logic_vector(15 downto 0);
        GFX_PAL_DATA_WE : in  std_logic;
        GFX_PAL_DATA_WDATA : in std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_PAL_DATA_RDATA : out std_logic_vector(15 downto 0);
        GFX_SCROLL_X_WE : in  std_logic;
        GFX_SCROLL_X_WDATA : in std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_SCROLL_X_RDATA : out std_logic_vector(15 downto 0);
        GFX_SCROLL_Y_WE : in  std_logic;
        GFX_SCROLL_Y_WDATA : in std_logic_vector(15 downto 0) :=
            (others => '0');
        GFX_SCROLL_Y_RDATA : out std_logic_vector(15 downto 0);
        GFX_FRAME_WE    : in  std_logic;
        GFX_FRAME_RDATA : out std_logic_vector(15 downto 0);
        -- registered pixel colour, aligned with DE (test/debug)
        DBG_RGB         : out std_logic_vector(23 downto 0)
    );
end entity f00_fit_video_top;

architecture rtl of f00_fit_video_top is
begin
    video : entity work.f00_video_text
        generic map (USE_GOWIN_PRIMITIVES => true)
        port map (
            CLK => CLK,
            RESET_N => RESET_N,
            PUTC_WE => PUTC_WE,
            PUTC_DATA => PUTC_DATA,
            CURSOR_WE => CURSOR_WE,
            CURSOR_WDATA => CURSOR_WDATA,
            CURSOR_RDATA => CURSOR_RDATA,
            CTRL_WE => CTRL_WE,
            CTRL_WDATA => CTRL_WDATA,
            ATTR_WE => ATTR_WE,
            ATTR_WDATA => ATTR_WDATA,
            ATTR_RDATA => ATTR_RDATA,
            BUSY => BUSY,
            OVERFLOW => OVERFLOW,
            DBG_ADDR => DBG_ADDR,
            DBG_REQ => DBG_REQ,
            DBG_DATA => DBG_DATA,
            TMDS_R => TMDS_R,
            TMDS_G => TMDS_G,
            TMDS_B => TMDS_B,
            HSYNC => HSYNC,
            VSYNC => VSYNC,
            DE => DE,
            FRAME => FRAME,
            AUDIO_L => AUDIO_L,
            AUDIO_R => AUDIO_R,
            AUDIO_VALID => AUDIO_VALID,
            AUDIO_OVERFLOW => AUDIO_OVERFLOW,
            GFX_CTRL_WE => GFX_CTRL_WE,
            GFX_CTRL_WDATA => GFX_CTRL_WDATA,
            GFX_CTRL_RDATA => GFX_CTRL_RDATA,
            GFX_ADDR_WE => GFX_ADDR_WE,
            GFX_ADDR_WDATA => GFX_ADDR_WDATA,
            GFX_ADDR_RDATA => GFX_ADDR_RDATA,
            GFX_DATA_WE => GFX_DATA_WE,
            GFX_DATA_WDATA => GFX_DATA_WDATA,
            GFX_DATA_RE => GFX_DATA_RE,
            GFX_DATA_RDATA => GFX_DATA_RDATA,
            GFX_PAL_IDX_WE => GFX_PAL_IDX_WE,
            GFX_PAL_IDX_WDATA => GFX_PAL_IDX_WDATA,
            GFX_PAL_IDX_RDATA => GFX_PAL_IDX_RDATA,
            GFX_PAL_DATA_WE => GFX_PAL_DATA_WE,
            GFX_PAL_DATA_WDATA => GFX_PAL_DATA_WDATA,
            GFX_PAL_DATA_RDATA => GFX_PAL_DATA_RDATA,
            GFX_SCROLL_X_WE => GFX_SCROLL_X_WE,
            GFX_SCROLL_X_WDATA => GFX_SCROLL_X_WDATA,
            GFX_SCROLL_X_RDATA => GFX_SCROLL_X_RDATA,
            GFX_SCROLL_Y_WE => GFX_SCROLL_Y_WE,
            GFX_SCROLL_Y_WDATA => GFX_SCROLL_Y_WDATA,
            GFX_SCROLL_Y_RDATA => GFX_SCROLL_Y_RDATA,
            GFX_FRAME_WE => GFX_FRAME_WE,
            GFX_FRAME_RDATA => GFX_FRAME_RDATA,
            DBG_RGB => DBG_RGB);
end architecture rtl;

library IEEE;
use IEEE.std_logic_1164.all;

-- SoC glue + CPU + SD + UART + PS/2, no video/AY/HDMI-audio
-- (VIDEO_ENABLE=false stub), PSRAM window stubbed, Gowin
-- primitives on (main RAM 16 DPB). Full trial minus this
-- minus f00_fit_video_top minus AY = glue + serialisers.
entity f00_fit_soc_novideo_top is
    port (
        CLK       : in  std_logic;
        RESET_N   : in  std_logic;
        INTERRUPT : in  std_logic;
        INT_ACK   : out std_logic;
        UART_RXD  : in  std_logic;
        UART_TXD  : out std_logic;
        SD_SCLK   : out std_logic;
        SD_MOSI   : out std_logic;
        SD_CS_N   : out std_logic;
        SD_MISO   : in  std_logic;
        PS2_CLK   : in  std_logic;
        PS2_DATA  : in  std_logic;
        LED       : out std_logic_vector(5 downto 0)
    );
end entity f00_fit_soc_novideo_top;

architecture rtl of f00_fit_soc_novideo_top is
begin
    soc : entity work.f00_tang_soc
        generic map (
            USE_GOWIN_PRIMITIVES => true,
            PSRAM_ENABLE => false,
            VIDEO_ENABLE => false)
        port map (
            CLK => CLK, RESET_N => RESET_N,
            INTERRUPT => INTERRUPT, INT_ACK => INT_ACK,
            UART_RXD => UART_RXD, UART_TXD => UART_TXD,
            SD_SCLK => SD_SCLK, SD_MOSI => SD_MOSI,
            SD_MISO => SD_MISO, SD_CS_N => SD_CS_N,
            PS2_CLK => PS2_CLK, PS2_DATA => PS2_DATA,
            TMDS_R => open, TMDS_G => open, TMDS_B => open,
            VIDEO_DE => open, VIDEO_HSYNC => open,
            VIDEO_VSYNC => open, LED => LED,
            PSRAM_MEM_CLK => '0', PSRAM_PLL_LOCK => '1',
            O_psram_ck => open, O_psram_ck_n => open,
            O_psram_cs_n => open, O_psram_reset_n => open,
            IO_psram_dq => open, IO_psram_rwds => open,
            LOAD_ADDR => (others => '0'),
            LOAD_DATA => (others => '0'), LOAD_WE => '0',
            DEBUG_PC => open, DEBUG_STATE => open,
            DEBUG_REG_ADDR => (others => '0'),
            DEBUG_REG_DATA => open,
            DBG_CELL_ADDR => (others => '0'),
            DBG_CELL_REQ => '0', DBG_CELL_DATA => open,
            VIDEO_BUSY => open);
end architecture rtl;
