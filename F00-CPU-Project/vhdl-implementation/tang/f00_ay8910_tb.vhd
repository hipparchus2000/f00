-- Testbench for f00_ay8910: register masking, tone period,
-- mixer gating, noise LFSR, envelope shapes, 48 kHz sample rate
-- and sample content (DC blocker settles to silence).
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_ay8910_tb is
end entity f00_ay8910_tb;

architecture sim of f00_ay8910_tb is
    signal clk : std_logic := '0';
    signal reset_n : std_logic := '0';
    signal reg_addr : std_logic_vector(3 downto 0) := x"0";
    signal reg_wdata : std_logic_vector(7 downto 0) := x"00";
    signal reg_we : std_logic := '0';
    signal reg_rdata : std_logic_vector(7 downto 0);
    signal sample_l, sample_r : std_logic_vector(15 downto 0);
    signal sample_valid, pwm_out : std_logic;
    signal dbg_tone : std_logic_vector(2 downto 0);
    signal dbg_noise : std_logic;
    signal dbg_env : std_logic_vector(3 downto 0);
    signal checks : natural := 0;
begin
    clk <= not clk after 18.518 ns;  -- 27 MHz approx

    dut : entity work.f00_ay8910
        port map (CLK => clk, RESET_N => reset_n,
                  REG_ADDR => reg_addr, REG_WDATA => reg_wdata,
                  REG_WE => reg_we, REG_RDATA => reg_rdata,
                  SAMPLE_L => sample_l, SAMPLE_R => sample_r,
                  SAMPLE_VALID => sample_valid, PWM_OUT => pwm_out,
                  DBG_TONE => dbg_tone, DBG_NOISE => dbg_noise,
                  DBG_ENV => dbg_env);

    process
        procedure wr(reg : natural; val : natural) is
        begin
            reg_addr <= std_logic_vector(to_unsigned(reg, 4));
            reg_wdata <= std_logic_vector(to_unsigned(val, 8));
            reg_we <= '1';
            wait until rising_edge(clk);
            reg_we <= '0';
            wait until rising_edge(clk);
        end procedure;
        procedure check(cond : boolean; msg : string) is
        begin
            checks <= checks + 1;
            assert cond report "FAIL: " & msg severity failure;
            report "PASS: " & msg;
        end procedure;
        variable t0, t1 : time;
        variable prev : std_logic;
        variable n_samples : natural;
        variable saw_pos, saw_neg : boolean;
        variable noise_changes : natural;
        variable prev_noise : std_logic;
    begin
        reset_n <= '0';
        wait for 200 ns;
        reset_n <= '1';
        wait until rising_edge(clk);

        -- reset state: mixer all disabled
        reg_addr <= x"7";
        wait for 1 ns;
        check(reg_rdata = x"3F", "reset mixer = 0x3F (all off)");

        -- register masking: R1 coarse is 4 bits, R6 5, R8 5, R13 4
        wr(1, 16#FF#);
        reg_addr <= x"1"; wait for 1 ns;
        check(reg_rdata = x"0F", "R1 masked to 4 bits");
        wr(6, 16#FF#);
        reg_addr <= x"6"; wait for 1 ns;
        check(reg_rdata = x"1F", "R6 masked to 5 bits");
        wr(8, 16#FF#);
        reg_addr <= x"8"; wait for 1 ns;
        check(reg_rdata = x"1F", "R8 masked to 5 bits");

        -- tone A period 240 -> 105468.75/240 = 439.5 Hz,
        -- toggle every 240*128 = 30720 clocks
        wr(0, 240); wr(1, 0);
        wr(7, 16#3E#);          -- tone A on, rest off
        wr(8, 15);              -- A full volume
        prev := dbg_tone(0);
        wait until dbg_tone(0) /= prev;
        t0 := now;
        prev := dbg_tone(0);
        wait until dbg_tone(0) /= prev;
        t1 := now;
        check(abs((t1 - t0) - 30720 * 37.037 ns) < 200 ns,
              "tone A period 240 toggles every 30720 clocks");

        -- samples: 48 kHz rate and non-silent content
        n_samples := 0; saw_pos := false; saw_neg := false;
        for i in 1 to 270000 loop
            wait until rising_edge(clk);
            if sample_valid = '1' then
                n_samples := n_samples + 1;
                if signed(sample_l) > 1000 then
                    saw_pos := true;
                end if;
                if signed(sample_l) < -1000 then
                    saw_neg := true;
                end if;
            end if;
        end loop;
        check(abs(n_samples - 480) <= 1,
              "480 samples in 10 ms (48 kHz)");
        check(saw_pos and saw_neg,
              "tone A samples swing both polarities");

        -- mixer all off + volume 0: DC blocker settles to ~0
        wr(7, 16#3F#); wr(8, 0);
        for i in 1 to 1500000 loop
            wait until rising_edge(clk);
        end loop;
        check(abs(to_integer(signed(sample_l))) < 200,
              "silence settles near zero (DC blocker)");

        -- noise LFSR changes with period 1 (shift every
        -- 16*16 = 256 clocks)
        wr(6, 1);
        noise_changes := 0; prev_noise := dbg_noise;
        for i in 1 to 100000 loop
            wait until rising_edge(clk);
            if dbg_noise /= prev_noise then
                noise_changes := noise_changes + 1;
                prev_noise := dbg_noise;
            end if;
        end loop;
        check(noise_changes > 50, "noise LFSR toggles");

        -- envelope shape 0 (decay, hold 0), EP=1: step every
        -- 16 AY ticks = 256 clocks, 16 steps to bottom
        wr(11, 1); wr(12, 0);
        wr(13, 0);
        wait for 1 ns;
        check(dbg_env = x"F", "envelope decay starts at 15");
        for i in 1 to 20000 loop
            wait until rising_edge(clk);
        end loop;
        check(dbg_env = x"0", "envelope shape 0 decays to 0");

        -- envelope shape 13 (attack, hold max)
        wr(13, 13);
        wait for 1 ns;
        check(dbg_env = x"0", "envelope attack starts at 0");
        for i in 1 to 20000 loop
            wait until rising_edge(clk);
        end loop;
        check(dbg_env = x"F", "envelope shape 13 holds at 15");

        -- envelope shape 8 (repeat decay): level leaves 0 again
        wr(13, 8);
        for i in 1 to 20000 loop
            wait until rising_edge(clk);
        end loop;
        saw_pos := false;
        for i in 1 to 20000 loop
            wait until rising_edge(clk);
            if dbg_env > x"8" then
                saw_pos := true;
            end if;
        end loop;
        check(saw_pos, "envelope shape 8 repeats");

        report "f00_ay8910_tb: ALL " &
               integer'image(checks) & " CHECKS PASSED";
        std.env.stop;
        wait;
    end process;
end architecture sim;
