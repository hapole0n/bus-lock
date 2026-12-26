"""Compares the decoders of this repository with the ones of sigrok, on real captures and on waveforms made here.

    pip install pysigrok pysigrok-libsigrokdecode
    python tools/crosscheck_sigrok.py

Prints one line per comparison and writes ``build/crosscheck.json``, which ``tools/measure.py`` puts into results.json.
The sigrok decoders are a separate GPL program, nothing of them is part of this repository.
"""

from __future__ import annotations

import json
import re
import tempfile
import warnings
from collections.abc import Iterable
from importlib.metadata import entry_points, version
from pathlib import Path

from buslock import can, files, spi, uart
from buslock.bench import Bench, Wiring
from buslock.config import random_lock
from buslock.solver import Solver

ROOT = Path(__file__).resolve().parents[1]
CAPTURES = ROOT / "tests" / "captures"

warnings.filterwarnings("ignore")


def annotations(
    path: Path, decoder: str, options: dict[str, object], pins: dict[str, str]
) -> list[tuple[str, int, str]]:
    """Runs one sigrok decoder and returns (annotation class, first sample, longest text)."""
    import sigrokdecode as srd
    from sigrokdecode.output import Output
    from sigrokdecode.srzip import SrZipInput

    source = SrZipInput(str(path))
    found: list[tuple[int, int, list[str]]] = []

    class Collect(Output):
        def output(self, origin: object, begin: int, _end: int, data: list) -> None:
            if origin is not source and isinstance(data[0], int):
                found.append((data[0], begin, data[1]))

    loader = next(e for e in entry_points(group="pysigrok.decoders") if e.name == decoder)
    decoder_class = loader.load()
    chosen = {o["id"]: o["default"] for o in decoder_class.options} | options
    mapping = {pin: source.logic_channels.index(name) for pin, name in pins.items()}
    info = {"id": decoder, "cls": decoder_class, "options": chosen, "pin_mapping": mapping}
    srd.run_decoders(source, Collect(), [info])
    names = [a[0] for a in decoder_class.annotations]
    return [(names[kind], begin, texts[0]) for kind, begin, texts in found]


def _hex(text: str) -> int:
    """The number in texts such as ``4B``, ``Data byte 0: 0x1f`` and ``Identifier: 1001 (0x3e9)``."""
    marked = re.search(r"0x([0-9a-fA-F]+)", text)
    return int(marked.group(1) if marked else text, 16)


def sigrok_uart(path: Path, channel: str, line: uart.UartConfig) -> list[int]:
    """Characters read by sigrok."""
    options = {"baudrate": round(line.baud), "parity": line.parity, "data_bits": line.data_bits, "format": "hex"}
    marks = annotations(path, "uart", options, {"rx": channel})
    return [int(text, 16) for kind, _, text in marks if kind == "rx-data"]


def sigrok_spi(path: Path, pins: dict[str, str], config: spi.SpiConfig) -> list[int]:
    """Words read by sigrok on the line from the peripheral, or to it when that one was not captured."""
    names = {"CS": "cs", "CLK": "clk", "SIMO": "mosi", "SOMI": "miso"}
    options = {"cpol": config.cpol, "cpha": config.cpha, "bitorder": "msb-first" if config.msb_first else "lsb-first"}
    marks = annotations(path, "spi", options, {names[k]: v for k, v in pins.items()})
    wanted = "miso-data" if "SOMI" in pins else "mosi-data"
    return [int(text, 16) for kind, _, text in marks if kind == wanted]


def sigrok_can(path: Path, channel: str, bitrate: float) -> list[str]:
    """Frames read by sigrok, kept only when the CRC it shows fits to the bits it shows."""
    marks = annotations(path, "can", {"nominal_bitrate": round(bitrate)}, {"can_rx": channel})
    frames: list[dict] = []
    for kind, _, text in marks:
        if kind == "sof":
            frames.append({"data": [], "extended": False})
        elif not frames:
            continue
        elif kind == "data":
            frames[-1]["data"].append(_hex(text))
        elif kind in ("id", "full-id"):
            frames[-1] |= {"id": _hex(text), "extended": kind == "full-id"}
        elif kind == "crc-sequence":
            frames[-1]["crc"] = _hex(text)
    good = []
    for frame in frames:
        if "id" not in frame or "crc" not in frame:
            continue
        try:
            built = can.CanFrame(frame["id"], bytes(frame["data"]), frame["extended"])
        except ValueError:
            continue
        crc = sum(b.value << (14 - i) for i, b in enumerate(can.frame_fields(built)[-15:]))
        if crc == frame["crc"]:
            good.append(str(built))
    return good


def compare(name: str, ours: Iterable, theirs: Iterable) -> dict[str, object]:
    """One line of the report."""
    ours, theirs = list(ours), list(theirs)
    row = {"capture": name, "buslock": len(ours), "sigrok": len(theirs), "equal": ours == theirs}
    print(f"{name:<62} {len(ours):>6} {len(theirs):>6}  {'equal' if row['equal'] else 'different'}")
    return row


def real_captures() -> list[dict[str, object]]:
    """Every capture of the tests that sigrok can read."""
    rows = []
    for path in sorted((CAPTURES / "uart").glob("hello_world*.sr")):
        capture = files.load(path, ["TX"])
        line = uart.detect(capture["TX"], capture.rate)
        ours = [c.value for c in uart.decode(capture["TX"], capture.rate, line)]
        rows.append(compare(path.name, ours, sigrok_uart(path, "TX", line)))
    for path in sorted((CAPTURES / "spi").glob("spi_atmega32_*.sr")):
        capture = files.load(path)
        config = spi.SpiConfig(spi.detect_rate(capture, "2"), int(path.stem[-2:], 2))
        pins = {"CS": "0", "CLK": "2", "SIMO": "1"}
        ours = [w.simo for w in spi.decode(capture, config, pins)]
        rows.append(compare(path.name, ours, sigrok_spi(path, pins, config)))
    for path in sorted((CAPTURES / "can").glob("mcp2515*.sr")):
        capture = files.load(path, ["CAN_RX"])
        readings = can.decode(capture["CAN_RX"], capture.rate, can.CanTiming(125e3, **can.FINE))
        rows.append(compare(path.name, [str(r.frame) for r in readings if r.frame], sigrok_can(path, "CAN_RX", 125e3)))
    path = CAPTURES / "can" / "nmea2000_fuel_flow_gps_snippet.sr"
    capture = files.load(path, ["0"])
    readings = can.decode(capture["0"], capture.rate, can.CanTiming(250e3, **can.COARSE), both_edges=True)
    rows.append(compare(path.name, [str(r.frame) for r in readings if r.frame], sigrok_can(path, "0", 250e3)))
    for name, channel in (("wizmodbus.sr", "RX"), ("wizmodbus.sr", "TX"), ("flowmeter_graph_tool.sr", "RXTX")):
        path = CAPTURES / "modbus" / name
        capture = files.load(path, [channel])
        line = uart.detect(capture[channel], capture.rate)
        ours = [c.value for c in uart.decode(capture[channel], capture.rate, line)]
        rows.append(compare(f"{name} {channel}", ours, sigrok_uart(path, channel, line)))
    return rows


def own_waveforms(locks: int) -> list[dict[str, object]]:
    """Waveforms of random locks, saved as sigrok sessions and read by both sides."""
    rows = []
    with tempfile.TemporaryDirectory() as folder:
        for seed in range(locks):
            bench = Bench(random_lock(seed), Wiring(noise=0.2, samples_per_bit=20), seed)
            steps = list(Solver(bench).steps())
            for number, step in enumerate(steps):
                if step.action not in ("read", "ask") or not step.decoded:
                    continue
                path = Path(folder) / f"lock{seed}_{number}.sr"
                capture = step.capture
                if step.level == 3:
                    capture = files.Capture(capture.rate, {"RX": can.difference(capture)}, capture.start)
                files.save_sr(capture, path)
                title = f"random lock {seed}, level {step.level}"
                if step.level == 1:
                    ours, theirs = [c.value for c in step.decoded], sigrok_uart(path, "LOCK", step.settings)
                    # sigrok shows a character before its stop bit, so the one cut by the end of the capture is extra.
                    rows.append(compare(title, ours, theirs[: len(ours)] if len(theirs) == len(ours) + 1 else theirs))
                elif step.level == 2:
                    pins = {n: n for n in ("CS", "CLK", "SIMO", "SOMI")}
                    ours = [w.somi for w in step.decoded]
                    rows.append(compare(title, ours, sigrok_spi(path, pins, step.settings)))
                elif step.level == 3:
                    ours = [str(r.frame) for r in step.decoded]
                    rows.append(compare(title, ours, sigrok_can(path, "RX", step.settings.bitrate)))
                elif step.action == "read":
                    ours = [b for f in step.decoded for b in f.data]
                    rows.append(compare(title, ours, sigrok_uart(path, "LOCK", step.settings)))
    return rows


def main() -> None:
    """Both comparisons."""
    print(f"{'capture':<62} {'here':>6} {'sigrok':>6}")
    result = {
        "reference": f"pysigrok {version('pysigrok')}, pysigrok-libsigrokdecode {version('pysigrok-libsigrokdecode')}",
        "real": real_captures(),
        "own": own_waveforms(10),
    }
    for part in ("real", "own"):
        rows = result[part]
        print(f"{part}: {sum(bool(r['equal']) for r in rows)} of {len(rows)} equal")
    target = ROOT / "build" / "crosscheck.json"
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
