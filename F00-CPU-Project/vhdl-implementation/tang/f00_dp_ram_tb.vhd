-- Testbench: f00_dp_ram16 behavioural branch (the Gowin DPB
-- branch needs the vendor primitive and is verified by the
-- Gowin synthesis trial, not here).
--   * INIT_VALUE fill, 1-cycle synchronous read on both ports
--   * write then read back across a 1024-word chunk boundary
--     (DEPTH=1500: addresses 1023/1024/1499)
--   * read-old on a same-address write, both ports
--   * INIT_BOOT sparse image: stub at 0..2, boot code at
--     0x2000, zero elsewhere, write/read over the image
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;
use std.env.all;

entity f00_dp_ram_tb is
end entity f00_dp_ram_tb;

architecture sim of f00_dp_ram_tb is
    signal clk : std_logic := '0';
    signal errors : natural := 0;

    signal a_addr, b_addr : natural range 0 to 1499 := 0;
    signal a_rdata, b_rdata : std_logic_vector(15 downto 0);
    signal b_wdata : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal b_we : std_logic := '0';

    signal boot_a_addr, boot_b_addr :
        natural range 0 to 16383 := 0;
    signal boot_a_rdata, boot_b_rdata :
        std_logic_vector(15 downto 0);
    signal boot_b_wdata : std_logic_vector(15 downto 0) :=
        (others => '0');
    signal boot_b_we : std_logic := '0';
begin
    clk <= not clk after 5 ns;

    dut : entity work.f00_dp_ram16
        generic map (DEPTH => 1500, INIT_VALUE => x"0720")
        port map (CLK => clk,
                  A_ADDR => a_addr, A_RDATA => a_rdata,
                  B_ADDR => b_addr, B_WDATA => b_wdata,
                  B_WE => b_we, B_RDATA => b_rdata);

    boot : entity work.f00_dp_ram16
        generic map (DEPTH => 16384, INIT_BOOT => true)
        port map (CLK => clk,
                  A_ADDR => boot_a_addr,
                  A_RDATA => boot_a_rdata,
                  B_ADDR => boot_b_addr,
                  B_WDATA => boot_b_wdata,
                  B_WE => boot_b_we, B_RDATA => boot_b_rdata);

    process
        procedure check(cond : boolean; msg : string) is
        begin
            if not cond then
                errors <= errors + 1;
                report "FAIL: " & msg severity error;
            end if;
        end procedure;

        -- present addresses/inputs, advance one clock, settle
        procedure cycle is
        begin
            wait until rising_edge(clk);
            wait for 1 ns;
        end procedure;
    begin
        -- INIT_VALUE fill on both ports, 1-cycle latency:
        -- data must not change before the clock edge
        a_addr <= 499;
        b_addr <= 0;
        wait for 1 ns;
        check(a_rdata = x"0000", "no async read before edge");
        cycle;
        check(a_rdata = x"0720", "init fill port A");
        check(b_rdata = x"0720", "init fill port B");

        -- write across the chunk boundary, read back on A
        b_addr <= 1023; b_wdata <= x"1111"; b_we <= '1';
        cycle;
        b_addr <= 1024; b_wdata <= x"2222";
        cycle;
        b_addr <= 1499; b_wdata <= x"3333";
        cycle;
        b_we <= '0';
        a_addr <= 1023; cycle;
        check(a_rdata = x"1111", "chunk 0 last word");
        a_addr <= 1024; cycle;
        check(a_rdata = x"2222", "chunk 1 first word");
        a_addr <= 1499; cycle;
        check(a_rdata = x"3333", "last word");
        a_addr <= 1025; cycle;
        check(a_rdata = x"0720", "neighbour still init");

        -- read-old: A and B both read the address B writes
        a_addr <= 1024;
        b_addr <= 1024; b_wdata <= x"4444"; b_we <= '1';
        cycle;
        check(a_rdata = x"2222", "read-old port A");
        check(b_rdata = x"2222", "read-old port B");
        b_we <= '0';
        cycle;
        check(a_rdata = x"4444", "new word after write");
        check(b_rdata = x"4444", "new word port B");

        -- boot image: stub, boot code, zeros
        boot_a_addr <= 0; cycle;
        check(boot_a_rdata = x"43A0", "boot stub word 0");
        boot_a_addr <= 1; cycle;
        check(boot_a_rdata = x"2000", "boot stub word 1");
        boot_a_addr <= 2; cycle;
        check(boot_a_rdata = x"17A0", "boot stub word 2");
        boot_a_addr <= 3; cycle;
        check(boot_a_rdata = x"0000", "zero after stub");
        boot_a_addr <= 16#2000#; cycle;
        check(boot_a_rdata = x"4000", "boot code first word");
        boot_b_addr <= 16#3FFF#; cycle;
        check(boot_b_rdata = x"0000", "zero at top of RAM");

        -- write over the image and read back
        boot_b_addr <= 16#2000#;
        boot_b_wdata <= x"BEEF"; boot_b_we <= '1';
        cycle;
        boot_b_we <= '0';
        boot_a_addr <= 16#2000#; cycle;
        check(boot_a_rdata = x"BEEF", "write over boot image");

        cycle;
        if errors = 0 then
            report "f00_dp_ram_tb: ALL TESTS PASSED"
                severity note;
        else
            report "f00_dp_ram_tb: " &
                   integer'image(errors) & " FAILURES"
                severity failure;
        end if;
        finish;
    end process;
end architecture sim;
