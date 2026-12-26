"""The two checksums of the exercise: CRC-15 of CAN and CRC-16 of Modbus RTU."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

CAN_POLY = 0x4599
MODBUS_POLY = 0xA001


def crc15_steps(bits: Iterable[int]) -> Iterator[int]:
    """The CAN shift register after every bit, most significant bit first, starting from zero."""
    register = 0
    for bit in bits:
        feedback = bit ^ (register >> 14)
        register = (register << 1) & 0x7FFF
        if feedback:
            register ^= CAN_POLY
        yield register


def crc15_can(bits: Iterable[int]) -> int:
    """CRC-15/CAN over single bits. A frame feeds in everything from the start bit to the last data bit."""
    register = 0
    for step in crc15_steps(bits):
        register = step
    return register


def crc16_modbus(data: bytes) -> int:
    """CRC-16/MODBUS: polynomial 0x8005 mirrored to 0xA001, start value 0xFFFF."""
    register = 0xFFFF
    for byte in data:
        register ^= byte
        for _ in range(8):
            register = (register >> 1) ^ MODBUS_POLY if register & 1 else register >> 1
    return register


def with_crc16(data: bytes) -> bytes:
    """The bytes followed by their CRC, low byte first as Modbus RTU sends it."""
    return bytes(data) + crc16_modbus(data).to_bytes(2, "little")


def crc16_ok(frame: bytes) -> bool:
    """True when the last two bytes are the CRC of the bytes before them."""
    return len(frame) > 2 and crc16_modbus(frame[:-2]) == int.from_bytes(frame[-2:], "little")
