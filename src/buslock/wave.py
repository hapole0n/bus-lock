"""Waveforms: the ideal level of a wire, the volts it turns into and the samples a scope would take."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace

import numpy as np


@dataclass(frozen=True)
class Line:
    """Logic level of one wire over time: a start level and the moments at which it toggles.

    Times are in seconds and exact, no sampling is involved yet.
    """

    start: int
    toggles: np.ndarray
    length: float

    @classmethod
    def constant(cls, level: int, length: float) -> Line:
        """A wire that does not move."""
        return cls(int(level), np.empty(0), float(length))

    @classmethod
    def from_bits(cls, bits: Sequence[int], bit_time: float) -> Line:
        """Bits sent one after another, each ``bit_time`` seconds long."""
        values = np.asarray(bits, dtype=np.int8)
        if len(values) == 0:
            raise ValueError("a line needs at least one bit")
        changes = np.flatnonzero(np.diff(values)) + 1
        return cls(int(values[0]), changes * bit_time, len(values) * bit_time)

    @classmethod
    def join(cls, parts: Iterable[Line]) -> Line:
        """Lines placed one after another."""
        parts = list(parts)
        if not parts:
            raise ValueError("nothing to join")
        toggles, at, level = [], 0.0, parts[0].start
        for part in parts:
            if part.start != level:
                toggles.append(np.array([at]))
            toggles.append(part.toggles + at)
            at += part.length
            level = part.end
        return cls(parts[0].start, np.concatenate(toggles), at)

    @property
    def end(self) -> int:
        """Level after the last toggle."""
        return self.start ^ (len(self.toggles) & 1)

    def edges(self) -> list[tuple[float, int]]:
        """Every edge as (time, level after it)."""
        return [(float(t), self.start ^ ((i + 1) & 1)) for i, t in enumerate(self.toggles)]

    def at(self, times: np.ndarray | float) -> np.ndarray:
        """Level at the given times."""
        return (self.start + np.searchsorted(self.toggles, times, side="right")) & 1

    def cut(self, begin: float, end: float) -> Line:
        """The part between two moments, time counted from ``begin``."""
        inside = self.toggles[(self.toggles > begin) & (self.toggles < end)]
        return Line(int(self.at(begin)), inside - begin, end - begin)

    def stretched(self, factor: float) -> Line:
        """The same line sent by a clock that is ``factor`` times slower."""
        return Line(self.start, self.toggles * factor, self.length * factor)

    def jittered(self, sigma: float, rng: np.random.Generator) -> Line:
        """Edges moved by a random time, never past their neighbours."""
        if sigma <= 0 or len(self.toggles) == 0:
            return self
        moved = self.toggles + rng.normal(0.0, sigma, len(self.toggles))
        return replace(self, toggles=np.clip(np.maximum.accumulate(moved), 0.0, self.length))

    def volts(self, rate: float, low: float = 0.0, high: float = 3.3, tau: float = 0.0) -> np.ndarray:
        """Samples of the wire driven through a resistance into a capacitance with the time constant ``tau``."""
        times = np.arange(round(self.length * rate)) / rate
        part = np.searchsorted(self.toggles, times, side="right")
        target = np.where((self.start + np.arange(len(self.toggles) + 1)) & 1, high, low).astype(float)
        if tau <= 0:
            return target[part].astype(np.float32)
        begins = np.concatenate([[0.0], self.toggles])
        ends = np.concatenate([self.toggles, [self.length]])
        first = np.empty(len(target))
        level = target[0]
        for i, (goal, t0, t1) in enumerate(zip(target, begins, ends, strict=True)):
            first[i] = level
            level = goal + (level - goal) * math.exp(-(t1 - t0) / tau)
        fade = np.exp(-(times - begins[part]) / tau)
        return (target[part] + (first[part] - target[part]) * fade).astype(np.float32)


@dataclass(frozen=True)
class Capture:
    """Samples of several wires taken at the same moments, as from an oscilloscope."""

    rate: float
    channels: Mapping[str, np.ndarray]
    start: float = 0.0

    def __post_init__(self) -> None:
        if self.rate <= 0:
            raise ValueError("the sample rate must be positive")
        if len({len(v) for v in self.channels.values()}) != 1:
            raise ValueError("all channels of a capture need the same number of samples")

    def __getitem__(self, name: str) -> np.ndarray:
        return self.channels[name]

    @property
    def samples(self) -> int:
        """Samples in one channel."""
        return len(next(iter(self.channels.values())))

    @property
    def duration(self) -> float:
        """Length in seconds."""
        return self.samples / self.rate

    @property
    def times(self) -> np.ndarray:
        """Time of every sample, counted from the first one."""
        return np.arange(self.samples) / self.rate

    def cut(self, begin: float, end: float) -> Capture:
        """The samples between two moments counted from the first sample."""
        a, b = max(0, round(begin * self.rate)), min(self.samples, round(end * self.rate))
        return Capture(self.rate, {k: v[a:b] for k, v in self.channels.items()}, self.start + a / self.rate)

    def noisy(self, sigma: float, rng: np.random.Generator) -> Capture:
        """The same samples with Gaussian noise of ``sigma`` volts RMS."""
        if sigma <= 0:
            return self
        channels = {k: (v + rng.normal(0.0, sigma, len(v))).astype(np.float32) for k, v in self.channels.items()}
        return replace(self, channels=channels)
