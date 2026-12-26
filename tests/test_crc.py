"""Checksums against published values and against properties that every CRC must have."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from buslock.crc import CAN_POLY, crc15_can, crc15_steps, crc16_modbus, crc16_ok, with_crc16


def bits_of(data: bytes) -> list[int]:
    return [(byte >> (7 - i)) & 1 for byte in data for i in range(8)]


def test_check_values_of_the_crc_catalogue():
    assert crc15_can(bits_of(b"123456789")) == 0x059E
    assert crc16_modbus(b"123456789") == 0x4B37


def test_example_of_the_modbus_serial_line_specification():
    assert with_crc16(bytes([0x02, 0x07])) == bytes([0x02, 0x07, 0x41, 0x12])


@pytest.mark.parametrize(
    "frame",
    [
        "11 03 00 6B 00 03 76 87",
        "11 03 06 AE 41 56 52 43 40 49 AD",
        "0A 81 02 B0 53",
        "01 03 00 00 00 0A C5 CD",
    ],
)
def test_well_known_modbus_frames(frame):
    assert crc16_ok(bytes.fromhex(frame))


def long_division(bits: list[int]) -> int:
    """CRC-15 as it is defined: the remainder of the message times x^15 divided by the generator."""
    generator = (1 << 15) | CAN_POLY
    value = int("".join(map(str, bits)) or "0", 2) << 15
    for shift in range(value.bit_length() - 16, -1, -1):
        if value >> (shift + 15) & 1:
            value ^= generator << shift
    return value


@given(st.lists(st.integers(0, 1), min_size=1, max_size=100))
def test_shift_register_is_polynomial_division(bits):
    assert crc15_can(bits) == long_division(bits)


@given(st.lists(st.integers(0, 1), min_size=1, max_size=90))
def test_message_with_its_crc_leaves_no_remainder(bits):
    crc = crc15_can(bits)
    assert crc15_can(bits + [(crc >> (14 - i)) & 1 for i in range(15)]) == 0


def test_every_burst_up_to_fifteen_bits_is_found():
    message = bits_of(bytes.fromhex("7D20C35A"))
    crc = crc15_can(message)
    sent = message + [(crc >> (14 - i)) & 1 for i in range(15)]
    for length in range(1, 16):
        for start in range(len(sent) - length + 1):
            hit = sent.copy()
            for i in {start, start + length - 1, *range(start, start + length, 3)}:
                hit[i] ^= 1
            assert crc15_can(hit) != 0


def test_every_pair_of_wrong_bits_is_found():
    message = bits_of(bytes.fromhex("1F4400FF00AA5511"))
    crc = crc15_can(message)
    sent = message + [(crc >> (14 - i)) & 1 for i in range(15)]
    for a in range(len(sent)):
        for b in range(a + 1, len(sent)):
            hit = sent.copy()
            hit[a] ^= 1
            hit[b] ^= 1
            assert crc15_can(hit) != 0


def test_steps_end_at_the_result():
    bits = bits_of(b"\x3e\x91")
    assert list(crc15_steps(bits))[-1] == crc15_can(bits)
    assert crc15_can([]) == 0


@given(st.binary(min_size=1, max_size=40), st.integers(0, 319))
def test_one_wrong_bit_breaks_the_modbus_crc(data, position):
    frame = bytearray(with_crc16(data))
    assert crc16_ok(bytes(frame))
    position %= len(frame) * 8
    frame[position // 8] ^= 1 << (position % 8)
    assert not crc16_ok(bytes(frame))


def test_a_frame_shorter_than_its_crc_is_not_valid():
    assert not crc16_ok(b"")
    assert not crc16_ok(b"\xff\xff")
