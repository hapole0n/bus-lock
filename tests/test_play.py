"""The game, played by a script."""

import io

import pytest

from buslock import config, uart
from buslock.bench import Bench, Wiring
from buslock.play import Play, dump


def play(commands: str, bench: Bench | None = None, first: uart.UartConfig | None = None) -> tuple[Bench, str]:
    bench = bench or Bench(config.load())
    out = io.StringIO()
    Play(bench, first, io.StringIO(commands), out).cmdloop()
    return bench, out.getvalue()


SOLUTION = """listen
send 5c
set spi 500000 1
spi 00 x 56
spi 26
set can 250000
can 3E9#1F
can listen 10
can 51A#534553414D453432
set uart 9600 8E1
read 23 12-28
"""


def test_a_whole_game():
    bench, text = play(SOLUTION)
    assert bench.is_open
    assert "the line looks like 9600 8E1" in text
    assert "KEY=5C; NEXT=SPI; RATE=500000; MODE=1; LENGTH=56" in text
    assert "KEY=26; NEXT=CAN; RATE=250000; KNOCK=3E9#1F; LISTEN=35B" in text
    assert "KEY=51A#534553414D453432; NEXT=MODBUS; LINE=9600 8E1; SLAVE=23; REGISTERS=12-28" in text
    for blinks in (2, 3, 4):
        assert f"* the LED blinks {blinks} times" in text
    assert "The last lock is open. Good work." in text
    assert text.rstrip().endswith("* the lock is open")


def test_the_keys_must_be_found_in_the_right_order():
    bench, text = play("spi 26\ncan 51A#534553414D453432\nread 23 12-28\nquit\n")
    assert bench.led == 1
    assert "nobody acknowledged it" in text
    assert "<- nothing" in text


def test_hints_follow_the_level():
    _, text = play("hint\nlisten\nsend 5c\nhint\nquit\n")
    assert "send the byte after KEY=" in text
    assert "clock out LENGTH words" in text


@pytest.mark.parametrize(
    ("command", "answer"),
    [
        ("dance", "unknown command 'dance'"),
        ("send 5c", "listen first"),
        ("listen 9999", "1 to 5000 ms"),
        ("listen soon", "could not convert"),
        ("spi", "give words in hex"),
        ("spi 00 x", "give words in hex"),
        ("can 3E9", "expected something like"),
        ("read here", "for example: read 23 12-28"),
        ("set i2c 1", "set uart, spi or can"),
        ("set spi 500000 7", "modes 0 to 3"),
        ("scope", "nothing was captured yet"),
    ],
)
def test_mistakes_get_an_explanation(command, answer):
    bench, text = play(f"{command}\nquit\n")
    assert f"? {answer}" in text or answer in text
    assert bench.led == 1


def test_scope_shows_and_saves_the_last_capture(tmp_path):
    path = tmp_path / "level1.vcd"
    _, text = play(f"listen 30\nscope\nscope {path}\nquit\n")
    assert "\u2594" in text
    assert f"saved {path}" in text
    assert path.read_text().startswith("$timescale")


def test_damaged_characters_are_counted():
    line = uart.UartConfig.parse("9600 8O1")
    _, text = play("listen 60\nquit\n", Bench(config.load(), Wiring(noise=0.0)), line)
    assert "characters with a parity or framing error" in text


def test_help_lists_every_command():
    _, text = play("help\nhelp spi\n\nquit\n")
    for name in ("listen", "send", "spi", "can", "read", "set", "scope", "hint", "quit"):
        assert name in text


def test_bytes_are_shown_as_the_class_script_did():
    assert dump(b"KEY=\0", "<-") == "<- 4b 45 59 3d 00                                  | KEY=."
    assert dump(b"", "<-") == "<- nothing"
