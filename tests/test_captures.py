"""Recordings of real hardware from the sigrok-dumps collection. See tests/captures/README.md for their origin."""

import re

import numpy as np
import pytest

from buslock import can, files, modbus, spi, uart

from .conftest import CAPTURES

HELLO = sorted((CAPTURES / "uart").glob("hello_world*.sr"))


@pytest.mark.parametrize("path", HELLO, ids=lambda p: p.stem[12:])
def test_speed_format_and_text_of_an_stm32(path):
    """Nothing is given but the samples: from 1200 to 921600 baud, 8N1, 8E1, 8O1, 7E1 and 7O1."""
    capture = files.load(path, ["TX"])
    data, parity, stop, baud = re.fullmatch(r"hello_world_(\d)(\w)(\d)_(\d+)", path.stem).groups()
    line = uart.detect(capture["TX"], capture.rate)
    assert str(line) == f"{baud} {data}{parity.upper()}{stop}"
    chars = uart.decode(capture["TX"], capture.rate, line)
    assert all(c.ok for c in chars)
    text = uart.to_bytes(chars)
    assert text == b"Hello World!\r\n" * (len(text) // 14)
    assert len(text) >= 42


def test_all_recordings_are_there():
    assert len(HELLO) == 15


def test_framing_errors_of_a_wrong_sender():
    good = files.load(CAPTURES / "uart" / "ampel64_4800_8n1_ok.sr", ["TX"])
    line = uart.UartConfig(4800)
    chars = uart.decode(good["TX"], good.rate, line)
    assert uart.to_bytes(chars) == b"AMPEL 64\n"
    bad = files.load(CAPTURES / "uart" / "ampel64_4800_8n1_frame_errors.sr", ["TX"])
    broken = uart.decode(bad["TX"], bad.rate, line)
    assert sum(not c.framing_ok for c in broken) == 3
    assert uart.to_bytes(broken).endswith(b"64\n")


def test_an_oscilloscope_recording_in_volts():
    """An ATmega328P on its RC oscillator, meant to send 10700 baud, sampled by a USB scope with 8 bit resolution."""
    capture = files.load(CAPTURES / "uart" / "uart_analog_10700_8n2_first_40ms.sr")
    volts = capture["CH1"]
    guess = uart.detect_baud(volts, capture.rate)
    assert guess.baud == pytest.approx(10700, rel=0.005)
    values = uart.to_bytes(uart.decode(volts, capture.rate, uart.UartConfig(guess.baud)))
    assert len(values) == 38
    assert set(values[1::2]) == {0}
    assert set(values[::2]) == {0x1B, 0x1A}


@pytest.mark.parametrize("mode", ["00", "01", "10", "11"])
def test_a_counter_from_an_atmega32_in_every_mode(mode):
    """6354 words in each file and every word is one more than the last one."""
    capture = files.load(CAPTURES / "spi" / f"spi_atmega32_{mode}.sr")
    config = spi.SpiConfig(spi.detect_rate(capture, "2"), int(mode, 2))
    assert config.rate == pytest.approx(125e3)
    words = [w.simo for w in spi.decode(capture, config, {"CS": "0", "CLK": "2", "SIMO": "1"})]
    assert len(words) == 6354
    assert set(np.diff(words) % 256) == {1}


PINS = {"CS": "CS#", "CLK": "CLK", "SIMO": "MOSI", "SOMI": "MISO"}


@pytest.mark.parametrize(
    ("name", "mode", "msb_first", "words"),
    [
        ("0x35_cpol0_cpha0_trigger_cs_falling_ok", 0, True, "35 35 35"),
        ("0x35_cpol0_cpha1_trigger_cs_falling_ok", 1, True, "35 35 35"),
        ("0x35_cpol1_cpha0_trigger_cs_falling_ok", 2, True, "35 35 35"),
        ("0x35_cpol1_cpha1_trigger_cs_falling_ok", 3, True, "35 35 35"),
        ("0x5a6b7c8d9e_cpol0_cpha1_trigger_cs_falling_lsbfirst_ok", 1, False, "5a 6b 7c 8d 9e 5a 6b 7c 8d 9e"),
        ("0x5a6b_cpol0_cpha1_trigger_clk_falling_ok", 1, True, "5a 6b 5a"),
    ],
)
def test_known_words_from_a_usb_analyser(name, mode, msb_first, words):
    capture = files.load(CAPTURES / "spi" / f"spi_{name}.sr")
    config = spi.SpiConfig(spi.detect_rate(capture), mode, msb_first=msb_first)
    assert bytes(w.simo for w in spi.decode(capture, config, PINS)).hex(" ") == words


@pytest.mark.parametrize(
    ("name", "frames"),
    [
        ("msg_222_5bytes", ["222#0011223344"] * 3),
        ("extmsg_11223344_7bytes", ["11223344#00112233445566"] * 5),
    ],
)
def test_frames_of_an_mcp2515_board(name, frames):
    capture = files.load(CAPTURES / "can" / f"mcp2515dm-bm-125kbits_{name}.sr", ["CAN_RX"])
    readings = can.decode(capture["CAN_RX"], capture.rate, can.CanTiming(125_000, **can.FINE))
    assert [str(r.frame) for r in readings] == frames
    assert all(r.acknowledged for r in readings)


def test_a_busier_bus_with_both_kinds_of_identifiers():
    capture = files.load(CAPTURES / "can" / "mcp2515dm-bm-125kbits_bus_load_25percent.sr", ["CAN_RX"])
    readings = can.decode(capture["CAN_RX"], capture.rate, can.CanTiming(125_000))
    assert len(readings) == 14
    assert {str(r.frame) for r in readings} == {"110#0011", "550#AABBCCDDEEFF0A0B", "14611234#00010203"}


def test_a_boat_network_with_two_samples_per_bit():
    """NMEA 2000 at 250 kbit/s sampled at 500 kHz. The clock of a controller loses frames whenever a sample slips."""
    capture = files.load(CAPTURES / "can" / "nmea2000_fuel_flow_gps_snippet.sr", ["0"])
    strict = can.decode(capture["0"], capture.rate, can.CanTiming(250_000, **can.FINE))
    free = can.decode(capture["0"], capture.rate, can.CanTiming(250_000, **can.COARSE), both_edges=True)
    assert len(strict) == len(free) == 113
    assert sum(r.frame is not None for r in strict) >= 70
    assert sum(r.frame is not None for r in free) >= 97
    assert all(r.frame.extended for r in free if r.frame)


@pytest.mark.parametrize(
    ("name", "channel", "inverted", "shape", "count"),
    [
        ("brainchild-io-16do.sr", "0", True, "19200 8E1", 15),
        ("brainchild-io-16do.sr", "1", True, "19200 8E1", 15),
        ("wizmodbus.sr", "RX", False, "9600 8N1", 44),
        ("wizmodbus.sr", "TX", False, "9600 8N1", 44),
        ("flowmeter_graph_tool.sr", "RXTX", False, "9600 8N1", 18),
    ],
)
def test_modbus_devices(name, channel, inverted, shape, count):
    """An output module, a device on RS-485 and a flow meter: every frame has the right pauses and a valid CRC."""
    capture = files.load(CAPTURES / "modbus" / name, [channel])
    volts = 1 - capture[channel] if inverted else capture[channel]
    line = uart.detect(volts, capture.rate)
    assert str(line) == shape
    frames = modbus.split_frames(uart.decode(volts, capture.rate, line), line)
    assert len(frames) == count
    assert all(f.ok for f in frames)
