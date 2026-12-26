"""SPI: the controller that makes the clock, the peripheral that answers to it, and a decoder for captured lines."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from buslock.digitize import LOGIC, Edges, Integrator, Threshold, auto_threshold, find_edges, smooth
from buslock.wave import Capture, Line


@dataclass(frozen=True)
class SpiConfig:
    """Clock rate, mode 0 to 3 (CPOL * 2 + CPHA), word length and bit order. Chip select is active low."""

    rate: float = 500_000.0
    mode: int = 0
    bits: int = 8
    msb_first: bool = True

    def __post_init__(self) -> None:
        if self.rate <= 0:
            raise ValueError("the clock rate must be positive")
        if self.mode not in (0, 1, 2, 3):
            raise ValueError(f"SPI has modes 0 to 3, not {self.mode}")
        if not 1 <= self.bits <= 32:
            raise ValueError("a word has 1 to 32 bits")

    def __str__(self) -> str:
        return f"{self.rate / 1000:g} kbit/s mode {self.mode} {self.bits} bit"

    @property
    def cpol(self) -> int:
        """Level of the clock between two words."""
        return self.mode >> 1

    @property
    def cpha(self) -> int:
        """0: data is read on the first edge of a clock pulse. 1: on the second."""
        return self.mode & 1

    @property
    def sample_level(self) -> int:
        """Level of the clock right after the edge on which data is read."""
        return 1 ^ self.cpol ^ self.cpha

    @property
    def bit_time(self) -> float:
        """Seconds per bit."""
        return 1.0 / self.rate


def word_bits(value: int, config: SpiConfig) -> list[int]:
    """Bits of a word in the order they are sent."""
    if not 0 <= value < 1 << config.bits:
        raise ValueError(f"{value} does not fit into {config.bits} bits")
    bits = [(value >> i) & 1 for i in range(config.bits)]
    return bits[::-1] if config.msb_first else bits


def _word(bits: Sequence[int], config: SpiConfig) -> int:
    ordered = reversed(bits) if config.msb_first else bits
    return sum(b << i for i, b in enumerate(ordered))


def controller(words: Sequence[int], config: SpiConfig, gap: float = 1.0) -> dict[str, Line]:
    """Lines CS, CLK and SIMO for some words. ``gap`` is the pause around a word in bit times, with CS high in it.

    Data changes half a bit before the edge on which it is read. With CPHA 0 the first bit is out when CS goes low, with
    CPHA 1 it comes with the first clock edge.
    """
    bit = config.bit_time
    cs, clock, data = (
        [Line.constant(1, gap * bit)],
        [Line.constant(config.cpol, gap * bit)],
        [Line.constant(0, gap * bit)],
    )
    pulse = [config.cpol, 1 - config.cpol] if config.cpha == 0 else [1 - config.cpol, config.cpol]
    for value in words:
        bits = word_bits(value, config)
        cs += [Line.constant(0, (config.bits + 1) * bit), Line.constant(1, gap * bit)]
        clock += [Line.constant(config.cpol, bit / 2), Line.from_bits(pulse * config.bits, bit / 2)]
        clock += [Line.constant(config.cpol, (gap + 0.5) * bit)]
        before = bits[0] if config.cpha == 0 else data[-1].end
        data += [Line.constant(before, bit / 2), Line.from_bits(bits, bit), Line.constant(bits[-1], (gap + 0.5) * bit)]
    return {"CS": Line.join(cs), "CLK": Line.join(clock), "SIMO": Line.join(data)}


def _edges(volts: np.ndarray, rate: float, config: SpiConfig, threshold: Threshold | None = None) -> Edges:
    """Edges of the clock or of the chip select, after a filter of a seventh of a bit against noise."""
    return find_edges(smooth(volts, int(rate * config.bit_time * 0.15)), rate, threshold or auto_threshold(volts))


def _selected(cs: Edges, duration: float) -> list[tuple[float, float]]:
    """Time spans with the chip select low."""
    spans, begin = [], 0.0 if cs.first == 0 else None
    for time, level in zip(cs.times, cs.levels, strict=True):
        if level == 0:
            begin = float(time)
        elif begin is not None:
            spans.append((begin, float(time)))
            begin = None
    if begin is not None:
        spans.append((begin, duration))
    return spans


def peripheral(capture: Capture, words: Sequence[int], config: SpiConfig, delay: float = 0.0) -> Line:
    """SOMI line of a device that follows the clock it really gets on its pins.

    With CPHA 0 the first bit is out as soon as the chip is selected, with CPHA 1 on the first clock edge. The next bits
    follow the edges on which data is not read. ``words`` run out into zeros. A word is counted when all its bits were
    clocked, a broken word is sent again, and between words the line stays low.
    """
    queue = [b for w in words for b in word_bits(w, config)]
    clock = _edges(capture["CLK"], capture.rate, config, LOGIC)
    selected = _selected(_edges(capture["CS"], capture.rate, config, LOGIC), capture.duration)
    toggles: list[float] = []
    level, position = 0, 0

    def drive(value: int, time: float) -> None:
        nonlocal level
        if value != level:
            toggles.append(time)
            level = value

    for begin, end in selected:
        inside = (clock.times >= begin) & (clock.times < end)
        sent = 0
        if config.cpha == 0:
            drive(queue[position] if position < len(queue) else 0, begin + delay)
            sent = 1
        for time, after in zip(clock.times[inside], clock.levels[inside], strict=True):
            if after == config.sample_level:
                continue
            index = position + sent
            drive(queue[index] if index < len(queue) else 0, float(time) + delay)
            sent += 1
        reads = int(np.count_nonzero(clock.levels[inside] == config.sample_level))
        position += reads // config.bits * config.bits
        drive(0, end + delay)
    kept = np.array([t for t in toggles if t < capture.duration])
    return Line(0, kept, capture.duration)


@dataclass(frozen=True)
class SpiWord:
    """One word with its place on the time axis and the moments at which its bits were read."""

    start: float
    end: float
    simo: int
    somi: int
    reads: tuple[float, ...]


def decode(
    capture: Capture, config: SpiConfig, names: dict[str, str] | None = None, threshold: Threshold | None = None
) -> list[SpiWord]:
    """Words on the bus. ``names`` maps CS, CLK, SIMO and SOMI to channels, CS and one data line may be missing."""
    names = names or {n: n for n in ("CS", "CLK", "SIMO", "SOMI") if n in capture.channels}

    def limits(name: str) -> Threshold:
        return threshold or auto_threshold(capture[names[name]])

    clock = _edges(capture[names["CLK"]], capture.rate, config, threshold)
    if "CS" in names:
        spans = _selected(_edges(capture[names["CS"]], capture.rate, config, threshold), capture.duration)
    else:
        spans = [(0.0, capture.duration)]
    lines = {n: (Integrator(capture[names[n]], capture.rate), limits(n).mid) for n in ("SIMO", "SOMI") if n in names}
    reads = clock.times[clock.levels == config.sample_level]
    window = 0.1 * config.bit_time
    words = []
    for begin, end in spans:
        moments = reads[(reads >= begin) & (reads <= end)]
        # A capture that starts inside a word: only its end is known, so the words are counted back from there.
        skip = len(moments) % config.bits if begin == 0.0 and "CS" in names else 0
        for i in range(skip, len(moments) - config.bits + 1, config.bits):
            group = tuple(float(t) for t in moments[i : i + config.bits])
            values = {}
            for name, (level, mid) in lines.items():
                values[name] = _word([int(level.mean(t - window, t) > mid) for t in group], config)
            words.append(SpiWord(group[0], group[-1], values.get("SIMO", 0), values.get("SOMI", 0), group))
    return words


def detect_rate(capture: Capture, clock: str = "CLK") -> float:
    """Clock rate from the median distance between two edges of the same kind."""
    edges = find_edges(capture[clock], capture.rate, auto_threshold(capture[clock]))
    if len(edges.rising) < 3:
        raise ValueError("too few clock edges to measure the rate")
    return 1.0 / float(np.median(np.diff(edges.rising)))


def modes(config: SpiConfig) -> list[SpiConfig]:
    """The same settings in all four modes."""
    return [replace(config, mode=m) for m in range(4)]
