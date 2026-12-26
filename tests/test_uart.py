"""UART: known characters, every byte in every format, damaged characters, clock errors, unknown lines."""

import numpy as np
import pytest

from buslock import uart
from buslock.digitize import LOGIC
from buslock.uart import UartConfig
from buslock.wave import Line

FORMATS = [f"{d}{p}{s}" for d in (7, 8) for p in "NEO" for s in (1, 2)]


def on_the_wire(
    data: bytes, config: UartConfig, rate: float, noise: float = 0.0, rng=None, slow: float = 1.0
) -> np.ndarray:
    quiet = Line.constant(1, 2 * config.char_time)
    volts = Line.join([quiet, uart.encode(data, config).stretched(slow), quiet]).volts(rate, tau=0.04 * config.bit_time)
    return volts + rng.normal(0, noise, len(volts)) if noise else volts


def test_the_letter_a_with_even_parity():
    # 0x41 = 0100 0001, sent from the lowest bit. Two ones, so the even parity bit is 0.
    assert uart.char_bits(0x41, UartConfig.parse("9600 8E1")) == [0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 1]
    assert uart.char_bits(0x41, UartConfig.parse("9600 8O1")) == [0, 1, 0, 0, 0, 0, 0, 1, 0, 1, 1]
    assert uart.char_bits(0x41, UartConfig.parse("9600 7N2")) == [0, 1, 0, 0, 0, 0, 0, 1, 1, 1]


@pytest.mark.parametrize("shape", FORMATS)
def test_every_byte_in_every_format(shape):
    config = UartConfig.parse(f"19200 {shape}")
    data = bytes(range(1 << config.data_bits))
    chars = uart.decode(on_the_wire(data, config, 19200 * 12), 19200 * 12, config)
    assert bytes(c.value for c in chars) == data
    assert all(c.ok for c in chars)


def test_character_times():
    config = UartConfig.parse("9600 8E1")
    assert config.char_time == pytest.approx(11 / 9600)
    chars = uart.decode(on_the_wire(b"ab", config, 1e6), 1e6, config)
    assert chars[1].start - chars[0].start == pytest.approx(config.char_time, abs=2e-6)


def test_a_flipped_data_bit_is_a_parity_error():
    config = UartConfig.parse("9600 8E1")
    bits = uart.char_bits(0x5C, config)
    bits[3] ^= 1
    line = Line.join([Line.constant(1, 1e-3), Line.from_bits(bits, config.bit_time), Line.constant(1, 1e-3)])
    (char,) = uart.decode(line.volts(2e5), 2e5, config)
    assert (char.parity_ok, char.framing_ok) == (False, True)
    assert uart.to_bytes([char]) == b""


def test_a_missing_stop_bit_is_a_framing_error_and_the_next_character_is_read():
    config = UartConfig.parse("9600 8E1")
    broken = uart.char_bits(0x5C, config)[:-1] + [0]
    parts = [broken, [1] * 4, uart.char_bits(0x26, config), [1] * 4]
    line = Line.join([Line.constant(1, 1e-3), *(Line.from_bits(p, config.bit_time) for p in parts)])
    first, second = uart.decode(line.volts(2e5), 2e5, config)
    assert not first.framing_ok
    assert second.ok
    assert second.value == 0x26


def test_a_wrong_speed_gives_errors_and_not_the_text():
    config = UartConfig.parse("9600 8E1")
    text = b"KEY=5C; NEXT=SPI; RATE=500000"
    volts = on_the_wire(text, config, 2e5)
    for wrong in (4800, 14400, 19200):
        chars = uart.decode(volts, 2e5, UartConfig(wrong, 8, "even"))
        assert uart.to_bytes(chars) != text
        assert sum(not c.ok for c in chars) >= len(chars) / 4


@pytest.mark.parametrize("error", [-0.04, -0.02, 0.02, 0.04])
def test_a_clock_error_of_four_percent_is_harmless(error):
    config = UartConfig.parse("9600 8E1")
    volts = on_the_wire(bytes(range(256)), config, 9600 * 32, slow=1 + error)
    assert uart.to_bytes(uart.decode(volts, 9600 * 32, config)) == bytes(range(256))


@pytest.mark.parametrize("error", [-0.055, 0.055])
def test_a_clock_error_beyond_half_a_bit_is_not(error):
    """The stop bit of 8E1 is read 10.5 bits after the start edge, so 0.5 / 10.5 = 4.8 % is the limit."""
    config = UartConfig.parse("9600 8E1")
    volts = on_the_wire(bytes(range(256)), config, 9600 * 32, slow=1 + error)
    assert uart.to_bytes(uart.decode(volts, 9600 * 32, config)) != bytes(range(256))


def test_a_spike_on_an_idle_line_is_not_a_start_bit():
    config = UartConfig.parse("9600 8N1")
    volts = on_the_wire(b"Z", config, 9600 * 20)
    volts[10:14] = 0.0
    assert uart.to_bytes(uart.decode(volts, 9600 * 20, config, LOGIC)) == b"Z"


def test_text_survives_noise_of_half_a_volt(rng):
    config = UartConfig.parse("9600 8E1")
    text = b"The quick brown fox jumps over the lazy dog 0123456789" * 8
    chars = uart.decode(on_the_wire(text, config, 9600 * 16, 0.5, rng), 9600 * 16, config, LOGIC)
    assert uart.to_bytes(chars) == text


@pytest.mark.parametrize("baud", uart.STANDARD_BAUDS)
def test_every_standard_speed_is_recognised(baud, rng):
    config = UartConfig(baud, 8, "even")
    volts = on_the_wire(b"LISTEN=35B; RATE", config, baud * 9.7, 0.1, rng)
    guess = uart.detect_baud(volts, baud * 9.7)
    assert guess.baud == baud
    assert guess.measured == pytest.approx(baud, rel=0.01)


def test_a_speed_that_is_not_standard_stays_as_measured(rng):
    config = UartConfig(10700)
    guess = uart.detect_baud(on_the_wire(b"0123456789abcdef", config, 5e5, 0.1, rng), 5e5)
    assert guess.baud == pytest.approx(10700, rel=0.005)


@pytest.mark.parametrize("shape", ["8N1", "8E1", "8O1", "7E1", "7O1"])
@pytest.mark.parametrize("noise", [0.0, 0.3])
def test_the_format_is_recognised_too(shape, noise, rng):
    config = UartConfig.parse(f"38400 {shape}")
    volts = on_the_wire(b"KEY=26; NEXT=CAN; RATE=250000; KNOCK=3E9#1F; LISTEN=35B", config, 1e6, noise, rng)
    assert str(uart.detect(volts, 1e6)) == f"38400 {shape}"


def test_listening_from_the_middle_of_a_character():
    config = UartConfig.parse("9600 8E1")
    text = b"first line\n"
    line = Line.join(
        [uart.encode(text, config), Line.constant(1, 0.02), uart.encode(text, config), Line.constant(1, 0.01)]
    )
    volts = line.cut(3.4 * config.char_time, line.length).volts(2e5)
    assert uart.to_bytes(uart.decode(volts, 2e5, config)).endswith(text)


def test_too_little_signal_for_a_guess():
    with pytest.raises(ValueError, match="too few edges"):
        uart.detect_baud(np.full(1000, 3.3), 1e6)
    assert uart.decode(np.array([1.0]), 1e6, UartConfig()) == []


@pytest.mark.parametrize("text", ["9600 8X1", "fast", "9600 4N1", "", "9600 8E3"])
def test_wrong_notation(text):
    with pytest.raises(ValueError, match="cannot read"):
        UartConfig.parse(text)


def test_notation_round_trip_and_limits():
    assert str(UartConfig.parse("115200,8n1")) == "115200 8N1"
    assert UartConfig.parse("4800") == UartConfig(4800)
    for wrong in ({"baud": 0}, {"parity": "mark"}, {"data_bits": 4}, {"stop_bits": 3}):
        with pytest.raises(ValueError, match="must be|has 5 to 9"):
            UartConfig(**wrong)
    with pytest.raises(ValueError, match="does not fit"):
        uart.char_bits(200, UartConfig(9600, 7))
