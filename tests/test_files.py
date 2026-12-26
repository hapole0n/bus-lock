"""Captures on disk."""

import zipfile

import numpy as np
import pytest

from buslock import files, uart
from buslock.bench import Bench
from buslock.config import load
from buslock.wave import Capture


@pytest.fixture
def capture() -> Capture:
    bench = Bench(load())
    return bench.uart_send(b"HELLO", bench.lock.config.uart)


@pytest.mark.parametrize("kind", [".sr", ".csv"])
def test_a_saved_capture_decodes_the_same(tmp_path, capture, kind):
    path = tmp_path / f"hello{kind}"
    files.save(capture, path)
    again = files.load(path)
    assert again.samples == capture.samples
    assert again.rate == pytest.approx(capture.rate, rel=1e-4)
    line = uart.UartConfig.parse("9600 8E1")
    for name, volts in again.channels.items():
        assert uart.to_bytes(uart.decode(volts, again.rate, line)) == b"HELLO", name


def test_a_session_holds_the_line_as_logic_and_in_volts(tmp_path, capture):
    path = tmp_path / "hello.sr"
    files.save_sr(capture, path)
    again = files.load_sr(path)
    assert list(again.channels) == ["BRIDGE", "BRIDGE V"]
    assert set(np.unique(again["BRIDGE"])) == {0, 1}
    assert again["BRIDGE V"] == pytest.approx(capture["BRIDGE"])
    assert list(files.load_sr(path, ["BRIDGE"]).channels) == ["BRIDGE"]
    with zipfile.ZipFile(path) as archive:
        assert archive.read("version") == b"2"


def test_more_than_eight_channels(tmp_path):
    channels = {f"D{i}": np.tile([0.0, 3.3], 50) if i == 9 else np.zeros(100) for i in range(11)}
    path = tmp_path / "wide.sr"
    files.save_sr(Capture(1e6, channels), path)
    again = files.load_sr(path)
    assert again["D9"].tolist() == [0, 1] * 50
    assert not again["D3"].any()


def test_value_change_dump(tmp_path):
    path = tmp_path / "x.vcd"
    volts = np.repeat([3.3, 0.0, 3.3, 0.0, 3.3], 10)
    files.save_vcd(Capture(1e6, {"CLK": volts, "CS": np.zeros(50)}), path)
    text = path.read_text()
    assert "$timescale 1ns $end" in text
    assert "$var wire 1 ! CLK $end" in text
    assert text.split("$enddefinitions $end\n")[1].splitlines() == [
        "#0", "1!", '0"', "#10000", "0!", "#20000", "1!", "#30000", "0!", "#40000", "1!",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("text", "hertz"), [("4 MHz", 4e6), ("500 kHz", 5e5), ("1000000", 1e6), ("2.5 GHz", 2.5e9), ("625KHz", 625e3)]
)
def test_sample_rates_as_sigrok_writes_them(text, hertz):
    assert files._rate(text) == hertz


def test_files_that_cannot_be_read(tmp_path, capture):
    with pytest.raises(ValueError, match=r"use \.sr or \.csv"):
        files.load(tmp_path / "x.wav")
    with pytest.raises(ValueError, match="cannot write"):
        files.save(capture, tmp_path / "x.wav")
    with pytest.raises(ValueError, match="cannot read the sample rate"):
        files._rate("fast")
    uneven = tmp_path / "uneven.csv"
    uneven.write_text("time_s,A\n0,1\n1,1\n5,0\n")
    with pytest.raises(ValueError, match="evenly spaced"):
        files.load(uneven)
    files.save(capture, tmp_path / "a.sr")
    with pytest.raises(ValueError, match="no such channel"):
        files.load(tmp_path / "a.sr", ["TX"])
