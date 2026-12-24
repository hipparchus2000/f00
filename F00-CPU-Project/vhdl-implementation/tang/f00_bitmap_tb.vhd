-- Testbench: bitmap mode in f00_video_text + MMIO decode in
-- f00_tang_soc.
--   * register defaults, palette defaults/auto-increment,
--     GFX_ADDR/GFX_DATA auto-increment and wrap, readback
--   * scanout: pixels written via GFX_DATA appear at the
--     expected x3-scaled positions in the expected palette
--     colours (captured through DBG_RGB, aligned with DE),
--     side borders in palette colour 0
--   * hardware scroll with wrap in both axes, scroll modulo
--     on write, reset-scroll control bit
--   * framebuffer clear: busy bit, accesses ignored while
--     busy, memory zeroed, palette retained
--   * frame counter clear + increment per frame
--   * text mode intact with bitmap disabled
--   * SoC level: a loaded CPU program drives 0x7FD0..0x7FD8
--     and readback values are checked in registers, proving
--     the tang-top MMIO decode and read mux (including
--     GFX_DATA read auto-increment through LOAD3)
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use std.env.all;

entity f00_bitmap_tb is
end entity f00_bitmap_tb;

architecture sim of f00_bitmap_tb is
    signal clk     : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal errors  : natural := 0;

    -- video DUT
    signal tmds_r, tmds_g, tmds_b : std_logic_vector(9 downto 0);
    signal hsync, vsync, de, frame : std_logic;
    signal dbg_rgb : std_logic_vector(23 downto 0);

    signal gfx_ctrl_we, gfx_addr_we, gfx_data_we, gfx_data_re :
        std_logic := '0';
    signal gfx_pal_idx_we, gfx_pal_data_we : std_logic := '0';
    signal gfx_scroll_x_we, gfx_scroll_y_we, gfx_frame_we :
        std_logic := '0';
    signal putc_we : std_logic := '0';
    signal putc_data : std_logic_vector(7 downto 0) :=
        (others => '0');
    signal vid_busy : std_logic;
    signal dbg_addr : std_logic_vector(10 downto 0) :=
        (others => '0');
    signal dbg_req : std_logic := '0';
    signal dbg_data : std_logic_vector(15 downto 0);
    signal gfx_wdata : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal gfx_ctrl_rd, gfx_addr_rd, gfx_data_rd :
        std_logic_vector(15 downto 0);
    signal gfx_pal_idx_rd, gfx_pal_data_rd :
        std_logic_vector(15 downto 0);
    signal gfx_scroll_x_rd, gfx_scroll_y_rd, gfx_frame_rd :
        std_logic_vector(15 downto 0);

    -- Monitored pixels: DBG_RGB sampled while DE is high at
    -- these (x, y) coordinates. (Capturing a whole frame into
    -- a signal array is far too slow in GHDL.)
    type coord_t is array (natural range <>) of natural;
    constant CAP_X : coord_t := (0, 23, 696, 719, 25, 28, 31, 34, 37, 40, 43, 46, 26, 27, 29, 30, 28, 25, 28, 685, 694, 694, 25, 41, 41);
    constant CAP_Y : coord_t := (0, 240, 240, 479, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2, 4, 4, 478, 478, 1, 478, 41, 54);
    type cap_rgb_t is array (CAP_X'range)
        of std_logic_vector(23 downto 0);
    signal cap_rgb : cap_rgb_t := (others => (others => '0'));

    -- SoC DUT (clock gated off until its phase, for sim speed)
    signal soc_clk_en : std_logic := '0';
    signal soc_clk : std_logic;
    signal soc_reset_n : std_logic := '0';
    signal soc_load_addr, soc_load_data :
        std_logic_vector(15 downto 0) := (others => '0');
    signal soc_load_we : std_logic := '0';
    signal soc_reg_addr : std_logic_vector(4 downto 0) :=
        (others => '0');
    signal soc_reg_data : std_logic_vector(15 downto 0);
    signal soc_psram_dq : std_logic_vector(15 downto 0);
    signal soc_psram_rwds : std_logic_vector(1 downto 0);

    type word_list is array (natural range <>)
        of std_logic_vector(15 downto 0);
    -- Hand-assembled (canonical encoding, see f00_tang_tb):
    -- LOADIMM R0,addr / LOADIMM R1,value / STORE R1,R0 writes,
    -- LOAD R0,Rn reads. Results land in R2..R11, then
    -- JUMPRIMM 0 jumps to itself.
    constant PROG : word_list := (
        x"4000", x"7FD0", x"4020", x"0001", x"0420", x"4000",
        x"7FD1", x"4020", x"0000", x"0420", x"4000", x"7FD2",
        x"4020", x"4321", x"0420", x"4020", x"8765", x"0420",
        x"4000", x"7FD1", x"0002", x"4020", x"0000", x"0420",
        x"4000", x"7FD2", x"0003", x"0004", x"4000", x"7FD0",
        x"0005", x"4000", x"7FD3", x"4020", x"0005", x"0420",
        x"4000", x"7FD4", x"4020", x"0ABC", x"0420", x"4000",
        x"7FD3", x"0006", x"4020", x"0005", x"0420", x"4000",
        x"7FD4", x"0007", x"4000", x"7FD5", x"4020", x"012C",
        x"0420", x"0008", x"4000", x"7FD6", x"4020", x"00C8",
        x"0420", x"0009", x"4000", x"7FD7", x"4020", x"0000",
        x"0420", x"000A", x"4000", x"7FD8", x"000B", x"1800");
begin
    clk <= not clk after 5 ns;
    soc_clk <= clk and soc_clk_en;

    dut : entity work.f00_video_text
        port map (CLK => clk, RESET_N => reset_n,
                  PUTC_WE => putc_we, PUTC_DATA => putc_data,
                  CURSOR_WE => '0',
                  CURSOR_WDATA => (others => '0'),
                  CURSOR_RDATA => open,
                  CTRL_WE => '0', CTRL_WDATA => (others => '0'),
                  ATTR_WE => '0', ATTR_WDATA => (others => '0'),
                  ATTR_RDATA => open,
                  BUSY => vid_busy, OVERFLOW => open,
                  DBG_ADDR => dbg_addr, DBG_REQ => dbg_req,
                  DBG_DATA => dbg_data,
                  TMDS_R => tmds_r, TMDS_G => tmds_g,
                  TMDS_B => tmds_b,
                  HSYNC => hsync, VSYNC => vsync, DE => de,
                  FRAME => frame,
                  AUDIO_OVERFLOW => open,
                  GFX_CTRL_WE => gfx_ctrl_we,
                  GFX_CTRL_WDATA => gfx_wdata,
                  GFX_CTRL_RDATA => gfx_ctrl_rd,
                  GFX_ADDR_WE => gfx_addr_we,
                  GFX_ADDR_WDATA => gfx_wdata,
                  GFX_ADDR_RDATA => gfx_addr_rd,
                  GFX_DATA_WE => gfx_data_we,
                  GFX_DATA_WDATA => gfx_wdata,
                  GFX_DATA_RE => gfx_data_re,
                  GFX_DATA_RDATA => gfx_data_rd,
                  GFX_PAL_IDX_WE => gfx_pal_idx_we,
                  GFX_PAL_IDX_WDATA => gfx_wdata,
                  GFX_PAL_IDX_RDATA => gfx_pal_idx_rd,
                  GFX_PAL_DATA_WE => gfx_pal_data_we,
                  GFX_PAL_DATA_WDATA => gfx_wdata,
                  GFX_PAL_DATA_RDATA => gfx_pal_data_rd,
                  GFX_SCROLL_X_WE => gfx_scroll_x_we,
                  GFX_SCROLL_X_WDATA => gfx_wdata,
                  GFX_SCROLL_X_RDATA => gfx_scroll_x_rd,
                  GFX_SCROLL_Y_WE => gfx_scroll_y_we,
                  GFX_SCROLL_Y_WDATA => gfx_wdata,
                  GFX_SCROLL_Y_RDATA => gfx_scroll_y_rd,
                  GFX_FRAME_WE => gfx_frame_we,
                  GFX_FRAME_RDATA => gfx_frame_rd,
                  DBG_RGB => dbg_rgb);

    soc : entity work.f00_tang_soc
        generic map (RAM_WORDS => 16384,
                     CLK_HZ => 1_000_000, BAUD => 100_000,
                     SD_INIT_DIV => 2, SD_RUN_DIV => 1,
                     BOOT_ENABLE => false,
                     PSRAM_GOWIN_IP => false)
        port map (CLK => soc_clk, RESET_N => soc_reset_n,
                  INTERRUPT => '0', INT_ACK => open,
                  UART_RXD => '1', UART_TXD => open,
                  SD_SCLK => open, SD_MOSI => open,
                  SD_MISO => '1', SD_CS_N => open,
                  PS2_CLK => '1', PS2_DATA => '1',
                  TMDS_R => open, TMDS_G => open, TMDS_B => open,
                  VIDEO_DE => open, VIDEO_HSYNC => open,
                  VIDEO_VSYNC => open,
                  LED => open,
                  PSRAM_MEM_CLK => '0', PSRAM_PLL_LOCK => '1',
                  O_psram_ck => open, O_psram_ck_n => open,
                  O_psram_cs_n => open,
                  O_psram_reset_n => open,
                  IO_psram_dq => soc_psram_dq,
                  IO_psram_rwds => soc_psram_rwds,
                  LOAD_ADDR => soc_load_addr,
                  LOAD_DATA => soc_load_data,
                  LOAD_WE => soc_load_we,
                  DEBUG_PC => open, DEBUG_STATE => open,
                  DEBUG_REG_ADDR => soc_reg_addr,
                  DEBUG_REG_DATA => soc_reg_data,
                  DBG_CELL_ADDR => (others => '0'),
                  DBG_CELL_REQ => '0', DBG_CELL_DATA => open,
                  VIDEO_BUSY => open);

    -- frame capture: count DE pixels, resync on vsync
    capture : process
        variable x, y : natural := 0;
    begin
        wait until rising_edge(clk);
        wait for 1 ns;
        if vsync = '0' then
            x := 0;
            y := 0;
        elsif de = '1' then
            for i in CAP_X'range loop
                if x = CAP_X(i) and y = CAP_Y(i) then
                    cap_rgb(i) <= dbg_rgb;
                end if;
            end loop;
            x := x + 1;
            if x = 720 then
                x := 0;
                y := y + 1;
            end if;
        end if;
    end process;

    process
        procedure check(cond : boolean; msg : string) is
        begin
            if not cond then
                errors <= errors + 1;
                report "FAIL: " & msg severity error;
            end if;
        end procedure;

        procedure tick(n : natural := 1) is
        begin
            for i in 1 to n loop
                wait until rising_edge(clk);
            end loop;
            wait for 1 ns;
        end procedure;

        procedure check16(got : std_logic_vector(15 downto 0);
                          expect : std_logic_vector(15 downto 0);
                          msg : string) is
        begin
            check(got = expect, msg & " got " & to_hstring(got) &
                  " want " & to_hstring(expect));
        end procedure;

        procedure check_px(x, y : natural;
                           expect : std_logic_vector(23 downto 0);
                           msg : string) is
            variable found : boolean := false;
        begin
            for i in CAP_X'range loop
                if x = CAP_X(i) and y = CAP_Y(i) then
                    found := true;
                    check(cap_rgb(i) = expect,
                          msg & " at (" & integer'image(x) & "," &
                          integer'image(y) & ") got " &
                          to_hstring(cap_rgb(i)) & " want " &
                          to_hstring(expect));
                end if;
            end loop;
            check(found, msg & ": coordinate not monitored");
        end procedure;

        -- one-cycle register write pulse on the shared wdata bus
        procedure gfx_write(signal we : out std_logic;
                            v : std_logic_vector(15 downto 0)) is
        begin
            gfx_wdata <= v;
            we <= '1';
            tick(1);
            we <= '0';
            tick(1);
        end procedure;

        procedure wait_idle is
            variable guard : natural := 0;
        begin
            while vid_busy = '1' and guard < 100000 loop
                tick(1);
                guard := guard + 1;
            end loop;
            check(vid_busy = '0', "video queue did not drain");
            tick(2);
        end procedure;

        procedure putc(v : std_logic_vector(7 downto 0)) is
        begin
            putc_data <= v;
            putc_we <= '1';
            tick(1);
            putc_we <= '0';
            tick(1);
        end procedure;

        procedure check_cell(idx : natural;
                             expect : std_logic_vector(15 downto 0);
                             msg : string) is
        begin
            dbg_addr <= std_logic_vector(to_unsigned(idx, 11));
            dbg_req <= '1';
            tick(1);
            dbg_req <= '0';
            tick(2);
            check(dbg_data = expect,
                  msg & " cell " & integer'image(idx) & " got " &
                  to_hstring(dbg_data) & " want " &
                  to_hstring(expect));
        end procedure;

        procedure wait_vsync_low is
            variable guard : natural := 0;
        begin
            while vsync = '1' and guard < 600000 loop
                tick(1);
                guard := guard + 1;
            end loop;
            check(vsync = '0', "vsync never went low");
        end procedure;

        -- wait for one complete frame to be captured
        procedure capture_frame is
        begin
            wait_vsync_low;
            while vsync = '0' loop
                tick(1);
            end loop;
            wait_vsync_low;
            tick(2);
        end procedure;

        procedure check_reg(r : natural;
                            expect : std_logic_vector(15 downto 0);
                            msg : string) is
        begin
            soc_reg_addr <= std_logic_vector(to_unsigned(r, 5));
            tick(2);
            check16(soc_reg_data, expect, msg);
        end procedure;

        variable guard : natural;
    begin
        reset_n <= '0';
        tick(4);
        reset_n <= '1';
        tick(4);

        ----------------------------------------------------------
        -- Defaults
        ----------------------------------------------------------
        check16(gfx_ctrl_rd, x"0000", "ctrl default disabled");
        check16(gfx_addr_rd, x"0000", "addr default");
        check16(gfx_pal_idx_rd, x"0000", "pal idx default");
        check16(gfx_pal_data_rd, x"0000", "pal0 default black");
        check16(gfx_scroll_x_rd, x"0000", "scroll x default");
        check16(gfx_scroll_y_rd, x"0000", "scroll y default");
        -- palette default spot checks; pal-data read must not
        -- auto-increment the index
        gfx_write(gfx_pal_idx_we, x"000F");
        check16(gfx_pal_data_rd, x"0FFF", "pal15 default white");
        check16(gfx_pal_idx_rd, x"000F",
                "pal data read does not increment idx");
        gfx_write(gfx_pal_idx_we, x"0006");
        check16(gfx_pal_data_rd, x"0A50", "pal6 default brown");
        gfx_write(gfx_pal_idx_we, x"0013");  -- 19 mod 16 = 3
        check16(gfx_pal_idx_rd, x"0003", "pal idx write wraps");

        ----------------------------------------------------------
        -- Write pixels via GFX_DATA, auto-increment and wrap
        ----------------------------------------------------------
        gfx_write(gfx_addr_we, x"0000");
        gfx_write(gfx_data_we, x"3210");  -- pixels 0..3 = 0,1,2,3
        gfx_write(gfx_data_we, x"7654");  -- pixels 4..7 = 4,5,6,7
        check16(gfx_addr_rd, x"0002", "addr auto-incremented");
        gfx_write(gfx_addr_we, x"22FF");  -- 8959, last word
        gfx_write(gfx_data_we, x"FEDC");  -- row159 cols 220..223
        check16(gfx_addr_rd, x"0000", "addr wraps at 8960");
        -- row 1: pixel (0,1)=9, (1,1)=1
        gfx_write(gfx_addr_we, x"0038");  -- 56
        gfx_write(gfx_data_we, x"0019");
        -- address write is taken modulo 8960
        gfx_write(gfx_addr_we, x"2310");  -- 8976 mod 8960 = 16
        check16(gfx_addr_rd, x"0010", "addr write modulo 8960");

        -- data readback + read auto-increment
        gfx_write(gfx_addr_we, x"0000");
        tick(2);
        check16(gfx_data_rd, x"3210", "data readback word 0");
        gfx_data_re <= '1';
        tick(1);
        gfx_data_re <= '0';
        tick(2);
        check16(gfx_addr_rd, x"0001", "addr inc on data read");
        check16(gfx_data_rd, x"7654", "data readback word 1");

        ----------------------------------------------------------
        -- Palette programming (auto-incrementing index)
        ----------------------------------------------------------
        gfx_write(gfx_pal_idx_we, x"0000");
        gfx_write(gfx_pal_data_we, x"0123");  -- pal0
        gfx_write(gfx_pal_data_we, x"0F00");  -- pal1 red
        gfx_write(gfx_pal_data_we, x"00F0");  -- pal2 green
        check16(gfx_pal_idx_rd, x"0003", "pal idx auto-increment");
        gfx_write(gfx_pal_idx_we, x"0001");
        check16(gfx_pal_data_rd, x"0F00", "pal1 readback");

        ----------------------------------------------------------
        -- Enable and check scanout
        ----------------------------------------------------------
        gfx_write(gfx_ctrl_we, x"0001");
        check16(gfx_ctrl_rd, x"0001", "ctrl enabled, not busy");
        capture_frame;
        -- side borders in palette colour 0 (0x123 -> 112233)
        check_px(0, 0, x"112233", "left border");
        check_px(23, 240, x"112233", "left border inner edge");
        check_px(696, 240, x"112233", "right border inner edge");
        check_px(719, 479, x"112233", "right border");
        -- row 0 pixels, centres of the x3 blocks
        check_px(25, 1, x"112233", "pixel 0 pal0");
        check_px(28, 1, x"FF0000", "pixel 1 pal1 red");
        check_px(31, 1, x"00FF00", "pixel 2 pal2 green");
        check_px(34, 1, x"00AAAA", "pixel 3 pal3 default");
        check_px(37, 1, x"AA0000", "pixel 4 pal4 default");
        check_px(40, 1, x"AA00AA", "pixel 5 pal5 default");
        check_px(43, 1, x"AA5500", "pixel 6 pal6 default");
        check_px(46, 1, x"AAAAAA", "pixel 7 pal7 default");
        -- x3 scaling edges: pixel 1 spans x=27..29, row 0 y=0..2
        check_px(26, 1, x"112233", "pixel 0 right edge");
        check_px(27, 1, x"FF0000", "pixel 1 left edge");
        check_px(29, 1, x"FF0000", "pixel 1 right edge");
        check_px(30, 1, x"00FF00", "pixel 2 left edge");
        check_px(28, 2, x"FF0000", "row 0 bottom edge");
        -- row 1: pixel (1,1)=1 red, (0,1)=9 bright blue
        check_px(25, 4, x"5555FF", "pixel (0,1) pal9");
        check_px(28, 4, x"FF0000", "pixel (1,1) pal1");
        -- bottom-right corner from the last framebuffer word
        check_px(685, 478, x"FF5555", "pixel (220,159) pal12");
        check_px(694, 478, x"FFFFFF", "pixel (223,159) pal15");

        ----------------------------------------------------------
        -- Frame counter: clear just after vsync (far from the
        -- frame start), then exactly one increment per frame
        ----------------------------------------------------------
        gfx_write(gfx_frame_we, x"0000");
        check16(gfx_frame_rd, x"0000", "frame counter cleared");

        ----------------------------------------------------------
        -- Scroll with wrap (writes taken modulo 224 / 160);
        -- the capture frame also proves the frame counter
        -- increments exactly once per frame
        ----------------------------------------------------------
        gfx_write(gfx_scroll_x_we, x"00E1");  -- 225 mod 224 = 1
        gfx_write(gfx_scroll_y_we, x"00A1");  -- 161 mod 160 = 1
        check16(gfx_scroll_x_rd, x"0001", "scroll x modulo");
        check16(gfx_scroll_y_rd, x"0001", "scroll y modulo");
        capture_frame;
        check16(gfx_frame_rd, x"0001",
                "frame counter increments once per frame");
        -- screen (0,0) = framebuffer (1,1) = pal1
        check_px(25, 1, x"FF0000", "scrolled origin");
        -- screen column 223 wraps to framebuffer column 0,
        -- row 1: pal9
        check_px(694, 1, x"5555FF", "scroll x wrap");
        -- screen row 159 wraps to framebuffer row 0,
        -- column 1: pal1; corner wraps both axes to (0,0)
        check_px(25, 478, x"FF0000", "scroll y wrap");
        check_px(694, 478, x"112233", "scroll wrap both axes");

        -- reset-scroll control bit (keep enabled)
        gfx_write(gfx_ctrl_we, x"0005");
        check16(gfx_scroll_x_rd, x"0000", "scroll x reset");
        check16(gfx_scroll_y_rd, x"0000", "scroll y reset");
        check16(gfx_ctrl_rd, x"0001", "still enabled");

        ----------------------------------------------------------
        -- Clear: busy bit, ignored accesses, zeroed memory
        ----------------------------------------------------------
        gfx_write(gfx_addr_we, x"0005");
        gfx_write(gfx_ctrl_we, x"0003");  -- enable + clear
        check(gfx_ctrl_rd(1) = '1', "clear-busy set");
        check(gfx_ctrl_rd(0) = '1', "enable kept during clear");
        check16(gfx_data_rd, x"0000", "data read 0 while busy");
        gfx_write(gfx_data_we, x"FFFF");  -- must be ignored
        check16(gfx_addr_rd, x"0005",
                "no auto-increment while clear busy");
        guard := 0;
        while gfx_ctrl_rd(1) = '1' and guard < 20000 loop
            tick(1);
            guard := guard + 1;
        end loop;
        check(gfx_ctrl_rd(1) = '0', "clear-busy clears");
        check(guard > 8000 and guard < 10000,
              "clear took about 8960 clocks, guard=" &
              integer'image(guard));
        gfx_write(gfx_addr_we, x"0000");
        tick(2);
        check16(gfx_data_rd, x"0000", "word 0 cleared");
        gfx_write(gfx_addr_we, x"22FF");
        tick(2);
        check16(gfx_data_rd, x"0000", "last word cleared");
        gfx_write(gfx_addr_we, x"0005");
        tick(2);
        check16(gfx_data_rd, x"0000",
                "write during clear was ignored");
        capture_frame;
        check_px(28, 1, x"112233",
                 "pixel 1 cleared to pal0, palette retained");
        check_px(694, 478, x"112233", "corner cleared");

        ----------------------------------------------------------
        -- Text mode intact with bitmap disabled
        ----------------------------------------------------------
        gfx_write(gfx_ctrl_we, x"0000");
        check16(gfx_ctrl_rd, x"0000", "bitmap disabled");
        capture_frame;
        check_px(0, 0, x"101018", "text border");
        check_px(41, 41, x"000000", "text cell background");
        check_px(41, 54, x"AAAAAA", "text cursor underline");

        ----------------------------------------------------------
        -- Cell/framebuffer overlay: bitmap writes destroy the
        -- text screen (cleared on return), putc during bitmap
        -- is held and replayed after the clear, and a bitmap
        -- peek with no framebuffer writes preserves text.
        ----------------------------------------------------------
        wait_idle;
        putc(x"41");  -- 'A' at cell 0
        wait_idle;
        check_cell(0, x"0741", "overlay A written");
        gfx_write(gfx_ctrl_we, x"0001");  -- bitmap on
        gfx_write(gfx_addr_we, x"0000");
        gfx_write(gfx_data_we, x"3210");  -- destroys text
        putc(x"42");  -- 'B' held while bitmap on
        tick(10);
        check(vid_busy = '1', "putc held during bitmap");
        gfx_write(gfx_ctrl_we, x"0000");  -- bitmap off: clear
        wait_idle;
        check_cell(0, x"0720", "overlay text cleared");
        check_cell(1, x"0742", "overlay held putc replayed");
        gfx_write(gfx_ctrl_we, x"0001");  -- peek, no FB write
        tick(10);
        gfx_write(gfx_ctrl_we, x"0000");
        wait_idle;
        check_cell(1, x"0742", "overlay peek preserves text");

        ----------------------------------------------------------
        -- SoC level: CPU program over the MMIO decode
        ----------------------------------------------------------
        soc_clk_en <= '1';
        soc_reset_n <= '0';
        tick(10);
        for i in PROG'range loop
            soc_load_addr <= std_logic_vector(to_unsigned(i, 16));
            soc_load_data <= PROG(i);
            soc_load_we <= '1';
            tick(1);
        end loop;
        soc_load_we <= '0';
        tick(4);
        soc_reset_n <= '1';
        tick(3000);
        check_reg(2, x"0002", "SoC GFX_ADDR readback after writes");
        check_reg(3, x"4321", "SoC GFX_DATA readback first");
        check_reg(4, x"8765",
                  "SoC GFX_DATA readback auto-increment");
        check_reg(5, x"0001", "SoC GFX_CTRL readback");
        check_reg(6, x"0006", "SoC GFX_PAL_IDX auto-increment");
        check_reg(7, x"0ABC", "SoC GFX_PAL_DATA readback");
        check_reg(8, x"004C", "SoC GFX_SCROLL_X 300 mod 224");
        check_reg(9, x"0028", "SoC GFX_SCROLL_Y 200 mod 160");
        check_reg(10, x"0000", "SoC GFX_FRAME cleared");
        check_reg(11, x"0000", "SoC 0x7FD8 unassigned reads 0");

        tick(2);
        if errors = 0 then
            report "f00_bitmap_tb: ALL TESTS PASSED" severity note;
        else
            report "f00_bitmap_tb: " & integer'image(errors) &
                   " FAILURES" severity failure;
        end if;
        finish;
    end process;
end architecture sim;
