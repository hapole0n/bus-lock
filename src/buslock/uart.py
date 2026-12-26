"""UART: characters to waveforms and back, with parity, framing and automatic detection of speed and format."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

import numpy as np

from buslock.digitize import Integrator, Threshold, auto_threshold, find_edges, smooth
from buslock.wave import Line

PARITIES = ("none", "even", "odd")
STANDARD_BAUDS = (300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 38400, 57600, 115200, 230400, 460800, 921600)


@dataclass(frozen=True)
class UartConfig:
    """Speed and character format, for example 9600 8E1."""

    baud: float = 9600.0
    data_bits: int = 8
    parity: str = "none"
    stop_bits: int = 1

    def __post_init__(self) -> None:
        if self.baud <= 0:
            raise ValueError("the baud rate must be positive")
        if self.parity not in PARITIES:
            raise ValueError(f"parity must be one of {', '.join(PARITIES)}, not {self.parity!r}")
        if not 5 <= self.data_bits <= 9 or self.stop_bits not in (1, 2):
            raise ValueError("a character has 5 to 9 data bits and 1 or 2 stop bits")

    @classmethod
    def parse(cls, text: str) -> UartConfig:
        """Reads the usual notation: ``9600 8E1``, ``115200,8N1`` or ``19200``."""
        found = re.fullmatch(r"\s*(\d+)(?:[\s,]+([5-9])([NEOneo])([12]))?\s*", text)
        if not found:
            raise ValueError(f"cannot read {text!r}, expected something like '9600 8E1'")
        baud, data, parity, stop = found.groups()
        if data is None:
            return cls(float(baud))
        kind = {"N": "none", "E": "even", "O": "odd"}[parity.upper()]
        return cls(float(baud), int(data), kind, int(stop))

    def __str__(self) -> str:
        return f"{self.baud:g} {self.data_bits}{self.parity[0].upper()}{self.stop_bits}"

    @property
    def bit_time(self) -> float:
        """Seconds per bit."""
        return 1.0 / self.baud

    @property
    def char_bits(self) -> int:
        """Bits on the wire per character: start, data, parity and stop."""
        return 1 + self.data_bits + (self.parity != "none") + self.stop_bits

    @property
    def char_time(self) -> float:
        """Seconds per character."""
        return self.char_bits * self.bit_time


def parity_bit(value: int, parity: str) -> int:
    """The bit that makes the number of ones even or odd."""
    return (value.bit_count() + (parity == "odd")) & 1


def char_bits(value: int, config: UartConfig) -> list[int]:
    """All bits of one character in the order they are sent: start, data from the lowest bit, parity, stop."""
    if not 0 <= value < 1 << config.data_bits:
        raise ValueError(f"{value} does not fit into {config.data_bits} data bits")
    bits = [0] + [(value >> i) & 1 for i in range(config.data_bits)]
    if config.parity != "none":
        bits.append(parity_bit(value, config.parity))
    return bits + [1] * config.stop_bits


def encode(data: Iterable[int], config: UartConfig, gap: float = 0.0) -> Line:
    """Characters one after another. ``gap`` is the idle time in seconds after each of them."""
    parts = []
    for value in data:
        parts.append(Line.from_bits(char_bits(value, config), config.bit_time))
        if gap > 0:
            parts.append(Line.constant(1, gap))
    return Line.join(parts) if parts else Line.constant(1, 0.0)


@dataclass(frozen=True)
class UartChar:
    """One received character with its place on the time axis."""

    start: float
    end: float
    value: int
    parity_ok: bool = True
    framing_ok: bool = True

    @property
    def ok(self) -> bool:
        """No parity and no framing error."""
        return self.parity_ok and self.framing_ok


def decode(volts: np.ndarray, rate: float, config: UartConfig, threshold: Threshold | None = None) -> list[UartChar]:
    """Characters found in the samples of an idle-high line.

    Every falling edge on an idle line may be a start bit. From there the level of each bit is the mean of the samples
    in the middle half of the bit, so a spike shorter than a quarter of a bit does not change it.
    """
    bit = config.bit_time
    if len(volts) < 2:
        return []
    threshold = threshold or auto_threshold(volts)
    edges = find_edges(smooth(volts, int(rate * bit * 0.2)), rate, threshold)
    falling, rising, level = edges.falling, edges.rising, Integrator(volts, rate)
    duration = len(volts) / rate
    last = config.char_bits - config.stop_bits

    def bit_at(begin: float, index: int) -> int:
        return int(level.mean(begin + (index + 0.25) * bit, begin + (index + 0.75) * bit) > threshold.mid)

    found: list[UartChar] = []
    i = 0
    while i < len(falling):
        begin = float(falling[i])
        if begin + (last + 0.5) * bit > duration:
            break
        if bit_at(begin, 0):
            i += 1
            continue
        data = [bit_at(begin, k) for k in range(1, 1 + config.data_bits)]
        value = sum(b << n for n, b in enumerate(data))
        parity_ok = config.parity == "none" or bit_at(begin, 1 + config.data_bits) == parity_bit(value, config.parity)
        framing_ok = bool(bit_at(begin, last))
        end = begin + config.char_time
        found.append(UartChar(begin, end, value, parity_ok, framing_ok))
        free = begin + (last + 0.5) * bit
        if not framing_ok:
            up = np.searchsorted(rising, free)
            if up == len(rising):
                break
            free = float(rising[up])
        i = int(np.searchsorted(falling, free, side="right"))
    return found


def to_bytes(chars: Iterable[UartChar]) -> bytes:
    """Values of the characters that arrived without an error."""
    return bytes(c.value & 0xFF for c in chars if c.ok)


@dataclass(frozen=True)
class BaudGuess:
    """Result of the speed detection."""

    baud: float
    measured: float
    residual: float
    pulses: int


def detect_baud(volts: np.ndarray, rate: float, snap: float = 0.03) -> BaudGuess:
    """Speed of an unknown line from the widths of its pulses.

    Every pulse inside a character is a whole number of bits long. The shortest group of pulses gives the first
    estimate, a least squares fit over all pulses refines it. A result closer than ``snap`` to a standard speed becomes
    that speed.
    """
    threshold = auto_threshold(volts)
    edges = find_edges(volts, rate, threshold).times
    widths = np.diff(edges)
    if len(widths) < 4:
        raise ValueError("too few edges to measure the speed")
    # A noisy line has extra edges close to each other: smooth and look again until the shortest pulse is a whole bit.
    window = 1
    while len(widths) >= 4 and _shortest(widths) * rate < 3 * window and window < 65:
        window = window * 2 + 1
        wider = np.diff(find_edges(smooth(volts, window), rate, threshold).times)
        if len(wider) < 4 or _shortest(wider) < 1.5 * _shortest(widths):
            break
        widths = wider
    unit = _shortest(widths)
    inside = widths[widths < 10.5 * unit]
    for _ in range(6):
        counts = np.maximum(1, np.round(inside / unit))
        unit = float(np.sum(counts * inside) / np.sum(counts * counts))
    counts = np.maximum(1, np.round(inside / unit))
    residual = float(np.sqrt(np.mean((inside / unit - counts) ** 2)))
    measured = 1.0 / unit
    nearest = min(STANDARD_BAUDS, key=lambda b: abs(b - measured))
    baud = float(nearest) if abs(nearest - measured) <= snap * nearest else measured
    return BaudGuess(baud, measured, residual, len(inside))


def _shortest(widths: np.ndarray) -> float:
    """Median of the group of the shortest pulses, so that a single glitch does not decide."""
    ordered = np.sort(widths)
    for value in ordered:
        group = ordered[(ordered >= value) & (ordered < 1.45 * value)]
        if len(group) >= max(2, 0.05 * len(ordered)):
            return float(np.median(group))
    return float(ordered[0])


FORMATS: Sequence[UartConfig] = tuple(
    UartConfig(1.0, bits, parity) for bits, parity in ((8, "none"), (8, "even"), (8, "odd"), (7, "even"), (7, "odd"))
)


def detect(volts: np.ndarray, rate: float, formats: Sequence[UartConfig] = FORMATS) -> UartConfig:
    """Speed and character format: the format whose characters have the fewest errors, printable text breaks a tie."""
    guess = detect_baud(volts, rate)
    best, best_score = None, (-1.0, -1.0)
    for shape in formats:
        config = replace(shape, baud=guess.baud)
        chars = decode(volts, rate, config)
        if not chars:
            continue
        good = sum(c.ok for c in chars) / len(chars)
        text = sum(c.ok and (32 <= c.value < 127 or c.value in (0, 9, 10, 13)) for c in chars) / len(chars)
        if (round(good, 3), text) > best_score:
            best, best_score = config, (round(good, 3), text)
    if best is None:
        raise ValueError("no characters found on the line")
    return best
