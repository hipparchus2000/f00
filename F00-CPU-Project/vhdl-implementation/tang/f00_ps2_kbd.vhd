-- f00 PS/2 keyboard receiver + UK-layout ASCII translator.
--
-- Implements the keyboard half of the fixed MMIO contract
-- (documentation/DOS.md, tools/f00_system.py):
--   0x7FF9 CONSOLE  R: ASCII from the PS/2 queue, device-translated
--                      (UK layout), 0 = none
--   0x7FFC KB_DATA  R: pop one PS/2 set-2 scancode, 0 = none
--                   W: clear queue (+ overflow, shift, pending;
--                      caps-lock state is retained, matching the
--                      simulator)
--   0x7FFD KB_STATUS R: bit0 ready, bit1 overflow, [15:8] count
-- The SoC wrapper (f00_tang_top.vhd) does the address decode; this
-- entity exposes the queue operations as pulses:
--   RAW_DATA / RAW_POP    -- KB_DATA read (head byte, pop on pulse)
--   ASCII_DATA / ASCII_POP -- CONSOLE read (translated char, pop on
--                      pulse; consumes every scancode up to and
--                      including the one that produced the char, or
--                      the whole queue if it held only modifiers /
--                      break codes, exactly as the simulator's
--                      _console_getc does)
--   CLEAR                 -- KB_DATA write
-- RAW and ASCII share one FIFO, as in the simulator: reading one
-- consumes bytes the other would have seen.
--
-- Translation is done by a background scanner, not combinationally
-- in the CPU load cycle: whenever the FIFO or translator state
-- changes, the scanner walks the queued scancodes (one per clock,
-- at most FIFO_DEPTH clocks) applying shift/caps/pending state to a
-- working copy and records the first ASCII character found, how
-- many raw bytes it consumes, and the translator state after them.
-- ASCII_DATA is that character (0 while the scan is running or if
-- no character is queued). Keyboard bytes arrive milliseconds
-- apart and the queue is normally a few bytes, so the scan has
-- long finished before software reads; a CONSOLE read that lands
-- mid-scan returns 0 and consumes nothing, and the next poll gets
-- the character. That is the one deliberate deviation from the
-- simulator's instant translation.
--
-- FIFO_DEPTH defaults to 32 (the simulator queues 256); overflow
-- drops the new byte and sticks OVERFLOW until CLEAR. KB_STATUS
-- count therefore saturates at 32 in hardware.
--
-- Wire protocol: device-to-host only. Start bit (0), 8 data bits
-- LSB first, odd parity, stop bit (1), sampled on falling edges of
-- the device clock after two-flop synchronisers. Frames with bad
-- start/parity/stop are discarded and pulse FRAME_ERROR (sticky
-- copy in ERROR_STICKY until CLEAR). A frame abandoned mid-way
-- (no clock edge for TIMEOUT_CYCLES) is dropped. Host-to-device
-- transmission (keyboard LED commands etc.) is NOT implemented:
-- the pins are inputs here, so caps-lock LED state is not driven.
-- Electrically PS/2 is 5 V open-collector; the Tang Nano 9K pins
-- are 3.3 V. Use a level shifter (or at minimum pull-ups to 3.3 V,
-- which most keyboards tolerate) -- never pull up to 5 V into the
-- FPGA. See tang/README.md.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_ps2_kbd is
    generic (
        FIFO_DEPTH     : natural := 32;        -- power of two
        TIMEOUT_CYCLES : natural := 27_000     -- 1 ms at 27 MHz
    );
    port (
        CLK          : in  std_logic;
        RESET_N      : in  std_logic;
        PS2_CLK      : in  std_logic;  -- from keyboard (level-shifted)
        PS2_DATA     : in  std_logic;
        -- KB_DATA / KB_STATUS side
        RAW_DATA     : out std_logic_vector(7 downto 0);
        -- RAW_DATA is only guaranteed while RAW_REQ='1'
        -- (the FIFO has ONE read port, shared with the
        -- translation scanner: two ports replicated the
        -- SSRAM, 8 vs 4, logic fit 24 Dec 2026). Assert
        -- RAW_REQ while the CPU addresses KB_DATA; the
        -- scanner pauses meanwhile. Default '0' keeps
        -- ASCII-only instantiations working.
        RAW_REQ      : in  std_logic := '0';
        RAW_POP      : in  std_logic;  -- pulse: pop head scancode
        READY        : out std_logic;  -- FIFO non-empty
        OVERFLOW     : out std_logic;  -- sticky until CLEAR
        COUNT        : out std_logic_vector(7 downto 0);
        -- CONSOLE side
        ASCII_DATA   : out std_logic_vector(7 downto 0);
        ASCII_POP    : in  std_logic;  -- pulse: consume translated char
        CLEAR        : in  std_logic;  -- pulse: KB_DATA write
        FRAME_ERROR  : out std_logic;  -- pulse on bad frame
        ERROR_STICKY : out std_logic
    );
end entity f00_ps2_kbd;

architecture rtl of f00_ps2_kbd is
    function clog2(n : natural) return natural is
        variable r : natural := 0;
        variable v : natural := 1;
    begin
        while v < n loop
            v := v * 2;
            r := r + 1;
        end loop;
        return r;
    end function;
    constant AW : natural := clog2(FIFO_DEPTH);

    -- UK set-2 translation table, mirroring tools/f00_system.py
    -- _SCAN: returns valid & alpha & shifted & unshifted.
    -- Pound / negation return their Latin-1 codes 0xA3 / 0xAC.
    function translate(code : std_logic_vector(7 downto 0))
        return std_logic_vector is
        variable lo, hi : std_logic_vector(7 downto 0);
        variable alpha  : std_logic := '0';
    begin
        case code is
            when x"0E" => lo := x"60"; hi := x"AC";  -- ` ¬
            when x"16" => lo := x"31"; hi := x"21";  -- 1 !
            when x"1E" => lo := x"32"; hi := x"22";  -- 2 " (UK)
            when x"26" => lo := x"33"; hi := x"A3";  -- 3 £ (UK)
            when x"25" => lo := x"34"; hi := x"24";  -- 4 $
            when x"2E" => lo := x"35"; hi := x"25";  -- 5 %
            when x"36" => lo := x"36"; hi := x"5E";  -- 6 ^
            when x"3D" => lo := x"37"; hi := x"26";  -- 7 &
            when x"3E" => lo := x"38"; hi := x"2A";  -- 8 *
            when x"46" => lo := x"39"; hi := x"28";  -- 9 (
            when x"45" => lo := x"30"; hi := x"29";  -- 0 )
            when x"4E" => lo := x"2D"; hi := x"5F";  -- - _
            when x"55" => lo := x"3D"; hi := x"2B";  -- = +
            when x"66" => lo := x"08"; hi := x"08";  -- backspace
            when x"0D" => lo := x"09"; hi := x"09";  -- tab
            when x"15" => lo := x"71"; hi := x"51"; alpha := '1'; -- q
            when x"1D" => lo := x"77"; hi := x"57"; alpha := '1'; -- w
            when x"24" => lo := x"65"; hi := x"45"; alpha := '1'; -- e
            when x"2D" => lo := x"72"; hi := x"52"; alpha := '1'; -- r
            when x"2C" => lo := x"74"; hi := x"54"; alpha := '1'; -- t
            when x"35" => lo := x"79"; hi := x"59"; alpha := '1'; -- y
            when x"3C" => lo := x"75"; hi := x"55"; alpha := '1'; -- u
            when x"43" => lo := x"69"; hi := x"49"; alpha := '1'; -- i
            when x"44" => lo := x"6F"; hi := x"4F"; alpha := '1'; -- o
            when x"4D" => lo := x"70"; hi := x"50"; alpha := '1'; -- p
            when x"54" => lo := x"5B"; hi := x"7B";  -- [ {
            when x"5B" => lo := x"5D"; hi := x"7D";  -- ] }
            when x"1C" => lo := x"61"; hi := x"41"; alpha := '1'; -- a
            when x"1B" => lo := x"73"; hi := x"53"; alpha := '1'; -- s
            when x"23" => lo := x"64"; hi := x"44"; alpha := '1'; -- d
            when x"2B" => lo := x"66"; hi := x"46"; alpha := '1'; -- f
            when x"34" => lo := x"67"; hi := x"47"; alpha := '1'; -- g
            when x"33" => lo := x"68"; hi := x"48"; alpha := '1'; -- h
            when x"3B" => lo := x"6A"; hi := x"4A"; alpha := '1'; -- j
            when x"42" => lo := x"6B"; hi := x"4B"; alpha := '1'; -- k
            when x"4B" => lo := x"6C"; hi := x"4C"; alpha := '1'; -- l
            when x"4C" => lo := x"3B"; hi := x"3A";  -- ; :
            when x"52" => lo := x"27"; hi := x"40";  -- ' @ (UK)
            when x"5D" => lo := x"23"; hi := x"7E";  -- # ~ (UK)
            when x"5A" => lo := x"0A"; hi := x"0A";  -- enter
            when x"61" => lo := x"5C"; hi := x"7C";  -- \ | (UK)
            when x"1A" => lo := x"7A"; hi := x"5A"; alpha := '1'; -- z
            when x"22" => lo := x"78"; hi := x"58"; alpha := '1'; -- x
            when x"21" => lo := x"63"; hi := x"43"; alpha := '1'; -- c
            when x"2A" => lo := x"76"; hi := x"56"; alpha := '1'; -- v
            when x"32" => lo := x"62"; hi := x"42"; alpha := '1'; -- b
            when x"31" => lo := x"6E"; hi := x"4E"; alpha := '1'; -- n
            when x"3A" => lo := x"6D"; hi := x"4D"; alpha := '1'; -- m
            when x"41" => lo := x"2C"; hi := x"3C";  -- , <
            when x"49" => lo := x"2E"; hi := x"3E";  -- . >
            when x"4A" => lo := x"2F"; hi := x"3F";  -- / ?
            when x"29" => lo := x"20"; hi := x"20";  -- space
            when x"76" => lo := x"1B"; hi := x"1B";  -- esc
            -- keypad (NumLock assumed on, as in the simulator)
            when x"7C" => lo := x"2A"; hi := x"2A";  -- *
            when x"7B" => lo := x"2D"; hi := x"2D";  -- -
            when x"79" => lo := x"2B"; hi := x"2B";  -- +
            when x"71" => lo := x"2E"; hi := x"2E";  -- .
            when x"70" => lo := x"30"; hi := x"30";  -- 0
            when x"69" => lo := x"31"; hi := x"31";  -- 1
            when x"72" => lo := x"32"; hi := x"32";  -- 2
            when x"7A" => lo := x"33"; hi := x"33";  -- 3
            when x"6B" => lo := x"34"; hi := x"34";  -- 4
            when x"73" => lo := x"35"; hi := x"35";  -- 5
            when x"74" => lo := x"36"; hi := x"36";  -- 6
            when x"6C" => lo := x"37"; hi := x"37";  -- 7
            when x"75" => lo := x"38"; hi := x"38";  -- 8
            when x"7D" => lo := x"39"; hi := x"39";  -- 9
            when others =>
                return '0' & '0' & x"00" & x"00";
        end case;
        return '1' & alpha & hi & lo;
    end function;

    -- synchronisers
    signal ps2_clk_s, ps2_data_s : std_logic_vector(1 downto 0) :=
        (others => '1');
    signal ps2_clk_prev : std_logic := '1';

    -- receiver
    signal rx_shift  : std_logic_vector(10 downto 0) := (others => '0');
    signal rx_bits   : natural range 0 to 11 := 0;
    signal rx_timer  : natural range 0 to TIMEOUT_CYCLES := 0;
    signal rx_byte   : std_logic_vector(7 downto 0) := (others => '0');
    signal rx_valid  : std_logic := '0';  -- pulse: byte received
    signal frame_err : std_logic := '0';
    signal err_sticky : std_logic := '0';

    -- FIFO
    type fifo_t is array (0 to FIFO_DEPTH - 1)
        of std_logic_vector(7 downto 0);
    attribute syn_ramstyle : string;
    signal fifo : fifo_t := (others => (others => '0'));
    -- distributed RAM, never BSRAM (26/26 committed: main
    -- RAM 16 + framebuffer 9 + font 1; standalone synthesis
    -- put this FIFO in a BSRAM block, 24 Dec 2026)
    attribute syn_ramstyle of fifo : signal is
        "distributed_ram";
    signal head, tail : unsigned(AW - 1 downto 0) := (others => '0');
    signal count_r : natural range 0 to FIFO_DEPTH := 0;
    signal overflow_r : std_logic := '0';

    -- translator state (committed)
    signal shift_l, shift_r, caps : std_logic := '0';
    signal pending : std_logic_vector(1 downto 0) := "00";
    -- 00 none, 01 F0, 10 E0, 11 E0 F0

    -- background scanner
    signal scan_active : std_logic := '0';
    signal scan_done   : std_logic := '0';
    signal scan_idx    : natural range 0 to FIFO_DEPTH := 0;
    signal scan_char   : std_logic_vector(7 downto 0) := (others => '0');
    signal scan_consume : natural range 0 to FIFO_DEPTH := 0;
    signal w_shift_l, w_shift_r, w_caps : std_logic := '0';
    signal w_pending : std_logic_vector(1 downto 0) := "00";
    -- scanner result state, committed on ASCII_POP
    signal r_shift_l, r_shift_r, r_caps : std_logic := '0';
    -- shared FIFO read port (RAW_DATA + scanner)
    signal fifo_rd_addr : unsigned(AW - 1 downto 0);
    signal fifo_rd_data : std_logic_vector(7 downto 0);
    signal r_pending : std_logic_vector(1 downto 0) := "00";
begin
    -- synthesis translate_off
    assert FIFO_DEPTH = 2 ** AW
        report "f00_ps2_kbd: FIFO_DEPTH must be a power of two"
        severity failure;
    -- synthesis translate_on

    fifo_rd_addr <= head + to_unsigned(scan_idx, AW)
                    when scan_active = '1' and RAW_REQ = '0'
                    else head;
    fifo_rd_data <= fifo(to_integer(fifo_rd_addr));
    RAW_DATA <= fifo_rd_data when count_r > 0 else x"00";
    READY <= '1' when count_r > 0 else '0';
    OVERFLOW <= overflow_r;
    COUNT <= std_logic_vector(to_unsigned(count_r, 8));
    ASCII_DATA <= scan_char when scan_done = '1' else x"00";
    FRAME_ERROR <= frame_err;
    ERROR_STICKY <= err_sticky;

    process(CLK, RESET_N)
        variable code : std_logic_vector(7 downto 0);
        variable tr   : std_logic_vector(17 downto 0);
        variable shifted : std_logic;
        variable v_head, v_tail : unsigned(AW - 1 downto 0);
        variable v_count : natural range 0 to FIFO_DEPTH;
        variable push, pop_raw, pop_ascii : boolean;
        variable parity_ok : std_logic;
    begin
        if RESET_N = '0' then
            ps2_clk_s <= (others => '1');
            ps2_data_s <= (others => '1');
            ps2_clk_prev <= '1';
            rx_bits <= 0;
            rx_timer <= 0;
            rx_valid <= '0';
            frame_err <= '0';
            err_sticky <= '0';
            head <= (others => '0');
            tail <= (others => '0');
            count_r <= 0;
            overflow_r <= '0';
            shift_l <= '0'; shift_r <= '0'; caps <= '0';
            pending <= "00";
            scan_active <= '0';
            scan_done <= '0';
            scan_idx <= 0;
            scan_char <= (others => '0');
            scan_consume <= 0;
        elsif rising_edge(CLK) then
            ps2_clk_s <= ps2_clk_s(0) & PS2_CLK;
            ps2_data_s <= ps2_data_s(0) & PS2_DATA;
            ps2_clk_prev <= ps2_clk_s(1);
            rx_valid <= '0';
            frame_err <= '0';

            ------------------------------------------------------
            -- PS/2 receiver: sample on falling clock edges
            ------------------------------------------------------
            if ps2_clk_prev = '1' and ps2_clk_s(1) = '0' then
                rx_timer <= 0;
                rx_shift <= ps2_data_s(1) & rx_shift(10 downto 1);
                if rx_bits = 10 then
                    -- this edge delivers the stop bit; after 10
                    -- shifts rx_shift holds parity at bit10,
                    -- data d7..d0 at bits 9..2, start at bit1
                    rx_bits <= 0;
                    parity_ok := rx_shift(10) xor rx_shift(9) xor
                                 rx_shift(8) xor rx_shift(7) xor
                                 rx_shift(6) xor rx_shift(5) xor
                                 rx_shift(4) xor rx_shift(3) xor
                                 rx_shift(2) xor rx_shift(1);
                    if ps2_data_s(1) = '1' and
                       rx_shift(1) = '0' and parity_ok = '1' then
                        rx_byte <= rx_shift(9 downto 2);
                        rx_valid <= '1';
                    else
                        frame_err <= '1';
                        err_sticky <= '1';
                    end if;
                else
                    rx_bits <= rx_bits + 1;
                end if;
            elsif rx_bits > 0 then
                if rx_timer = TIMEOUT_CYCLES then
                    rx_bits <= 0;      -- abandoned frame
                    rx_timer <= 0;
                    frame_err <= '1';
                    err_sticky <= '1';
                else
                    rx_timer <= rx_timer + 1;
                end if;
            end if;

            ------------------------------------------------------
            -- FIFO push/pop/clear (variables so simultaneous
            -- push+pop compose correctly)
            ------------------------------------------------------
            v_head := head;
            v_tail := tail;
            v_count := count_r;
            push := rx_valid = '1';
            pop_raw := RAW_POP = '1' and count_r > 0;
            pop_ascii := ASCII_POP = '1' and scan_done = '1';

            if CLEAR = '1' then
                v_head := tail;
                v_count := 0;
                overflow_r <= '0';
                err_sticky <= '0';
                shift_l <= '0';
                shift_r <= '0';
                pending <= "00";
                -- caps retained (simulator behaviour)
                scan_done <= '0';
                scan_active <= '0';
            else
                if pop_ascii then
                    v_head := head +
                        to_unsigned(scan_consume, AW);
                    v_count := count_r - scan_consume;
                    shift_l <= r_shift_l;
                    shift_r <= r_shift_r;
                    caps <= r_caps;
                    pending <= r_pending;
                    scan_done <= '0';
                    scan_active <= '0';
                elsif pop_raw then
                    v_head := head + 1;
                    v_count := count_r - 1;
                    scan_done <= '0';
                    scan_active <= '0';
                end if;
                if push then
                    if v_count < FIFO_DEPTH then
                        fifo(to_integer(v_tail)) <= rx_byte;
                        v_tail := v_tail + 1;
                        v_count := v_count + 1;
                        scan_done <= '0';
                        scan_active <= '0';
                    else
                        overflow_r <= '1';  -- byte dropped
                    end if;
                end if;
            end if;
            head <= v_head;
            tail <= v_tail;
            count_r <= v_count;

            ------------------------------------------------------
            -- Background translation scanner. Runs when idle and
            -- the FIFO is non-empty; any push/pop/clear above
            -- resets scan_active/scan_done, restarting it against
            -- the new queue contents next cycle.
            ------------------------------------------------------
            if CLEAR = '0' and RAW_REQ = '0' and not push and
               not pop_raw and not pop_ascii then
                if scan_active = '0' and scan_done = '0' and
                   count_r > 0 then
                    scan_active <= '1';
                    scan_idx <= 0;
                    scan_char <= (others => '0');
                    w_shift_l <= shift_l;
                    w_shift_r <= shift_r;
                    w_caps <= caps;
                    w_pending <= pending;
                elsif scan_active = '1' then
                    if scan_idx >= count_r then
                        -- queue held only modifiers/breaks: a
                        -- CONSOLE read consumes all of it
                        scan_active <= '0';
                        scan_done <= '1';
                        scan_consume <= count_r;
                        r_shift_l <= w_shift_l;
                        r_shift_r <= w_shift_r;
                        r_caps <= w_caps;
                        r_pending <= w_pending;
                    else
                        code := fifo_rd_data;
                        scan_idx <= scan_idx + 1;
                        if w_pending = "00" and
                           (code = x"E0" or code = x"F0") then
                            if code = x"E0" then
                                w_pending <= "10";
                            else
                                w_pending <= "01";
                            end if;
                        elsif w_pending = "10" and code = x"F0" then
                            w_pending <= "11";
                        elsif w_pending = "01" or w_pending = "11" then
                            -- break code
                            if code = x"12" then
                                w_shift_l <= '0';
                            elsif code = x"59" then
                                w_shift_r <= '0';
                            end if;
                            w_pending <= "00";
                        elsif w_pending = "10" then
                            -- extended make: keypad enter / slash
                            w_pending <= "00";
                            if code = x"5A" or code = x"4A" then
                                scan_active <= '0';
                                scan_done <= '1';
                                scan_consume <= scan_idx + 1;
                                if code = x"5A" then
                                    scan_char <= x"0A";
                                else
                                    scan_char <= x"2F";
                                end if;
                                r_shift_l <= w_shift_l;
                                r_shift_r <= w_shift_r;
                                r_caps <= w_caps;
                                r_pending <= "00";
                            end if;
                        elsif code = x"12" then
                            w_shift_l <= '1';
                        elsif code = x"59" then
                            w_shift_r <= '1';
                        elsif code = x"58" then
                            w_caps <= not w_caps;
                        else
                            tr := translate(code);
                            if tr(17) = '1' then
                                shifted := w_shift_l or w_shift_r;
                                if tr(16) = '1' and w_caps = '1' then
                                    shifted := not shifted;
                                end if;
                                scan_active <= '0';
                                scan_done <= '1';
                                scan_consume <= scan_idx + 1;
                                if shifted = '1' then
                                    scan_char <= tr(15 downto 8);
                                else
                                    scan_char <= tr(7 downto 0);
                                end if;
                                r_shift_l <= w_shift_l;
                                r_shift_r <= w_shift_r;
                                r_caps <= w_caps;
                                r_pending <= "00";
                            end if;
                            -- untranslatable make codes (function
                            -- keys etc.) are skipped, as in the
                            -- simulator
                        end if;
                    end if;
                end if;
            end if;
        end if;
    end process;
end architecture rtl;
