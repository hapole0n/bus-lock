"""CAN: frames recorded from real controllers, stuffing, every single wrong bit, and the bit clock of the receiver."""

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from buslock import can
from buslock.can import CanFrame, CanTiming, FrameParser
from buslock.wave import Capture, Line

CLASS = CanTiming(250_000, 5, 4, 2)


def frames(max_size: int = 8):
    standard = st.builds(CanFrame, st.integers(0, 0x7FF), st.binary(max_size=max_size))
    extended = st.builds(CanFrame, st.integers(0, 0x1FFFFFFF), st.binary(max_size=max_size), st.just(True))
    return st.one_of(standard, extended)


def bus(sent: list[list[int]], timing: CanTiming, slow: float = 1.0, per_bit: int = 20) -> tuple[np.ndarray, float]:
    """Samples of CANL - CANH for some bit patterns with ten recessive bits around them."""
    idle = [1] * 10
    bits = idle + [b for pattern in sent for b in pattern] + idle
    rate = timing.bitrate * per_bit
    line = Line.from_bits(bits, timing.bit_time * slow)
    wires = can.wires(line, rate, 0.05 * timing.bit_time)
    return can.difference(Capture(rate, wires)), rate


def wire_bits(frame: CanFrame, acknowledged: bool = True) -> list[int]:
    return [b.value for b in can.encode(frame, acknowledged)]


def parse(bits: list[int]) -> FrameParser:
    parser = FrameParser()
    for bit in bits:
        parser.push(bit)
        if parser.done:
            break
    return parser


@pytest.mark.parametrize(
    ("text", "crc"),
    [("222#0011223344", 0x66DA), ("11223344#00112233445566", 0x0D30), ("09F80100#AAB0C513A02D44C6", 0x226B)],
)
def test_crc_of_frames_recorded_from_real_controllers(text, crc):
    """The CRC on the wire of an MCP2515 board and of a GPS receiver on a boat, see tests/captures."""
    bits = can.frame_fields(CanFrame.parse(text))
    assert sum(b.value << (14 - i) for i, b in enumerate(bits[-15:])) == crc


def test_the_frame_of_the_pictures():
    bits = can.encode(CanFrame.parse("3E9#1F"))
    assert [i for i, b in enumerate(bits) if b.stuff] == [7, 18, 29, 40]
    assert [b.field for b in bits if b.stuff] == ["ID", "DLC", "DATA", "CRC"]
    assert "".join(str(b.value) for b in bits[:40]) == "0011111001001000001010001111101001011111"
    assert len(bits) == 1 + 11 + 3 + 4 + 8 + 15 + 4 + 3 + 7 + 3


def test_longest_possible_stuffing():
    """Every fifth bit can force a stuffed one, and the stuffed bit counts for the next run."""
    bits = [can.FrameBit(b, "DATA", i) for i, b in enumerate([0] * 5 + [1, 1, 1, 1, 0, 0, 0, 0] * 3)]
    assert sum(b.stuff for b in can.stuff(bits)) == 1 + 24 // 4


@given(frames())
def test_no_six_equal_bits_before_the_end_of_the_crc(frame):
    text = "".join(str(b.value) for b in can.stuff(can.frame_fields(frame)))
    assert "000000" not in text
    assert "111111" not in text


@given(frames())
def test_parser_undoes_the_encoder(frame):
    parser = parse(wire_bits(frame))
    assert parser.frame() == frame
    assert parser.acknowledged
    assert parser.crc_received == parser.crc_computed


@settings(max_examples=60, deadline=None)
@given(st.lists(frames(), min_size=1, max_size=3))
def test_frames_survive_the_trip_through_voltages(sent):
    volts, rate = bus([wire_bits(f) for f in sent], CLASS)
    readings = can.decode(volts, rate, CLASS, can.DIFFERENTIAL)
    assert [r.frame for r in readings] == sent
    assert all(r.acknowledged and r.error is None for r in readings)


@pytest.mark.parametrize("text", ["3E9#1F", "51A#534553414D453432", "18FF0102#00FF00"])
def test_every_single_wrong_bit_is_noticed(text):
    """A flipped bit gives a stuff, form or CRC error. Only the ACK slot and the last bits carry no protection."""
    frame = CanFrame.parse(text)
    bits = wire_bits(frame)
    protected = len(can.stuff(can.frame_fields(frame))) + 1
    for position in range(1, protected):
        hit = bits.copy()
        hit[position] ^= 1
        parser = parse(hit + [1] * 60)
        assert parser.error in ("stuff", "crc", "form"), position
        assert parser.frame() is None


def test_names_of_the_errors():
    bits = wire_bits(CanFrame.parse("2AA#55"))
    crc_end = len(can.stuff(can.frame_fields(CanFrame.parse("2AA#55"))))
    assert parse([0] * 6).error == "stuff"
    assert parse([*bits[:crc_end], 0, *bits[crc_end + 1 :]]).error == "form"
    swapped = bits.copy()
    swapped[20:22] = [1 - b for b in swapped[20:22]]
    assert parse(swapped).error == "crc"


def test_a_frame_nobody_acknowledges_is_still_a_frame():
    volts, rate = bus([wire_bits(CanFrame.parse("123#00"), acknowledged=False)], CLASS)
    (reading,) = can.decode(volts, rate, CLASS)
    assert reading.frame == CanFrame(0x123, b"\0")
    assert not reading.acknowledged


def test_remote_frames_and_large_length_codes():
    remote = CanFrame(0x123, remote=True, dlc=4)
    assert parse(wire_bits(remote)).frame() == remote
    nine = CanFrame(0x123, bytes(8), dlc=9)
    assert parse(wire_bits(nine)).frame() == nine


@pytest.mark.parametrize("slow", [0.985, 0.995, 1.005, 1.015])
def test_the_clock_follows_a_sender_that_is_one_and_a_half_percent_off(slow):
    sent = [CanFrame(0x35B, bytes([value] * 8)) for value in (0x00, 0xFF, 0x0F, 0x55)]
    volts, rate = bus([wire_bits(f) for f in sent], CLASS, slow)
    assert [r.frame for r in can.decode(volts, rate, CLASS)] == sent


def test_without_resynchronisation_the_same_frames_would_be_lost():
    """1.5 % over the 100 bits between the start bit and the CRC is a bit and a half."""
    sent = CanFrame(0x35B, bytes([0x0F] * 8))
    bits = wire_bits(sent)
    volts, rate = bus([bits], CLASS, 1.015)
    fixed = [int(volts[round((10 + i + 0.6) * rate / CLASS.bitrate)] > -1.0) for i in range(len(bits))]
    assert parse(fixed).frame() is None


def test_a_sender_that_is_six_percent_off_is_not_understood():
    sent = CanFrame(0x35B, bytes([0x0F] * 8))
    volts, rate = bus([wire_bits(sent)], CLASS, 1.06)
    assert [r.frame for r in can.decode(volts, rate, CLASS)] != [sent]


def test_receiver_waits_for_the_end_of_a_frame_it_came_too_late_for():
    first, second = CanFrame.parse("111#0011223344556677"), CanFrame.parse("222#AA")
    volts, rate = bus([wire_bits(first), wire_bits(second)], CLASS)
    late = volts[round(40 * CLASS.bit_time * rate) :]
    assert [r.frame for r in can.decode(late, rate, CLASS)] == [second]


def test_common_noise_disappears_in_the_difference(rng):
    line = Line.from_bits(wire_bits(CanFrame.parse("3E9#1F")), CLASS.bit_time)
    wires = can.wires(line, 5e6, 1e-7)
    noise = rng.normal(0, 1.0, len(wires["CANH"]))
    noisy = Capture(5e6, {n: v + noise for n, v in wires.items()})
    assert can.difference(noisy) == pytest.approx(can.difference(Capture(5e6, wires)), abs=1e-5)


def test_notation_of_candump():
    for text in ("123#", "7FF#0102030405060708", "18FF0102#AB", "123#R2", "00000001#R0"):
        assert str(CanFrame.parse(text)) == text
    with pytest.raises(ValueError, match="cannot read"):
        CanFrame.parse("123")


@pytest.mark.parametrize(
    "wrong",
    [{"id": 0x800}, {"id": 1, "data": bytes(9)}, {"id": 1, "remote": True, "data": b"a"}, {"id": 1, "dlc": 3}],
)
def test_impossible_frames(wrong):
    with pytest.raises(ValueError, match="does not fit|at most 8|no data|does not match"):
        CanFrame(**wrong)


def test_bit_timing_limits():
    assert CLASS.sample_point == pytest.approx(0.6)
    assert CLASS.quanta == 10
    for wrong in ((17, 4, 2), (5, 9, 2), (5, 2, 3)):
        with pytest.raises(ValueError, match="TSEG1"):
            CanTiming(250_000, *wrong)
    with pytest.raises(ValueError, match="positive"):
        CanTiming(0)
