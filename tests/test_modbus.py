"""Modbus RTU: silent intervals, requests, answers, exceptions, and frames cut out of a waveform."""

import pytest

from buslock import modbus, uart
from buslock.crc import with_crc16
from buslock.uart import UartConfig
from buslock.wave import Line

LINE = UartConfig.parse("9600 8E1")


def characters(*parts: tuple[bytes, float]) -> list[uart.UartChar]:
    """Characters read back from a waveform. Each part is some bytes and the pause after them in characters."""
    pieces = [Line.constant(1, 5 * LINE.char_time)]
    for data, pause in parts:
        pieces += [uart.encode(data, LINE), Line.constant(1, pause * LINE.char_time)]
    return uart.decode(Line.join(pieces).volts(9600 * 16), 9600 * 16, LINE)


def test_silence_between_frames():
    assert modbus.silent_interval(LINE) == pytest.approx(3.5 * 11 / 9600)
    assert modbus.silent_interval(UartConfig.parse("115200 8E1")) == 1.75e-3
    assert modbus.inner_gap(LINE) == pytest.approx(1.5 * 11 / 9600)
    assert modbus.inner_gap(UartConfig.parse("38400 8E1")) == 0.75e-3


def test_request_from_the_textbooks():
    """Registers 40108 to 40110 of device 17: the number 108 becomes the address 107, 0x6B."""
    assert modbus.read_request(17, 108 - 1, 3).hex(" ").upper() == "11 03 00 6B 00 03 76 87"


def test_answer_from_the_textbooks():
    assert modbus.read_registers(bytes.fromhex("110306AE415652434049AD")) == [0xAE41, 0x5652, 0x4340]


def test_frames_are_separated_by_silence():
    first, second = modbus.read_request(23, 11, 17), modbus.read_request(23, 0, 1)
    frames = modbus.split_frames(characters((first, 3.5), (second, 6)), LINE)
    assert [f.data for f in frames] == [first, second]
    assert all(f.ok for f in frames)
    assert (frames[0].slave, frames[0].function) == (23, 3)


def test_a_pause_inside_a_frame_makes_it_invalid():
    request = modbus.read_request(23, 11, 17)
    chars = characters((request[:3], 2.0), (request[3:], 6))
    assert [f.error for f in modbus.split_frames(chars, LINE)] == ["gap"]
    assert [f.error for f in modbus.split_frames(chars, LINE, strict=False)] == [None]
    short = characters((request[:3], 1.0), (request[3:], 6))
    assert [f.error for f in modbus.split_frames(short, LINE)] == [None]


def test_damaged_frames_are_named():
    request = bytearray(modbus.read_request(23, 11, 17))
    request[2] ^= 1
    (frame,) = modbus.split_frames(characters((bytes(request), 6)), LINE)
    assert frame.error == "crc"
    assert "bad frame (crc)" in modbus.describe(frame)
    (short,) = modbus.split_frames(characters((b"\x01\x03", 6)), LINE)
    assert short.error == "short"


def test_a_sender_with_the_wrong_parity_is_noticed():
    odd = UartConfig.parse("9600 8O1")
    line = Line.join([Line.constant(1, 0.01), uart.encode(modbus.read_request(1, 0, 1), odd), Line.constant(1, 0.01)])
    (frame,) = modbus.split_frames(uart.decode(line.volts(153600), 153600, LINE), LINE)
    assert frame.error == "parity"


@pytest.fixture
def device() -> modbus.Device:
    return modbus.Device(23, {11: 0x5468, 12: 0x6520, 13: 0x6C61})


def test_device_reads_its_registers(device):
    answer = device.answer(modbus.read_request(23, 11, 3))
    assert modbus.read_registers(answer) == [0x5468, 0x6520, 0x6C61]
    assert device.seen == {11, 12, 13}
    assert modbus.read_registers(device.answer(modbus.read_request(23, 12, 1, modbus.READ_INPUT))) == [0x6520]


@pytest.mark.parametrize(
    ("request_", "reason"),
    [
        (modbus.read_request(23, 10, 1), "illegal data address"),
        (modbus.read_request(23, 13, 2), "illegal data address"),
        (with_crc16(bytes([23, 3, 0, 11, 0, 0])), "illegal data value"),
        (with_crc16(bytes([23, 6, 0, 11, 0, 1])), "illegal function"),
    ],
)
def test_device_refuses_with_an_exception(device, request_, reason):
    answer = device.answer(request_)
    assert answer[1] & 0x80
    with pytest.raises(ValueError, match=reason):
        modbus.read_registers(answer)
    assert not device.seen


def test_device_is_silent_when_the_frame_is_not_for_it(device):
    assert device.answer(modbus.read_request(24, 11, 3)) is None
    assert device.answer(modbus.read_request(23, 11, 3)[:-1] + b"\0") is None


def test_answers_that_cannot_be_right():
    with pytest.raises(ValueError, match="CRC"):
        modbus.read_registers(b"\x11\x03\x02\x00\x00\x00\x00")
    with pytest.raises(ValueError, match="length"):
        modbus.read_registers(with_crc16(b"\x11\x03\x04\x00\x00"))


def test_limits_of_a_request():
    for wrong in ((248, 0, 1), (1, 0, 126), (1, 0, 0), (1, 65535, 2), (1, -1, 1)):
        with pytest.raises(ValueError, match="device address|registers"):
            modbus.read_request(*wrong)


def test_descriptions():
    ok = modbus.RtuFrame(0, 1, modbus.read_request(23, 11, 3))
    assert modbus.describe(ok) == "slave 23, function 3, 4 bytes, CRC ok"
    refused = modbus.RtuFrame(0, 1, bytes.fromhex("0A8102B053"))
    assert modbus.describe(refused) == "slave 10, function 1, exception 2: illegal data address"
