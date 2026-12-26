"""The lock: four levels that listen to samples and answer with waveforms, as the board in the exercise did."""

from __future__ import annotations

import math

import numpy as np

from buslock import can, messages, modbus, spi, uart
from buslock.config import LockConfig
from buslock.digitize import LOGIC
from buslock.wave import Capture, Line

PAUSE = 0.02
"""Seconds of silence between two messages on the UART."""


class Lock:
    """State of the lock. The bench hands it the samples of its input pins and asks what its output pins do."""

    def __init__(self, config: LockConfig, clock_error: float = 0.0) -> None:
        self.config = config
        self.level = 1
        self._slow = 1.0 + clock_error
        self._uart = messages.uart_message(config)
        self._spi = messages.spi_message(config)
        self._spi_at = 0
        self._can = messages.can_message(config)
        self._can_at: int | None = None
        self._device = modbus.Device(config.slave, config.registers)

    @property
    def led(self) -> int:
        """How many times the LED blinks: the number of the level."""
        return min(self.level, 4)

    @property
    def is_open(self) -> bool:
        """True once every register of the last text was read."""
        return self.level == 4 and self._device.seen >= set(self.config.registers)

    @property
    def uart_text(self) -> bytes:
        """The message of level 1 as it is repeated on the wire."""
        return self._uart

    def _own(self, config: uart.UartConfig) -> uart.UartConfig:
        """The same settings on the clock of the lock."""
        return uart.UartConfig(config.baud / self._slow, config.data_bits, config.parity, config.stop_bits)

    def uart_line(self, begin: float, length: float) -> Line:
        """What the lock sends in a span of time: on level 1 the message, again and again, otherwise nothing."""
        if self.level != 1:
            return Line.constant(1, length)
        message = Line.join([uart.encode(self._uart, self._own(self.config.uart)), Line.constant(1, PAUSE)])
        skipped = math.floor(begin / message.length)
        count = math.ceil((begin + length) / message.length) - skipped
        offset = begin - skipped * message.length
        return Line.join([message] * count).cut(offset, offset + length)

    def uart_input(self, capture: Capture, channel: str = "BRIDGE") -> bytes | None:
        """Listens on the receive pin. Returns the bytes of an answer when a Modbus request deserves one."""
        if self.level == 1:
            chars = uart.decode(capture[channel], capture.rate, self._own(self.config.uart), LOGIC)
            if any(c.ok and c.value == self.config.uart_key for c in chars):
                self.level = 2
        elif self.level == 4:
            line = self._own(self.config.modbus)
            chars = uart.decode(capture[channel], capture.rate, line, LOGIC)
            for frame in modbus.split_frames(chars, line):
                if frame.ok:
                    return self._device.answer(frame.data)
        return None

    def spi_input(self, capture: Capture) -> Line:
        """Follows the clock of the bridge and gives back the level of the SOMI pin."""
        if self.level != 2:
            return Line.constant(0, capture.duration)
        config = self.config.spi
        waiting = self._spi[self._spi_at :] + bytes(2) + self._spi
        answer = spi.peripheral(capture, waiting, config, delay=0.02 * config.bit_time)
        words = spi.decode(capture, config, {n: n for n in ("CS", "CLK", "SIMO")}, LOGIC)
        self._spi_at = (self._spi_at + len(words)) % (len(self._spi) + 2)
        if any(w.simo == self.config.spi_key for w in words):
            self.level = 3
        return answer

    def can_frame(self) -> can.CanFrame | None:
        """The next frame the lock wants to send: its message, eight bytes at a time, once somebody has knocked."""
        if self.level != 3 or self._can_at is None:
            return None
        return can.CanFrame(self.config.answer_id, self._can[self._can_at : self._can_at + 8])

    def can_sent(self) -> None:
        """The frame from :meth:`can_frame` was acknowledged, the message moves on and starts again after its end."""
        if self._can_at is not None:
            self._can_at = self._can_at + 8 if self._can_at + 8 < len(self._can) else 0

    def can_receive(self, volts: np.ndarray, rate: float) -> can.CanReading | None:
        """Reads the bus. A valid frame comes back so that the bench can put its acknowledge bit on the wires."""
        if self.level != 3:
            return None
        own = can.CanTiming(self.config.can.bitrate / self._slow, *_segments(self.config.can))
        for reading in can.decode(volts, rate, own, can.DIFFERENTIAL):
            if reading.frame is None:
                continue
            if reading.frame == self.config.knock:
                self._can_at = 0
            elif reading.frame == self.config.can_key:
                self.level = 4
            return reading
        return None


def _segments(timing: can.CanTiming) -> tuple[int, int, int]:
    return timing.tseg1, timing.tseg2, timing.sjw
