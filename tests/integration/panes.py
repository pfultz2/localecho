#!/usr/bin/env python3
"""panes.py KIND [WIDTH] - two panes, one above the other, drawn the way
tmux draws them.  The lower one is a line editor at a "$ " prompt.  The
upper one gets output of its own all the time, and after each bit of it
the cursor is put back where the typing is:

  scroll  its lines move up through a scroll region and one is added
  redraw  all its lines are drawn again (as for panes side by side)

Each line ends in WIDTH coloured cells, which makes the updates as big as
wanted.  Enter prints what was typed and exits."""
import os
import select
import sys
import tty

TOP = 10        # lines in the upper pane
ROW = 20        # the line typed on
EVERY = 0.04    # seconds between updates


def line(n, width):
    return "output %d \x1b[m%s\x1b[m\x1b[K" % (
        n, "".join("\x1b[3%dm#" % (1 + (n + x) % 6) for x in range(width)))


def update(kind, n, width):
    if kind == "scroll":
        return "\x1b[1;%dr\x1b[%d;1H\n%s\x1b[r" % (TOP, TOP, line(n, width))
    return "".join("\x1b[%d;1H%s" % (y + 1, line(n + y, width)) for y in range(TOP))


def main():
    kind = sys.argv[1]
    width = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    tty.setraw(0)
    text, n = "", 0
    out = "\x1b[2J\x1b[%d;1H%s\x1b[%d;1H$ " % (TOP + 1, "-" * 40, ROW)
    while True:
        os.write(1, out.encode())
        out = ""
        if select.select([0], [], [], EVERY)[0]:
            for ch in os.read(0, 1024).decode("utf-8", "replace"):
                if ch in "\r\x03":
                    os.write(1, ("\r\ngot:%s\r\n" % text).encode())
                    return
                if ch >= " ":
                    text += ch
                    out += ch
        else:
            n += 1
            out = update(kind, n, width) + "\x1b[%d;%dH" % (ROW, 3 + len(text))


if __name__ == "__main__":
    sys.exit(main())
