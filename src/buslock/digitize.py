"""From volts to edges and bits: thresholds with hysteresis, edge times between samples, levels averaged over a bit."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Threshold:
    """Two thresholds. A line becomes high above ``high``, low below ``low`` and keeps its state in between."""

    low: float
    high: float

    @property
    def mid(self) -> float:
        """Middle between both thresholds, used to judge an averaged bit."""
        return (self.low + self.high) / 2


LOGIC = Threshold(0.8, 2.0)
"""Input levels of 3.3 V logic: below 0.8 V low, above 2.0 V high."""

FLAT_RATIO, FLAT_SWING = 3.0, 0.3


def two_levels(volts: np.ndarray, rounds: int = 8) -> tuple[float, float]:
    """The low and the high level of a line, found as the means of two groups of samples."""
    low, high = float(np.min(volts)), float(np.max(volts))
    for _ in range(rounds):
        upper = volts > (low + high) / 2
        count = int(np.count_nonzero(upper))
        if count in (0, len(volts)):
            break
        low, high = float(np.mean(volts[~upper])), float(np.mean(volts[upper]))
    return low, high


def auto_threshold(volts: np.ndarray, hysteresis: float = 0.3) -> Threshold:
    """Thresholds around the middle of the swing. ``hysteresis`` is the distance between them as a part of the swing.

    A line that never moves has no two levels, only noise. Splitting Gaussian noise in the middle gives two groups whose
    means are 2.65 of their own deviations apart, so anything below 3 is a flat line. Its threshold cannot be crossed.
    """
    low, high = two_levels(volts)
    mid = (low + high) / 2
    upper = volts > mid
    spread = float(np.sqrt((np.sum((volts[upper] - high) ** 2) + np.sum((volts[~upper] - low) ** 2)) / len(volts)))
    if high - low < max(FLAT_RATIO * spread, FLAT_SWING):
        never = float("-inf") if float(np.mean(volts)) > 0.5 else float("inf")
        return Threshold(never, never)
    half = (high - low) * hysteresis / 2
    return Threshold(mid - half, mid + half)


def smooth(volts: np.ndarray, width: int) -> np.ndarray:
    """Centred moving average over ``width`` samples, made odd so that edges stay where they are."""
    width = int(width) | 1
    if width <= 1 or width > len(volts):
        return volts
    padded = np.concatenate([np.full(width // 2, volts[0]), volts, np.full(width // 2, volts[-1])])
    total = np.concatenate([[0.0], np.cumsum(padded, dtype=float)])
    return (total[width:] - total[:-width]) / width


def schmitt(volts: np.ndarray, threshold: Threshold) -> np.ndarray:
    """Logic state of every sample after a trigger with hysteresis."""
    sure = np.zeros(len(volts), dtype=np.int8)
    sure[volts > threshold.high] = 1
    sure[volts < threshold.low] = -1
    if sure[0] == 0:
        sure[0] = 1 if volts[0] > threshold.mid else -1
    last = np.maximum.accumulate(np.where(sure != 0, np.arange(len(sure)), 0))
    return sure[last] > 0


@dataclass(frozen=True)
class Edges:
    """Edges of one line: the moments and the level after each of them."""

    first: int
    times: np.ndarray
    levels: np.ndarray

    @property
    def falling(self) -> np.ndarray:
        """Times of the falling edges."""
        return self.times[self.levels == 0]

    @property
    def rising(self) -> np.ndarray:
        """Times of the rising edges."""
        return self.times[self.levels == 1]


def find_edges(volts: np.ndarray, rate: float, threshold: Threshold) -> Edges:
    """Edges with a time between two samples.

    The trigger with hysteresis decides whether there is an edge. Its time is the last moment before that at which the
    line crossed the middle level, so slow edges are not late and hysteresis does not change the width of a pulse.
    """
    state = schmitt(volts, threshold)
    at = np.flatnonzero(state[1:] != state[:-1]) + 1
    up = state[at]
    if len(at) == 0:
        return Edges(int(state[0]), np.empty(0), np.empty(0, np.int8))
    above = volts > threshold.mid
    crossing = np.flatnonzero(above[1:] != above[:-1]) + 1
    cross = np.empty(len(at), dtype=int)
    for direction in (True, False):
        same = crossing[above[crossing] == direction]
        chosen = up == direction
        cross[chosen] = same[np.searchsorted(same, at[chosen], side="right") - 1]
    before, after = volts[cross - 1].astype(float), volts[cross].astype(float)
    return Edges(int(state[0]), (cross - 1 + (threshold.mid - before) / (after - before)) / rate, up.astype(np.int8))


class Integrator:
    """Mean voltage between any two moments, also when they fall between samples."""

    def __init__(self, volts: np.ndarray, rate: float) -> None:
        self._rate = rate
        self._volts = volts
        self._total = np.concatenate([[0.0], np.cumsum(volts, dtype=float)])

    def _area(self, time: float) -> float:
        x = min(max(time * self._rate + 0.5, 0.0), float(len(self._volts)))
        whole = int(x)
        rest = x - whole
        return float(self._total[whole] + (rest * self._volts[whole] if rest > 0 else 0.0))

    def mean(self, begin: float, end: float) -> float:
        """Mean over the window; every sample stands for one sample period centred on it."""
        x0 = min(max(begin * self._rate + 0.5, 0.0), float(len(self._volts)))
        x1 = min(max(end * self._rate + 0.5, 0.0), float(len(self._volts)))
        if x1 - x0 < 1e-9:
            return float(self._volts[min(int(x0), len(self._volts) - 1)])
        return (self._area(end) - self._area(begin)) / (x1 - x0)
