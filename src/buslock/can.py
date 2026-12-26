"""CAN 2.0: frames to bits with stuffing and CRC-15, bits to bus voltages, and a receiver that works on samples.

The receiver does what a CAN controller does. It starts its bit clock on the falling edge of the start bit, reads every
bit at the sample point, moves the clock a little on later edges, removes the stuffed bits and checks the frame.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

import numpy as np

from buslock.crc import crc15_can
from buslock.digitize import Integrator, Threshold, auto_threshold, find_edges, smooth
from buslock.wave import Capture, Line

DOMINANT, RECESSIVE = 0, 1
DIFFERENTIAL = Threshold(low=-0.9, high=-0.5)
"""ISO 11898-2 receiver limits for the voltage CANL - CANH: below -0.9 V dominant, above -0.5 V recessive."""


@dataclass(frozen=True)
class CanFrame:
    """A data or remote frame with an 11 bit identifier, or a 29 bit one when ``extended`` is set."""

    id: int
    data: bytes = b""
    extended: bool = False
    remote: bool = False
    dlc: int | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.id < 1 << (29 if self.extended else 11):
            raise ValueError(f"identifier {self.id:#x} does not fit into {29 if self.extended else 11} bits")
        if len(self.data) > 8:
            raise ValueError("a CAN 2.0 frame carries at most 8 bytes")
        if self.remote and self.data:
            raise ValueError("a remote frame carries no data")
        if self.dlc is None:
            object.__setattr__(self, "dlc", len(self.data))
        elif not 0 <= self.dlc <= 15 or (not self.remote and min(self.dlc, 8) != len(self.data)):
            raise ValueError("the length code does not match the data")

    @classmethod
    def parse(cls, text: str) -> CanFrame:
        """Reads the notation of candump: ``123#11AB``, ``18FF0102#00`` or ``123#R``."""
        head, mark, body = text.strip().partition("#")
        if not mark or not head:
            raise ValueError(f"cannot read {text!r}, expected something like 123#11AB")
        extended = len(head) > 3
        if body[:1].upper() == "R":
            return cls(int(head, 16), extended=extended, remote=True, dlc=int(body[1:] or "0", 16))
        return cls(int(head, 16), bytes.fromhex(body.replace(".", "")), extended)

    def __str__(self) -> str:
        head = f"{self.id:08X}" if self.extended else f"{self.id:03X}"
        return f"{head}#R{self.dlc:X}" if self.remote else f"{head}#{self.data.hex().upper()}"


@dataclass(frozen=True)
class FrameBit:
    """One bit on the wire: its value, the field it belongs to, its number in the field, and whether it was stuffed."""

    value: int
    field: str
    index: int
    stuff: bool = False


def _number(value: int, width: int, name: str) -> list[FrameBit]:
    return [FrameBit((value >> (width - 1 - i)) & 1, name, i) for i in range(width)]


def frame_fields(frame: CanFrame) -> list[FrameBit]:
    """Bits from the start bit to the end of the CRC, before stuffing."""
    bits = [FrameBit(DOMINANT, "SOF", 0)]
    remote = FrameBit(int(frame.remote), "RTR", 0)
    if frame.extended:
        bits += _number(frame.id >> 18, 11, "ID")
        bits += [FrameBit(RECESSIVE, "SRR", 0), FrameBit(RECESSIVE, "IDE", 0)]
        bits += [FrameBit(b.value, "ID", b.index + 11) for b in _number(frame.id & 0x3FFFF, 18, "ID")]
        bits += [remote, FrameBit(DOMINANT, "R1", 0), FrameBit(DOMINANT, "R0", 0)]
    else:
        bits += [*_number(frame.id, 11, "ID"), remote, FrameBit(DOMINANT, "IDE", 0), FrameBit(DOMINANT, "R0", 0)]
    bits += _number(frame.dlc or 0, 4, "DLC")
    for n, byte in enumerate(frame.data):
        bits += [FrameBit(b.value, "DATA", 8 * n + b.index) for b in _number(byte, 8, "DATA")]
    return bits + _number(crc15_can(b.value for b in bits), 15, "CRC")


def stuff(bits: Iterable[FrameBit]) -> list[FrameBit]:
    """Adds a bit of the opposite value after every five equal bits. The added bit is the first of the next run."""
    sent: list[FrameBit] = []
    run, last = 0, -1
    for bit in bits:
        sent.append(bit)
        run = run + 1 if bit.value == last else 1
        last = bit.value
        if run == 5:
            last = 1 - last
            sent.append(FrameBit(last, bit.field, bit.index, stuff=True))
            run = 1
    return sent


def encode(frame: CanFrame, acknowledged: bool = False) -> list[FrameBit]:
    """The whole frame as it is on the bus, with the end of frame and three bits of pause."""
    tail = [("CRC_DEL", 1), ("ACK", 1), ("ACK_DEL", 1), ("EOF", 7), ("IFS", 3)]
    end = [FrameBit(RECESSIVE, name, i) for name, count in tail for i in range(count)]
    if acknowledged:
        end[1] = FrameBit(DOMINANT, "ACK", 0)
    return stuff(frame_fields(frame)) + end


@dataclass(frozen=True)
class CanTiming:
    """Bit timing in time quanta as it is written into a controller: one quantum of sync, then two segments.

    The bit is read between the segments. ``sjw`` is the largest correction of the clock on one edge.
    """

    bitrate: float = 250_000.0
    tseg1: int = 5
    tseg2: int = 4
    sjw: int = 2

    def __post_init__(self) -> None:
        if self.bitrate <= 0:
            raise ValueError("the bit rate must be positive")
        if not (1 <= self.tseg1 <= 16 and 1 <= self.tseg2 <= 8 and 1 <= self.sjw <= min(4, self.tseg2)):
            raise ValueError("TSEG1 is 1 to 16, TSEG2 1 to 8, SJW 1 to 4 and not above TSEG2")

    @property
    def quanta(self) -> int:
        """Time quanta in one bit."""
        return 1 + self.tseg1 + self.tseg2

    @property
    def sample_point(self) -> float:
        """Place in the bit at which it is read, from 0 to 1."""
        return (1 + self.tseg1) / self.quanta

    @property
    def bit_time(self) -> float:
        """Seconds per bit."""
        return 1.0 / self.bitrate


FINE = {"tseg1": 13, "tseg2": 6, "sjw": 4}
"""Twenty quanta with the sample point at 70 %, a sensible choice for looking at a foreign bus."""
COARSE = {"tseg1": 3, "tseg2": 6, "sjw": 4}
"""An early sample point for captures with only two or three samples per bit, to be used with ``both_edges``."""


@dataclass(frozen=True)
class TimedBit(FrameBit):
    """A received bit with its limits and the moment at which it was read."""

    start: float = 0.0
    sample: float = 0.0
    end: float = 0.0


@dataclass(frozen=True)
class CanReading:
    """One frame found on the bus. ``frame`` is missing when ``error`` names a reason."""

    start: float
    end: float
    bits: tuple[TimedBit, ...] = field(repr=False)
    frame: CanFrame | None = None
    crc_received: int | None = None
    crc_computed: int | None = None
    acknowledged: bool = False
    error: str | None = None


class FrameParser:
    """Takes raw bits one by one, removes the stuffed ones and gives every bit its field.

    ``error`` is ``stuff`` (six equal bits), ``crc``, or ``form`` (a dominant bit where the frame must be recessive).
    """

    def __init__(self) -> None:
        self.plain: list[int] = []
        self.error: str | None = None
        self.done = False
        self.acknowledged = False
        self.crc_received: int | None = None
        self.crc_computed: int | None = None
        self._run, self._last, self._expect_stuff = 0, -1, False
        self._tail = 0

    def _name(self) -> tuple[str, int]:
        """Field and index of the next bit without stuffing, from the bits that are already known."""
        n = len(self.plain)
        if n == 0:
            return "SOF", 0
        if n <= 11:
            return "ID", n - 1
        extended = n > 13 and self.plain[13] == RECESSIVE
        if n == 12:
            return "RTR", 0
        if n == 13:
            return "IDE", 0
        if extended:
            if n <= 31:
                return "ID", n - 14 + 11
            if n < 35:
                return ("RTR", "R1", "R0")[n - 32], 0
        elif n == 14:
            return "R0", 0
        head = 35 if extended else 15
        if n < head + 4:
            return "DLC", n - head
        data = self._data_bits(head)
        if n < head + 4 + data:
            return "DATA", n - head - 4
        return "CRC", n - head - 4 - data

    def _data_bits(self, head: int) -> int:
        remote = self.plain[32] if head == 35 else self.plain[12]
        code = sum(b << (3 - i) for i, b in enumerate(self.plain[head : head + 4]))
        return 0 if remote else 8 * min(code, 8)

    def push(self, value: int) -> FrameBit:
        """Takes the next bit from the bus and returns it with its field."""
        if self._tail:
            return self._push_tail(value)
        if self._expect_stuff:
            self._expect_stuff = False
            name, index = (self._last_name, self._last_index)
            if value == self._last:
                self._fail("stuff")
            self._last, self._run = value, 1
            bit = FrameBit(value, name, index, stuff=True)
            if name == "CRC" and index == 14:
                self._close()
            return bit
        name, index = self._name()
        self._last_name, self._last_index = name, index
        self.plain.append(value)
        self._run = self._run + 1 if value == self._last else 1
        self._last = value
        self._expect_stuff = self._run == 5
        if name == "CRC" and index == 14 and not self._expect_stuff:
            self._close()
        return FrameBit(value, name, index)

    def _close(self) -> None:
        self.crc_received = sum(b << (14 - i) for i, b in enumerate(self.plain[-15:]))
        self.crc_computed = crc15_can(self.plain[:-15])
        self._tail = 1

    def _push_tail(self, value: int) -> FrameBit:
        place = self._tail - 1
        self._tail += 1
        if place == 1:
            self.acknowledged = value == DOMINANT
            return FrameBit(value, "ACK", 0)
        name, index = ("CRC_DEL", 0) if place == 0 else ("ACK_DEL", 0) if place == 2 else ("EOF", place - 3)
        if value == DOMINANT and index < 6:
            self._fail("form")
        if place == 2 and self.crc_received != self.crc_computed and not self.error:
            self._fail("crc")
        self.done = self.done or index == 6
        return FrameBit(value, name, index)

    def _fail(self, reason: str) -> None:
        self.error = reason
        self.done = True

    def frame(self) -> CanFrame | None:
        """The frame once everything was received without an error."""
        if not self.done or self.error:
            return None
        number = lambda bits: sum(b << (len(bits) - 1 - i) for i, b in enumerate(bits))  # noqa: E731
        bits = self.plain
        extended = bits[13] == RECESSIVE
        head = 35 if extended else 15
        ident = number(bits[1:12] + bits[14:32]) if extended else number(bits[1:12])
        code = number(bits[head : head + 4])
        size = self._data_bits(head) // 8
        data = bytes(number(bits[head + 4 + 8 * i : head + 12 + 8 * i]) for i in range(size))
        return CanFrame(ident, data, extended, bool(bits[32] if extended else bits[12]), code)


def decode(
    volts: np.ndarray,
    rate: float,
    timing: CanTiming,
    threshold: Threshold | None = None,
    idle_bits: int = 7,
    both_edges: bool = False,
) -> list[CanReading]:
    """All frames in the samples of a line that is low when the bus is dominant.

    This is the RX pin of a transceiver or the voltage CANL - CANH, see :func:`difference`. A start bit is accepted
    after ``idle_bits`` recessive bits, which cannot happen inside a frame.

    A controller corrects its clock on falling edges only and by a limited step. ``both_edges`` corrects the whole error
    on every edge. No controller does that, but a capture with two samples per bit loses half a bit at once whenever the
    clocks of the analyser and of the bus slip by one sample.
    """
    if len(volts) < 2:
        return []
    bit = timing.bit_time
    threshold = threshold or auto_threshold(volts)
    edges = find_edges(smooth(volts, int(rate * bit * 0.3)), rate, threshold)
    level = Integrator(volts, rate)
    duration = len(volts) / rate
    falling, rising = edges.falling, edges.rising
    readings: list[CanReading] = []
    quiet_since = 0.0 if edges.first else float("inf")
    i = 0
    while i < len(falling):
        begin = float(falling[i])
        before = np.searchsorted(rising, begin) - 1
        since = float(rising[before]) if before >= 0 else quiet_since
        if begin - since < (idle_bits - 0.5) * bit:
            i += 1
            continue
        parser, bits = FrameParser(), []
        sync = edges.times if both_edges else falling
        for start, sample, end, value in _clock(level, sync, begin, timing, threshold.mid, duration, both_edges):
            got = parser.push(value)
            bits.append(TimedBit(got.value, got.field, got.index, got.stuff, start, sample, end))
            if parser.done:
                break
        if not parser.done:
            break
        readings.append(
            CanReading(
                begin,
                bits[-1].end,
                tuple(bits),
                parser.frame(),
                parser.crc_received,
                parser.crc_computed,
                parser.acknowledged,
                parser.error,
            )
        )
        i = int(np.searchsorted(falling, bits[-1].sample, side="right"))
    return readings


def _clock(
    level: Integrator,
    edges: np.ndarray,
    begin: float,
    timing: CanTiming,
    mid: float,
    duration: float,
    free: bool = False,
) -> Iterator[tuple[float, float, float, int]]:
    """Bits read by a clock that starts at ``begin`` and follows the edges from recessive to dominant.

    A late edge makes the bit longer, an early one makes the bit before it shorter, in whole quanta and at most by SJW.
    With ``free`` the clock jumps to every edge it is given.
    """
    bit, quantum = timing.bit_time, timing.bit_time / timing.quanta
    limit, point = timing.sjw * quantum, timing.sample_point * bit
    window = min(0.1 * bit, (timing.tseg2 - 0.5) * quantum)
    start = begin
    k = int(np.searchsorted(edges, begin, side="right"))
    while start + point + window <= duration:
        sample = start + point
        value = int(level.mean(sample - window, sample + window) > mid)
        following = start + bit
        while k < len(edges) and edges[k] <= sample:
            k += 1
        if k < len(edges) and edges[k] < following + point:
            error = float(edges[k]) - following
            if free:
                following += error
            elif value == RECESSIVE:
                exact = abs(error) / quantum
                steps = np.floor(exact + 1e-6) if error > 0 else np.ceil(exact - 1e-6)
                following += float(np.sign(error)) * min(steps * quantum, limit)
        yield start, sample, following, value
        start = following


def difference(capture: Capture, high: str = "CANH", low: str = "CANL") -> np.ndarray:
    """CANL - CANH: near 0 V when the bus is recessive and near -2 V when it is dominant."""
    return capture[low] - capture[high]


def drive(bits: Sequence[FrameBit], timing: CanTiming) -> Line:
    """The bits as a line, high is recessive."""
    return Line.from_bits([b.value for b in bits], timing.bit_time)


def wires(line: Line, rate: float, tau: float, swing: float = 1.0) -> dict[str, np.ndarray]:
    """Voltages of both wires: 2.5 V on each when recessive, CANH up and CANL down by ``swing`` when dominant."""
    level = line.volts(rate, low=swing, high=0.0, tau=tau)
    return {"CANH": (2.5 + level).astype(np.float32), "CANL": (2.5 - level).astype(np.float32)}
