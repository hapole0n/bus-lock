"""docs/vectors.json against rules written down again here, and against the lock itself."""

import json
import runpy
from pathlib import Path

import pytest

from buslock import can, modbus, uart
from buslock.bench import Bench, Wiring
from buslock.config import random_lock

ROOT = Path(__file__).resolve().parents[1]
LOCKS = json.loads((ROOT / "docs" / "vectors.json").read_text(encoding="utf-8"))["locks"]
every_lock = pytest.mark.parametrize("lock", LOCKS, ids=lambda lock: str(lock["seed"]))


def remainder(bits: str, polynomial: int, width: int) -> int:
    """Long division of a bit string by a polynomial, the way it is done on paper."""
    value = int(bits, 2) << width
    divisor = 1 << width | polynomial
    while value.bit_length() > width:
        value ^= divisor << (value.bit_length() - width - 1)
    return value


def test_the_file_is_up_to_date():
    tool = runpy.run_path(str(ROOT / "tools" / "vectors.py"))
    assert tool["build"]() == (ROOT / "docs" / "vectors.json").read_text(encoding="utf-8")


@every_lock
def test_uart_and_spi_bits_give_the_key(lock):
    level = lock["uart"]
    wire, line = level["wire"], level["line"]
    assert wire[0] == "0" and wire[-1] == "1"
    assert int(wire[8:0:-1], 2) == int(level["key"], 16)
    if "N" in line:
        assert len(wire) == 10
    else:
        assert len(wire) == 11
        assert wire[1:10].count("1") % 2 == ("O" in line)
    assert int(lock["spi"]["wire"], 2) == int(lock["spi"]["key"], 16)
    assert f"KEY={level['key']};" in level["message"]
    assert f"KEY={lock['spi']['key']};" in lock["spi"]["message"]


@every_lock
@pytest.mark.parametrize("which", ["knock", "key"])
def test_can_bits_give_the_frame(lock, which):
    vector = lock["can"][which]
    wire, stuffed = vector["wire"], vector["stuffed"]
    end = len(wire) - 10
    assert wire[end:] == "1011111111"
    assert "000000" not in wire[:end] and "111111" not in wire[:end]
    assert all(wire[i - 5 : i] == str(1 - int(wire[i])) * 5 for i in stuffed)
    plain = "".join(bit for i, bit in enumerate(wire[:end]) if i not in stuffed)
    identifier, _, data = vector["frame"].partition("#")
    size = len(data) // 2
    assert plain[:19] == f"0{int(identifier, 16):011b}000{size:04b}"
    assert int(plain[19 : 19 + 8 * size], 2) == int(data, 16)
    assert plain[19 + 8 * size :] == f"{int(vector['crc'], 16):015b}"
    assert remainder(plain[: 19 + 8 * size], 0x4599, 15) == int(vector["crc"], 16)


@every_lock
def test_modbus_question_opens_the_last_level(lock):
    level = lock["modbus"]
    config = random_lock(lock["seed"])
    bench = Bench(config, Wiring(noise=0.0))
    bench.lock.level = 4
    capture = bench.modbus_query(bytes.fromhex(level["question"]), config.modbus)
    assert bench.is_open
    values = modbus.read_registers(bytes.fromhex(level["answer"]))
    assert b"".join(v.to_bytes(2, "big") for v in values).rstrip(b"\0").decode() == level["text"]
    line = config.modbus
    (heard,) = modbus.split_frames(uart.decode(capture["LOCK"], capture.rate, line), line)
    assert heard.data == bytes.fromhex(level["answer"])
    assert can.CanFrame.parse(lock["can"]["key"]["frame"]) == config.can_key
