# TREK - Star Trek game for f00 DOS.
# Destroy all Klingons before stardate runs out.
# NAV dx dy, PHA energy, TOR, SHI energy, SCA, DOC, HELP, QUIT

linebuf = bytearray(96)
verb = bytearray(16)
kling = [0] * 64
base = [0] * 64
stars = [0] * 64
ex = 3
ey = 3
energy = 3000
shields = 500
torps = 10
stardate = 3000
deadline = 3030
total_kling = 0


def setup():
    global total_kling
    i = 0
    while i < 64:
        kling[i] = 0
        base[i] = 0
        stars[i] = rand(4)
        i = i + 1
    n = 0
    while n < 12:
        at = rand(64)
        if at != ey * 8 + ex and kling[at] < 3:
            kling[at] = kling[at] + 1
            total_kling = total_kling + 1
            n = n + 1
    n = 0
    while n < 3:
        at = rand(64)
        if base[at] == 0 and kling[at] == 0:
            base[at] = 1
            n = n + 1


def scan():
    puts("Stardate ")
    putn(stardate)
    puts("  Energy ")
    putn(energy)
    puts("  Shields ")
    putn(shields)
    puts("  Torpedoes ")
    putn(torps)
    puts("  Klingons ")
    putn(total_kling)
    putc(10)
    y = 0
    while y < 8:
        x = 0
        while x < 8:
            at = y * 8 + x
            if x == ex and y == ey:
                puts(" E ")
            elif kling[at] > 0:
                puts(" K")
                putn(kling[at])
            elif base[at]:
                puts(" B ")
            elif stars[at] > 2:
                puts(" * ")
            else:
                puts(" . ")
            x = x + 1
        putc(10)
        y = y + 1
    at = ey * 8 + ex
    if kling[at] > 0:
        puts("Red alert! ")
        putn(kling[at])
        puts(" Klingon(s) in this sector.\n")
    if base[at]:
        puts("Starbase in this sector. DOC to dock.\n")


def klingon_fire():
    global shields, energy
    at = ey * 8 + ex
    if kling[at] == 0:
        return
    dmg = 0
    i = 0
    while i < kling[at]:
        dmg = dmg + 40 + rand(80)
        i = i + 1
    if shields >= dmg:
        shields = shields - dmg
        puts("Klingon fire absorbed by shields (")
        putn(dmg)
        puts(").\n")
    else:
        energy = energy - (dmg - shields)
        shields = 0
        puts("Shields down! Hull damage ")
        putn(dmg)
        puts(".\n")


def parse_two_nums():
    # Numbers after verb in linebuf; returns via globals n1 n2.
    global n1, n2
    i = 0
    while linebuf[i] != 0 and linebuf[i] != 32:
        i = i + 1
    vals = 0
    n1 = 0
    n2 = 0
    while linebuf[i] != 0 and vals < 2:
        while linebuf[i] == 32:
            i = i + 1
        sign = 1
        if linebuf[i] == 45:
            sign = 0 - 1
            i = i + 1
        v = 0
        while linebuf[i] >= 48 and linebuf[i] <= 57:
            v = v * 10 + linebuf[i] - 48
            i = i + 1
        if vals == 0:
            n1 = v * sign
        else:
            n2 = v * sign
        vals = vals + 1


n1 = 0
n2 = 0


def word_eq(buf, word):
    i = 0
    while word[i] != 0:
        if buf[i] != word[i]:
            return 0
        i = i + 1
    return buf[i] == 0


def main():
    global ex, ey, energy, shields, torps, stardate, total_kling
    setup()
    puts("TREK\nDestroy ")
    putn(total_kling)
    puts(" Klingons by stardate ")
    putn(deadline)
    puts(".\nType HELP for commands.\n")
    scan()
    while True:
        if total_kling <= 0:
            puts("The galaxy is safe. You win, Captain!\n")
            return
        if energy <= 0:
            puts("The Enterprise has been destroyed.\n")
            return
        if stardate > deadline:
            puts("Time has run out. The Klingons win.\n")
            return
        puts("Command: ")
        readline(linebuf, 90)
        i = 0
        while linebuf[i] != 0:
            if linebuf[i] >= 97 and linebuf[i] <= 122:
                linebuf[i] = linebuf[i] - 32
            i = i + 1
        i = 0
        while linebuf[i] == 32:
            i = i + 1
        j = 0
        while linebuf[i] != 0 and linebuf[i] != 32 and j < 15:
            verb[j] = linebuf[i]
            i = i + 1
            j = j + 1
        verb[j] = 0
        acted = 1
        if word_eq(verb, "QUIT") or word_eq(verb, "Q"):
            return
        elif word_eq(verb, "HELP"):
            puts("NAV dx dy  PHA energy  TOR  SHI energy\n")
            puts("SCA scan  DOC dock at starbase  QUIT\n")
            acted = 0
        elif word_eq(verb, "SCA") or word_eq(verb, "SCAN"):
            scan()
            acted = 0
        elif word_eq(verb, "NAV"):
            parse_two_nums()
            nx = ex + n1
            ny = ey + n2
            if nx < 0 or nx > 7 or ny < 0 or ny > 7:
                puts("Navigation out of galaxy.\n")
                acted = 0
            else:
                cost = (abs_val(n1) + abs_val(n2)) * 20
                energy = energy - cost
                ex = nx
                ey = ny
                puts("Warp complete.\n")
                scan()
        elif word_eq(verb, "PHA"):
            parse_two_nums()
            at = ey * 8 + ex
            if kling[at] == 0:
                puts("No Klingons here.\n")
                acted = 0
            elif n1 > energy:
                puts("Not enough energy.\n")
                acted = 0
            else:
                energy = energy - n1
                per = n1 // kling[at]
                if per >= 120:
                    puts("Klingon destroyed!\n")
                    kling[at] = kling[at] - 1
                    total_kling = total_kling - 1
                else:
                    puts("Hits too weak (need ~120 per Klingon).\n")
        elif word_eq(verb, "TOR"):
            at = ey * 8 + ex
            if torps <= 0:
                puts("No torpedoes left.\n")
                acted = 0
            elif kling[at] == 0:
                puts("No Klingons here.\n")
                acted = 0
            else:
                torps = torps - 1
                if rand(100) < 75:
                    puts("Torpedo hit! Klingon destroyed.\n")
                    kling[at] = kling[at] - 1
                    total_kling = total_kling - 1
                else:
                    puts("Torpedo missed.\n")
        elif word_eq(verb, "SHI"):
            parse_two_nums()
            if n1 > energy:
                n1 = energy
            energy = energy - n1
            shields = shields + n1
            puts("Shields now ")
            putn(shields)
            putc(10)
            acted = 0
        elif word_eq(verb, "DOC"):
            at = ey * 8 + ex
            if base[at]:
                energy = 3000
                shields = 500
                torps = 10
                puts("Docked. Energy, shields and torpedoes restored.\n")
            else:
                puts("No starbase in this sector.\n")
            acted = 0
        elif verb[0] == 0:
            acted = 0
        else:
            puts("Unknown command. HELP lists commands.\n")
            acted = 0
        if acted:
            stardate = stardate + 1
            klingon_fire()


def abs_val(v):
    if v < 0:
        return 0 - v
    return v
