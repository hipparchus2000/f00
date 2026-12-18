-- f00 HDMI audio packet scheduler: data islands in horizontal
-- blanking carrying 48 kHz stereo L-PCM audio sample packets,
-- Audio Clock Regeneration (ACR), AVI and Audio InfoFrames.
-- Jeff, 18 Dec 2026: AY sound out through the HDMI to the TV.
--
-- Timing contract with f00_video_text: POS_H/POS_V give the
-- pixel position whose TMDS symbols are being composed this
-- cycle (720x480, H_TOTAL=858, V_TOTAL=525, negative syncs);
-- HSYNC/VSYNC are the sync levels for that pixel. Outputs are
-- combinational for that pixel; the video entity registers them
-- to align with its TMDS encoders.
--
-- Island layout (one packet per line, in horizontal blanking
-- after active video ends at H=720):
--   H 724..731  data island preamble (CTL 0101)
--   H 732..733  leading guard band
--   H 734..765  packet, TERC4 on all three channels
--   H 766..767  trailing guard band
-- Video preamble/guard before active video:
--   H 848..855  video preamble (CTL 0001)
--   H 856..857  video guard band
-- Packet choice by line: V=490 ACR, V=491 AVI InfoFrame,
-- V=492 Audio InfoFrame, all other lines audio samples (the
-- samples buffered in the FIFO, 1..4 per packet; an empty FIFO
-- sends a null packet). ACR/infoframes once per frame in
-- vertical blanking; audio FIFO (16 deep) absorbs the three
-- skipped lines (~4.6 samples) and drains at up to 4/line.
--
-- ACR: fs=48 kHz, pixel clock 27 MHz exactly, so the HDMI
-- recommended N=6144 gives CTS = 27e6*6144/(128*48000) = 27000
-- exactly -- no drift to track, both clocks derive from the
-- same oscillator. Some sinks are picky about ACR; that risk
-- can only be retired on a real TV (see tang README).
--
-- Packet coding per HDMI 1.4 section 5.2: header 3 bytes + BCH
-- ECC byte on channel 0 (bit-serial, HSYNC/VSYNC in the low
-- TERC4 bits, packet-start marker in bit 3 of the first
-- symbol), four 7-byte subpackets + BCH each interleaved on
-- channels 1/2. BCH generator 1+x^6+x^7+x^8, implemented as
-- the equivalent right-shifting LFSR (feedback 0x83), verified
-- in the testbench by independent decode.
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_hdmi_audio is
    port (
        CLK          : in  std_logic;
        RESET_N      : in  std_logic;
        POS_H        : in  natural range 0 to 857;
        POS_V        : in  natural range 0 to 524;
        HSYNC        : in  std_logic;
        VSYNC        : in  std_logic;
        SAMPLE_L     : in  std_logic_vector(15 downto 0);
        SAMPLE_R     : in  std_logic_vector(15 downto 0);
        SAMPLE_VALID : in  std_logic;
        -- combinational outputs for pixel (POS_H, POS_V)
        MODE         : out std_logic_vector(2 downto 0);
        -- 0 normal, 1 data preamble, 2 video preamble,
        -- 3 data guard, 4 video guard, 5 packet
        SYM_R        : out std_logic_vector(9 downto 0);
        SYM_G        : out std_logic_vector(9 downto 0);
        SYM_B        : out std_logic_vector(9 downto 0);
        FIFO_OVERFLOW : out std_logic
    );
end entity f00_hdmi_audio;

architecture rtl of f00_hdmi_audio is
    function terc4(nib : std_logic_vector(3 downto 0))
        return std_logic_vector is
    begin
        case nib is
            when x"0" => return "1010011100";
            when x"1" => return "1001100011";
            when x"2" => return "1011100100";
            when x"3" => return "1011100010";
            when x"4" => return "0101110001";
            when x"5" => return "0100011110";
            when x"6" => return "0110001110";
            when x"7" => return "0100111100";
            when x"8" => return "1011001100";
            when x"9" => return "0100111001";
            when x"A" => return "0110011100";
            when x"B" => return "1011000110";
            when x"C" => return "1010001110";
            when x"D" => return "1001110001";
            when x"E" => return "0101100011";
            when others => return "1011000011";
        end case;
    end function;

    -- BCH ECC over n bytes (header 3, subpacket 7)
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

    function parity16(v : std_logic_vector(15 downto 0))
        return std_logic is
        variable p : std_logic := '0';
    begin
        for i in 0 to 15 loop
            p := p xor v(i);
        end loop;
        return p;  -- even parity bit value for IEC 60958
    end function;

    -- sample FIFO, 16 stereo samples
    type fifo_t is array (0 to 15)
        of std_logic_vector(31 downto 0);
    signal fifo : fifo_t := (others => (others => '0'));
    signal f_head, f_tail : unsigned(3 downto 0) := (others => '0');
    signal f_count : natural range 0 to 16 := 0;
    signal overflow_r : std_logic := '0';

    -- latched packet: header 4 bytes, subpackets 4x8 bytes
    type header_t is array (0 to 3)
        of std_logic_vector(7 downto 0);
    type sub_t is array (0 to 3, 0 to 7)
        of std_logic_vector(7 downto 0);
    signal header_r : header_t := (others => (others => '0'));
    signal sub_r : sub_t := (others => (others => x"00"));
    signal frame_cnt : natural range 0 to 191 := 0;  -- IEC block

    constant N_ACR   : natural := 6144;
    constant CTS_ACR : natural := 27000;
begin
    FIFO_OVERFLOW <= overflow_r;

    ----------------------------------------------------------------
    -- Packet latch at H=724 (preamble start) + FIFO management
    ----------------------------------------------------------------
    process(CLK, RESET_N)
        variable hdr : bytes_t;
        variable sub : bytes_t;
        variable n_take : natural range 0 to 4;
        variable b_flags : std_logic_vector(3 downto 0);
        variable fc : natural range 0 to 191;
        variable samp : std_logic_vector(31 downto 0);
        variable push, pop : boolean;
        variable pop_n : natural range 0 to 4;
    begin
        if RESET_N = '0' then
            f_head <= (others => '0');
            f_tail <= (others => '0');
            f_count <= 0;
            overflow_r <= '0';
            frame_cnt <= 0;
            header_r <= (others => (others => '0'));
            sub_r <= (others => (others => x"00"));
        elsif rising_edge(CLK) then
            push := SAMPLE_VALID = '1';
            pop := false;
            pop_n := 0;

            if POS_H = 724 then
                -- build this line's packet
                hdr := (others => x"00");
                for s in 0 to 3 loop
                    for i in 0 to 7 loop
                        sub_r(s, i) <= x"00";
                    end loop;
                end loop;
                if POS_V = 490 then
                    -- ACR packet, type 0x01
                    hdr(0) := x"01";
                    sub := (others => x"00");
                    sub(1) := std_logic_vector(
                        to_unsigned(CTS_ACR / 65536, 8));
                    sub(2) := std_logic_vector(
                        to_unsigned((CTS_ACR / 256) mod 256, 8));
                    sub(3) := std_logic_vector(
                        to_unsigned(CTS_ACR mod 256, 8));
                    sub(4) := std_logic_vector(
                        to_unsigned(N_ACR / 65536, 8));
                    sub(5) := std_logic_vector(
                        to_unsigned((N_ACR / 256) mod 256, 8));
                    sub(6) := std_logic_vector(
                        to_unsigned(N_ACR mod 256, 8));
                    for s in 0 to 3 loop
                        for i in 0 to 6 loop
                            sub_r(s, i) <= sub(i);
                        end loop;
                        sub_r(s, 7) <= bch(sub, 7);
                    end loop;
                elsif POS_V = 491 then
                    -- AVI InfoFrame: type 0x82 ver 2 len 13,
                    -- RGB, 4:3, VIC 3 (720x480p59.94)
                    hdr(0) := x"82"; hdr(1) := x"02";
                    hdr(2) := x"0D";
                    sub := (others => x"00");
                    sub(1) := x"00";  -- Y=RGB, active fmt absent
                    sub(2) := x"08";  -- 4:3 picture aspect
                    sub(3) := x"00";
                    sub(4) := x"03";  -- VIC 3
                    -- checksum in sub(0): header+payload sum = 0
                    sub(0) := std_logic_vector(to_unsigned(
                        (256 - ((16#82# + 2 + 13 + 0 + 8 + 0 + 3)
                                mod 256)) mod 256, 8));
                    for i in 0 to 6 loop
                        sub_r(0, i) <= sub(i);
                    end loop;
                    sub_r(0, 7) <= bch(sub, 7);
                    sub := (others => x"00");
                    for s in 1 to 3 loop
                        sub_r(s, 7) <= bch(sub, 7);
                    end loop;
                elsif POS_V = 492 then
                    -- Audio InfoFrame: type 0x84 ver 1 len 10,
                    -- 2ch L-PCM, 48 kHz, 16-bit
                    hdr(0) := x"84"; hdr(1) := x"01";
                    hdr(2) := x"0A";
                    sub := (others => x"00");
                    sub(1) := x"11";  -- CT=L-PCM, CC=1 (2ch)
                    sub(2) := x"0D";  -- SF=48k (3<<2), SS=16b (1)
                    sub(0) := std_logic_vector(to_unsigned(
                        (256 - ((16#84# + 1 + 10 + 16#11# + 16#0D#)
                                mod 256)) mod 256, 8));
                    for i in 0 to 6 loop
                        sub_r(0, i) <= sub(i);
                    end loop;
                    sub_r(0, 7) <= bch(sub, 7);
                    sub := (others => x"00");
                    for s in 1 to 3 loop
                        sub_r(s, 7) <= bch(sub, 7);
                    end loop;
                elsif f_count = 0 then
                    -- null packet (header all zero)
                    sub := (others => x"00");
                    for s in 0 to 3 loop
                        sub_r(s, 7) <= bch(sub, 7);
                    end loop;
                else
                    -- audio sample packet, type 0x02
                    if f_count >= 4 then
                        n_take := 4;
                    else
                        n_take := f_count;
                    end if;
                    hdr(0) := x"02";
                    hdr(1) := std_logic_vector(
                        to_unsigned(2 ** n_take - 1, 8));
                    b_flags := "0000";
                    fc := frame_cnt;
                    for i in 0 to 3 loop
                        if i < n_take then
                            if fc = 0 then
                                b_flags(i) := '1';
                            end if;
                            if fc = 191 then
                                fc := 0;
                            else
                                fc := fc + 1;
                            end if;
                        end if;
                    end loop;
                    frame_cnt <= fc;
                    hdr(2) := b_flags & "0000";
                    for i in 0 to 3 loop
                        if i < n_take then
                            samp := fifo(to_integer(
                                f_head + i));
                            sub := (others => x"00");
                            sub(1) := samp(7 downto 0);    -- L lo
                            sub(2) := samp(15 downto 8);   -- L hi
                            sub(4) := samp(23 downto 16);  -- R lo
                            sub(5) := samp(31 downto 24);  -- R hi
                            sub(6)(3) := parity16(samp(15 downto 0));
                            sub(6)(7) := parity16(samp(31 downto 16));
                            for j in 0 to 6 loop
                                sub_r(i, j) <= sub(j);
                            end loop;
                            sub_r(i, 7) <= bch(sub, 7);
                        else
                            sub := (others => x"00");
                            sub_r(i, 7) <= bch(sub, 7);
                        end if;
                    end loop;
                    pop := true;
                    pop_n := n_take;
                end if;
                header_r(0) <= hdr(0);
                header_r(1) <= hdr(1);
                header_r(2) <= hdr(2);
                header_r(3) <= bch(hdr, 3);
            end if;

            -- FIFO push/pop accounting
            if push and pop then
                fifo(to_integer(f_tail)) <= SAMPLE_R & SAMPLE_L;
                f_tail <= f_tail + 1;
                f_head <= f_head + pop_n;
                f_count <= f_count + 1 - pop_n;
            elsif push then
                if f_count < 16 then
                    fifo(to_integer(f_tail)) <= SAMPLE_R & SAMPLE_L;
                    f_tail <= f_tail + 1;
                    f_count <= f_count + 1;
                else
                    overflow_r <= '1';
                end if;
            elsif pop then
                f_head <= f_head + pop_n;
                f_count <= f_count - pop_n;
            end if;
        end if;
    end process;

    ----------------------------------------------------------------
    -- Combinational symbol generation for pixel (POS_H, POS_V)
    ----------------------------------------------------------------
    process(POS_H, HSYNC, VSYNC, header_r, sub_r)
        variable idx : natural range 0 to 31;
        variable byte_i : natural range 0 to 7;
        variable phase : natural range 0 to 3;
        variable nib_b, nib_g, nib_r : std_logic_vector(3 downto 0);
        variable hdr_bit : std_logic;
    begin
        MODE <= "000";
        SYM_R <= (others => '0');
        SYM_G <= (others => '0');
        SYM_B <= (others => '0');
        if POS_H >= 724 and POS_H <= 731 then
            MODE <= "001";  -- data island preamble
        elsif POS_H = 732 or POS_H = 733 or
              POS_H = 766 or POS_H = 767 then
            MODE <= "011";  -- data guard band
            SYM_B <= terc4("11" & VSYNC & HSYNC);
            SYM_G <= "0100110011";
            SYM_R <= "0100110011";
        elsif POS_H >= 734 and POS_H <= 765 then
            MODE <= "101";  -- packet
            idx := POS_H - 734;
            -- channel 0 (blue): header bit-serial
            hdr_bit := header_r(idx / 8)(idx mod 8);
            if idx = 0 then
                nib_b := '0' & hdr_bit & VSYNC & HSYNC;
            else
                nib_b := '1' & hdr_bit & VSYNC & HSYNC;
            end if;
            SYM_B <= terc4(nib_b);
            -- channels 1/2 (green/red): subpacket interleave;
            -- symbol idx carries byte idx/4, green bit s =
            -- subpacket s bit 2*(idx mod 4), red bit s =
            -- subpacket s bit 2*(idx mod 4)+1
            byte_i := idx / 4;
            phase := idx mod 4;
            for s in 0 to 3 loop
                nib_g(s) := sub_r(s, byte_i)(2 * phase);
                nib_r(s) := sub_r(s, byte_i)(2 * phase + 1);
            end loop;
            SYM_G <= terc4(nib_g);
            SYM_R <= terc4(nib_r);
        elsif POS_H >= 848 and POS_H <= 855 then
            MODE <= "010";  -- video preamble
        elsif POS_H = 856 or POS_H = 857 then
            MODE <= "100";  -- video guard band
            SYM_B <= "1011001100";
            SYM_G <= "0100110011";
            SYM_R <= "1011001100";
        end if;
    end process;
end architecture rtl;
