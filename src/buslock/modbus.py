"""Modbus RTU: frames cut out of a character stream by silence, requests, answers and a small device with registers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import pairwise

from buslock.crc import crc16_ok, with_crc16
from buslock.uart import UartChar, UartConfig

READ_HOLDING = 0x03
READ_INPUT = 0x04
EXCEPTIONS = {1: "illegal function", 2: "illegal data address", 3: "illegal data value", 4: "device failure"}


def silent_interval(config: UartConfig) -> float:
    """Pause between two frames: 3.5 characters, and never less than 1.75 ms above 19200 baud."""
    return 1.75e-3 if config.baud > 19200 else 3.5 * config.char_time


def inner_gap(config: UartConfig) -> float:
    """Longest pause allowed inside a frame: 1.5 characters, 750 us above 19200 baud."""
    return 0.75e-3 if config.baud > 19200 else 1.5 * config.char_time


@dataclass(frozen=True)
class RtuFrame:
    """Characters that belong to one frame."""

    start: float
    end: float
    data: bytes
    error: str | None = None

    @property
    def ok(self) -> bool:
        """True when nothing was wrong with the characters, the pauses and the CRC."""
        return self.error is None

    @property
    def slave(self) -> int:
        """Address of the device."""
        return self.data[0]

    @property
    def function(self) -> int:
        """Function code, with bit 7 set in an exception."""
        return self.data[1]


def split_frames(chars: Iterable[UartChar], config: UartConfig, strict: bool = True) -> list[RtuFrame]:
    """Cuts characters into frames at every pause of at least 3.5 characters and checks each of them.

    With ``strict`` a pause longer than 1.5 characters inside a frame makes it invalid, as the specification asks.
    """
    groups: list[list[UartChar]] = []
    for char in chars:
        if groups and char.start - groups[-1][-1].end < silent_interval(config) - 0.5 * config.bit_time:
            groups[-1].append(char)
        else:
            groups.append([char])
    return [_check(group, config, strict) for group in groups]


def _check(group: Sequence[UartChar], config: UartConfig, strict: bool) -> RtuFrame:
    data = bytes(c.value & 0xFF for c in group)
    pauses = [b.start - a.end for a, b in pairwise(group)]
    error = None
    if not all(c.ok for c in group):
        error = "parity" if any(not c.parity_ok for c in group) else "framing"
    elif strict and any(p > inner_gap(config) + 0.5 * config.bit_time for p in pauses):
        error = "gap"
    elif len(data) < 4:
        error = "short"
    elif not crc16_ok(data):
        error = "crc"
    return RtuFrame(group[0].start, group[-1].end, data, error)


def read_request(slave: int, address: int, count: int, function: int = READ_HOLDING) -> bytes:
    """Request for ``count`` registers. ``address`` counts from 0, so register number 12 has the address 11."""
    if not 0 <= slave <= 247:
        raise ValueError("a device address is 0 to 247")
    if not 1 <= count <= 125 or not 0 <= address <= 0x10000 - count:
        raise ValueError("a request covers 1 to 125 registers inside 0 to 65535")
    return with_crc16(bytes([slave, function]) + address.to_bytes(2, "big") + count.to_bytes(2, "big"))


def read_registers(answer: bytes) -> list[int]:
    """Register values from an answer. Raises ``ValueError`` for a bad CRC and for an exception."""
    if not crc16_ok(answer):
        raise ValueError("the CRC does not match")
    if answer[1] & 0x80:
        raise ValueError(f"exception {answer[2]}: {EXCEPTIONS.get(answer[2], 'unknown')}")
    if len(answer) != answer[2] + 5 or answer[2] % 2:
        raise ValueError("the length does not match the byte count")
    body = answer[3:-2]
    return [int.from_bytes(body[i : i + 2], "big") for i in range(0, len(body), 2)]


@dataclass
class Device:
    """A Modbus device with holding registers. It only answers read requests, as the lock does."""

    slave: int
    registers: Mapping[int, int]
    seen: set[int] = field(default_factory=set)

    def answer(self, request: bytes) -> bytes | None:
        """Bytes to send back, or ``None`` when the request is damaged or meant for somebody else."""
        if not crc16_ok(request) or request[0] != self.slave:
            return None
        function = request[1]
        if function not in (READ_HOLDING, READ_INPUT):
            return self._exception(function, 1)
        address, count = int.from_bytes(request[2:4], "big"), int.from_bytes(request[4:6], "big")
        if len(request) != 8 or not 1 <= count <= 125:
            return self._exception(function, 3)
        wanted = range(address, address + count)
        if any(a not in self.registers for a in wanted):
            return self._exception(function, 2)
        self.seen.update(wanted)
        body = b"".join(self.registers[a].to_bytes(2, "big") for a in wanted)
        return with_crc16(bytes([self.slave, function, len(body)]) + body)

    def _exception(self, function: int, code: int) -> bytes:
        return with_crc16(bytes([self.slave, function | 0x80, code]))


def describe(frame: RtuFrame) -> str:
    """One line about a frame for the log."""
    if not frame.ok:
        return f"{frame.data.hex(' ')}  bad frame ({frame.error})"
    name = f"slave {frame.slave}, function {frame.function & 0x7F}"
    if frame.function & 0x80:
        return f"{name}, exception {frame.data[2]}: {EXCEPTIONS.get(frame.data[2], 'unknown')}"
    return f"{name}, {len(frame.data) - 4} bytes, CRC ok"
