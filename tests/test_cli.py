"""The command line, called as a function."""

import subprocess
import sys

import pytest

from buslock import cli, config

from .conftest import CAPTURES


def run(capsys, *args: str) -> tuple[int, str, str]:
    code = cli.main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


def test_solve(capsys):
    code, out, _ = run(capsys, "solve")
    assert code == 0
    assert "text   The last lock is open. Good work." in out
    assert "keys   5c, 26, 51A#534553414D453432" in out
    assert run(capsys, "solve", "--random", "4", "--quiet", "--noise", "0.2")[1].startswith("text   ")


def test_solve_with_an_own_lock(capsys, tmp_path):
    path = tmp_path / "lock.toml"
    path.write_text(config.to_toml(config.random_lock(8)), encoding="utf-8")
    code, out, _ = run(capsys, "solve", "--quiet", "--lock", str(path))
    assert code == 0
    assert config.random_lock(8).text in out


@pytest.mark.parametrize("what", ["level1", "level2", "level3", "level4", "can"])
def test_scope_in_the_terminal(capsys, what):
    code, out, _ = run(capsys, "scope", what, "--width", "60")
    assert code == 0
    assert {"\u2581", "\u2592"} & set(out)
    assert max(len(line) for line in out.splitlines()[:2]) <= 60 + 8


@pytest.mark.parametrize("what", ["uart", "spi", "can", "modbus"])
def test_scope_as_a_picture_and_as_a_file(capsys, tmp_path, what):
    png, session = tmp_path / "x.png", tmp_path / "x.sr"
    code, out, _ = run(capsys, "scope", what, "--png", str(png), "--save", str(session))
    assert code == 0
    assert png.read_bytes().startswith(b"\x89PNG")
    assert "MS/s" in out
    protocol = {"uart": ("uart", "LOCK"), "spi": ("spi", "CS,CLK,SIMO,SOMI"), "modbus": ("modbus", "BRIDGE")}
    if what in protocol:
        kind, channels = protocol[what]
        extra = ["--mode", "1"] if kind == "spi" else ["--line", "9600 8E1"]
        assert run(capsys, "decode", str(session), kind, "--channels", channels, *extra)[0] == 0


def test_decode_real_captures(capsys):
    uart = run(capsys, "decode", str(CAPTURES / "uart" / "hello_world_8o1_115200.sr"), "uart")[1]
    assert uart.startswith("115200 8O1, 56 characters, 0 with errors")
    assert "| Hello World!..He" in uart
    can = run(capsys, "decode", str(CAPTURES / "can" / "mcp2515dm-bm-125kbits_msg_222_5bytes.sr"), "can",
              "--channels", "CAN_RX", "--rate", "125000")[1]  # fmt: skip
    assert can.count("222#0011223344") == can.count("ack") == 3
    boat = run(capsys, "decode", str(CAPTURES / "can" / "nmea2000_fuel_flow_gps_snippet.sr"), "can")[1]
    assert boat.count(" ack") >= 90
    modbus = run(
        capsys, "decode", str(CAPTURES / "modbus" / "brainchild-io-16do.sr"), "modbus", "--channels", "1", "--invert"
    )[1]
    assert modbus.count("CRC ok") == 15
    spi = run(capsys, "decode", str(CAPTURES / "spi" / "spi_0x35_cpol1_cpha1_trigger_cs_falling_ok.sr"), "spi",
              "--channels", "CS#,CLK,MOSI,MISO", "--mode", "3")[1]  # fmt: skip
    assert spi.count("out 35  in 00") == 3


def test_timing(capsys):
    assert run(capsys, "timing", "class")[1].count("same") == 6
    assert "BRR 2603, 9600.6 bit/s" in run(capsys, "timing", "sci")[1]
    out = run(capsys, "timing", "spi")[1]
    assert out.count("out of reach") == 2
    assert "SPIBRR 99, error +0.00 %" in out
    assert "TSEG1 13" in run(capsys, "timing", "can", "--rate", "500000")[1]


def test_config(capsys):
    assert run(capsys, "config")[1] == config.default_text()
    assert run(capsys, "config", "--random", "2")[1] == config.to_toml(config.random_lock(2))


def test_play_reads_the_keyboard(monkeypatch, capsys):
    lines = iter(["listen", "quit"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(lines))
    code, out, _ = run(capsys, "play")
    assert code == 0
    assert "Level 1 is a UART, 9600 8E1." in out


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        (["solve", "--lock", "missing.toml"], "No such file"),
        (["solve", "--lock", "a.toml", "--random", "1"], "either --lock or --random"),
        (["decode", "x.wav", "uart"], "use .sr or .csv"),
        (["timing", "spi", "--clock", "0"], "must be positive"),
    ],
)
def test_wrong_input_ends_with_two(capsys, args, reason):
    code, _, err = run(capsys, *args)
    assert code == 2
    assert reason in err


def test_a_lock_that_stays_closed_ends_with_one(monkeypatch, capsys):
    from buslock.solver import LockError, Solver

    def fail(self):
        raise LockError("level 1: nothing on the UART")
        yield

    monkeypatch.setattr(Solver, "steps", fail)
    code, _, err = run(capsys, "solve")
    assert code == 1
    assert "stayed closed" in err


def test_module_can_be_run():
    done = subprocess.run([sys.executable, "-m", "buslock", "--version"], capture_output=True, text=True, check=True)
    assert done.stdout.startswith("buslock 1.")


def test_a_reader_that_has_seen_enough_is_no_error():
    """``buslock solve | head -1`` closes the pipe while the solver still writes."""
    command = [sys.executable, "-u", "-m", "buslock", "solve"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        assert process.stdout.readline().startswith(b"level 1  detect")
        process.stdout.close()
        errors = process.stderr.read()
        assert process.wait() == 0
    assert errors == b""
