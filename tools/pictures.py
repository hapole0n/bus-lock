"""The still pictures: one annotated waveform per protocol, what the decoders survive, SPI clocks, and the stand."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "style"))

from okna import BLACK, GREEN, Box, Image, Screen  # noqa: E402
from wykres import CRUST, GRAY, NAVY, RED, okno, plt  # noqa: E402

from buslock import scope, timing  # noqa: E402
from buslock.bench import Bench, Wiring  # noqa: E402
from buslock.cli import interesting, rtu_pair, short_question  # noqa: E402
from buslock.config import load  # noqa: E402
from buslock.solver import Solver  # noqa: E402

ASSETS = ROOT / "docs" / "assets"
COURSE = ROOT / "coursework"


def protocols() -> None:
    """The four waveforms with bits, fields and values under them."""
    bench = Bench(load(), Wiring(noise=0.06), 3)
    steps = list(Solver(bench).steps())
    capture, step = interesting(steps, 1)
    figure = scope.draw_uart(capture, step.decoded, step.settings)
    okno(figure, ASSETS / "uart.png", "level 1, UART", "scope", ["9600 8E1", "S start bit, P parity bit, E stop bit"])
    capture, step = interesting(steps, 2)
    figure = scope.draw_spi(capture, step.decoded, step.settings)
    okno(figure, ASSETS / "spi.png", "level 2, SPI", "scope", ["500 kbit/s, mode 1", "dashed: bits are read here"])
    capture, step = interesting(steps, 3)
    figure = scope.draw_can(capture, step.decoded[0], step.settings)
    okno(figure, ASSETS / "can.png", "level 3, CAN", "scope", ["250 kbit/s", "red: stuffed bits, dots: sample points"])
    line = bench.lock.config.modbus
    capture = bench.modbus_query(short_question(bench), line)
    figure = scope.draw_modbus(capture, *rtu_pair(capture, line), line)
    okno(figure, ASSETS / "modbus.png", "level 4, Modbus RTU", "scope", ["9600 8E1", "a question for three registers"])


def noise_and_clock(results: dict) -> None:
    """How much noise and how wrong a clock the decoders survive, against the limits from theory."""
    fig, (left, right) = plt.subplots(1, 2, figsize=(8.2, 3.5), width_ratios=(1.15, 1))
    noise = results["noise"]
    solid, dashed = "-", (0, (3, 2))
    rows = {
        "uart": (NAVY, solid, "UART, mean\nover the bit", 1.99, 70, "right"),
        "uart, one sample per bit": (NAVY, dashed, "UART, one\nsample per bit", 0.95, 11, "right"),
        "can, pair": (CRUST, solid, "CAN,\nboth wires", 1.27, 57, "right"),
        "can, one wire": (CRUST, dashed, "CAN,\none wire", 0.36, 26, "right"),
    }
    for name, (color, style, label, x, y, side) in rows.items():
        share = [100 * v for v in noise["share"][name]]
        left.plot(noise["volts_rms"], share, color=color, linestyle=style)
        left.text(x, y, label, fontsize=8.5, ha=side, va="bottom")
    left.set(title="White noise", xlabel="V RMS, on a 3.3 V line or 2 V of CAN", ylabel="read correctly, %")
    left.set(xlim=(0, 2), ylim=(0, 104))

    clock, can_clock = results["uart_clock_error"]["formats"], results["can_clock_error"]["timings"]
    bars = [(f"UART {k}", v["all_correct_from"], v["all_correct_to"], v["limit"], NAVY) for k, v in clock.items()]
    names = {
        "class: 5, 4, SJW 2": "CAN, as in class\nsample at 60 %",
        "same with SJW 4": "CAN, SJW 4\nsample at 60 %",
        "87.5 %: 13, 2, SJW 2": "CAN, SJW 2\nsample at 87.5 %",
    }
    bars += [(names[k], v["all_read_from"], v["all_read_to"], v["guaranteed"], CRUST) for k, v in can_clock.items()]
    for y, (_, low, high, limit, color) in enumerate(bars):
        right.barh(y, 100 * (high - low), left=100 * low, height=0.5, color=color)
        for side in (-limit, limit):
            right.plot([100 * side] * 2, [y - 0.36, y + 0.36], color=RED, linewidth=2)
    right.set_yticks(range(len(bars)), [b[0] for b in bars], fontsize=8)
    right.invert_yaxis()
    right.grid(axis="y", visible=False)
    right.set(title="Clock error with nothing lost", xlabel="%, red: limit from the formula", xlim=(-6, 6))
    okno(fig, ASSETS / "noise_and_clock.png", "noise_and_clock.csv", "chart",
         ["1000 characters or 100 frames per point on the left", "data: results.json"])  # fmt: skip


def spi_clock(results: dict) -> None:
    """The rates that every LSPCLK divider can reach."""
    rows = results["class_settings"]["spi_500_kbit"]
    fig, ax = plt.subplots(figsize=(8.2, 2.9))
    for y, row in enumerate(rows):
        low, high = row["slowest_kbit"], row["fastest_kbit"]
        ax.barh(y, high - low, left=low, height=0.55, color=NAVY if row["spibrr"] else GRAY)
        text = f"SPIBRR {row['spibrr']}" if row["spibrr"] else "500 kbit/s is out of reach"
        if row["divider"] == 4:
            text += ", used in class"
        ax.text(high * 1.12, y, text, va="center", fontsize=8.5)
    ax.axvline(500, color=RED, linewidth=1.6)
    ax.set_xscale("log")
    ax.set_xlim(90, 400_000)
    ax.set_xticks([100, 500, 1000, 10_000, 50_000], ["100", "500", "1,000", "10,000", "50,000"])
    ax.minorticks_off()
    ax.set_yticks(range(len(rows)), [f"/{r['divider']}  {200 / r['divider']:.4g} MHz" for r in rows], fontsize=8.5)
    ax.invert_yaxis()
    ax.grid(axis="y", visible=False)
    ax.set(xlabel="SPI rate, kbit/s", ylabel="LSPCLK = 200 MHz / n")
    okno(fig, ASSETS / "spi_clock.png", "spi_clock.csv", "chart",
         ["rate = LSPCLK / (SPIBRR + 1)", "SPIBRR from 3 to 127"])  # fmt: skip


def _fitted(path: Path, crop: tuple[int, int, int, int], size: tuple[int, int]) -> Image.Image:
    return Image.open(path).convert("RGB").crop(crop).resize(size, Image.LANCZOS)


def stand() -> None:
    """The boards, the model of the bridge, and its clock settings recomputed."""
    s = Screen(840, 412)
    pictures = []
    c = s.window(8, 8, 318, 396, "stand.jpg", "camera_photo", status=["left: bridge, F28379D", "right: lock, F280049C"])
    pictures.append((Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), "photos/stanowisko.jpg", (12, 0, 1588, 1931)))
    c = s.window(334, 8, 498, 230, "most.slx", "chart", active=False, status=["Simulink, one direction of the bridge"])
    pictures.append((Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), "diagrams/model_most.png", (0, 0, 1725, 0)))
    c = s.window(334, 246, 498, 158, "buslock timing class", "term", active=False)
    s.rect(Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), BLACK)
    lines = [f"{'module':<14}{'clock':>7}{'wanted':>9}{'register':>10}{'rate':>9}  formula"]
    for row in timing.CLASS_SETTINGS:
        numbers = f"{row.clock / 1e6:>3g} MHz{row.wanted:>9.0f}{row.register:>10}{row.rate:>9}"
        lines.append(f"{row.module:<14}{numbers}  {'same' if row.agrees else 'differs'}")
    for i, text in enumerate(lines):
        s.text(c.x + 7, c.y + 7 + i * 17, text, "mono", GREEN if i else (150, 158, 160), 13)
    big = s.big(2)
    for box, name, (x0, y0, x1, y1) in pictures:
        size = (box.w * 2, box.h * 2)
        y1 = y1 or round((x1 - x0) * size[1] / size[0])
        big.paste(_fitted(COURSE / name, (x0, y0, x1, y1), size), (box.x * 2, box.y * 2))
    big.save(ASSETS / "stand.png")


def main() -> None:
    """Draws everything, the charts from results.json."""
    results = json.loads((ROOT / "results.json").read_text(encoding="utf-8"))
    ASSETS.mkdir(parents=True, exist_ok=True)
    protocols()
    noise_and_clock(results)
    spi_clock(results)
    stand()
    for path in sorted(ASSETS.glob("*.png")):
        print(f"{path.name:<16}{Image.open(path).size}  {path.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main()
