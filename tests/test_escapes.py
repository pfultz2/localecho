"""Output parsing: partial sequences, pen tracking, sanitising."""
import os
import threading
import time

import pytest

import localecho
from localecho import (MAX_PEN, Predictor, ShadowScreen, ShadowStream, char_style,
                       rest_of_sequence, sgr_resets, split_safe)
from pyte.screens import Char


@pytest.mark.parametrize("data, safe, held", [
    (b"abc", b"abc", b""),
    (b"abc\x1b", b"abc", b"\x1b"),
    (b"abc\x1b[12;3", b"abc", b"\x1b[12;3"),
    (b"abc\x1b[12;3m", b"abc\x1b[12;3m", b""),
    (b"x\x1b]0;title", b"x", b"\x1b]"),                      # only how it started is kept
    (b"\x1b]" + b"rest\x07ok", b"\x1b]rest\x07ok", b""),      # ... which is all it takes
    (b"x\x1b]0;title\x07", b"x\x1b]0;title\x07", b""),
    (b"x\x1b]0;title\x1b", b"x\x1b]0;title", b"\x1b"),      # ST split in half
    (b"x\x1b]0;title\x1b\\", b"x\x1b]0;title\x1b\\", b""),
    (b"\x1bPtmux;\x1b\x1b[31mabc", b"", b"\x1bP"),             # tmux passthrough
    (b"\x1bPtmux;\x1b\x1b]52;c;YWJj\x07", b"", b"\x1bP"),
    (b"\x1bPtmux;\x1b\x1b[31m\x1b\\x", b"\x1bPtmux;\x1b\x1b[31m\x1b\\x", b""),
    (b"x\x1bPq#0\x1b", b"x", b"\x1bP\x1b"),
    (b"\x1bP\x1b" + b"\\x", b"\x1bP\x1b\\x", b""),
    (b"x\x1b[\n", b"x", b"\x1b[\n"),                         # controls don't end a CSI
    (b"x\x1b[\nl", b"x\x1b[\nl", b""),
    (b"\x1b[12\x18x", b"\x1b[12\x18x", b""),                 # CAN does
    (b"x\x1b(", b"x", b"\x1b("),
    (b"x\x1b(B", b"x\x1b(B", b""),
    (b"ok\x1b7", b"ok\x1b7", b""),
    ("é".encode()[:1], b"", "é".encode()[:1]),             # half a UTF-8 char
    ("€".encode()[:2], b"", "€".encode()[:2]),
    ("é€".encode(), "é€".encode(), b""),
])
def test_split_safe(data, safe, held):
    assert split_safe(data) == (safe, held)


@pytest.fixture
def pipe():
    r, w = os.pipe()
    yield r, w
    for fd in (r, w):
        try:
            os.close(fd)
        except OSError:
            pass


def test_a_read_ending_inside_a_sequence_gets_the_rest(pipe):
    r, w = pipe
    os.write(w, b"1mred")
    assert rest_of_sequence(r, b"plain\x1b[3") == b"plain\x1b[31mred"


def test_a_sequence_in_more_than_two_pieces(pipe, monkeypatch):
    monkeypatch.setattr(localecho, "GATHER", 10.0)      # however slow this machine is
    r, w = pipe
    os.write(w, b";5")
    threading.Timer(0.01, os.write, (w, b";208mx\xe2\x94")).start()
    threading.Timer(0.03, os.write, (w, b"\x82")).start()
    assert rest_of_sequence(r, b"\x1b[38") == b"\x1b[38;5;208mx\xe2\x94\x82"


def test_complete_output_is_not_held_up(pipe):
    r, w = pipe
    os.write(w, b"later")
    assert rest_of_sequence(r, b"\x1b[31mred") == b"\x1b[31mred"
    assert os.read(r, 100) == b"later"


@pytest.mark.parametrize("closed", [False, True])
def test_the_rest_of_a_sequence_is_not_waited_for_long(pipe, closed):
    r, w = pipe
    if closed:
        os.close(w)                         # the command has gone
    started = time.monotonic()
    assert rest_of_sequence(r, b"abc\x1b[3") == b"abc\x1b[3"
    assert time.monotonic() - started < 0.5


def test_char_style_round_trips_common_attributes():
    assert char_style(Char("x")) == b"\x1b[0m"
    assert char_style(Char("x", fg="red", bold=True)) == b"\x1b[0;1;31m"
    assert char_style(Char("x", fg="brightblack", bg="blue")) == b"\x1b[0;90;44m"
    assert char_style(Char("x", fg="ff8700")) == b"\x1b[0;38;5;208m"     # 256-colour
    assert char_style(Char("x", fg="123456")) == b"\x1b[0;38;2;18;52;86m"  # truecolor


def pen_after(*chunks):
    p = Predictor(24, 80)
    for c in chunks:
        p.on_output(c, 0.0)
    return p.screen.cursor.pen


def test_pen_tracks_sgr_and_resets():
    assert pen_after(b"\x1b[1m\x1b[33m") == (b"1", b"33")
    assert pen_after(b"\x1b[1m\x1b[0;32m") == (b"0;32",)
    assert pen_after(b"\x1b[1m\x1b[m") == ()
    assert pen_after(b"\x1b[2m\x1b[4:3m") == (b"2", b"4:3")       # dim, undercurl kept
    assert pen_after(b"\x1b[1m\x1b[38;5;0m") == (b"1", b"38;5;0")  # a colour, not a reset


def test_pen_save_restore():
    assert pen_after(b"\x1b[31m\x1b7\x1b[0;32m\x1b8") == (b"31",)
    assert pen_after(b"\x1b[31m\x1b[s\x1b[0m\x1b[u") == (b"31",)
    assert pen_after(b"\x1b[31m\x1b[?1049h\x1b[0;32m\x1b[?1049l") == (b"31",)
    assert pen_after(b"\x1b[31m\x1bc") == ()
    assert pen_after(b"\x1b[31m\x1b[!p") == ()


def test_sub_parameters_stay_in_order_with_save_restore():
    assert pen_after(b"\x1b[4:3m\x1b7\x1b[0;58:2::255:0:0m\x1b8") == (b"4:3",)
    assert pen_after(b"\x1b[0m\x1b7\x1b[4:3m\x1b8\x1b[58:5:1m") == (b"58:5:1",)


def test_pen_too_long_to_replay_falls_back_to_attributes():
    p = Predictor(24, 80)
    p.on_output(b"\x1b[1m" + b"\x1b[31m\x1b[32m" * MAX_PEN, 0.0)
    assert p.screen.cursor.pen is None
    assert p._pen_bytes() == b"\x1b[0;1;32m"
    p.on_output(b"\x1b[0;33m", 0.0)
    assert p.screen.cursor.pen == (b"0;33",)


@pytest.mark.parametrize("params, resets", [
    (b"", True), (b"0", True), (b"1;0;32", True), (b"1;;4", True),
    (b"1", False), (b"4:3", False), (b"38:5:0", False),
    (b"38;5;0", False), (b"48;2;0;0;0", False), (b"58;5;0", False),
    (b"38;5;0;0", True),
])
def test_sgr_resets(params, resets):
    assert sgr_resets(params) == resets


@pytest.mark.parametrize("seq", [
    b"\x1b[?4m",          # private SGR (xterm modifyOtherKeys query) - crashes plain pyte
    b"\x1b[>4;2m",        # modifyOtherKeys, sent by vim
    b"\x1b[4:3m",         # colon sub-parameters
    b"\x1b[!p",           # soft reset
    b"\x1b[1;2;3;4H",     # too many parameters
    b"\x1b[<u",           # kitty keyboard protocol
    b"\x1b[2 q",          # cursor shape
    b"\x1bP+q544e\x1b\\", # DCS query
    b"\x1b[?3h",          # 132 columns, which terminals ignore (pyte resizes)
    b"\x1b[?3l",          # 80 columns, sent by `reset`
    "\x1b[1²m".encode(),  # not an ASCII digit: crashes pyte's parser
    b"\x1b[1\x80m",       # not ASCII at all
    b"\x1b[12\x18",       # cut short by CAN
    b"\x1b(\x1b(B",       # cut short by ESC
    b"\x01\x1a",          # controls that terminals ignore
])
def test_unusual_sequences_do_not_disturb_the_shadow(seq):
    p = Predictor(24, 80)
    p.on_output(b"ab" + seq + b"cd", 0.0)
    assert p.screen.display[0].rstrip() == "abcd"
    assert p.screen.cursor.x == 4 and p.screen.columns == 80


def test_controls_inside_a_csi_take_effect():
    p = Predictor(24, 80)
    p.on_output(b"ab\x1b[\r1C\x1b[\nC", 0.0)           # CR inside one, LF inside another
    assert (p.screen.cursor.y, p.screen.cursor.x) == (1, 2)


def test_pyte_parser_errors_are_dropped():
    sc = ShadowScreen(80, 24)
    ShadowStream(sc).feed("a\x1b[1²mb".encode())
    assert sc.display[0].rstrip() == "ab"


def test_sub_parameters_mixed_with_plain_ones():
    p = Predictor(24, 80)
    p.on_output(b"\x1b[1;4:3;31mX", 0.0)
    c = p.screen.buffer[0][0]
    assert c.bold and c.fg == "red"
    assert p.screen.cursor.pen == (b"1;4:3;31",)


def test_a_sequence_split_across_reads_goes_through_the_sanitiser():
    p = Predictor(24, 80)
    p.on_output(b"\x1b[>4;", 0.0)                       # vim's modifyOtherKeys
    p.on_tick(5.0)                                      # however long the rest takes
    p.on_output(b"2mx", 5.0)
    assert p.screen.cursor.pen == () and not p.screen.buffer[0][0].underscore


def test_alternate_screen_restores_main_buffer():
    p = Predictor(24, 80)
    p.on_output(b"$ ls\r\nfile\r\n$ ", 0.0)
    p.on_output(b"\x1b[?1049h\x1b[H\x1b[2Jfull screen app", 0.0)
    assert p.screen.display[0].startswith("full screen app")
    p.on_output(b"\x1b[?1049l", 0.0)
    assert [line.rstrip() for line in p.screen.display[:3]] == ["$ ls", "file", "$"]
    assert (p.screen.cursor.y, p.screen.cursor.x) == (2, 2)
