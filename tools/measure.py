"""Measures everything the README claims and writes it into results.json.

python tools/measure.py                 about ten minutes on two cores
python tools/measure.py --only noise    one part again, the others stay as they are
python tools/measure.py --quick         fewer locks and frames, written to build/quick.json
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from buslock import can, config, files, modbus, spi, timing, uart
from buslock.bench import Bench, Wiring
from buslock.digitize import Threshold
from buslock.solver import LockError, Solver, solve
from buslock.wave import Capture, Line

ROOT = Path(__file__).resolve().parents[1]
CAPTURES = ROOT / "tests" / "captures"
WIRES = {
    "no noise": Wiring(noise=0.0),
    "default, 0.05 V noise": Wiring(),
    "0.3 V noise": Wiring(noise=0.3),
    "0.5 V noise": Wiring(noise=0.5),
    "lock clock 1 % slow": Wiring(clock_error=0.01),
    "lock clock 1 % fast": Wiring(clock_error=-0.01),
    "edges move by 5 % of a bit": Wiring(jitter=0.05),
    "8 samples per bit, 0.2 V noise": Wiring(samples_per_bit=8, noise=0.2),
}


def built_in_lock() -> dict[str, object]:
    """The default solve, level by level."""
    bench = Bench(config.load())
    result = Solver(bench).run()
    levels = []
    for level in range(1, 5):
        records = [r.capture for r in bench.records if r.level == level]
        levels.append(
            {
                "level": level,
                "bus_ms": round(sum(c.duration for c in records) * 1e3, 2),
                "captures": len(records),
                "samples": sum(c.samples * len(c.channels) for c in records),
            }
        )
    words = int(next(s for s in result.steps if s.level == 1 and s.action == "key").decoded["LENGTH"])
    clocked = spi.controller([0] * words, bench.lock.config.spi)["CLK"].length
    return {
        "text": result.text,
        "opened": bench.is_open,
        "bus_ms": round(result.bus_time * 1e3, 1),
        "samples": result.samples,
        "levels": levels,
        "spi_message_words": words,
        "spi_message_ms_back_to_back": round(clocked * 1e3, 2),
        "spi_message_s_one_word_per_second": words,
    }


def random_locks(count: int, extra: int) -> dict[str, object]:
    """How many random locks open, on good wires and on bad ones."""
    rows = {}
    for name, wiring in WIRES.items():
        number = count if name.startswith("default") else extra
        begin, opened = time.perf_counter(), 0
        for seed in range(number):
            lock = config.random_lock(seed)
            try:
                opened += solve(Bench(lock, wiring, seed)).text == lock.text
            except (LockError, ValueError) as reason:
                print(f"  {name}, lock {seed}: {reason}")
        rows[name] = {"locks": number, "opened": opened}
        print(f"{name:<34} {opened} of {number}, {time.perf_counter() - begin:.0f} s")
    return rows


def uart_line(data: bytes, line: uart.UartConfig, slow: float, noise: float, rng: np.random.Generator) -> np.ndarray:
    """Samples of some characters, 20 per bit."""
    quiet = Line.constant(1, 2 * line.char_time)
    wire = Line.join([quiet, uart.encode(data, line).stretched(slow), quiet])
    volts = wire.volts(line.baud * 20, tau=0.05 * line.bit_time)
    return volts + rng.normal(0, noise, len(volts))


def simple_uart(volts: np.ndarray, rate: float, line: uart.UartConfig) -> bytes:
    """The decoder one writes first: one threshold, one sample in the middle of every bit."""
    high = volts > 1.65
    step, out, i = rate / line.baud, bytearray(), 1
    while i < len(high):
        if high[i - 1] and not high[i]:
            places = [round(i + (k + 0.5) * step) for k in range(line.char_bits)]
            if places[-1] >= len(high):
                break
            bits = [bool(high[p]) for p in places]
            if not bits[0]:
                out.append(sum(b << n for n, b in enumerate(bits[1:9])))
                i = places[-1]
                continue
        i += 1
    return bytes(out)


def _share(sent: bytes, received: bytes) -> float:
    """Part of the characters that arrived at their place."""
    return sum(a == b for a, b in zip(sent, received, strict=False)) / len(sent)


def _reach(places: Sequence[float], share: Sequence[float]) -> tuple[float, float]:
    """The range around zero, or upwards from zero, in which nothing at all is lost."""
    middle = min(range(len(places)), key=lambda i: abs(places[i]))
    low = high = middle
    while low > 0 and share[low - 1] == 1.0:
        low -= 1
    while high + 1 < len(share) and share[high + 1] == 1.0:
        high += 1
    return round(float(places[low]), 4), round(float(places[high]), 4)


def uart_clock(points: int) -> dict[str, object]:
    """Share of correct characters against the clock error, for two formats, with the limit from the bit count."""
    rng, errors = np.random.default_rng(1), np.linspace(-0.07, 0.07, points)
    data = np.random.default_rng(2).integers(0, 256, 400, dtype=np.uint8).tobytes()
    curves = {}
    for shape in ("8E1", "8N1"):
        line = uart.UartConfig.parse(f"9600 {shape}")
        good = []
        for error in errors:
            chars = uart.decode(uart_line(data, line, 1 + error, 0.05, rng), 9600 * 20, line)
            good.append(sum(c.ok and c.value == v for c, v in zip(chars, data, strict=False)) / len(data))
        low, high = _reach(errors, good)
        curves[shape] = {
            "share": [round(g, 4) for g in good],
            "all_correct_from": low,
            "all_correct_to": high,
            "limit": round(0.5 / (line.char_bits - 0.5), 4),
        }
    return {"errors": [round(float(e), 4) for e in errors], "formats": curves}


def can_clock(points: int, frames: int) -> dict[str, object]:
    """Share of frames that are read against the clock error of the sender, for three bit timings."""
    shapes = {
        "class: 5, 4, SJW 2": can.CanTiming(250e3, 5, 4, 2),
        "same with SJW 4": can.CanTiming(250e3, 5, 4, 4),
        "87.5 %: 13, 2, SJW 2": can.CanTiming(250e3, 13, 2, 2),
    }
    source = random.Random(3)
    sent = [can.CanFrame(source.randrange(2048), source.randbytes(8)) for _ in range(frames)]
    errors = np.linspace(-0.05, 0.05, points)
    result = {}
    for name, clock in shapes.items():
        share = []
        for error in errors:
            good = 0
            for frame in sent:
                bits = [1] * 12 + [b.value for b in can.encode(frame, acknowledged=True)] + [1] * 3
                line = Line.from_bits(bits, clock.bit_time * (1 + error))
                volts = line.volts(5e6, -2.0, 0.0, 0.05 * clock.bit_time)
                good += [r.frame for r in can.decode(volts, 5e6, clock, can.DIFFERENTIAL)] == [frame]
            share.append(good / frames)
        setting = timing.CanSetting(200e6, 1, clock.tseg1, clock.tseg2, clock.sjw)
        low, high = _reach(errors, share)
        result[name] = {
            "share": [round(g, 4) for g in share],
            "all_read_from": low,
            "all_read_to": high,
            "guaranteed": round(2 * setting.clock_tolerance(), 4),
        }
    return {"errors": [round(float(e), 4) for e in errors], "timings": result}


def noise(points: int, messages: int, frames: int) -> dict[str, object]:
    """Share of what is read correctly against the noise on every wire: messages of 25 characters and CAN frames."""
    rng, levels = np.random.default_rng(4), np.linspace(0, 2.0, points)
    line = uart.UartConfig.parse("9600 8E1")
    texts = [rng.integers(0, 256, 25, dtype=np.uint8).tobytes() for _ in range(messages)]
    source = random.Random(5)
    sent = [can.CanFrame(source.randrange(2048), source.randbytes(8)) for _ in range(frames)]
    clock = can.CanTiming(250e3)
    curves: dict[str, list[float]] = {n: [] for n in ("uart", "uart, one sample per bit", "can, pair", "can, one wire")}
    for sigma in levels:
        mean, simple = 0.0, 0.0
        for data in texts:
            volts = uart_line(data, line, 1.0, sigma, rng)
            chars = uart.decode(volts, 9600 * 20, line, Threshold(1.15, 2.15))
            mean += sum(c.ok and c.value == v for c, v in zip(chars, data, strict=False)) / len(data)
            simple += _share(data, simple_uart(volts, 9600 * 20, line))
        curves["uart"].append(mean / messages)
        curves["uart, one sample per bit"].append(simple / messages)
        pair, single = 0, 0
        for frame in sent:
            bits = [1] * 12 + [b.value for b in can.encode(frame, acknowledged=True)] + [1] * 3
            wires = can.wires(Line.from_bits(bits, clock.bit_time), 5e6, 0.05 * clock.bit_time)
            shared = rng.normal(0, sigma * 0.95, len(wires["CANH"]))
            own = sigma * float(np.sqrt(1 - 0.95**2))
            noisy = {n: v + shared + rng.normal(0, own, len(v)) for n, v in wires.items()}
            difference = can.difference(Capture(5e6, noisy))
            pair += [r.frame for r in can.decode(difference, 5e6, clock, can.DIFFERENTIAL)] == [frame]
            one = Threshold(1.85, 2.15)
            single += [r.frame for r in can.decode(noisy["CANL"], 5e6, clock, one)] == [frame]
        curves["can, pair"].append(pair / len(sent))
        curves["can, one wire"].append(single / len(sent))
    limits = {name: _reach(levels, curve)[1] for name, curve in curves.items()}
    return {
        "volts_rms": [round(float(s), 3) for s in levels],
        "share": {n: [round(g, 4) for g in c] for n, c in curves.items()},
        "all_correct_up_to": limits,
    }


def wrong_bits(frames: int) -> dict[str, object]:
    """Every bit of random frames is flipped once, from the first identifier bit to the CRC delimiter."""
    source, found, missed = random.Random(6), Counter(), 0
    for _ in range(frames):
        frame = can.CanFrame(source.randrange(2048), source.randbytes(source.randrange(9)))
        bits = [b.value for b in can.encode(frame, acknowledged=True)]
        for position in range(1, len(can.stuff(can.frame_fields(frame))) + 1):
            parser = can.FrameParser()
            for index, bit in enumerate(bits + [1] * 40):
                parser.push(bit ^ (index == position))
                if parser.done:
                    break
            if parser.error:
                found[parser.error] += 1
            else:
                missed += 1
    return {"frames": frames, "flipped": sum(found.values()) + missed, "missed": missed, "found_by": dict(found)}


def recordings() -> dict[str, object]:
    """What is read from the recordings of real hardware."""
    hello = sorted((CAPTURES / "uart").glob("hello_world*.sr"))
    recognised, characters = 0, 0
    for path in hello:
        capture = files.load(path, ["TX"])
        line = uart.detect(capture["TX"], capture.rate)
        data, parity, stop, baud = path.stem.split("_")[2][0], path.stem[13], path.stem[14], path.stem.split("_")[3]
        recognised += str(line) == f"{baud} {data}{parity.upper()}{stop}"
        characters += len(uart.to_bytes(uart.decode(capture["TX"], capture.rate, line)))
    words, jumps = 0, 0
    for mode in range(4):
        capture = files.load(CAPTURES / "spi" / f"spi_atmega32_{mode:02b}.sr")
        clocked = spi.SpiConfig(spi.detect_rate(capture, "2"), mode)
        values = [w.simo for w in spi.decode(capture, clocked, {"CS": "0", "CLK": "2", "SIMO": "1"})]
        words += len(values)
        jumps += int(np.count_nonzero(np.diff(values) % 256 != 1))
    board = 0
    for path in sorted((CAPTURES / "can").glob("mcp2515*.sr")):
        capture = files.load(path, ["CAN_RX"])
        readings = can.decode(capture["CAN_RX"], capture.rate, can.CanTiming(125e3, **can.FINE))
        board += sum(r.frame is not None for r in readings)
    boat = files.load(CAPTURES / "can" / "nmea2000_fuel_flow_gps_snippet.sr", ["0"])
    strict = can.decode(boat["0"], boat.rate, can.CanTiming(250e3, **can.FINE))
    free = can.decode(boat["0"], boat.rate, can.CanTiming(250e3, **can.COARSE), both_edges=True)
    rtu, bad = 0, 0
    for name, channel, inverted in (
        ("brainchild-io-16do.sr", "0", True),
        ("brainchild-io-16do.sr", "1", True),
        ("wizmodbus.sr", "RX", False),
        ("wizmodbus.sr", "TX", False),
        ("flowmeter_graph_tool.sr", "RXTX", False),
    ):
        capture = files.load(CAPTURES / "modbus" / name, [channel])
        volts = 1 - capture[channel] if inverted else capture[channel]
        line = uart.detect(volts, capture.rate)
        frames = modbus.split_frames(uart.decode(volts, capture.rate, line), line)
        rtu, bad = rtu + sum(f.ok for f in frames), bad + sum(not f.ok for f in frames)
    return {
        "uart_recordings": len(hello),
        "uart_speed_and_format_recognised": recognised,
        "uart_characters": characters,
        "spi_words": words,
        "spi_counter_jumps": jumps,
        "can_frames_mcp2515": board,
        "can_two_samples_per_bit": {
            "frames": len(free),
            "clock_of_a_controller": sum(r.frame is not None for r in strict),
            "clock_on_both_edges": sum(r.frame is not None for r in free),
        },
        "modbus_frames": rtu,
        "modbus_frames_damaged": bad,
    }


def class_settings() -> dict[str, object]:
    """Dividers from the formulas against the values in the Simulink models, and the SPI rates in reach."""
    rows = []
    for row in timing.CLASS_SETTINGS:
        register, rate = row.computed()
        rows.append(
            {
                "module": row.module,
                "clock_mhz": row.clock / 1e6,
                "wanted": row.wanted,
                "register_in_model": row.register,
                "register_computed": register,
                "rate_in_model": row.rate,
                "rate_computed": round(rate, 1),
            }
        )
    options = [
        {
            "divider": divider,
            "slowest_kbit": round(timing.spi_range(lspclk)[0] / 1e3, 1),
            "fastest_kbit": round(timing.spi_range(lspclk)[1] / 1e3, 1),
            "spibrr": setting.register if setting else None,
        }
        for divider, lspclk, setting in timing.spi_options(200e6, 500e3)
    ]
    return {"rows": rows, "equal": sum(r.agrees for r in timing.CLASS_SETTINGS), "spi_500_kbit": options}


def crosscheck() -> dict[str, object] | None:
    """Summary of tools/crosscheck_sigrok.py. Without a new run of it the old numbers stay."""
    path = ROOT / "build" / "crosscheck.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    different = [{k: r[k] for k in ("capture", "buslock", "sigrok")} for r in data["real"] if not r["equal"]]
    return {
        "reference": data["reference"],
        "own_waveforms": len(data["own"]),
        "own_waveforms_equal": sum(r["equal"] for r in data["own"]),
        "real_recordings": len(data["real"]),
        "real_recordings_equal": sum(r["equal"] for r in data["real"]),
        "different": different,
    }


def tests() -> int:
    """Number of tests that pytest collects."""
    command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-o", "addopts="]
    lines = subprocess.run(command, capture_output=True, text=True, cwd=ROOT, check=True).stdout.splitlines()
    return sum("::" in line for line in lines)


def main() -> None:
    """Runs all measurements, or the ones that are named."""
    options = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    options.add_argument("--quick", action="store_true")
    options.add_argument("--only", nargs="+", metavar="PART", default=None)
    args = options.parse_args()
    few = args.quick
    parts = {
        "built_in_lock": built_in_lock,
        "random_locks": lambda: random_locks(100 if few else 1000, 20 if few else 200),
        "uart_clock_error": lambda: uart_clock(29 if few else 113),
        "can_clock_error": lambda: can_clock(21 if few else 81, 10 if few else 60),
        "noise": lambda: noise(9 if few else 41, 4 if few else 40, 10 if few else 100),
        "can_wrong_bits": lambda: wrong_bits(20 if few else 300),
        "recordings": recordings,
        "class_settings": class_settings,
        "crosscheck_with_sigrok": crosscheck,
        "tests": tests,
    }
    unknown = set(args.only or ()) - set(parts)
    if unknown:
        options.error(f"unknown part {', '.join(unknown)}, known are {', '.join(parts)}")
    target = ROOT / "build" / "quick.json" if few else ROOT / "results.json"
    target.parent.mkdir(exist_ok=True)
    results: dict[str, object] = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    results["how"] = "python tools/measure.py"
    for name in args.only or parts:
        value = parts[name]()
        if value is not None:
            results[name] = value
    target.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    summary = {k: v for k, v in results.items() if k in ("built_in_lock", "recordings", "can_wrong_bits", "tests")}
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
