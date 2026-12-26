"""Lines and captures: exact edges, joining, cutting, and the shape of an RC edge."""

import math

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from buslock.wave import Capture, Line


def test_bits_become_toggles():
    line = Line.from_bits([1, 0, 0, 1, 1], 0.5)
    assert line.start == 1
    assert line.toggles.tolist() == [0.5, 1.5]
    assert line.length == 2.5
    assert line.end == 1
    assert line.edges() == [(0.5, 0), (1.5, 1)]


@given(st.lists(st.integers(0, 1), min_size=1, max_size=60), st.lists(st.integers(0, 1), min_size=1, max_size=60))
def test_joined_lines_have_the_bits_of_both(first, second):
    line = Line.join([Line.from_bits(first, 1.0), Line.from_bits(second, 1.0)])
    middles = np.arange(len(first) + len(second)) + 0.5
    assert line.at(middles).tolist() == first + second
    assert np.all(np.diff(line.toggles) > 0)


def test_cut_keeps_the_level_at_its_beginning():
    line = Line.from_bits([1, 0, 1, 0], 1.0)
    part = line.cut(1.5, 3.5)
    assert part.start == 0
    assert part.toggles.tolist() == [0.5, 1.5]
    assert part.length == 2.0


def test_rc_edge_reaches_63_percent_after_one_time_constant():
    line = Line.join([Line.constant(0, 1e-3), Line.constant(1, 9e-3)])
    volts = line.volts(1e6, 0.0, 3.3, tau=1e-3)
    assert volts[999] == pytest.approx(0.0, abs=1e-6)
    assert volts[2000] == pytest.approx(3.3 * (1 - math.exp(-1)), rel=1e-3)
    assert volts[-1] == pytest.approx(3.3, rel=1e-3)


def test_short_pulse_does_not_reach_the_supply():
    line = Line.join([Line.constant(0, 1e-3), Line.constant(1, 1e-3), Line.constant(0, 1e-3)])
    volts = line.volts(1e6, 0.0, 3.3, tau=1e-3)
    assert volts.max() == pytest.approx(3.3 * (1 - math.exp(-1)), rel=2e-3)


def test_jitter_keeps_the_order_of_the_edges(rng):
    line = Line.from_bits([0, 1] * 200, 1.0).jittered(2.0, rng)
    assert np.all(np.diff(line.toggles) >= 0)
    assert line.toggles.min() >= 0
    assert line.toggles.max() <= line.length


def test_a_slower_clock_stretches_everything():
    line = Line.from_bits([1, 0, 1], 1.0).stretched(1.1)
    assert line.toggles == pytest.approx([1.1, 2.2])
    assert line.length == pytest.approx(3.3)


def test_capture_checks_its_channels():
    with pytest.raises(ValueError, match="same number"):
        Capture(1e3, {"A": np.zeros(3), "B": np.zeros(4)})
    with pytest.raises(ValueError, match="positive"):
        Capture(0, {"A": np.zeros(3)})


def test_cut_of_a_capture_remembers_its_time():
    capture = Capture(1e3, {"A": np.arange(100.0)}, start=2.0)
    part = capture.cut(0.010, 0.020)
    assert part.samples == 10
    assert part["A"][0] == 10
    assert part.start == pytest.approx(2.010)


def test_noise_has_the_requested_size(rng):
    capture = Capture(1e6, {"A": np.zeros(200_000)})
    assert capture.noisy(0.25, rng)["A"].std() == pytest.approx(0.25, rel=0.02)
    assert capture.noisy(0.0, rng) is capture


def test_nothing_to_join_or_to_send():
    with pytest.raises(ValueError, match="join"):
        Line.join([])
    with pytest.raises(ValueError, match="at least one"):
        Line.from_bits([], 1.0)
