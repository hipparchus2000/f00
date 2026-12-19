# ELIZA - DOCTOR-style conversation program for f00 DOS.
# Original keyword / decomposition / reassembly rules in the
# classic ELIZA manner: the highest-priority keyword phrase in
# the sentence is matched, the text after it (the "*" capture)
# has its pronouns reflected (I/you, my/your, me/you, am/are),
# and is reassembled into a reply.  A one-slot memory recalls
# an earlier "my ..." / "I feel ..." capture in a later lull.
# Type QUIT to leave.  It is a toy, not a therapist.

linebuf = bytearray(160)
norm = bytearray(176)
capture = bytearray(144)
reflected = bytearray(176)
memorybuf = bytearray(144)
wordbuf = bytearray(32)
turn = 0
fallbacks = 0
has_memory = 0
rlen = 0


def normalise():
    # norm = " WORD WORD " - upper case, punctuation becomes a
    # space, apostrophes vanish (don't -> DONT), spaces collapse.
    # The padding lets phrase search insist on word boundaries.
    n = 0
    norm[n] = 32
    n = n + 1
    i = 0
    while linebuf[i] != 0 and n < 170:
        ch = linebuf[i]
        if ch >= 97 and ch <= 122:
            ch = ch - 32
        if ch == 39:
            i = i + 1
            continue
        if (ch >= 65 and ch <= 90) or (ch >= 48 and ch <= 57):
            norm[n] = ch
            n = n + 1
        elif norm[n - 1] != 32:
            norm[n] = 32
            n = n + 1
        i = i + 1
    if norm[n - 1] != 32:
        norm[n] = 32
        n = n + 1
    norm[n] = 0


def find_phrase(phrase):
    # Index of phrase in norm, or -1.
    plen = strlenb(phrase)
    i = 0
    while norm[i] != 0:
        j = 0
        while j < plen and norm[i + j] == phrase[j]:
            j = j + 1
        if j == plen:
            return i
        i = i + 1
    return 0 - 1


def has(phrase):
    return find_phrase(phrase) >= 0


def extract_after(phrase):
    # Capture the text after phrase into capture; 1 if found.
    at = find_phrase(phrase)
    if at < 0:
        return 0
    at = at + strlenb(phrase)
    n = 0
    while norm[at] != 0 and n < 140:
        capture[n] = norm[at]
        n = n + 1
        at = at + 1
    while n > 0 and capture[n - 1] == 32:
        n = n - 1
    capture[n] = 0
    return 1


def captured(phrase):
    return extract_after(phrase) and capture[0] != 0


def is_exact(phrase):
    i = 0
    while phrase[i] != 0:
        if norm[i] != phrase[i]:
            return 0
        i = i + 1
    return norm[i] == 0


def word_eq(word):
    i = 0
    while word[i] != 0:
        if wordbuf[i] != word[i]:
            return 0
        i = i + 1
    return wordbuf[i] == 0


def append_text(text):
    global rlen
    if rlen > 0 and reflected[rlen - 1] != 32 and rlen < 170:
        reflected[rlen] = 32
        rlen = rlen + 1
    i = 0
    while text[i] != 0 and rlen < 170:
        reflected[rlen] = text[i]
        rlen = rlen + 1
        i = i + 1
    reflected[rlen] = 0


def append_original():
    # wordbuf, lower-cased.
    global rlen
    if rlen > 0 and reflected[rlen - 1] != 32 and rlen < 170:
        reflected[rlen] = 32
        rlen = rlen + 1
    i = 0
    while wordbuf[i] != 0 and rlen < 170:
        ch = wordbuf[i]
        if ch >= 65 and ch <= 90:
            ch = ch + 32
        reflected[rlen] = ch
        rlen = rlen + 1
        i = i + 1
    reflected[rlen] = 0


def reflect():
    # capture -> reflected, swapping first/second person.
    global rlen
    rlen = 0
    reflected[0] = 0
    prev_i = 0
    prev_you = 0
    i = 0
    while capture[i] != 0:
        while capture[i] == 32:
            i = i + 1
        if capture[i] == 0:
            break
        j = 0
        while capture[i] != 0 and capture[i] != 32 and j < 30:
            wordbuf[j] = capture[i]
            j = j + 1
            i = i + 1
        while capture[i] != 0 and capture[i] != 32:
            i = i + 1
        wordbuf[j] = 0
        if word_eq("I"):
            append_text("you")
        elif word_eq("ME"):
            append_text("you")
        elif word_eq("MY"):
            append_text("your")
        elif word_eq("MINE"):
            append_text("yours")
        elif word_eq("MYSELF"):
            append_text("yourself")
        elif word_eq("AM"):
            append_text("are")
        elif word_eq("IM"):
            append_text("you are")
        elif word_eq("IVE"):
            append_text("you have")
        elif word_eq("YOU"):
            append_text("I")
        elif word_eq("YOUR"):
            append_text("my")
        elif word_eq("YOURS"):
            append_text("mine")
        elif word_eq("YOURSELF"):
            append_text("myself")
        elif word_eq("ARE"):
            append_text("am")
        elif word_eq("YOURE"):
            append_text("I am")
        elif word_eq("YOUVE"):
            append_text("I have")
        elif word_eq("WAS"):
            # I was -> you were; it was stays was.
            if prev_i:
                append_text("were")
            else:
                append_text("was")
        elif word_eq("WERE"):
            # You were -> I was; I were (subjunctive) stays were.
            if prev_you:
                append_text("was")
            else:
                append_text("were")
        else:
            append_original()
        prev_i = word_eq("I")
        prev_you = word_eq("YOU")


def remember():
    # Keep the reflected capture for a later fallback reply.
    global has_memory
    if reflected[0] == 0:
        return
    i = 0
    while reflected[i] != 0 and i < 140:
        memorybuf[i] = reflected[i]
        i = i + 1
    memorybuf[i] = 0
    has_memory = 1


def say(prefix, suffix):
    # Reply built around the reflected capture.
    reflect()
    puts(prefix)
    puts(reflected)
    puts(suffix)


def pick():
    # Alternate reassembly templates as the conversation goes.
    return turn % 2


def fallback():
    global fallbacks, has_memory
    fallbacks = fallbacks + 1
    if has_memory and fallbacks % 3 == 0:
        puts("Earlier you mentioned ")
        puts(memorybuf)
        puts(". Tell me more about that.\n")
        has_memory = 0
    elif fallbacks % 6 == 1:
        puts("Please go on.\n")
    elif fallbacks % 6 == 2:
        puts("I see. And what does that suggest to you?\n")
    elif fallbacks % 6 == 3:
        puts("Can you say a little more about that?\n")
    elif fallbacks % 6 == 4:
        puts("How does that make you feel?\n")
    elif fallbacks % 6 == 5:
        puts("What comes to mind when you say that?\n")
    else:
        puts("Tell me more.\n")


def respond():
    # Returns 1 when the user wants to leave.  Rules are tried
    # in priority order, specific keywords before general ones.
    if (is_exact(" QUIT ") or is_exact(" BYE ")
            or is_exact(" GOODBYE ") or is_exact(" EXIT ")):
        puts("Goodbye. It was nice talking with you.\n")
        return 1
    if is_exact(" "):
        puts("Please say something. What is on your mind?\n")
    elif has(" SORRY "):
        puts("There is no need to apologise here.\n")
    elif has(" COMPUTER ") or has(" COMPUTERS ") or has(" MACHINE "):
        puts("Are you talking about me, or about machines in general?\n")
    elif (has(" MOTHER ") or has(" FATHER ") or has(" SISTER ")
            or has(" BROTHER ") or has(" FAMILY ")
            or has(" HUSBAND ") or has(" WIFE ")):
        if pick():
            puts("Tell me more about your family.\n")
        else:
            puts("Who else in your family comes to mind?\n")
    elif (has(" DREAM ") or has(" DREAMS ") or has(" DREAMT ")
            or has(" DREAMED ") or has(" NIGHTMARE ")):
        puts("What do you think that dream might mean?\n")
    elif captured(" I REMEMBER "):
        say("Do you often think of ", "?\n")
        remember()
    elif captured(" DO YOU REMEMBER "):
        say("What makes you think I would remember ", "?\n")
    elif captured(" I FEEL "):
        if pick():
            say("How long have you felt ", "?\n")
        else:
            say("Do you often feel ", "?\n")
        remember()
    elif (has(" SAD ") or has(" DEPRESSED ") or has(" UNHAPPY ")
            or has(" LONELY ") or has(" ANXIOUS ")
            or has(" AFRAID ")):
        puts("I am sorry to hear that. What has been weighing on you?\n")
    elif captured(" I WANT "):
        if pick():
            say("What would it mean to you if you got ", "?\n")
        else:
            say("Why do you want ", "?\n")
    elif captured(" I NEED "):
        say("Why do you need ", "?\n")
    elif captured(" I WISH "):
        say("What would change if ", "?\n")
    elif (captured(" I CANT ") or captured(" I CANNOT ")
            or captured(" I CAN NOT ")):
        say("What stops you from being able to ", "?\n")
    elif captured(" WHY CANT I "):
        say("Do you think you should be able to ", "?\n")
    elif captured(" WHY DONT YOU "):
        say("Would it help if I ", "?\n")
    elif captured(" WHY DO I "):
        say("Why do you think you ", "?\n")
    elif captured(" ARE YOU "):
        say("Would it matter to you if I were ", "?\n")
    elif captured(" YOU ARE ") or captured(" YOURE "):
        if pick():
            say("What makes you think I am ", "?\n")
        else:
            say("Does it please you to believe I am ", "?\n")
    elif captured(" BECAUSE "):
        puts("Is that the real reason, do you think?\n")
    elif has(" ALWAYS "):
        puts("Can you think of a time when that was not so?\n")
    elif has(" NEVER "):
        puts("Never at all? That sounds very final.\n")
    elif (has(" EVERYONE ") or has(" EVERYBODY ")
            or has(" NOBODY ") or has(" NOONE ")):
        puts("Who in particular are you thinking of?\n")
    elif captured(" I AM ") or captured(" IM "):
        if pick():
            say("How long have you been ", "?\n")
        else:
            say("Do you enjoy being ", "?\n")
    elif captured(" MY "):
        if pick():
            say("Your ", " - why do you mention that now?\n")
        else:
            say("Tell me more about your ", ".\n")
        remember()
    elif has(" THANK YOU ") or has(" THANKS "):
        puts("You are welcome. Please go on.\n")
    elif captured(" YOU "):
        say("We were talking about you, not me. You say I ", "?\n")
    elif captured(" I "):
        if pick():
            say("You say you ", ". Can you say more?\n")
        else:
            say("Why do you say you ", "?\n")
    elif has(" HELLO ") or has(" HI ") or has(" HEY "):
        puts("Hello. How are you feeling today?\n")
    elif is_exact(" YES ") or is_exact(" YEAH "):
        puts("You seem quite sure about that.\n")
    elif is_exact(" NO "):
        puts("Why not?\n")
    elif has(" MAYBE "):
        puts("You do not sound very certain.\n")
    else:
        fallback()
    return 0


def main():
    global turn
    puts("ELIZA\n")
    puts("Hello. I am ELIZA, a DOCTOR-style conversation program.\n")
    puts("I am not a therapist. Type QUIT to leave.\n")
    puts("How are you feeling today?\n")
    while True:
        puts("> ")
        readline(linebuf, 150)
        normalise()
        turn = turn + 1
        if respond():
            return
