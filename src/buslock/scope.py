"""Pictures of captures: annotated figures for all four protocols and a small scope made of characters."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from itertools import pairwise

import numpy as np
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from buslock import can, modbus, spi, uart
from buslock.digitize import auto_threshold, schmitt
from buslock.messages import printable
from buslock.wave import Capture

SCREEN, DIVISION = "#061820", "#1d4d57"
GREEN, GOLD, CYAN, PINK = "#2ee66e", "#f2b233", "#5fd0ff", "#ff9db5"
FRAME, ADDRESS, CONTROL, DATA, CHECK, STUFFED, ACK = (
    "#d6d6d6",
    "#1c3f94",
    "#00716f",
    "#f2b233",
    "#7a3b96",
    "#d02020",
    "#1a7f43",
)
DARK = {ADDRESS, CONTROL, CHECK, STUFFED, ACK}

CAN_COLORS = {
    "SOF": FRAME, "ID": ADDRESS, "SRR": CONTROL, "RTR": CONTROL, "IDE": CONTROL, "R1": CONTROL, "R0": CONTROL,
    "DLC": CONTROL, "DATA": DATA, "CRC": CHECK, "CRC_DEL": FRAME, "ACK": ACK, "ACK_DEL": FRAME, "EOF": FRAME,
    "IFS": FRAME,
}  # fmt: skip


def _figure(width: float, height: float, rows: Sequence[float]) -> tuple[Figure, list[Axes]]:
    fig = Figure(figsize=(width, height), facecolor="white", layout="constrained")
    FigureCanvasAgg(fig)
    grid = fig.add_gridspec(len(rows), 1, height_ratios=rows)
    axes: list[Axes] = []
    for i in range(len(rows)):
        axes.append(fig.add_subplot(grid[i], sharex=axes[0] if axes else None))
    return fig, axes


def _screen(ax: Axes, low: float, high: float, label: str, ticks: Sequence[float]) -> None:
    """A dark scope screen with a dotted grid."""
    ax.set_facecolor(SCREEN)
    ax.set_ylim(low, high)
    ax.set_yticks(ticks)
    ax.set_ylabel(label)
    ax.grid(True, color=DIVISION, linewidth=0.7, linestyle=(0, (1, 2)))
    ax.set_axisbelow(True)
    ax.tick_params(axis="x", bottom=False, labelbottom=False)
    for side in ax.spines.values():
        side.set_visible(True)
        side.set_color("black")


def _paper(ax: Axes, rows: int, last: bool) -> None:
    """A white strip for boxes, ``rows`` units high."""
    ax.set_ylim(rows, 0)
    ax.set_yticks([])
    ax.grid(False)
    for name, side in ax.spines.items():
        side.set_visible(last and name == "bottom")
    if not last:
        ax.tick_params(axis="x", bottom=False, labelbottom=False)


def _box(
    ax: Axes, begin: float, end: float, row: float, text: str, color: str, size: float = 8, height: float = 0.86
) -> None:
    ax.add_patch(
        Rectangle(
            (begin, row + (1 - height) / 2), end - begin, height, facecolor=color, edgecolor="white", linewidth=0.8
        )
    )
    ink = "white" if color in DARK else "black"
    ax.text((begin + end) / 2, row + 0.52, text, ha="center", va="center", fontsize=size, color=ink, clip_on=True)


def _side(ax: Axes, row: float, text: str) -> None:
    """Name of a row, in the margin on the left."""
    ax.text(-0.008, row + 0.52, text, ha="right", va="center", fontsize=8, transform=ax.get_yaxis_transform())


def draw_uart(
    capture: Capture, chars: Sequence[uart.UartChar], config: uart.UartConfig, channel: str = "LOCK"
) -> Figure:
    """Characters with the start bit, the data bits, the parity bit and the stop bit marked."""
    ms = 1e3
    fig, (screen, strip) = _figure(8.2, 3.5, (2.1, 1.25))
    _screen(screen, -0.7, 4.0, "V", (0, 1.65, 3.3))
    screen.plot(capture.times * ms, capture[channel], color=GREEN, linewidth=1.3)
    _paper(strip, 2, last=True)
    _side(strip, 0, "bits")
    _side(strip, 1, "byte")
    bit = config.bit_time
    for char in chars:
        bits = uart.char_bits(char.value, config)
        for k, value in enumerate(bits):
            begin = (char.start + k * bit) * ms
            if k == 0:
                name, color = "S", FRAME
            elif k <= config.data_bits:
                name, color = str(value), DATA
            elif config.parity != "none" and k == config.data_bits + 1:
                name, color = f"P{value}", CHECK
            else:
                name, color = "E", FRAME
            _box(strip, begin, begin + bit * ms, 0, name, color)
        middles = (char.start + (np.arange(len(bits)) + 0.5) * bit) * ms
        levels = np.interp(middles / ms, capture.times, capture[channel])
        screen.plot(middles, levels, "o", color=GOLD, markersize=3.6, markeredgewidth=0)
        text = f"0x{char.value:02X}  '{chr(char.value)}'" if 32 <= char.value < 127 else f"0x{char.value:02X}"
        _box(strip, char.start * ms, char.end * ms, 1, text, ADDRESS, 9)
    strip.set_xlabel("ms")
    screen.set_xlim(0, capture.duration * ms)
    return fig


def draw_spi(capture: Capture, words: Sequence[spi.SpiWord], config: spi.SpiConfig) -> Figure:
    """All four lines, with the clock edges on which the bits are read and the bits under them."""
    us = 1e6
    fig, axes = _figure(8.2, 4.4, (0.8, 0.8, 0.8, 0.8, 1.35))
    for ax, name, color in zip(axes, ("CS", "CLK", "SIMO", "SOMI"), (PINK, GOLD, CYAN, GREEN), strict=False):
        _screen(ax, -0.9, 4.2, "", ())
        ax.set_ylabel(name, rotation=0, ha="right", va="center")
        ax.plot(capture.times * us, capture[name], color=color, linewidth=1.3)
        for word in words:
            for time in word.reads:
                ax.axvline(time * us, color="white", linewidth=0.7, linestyle=(0, (2, 2)), alpha=0.55)
    strip = axes[-1]
    _paper(strip, 3, last=True)
    _side(strip, 0, "SIMO")
    _side(strip, 1, "SOMI")
    half = config.bit_time / 2
    for word in words:
        for row, value in enumerate((word.simo, word.somi)):
            for time, digit in zip(word.reads, spi.word_bits(value, config), strict=True):
                _box(strip, (time - half) * us, (time + half) * us, row, str(digit), FRAME if row == 0 else DATA)
        begin, end = (word.start - half) * us, (word.end + half) * us
        _box(
            strip,
            begin,
            end,
            2,
            f"out 0x{word.simo:02X}, in 0x{word.somi:02X}  '{printable(bytes([word.somi]))}'",
            ADDRESS,
            9,
        )
    strip.set_xlabel("us")
    axes[0].set_xlim(0, capture.duration * us)
    return fig


def _runs(bits: Iterable[can.TimedBit]) -> list[tuple[str, float, float]]:
    """Neighbouring bits of one field as (field, begin, end)."""
    runs: list[tuple[str, float, float]] = []
    for bit in bits:
        if runs and runs[-1][0] == bit.field:
            runs[-1] = (bit.field, runs[-1][1], bit.end)
        else:
            runs.append((bit.field, bit.start, bit.end))
    return runs


def draw_can(capture: Capture, reading: can.CanReading, timing: can.CanTiming) -> Figure:
    """Both wires, their difference with the sample points, every bit with the stuffed ones in red, and the fields."""
    us = 1e6
    fig, (wires, diff, strip) = _figure(8.2, 5.0, (1.5, 1.7, 1.9))
    times = capture.times * us
    _screen(wires, 1.0, 4.0, "V", (1.5, 2.5, 3.5))
    wires.plot(times, capture["CANH"], color=GOLD, linewidth=1.1)
    wires.plot(times, capture["CANL"], color=CYAN, linewidth=1.1)
    end = reading.bits[-1].end * us
    for text, level, color in (("CANH", 3.4, GOLD), ("CANL", 1.35, CYAN)):
        wires.text(0.008, level, text, color=color, fontsize=9, transform=wires.get_yaxis_transform())
    volts = capture["CANH"] - capture["CANL"]
    _screen(diff, -0.6, 2.7, "H - L", (0, 0.9, 2))
    diff.plot(times, volts, color=GREEN, linewidth=1.2)
    diff.axhspan(0.5, 0.9, color="white", alpha=0.13, linewidth=0)
    for bit in reading.bits:
        level = float(np.interp(bit.sample, capture.times, volts))
        diff.plot(
            [bit.sample * us], [level], "o", color=STUFFED if bit.stuff else GOLD, markersize=3.6, markeredgewidth=0
        )
    _paper(strip, 4, last=True)
    for row, name in enumerate(("bits", "field", "value")):
        _side(strip, row, name)
    for bit in reading.bits:
        _box(strip, bit.start * us, bit.end * us, 0, str(bit.value), STUFFED if bit.stuff else CAN_COLORS[bit.field], 7)
    names = {
        "CRC_DEL": "",
        "ACK_DEL": "",
        "SOF": "S",
        "ACK": "A",
        "RTR": "R",
        "IDE": "I",
        "R0": "0",
        "R1": "1",
        "SRR": "S",
    }
    frame = reading.frame
    values = {}
    if frame is not None:
        width = "08X" if frame.extended else "03X"
        values = {"ID": f"0x{frame.id:{width}}", "DLC": str(frame.dlc), "DATA": frame.data.hex(" ").upper()}
        values["CRC"] = f"0x{reading.crc_received:04X}, computed 0x{reading.crc_computed:04X}"
    for name, begin, stop in _runs(reading.bits):
        _box(strip, begin * us, stop * us, 1, names.get(name, name), CAN_COLORS[name], 8)
        if name in values:
            _box(strip, begin * us, stop * us, 2, values[name], CAN_COLORS[name], 8)
    stuffed = [b for b in reading.bits if b.stuff]
    for bit in stuffed:
        strip.annotate(
            "stuffed", ((bit.start + bit.end) / 2 * us, 0.95), ((bit.start + bit.end) / 2 * us, 3.75),
            ha="center", va="center", fontsize=8, color=STUFFED, zorder=0,
            arrowprops={"arrowstyle": "-", "color": STUFFED, "linewidth": 0.9, "shrinkB": 0, "shrinkA": 1},
        )  # fmt: skip
    strip.set_xlabel("us")
    wires.set_xlim(
        max(0.0, reading.start * us - 4.6 * timing.bit_time * us),
        min(capture.duration * us, end + timing.bit_time * us),
    )
    return fig


def _rtu_parts(data: bytes, answer: bool) -> list[tuple[int, str, str]]:
    """Fields of a read request or of its answer as (bytes, text, colour)."""
    parts = [(1, f"slave\n{data[0]}", ADDRESS), (1, f"func\n{data[1]}", CONTROL)]
    if answer:
        parts.append((1, f"bytes\n{data[2]}", CONTROL))
        body = data[3:-2]
        parts += [
            (2, f"{body[i : i + 2].hex().upper()}\n'{printable(body[i : i + 2])}'", DATA)
            for i in range(0, len(body), 2)
        ]
    else:
        parts.append((2, f"address\n{int.from_bytes(data[2:4], 'big')}", DATA))
        parts.append((2, f"count\n{int.from_bytes(data[4:6], 'big')}", DATA))
    return [*parts, (2, f"CRC\n{data[-2:].hex(' ').upper()}", CHECK)]


def draw_modbus(
    capture: Capture, question: modbus.RtuFrame, answer: modbus.RtuFrame, config: uart.UartConfig
) -> Figure:
    """A question and its answer with the fields of both frames and the silence between them."""
    ms = 1e3
    fig, (ask, reply, strip) = _figure(8.2, 4.2, (1.1, 1.1, 1.35))
    for ax, name, color in ((ask, "BRIDGE", CYAN), (reply, "LOCK", GREEN)):
        _screen(ax, -0.7, 4.0, "", (0, 3.3))
        ax.plot(capture.times * ms, capture[name], color=color, linewidth=0.9)
        ax.text(0.006, 0.09, name.lower(), color=color, fontsize=9, transform=ax.transAxes)
    _paper(strip, 1, last=True)
    char = config.char_time
    for frame, is_answer in ((question, False), (answer, True)):
        at = frame.start
        for count, text, color in _rtu_parts(frame.data, is_answer):
            _box(strip, at * ms, (at + count * char) * ms, 0, text, color, 7.5)
            at += count * char
    begin, end = question.end * ms, answer.start * ms
    reply.annotate("", (begin, 1.65), (end, 1.65), arrowprops={"arrowstyle": "<->", "color": "white", "linewidth": 1.0})
    pause = (answer.start - question.end) / char
    reply.text(
        (begin + end) / 2, 2.0, f"silence\n{pause:.1f} characters", color="white", fontsize=8, ha="center", va="bottom"
    )
    strip.set_xlabel("ms")
    ask.set_xlim(max(0.0, question.start * ms - 1.5), min(capture.duration, answer.end + 1.5e-3) * ms)
    return fig


def text_scope(capture: Capture, columns: int = 96, names: Sequence[str] | None = None) -> str:
    """The capture as lines of text, one row per channel. A column in which the line moves more than once is shaded."""
    rows = []
    names = list(names or capture.channels)
    margin = max(len(n) for n in names)
    limits = np.linspace(0, capture.samples, min(columns, capture.samples) + 1).astype(int)
    for name in names:
        volts = capture[name]
        state = schmitt(volts, auto_threshold(volts))
        marks = []
        for a, b in pairwise(limits):
            part = state[a : max(b, a + 1)]
            moves = int(np.count_nonzero(part[1:] != part[:-1]))
            marks.append("\u2592" if moves > 1 else "\u2594" if part.mean() >= 0.5 else "\u2581")
        rows.append(f"{name:>{margin}} {''.join(marks)}")
    unit, scale = ("ms", 1e3) if capture.duration >= 1e-3 else ("us", 1e6)
    rows.append(f"{'':>{margin}} 0 {unit}{f'{capture.duration * scale:.4g} {unit}':>{len(limits) - 5}}")
    return "\n".join(rows)
