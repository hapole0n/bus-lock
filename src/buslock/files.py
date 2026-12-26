"""Captures on disk: sessions of sigrok and PulseView (.sr), tables with a time column (.csv), GTKWave dumps (.vcd)."""

from __future__ import annotations

import configparser
import csv
import re
import zipfile
from collections.abc import Collection
from pathlib import Path

import numpy as np

from buslock.digitize import auto_threshold, schmitt
from buslock.wave import Capture

_UNITS = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}


def _rate(text: str) -> float:
    found = re.fullmatch(r"\s*([\d.]+)\s*([kKmMgG]?[hH]z)?\s*", text)
    if not found:
        raise ValueError(f"cannot read the sample rate {text!r}")
    return float(found[1]) * _UNITS[(found[2] or "Hz").lower()]


def _chunks(names: Collection[str], stem: str) -> list[str]:
    """Parts of one stream in their order: ``logic-1`` alone or ``logic-1-1``, ``logic-1-2`` and so on."""
    if stem in names:
        return [stem]
    parts = [n for n in names if re.fullmatch(re.escape(stem) + r"-\d+", n)]
    return sorted(parts, key=lambda n: int(n.rsplit("-", 1)[1]))


def load_sr(path: str | Path, channels: Collection[str] | None = None) -> Capture:
    """Reads a sigrok session. Logic channels become 0 and 1, analog channels stay in volts."""
    with zipfile.ZipFile(path) as archive:
        meta = configparser.ConfigParser()
        meta.read_string(archive.read("metadata").decode("utf-8"))
        device = meta["device 1"]
        names, data = archive.namelist(), {}
        wanted = lambda name: channels is None or name in channels  # noqa: E731
        logic = {k: v for k, v in device.items() if re.fullmatch(r"probe\d+", k) and wanted(v)}
        if logic:
            size = int(device.get("unitsize", "1"))
            raw = b"".join(archive.read(n) for n in _chunks(names, device.get("capturefile", "logic-1")))
            table = np.frombuffer(raw, np.uint8).reshape(-1, size)
            for key, name in logic.items():
                bit = int(key[5:]) - 1
                data[name] = (table[:, bit // 8] >> (bit % 8)) & 1
        for key, name in device.items():
            if re.fullmatch(r"analog\d+", key) and wanted(name):
                raw = b"".join(archive.read(n) for n in _chunks(names, f"analog-1-{key[6:]}"))
                data[name] = np.frombuffer(raw, "<f4")
    if not data:
        raise ValueError(f"no such channel in {path}" if channels else f"no channels in {path}")
    return Capture(_rate(device["samplerate"]), data)


def save_sr(capture: Capture, path: str | Path) -> None:
    """Writes a session for PulseView: every channel once as logic and once in volts."""
    names = list(capture.channels)
    unit = (len(names) + 7) // 8
    table = np.zeros((capture.samples, unit), np.uint8)
    for bit, name in enumerate(names):
        volts = capture[name]
        state = schmitt(volts, auto_threshold(volts))
        table[:, bit // 8] |= state.astype(np.uint8) << (bit % 8)
    lines = ["[global]", "sigrok version=0.5.2", "", "[device 1]", "capturefile=logic-1", f"total probes={len(names)}"]
    lines += [f"samplerate={round(capture.rate)}", f"total analog={len(names)}"]
    lines += [f"probe{i + 1}={n}" for i, n in enumerate(names)]
    lines += [f"analog{len(names) + i + 1}={n} V" for i, n in enumerate(names)] + [f"unitsize={unit}", ""]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("version", "2")
        archive.writestr("metadata", "\n".join(lines))
        archive.writestr("logic-1-1", table.tobytes())
        for i, name in enumerate(names):
            archive.writestr(f"analog-1-{len(names) + i + 1}-1", capture[name].astype("<f4").tobytes())


def load_csv(path: str | Path, channels: Collection[str] | None = None) -> Capture:
    """Reads a table whose first column is the time in seconds and whose samples are evenly spaced."""
    with open(path, newline="", encoding="utf-8") as file:
        rows = [row for row in csv.reader(file) if row and not row[0].startswith(("#", ";"))]
    header = [c.strip() for c in rows[0]]
    table = np.array(rows[1:], dtype=float)
    steps = np.diff(table[:, 0])
    if len(steps) == 0 or np.ptp(steps) > 0.01 * np.mean(steps):
        raise ValueError("the samples in the table are not evenly spaced")
    data = {
        n: table[:, i].astype(np.float32) for i, n in enumerate(header) if i and (channels is None or n in channels)
    }
    if not data:
        raise ValueError(f"no such channel in {path}")
    return Capture(1.0 / float(np.mean(steps)), data, float(table[0, 0]))


def save_csv(capture: Capture, path: str | Path) -> None:
    """Writes a time column and one column of volts per channel."""
    table = np.column_stack([capture.start + capture.times, *capture.channels.values()])
    header = ",".join(["time_s", *capture.channels])
    np.savetxt(path, table, delimiter=",", header=header, comments="", fmt=["%.9f"] + ["%.4f"] * len(capture.channels))


def save_vcd(capture: Capture, path: str | Path) -> None:
    """Writes the logic levels as a value change dump for GTKWave."""
    marks = {name: chr(33 + i) for i, name in enumerate(capture.channels)}
    changes: dict[int, list[str]] = {}
    for name, volts in capture.channels.items():
        state = schmitt(volts, auto_threshold(volts))
        for at in np.concatenate([[0], np.flatnonzero(state[1:] != state[:-1]) + 1]):
            changes.setdefault(round(at / capture.rate * 1e9), []).append(f"{int(state[at])}{marks[name]}")
    lines = ["$timescale 1ns $end", "$scope module buslock $end"]
    lines += [f"$var wire 1 {mark} {name} $end" for name, mark in marks.items()]
    lines += ["$upscope $end", "$enddefinitions $end"]
    for time in sorted(changes):
        lines += [f"#{time}", *changes[time]]
    Path(path).write_text("\n".join(lines) + "\n", encoding="ascii")


def load(path: str | Path, channels: Collection[str] | None = None) -> Capture:
    """Reads a capture, the kind of file is taken from its ending."""
    kind = Path(path).suffix.lower()
    if kind == ".sr":
        return load_sr(path, channels)
    if kind == ".csv":
        return load_csv(path, channels)
    raise ValueError(f"cannot read {kind or 'a file without an ending'}, use .sr or .csv")


def save(capture: Capture, path: str | Path) -> None:
    """Writes a capture, the kind of file is taken from its ending."""
    writers = {".sr": save_sr, ".csv": save_csv, ".vcd": save_vcd}
    kind = Path(path).suffix.lower()
    if kind not in writers:
        raise ValueError(f"cannot write {kind or 'a file without an ending'}, use {', '.join(writers)}")
    writers[kind](capture, path)
