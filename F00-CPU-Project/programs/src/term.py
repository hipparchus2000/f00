# TERM - UART terminal with XMODEM file transfer for f00 DOS.
# Keys go to UART, UART bytes to screen.  Ctrl-] exits.
# Ctrl-S send file (XMODEM), Ctrl-R receive file (XMODEM).

data = bytearray(4096)
namebuf = bytearray(64)
linebuf = bytearray(64)


def uart_getc_timeout(tries):
    while tries > 0:
        c = uart_getc_nb()
        if c != 0:
            return c
        delay(20)
        tries = tries - 1
    return 0 - 1


def xmodem_send():
    puts("\nSend file: ")
    if readline(namebuf, 60) == 0:
        return
    n = file_read(namebuf, data, 4096)
    if n == 0 - 1:
        puts("No such file.\n")
        return
    puts("Waiting for receiver NAK...\n")
    c = uart_getc_timeout(500)
    if c != 21 and c != 67:              # NAK or 'C'
        puts("No receiver ready.\n")
        return
    blk = 1
    at = 0
    while at < n:
        chunk = n - at
        if chunk > 128:
            chunk = 128
        retries = 0
        while retries < 10:
            uart_putc(1)                 # SOH
            uart_putc(blk & 255)
            uart_putc(255 - (blk & 255))
            sum = 0
            i = 0
            while i < 128:
                if i < chunk:
                    b = data[at + i]
                else:
                    b = 26               # pad ^Z
                uart_putc(b)
                sum = sum + b
                i = i + 1
            uart_putc(sum & 255)
            c = uart_getc_timeout(200)
            if c == 6:                   # ACK
                break
            retries = retries + 1
        if retries >= 10:
            puts("Send failed.\n")
            return
        at = at + chunk
        blk = blk + 1
        putc(46)
    uart_putc(4)                         # EOT
    uart_getc_timeout(200)
    puts("\nSent ")
    putn(n)
    puts(" bytes.\n")


def xmodem_receive():
    puts("\nReceive to file: ")
    if readline(namebuf, 60) == 0:
        return
    puts("Ready, sending NAK...\n")
    uart_putc(21)
    n = 0
    blk = 1
    while True:
        c = uart_getc_timeout(500)
        if c == 4:                       # EOT
            uart_putc(6)
            break
        if c != 1:                       # expect SOH
            puts("Receive failed.\n")
            return
        b1 = uart_getc_timeout(200)
        b2 = uart_getc_timeout(200)
        sum = 0
        i = 0
        while i < 128:
            b = uart_getc_timeout(200)
            if b < 0:
                b = 0
            if n < 4096:
                data[n] = b
                n = n + 1
            sum = sum + b
            i = i + 1
        cks = uart_getc_timeout(200)
        if (sum & 255) == cks and b1 == (blk & 255):
            uart_putc(6)                 # ACK
            blk = blk + 1
            putc(46)
        else:
            n = n - 128
            uart_putc(21)                # NAK, retry block
    # Trim ^Z padding.
    while n > 0 and data[n - 1] == 26:
        n = n - 1
    if file_write(namebuf, data, n) == 0:
        puts("\nReceived ")
        putn(n)
        puts(" bytes.\n")
    else:
        puts("\nSave FAILED.\n")


def main():
    puts("TERM - UART terminal. Ctrl-] exit, Ctrl-S send, Ctrl-R receive.\n")
    while True:
        k = getkey_nb()
        if k == 29:                      # Ctrl-]
            puts("\nTERM exit.\n")
            return
        elif k == 19:                    # Ctrl-S
            xmodem_send()
        elif k == 18:                    # Ctrl-R
            xmodem_receive()
        elif k != 0 and k < 256:
            uart_putc(k)
            putc(k)
        c = uart_getc_nb()
        if c != 0:
            putc(c)
