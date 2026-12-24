-- Testbench: f00_ps2_kbd.
-- Bit-banged PS/2 frames (start/data/odd-parity/stop, device
-- clock ~10 kHz scaled to simulation time) covering:
--   * make/break, raw KB_DATA pop order and count/ready
--   * CONSOLE ASCII translation: plain, shift (UK shift-2 = ",
--     shift-3 = pound 0xA3, shift-' = @), caps lock, keypad
--     enter via E0, backspace/enter/esc
--   * break codes and modifiers consumed by a CONSOLE read
--   * parity-error frame discarded, receiver recovers
--   * FIFO overflow sticks, clear resets queue/overflow/shift
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use std.env.all;

entity f00_ps2_tb is
end entity f00_ps2_tb;

architecture sim of f00_ps2_tb is
    signal clk     : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal errors  : natural := 0;
    signal ps2_clk, ps2_data : std_logic := '1';
    signal raw_data, ascii_data, count : std_logic_vector(7 downto 0);
    signal raw_pop, ascii_pop, clear : std_logic := '0';
    signal raw_req : std_logic := '0';
    signal ready, overflow, frame_error, error_sticky : std_logic;
begin
    clk <= not clk after 5 ns;

    dut : entity work.f00_ps2_kbd
        generic map (FIFO_DEPTH => 32, TIMEOUT_CYCLES => 5000)
        port map (CLK => clk, RESET_N => reset_n,
                  PS2_CLK => ps2_clk, PS2_DATA => ps2_data,
                  RAW_DATA => raw_data, RAW_REQ => raw_req,
                  RAW_POP => raw_pop,
                  READY => ready, OVERFLOW => overflow,
                  COUNT => count,
                  ASCII_DATA => ascii_data, ASCII_POP => ascii_pop,
                  CLEAR => clear,
                  FRAME_ERROR => frame_error,
                  ERROR_STICKY => error_sticky);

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

        -- one PS/2 bit: data set while clock high, clock falls
        procedure send_bit(b : std_logic) is
        begin
            ps2_data <= b;
            wait for 200 ns;
            ps2_clk <= '0';
            wait for 200 ns;
            ps2_clk <= '1';
            wait for 200 ns;
        end procedure;

        procedure send_byte(code : std_logic_vector(7 downto 0);
                            bad_parity : boolean := false) is
            variable parity : std_logic := '1';  -- odd parity
        begin
            for i in 0 to 7 loop
                parity := parity xor code(i);
            end loop;
            if bad_parity then
                parity := not parity;
            end if;
            send_bit('0');                       -- start
            for i in 0 to 7 loop
                send_bit(code(i));               -- LSB first
            end loop;
            send_bit(parity);
            send_bit('1');                       -- stop
            ps2_data <= '1';
            tick(10);
        end procedure;

        procedure send_make_break(code : std_logic_vector(7 downto 0)) is
        begin
            send_byte(code);
            send_byte(x"F0");
            send_byte(code);
        end procedure;

        procedure pulse_raw_pop is
        begin
            raw_pop <= '1';
            tick(1);
            raw_pop <= '0';
            tick(2);
        end procedure;

        procedure pulse_ascii_pop is
        begin
            ascii_pop <= '1';
            tick(1);
            ascii_pop <= '0';
            tick(40);  -- let the scanner re-run
        end procedure;

        procedure pulse_clear is
        begin
            clear <= '1';
            tick(1);
            clear <= '0';
            tick(4);
        end procedure;

        -- RAW_DATA is guaranteed only while RAW_REQ='1'
        -- (shared FIFO read port, 24 Dec 2026)
        procedure check_raw(expect : std_logic_vector(7 downto 0);
                            msg : string) is
        begin
            raw_req <= '1';
            tick(1);
            check(raw_data = expect,
                  msg & " raw=" & to_hstring(raw_data) &
                  " want " & to_hstring(expect));
            raw_req <= '0';
            tick(1);
        end procedure;

        procedure check_ascii(expect : std_logic_vector(7 downto 0);
                              msg : string) is
        begin
            tick(40);
            check(ascii_data = expect,
                  msg & " ascii=" & to_hstring(ascii_data) &
                  " want " & to_hstring(expect));
        end procedure;
    begin
        reset_n <= '0';
        tick(4);
        reset_n <= '1';
        tick(4);
        check(ready = '0', "not ready at reset");
        check_raw(x"00", "raw 0 when empty");
        check(ascii_data = x"00", "ascii 0 when empty");

        ----------------------------------------------------------
        -- Raw queue: 'a' make/break = 1C F0 1C
        ----------------------------------------------------------
        send_make_break(x"1C");
        check(ready = '1', "ready after a");
        check(count = x"03", "count 3");
        check_raw(x"1C", "raw head 1C");
        pulse_raw_pop;
        check_raw(x"F0", "raw head F0");
        pulse_raw_pop;
        check_raw(x"1C", "raw head 1C again");
        pulse_raw_pop;
        check(ready = '0', "empty after pops");
        check_raw(x"00", "raw 0 after pops");

        ----------------------------------------------------------
        -- ASCII: plain 'a', break consumed with it
        ----------------------------------------------------------
        send_make_break(x"1C");
        check_ascii(x"61", "ascii a");
        pulse_ascii_pop;
        -- break code F0 1C remains queued, as in the simulator;
        -- the next CONSOLE read consumes it and returns 0
        check_ascii(x"00", "ascii 0 for queued break");
        check(count = x"02", "break bytes still queued");
        pulse_ascii_pop;
        check(ready = '0', "queue drained by second ascii pop");

        -- Shift+A, then shift released: next key unshifted
        send_byte(x"12");            -- left shift make
        send_make_break(x"1C");      -- a
        send_byte(x"F0");
        send_byte(x"12");            -- shift break
        send_make_break(x"1C");      -- a again
        check_ascii(x"41", "ascii A shifted");
        pulse_ascii_pop;
        check_ascii(x"61", "ascii a after shift release");
        pulse_ascii_pop;

        -- UK layout specifics
        send_byte(x"12");
        send_make_break(x"1E");      -- shift-2 = "
        send_make_break(x"26");      -- shift-3 = pound
        send_make_break(x"52");      -- shift-' = @
        send_byte(x"F0");
        send_byte(x"12");
        check_ascii(x"22", "UK shift-2 quote");
        pulse_ascii_pop;
        check_ascii(x"A3", "UK shift-3 pound");
        pulse_ascii_pop;
        check_ascii(x"40", "UK shift-quote at");
        pulse_ascii_pop;

        -- # key (UK, 0x5D) unshifted, ~ shifted
        send_make_break(x"5D");
        check_ascii(x"23", "UK hash key");
        pulse_ascii_pop;

        -- Caps lock toggles letters, not digits
        send_make_break(x"58");      -- caps
        send_make_break(x"1C");      -- a -> A
        send_make_break(x"16");      -- 1 -> 1
        check_ascii(x"41", "caps A");
        pulse_ascii_pop;
        check_ascii(x"31", "caps digit unshifted");
        pulse_ascii_pop;
        send_make_break(x"58");      -- caps off
        send_make_break(x"1C");
        check_ascii(x"61", "caps off a");
        pulse_ascii_pop;

        -- Enter, backspace, esc, space, tab
        send_make_break(x"5A");
        check_ascii(x"0A", "enter LF");
        pulse_ascii_pop;
        send_make_break(x"66");
        check_ascii(x"08", "backspace");
        pulse_ascii_pop;
        send_make_break(x"76");
        check_ascii(x"1B", "esc");
        pulse_ascii_pop;
        send_make_break(x"29");
        check_ascii(x"20", "space");
        pulse_ascii_pop;
        send_make_break(x"0D");
        check_ascii(x"09", "tab");
        pulse_ascii_pop;

        -- Extended: keypad enter E0 5A, arrow E0 75 (no ASCII)
        send_byte(x"E0");
        send_byte(x"5A");
        send_byte(x"E0");
        send_byte(x"F0");
        send_byte(x"5A");
        check_ascii(x"0A", "keypad enter");
        pulse_ascii_pop;
        send_byte(x"E0");
        send_byte(x"75");            -- up arrow make
        send_byte(x"E0");
        send_byte(x"F0");
        send_byte(x"75");
        check_ascii(x"00", "arrow no ascii");
        pulse_ascii_pop;             -- consumes modifiers/breaks
        check(ready = '0', "arrow bytes consumed");

        -- Function key skipped, following char delivered
        send_make_break(x"05");      -- F1
        send_make_break(x"1B");      -- s
        check_ascii(x"73", "F1 skipped, s delivered");
        pulse_ascii_pop;
        pulse_ascii_pop;             -- drain queued s break

        ----------------------------------------------------------
        -- Parity error: frame discarded, next frame fine
        ----------------------------------------------------------
        send_byte(x"1C", bad_parity => true);
        tick(20);
        check(ready = '0', "parity error byte dropped");
        check(error_sticky = '1', "error sticky set");
        send_make_break(x"22");      -- x
        check_ascii(x"78", "receiver recovers after parity error");
        pulse_ascii_pop;
        pulse_clear;
        check(error_sticky = '0', "clear resets error sticky");

        ----------------------------------------------------------
        -- Overflow: 32-deep FIFO, 40 bytes sent
        ----------------------------------------------------------
        for i in 1 to 40 loop
            send_byte(x"1C");
        end loop;
        check(count = x"20", "count saturates at 32");
        check(overflow = '1', "overflow sticks");
        pulse_clear;
        check(count = x"00", "clear empties");
        check(overflow = '0', "clear resets overflow");
        check(ready = '0', "clear not ready");

        -- Clear also drops shift state
        send_byte(x"12");            -- shift make
        tick(20);
        pulse_clear;
        send_make_break(x"1C");
        check_ascii(x"61", "shift cleared by KB clear");
        pulse_ascii_pop;

        tick(2);
        if errors = 0 then
            report "f00_ps2_tb: ALL TESTS PASSED" severity note;
        else
            report "f00_ps2_tb: " & integer'image(errors) &
                   " FAILURES" severity failure;
        end if;
        finish;
    end process;
end architecture sim;
