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

    -- sample FIFO, 16 stereo samples. ONE read port: the up
    -- to 4 samples for a packet are prefetched one per clock
    -- at H=724..727 into samp_r and the packet is latched at
    -- H=728 (symbols start at 734, so this is invisible on
    -- the wire). Reading fifo(head..head+3) combinationally
    -- in one cycle made Gowin replicate the RAM per read
    -- port: 32 SSRAM standalone for a 16x32 FIFO (one port
    -- is 8: SSRAM = 16x4, (16/16)*ceil(32/4)). Repack4
    -- trial overflowed SSRAM 272/270; this saves 24.
    -- Snapshot semantics: take_r is decided at H=724 exactly
    -- as the old single-cycle latch decided it; samples
    -- pushed at H=725..728 wait for the next line, and a
    -- push into a full FIFO at H=724..727 drops (overflow
    -- sticks) where the old code accepted it at H=724
    -- against the same-cycle pop -- full needs sustained
    -- over-supply, drain capacity is ~2.6x the 48 kHz rate.
    type fifo_t is array (0 to 15)
        of std_logic_vector(31 downto 0);
    attribute syn_ramstyle : string;
    signal fifo : fifo_t := (others => (others => '0'));
    attribute syn_ramstyle of fifo : signal is
        "distributed_ram";  -- never BSRAM: 26/26 committed
    signal f_head, f_tail : unsigned(3 downto 0) := (others => '0');
    signal f_count : natural range 0 to 16 := 0;
    signal overflow_r : std_logic := '0';
    type samp_t is array (0 to 3)
        of std_logic_vector(31 downto 0);
    signal samp_r : samp_t := (others => (others => '0'));
    signal take_r : natural range 0 to 4 := 0;

    -- latched packet as shift registers: header 32 bits,
    -- subpackets 4x64 bits, LSB first (byte 0 bit 0 at
    -- bit 0). Symbol generation then reads fixed bit
    -- positions instead of a 64:1 mux per output bit
    -- (logic fit, 24 Dec 2026); the registers shift during
    -- the packet symbols H=734..765.
    type header_t is array (0 to 2)  -- byte3=BCH, never stored
        of std_logic_vector(7 downto 0);
    type sub_shift_t is array (0 to 3)
        of std_logic_vector(63 downto 0);
    signal header_shift_r : std_logic_vector(31 downto 0) :=
        (others => '0');
    signal sub_shift_r : sub_shift_t :=
        (others => (others => '0'));
    -- header bytes registered at H=728, BCH'd at H=732 by
    -- the same single BCH circuit that builds subpackets
    -- at H=728..731 (see process below)
    signal hdr_r : header_t := (others => (others => '0'));
    signal frame_cnt : natural range 0 to 191 := 0;  -- IEC block

    constant N_ACR   : natural := 6144;
    constant CTS_ACR : natural := 27000;
begin
    FIFO_OVERFLOW <= overflow_r;

    ----------------------------------------------------------------
    -- Prefetch H=724..727, packet build H=728..732, FIFO mgmt.
    -- The packet used to be built in one cycle at H=728: four
    -- subpacket BCH circuits + a header BCH + eight parity
    -- circuits in parallel (~790 LUT standalone, 24 Dec 2026).
    -- Symbols do not start until H=734, so build one
    -- subpacket per clock at H=728..731 and the header at
    -- H=732 through ONE BCH circuit. Wire-visible timing and
    -- contents are unchanged; the FIFO pop still happens at
    -- H=728 exactly as before.
    ----------------------------------------------------------------
    process(CLK, RESET_N)
        variable hdr : bytes_t;
        variable sub : bytes_t;
        variable b_flags : std_logic_vector(3 downto 0);
        variable fc : natural range 0 to 191;
        variable samp : std_logic_vector(31 downto 0);
        variable push, pop : boolean;
        variable pop_n : natural range 0 to 4;
        variable s_idx : natural range 0 to 3;
        variable ecc_data : bytes_t;
    begin
        if RESET_N = '0' then
            f_head <= (others => '0');
            f_tail <= (others => '0');
            f_count <= 0;
            overflow_r <= '0';
            samp_r <= (others => (others => '0'));
            take_r <= 0;
            frame_cnt <= 0;
            header_shift_r <= (others => '0');
            hdr_r <= (others => (others => '0'));
            sub_shift_r <= (others => (others => '0'));
        elsif rising_edge(CLK) then
            push := SAMPLE_VALID = '1';
            pop := false;
            pop_n := 0;

            -- sequential prefetch, single FIFO read port
            if POS_H >= 724 and POS_H <= 727 then
                samp_r(POS_H - 724) <= fifo(to_integer(
                    f_head + (POS_H - 724)));
                if POS_H = 724 then
                    if POS_V = 490 or POS_V = 491 or
                       POS_V = 492 or f_count = 0 then
                        take_r <= 0;
                    elsif f_count >= 4 then
                        take_r <= 4;
                    else
                        take_r <= f_count;
                    end if;
                end if;
            end if;

            if POS_H = 728 then
                -- decide this line's packet: header bytes,
                -- IEC frame count, FIFO pop (all as the old
                -- single-cycle latch did at H=728)
                hdr := (others => x"00");
                if POS_V = 490 then
                    hdr(0) := x"01";  -- ACR
                elsif POS_V = 491 then
                    hdr(0) := x"82"; hdr(1) := x"02";
                    hdr(2) := x"0D";  -- AVI InfoFrame
                elsif POS_V = 492 then
                    hdr(0) := x"84"; hdr(1) := x"01";
                    hdr(2) := x"0A";  -- Audio InfoFrame
                elsif take_r > 0 then
                    hdr(0) := x"02";  -- audio sample packet
                    hdr(1) := std_logic_vector(
                        to_unsigned(2 ** take_r - 1, 8));
                    b_flags := "0000";
                    fc := frame_cnt;
                    for i in 0 to 3 loop
                        if i < take_r then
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
                    pop := true;
                    pop_n := take_r;
                end if;
                -- take_r = 0 on an audio line: null packet,
                -- header all zero
                hdr_r(0) <= hdr(0);
                hdr_r(1) <= hdr(1);
                hdr_r(2) <= hdr(2);
            end if;

            if POS_H >= 728 and POS_H <= 731 then
                -- build subpacket s_idx: one BCH circuit
                -- reused four times, not four in parallel
                s_idx := POS_H - 728;
                sub := (others => x"00");
                if POS_V = 490 then
                    -- ACR: CTS/N in every subpacket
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
                elsif POS_V = 491 and s_idx = 0 then
                    -- AVI InfoFrame: RGB, 4:3, VIC 3
                    sub(1) := x"00";  -- Y=RGB, active fmt absent
                    sub(2) := x"08";  -- 4:3 picture aspect
                    sub(4) := x"03";  -- VIC 3 (720x480p59.94)
                    -- checksum: header+payload sum = 0
                    sub(0) := std_logic_vector(to_unsigned(
                        (256 - ((16#82# + 2 + 13 + 0 + 8 + 0 + 3)
                                mod 256)) mod 256, 8));
                elsif POS_V = 492 and s_idx = 0 then
                    -- Audio InfoFrame: 2ch L-PCM 48 kHz 16-bit
                    sub(1) := x"11";  -- CT=L-PCM, CC=1 (2ch)
                    sub(2) := x"0D";  -- SF=48k, SS=16b
                    sub(0) := std_logic_vector(to_unsigned(
                        (256 - ((16#84# + 1 + 10 + 16#11# + 16#0D#)
                                mod 256)) mod 256, 8));
                elsif take_r > 0 and s_idx < take_r and
                      POS_V /= 490 and POS_V /= 491 and
                      POS_V /= 492 then
                    samp := samp_r(s_idx);
                    sub(1) := samp(7 downto 0);    -- L lo
                    sub(2) := samp(15 downto 8);   -- L hi
                    sub(4) := samp(23 downto 16);  -- R lo
                    sub(5) := samp(31 downto 24);  -- R hi
                    sub(6)(3) := parity16(samp(15 downto 0));
                    sub(6)(7) := parity16(samp(31 downto 16));
                end if;
                -- else zero subpacket (null packet, InfoFrame
                -- padding, or audio slot beyond take_r)
                for i in 0 to 6 loop
                    sub_shift_r(s_idx)(8 * i + 7 downto 8 * i)
                        <= sub(i);
                end loop;
                sub_shift_r(s_idx)(63 downto 56) <=
                    bch(sub, 7);
            end if;

            if POS_H = 732 then
                -- header + its BCH; packet complete two
                -- clocks before symbols at H=734
                ecc_data := (others => x"00");
                ecc_data(0) := hdr_r(0);
                ecc_data(1) := hdr_r(1);
                ecc_data(2) := hdr_r(2);
                header_shift_r(7 downto 0) <= hdr_r(0);
                header_shift_r(15 downto 8) <= hdr_r(1);
                header_shift_r(23 downto 16) <= hdr_r(2);
                header_shift_r(31 downto 24) <=
                    bch(ecc_data, 3);
            end if;

            -- shift the packet out during its symbols
            if POS_H >= 734 and POS_H <= 764 then
                header_shift_r <= '0' &
                    header_shift_r(31 downto 1);
                for s in 0 to 3 loop
                    sub_shift_r(s) <= "00" &
                        sub_shift_r(s)(63 downto 2);
                end loop;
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
    process(POS_H, HSYNC, VSYNC, header_shift_r, sub_shift_r)
        variable nib_b, nib_g, nib_r :
            std_logic_vector(3 downto 0);
    begin
        nib_b := (others => '0'); nib_g := (others => '0');
        nib_r := (others => '0');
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
            -- channel 0 (blue): header bit-serial, packet
            -- start marker in bit 3 of the first symbol
            if POS_H = 734 then
                nib_b := '0' & header_shift_r(0) &
                         VSYNC & HSYNC;
            else
                nib_b := '1' & header_shift_r(0) &
                         VSYNC & HSYNC;
            end if;
            SYM_B <= terc4(nib_b);
            -- channels 1/2 (green/red): subpacket interleave,
            -- two bits per subpacket per symbol, LSB first
            for s in 0 to 3 loop
                nib_g(s) := sub_shift_r(s)(0);
                nib_r(s) := sub_shift_r(s)(1);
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
