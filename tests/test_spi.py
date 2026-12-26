"""SPI: all four modes between controller and peripheral, setup and hold times, broken words, lines that never move."""

import numpy as np
import pytest

from buslock import spi
from buslock.digitize import LOGIC
from buslock.spi import SpiConfig
from buslock.wave import Capture

RATE = 20 * 500_000
WORDS = [0x00, 0xFF, 0x5A, 0xA5, 0x01, 0x80, 0x26]
ANSWER = [0x4B, 0x45, 0x59, 0x3D, 0x00, 0xFF, 0x81]


def exchange(
    config: SpiConfig, words, answer, device: SpiConfig | None = None, noise: float = 0.0, rng=None
) -> Capture:
    lines = spi.controller(words, config)
    sent = {name: line.volts(RATE, tau=0.03 * config.bit_time) for name, line in lines.items()}
    somi = spi.peripheral(Capture(RATE, sent), answer, device or config, delay=0.02 * config.bit_time)
    sent["SOMI"] = somi.volts(RATE, tau=0.03 * config.bit_time)[: len(sent["CS"])]
    if noise:
        sent = {name: volts + rng.normal(0, noise, len(volts)) for name, volts in sent.items()}
    return Capture(RATE, sent)


@pytest.mark.parametrize("mode", range(4))
@pytest.mark.parametrize("msb_first", [True, False])
def test_both_directions_in_every_mode(mode, msb_first):
    config = SpiConfig(500_000, mode, msb_first=msb_first)
    words = spi.decode(exchange(config, WORDS, ANSWER), config)
    assert [w.simo for w in words] == WORDS
    assert [w.somi for w in words] == ANSWER


@pytest.mark.parametrize("bits", [4, 12, 16])
def test_other_word_lengths(bits):
    config = SpiConfig(500_000, 1, bits)
    words = [1, (1 << bits) - 2, 5]
    assert [w.simo for w in spi.decode(exchange(config, words, words), config)] == words


@pytest.mark.parametrize("mode", range(4))
def test_data_does_not_move_near_the_edge_on_which_it_is_read(mode):
    """The first version changed SIMO on the reading edge when CPHA was 0. Only random jitter of the edges showed it."""
    config = SpiConfig(500_000, mode)
    lines = spi.controller([0x55, 0xAA, 0x0F], config)
    reads = [t for t, level in lines["CLK"].edges() if level == config.sample_level]
    assert len(reads) == 24
    distance = np.abs(np.subtract.outer(lines["SIMO"].toggles, reads)).min()
    assert distance >= 0.499 * config.bit_time

    capture = exchange(config, [0x55, 0xAA, 0x0F], [0x33, 0xCC, 0x5A])
    somi = spi.peripheral(capture, [0x33, 0xCC, 0x5A], config, delay=0.02 * config.bit_time)
    assert np.abs(np.subtract.outer(somi.toggles, reads)).min() >= 0.3 * config.bit_time


@pytest.mark.parametrize("mode", range(4))
def test_clock_rests_at_its_polarity(mode):
    lines = spi.controller([0xF0], SpiConfig(500_000, mode))
    assert lines["CLK"].start == mode >> 1
    assert lines["CLK"].end == mode >> 1
    assert len(lines["CLK"].toggles) == 16
    assert lines["CS"].edges()[0][1] == 0


def test_the_wrong_phase_reads_everything_one_bit_late():
    """The usual symptom of a wrong clock phase: the device moves its line on the edge on which the controller reads."""
    controller, device = SpiConfig(500_000, 0), SpiConfig(500_000, 1)
    words = spi.decode(exchange(controller, [0, 0, 0], [0x4B, 0x45, 0xFE], device=device), controller)
    assert [w.somi for w in words] == [0x4B >> 1, 0x45 >> 1, 0xFE >> 1]


def test_the_device_sends_zeros_after_its_message():
    config = SpiConfig(500_000, 1)
    words = spi.decode(exchange(config, [0] * 5, [0x41, 0x42]), config)
    assert [w.somi for w in words] == [0x41, 0x42, 0, 0, 0]


def test_a_line_that_never_moves_reads_as_zeros(rng):
    """Random words came out of the noise of SIMO before the flat line test was added to the threshold."""
    config = SpiConfig(500_000, 1)
    capture = exchange(config, [0] * 200, [0x4B] * 200, noise=0.1, rng=rng)
    assert {w.simo for w in spi.decode(capture, config)} == {0}
    assert {w.simo for w in spi.decode(capture, config, threshold=LOGIC)} == {0}


def test_a_capture_that_starts_inside_a_word_is_read_from_its_end():
    config = SpiConfig(500_000, 1)
    capture = exchange(config, [0x12, 0x34, 0x56], [0, 0, 0])
    assert [w.simo for w in spi.decode(capture.cut(5e-6, capture.duration), config)] == [0x34, 0x56]


def test_words_without_a_chip_select():
    config = SpiConfig(500_000, 3)
    names = {"CLK": "CLK", "SIMO": "SIMO"}
    assert [w.simo for w in spi.decode(exchange(config, WORDS, []), config, names)] == WORDS


def test_clock_rate_is_measured():
    assert spi.detect_rate(exchange(SpiConfig(400_000, 2), WORDS, [])) == pytest.approx(400_000, rel=0.02)
    with pytest.raises(ValueError, match="too few"):
        spi.detect_rate(Capture(1e6, {"CLK": np.zeros(100)}))


def test_wrong_settings():
    for wrong in ({"rate": 0}, {"mode": 4}, {"bits": 0}):
        with pytest.raises(ValueError, match="must be|has modes|has 1 to 32"):
            SpiConfig(**wrong)
    with pytest.raises(ValueError, match="does not fit"):
        spi.word_bits(256, SpiConfig())
    assert [c.mode for c in spi.modes(SpiConfig())] == [0, 1, 2, 3]
