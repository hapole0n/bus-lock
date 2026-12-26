"""Thresholds, edge times and averages."""

import math

import numpy as np
import pytest

from buslock.digitize import LOGIC, Integrator, Threshold, auto_threshold, find_edges, schmitt, smooth, two_levels
from buslock.wave import Line


def test_hysteresis_keeps_the_state_between_the_thresholds():
    volts = np.array([0.0, 1.5, 2.5, 1.5, 1.0, 0.5, 1.5])
    assert schmitt(volts, Threshold(0.8, 2.0)).tolist() == [False, False, True, True, True, False, False]


def test_noise_smaller_than_the_hysteresis_adds_no_edges(rng):
    line = Line.from_bits([1, 0, 1, 1, 0, 0, 1, 0], 1e-3)
    volts = line.volts(1e6, tau=1e-4) + rng.normal(0, 0.1, 8000)
    assert len(find_edges(volts, 1e6, LOGIC).times) == len(line.toggles)


@pytest.mark.parametrize("shift", [0.0, 0.21, 0.5, 0.83])
def test_edge_times_are_much_better_than_one_sample(shift):
    rate, tau, width = 1e6, 3e-6, 50.4e-6
    at = (100 + shift) / rate
    volts = Line(0, np.array([at, at + width]), 300 / rate).volts(rate, tau=tau)

    middle = find_edges(volts, rate, Threshold(1.15, 2.15))
    assert middle.times[0] == pytest.approx(at + tau * math.log(2), abs=0.05e-6)
    assert middle.times[1] - middle.times[0] == pytest.approx(width, abs=0.05e-6)

    # At 1.4 V, the middle of the logic levels, a rising edge is early and a falling one late by a known time.
    logic = find_edges(volts, rate, LOGIC)
    late = tau * (math.log(3.3 / 1.4) - math.log(3.3 / 1.9))
    assert logic.times[1] - logic.times[0] == pytest.approx(width + late, abs=0.05e-6)


def test_hysteresis_does_not_move_an_edge():
    volts = Line(0, np.array([100e-6, 150e-6]), 300e-6).volts(1e6, tau=4e-6)
    narrow, wide = Threshold(1.6, 1.7), Threshold(0.6, 2.7)
    assert find_edges(volts, 1e6, narrow).times == pytest.approx(find_edges(volts, 1e6, wide).times, abs=1e-12)


def test_edges_of_a_logic_capture_lie_between_the_samples():
    edges = find_edges(np.array([0, 0, 1, 1, 0, 0]), 1.0, auto_threshold(np.array([0, 0, 1, 1, 0, 0])))
    assert edges.times.tolist() == [1.5, 3.5]
    assert edges.levels.tolist() == [1, 0]


@pytest.mark.parametrize("level", [0.0, 3.3])
@pytest.mark.parametrize("sigma", [0.05, 0.3, 0.8])
def test_a_line_that_never_moves_has_no_edges(rng, level, sigma):
    """The first version split the noise of such a line into two levels and read random words from it."""
    volts = level + rng.normal(0, sigma, 50_000)
    threshold = auto_threshold(volts)
    assert len(find_edges(volts, 1e6, threshold).times) == 0
    assert schmitt(volts, threshold).all() == (level > 1)


def test_levels_are_found_when_the_line_is_nearly_always_high(rng):
    volts = np.where(np.arange(100_000) % 1000 < 5, 0.0, 3.3) + rng.normal(0, 0.05, 100_000)
    low, high = two_levels(volts)
    assert low == pytest.approx(0.0, abs=0.05)
    assert high == pytest.approx(3.3, abs=0.05)


def test_mean_between_samples():
    level = Integrator(np.array([0.0, 0.0, 1.0, 1.0]), 1.0)
    assert level.mean(-0.5, 3.5) == pytest.approx(0.5)
    assert level.mean(1.0, 2.0) == pytest.approx(0.5)
    assert level.mean(1.5, 3.5) == pytest.approx(1.0)
    assert level.mean(2.0, 2.0) == 1.0


def test_smoothing_does_not_move_an_edge():
    volts = np.concatenate([np.zeros(50), np.ones(50)])
    for width in (1, 4, 9):
        edges = find_edges(smooth(volts, width), 1.0, Threshold(0.35, 0.65))
        assert edges.times.tolist() == pytest.approx([49.5])


def test_smoothing_wider_than_the_capture_changes_nothing():
    volts = np.array([0.0, 1.0, 0.0])
    assert smooth(volts, 9) is volts
