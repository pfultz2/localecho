"""Output elsewhere on the screen while predictions are up: another tmux
pane, a status line, a clock."""
import random
import time

import pytest

ROW = 19                   # the line being typed on, in the lower pane
HOME = b"\x1b[20;4H"        # tmux puts the cursor back there, after "$ e"
UPPER = b"\x1b[1;10r"       # the upper pane's lines as the scroll region
WHOLE = b"\x1b[r"


def typing(rig):
    """Three characters typed and drawn, none of them echoed yet."""
    rig.server(b"\x1b[20;1H")
    rig.confident()
    rig.type("abc")
    assert rig.line(ROW) == "$ eabc"


def watch(rig, data):
    """The remote side writes `data`.  Returns every state the typed line
    goes through on the user's screen, a byte at a time."""
    rig.now += 0.02
    seen = []
    for byte in rig.p.on_output(data, rig.now):
        rig.term_stream.feed(bytes([byte]))
        row = rig.term.buffer[ROW]      # (rig.line() would render the whole screen)
        state = ("".join(row[x].data for x in range(80)).rstrip(),
                 "".join("_" if row[x].underscore else " " for x in range(6)))
        if state not in seen:
            seen.append(state)
    return seen


STEADY = [("$ eabc", "   ___")]


@pytest.mark.parametrize("scroll", [
    b"\x1b[10;1H\nmore output",     # a line feed on its last line
    b"\x1b[1;1H\x1bM",              # a reverse index on its first
    b"\x1b[2S",
    b"\x1b[T",
])
def test_another_pane_scrolling_leaves_predictions_alone(rig, scroll):
    typing(rig)
    assert watch(rig, UPPER + scroll + WHOLE + HOME) == STEADY
    assert len(rig.p.keys) == 3
    rig.server(b"abc")
    assert not rig.p.keys and rig.p.epoch == rig.p.confirmed_epoch


@pytest.mark.parametrize("scroll", [b"\x1b[24;1H\n", b"\x1b[11;1H\x1bM"])
def test_scrolling_the_lines_under_a_prediction_takes_it_off(rig, scroll):
    typing(rig)
    rig.server(b"\x1b[11;24r" + scroll + WHOLE + HOME, dt=0.02)
    assert not rig.p.keys
    assert rig.term.display == rig.p.screen.display


@pytest.mark.parametrize("update", [
    b"\x1b[5;1H\x1b[1;32mclock\x1b[0m 12:00\x1b[K",
    b"\x1b[?25l\x1b[24;1H\x1b[7m status \x1b(B\x1b[m\x1b[?25h",
    b"\x1b]2;title\x07\x1b7\x1b[1;70Hx\x1b8",
    b"\x1b[19;1Hthe line above\r\n\x1b[21;1Hand the one below",
])
def test_predictions_stay_up_while_something_else_is_drawn(rig, update):
    typing(rig)
    assert watch(rig, update + HOME) == STEADY
    assert rig.cursor() == (ROW, 6)
    rig.server(b"a", dt=0.05)
    assert rig.line(ROW) == "$ eabc" and len(rig.p.keys) == 2


def test_predictions_stay_up_while_the_cursor_is_elsewhere(rig):
    typing(rig)
    assert watch(rig, b"\x1b[5;1Hclock") == STEADY      # the read ends mid-update
    assert watch(rig, b" 12:00" + HOME) == STEADY
    assert rig.line(4) == "clock 12:00" and rig.cursor() == (ROW, 6)


def test_the_echo_replaces_predictions_without_a_gap(rig):
    typing(rig)
    assert watch(rig, b"ab") == STEADY + [("$ eabc", "    __"), ("$ eabc", "     _")]
    assert watch(rig, b"c") == [("$ eabc", "     _"), ("$ eabc", "      ")]


def test_a_redrawn_line_keeps_its_predictions(rig):
    typing(rig)
    # The shell redraws its line, as zsh does, with one more character echoed.
    seen = watch(rig, b"\r\x1b[K$ ea")
    assert seen[-1] == ("$ eabc", "    __")
    assert len(rig.p.keys) == 2


def assert_only_predictions_differ(rig):
    """Apart from the predictions, the user sees what the server drew."""
    for y in range(24):
        for x in range(80):
            if (y, x) not in rig.p.shown:
                assert rig.cell(x, y) == rig.p.screen.buffer[y][x], (y, x)


@pytest.mark.parametrize("update", [
    b"\x1b[20;1H\x1b[2@" + HOME,                # characters inserted on the typed line
    b"\x1b[19;1H\x1b[L" + HOME,                 # a line inserted above it
    b"\x1b[?1049h\x1b[?1049l" + HOME,           # the alternate screen and back
    b"\x1b[2J" + HOME,                          # cleared (into the scrollback, maybe)
    b"\x1b[24;1H\n" + HOME,                     # the whole screen scrolls
    # ... and what looks like a password prompt turns up above the typed line
    b"\x1b[24;1H\n\x1b[18;1HPassword:\x1b[19;4H",
])
def test_output_that_moves_text_takes_predictions_off_first(rig, update):
    typing(rig)
    rig.server(update, dt=0.02)
    assert_only_predictions_differ(rig)


def test_nothing_of_ours_is_left_on_the_screen_behind_the_alternate_one(rig):
    typing(rig)
    rig.server(b"\x1b[?1049h\x1b[H", dt=0.02)       # a full-screen program starts
    rig.server(b"\x1b[?1049l" + HOME, dt=0.02)      # ... and is left again
    assert rig.line(ROW) == "$ e"
    assert_only_predictions_differ(rig)


def test_a_lot_of_text_before_output_that_moves_text_is_no_trouble(rig):
    typing(rig)
    started = time.perf_counter()
    rig.server(b"\x1b[1;1H" + (b"a" * 70 + b"\r") * 500 + b"\x1b[L" + HOME, dt=0.02)
    assert time.perf_counter() - started < 1.0      # (not a regex trying every split)
    assert_only_predictions_differ(rig)


def test_a_wrap_left_pending_elsewhere_is_put_back(rig):
    typing(rig)
    rig.server(b"\x1b[5;76Hright", dt=0.02)     # the read ends at the right margin
    assert rig.line(ROW) == "$ eabc" and rig.cursor() == (ROW, 6)
    rig.server(b"wraps" + HOME, dt=0.02)
    assert rig.line(4).endswith("right") and rig.line(5) == "wraps"
    assert_only_predictions_differ(rig)


# ---- whatever arrives, the screen ends up as if predictions always came off ----

PIECES = [
    b"\x1b[5;1Hclock 12:%02d\x1b[K",
    b"\x1b[1;10r\x1b[10;1H\nlog line %d\x1b[r",
    b"\x1b[1;10r\x1b[1;1H\x1bM\x1b[r",
    b"\x1b[11;24r\x1b[24;1H\nours %d\x1b[r",
    b"\x1b[24;1H\x1b[7m status %d \x1b[m",
    b"\x1b[?25l", b"\x1b[?25h",
    b"\x1b[20;1H\x1b[2K$ redrawn %d",
    b"\x1b[20;2H\x1b[@", b"\x1b[20;3H\x1b[P",
    b"\x1b[19;1H\x1b[L", b"\x1b[19;1H\x1b[M",
    b"\x1b[1;31m", b"\x1b[m",
    b"\x1b[?1049h\x1b[2Jalt %d", b"\x1b[?1049l",
    b"\r\n", b"\x1b[24;1H\n",
    b"\x1b]0;title %d\x07",
    b"\x1b[20;75Hnear the edge %d",
    b"\xe2\x94\x82 \xe6\xbc\xa2 %d",
]
KEYS = list("abcxyz ") + ["\x7f", "\x1b[D", "\x1b[C"]


def cells(screen):
    rows = [screen.buffer[y] for y in range(24)]
    return [row.get(x, row.default) for row in rows for x in range(80)]


def same_screen(a, b):
    """Do the two users see the same?  (Cell by cell: pyte's `display`
    can't cope with half a wide character.)"""
    return (cells(a.term) == cells(b.term) and a.cursor() == b.cursor()
            and a.term.cursor.attrs == b.term.cursor.attrs
            and a.term.cursor.hidden == b.term.cursor.hidden)


@pytest.mark.parametrize("seed", range(20))
def test_staying_up_leaves_the_same_screen_as_coming_off(make_rig, seed):
    rnd = random.Random(seed)
    rigs = [make_rig(), make_rig()]
    rigs[1].p._undisturbed = lambda data, cells: False      # the reference: always lift
    stayed = []
    real = rigs[0].p._undisturbed
    rigs[0].p._undisturbed = lambda data, cells: stayed.append(real(data, cells)) or stayed[-1]

    def both(method, *args, **kwargs):
        for rig in rigs:
            getattr(rig, method)(*args, **kwargs)
        assert same_screen(*rigs), (method, args)

    for _ in range(120):
        what = rnd.random()
        sc = rigs[0].p.screen
        if not stayed or what < 0.08:
            # A fresh prompt and an echo, so that what is typed next is drawn.
            both("server", b"\x1b[?1049l\x1b[r\x1b[m\x1b[?25h\x1b[20;1H\x1b[2K$ ")
            both("tick", 1.0)
            both("type", "e")
            both("server", b"e")
            both("type", rnd.choice("abc"))
            both("server", b"\x1b[3;1Helsewhere\x1b[20;4H", dt=0.01)
        elif what < 0.4:
            both("type", rnd.choice(KEYS))
        elif what < 0.5:
            both("tick", rnd.choice([0.01, 0.1, 0.5]))
        elif what < 0.6 and rigs[0].p.keys:
            # The echo of what was typed first, as far as it can be guessed.
            head = rigs[0].p.keys[0].head
            if head:
                both("server", head[2].encode(), dt=0.03)
        else:
            piece = rnd.choice(PIECES)
            if b"%" in piece:
                piece %= rnd.randrange(100)
            if rnd.random() < 0.7 and sc.cursor.x < sc.columns:
                piece += b"\x1b[%d;%dH" % (sc.cursor.y + 1, sc.cursor.x + 1)   # cursor back
            cut = rnd.randrange(len(piece) + 1) if rnd.random() < 0.3 else len(piece)
            for part in filter(None, (piece[:cut], piece[cut:])):
                both("server", part, dt=0.01)
        assert cells(rigs[0].p.screen) == cells(rigs[1].p.screen)
        assert rigs[0].p.shown == rigs[1].p.shown
    assert stayed.count(True) > 5 and stayed.count(False) > 2, stayed
