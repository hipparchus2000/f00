-- Testbench: f00_video_text + f00_tmds_encoder.
--   * TMDS encoder known values (DVI algorithm, computed
--     independently): control tokens, disparity sequence for
--     00 00 00 00 and 55 AA 12 34
--   * putc / cursor / attribute / \r \b \t / wrap / scroll / clear
--     semantics matching tools/f00_system.py, checked through the
--     debug cell-read port after the operation queue drains
--   * 720x480 timing: DE pixel count per frame, hsync/vsync pulse
--     widths and frame period in pixel clocks
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use std.env.all;

entity f00_video_tb is
end entity f00_video_tb;

architecture sim of f00_video_tb is
    signal clk     : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal errors  : natural := 0;

    -- encoder DUT
    signal enc_data : std_logic_vector(7 downto 0) := (others => '0');
    signal enc_ctrl : std_logic_vector(1 downto 0) := "00";
    signal enc_de   : std_logic := '0';
    signal enc_out  : std_logic_vector(9 downto 0);

    -- video DUT
    signal putc_we    : std_logic := '0';
    signal putc_data  : std_logic_vector(7 downto 0) := (others => '0');
    signal cursor_we  : std_logic := '0';
    signal cursor_wd  : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal cursor_rd  : std_logic_vector(15 downto 0);
    signal ctrl_we    : std_logic := '0';
    signal ctrl_wd    : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal attr_we    : std_logic := '0';
    signal attr_wd    : std_logic_vector(7 downto 0) := (others => '0');
    signal attr_rd    : std_logic_vector(7 downto 0);
    signal vid_busy, vid_overflow : std_logic;
    signal dbg_addr   : std_logic_vector(10 downto 0) :=
        (others => '0');
    signal dbg_req    : std_logic := '0';
    signal dbg_data   : std_logic_vector(15 downto 0);
    signal tmds_r, tmds_g, tmds_b : std_logic_vector(9 downto 0);
    signal hsync, vsync, de, frame : std_logic;
begin
    clk <= not clk after 5 ns;

    enc : entity work.f00_tmds_encoder
        port map (CLK => clk, RESET_N => reset_n, DATA => enc_data,
                  CTRL => enc_ctrl, DE => enc_de, TMDS => enc_out);

    dut : entity work.f00_video_text
        port map (CLK => clk, RESET_N => reset_n,
                  PUTC_WE => putc_we, PUTC_DATA => putc_data,
                  CURSOR_WE => cursor_we, CURSOR_WDATA => cursor_wd,
                  CURSOR_RDATA => cursor_rd,
                  CTRL_WE => ctrl_we, CTRL_WDATA => ctrl_wd,
                  ATTR_WE => attr_we, ATTR_WDATA => attr_wd,
                  ATTR_RDATA => attr_rd,
                  BUSY => vid_busy, OVERFLOW => vid_overflow,
                  DBG_ADDR => dbg_addr, DBG_REQ => dbg_req,
                  DBG_DATA => dbg_data,
                  TMDS_R => tmds_r, TMDS_G => tmds_g,
                  TMDS_B => tmds_b,
                  HSYNC => hsync, VSYNC => vsync, DE => de,
                  FRAME => frame);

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

        procedure enc_step(data : std_logic_vector(7 downto 0);
                           ctrl : std_logic_vector(1 downto 0);
                           de_v : std_logic;
                           expect : std_logic_vector(9 downto 0);
                           msg : string) is
        begin
            enc_data <= data;
            enc_ctrl <= ctrl;
            enc_de <= de_v;
            tick(1);
            check(enc_out = expect,
                  msg & " got " & to_string(enc_out));
        end procedure;

        procedure putc(ch : std_logic_vector(7 downto 0)) is
        begin
            putc_data <= ch;
            putc_we <= '1';
            tick(1);
            putc_we <= '0';
            tick(1);
        end procedure;

        procedure puts(s : string) is
        begin
            for i in s'range loop
                putc(std_logic_vector(
                    to_unsigned(character'pos(s(i)), 8)));
            end loop;
        end procedure;

        procedure set_cursor(v : natural) is
        begin
            cursor_wd <= std_logic_vector(to_unsigned(v, 16));
            cursor_we <= '1';
            tick(1);
            cursor_we <= '0';
            tick(1);
        end procedure;

        procedure set_attr(v : std_logic_vector(7 downto 0)) is
        begin
            attr_wd <= v;
            attr_we <= '1';
            tick(1);
            attr_we <= '0';
            tick(1);
        end procedure;

        procedure scr_ctrl(v : natural) is
        begin
            ctrl_wd <= std_logic_vector(to_unsigned(v, 16));
            ctrl_we <= '1';
            tick(1);
            ctrl_we <= '0';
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

        procedure check_cursor(v : natural; msg : string) is
        begin
            check(to_integer(unsigned(cursor_rd)) = v,
                  msg & " cursor=" &
                  integer'image(to_integer(unsigned(cursor_rd))) &
                  " want " & integer'image(v));
        end procedure;

        variable de_count, frame_clocks : natural;
        variable hsync_low, vsync_low : natural;
        variable seen_frame : boolean;
    begin
        reset_n <= '0';
        tick(4);
        reset_n <= '1';
        tick(4);

        ----------------------------------------------------------
        -- TMDS encoder known values
        ----------------------------------------------------------
        enc_step(x"00", "00", '0', "1101010100", "ctrl 00 token");
        enc_step(x"00", "01", '0', "0010101011", "ctrl 01 token");
        enc_step(x"00", "10", '0', "0101010100", "ctrl 10 token");
        enc_step(x"00", "11", '0', "1010101011", "ctrl 11 token");
        -- disparity sequence, data 00 repeated
        enc_step(x"00", "00", '1', "0100000000", "tmds 00 #1");
        enc_step(x"00", "00", '1', "1111111111", "tmds 00 #2");
        enc_step(x"00", "00", '1', "0100000000", "tmds 00 #3");
        enc_step(x"00", "00", '1', "1111111111", "tmds 00 #4");
        -- blanking resets disparity
        enc_step(x"00", "00", '0', "1101010100", "ctrl again");
        enc_step(x"55", "00", '1', "0100110011", "tmds 55");
        enc_step(x"AA", "00", '1', "1000110011", "tmds AA");
        enc_step(x"12", "00", '1', "0100001110", "tmds 12");
        enc_step(x"34", "00", '1', "0111101100", "tmds 34");
        enc_de <= '0';

        ----------------------------------------------------------
        -- putc / cursor / attribute basics
        ----------------------------------------------------------
        check(attr_rd = x"07", "default attr 07");
        check_cursor(0, "initial");
        puts("Hi");
        check_cursor(2, "after Hi");
        putc(x"0A");  -- \n
        check_cursor(80, "after newline");
        puts("Yo");
        check_cursor(82, "after Yo");
        wait_idle;
        check_cell(0, x"0748", "H at 0");   -- 'H'
        check_cell(1, x"0769", "i at 1");
        check_cell(2, x"0720", "space at 2");
        check_cell(80, x"0759", "Y at 80");
        check_cell(81, x"076F", "o at 81");

        -- attribute applies to subsequently written cells
        set_attr(x"1F");
        check(attr_rd = x"1F", "attr readback");
        putc(x"21");  -- !
        wait_idle;
        check_cell(82, x"1F21", "! with attr 1F");
        set_attr(x"07");

        -- \r, \b, \t, ignored control
        putc(x"0D");
        check_cursor(80, "CR to line start");
        putc(x"08");
        check_cursor(79, "BS back one");
        putc(x"09");
        check_cursor(80, "TAB to multiple of 8");
        putc(x"01");  -- ignored control
        check_cursor(80, "control ignored");
        set_cursor(0);
        putc(x"08");
        check_cursor(0, "BS clamped at 0");

        -- cursor write clamps
        set_cursor(5000);
        check_cursor(1999, "cursor clamp 1999");
        set_cursor(1998);
        puts("AB");  -- B at 1999 forces scroll
        check_cursor(1920, "wrap scroll cursor");
        wait_idle;
        check_cell(1918, x"0741", "A scrolled up");
        check_cell(1919, x"0742", "B scrolled up");
        check_cell(1920, x"0720", "new bottom blank");
        check_cell(1999, x"0720", "bottom right blank");

        -- explicit scroll then clear
        set_cursor(0);
        puts("Top");
        wait_idle;
        scr_ctrl(2);  -- scroll up: Top line moves to... row0 was
        wait_idle;    -- already scrolled content; check bottom
        check_cell(1920, x"0720", "scroll blank bottom");
        scr_ctrl(1);  -- clear
        check_cursor(0, "clear cursor 0");
        wait_idle;
        check_cell(0, x"0720", "clear cell 0");
        check_cell(1000, x"0720", "clear cell 1000");
        check_cell(1999, x"0720", "clear cell 1999");

        -- newline on last line scrolls
        set_cursor(24 * 80);
        puts("Last");
        putc(x"0A");
        check_cursor(1920, "newline scroll cursor");
        wait_idle;
        check_cell(23 * 80, x"074C", "Last scrolled to row 23");
        check(vid_overflow = '0', "no queue overflow");

        -- row-offset scroll wraps: 25 scrolls return the
        -- base to its start (regression, 24 Dec 2026)
        scr_ctrl(1);  -- clear, base = 0
        wait_idle;
        set_cursor(80);
        puts("Wrap");
        wait_idle;
        for i in 1 to 24 loop
            scr_ctrl(2);
            wait_idle;
        end loop;
        -- marker row 1 -> scrolled off after 2 scrolls;
        -- screen all blank, base = 1920
        check_cell(0, x"0720", "wrap blank top");
        check_cell(1920, x"0720", "wrap blank bottom");
        scr_ctrl(2);  -- 25th scroll: base wraps 1920 -> 0
        wait_idle;
        set_cursor(0);
        puts("W");
        set_cursor(1999);
        putc(x"58");  -- X at last cell, forces scroll
        wait_idle;
        check_cell(1919, x"0758", "wrap X scrolled up");
        check_cell(1920, x"0720", "wrap bottom blank");
        check(vid_overflow = '0', "no overflow after wrap");

        ----------------------------------------------------------
        -- Timing: one full frame
        ----------------------------------------------------------
        -- synchronise to frame start pulse
        seen_frame := false;
        for i in 0 to 500000 loop
            tick(1);
            if frame = '1' then
                seen_frame := true;
                exit;
            end if;
        end loop;
        check(seen_frame, "frame pulse seen");
        de_count := 0;
        frame_clocks := 0;
        hsync_low := 0;
        vsync_low := 0;
        loop
            tick(1);
            frame_clocks := frame_clocks + 1;
            if de = '1' then
                de_count := de_count + 1;
            end if;
            if hsync = '0' then
                hsync_low := hsync_low + 1;
            end if;
            if vsync = '0' then
                vsync_low := vsync_low + 1;
            end if;
            exit when frame = '1';
            if frame_clocks > 600000 then
                check(false, "frame period runaway");
                exit;
            end if;
        end loop;
        check(frame_clocks = 858 * 525,
              "frame clocks " & integer'image(frame_clocks));
        check(de_count = 720 * 480,
              "DE pixels " & integer'image(de_count));
        check(hsync_low = 62 * 525,
              "hsync low clocks " & integer'image(hsync_low));
        check(vsync_low = 6 * 858,
              "vsync low clocks " & integer'image(vsync_low));

        tick(2);
        if errors = 0 then
            report "f00_video_tb: ALL TESTS PASSED" severity note;
        else
            report "f00_video_tb: " & integer'image(errors) &
                   " FAILURES" severity failure;
        end if;
        finish;
    end process;
end architecture sim;
