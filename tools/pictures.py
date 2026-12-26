"""The still pictures: one annotated waveform per protocol, what the decoders survive, SPI clocks, and the stand."""

from __future__ import annotations

import json
import sys
from itertools import groupby
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "style"))

from okna import LIGHT, WHITE, Box, Image, Screen  # noqa: E402
from ostre import Ostry  # noqa: E402
from scenes import (  # noqa: E402
    BLACK,
    CANH,
    CANL,
    CYAN,
    FIELD_COLORS,
    GOLD,
    GREEN,
    INDIGO,
    SEA,
    STEEL,
    VIOLET,
    WIRES,
    Color,
    solve,
)
from scenes import RED as RED_BIT  # noqa: E402
from wires import lit  # noqa: E402
from wykres import CRUST, GRAY, NAVY, RED, okno, plt  # noqa: E402

from buslock import can, spi, uart  # noqa: E402
from buslock.bench import Bench, Wiring  # noqa: E402
from buslock.cli import rtu_pair, short_question  # noqa: E402
from buslock.config import load  # noqa: E402
from buslock.solver import Step  # noqa: E402
from buslock.wave import Capture  # noqa: E402

ASSETS = ROOT / "docs" / "assets"
COURSE = ROOT / "coursework"


STEEL_DARK = (96, 104, 106)
WIDE = 620
"""Units of the protocol pictures. They are narrower than the films, so that the text stays readable on a phone."""

Part = tuple[float, float, str, Color]


def _strip(s: Screen, box: Box, view: tuple[float, float], parts: list[Part], name: str) -> None:
    """A row of coloured boxes on the time axis of the waveform above it."""
    s.text(box.x - 6, box.y + (box.h - 13) // 2, name, "small", BLACK, anchor="ra")
    row = Screen(box.w, box.h, WHITE)
    for begin, end, text, color in parts:
        x0, x1 = (round((t - view[0]) / (view[1] - view[0]) * box.w) for t in (begin, end))
        row.d.rectangle([x0, 0, x1 - 1, box.h - 1], fill=color, outline=WHITE)
        ink = WHITE if color in (INDIGO, SEA, VIOLET, RED_BIT, STEEL_DARK) else BLACK
        lines = text.split("\n")
        for i, line in enumerate(lines):
            font = next((f for f in ("uib", "small") if row.width(line, f) <= x1 - x0 - 2), None)
            if font:
                y = (box.h - 14 * len(lines)) // 2 + 14 * i + 1
                row.text((x0 + x1) // 2, y, line, font, ink, anchor="ma")
    s.im.paste(row.im, (box.x, box.y))


def _wave(s: Screen, box: Box, view: tuple[float, float], capture: Capture, traces: list, reads: list[float]) -> None:
    """Traces one above the other, those with the same slot share a strip. Dotted lines show when a bit is read."""
    s.scope_grid(box, 12, 4)
    slots = 1 + max(slot for *_, slot in traces)
    height = box.h // slots
    a, b = (int(t * capture.rate) for t in view)
    for time in reads:
        x = box.x + round((time - view[0]) / (view[1] - view[0]) * box.w)
        for y in range(box.y, box.b, 4):
            s.d.point([(x, y), (x, y + 1)], fill=(150, 170, 172))
    for channel, color, low, high, slot in traces:
        place = Box(box.x, box.y + slot * height + 5, box.w, height - 10)
        for shift in (0, 1):
            s.plot(Box(place.x, place.y + shift, place.w, place.h), capture[channel][a:b], color, low, high)
        left = Box(box.x - 60, place.y, 54, height)
        s.text(left.r, place.y + (place.h - 13) // 2 + (0 if slots > 1 else -14 * _side(channel)), channel, "uib",
               BLACK, anchor="ra")  # fmt: skip


def _side(channel: str) -> int:
    return {"CANH": 1, "CANL": -1}.get(channel, 0)


def _paper(height: int, title: str, status: list[str]) -> tuple[Screen, Box]:
    s = Screen(WIDE, height)
    c = s.window(6, 6, WIDE - 12, height - 12, title, "scope", status=status)
    s.rect(c, WHITE)
    return s, Box(c.x + 62, c.y + 6, c.w - 68, c.h - 12)


def protocols() -> None:
    """One picture for each level: the voltage, every bit in the colour of its field, and what it means."""
    steps, bench = solve()
    uart_picture(steps)
    spi_picture(steps)
    can_picture()
    modbus_picture(bench)


def uart_picture(steps: list[Step]) -> None:
    """The two characters of the first key with start, data, parity and stop bit."""
    step = next(s for s in reversed(steps) if (s.level, s.action) == (1, "read"))
    line, capture = step.settings, step.capture
    at = bytes(c.value & 255 for c in step.decoded).index(b"KEY=") + 4
    chars = step.decoded[at : at + 2]
    bit = line.bit_time
    view = (chars[0].start - 0.5 * bit, chars[-1].end + 0.5 * bit)
    bits, fields, values, reads = [], [], [], []
    for char in chars:
        ends = [char.start + k * bit for k in range(12)]
        for k, value in enumerate(uart.char_bits(char.value, line)):
            color = STEEL if k in (0, 10) else GOLD if k < 9 else VIOLET
            bits.append((ends[k], ends[k + 1], str(value), color))
            reads.append((ends[k] + ends[k + 1]) / 2)
        fields += [(ends[0], ends[1], "S", STEEL), (ends[1], ends[9], "8 data bits, the lowest first", GOLD),
                   (ends[9], ends[10], "P", VIOLET), (ends[10], ends[11], "E", STEEL)]  # fmt: skip
        values.append((ends[0], ends[11], f'0x{char.value:02X} = "{chr(char.value)}"', INDIGO))
    key = "".join(chr(c.value) for c in chars)
    status = ["9600 8E1", f"two letters of KEY={key}", "S start, P parity, E stop, 104 us each"]
    s, b = _paper(258, "level 1, UART", status)
    _wave(s, Box(b.x, b.y, b.w, 104), view, capture, [("LOCK", GREEN, -0.4, 3.7, 0)], reads)
    for i, (name, parts) in enumerate((("bits", bits), ("fields", fields), ("byte", values))):
        _strip(s, Box(b.x, b.y + 110 + i * 26, b.w, 24), view, parts, name)
    s.save(ASSETS / "uart.png")


def spi_picture(steps: list[Step]) -> None:
    """The two words of the second key on all four wires."""
    step = next(s for s in reversed(steps) if (s.level, s.action) == (2, "read"))
    line, capture = step.settings, step.capture
    at = bytes(w.somi for w in step.decoded).index(b"KEY=", 8) + 4
    found = step.decoded[at : at + 2]
    half = line.bit_time / 2
    view = (found[0].start - 3 * half, found[-1].end + 3 * half)
    rows: dict[str, list[Part]] = {"SIMO": [], "SOMI": [], "words": []}
    for word in found:
        for name, value, color in (("SIMO", word.simo, STEEL), ("SOMI", word.somi, GOLD)):
            for time, digit in zip(word.reads, spi.word_bits(value, line), strict=True):
                rows[name].append((time - half, time + half, str(digit), color))
        text = f'out 0x{word.simo:02X}, in 0x{word.somi:02X} = "{chr(word.somi)}"'
        rows["words"].append((word.reads[0] - half, word.reads[-1] + half, text, INDIGO))
    status = ["500 kbit/s, mode 1", "dotted: a falling edge of the clock, here both sides read a bit"]
    s, b = _paper(320, "level 2, SPI", status)
    traces = [(name, color, -0.3, 3.6, i) for i, (name, color) in enumerate(WIRES.items())]
    _wave(s, Box(b.x, b.y, b.w, 168), view, capture, traces, [t for w in found for t in w.reads])
    for i, (name, parts) in enumerate(rows.items()):
        _strip(s, Box(b.x, b.y + 174 + i * 26, b.w, 24), view, parts, name)
    s.save(ASSETS / "spi.png")


def can_picture(text: str = "3E9#1F") -> None:
    """A whole frame with the stuffed bits in red."""
    clock = can.CanTiming(250e3, **can.FINE)
    bench = Bench(load(), Wiring(noise=0.05), 3)
    bench.lock.level = 3
    capture, _ = bench.can_send(can.CanFrame.parse(text), clock)
    (reading,) = can.decode(can.difference(capture), capture.rate, clock, can.DIFFERENTIAL)
    frame, bits = reading.frame, []
    fields: list[Part] = []
    names = {"SOF": "S", "ID": "identifier", "RTR": "flags", "DLC": "length", "DATA": "data", "CRC": "checksum",
             "ACK": "A", "EOF": "end"}  # fmt: skip
    group = {"IDE": "RTR", "R0": "RTR", "CRC_DEL": "EOF", "ACK_DEL": "EOF"}
    for name, part in groupby(reading.bits, key=lambda b: group.get(b.field, b.field)):
        run = list(part)
        bits += [(b.start, b.end, str(b.value), RED_BIT if b.stuff else FIELD_COLORS[b.field]) for b in run]
        fields.append((run[0].start, run[-1].end, names[name] if len(run) > 1 or name in ("SOF", "ACK") else "",
                       FIELD_COLORS[name]))  # fmt: skip
    value = {"identifier": f"{frame.id:03X}", "flags": "data", "length": f"{frame.dlc}",
             "data": frame.data.hex().upper(),
             "checksum": f"{reading.crc_received:04X}, the same computed"}  # fmt: skip
    values = [(a, b, value[name], color) for a, b, name, color in fields if name in value]
    view = (reading.start - 1.2 * clock.bit_time, reading.end + 0.6 * clock.bit_time)
    stuffed = sum(b.stuff for b in reading.bits)
    status = ["250 kbit/s", f"red: {stuffed} stuffed bits, the receiver drops them", "A: another node has read it"]
    s, b = _paper(272, f"level 3, CAN, frame {text}", status)
    traces = [("CANH", CANH, 1.3, 3.7, 0), ("CANL", CANL, 1.3, 3.7, 0)]
    _wave(s, Box(b.x, b.y, b.w, 118), view, capture, traces, [])
    for i, (name, parts) in enumerate((("bits", bits), ("fields", fields), ("value", values))):
        _strip(s, Box(b.x, b.y + 124 + i * 26, b.w, 24), view, parts, name)
    s.save(ASSETS / "can.png")


def modbus_picture(bench: Bench) -> None:
    """A question for three registers and the answer."""
    line = bench.lock.config.modbus
    capture = bench.modbus_query(short_question(bench), line)
    asked, answered = rtu_pair(capture, line)

    def parts(message, sizes: list[tuple[int, str, Color]]) -> list[Part]:
        step, at, found = (message.end - message.start) / len(message.data), 0, []
        for size, text, color in sizes:
            found.append((message.start + at * step, message.start + (at + size) * step, text, color))
            at += size
        return found

    q, a = asked.data, answered.data
    head = [(1, f"id\n{q[0]}", INDIGO), (1, f"fn\n{q[1]:02d}", SEA)]
    question = [*head, (2, f"from\n{int.from_bytes(q[2:4], 'big')}", GOLD),
                (2, f"count\n{int.from_bytes(q[4:6], 'big')}", GOLD),
                (2, "CRC\n" + q[-2:].hex(" ").upper(), VIOLET)]  # fmt: skip
    body = [a[i : i + 2] for i in range(3, len(a) - 2, 2)]
    answer = [*head, (1, f"len\n{a[2]}", SEA), *((2, f'{r.hex().upper()}\n"{r.decode()}"', GOLD) for r in body),
              (2, "CRC\n" + a[-2:].hex(" ").upper(), VIOLET)]  # fmt: skip
    pause = (asked.end, answered.start, "silence\n3.5 characters", LIGHT)
    char = line.char_time
    view = (asked.start - 0.6 * char, answered.end + 0.6 * char)
    s, b = _paper(240, "level 4, Modbus RTU", ["9600 8E1", "a question for three registers, two letters in each"])
    _wave(
        s, Box(b.x, b.y, b.w, 120), view, capture, [("BRIDGE", CYAN, -0.4, 3.7, 0), ("LOCK", GREEN, -0.4, 3.7, 1)], []
    )
    _strip(s, Box(b.x, b.y + 126, b.w, 44), view, [*parts(asked, question), pause, *parts(answered, answer)], "bytes")
    s.save(ASSETS / "modbus.png")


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


LEGEND = (
    ((90, 255, 150), "red, blue", "UART and Modbus", "SCI_B, GPIO 18 and 19"),
    ((255, 205, 90), "black", "SPI clock", "SPI_A, GPIO 60"),
    ((255, 157, 181), "white, short", "SPI chip select", "SPI_A, GPIO 61"),
    ((110, 215, 255), "green, brown", "SPI data, both ways", "SPI_A, GPIO 58 and 59"),
    ((255, 214, 70), "red, yellow", "CANH and CANL", "CAN_B, header J12"),
    ((235, 235, 235), "white, long", "ground", ""),
)


def stand() -> None:
    """The boards with their wires named, and the model of the bridge."""
    s = Ostry(840, 470)
    c = s.window(8, 8, 392, 454, "boards.jpg", "camera_photo",
                 status=["left: bridge, LAUNCHXL-F28379D", "right: lock, LAUNCHXL-F280049C"])  # fmt: skip
    box = Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2)
    s.foto(box, lit((0, 215, 1600, 215 + round(1600 * box.h / box.w)), (2 * box.w, 2 * box.h), None))
    status = ["pins: our Simulink settings, CAN: names on the boards"]
    c = s.window(408, 8, 424, 196, "wires.txt", "notepad", status=status)
    s.sunken(c)
    for i, (color, wires, what, pins) in enumerate(LEGEND):
        y = c.y + 9 + i * 23
        s.d.rectangle([c.x + 10, y + 1, c.x + 24, y + 13], fill=color, outline=BLACK)
        s.text(c.x + 34, y, wires, "uib")
        s.text(c.x + 124, y, what, "ui")
        s.text(c.x + 264, y, pins, "ui")
    c = s.window(
        408, 212, 424, 250, "most.slx", "chart", active=False, status=["one direction of the bridge in Simulink"]
    )
    box = Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2)
    model = Image.open(COURSE / "diagrams" / "model_most.png").convert("RGB")
    size = (2 * box.w, round(model.height * 2 * box.w / model.width))
    page = Image.new("RGB", (2 * box.w, 2 * box.h), WHITE)
    page.paste(model.resize(size, Image.LANCZOS), (0, max(0, (page.height - size[1]) // 2)))
    s.foto(box, page)
    Image.fromarray(s.gotowa()).save(ASSETS / "stand.png", optimize=True)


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
