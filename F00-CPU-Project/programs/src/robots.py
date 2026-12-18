# ROBOTS - bsdgames robots for f00 DOS.
# Robots move toward you each turn; make them collide into
# scrap heaps.  hjkl/yubn or arrows move, . wait, t teleport,
# q quit.

W = 40
H = 20
grid = bytearray(800)
px = 20
py = 10
score = 0
level = 1
robots_left = 0


def setup():
    global px, py, robots_left
    i = 0
    while i < 800:
        grid[i] = 32
        i = i + 1
    px = W // 2
    py = H // 2
    robots_left = 0
    n = 5 + level * 3
    while robots_left < n:
        x = rand(W)
        y = rand(H)
        if grid[y * W + x] == 32 and (x != px or y != py):
            grid[y * W + x] = 82         # R
            robots_left = robots_left + 1


def draw():
    cls()
    cursor(0, 0)
    puts("ROBOTS  level ")
    putn(level)
    puts("  score ")
    putn(score)
    puts("  robots ")
    putn(robots_left)
    puts("   hjkl move  . wait  t teleport  q quit")
    y = 0
    while y < H:
        cursor(0, y + 1)
        putsn(grid, y * W, W)
        y = y + 1
    cursor(px, py + 1)
    attr(0x0F)
    putc(64)
    attr(7)
    cursor(px, py + 1)


def move_robots():
    # Returns 1 if player caught.
    global robots_left, score
    newgrid = grid
    # First clear robot cells into a fresh pass using scrap marks:
    # compute moves into grid2 via sign codes in a second buffer.
    i = 0
    while i < 800:
        grid2[i] = 32
        if grid[i] == 35:
            grid2[i] = 35
        i = i + 1
    y = 0
    while y < H:
        x = 0
        while x < W:
            if grid[y * W + x] == 82:
                nx = x
                ny = y
                if px > x:
                    nx = x + 1
                elif px < x:
                    nx = x - 1
                if py > y:
                    ny = y + 1
                elif py < y:
                    ny = y - 1
                if nx == px and ny == py:
                    return 1
                at = ny * W + nx
                if grid2[at] == 82 or grid2[at] == 35:
                    if grid2[at] == 82:
                        robots_left = robots_left - 1
                        score = score + 10
                    grid2[at] = 35       # scrap
                    robots_left = robots_left - 1
                    score = score + 10
                else:
                    grid2[at] = 82
            x = x + 1
        y = y + 1
    i = 0
    while i < 800:
        grid[i] = grid2[i]
        i = i + 1
    return 0


grid2 = bytearray(800)


def main():
    global px, py, level, score
    setup()
    while True:
        draw()
        k = getkey()
        dx = 0
        dy = 0
        moved = 1
        if k == 113:                     # q
            cls()
            puts("Final score ")
            putn(score)
            putc(10)
            return
        elif k == 104 or k == KEY_LEFT:
            dx = 0 - 1
        elif k == 108 or k == KEY_RIGHT:
            dx = 1
        elif k == 107 or k == KEY_UP:
            dy = 0 - 1
        elif k == 106 or k == KEY_DOWN:
            dy = 1
        elif k == 121:                   # y
            dx = 0 - 1
            dy = 0 - 1
        elif k == 117:                   # u
            dx = 1
            dy = 0 - 1
        elif k == 98:                    # b
            dx = 0 - 1
            dy = 1
        elif k == 110:                   # n
            dx = 1
            dy = 1
        elif k == 46:                    # . wait
            pass
        elif k == 116:                   # t teleport
            px = rand(W)
            py = rand(H)
            if grid[py * W + px] != 32:
                draw()
                puts("\nYou teleported onto a robot. Game over!\n")
                return
        else:
            moved = 0
        if moved:
            nx = px + dx
            ny = py + dy
            if nx >= 0 and nx < W and ny >= 0 and ny < H:
                if grid[ny * W + nx] == 32:
                    px = nx
                    py = ny
                elif dx != 0 or dy != 0:
                    puts("")
            if move_robots():
                draw()
                puts("\nCaught by a robot! Final score ")
                putn(score)
                putc(10)
                return
            if robots_left <= 0:
                level = level + 1
                score = score + 100
                setup()
