-- Testbench: f00_spi_master against a mode-0 SPI slave model, and
-- f00_uart in TX->RX loopback (plus overrun and framing checks).
-- Run: ghdl -a --std=08 f00_spi_master.vhd f00_uart.vhd \
--        f00_spi_uart_tb.vhd && ghdl -e --std=08 f00_spi_uart_tb \
--        && ghdl -r --std=08 f00_spi_uart_tb
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity f00_spi_uart_tb is
end entity;

architecture sim of f00_spi_uart_tb is
    signal clk     : std_logic := '0';
    signal reset_n : std_logic := '0';

    -- SPI DUT + slave model
    signal spi_div_in : std_logic_vector(15 downto 0) := (others => '0');
    signal spi_start  : std_logic := '0';
    signal spi_tx     : std_logic_vector(7 downto 0) := (others => '0');
    signal spi_rx     : std_logic_vector(7 downto 0);
    signal spi_busy   : std_logic;
    signal spi_done   : std_logic;
    signal sclk, mosi, miso : std_logic;
    signal cs_n       : std_logic := '1';
    signal slave_tx   : std_logic_vector(7 downto 0) := x"FF";
    signal slave_rx   : std_logic_vector(7 downto 0) := (others => '0');
    signal slave_rx_n : natural := 0;

    -- UART DUT, loopback with bit-bang override for framing test
    signal u_tx_data  : std_logic_vector(7 downto 0) := (others => '0');
    signal u_tx_valid : std_logic := '0';
    signal u_tx_ready : std_logic;
    signal u_txd      : std_logic;
    signal bitbang    : std_logic := '1';
    signal loopback   : std_logic := '1';
    signal u_rxd      : std_logic;
    signal u_rx_data  : std_logic_vector(7 downto 0);
    signal u_rx_valid : std_logic;
    signal u_rx_ack   : std_logic := '0';
    signal u_overrun  : std_logic;
    signal u_framing  : std_logic;
    constant BAUD_DIV : natural := 10;  -- 100 ns/bit at 10 ns clock
begin
    clk <= not clk after 5 ns;
    u_rxd <= u_txd when loopback = '1' else bitbang;

    spi_dut : entity work.f00_spi_master
        generic map (CLK_DIV => 2)
        port map (CLK => clk, RESET_N => reset_n,
                  CLK_DIV_IN => spi_div_in,
                  START => spi_start, TX_DATA => spi_tx,
                  RX_DATA => spi_rx, BUSY => spi_busy,
                  DONE => spi_done,
                  SCLK => sclk, MOSI => mosi, MISO => miso);

    uart_dut : entity work.f00_uart
        generic map (BAUD_DIV => BAUD_DIV)
        port map (CLK => clk, RESET_N => reset_n,
                  TX_DATA => u_tx_data, TX_VALID => u_tx_valid,
                  TX_READY => u_tx_ready, TXD => u_txd,
                  RXD => u_rxd, RX_DATA => u_rx_data,
                  RX_VALID => u_rx_valid, RX_ACK => u_rx_ack,
                  RX_OVERRUN => u_overrun, RX_FRAMING => u_framing);

    -- Mode-0 SPI slave: MISO changes on falling SCLK, MOSI sampled
    -- on rising SCLK, first MISO bit presented when CS falls.
    slave : process(cs_n, sclk)
        variable tx_shift : std_logic_vector(7 downto 0) := x"FF";
        variable rx_shift : std_logic_vector(7 downto 0) := x"00";
        variable bits     : natural := 0;
    begin
        if cs_n'event and cs_n = '0' then
            tx_shift := slave_tx;
            rx_shift := x"00";
            bits := 0;
            miso <= slave_tx(7);
        elsif cs_n = '0' and rising_edge(sclk) then
            rx_shift := rx_shift(6 downto 0) & mosi;
            bits := bits + 1;
            if bits = 8 then
                slave_rx   <= rx_shift;
                slave_rx_n <= slave_rx_n + 1;
            end if;
        elsif cs_n = '0' and falling_edge(sclk) then
            if bits < 8 then
                tx_shift := tx_shift(6 downto 0) & '1';
                miso <= tx_shift(7);
            end if;
        end if;
    end process;

    stim : process
        variable fails : natural := 0;

        procedure check(cond : boolean; msg : string) is
        begin
            if not cond then
                report "FAIL: " & msg severity error;
                fails := fails + 1;
            end if;
        end procedure;

        procedure spi_byte(tx : std_logic_vector(7 downto 0);
                           slave_sends : std_logic_vector(7 downto 0);
                           msg : string) is
            variable n0 : natural;
        begin
            slave_tx <= slave_sends;
            n0 := slave_rx_n;
            wait until rising_edge(clk);
            cs_n <= '0';
            spi_tx <= tx;
            spi_start <= '1';
            wait until rising_edge(clk);
            spi_start <= '0';
            wait until spi_done = '1' for 10 us;
            check(spi_done = '1', msg & ": SPI done timeout");
            wait until rising_edge(clk);
            cs_n <= '1';
            check(spi_rx = slave_sends,
                  msg & ": master RX mismatch");
            check(slave_rx_n = n0 + 1 and slave_rx = tx,
                  msg & ": slave RX mismatch");
            check(spi_busy = '0', msg & ": busy stuck");
            check(sclk = '0', msg & ": SCLK not idle low");
        end procedure;

        procedure uart_send(b : std_logic_vector(7 downto 0)) is
        begin
            wait until rising_edge(clk) and u_tx_ready = '1';
            u_tx_data  <= b;
            u_tx_valid <= '1';
            wait until rising_edge(clk);
            u_tx_valid <= '0';
        end procedure;

        procedure uart_expect(b : std_logic_vector(7 downto 0);
                              msg : string) is
        begin
            wait until u_rx_valid = '1' for 20 us;
            check(u_rx_valid = '1', msg & ": RX timeout");
            check(u_rx_data = b, msg & ": RX data mismatch");
            wait until rising_edge(clk);
            u_rx_ack <= '1';
            wait until rising_edge(clk);
            u_rx_ack <= '0';
            wait until rising_edge(clk);
            check(u_rx_valid = '0', msg & ": RX_VALID not cleared");
        end procedure;

        type byte_list is array (natural range <>)
            of std_logic_vector(7 downto 0);
        constant uart_bytes : byte_list :=
            (x"00", x"55", x"A5", x"FF", x"41", x"0A");
    begin
        reset_n <= '0';
        wait for 55 ns;
        reset_n <= '1';
        wait until rising_edge(clk);

        -- SPI: full-duplex byte exchanges, default divider
        spi_byte(x"9F", x"EF", "spi jedec-like");
        spi_byte(x"00", x"FF", "spi zeros/ones");
        spi_byte(x"A5", x"3C", "spi pattern");
        spi_byte(x"FF", x"00", "spi ones/zeros");
        -- SPI: runtime divider override (slower), data still exact
        spi_div_in <= std_logic_vector(to_unsigned(7, 16));
        spi_byte(x"40", x"01", "spi slow divider");
        spi_div_in <= (others => '0');
        spi_byte(x"77", x"01", "spi back to fast");

        -- UART loopback bytes
        for i in uart_bytes'range loop
            uart_send(uart_bytes(i));
            uart_expect(uart_bytes(i),
                        "uart loopback byte " & integer'image(i));
        end loop;
        check(u_overrun = '0', "uart: spurious overrun");
        check(u_framing = '0', "uart: spurious framing");

        -- Overrun: two bytes, no ack between; first is kept
        uart_send(x"41");  -- 'A'
        uart_send(x"42");  -- 'B' (waits for TX ready inside)
        wait until u_overrun = '1' for 20 us;
        check(u_overrun = '1', "uart: overrun not flagged");
        check(u_rx_valid = '1' and u_rx_data = x"41",
              "uart: overrun kept wrong byte");
        wait until rising_edge(clk);
        u_rx_ack <= '1';
        wait until rising_edge(clk);
        u_rx_ack <= '0';
        wait until rising_edge(clk);
        check(u_rx_valid = '0' and u_overrun = '0',
              "uart: ack did not clear valid/overrun");

        -- Framing error: bit-bang a frame with stop bit low
        loopback <= '0';
        bitbang  <= '1';
        wait for 200 ns;
        bitbang <= '0';                       -- start
        wait for BAUD_DIV * 10 ns;
        for i in 0 to 7 loop                  -- data 0x55 LSB first
            if i mod 2 = 0 then
                bitbang <= '1';
            else
                bitbang <= '0';
            end if;
            wait for BAUD_DIV * 10 ns;
        end loop;
        bitbang <= '0';                       -- bad stop
        wait for BAUD_DIV * 10 ns;
        bitbang <= '1';
        wait for 300 ns;
        check(u_framing = '1', "uart: framing error not flagged");
        check(u_rx_valid = '0', "uart: framing byte not discarded");
        wait until rising_edge(clk);
        u_rx_ack <= '1';
        wait until rising_edge(clk);
        u_rx_ack <= '0';
        wait until rising_edge(clk);
        check(u_framing = '0', "uart: ack did not clear framing");

        -- Receiver still works after framing error (loopback again)
        loopback <= '1';
        uart_send(x"5A");
        uart_expect(x"5A", "uart after framing");

        if fails = 0 then
            report "f00_spi_uart_tb: ALL TESTS PASSED" severity note;
        else
            report "f00_spi_uart_tb: " & integer'image(fails) &
                   " FAILURES" severity failure;
        end if;
        std.env.stop;
        wait;
    end process;
end architecture;
