# MUSIC - AY-3-8910-style sound demo for f00 DOS.
# Three square-wave channels (melody, harmony, bass), then a
# noise/envelope demo.  Sound registers at 0x7FE0-0x7FEF;
# in the web IDE it plays through WebAudio, on the Tang Nano
# through the HDMI to the TV speakers.  Any key stops.

AY = 0x7FE0
period = [0] * 20



def init_periods():
    period[0] = 807    # C3
    period[1] = 719    # D3
    period[2] = 640    # E3
    period[3] = 604    # F3
    period[4] = 538    # G3
    period[5] = 479    # A3
    period[6] = 427    # B3
    period[7] = 403    # C4
    period[8] = 359    # D4
    period[9] = 320    # E4
    period[10] = 302   # F4
    period[11] = 269   # G4
    period[12] = 240   # A4
    period[13] = 214   # B4
    period[14] = 202   # C5
    period[15] = 180   # D5
    period[16] = 160   # E5
    period[17] = 151   # F5
    period[18] = 135   # G5
    period[19] = 0     # rest


# Ode to Joy, note indices as letters a=0 .. t=19
mel1 = "jjkl l k j i h h i j j i i"
mel2 = "jjkl l k j i h h i j i h h"
har1 = "hhij j i h g f f g h h g g"
har2 = "hhij j i h g f f g h g f f"
# durations in half-beats, digits
dur = "222222222222314"


def ay(reg, value):
    poke(AY + reg, value)


def silence():
    ay(7, 0x3F)
    ay(8, 0)
    ay(9, 0)
    ay(10, 0)


def note(ch, idx):
    p = period[idx]
    ay(ch * 2, p & 255)
    ay(ch * 2 + 1, p >> 8)


def play_phrase(mel, har, bass1, bass2, env):
    i = 0
    n = 0
    while i < 26:
        m = mel[i] - 97
        if m >= 0 and m < 20:
            note(0, m)
            note(1, har[i] - 97)
            if n < 8:
                note(2, bass1)
            else:
                note(2, bass2)
            if env:
                ay(11, 900 & 255)
                ay(12, 900 >> 8)
                ay(13, 0)
            d = dur[n] - 48
            delay(d * 55)
            n = n + 1
        i = i + 1
        if getkey_nb():
            return 1
    return 0


def main():
    init_periods()
    cls()
    puts("MUSIC - AY-3-8910-style 3-channel sound\n")
    puts("Melody + harmony + bass, Ode to Joy.\n")
    puts("Any key stops.\n\n")
    silence()
    ay(7, 0x38)          # tones A+B+C on, noise off
    ay(8, 13)
    ay(9, 9)
    ay(10, 11)
    puts("Verse 1: plain square waves\n")
    if play_phrase(mel1, har1, 0, 4, 0):
        silence()
        return
    if play_phrase(mel2, har2, 0, 0, 0):
        silence()
        return
    puts("Verse 2: melody through the envelope generator\n")
    ay(8, 0x10)          # channel A amplitude from envelope
    if play_phrase(mel1, har1, 0, 4, 1):
        silence()
        return
    if play_phrase(mel2, har2, 0, 0, 1):
        silence()
        return
    puts("Noise drum + envelope sweep\n")
    ay(8, 0)
    ay(9, 0)
    i = 0
    while i < 8:
        ay(6, 6 + i * 3)         # noise period sweep
        ay(7, 0x1B)              # noise on C only
        ay(10, 0x10)
        ay(11, 300 & 255)
        ay(12, 300 >> 8)
        ay(13, 0)
        delay(110)
        i = i + 1
        if getkey_nb():
            silence()
            return
    silence()
    puts("Done.  Try SNAKE and BLOCKS for sound effects.\n")
