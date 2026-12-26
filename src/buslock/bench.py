"""The bench: wires between the lock and the bridge, with rise times, noise and clocks that do not agree.

Every method moves some seconds of bus time and returns the samples that a scope on the wires would show. The lock gets
the same samples. Nothing else passes between the two sides, except the LED that anybody can see.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from buslock import can, modbus, spi, uart
from buslock.config import LockConfig
from buslock.lock import Lock
from buslock.wave import Capture, Line

HIGH = 3.3
"""Volts of a logic one."""


@dataclass(frozen=True)
class Wiring:
    """How good the wires are."""

    noise: float = 0.05
    """Noise in volts RMS on every wire."""
    common: float = 0.95
    """Part of the noise that both CAN wires share, as on a twisted pair. The difference does not contain it."""
    rise: float = 0.05
    """Time constant of an edge as a part of one bit."""
    jitter: float = 0.0
    """Random movement of the edges, RMS, as a part of one bit."""
    clock_error: float = 0.0
    """How much slower the clock of the lock is, 0.01 is one percent."""
    samples_per_bit: int = 20
    """Sample rate of the scope in samples per bit."""


@dataclass(frozen=True)
class Record:
    """One entry of the scope memory."""

    level: int
    title: str
    capture: Capture


class Bench:
    """A lock on the table with a bridge and a scope connected to its four buses."""

    def __init__(self, config: LockConfig, wiring: Wiring | None = None, seed: int = 0) -> None:
        self.wiring = wiring or Wiring()
        self.lock = Lock(config, self.wiring.clock_error)
        self.records: list[Record] = []
        self._rng = np.random.default_rng(seed)
        # The lock was switched on some time before the bridge, so listening starts anywhere in a message.
        self.started = self.clock = float(self._rng.uniform(0.0, 1.0))

    @property
    def elapsed(self) -> float:
        """Seconds of bus time used so far."""
        return self.clock - self.started

    @property
    def led(self) -> int:
        """Blinks of the LED on the lock."""
        return self.lock.led

    @property
    def is_open(self) -> bool:
        """True when the last text was read completely."""
        return self.lock.is_open

    def _keep(self, title: str, capture: Capture, level: int) -> Capture:
        self.records.append(Record(level, title, capture))
        self.clock += capture.duration
        return capture

    def _logic(self, line: Line, rate: float, bit_time: float) -> np.ndarray:
        """A 3.3 V line as the scope sees it."""
        shaken = line.jittered(self.wiring.jitter * bit_time, self._rng)
        volts = shaken.volts(rate, 0.0, HIGH, self.wiring.rise * bit_time)
        return (volts + self._rng.normal(0.0, self.wiring.noise, len(volts))).astype(np.float32)

    def uart_listen(self, seconds: float, rate: float = 1e6, bit_time: float = 1e-5) -> Capture:
        """Samples of the line driven by the lock. The speed is not needed for listening, only a sample rate."""
        line = self.lock.uart_line(self.clock, seconds)
        capture = Capture(rate, {"LOCK": self._logic(line, rate, bit_time)}, self.clock)
        return self._keep("UART, lock to bridge", capture, self.lock.level)

    def uart_send(self, data: bytes, line: uart.UartConfig) -> Capture:
        """Characters from the bridge to the lock, with one character of silence on both sides."""
        level = self.lock.level
        quiet = Line.constant(1, line.char_time)
        wire = Line.join([quiet, uart.encode(data, line), quiet])
        rate = line.baud * self.wiring.samples_per_bit
        capture = Capture(rate, {"BRIDGE": self._logic(wire, rate, line.bit_time)}, self.clock)
        self.lock.uart_input(capture)
        return self._keep("UART, bridge to lock", capture, level)

    def modbus_query(self, request: bytes, line: uart.UartConfig, timeout: float = 0.05) -> Capture:
        """A request, the silence after it and the answer of the lock, if there is one within the time limit."""
        level = self.lock.level
        silence = modbus.silent_interval(line)
        question = Line.join([Line.constant(1, silence), uart.encode(request, line), Line.constant(1, silence)])
        rate = line.baud * self.wiring.samples_per_bit
        asked = self._logic(question, rate, line.bit_time)
        answer = self.lock.uart_input(Capture(rate, {"BRIDGE": asked}, self.clock))
        slow = uart.UartConfig(line.baud / (1 + self.wiring.clock_error), line.data_bits, line.parity, line.stop_bits)
        if answer is None:
            reply = Line.constant(1, timeout)
        else:
            reply = Line.join([uart.encode(answer, slow), Line.constant(1, silence)])
        idle_before, idle_after = Line.constant(1, len(asked) / rate), Line.constant(1, reply.length)
        channels = {
            "BRIDGE": np.concatenate([asked, self._logic(idle_after, rate, line.bit_time)]),
            "LOCK": np.concatenate(
                [self._logic(idle_before, rate, line.bit_time), self._logic(reply, rate, line.bit_time)]
            ),
        }
        return self._keep("Modbus RTU, question and answer", Capture(rate, channels, self.clock), level)

    def spi_exchange(self, words: Sequence[int], config: spi.SpiConfig) -> Capture:
        """The bridge clocks out some words, the lock answers in the same clock pulses."""
        level = self.lock.level
        rate = config.rate * self.wiring.samples_per_bit
        lines = spi.controller(words, config)
        sent = {name: self._logic(line, rate, config.bit_time) for name, line in lines.items()}
        answer = self.lock.spi_input(Capture(rate, sent, self.clock))
        somi = self._logic(answer, rate, config.bit_time)
        return self._keep("SPI", Capture(rate, {**sent, "SOMI": somi[: len(sent["CS"])]}, self.clock), level)

    def can_send(self, frame: can.CanFrame, timing: can.CanTiming) -> tuple[Capture, bool]:
        """A frame from the bridge. The second value tells whether somebody has acknowledged it."""
        level = self.lock.level
        capture, reading = self._can_frame(frame, timing, slow=1.0, listener=self.lock.can_receive)
        return self._keep(f"CAN, bridge sends {frame}", capture, level), reading is not None

    def can_listen(self, timing: can.CanTiming, timeout: float = 0.005) -> tuple[Capture, can.CanReading | None]:
        """The next frame of the lock as the bridge has read and acknowledged it, or nothing when the bus stays idle.

        The lock repeats a frame that nobody acknowledged, so the data must come from this reading and not from a second
        look at the samples.
        """
        level = self.lock.level
        frame = self.lock.can_frame()
        if frame is None:
            rate = timing.bitrate * self.wiring.samples_per_bit
            idle = Line.constant(1, timeout)
            return self._keep(
                "CAN, silence", self._bus(idle, rate, timing.bit_time, self._pair_noise(idle, rate)), level
            ), None

        def bridge(volts: np.ndarray, rate: float) -> can.CanReading | None:
            return next((r for r in can.decode(volts, rate, timing, can.DIFFERENTIAL) if r.frame), None)

        capture, reading = self._can_frame(frame, self.lock.config.can, 1 + self.wiring.clock_error, bridge)
        if reading is not None:
            self.lock.can_sent()
        return self._keep(f"CAN, lock sends {frame}", capture, level), reading

    def _pair_noise(self, line: Line, rate: float) -> dict[str, np.ndarray]:
        """Noise for CANH and CANL: a common part and a small part of its own for each wire."""
        size, sigma, common = round(line.length * rate), self.wiring.noise, self.wiring.common
        shared = self._rng.normal(0.0, sigma * common, size)
        own = sigma * float(np.sqrt(1 - common**2))
        return {name: shared + self._rng.normal(0.0, own, size) for name in ("CANH", "CANL")}

    def _bus(self, line: Line, rate: float, bit_time: float, noise: dict[str, np.ndarray]) -> Capture:
        """Both CAN wires. The noise is given, so it stays the same when the acknowledge bit is added to a frame."""
        wires = can.wires(line, rate, self.wiring.rise * bit_time)
        return Capture(rate, {n: (v + noise[n]).astype(np.float32) for n, v in wires.items()}, self.clock)

    def _can_frame(self, frame, timing, slow, listener) -> tuple[Capture, can.CanReading | None]:
        """One frame on the bus with the acknowledge bit of the listener, placed where the listener sees its slot."""
        bit = timing.bit_time * slow
        idle = Line.constant(1, 9 * bit)
        sent = Line.from_bits([b.value for b in can.encode(frame)], bit).jittered(self.wiring.jitter * bit, self._rng)
        line = Line.join([idle, sent])
        rate = timing.bitrate * self.wiring.samples_per_bit
        noise = self._pair_noise(line, rate)
        capture = self._bus(line, rate, bit, noise)
        reading = listener(can.difference(capture), rate)
        if reading is None:
            return capture, None
        slot = next(b for b in reading.bits if b.field == "ACK")
        low = Line(1, np.array([slot.start, slot.end]), line.length)
        return self._bus(wired_and(line, low), rate, bit, noise), reading


def wired_and(first: Line, second: Line) -> Line:
    """Two drivers on one bus: the level is low when either of them pulls it low."""
    times = np.union1d(first.toggles, second.toggles)
    levels = first.at(times) & second.at(times)
    begin = first.start & second.start
    before = np.concatenate([[begin], levels[:-1]])
    return Line(begin, times[levels != before], first.length)
