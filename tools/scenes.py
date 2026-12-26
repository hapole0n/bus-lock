"""Cuts the samples of a real solve into scenes: which channels to draw, what stands under them, what is read when."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise

import numpy as np

from buslock import can, modbus, spi, uart
from buslock.bench import Bench, Wiring
from buslock.config import load
from buslock.digitize import LOGIC, find_edges
from buslock.messages import printable
from buslock.solver import Solver, Step
from buslock.wave import Capture

Color = tuple[int, int, int]

BLACK, WHITE, GOLD, GREEN = (0, 0, 0), (255, 255, 255), (242, 178, 51), (46, 230, 110)
CYAN, PINK, RED, CELL = (95, 208, 255), (255, 157, 181), (208, 32, 32), (12, 48, 58)
STEEL, INDIGO, SEA, VIOLET = (150, 158, 160), (70, 110, 220), (0, 150, 146), (160, 96, 200)
FIELD_COLORS = {
    "SOF": STEEL, "ID": INDIGO, "RTR": SEA, "IDE": SEA, "R0": SEA, "DLC": SEA, "DATA": GOLD, "CRC": VIOLET,
    "CRC_DEL": STEEL, "ACK": GREEN, "ACK_DEL": STEEL, "EOF": STEEL,
}  # fmt: skip
WIRES = {"CS": PINK, "CLK": GOLD, "SIMO": CYAN, "SOMI": GREEN}
CANH, CANL = (255, 104, 88), (255, 214, 70)
"""The colours of the two CAN wires on the photo."""
DIVISIONS = 10


@dataclass(frozen=True)
class Mark:
    """A box under the waveform."""

    begin: float
    end: float
    text: str = ""
    fill: Color = CELL
    ink: Color = WHITE


@dataclass(frozen=True)
class Trace:
    """One channel with the voltages at the bottom and at the top of its strip."""

    channel: str
    color: Color
    low: float = -0.6
    high: float = 3.9
    slot: int = 0


@dataclass(frozen=True)
class Scene:
    """A piece of a capture. ``begin`` and ``end`` are the times at the right border of the first and the last view."""

    level: int
    title: str
    capture: Capture
    traces: Sequence[Trace]
    marks: Sequence[Mark]
    per_division: float
    begin: float
    end: float
    text: str = ""
    letters: Sequence[float] = field(default_factory=tuple)
    answer: bool = False
    """True for CAN frames that the lock sends."""
    bit: float = 0.0
    """Seconds per bit, 0 for the speeds of the built-in lock."""

    @property
    def span(self) -> float:
        """Seconds from the left border of the screen to the right one."""
        return self.per_division * DIVISIONS

    @property
    def slots(self) -> int:
        """Strips one above the other."""
        return 1 + max(trace.slot for trace in self.traces)

    def heard(self, now: float) -> str:
        """The text up to the letters that are complete."""
        return self.text[: bisect_right(self.letters, now)] if self.letters else self.text

    def now(self, part: float) -> float:
        """The time at the right border when ``part`` of the scene is over."""
        return self.begin + part * (self.end - self.begin)


def padded(capture: Capture, seconds: float) -> Capture:
    """The capture with quiet samples before and after it, so that a view can reach over its ends."""
    rng, count = np.random.default_rng(0), int(seconds * capture.rate)
    channels = {}
    for name, volts in capture.channels.items():
        noise = 1.05 * np.median(np.abs(np.diff(volts)))  # the median does not see the edges
        before, after = (np.mean(part) + rng.normal(0, noise, count) for part in (volts[:5], volts[-5:]))
        channels[name] = np.concatenate([before, volts, after]).astype(np.float32)
    return Capture(capture.rate, channels, capture.start)


def pulses(capture: Capture, channel: str, line: uart.UartConfig) -> list[Mark]:
    """The time between two edges in bits: the only thing the speed detection looks at."""
    times = find_edges(capture[channel], capture.rate, LOGIC).times
    widths = [(a, b, (b - a) / line.bit_time) for a, b in pairwise(times)]
    return [Mark(a, b, f"{bits:.0f}") for a, b, bits in widths if bits < line.char_bits]


def characters(chars: Sequence[uart.UartChar], key: range = range(0)) -> list[Mark]:
    """One box per character, gold for the ones that matter."""
    return [
        Mark(c.start, c.end, f"{c.value:02X}", *((GOLD, BLACK) if i in key else (CELL, WHITE)))
        for i, c in enumerate(chars)
    ]


def words(found: Sequence[spi.SpiWord], line: spi.SpiConfig, key: range = range(0), side: str = "somi") -> list[Mark]:
    """One box per SPI word."""
    half = 0.4 * line.bit_time
    return [
        Mark(w.start - half, w.end + half, f"{getattr(w, side):02X}", *((GOLD, BLACK) if i in key else (CELL, WHITE)))
        for i, w in enumerate(found)
    ]


def fields(reading: can.CanReading, shift: float = 0.0) -> list[Mark]:
    """Boxes for the fields of a CAN frame, one for every data byte, and red ones for the stuffed bits."""
    groups: list[list] = []
    for bit in reading.bits:
        part = bit.index // 8 if bit.field == "DATA" else 0
        if groups and groups[-1][:2] == [bit.field, part]:
            groups[-1][3] = bit.end
        else:
            groups.append([bit.field, part, bit.start, bit.end])
    frame = reading.frame
    texts = {"ID": f"{frame.id:03X}", "DLC": str(frame.dlc), "CRC": f"CRC {reading.crc_received:04X}", "ACK": "A"}
    marks = []
    for name, part, begin, end in groups:
        text = f"{frame.data[part]:02X}" if name == "DATA" else texts.get(name, "")
        ink = WHITE if FIELD_COLORS[name] in (INDIGO, SEA, VIOLET) else BLACK
        marks.append(Mark(begin + shift, end + shift, text, FIELD_COLORS[name], ink))
    return marks + [Mark(b.start + shift, b.end + shift, "", RED) for b in reading.bits if b.stuff]


def solve(noise: float = 0.06, seed: int = 3) -> tuple[list[Step], Bench]:
    """The steps of the built-in lock."""
    bench = Bench(load(), Wiring(noise=noise), seed)
    return list(Solver(bench).steps()), bench


def _uart(step: Step, first: int, last: int, per_division: float, key: range = range(0), chars=None) -> Scene:
    line = step.settings
    channel = next(iter(step.capture.channels)) if len(step.capture.channels) == 1 else "LOCK"
    chars = step.decoded if chars is None else chars
    color = CYAN if channel == "BRIDGE" else GREEN
    name = "PC to lock" if channel == "BRIDGE" else "lock to PC"
    ends = [c.end for c in chars[first : last + 1]]
    return Scene(
        step.level, f"UART {line}, {name}", step.capture, [Trace(channel, color)], characters(chars, key),
        per_division, chars[first].end, ends[-1] + 0.3 * line.char_time, step.text, ends,
    )  # fmt: skip


def _spi(step: Step, first: int, last: int, per_division: float, key: range = range(0)) -> Scene:
    line, found = step.settings, step.decoded
    traces = [Trace(name, color, -0.8, 4.1, slot) for slot, (name, color) in enumerate(WIRES.items())]
    ends = [w.end for w in found[first : last + 1]]
    return Scene(
        step.level, "SPI 500 kbit/s, mode 1", step.capture, traces, words(found, line, key), per_division,
        found[first].end + line.bit_time, ends[-1] + 1.5 * line.bit_time, step.text, ends,
    )  # fmt: skip


def _can(step: Step, per_division: float, text: str = "") -> Scene:
    clock = step.settings
    (reading,) = can.decode(can.difference(step.capture), step.capture.rate, clock, can.DIFFERENTIAL)
    extra = DIVISIONS * per_division
    traces = [Trace("CANH", CANH, 1.0, 4.0), Trace("CANL", CANL, 1.0, 4.0)]
    middle = extra + (reading.start + reading.end) / 2 + extra / 2
    return Scene(
        step.level, "CAN 250 kbit/s", padded(step.capture, extra), traces, fields(reading, extra), per_division,
        middle, middle, text, answer=step.action == "read",
    )  # fmt: skip


def _find(steps: Sequence[Step], level: int, action: str) -> Step:
    return next(s for s in reversed(steps) if s.level == level and s.action == action)


def message(steps: Sequence[Step], level: int) -> str:
    """The whole text of a level. CAN brings it in pieces of eight letters."""
    if level != 3:
        return _find(steps, level, "read").text
    pieces = [r.frame.data for s in steps if s.level == 3 and s.action == "read" for r in s.decoded]
    return printable(b"".join(pieces).rstrip(b"\0"))


def key_scenes(steps: Sequence[Step]) -> list[Scene]:
    """Four short scenes, one per level: the moment in which the key, or the last text, goes over the wires."""
    read = _find(steps, 1, "read")
    at = bytes(c.value & 255 for c in read.decoded).index(b"KEY=")
    first = _uart(read, at, at + 16, 0.5e-3, range(at + 4, at + 6))
    first = replace(first, title="UART 9600 8E1", begin=first.letters[3])

    read = _find(steps, 2, "read")
    at = bytes(w.somi for w in read.decoded).index(b"KEY=", 8)
    second = _spi(read, at, at + 11, 5e-6, range(at + 4, at + 6))
    second = replace(second, begin=second.letters[2] + 2e-6)

    third = _can(_find(steps, 3, "key"), 20e-6, message(steps, 3))
    bit, middle = 4e-6, third.begin - third.span / 2
    length = max(m.end for m in third.marks) - min(m.begin for m in third.marks)
    third = replace(third, begin=middle - length / 2 + 12 * bit, end=middle + length / 2 + 2 * bit)
    return [first, second, third, replace(answer_scene(steps, 1e-3), title="Modbus RTU")]


def answer_scene(steps: Sequence[Step], per_division: float) -> Scene:
    """The answer of the Modbus slave: address, function, length, the registers, checksum."""
    read = _find(steps, 4, "read")
    chars = uart.decode(read.capture["LOCK"], read.capture.rate, read.settings, LOGIC)
    scene = _uart(read, 0, len(chars) - 1, per_division, range(3, len(chars) - 2), chars)
    ends = [c.end for c in chars[3 : 3 + len(read.text)]]
    return replace(scene, title=f"Modbus RTU {read.settings}, lock to PC", letters=ends)


def all_scenes(steps: Sequence[Step]) -> list[tuple[Step, Scene, str]]:
    """Every step as a scene, with the line that goes into the log."""
    found = []
    for step in steps:
        name, text = (step.level, step.action), step.text
        if name == (1, "detect"):
            line = step.settings
            marks = pulses(step.capture, "LOCK", line)
            scene = Scene(1, "UART, speed unknown", step.capture, [Trace("LOCK", GREEN)], marks, 0.5e-3, 6e-3, 24e-3)
        elif name == (1, "read"):
            at = bytes(c.value & 255 for c in step.decoded).index(b"KEY=")
            scene = _uart(step, at, at + len(text) - 1, 1e-3, range(at + 4, at + 6))
        elif name == (1, "key"):
            quiet = Capture(step.capture.rate, step.capture.channels, step.capture.start)
            chars = uart.decode(quiet["BRIDGE"], quiet.rate, step.settings, LOGIC)
            scene = _uart(step, 0, len(chars) - 1, 0.5e-3, range(1), chars)
            scene = _centred(replace(scene, text="", letters=()), chars[0].start, chars[-1].end)
        elif name == (2, "read"):
            at = bytes(w.somi for w in step.decoded).index(b"KEY=", 8)
            scene = _spi(step, at, at + len(text) - 1, 10e-6, range(at + 4, at + 6))
        elif name == (2, "key"):
            found_words = spi.decode(step.capture, step.settings, threshold=LOGIC)
            scene = _spi(replace(step, decoded=found_words), 0, 0, 5e-6)
            scene = replace(scene, text="", letters=(), marks=words(found_words, step.settings, range(1), "simo"))
            scene = _centred(scene, found_words[0].start, found_words[0].end)
        elif step.level == 3:
            scene = _can(step, 50e-6)
        elif name == (4, "ask"):
            chars = uart.decode(step.capture["BRIDGE"], step.capture.rate, step.settings, LOGIC)
            (request,) = modbus.split_frames(chars, step.settings)
            scene = Scene(4, f"Modbus RTU {step.settings}, PC to lock", step.capture, [Trace("BRIDGE", CYAN)],
                          characters(chars), 2e-3, 0, 0)  # fmt: skip
            scene = _centred(scene, request.start, request.end)
        else:
            scene = answer_scene(steps, 2e-3)
        found.append((step, scene, text))
    return found


def _centred(scene: Scene, first: float, last: float) -> Scene:
    """A view that stands still with the given part in the middle, quiet samples are added where the capture ends."""
    extra = scene.span
    marks = [replace(m, begin=m.begin + extra, end=m.end + extra) for m in scene.marks]
    now = extra + (first + last) / 2 + scene.span / 2
    return replace(scene, capture=padded(scene.capture, extra), marks=marks, begin=now, end=now)
