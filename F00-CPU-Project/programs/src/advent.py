# ADVENT - Colossal Cave style adventure for f00 DOS.
# N S E W U D, TAKE DROP LOOK INVENTORY EXAMINE UNLOCK EAT
# SCORE HELP QUIT.  Find the gold and bring it back outside.

linebuf = bytearray(96)
verb = bytearray(16)
noun = bytearray(16)
room = 0
score = 0
moves = 0
has_lamp = 0
lamp_on = 0
has_key = 0
has_gold = 0
has_food = 0
vault_open = 0
obj_room = [0] * 8
exits = [0] * 84


def set_row(r, a, b, c, d, e, f):
    exits[r * 6 + 0] = a
    exits[r * 6 + 1] = b
    exits[r * 6 + 2] = c
    exits[r * 6 + 3] = d
    exits[r * 6 + 4] = e
    exits[r * 6 + 5] = f


def set_exits():
    # dirs 0 N, 1 S, 2 E, 3 W, 4 U, 5 D; -1 none
    set_row(0, 4, 2, 1, 3, 0 - 1, 0 - 1)
    set_row(1, 0 - 1, 0 - 1, 0 - 1, 0, 0 - 1, 0 - 1)
    set_row(2, 0, 11, 0 - 1, 0 - 1, 0 - 1, 0 - 1)
    set_row(3, 0 - 1, 0 - 1, 0, 0 - 1, 0 - 1, 0 - 1)
    set_row(4, 0 - 1, 0, 5, 0 - 1, 0 - 1, 0 - 1)
    set_row(5, 6, 0 - 1, 0 - 1, 4, 0 - 1, 8)
    set_row(6, 0 - 1, 5, 7, 0 - 1, 0 - 1, 0 - 1)
    set_row(7, 0 - 1, 0 - 1, 0 - 1, 6, 0 - 1, 0 - 1)
    set_row(8, 0 - 1, 0 - 1, 9, 0 - 1, 5, 0 - 1)
    set_row(9, 12, 0 - 1, 10, 8, 0 - 1, 0 - 1)
    set_row(10, 0 - 1, 0 - 1, 0 - 1, 9, 0 - 1, 0 - 1)
    set_row(11, 2, 0 - 1, 0 - 1, 0 - 1, 0 - 1, 0 - 1)
    set_row(12, 13, 9, 0 - 1, 0 - 1, 0 - 1, 0 - 1)
    set_row(13, 0 - 1, 12, 0 - 1, 0 - 1, 0 - 1, 0 - 1)
    obj_room[0] = 1
    obj_room[1] = 3
    obj_room[2] = 10
    obj_room[3] = 1
    obj_room[4] = 7


def describe():
    if room >= 4 and not lamp_on:
        puts("It is pitch dark. You are likely to be eaten by a grue.\n")
        return
    if room == 0:
        puts("You are standing at the end of a road before a small brick building.\nA stream flows out of the building and down a gully.\n")
    elif room == 1:
        puts("You are inside the well house. A brass lamp and some food sit here.\n")
    elif room == 2:
        puts("You are in a valley in the forest beside a stream.\n")
    elif room == 3:
        puts("You are in open forest. Sunlight filters through the trees.\n")
    elif room == 4:
        puts("You are at the mouth of a great cave. A cold wind blows from within.\n")
    elif room == 5:
        puts("You are in the Hall of Mists. Passages lead north and down.\n")
    elif room == 6:
        puts("You are in a narrow passage, roughly east-west.\n")
    elif room == 7:
        puts("You are in a low room with a crude sign: 'Gold room'.\n")
    elif room == 8:
        puts("You are at the bottom of a pit. A bridge crosses to the east.\n")
    elif room == 9:
        puts("A troll guards a bridge. East is a heavy vault door.\n")
    elif room == 10:
        puts("You are in the treasure vault! Gold gleams in the lamplight.\n")
    elif room == 11:
        puts("You are by a babbling stream. The valley is north.\n")
    elif room == 12:
        puts("You are in a dark tunnel. Something large breathes to the north.\n")
    elif room == 13:
        puts("A huge dragon sleeps here, curled around a pile of coins.\nIt snores gently. Best not to wake it.\n")
    # objects present
    i = 0
    while i < 5:
        if obj_room[i] == room:
            puts("There is ")
            print_obj(i)
            puts(" here.\n")
        i = i + 1
    puts("Exits:")
    dirs = "NSEWUD"
    d = 0
    while d < 6:
        if exits[room * 6 + d] >= 0:
            putc(32)
            putc(dirs[d])
        d = d + 1
    putc(10)


def print_obj(i):
    if i == 0:
        puts("a brass lamp")
    elif i == 1:
        puts("a small key")
    elif i == 2:
        puts("a bar of gold")
    elif i == 3:
        puts("some food")
    elif i == 4:
        puts("a gold nugget")


def word_eq(buf, word):
    i = 0
    while word[i] != 0:
        if buf[i] != word[i]:
            return 0
        i = i + 1
    return buf[i] == 0


def obj_index():
    if word_eq(noun, "LAMP"):
        return 0
    if word_eq(noun, "KEY"):
        return 1
    if word_eq(noun, "GOLD"):
        return 2
    if word_eq(noun, "FOOD"):
        return 3
    if word_eq(noun, "NUGGET"):
        return 4
    return 0 - 1


def carrying(i):
    return obj_room[i] == 0 - 2


def do_take():
    global has_lamp, has_key, has_gold, has_food, score
    i = obj_index()
    if i < 0:
        puts("Take what?\n")
        return
    if obj_room[i] != room:
        puts("I see no such thing here.\n")
        return
    obj_room[i] = 0 - 2
    if i == 0:
        has_lamp = 1
    if i == 1:
        has_key = 1
    if i == 2:
        has_gold = 1
    if i == 3:
        has_food = 1
    puts("Taken.\n")


def do_drop():
    global has_lamp, has_key, has_gold, has_food, lamp_on
    i = obj_index()
    if i < 0 or not carrying(i):
        puts("You are not carrying that.\n")
        return
    obj_room[i] = room
    if i == 0:
        has_lamp = 0
        lamp_on = 0
    if i == 1:
        has_key = 0
    if i == 2:
        has_gold = 0
    if i == 3:
        has_food = 0
    puts("Dropped.\n")


def move(dir):
    global room, moves, score
    dest = exits[room * 6 + dir]
    if dest < 0:
        puts("You cannot go that way.\n")
        return
    if room == 9 and dir == 2 and not vault_open:
        puts("The vault door is locked. A keyhole gleams.\n")
        return
    if room == 13 and dir == 1:
        puts("You tiptoe past the dragon...\n")
    room = dest
    moves = moves + 1
    if room == 0 and has_gold:
        score = 100
        puts("You emerge into daylight carrying the gold!\n")
        puts("*** You have won ***\n")
        describe()
        return
    describe()


def main():
    global lamp_on, vault_open, score
    set_exits()
    puts("ADVENT\nWelcome to Colossal Cave. Find the gold, bring it outside.\n")
    puts("Type HELP for commands.\n\n")
    describe()
    while True:
        puts("> ")
        readline(linebuf, 90)
        # uppercase + split verb/noun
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
        while linebuf[i] == 32:
            i = i + 1
        j = 0
        while linebuf[i] != 0 and linebuf[i] != 32 and j < 15:
            noun[j] = linebuf[i]
            i = i + 1
            j = j + 1
        noun[j] = 0
        if word_eq(verb, "QUIT") or word_eq(verb, "Q"):
            puts("You scored ")
            putn(score)
            puts(" in ")
            putn(moves)
            puts(" moves.\n")
            return
        elif word_eq(verb, "HELP"):
            puts("N S E W U D, TAKE x, DROP x, LOOK, INVENTORY,\n")
            puts("LIGHT LAMP, UNLOCK DOOR, EAT FOOD, SCORE, QUIT\n")
        elif word_eq(verb, "LOOK") or word_eq(verb, "L"):
            describe()
        elif word_eq(verb, "N") or word_eq(verb, "NORTH"):
            move(0)
        elif word_eq(verb, "S") or word_eq(verb, "SOUTH"):
            move(1)
        elif word_eq(verb, "E") or word_eq(verb, "EAST"):
            move(2)
        elif word_eq(verb, "W") or word_eq(verb, "WEST"):
            move(3)
        elif word_eq(verb, "U") or word_eq(verb, "UP"):
            move(4)
        elif word_eq(verb, "D") or word_eq(verb, "DOWN"):
            move(5)
        elif word_eq(verb, "TAKE") or word_eq(verb, "GET"):
            do_take()
        elif word_eq(verb, "DROP"):
            do_drop()
        elif word_eq(verb, "INVENTORY") or word_eq(verb, "I"):
            puts("You are carrying:\n")
            any = 0
            i = 0
            while i < 5:
                if carrying(i):
                    puts("  ")
                    print_obj(i)
                    putc(10)
                    any = 1
                i = i + 1
            if not any:
                puts("  nothing\n")
        elif word_eq(verb, "LIGHT") or word_eq(verb, "ON"):
            if has_lamp:
                lamp_on = 1
                puts("Your lamp is now on.\n")
                describe()
            else:
                puts("You have no lamp.\n")
        elif word_eq(verb, "UNLOCK") or word_eq(verb, "OPEN"):
            if room == 9 and has_key:
                vault_open = 1
                puts("The key turns. The vault door swings open.\n")
            elif room == 9:
                puts("You need a key.\n")
            else:
                puts("Nothing to unlock here.\n")
        elif word_eq(verb, "EAT"):
            if has_food:
                puts("Delicious. You feel stronger.\n")
                obj_room[3] = 0 - 1
                has_food = 0
            else:
                puts("You have no food.\n")
        elif word_eq(verb, "SCORE"):
            puts("Score ")
            putn(score)
            puts(", moves ")
            putn(moves)
            putc(10)
        elif word_eq(verb, "EXAMINE") or word_eq(verb, "X"):
            if word_eq(noun, "DRAGON") and room == 13:
                puts("It is very large and very asleep.\n")
            elif word_eq(noun, "TROLL") and room == 9:
                puts("The troll grunts and points at the vault door.\n")
            else:
                puts("You see nothing special.\n")
        elif verb[0] == 0:
            pass
        else:
            puts("I don't understand that.\n")
        if score >= 100:
            return
