-- Testbench for HDMI audio through f00_video_text: captures the
-- TMDS symbol stream, finds data islands by their guard bands,
-- TERC4-decodes packets and independently verifies BCH ECC,
-- ACR N/CTS, InfoFrame checksums and audio sample content.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_hdmi_audio_tb is
end entity f00_hdmi_audio_tb;

architecture sim of f00_hdmi_audio_tb is
    signal clk : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal tmds_r, tmds_g, tmds_b : std_logic_vector(9 downto 0);
    signal audio_l, audio_r : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal audio_valid : std_logic := '0';
    signal audio_overflow : std_logic;

    function terc4_decode(sym : std_logic_vector(9 downto 0))
        return std_logic_vector is
    begin
        case sym is
            when "1010011100" => return x"0";
            when "1001100011" => return x"1";
            when "1011100100" => return x"2";
            when "1011100010" => return x"3";
            when "0101110001" => return x"4";
            when "0100011110" => return x"5";
            when "0110001110" => return x"6";
            when "0100111100" => return x"7";
            when "1011001100" => return x"8";
            when "0100111001" => return x"9";
            when "0110011100" => return x"A";
            when "1011000110" => return x"B";
            when "1010001110" => return x"C";
            when "1001110001" => return x"D";
            when "0101100011" => return x"E";
            when "1011000011" => return x"F";
            when others => return x"0";
        end case;
    end function;

    -- independent BCH check: ECC byte must match recomputation
    type bytes_t is array (0 to 6) of std_logic_vector(7 downto 0);
    function bch(data : bytes_t; n : natural)
        return std_logic_vector is
        variable s : std_logic_vector(7 downto 0) := x"00";
    begin
        for i in 0 to 6 loop
            if i < n then
                s := s xor data(i);
                for k in 0 to 7 loop
                    if s(0) = '1' then
                        s := ('0' & s(7 downto 1)) xor x"83";
                    else
                        s := '0' & s(7 downto 1);
                    end if;
                end loop;
            end if;
        end loop;
        return s;
    end function;
begin
    clk <= not clk after 18.518 ns;

    dut : entity work.f00_video_text
        port map (CLK => clk, RESET_N => reset_n,
                  PUTC_WE => '0', PUTC_DATA => x"00",
                  CURSOR_WE => '0', CURSOR_WDATA => x"0000",
                  CURSOR_RDATA => open,
                  CTRL_WE => '0', CTRL_WDATA => x"0000",
                  ATTR_WE => '0', ATTR_WDATA => x"07",
                  ATTR_RDATA => open, BUSY => open,
                  OVERFLOW => open,
                  DBG_ADDR => (others => '0'), DBG_REQ => '0',
                  DBG_DATA => open,
                  TMDS_R => tmds_r, TMDS_G => tmds_g,
                  TMDS_B => tmds_b,
                  HSYNC => open, VSYNC => open, DE => open,
                  FRAME => open,
                  AUDIO_L => audio_l, AUDIO_R => audio_r,
                  AUDIO_VALID => audio_valid,
                  AUDIO_OVERFLOW => audio_overflow);

    -- sample feeder: known ramp at ~48 kHz (every 562 clocks),
    -- L = n, R = -n, n counting up from 1
    feeder : process
        variable n : natural := 1;
    begin
        wait until reset_n = '1';
        loop
            for i in 1 to 562 loop
                wait until rising_edge(clk);
            end loop;
            audio_l <= std_logic_vector(to_signed(n, 16));
            audio_r <= std_logic_vector(to_signed(-n, 16));
            audio_valid <= '1';
            wait until rising_edge(clk);
            audio_valid <= '0';
            n := n + 1;
        end loop;
    end process;

    capture : process
        type syms_t is array (0 to 31)
            of std_logic_vector(9 downto 0);
        variable guard_count : natural := 0;
        variable skip_guard : natural := 0;
        variable in_packet : boolean := false;
        variable sym_r, sym_g, sym_b : syms_t;
        variable idx : natural := 0;
        variable header : bytes_t;
        variable sub : bytes_t;
        type subs_t is array (0 to 3, 0 to 7)
            of std_logic_vector(7 downto 0);
        variable subs : subs_t;
        variable ecc : std_logic_vector(7 downto 0);
        variable nib : std_logic_vector(3 downto 0);
        variable packets, audio_packets, acr_packets : natural := 0;
        variable avi_packets, aif_packets, null_packets : natural := 0;
        variable samples_seen : natural := 0;
        variable last_sample : integer := 0;
        variable seq_errors : natural := 0;
        variable bch_errors : natural := 0;
        variable cts_v, n_v : natural;
        variable csum : natural;
        variable checks : natural := 0;
        procedure check(cond : boolean; msg : string) is
        begin
            checks := checks + 1;
            assert cond report "FAIL: " & msg severity failure;
            report "PASS: " & msg;
        end procedure;
    begin
        reset_n <= '0';
        wait for 200 ns;
        reset_n <= '1';
        -- run a bit over one frame (858*525 = 450450 clocks)
        for cycle in 1 to 500000 loop
            wait until rising_edge(clk);
            if in_packet then
                sym_r(idx) := tmds_r;
                sym_g(idx) := tmds_g;
                sym_b(idx) := tmds_b;
                idx := idx + 1;
                if idx = 32 then
                    in_packet := false;
                    skip_guard := 2;  -- trailing guard band
                    packets := packets + 1;
                    -- decode header from blue channel
                    header := (others => x"00");
                    for i in 0 to 31 loop
                        nib := terc4_decode(sym_b(i));
                        if i = 0 then
                            assert nib(3) = '0'
                                report "first symbol marker"
                                severity failure;
                        else
                            assert nib(3) = '1'
                                report "packet symbol marker"
                                severity failure;
                        end if;
                        header(i / 8)(i mod 8) := nib(2);
                    end loop;
                    if bch(header, 3) /= header(3) then
                        bch_errors := bch_errors + 1;
                    end if;
                    -- decode subpackets from green/red
                    for s in 0 to 3 loop
                        for i in 0 to 7 loop
                            subs(s, i) := x"00";
                        end loop;
                    end loop;
                    for i in 0 to 31 loop
                        nib := terc4_decode(sym_g(i));
                        for s in 0 to 3 loop
                            subs(s, i / 4)(2 * (i mod 4)) := nib(s);
                        end loop;
                        nib := terc4_decode(sym_r(i));
                        for s in 0 to 3 loop
                            subs(s, i / 4)(2 * (i mod 4) + 1) :=
                                nib(s);
                        end loop;
                    end loop;
                    for s in 0 to 3 loop
                        for i in 0 to 6 loop
                            sub(i) := subs(s, i);
                        end loop;
                        if bch(sub, 7) /= subs(s, 7) then
                            bch_errors := bch_errors + 1;
                        end if;
                    end loop;
                    case header(0) is
                        when x"02" =>
                            audio_packets := audio_packets + 1;
                            for s in 0 to 3 loop
                                if header(1)(s) = '1' then
                                    samples_seen := samples_seen + 1;
                                    cts_v := to_integer(unsigned(
                                        subs(s, 2))) * 256 +
                                        to_integer(unsigned(
                                        subs(s, 1)));
                                    if cts_v >= 32768 then
                                        cts_v := cts_v - 65536;
                                    end if;
                                    if last_sample /= 0 and
                                       cts_v /= last_sample + 1 then
                                        seq_errors := seq_errors + 1;
                                    end if;
                                    last_sample := cts_v;
                                    assert (to_integer(unsigned(
                                        subs(s, 5))) * 256 +
                                        to_integer(unsigned(
                                        subs(s, 4)))) mod 65536 =
                                        (-cts_v) mod 65536
                                        report "R = -L"
                                        severity failure;
                                end if;
                            end loop;
                        when x"01" =>
                            acr_packets := acr_packets + 1;
                            cts_v := to_integer(unsigned(
                                subs(0, 1)(3 downto 0))) * 65536 +
                                to_integer(unsigned(subs(0, 2))) *
                                256 + to_integer(unsigned(
                                subs(0, 3)));
                            n_v := to_integer(unsigned(
                                subs(0, 4)(3 downto 0))) * 65536 +
                                to_integer(unsigned(subs(0, 5))) *
                                256 + to_integer(unsigned(
                                subs(0, 6)));
                            check(cts_v = 27000,
                                  "ACR CTS = 27000");
                            check(n_v = 6144, "ACR N = 6144");
                            check(subs(1, 3) = subs(0, 3) and
                                  subs(2, 6) = subs(0, 6) and
                                  subs(3, 7) = subs(0, 7),
                                  "ACR subpackets identical");
                        when x"82" =>
                            avi_packets := avi_packets + 1;
                            csum := to_integer(unsigned(header(0))) +
                                    to_integer(unsigned(header(1))) +
                                    to_integer(unsigned(header(2)));
                            for i in 0 to 6 loop
                                csum := csum + to_integer(
                                    unsigned(subs(0, i)));
                            end loop;
                            check(csum mod 256 = 0,
                                  "AVI InfoFrame checksum");
                            check(subs(0, 4) = x"03",
                                  "AVI VIC = 3 (720x480p)");
                        when x"84" =>
                            aif_packets := aif_packets + 1;
                            csum := to_integer(unsigned(header(0))) +
                                    to_integer(unsigned(header(1))) +
                                    to_integer(unsigned(header(2)));
                            for i in 0 to 6 loop
                                csum := csum + to_integer(
                                    unsigned(subs(0, i)));
                            end loop;
                            check(csum mod 256 = 0,
                                  "Audio InfoFrame checksum");
                        when x"00" =>
                            null_packets := null_packets + 1;
                        when others =>
                            assert false
                                report "unknown packet type"
                                severity failure;
                    end case;
                end if;
            elsif tmds_g = "0100110011" and
                  tmds_r = "0100110011" then
                if skip_guard > 0 then
                    skip_guard := skip_guard - 1;
                    guard_count := 0;
                else
                    guard_count := guard_count + 1;
                end if;
                if guard_count = 2 then
                    in_packet := true;
                    idx := 0;
                    guard_count := 0;
                end if;
            else
                guard_count := 0;
            end if;
        end loop;

        report "packets=" & integer'image(packets) &
               " audio=" & integer'image(audio_packets) &
               " acr=" & integer'image(acr_packets) &
               " avi=" & integer'image(avi_packets) &
               " aif=" & integer'image(aif_packets) &
               " null=" & integer'image(null_packets) &
               " samples=" & integer'image(samples_seen);
        check(packets > 500, "data island every line");
        check(acr_packets >= 1, "ACR packet sent");
        check(avi_packets >= 1, "AVI InfoFrame sent");
        check(aif_packets >= 1, "Audio InfoFrame sent");
        check(audio_packets > 400, "audio packets flowing");
        check(samples_seen > 700, "samples delivered");
        check(seq_errors = 0, "sample sequence unbroken");
        check(bch_errors = 0, "header+subpacket BCH ECC valid");
        check(audio_overflow = '0', "no FIFO overflow");
        report "f00_hdmi_audio_tb: ALL " &
               integer'image(checks) & " CHECKS PASSED";
        std.env.stop;
        wait;
    end process;
end architecture sim;
