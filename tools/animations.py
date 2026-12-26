"""The moving pictures: the banner, the whole solve on a rolling scope, and one CAN frame read bit by bit."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from itertools import groupby
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "style"))

import film
from ikony import icon
from okna import GRAY, GRID, LIGHT, NAVY, SCOPE, SHADOW, Box, Image, Screen
from scenes import (
    BLACK,
    CYAN,
    FIELD_COLORS,
    GOLD,
    GREEN,
    INDIGO,
    RED,
    SEA,
    VIOLET,
    WHITE,
    Color,
    Scene,
    all_scenes,
    key_scenes,
    solve,
)

from buslock import can
from buslock.bench import Bench, Wiring
from buslock.config import load
from buslock.crc import crc15_steps
from buslock.wave import Capture

NAMES = ("UART", "SPI", "CAN", "Modbus")
DIM = (110, 130, 134)


def code(s: Screen, x: int, y: int, text: str, color: Color = GREEN, anchor: str = "la") -> None:
    """Text of the scope and of the terminal, in the size in which 6 and G, V and Y differ."""
    s.text(x, y, text, "mono", color, 13, anchor)


def duration(seconds: float) -> str:
    """2e-05 becomes ``20 us``."""
    return f"{seconds * 1e3:g} ms" if seconds >= 1e-3 else f"{seconds * 1e6:g} us"


def scope(s: Screen, scene: Scene, screen: Box, strip: Box, now: float) -> None:
    """Traces up to the moment ``now`` at the right border, and boxes for everything that is complete by then."""
    s.scope_grid(screen, 10, 6)
    first, rate = now - scene.span, scene.capture.rate
    a, b = int(max(0, first * rate)), int(min(scene.capture.samples, now * rate))
    top, slots = screen.y + 18, scene.slots
    height = (screen.b - top - 3) // slots
    if b - a > 4:
        left, right = (screen.x + round((t / rate - first) / scene.span * screen.w) for t in (a, b))
        for trace in scene.traces:
            place = Box(left, top + trace.slot * height, right - left, height - (2 if slots > 1 else 0))
            volts = scene.capture[trace.channel][a:b]
            glow = tuple(v // 3 for v in trace.color)
            s.plot(Box(place.x, place.y + 1, place.w, place.h), volts, glow, trace.low, trace.high)
            s.plot(place, volts, trace.color, trace.low, trace.high)
    s.rect(Box(screen.x, screen.y, screen.w, 16), SCOPE)
    code(s, screen.x + 4, screen.y + 1, scene.title, GOLD)
    code(s, screen.r - 4, screen.y + 1, f"{duration(scene.per_division)}/div", DIM, "ra")
    s.d.line([(screen.x, screen.y + 16), (screen.r - 1, screen.y + 16)], fill=GRID)
    for trace in scene.traces:
        if len(scene.traces) == 1:
            break
        x, y = screen.x + 3, top + trace.slot * height + 1
        if slots == 1:
            y = top + 1 if trace is scene.traces[0] else screen.b - 14
        s.rect(Box(screen.x, y, 6 + s.width(trace.channel, "small"), 12), SCOPE)
        s.text(x, y, trace.channel, "small", trace.color)

    row = Screen(strip.w, strip.h, BLACK)
    for mark in scene.marks:
        if mark.end > now or mark.end < first:
            continue
        x0, x1 = (round((t - first) / scene.span * strip.w) for t in (mark.begin, mark.end))
        if mark.fill == RED:
            row.d.rectangle([x0 + 1, strip.h - 6, x1 - 1, strip.h - 3], fill=RED)
            continue
        row.d.rectangle([x0, 1, x1 - 1, strip.h - 2], fill=mark.fill, outline=BLACK)
        if mark.text and x1 - x0 >= row.width(mark.text, "mono", 13) + 1:
            code(row, (x0 + x1 + 1) // 2, (strip.h - 14) // 2, mark.text, mark.ink, "ma")
    s.im.paste(row.im, (strip.x, strip.y))


def wrapped(text: str, width: int) -> list[str]:
    """Text broken at spaces into lines of at most ``width`` characters."""
    rows = [""]
    for word in text.split(" "):
        if rows[-1] and len(rows[-1]) + 1 + len(word) > width:
            rows.append(word)
        else:
            rows[-1] = f"{rows[-1]} {word}".strip()
    return rows


def blinks(level: int, frame: int, period: int = 4) -> bool:
    """The LED of the lock goes on once for every level, then rests."""
    place = frame % (period * (level + 2))
    return place < period * level and place % period < period // 2


def locks(s: Screen, x: int, y: int, opened: int, frame: int, active: bool) -> None:
    """The window with the four locks and the LED that blinks the number of the level."""
    status = [f"{opened} of 4 open", "F280049C, simulated", "LED"]
    c = s.window(x, y, 268, 226, "lock.exe", "lock", active=active, status=status)
    for k, name in enumerate(NAMES):
        cell = Box(c.x + 4 + (k % 2) * 128, c.y + 3 + (k // 2) * 88, 124, 85)
        s.sunken(cell, LIGHT if k < opened else GRAY)
        picture = icon("lock_open" if k < opened else "lock", 32).resize((64, 64), Image.NEAREST)
        s.im.paste(picture, (cell.x + 30, cell.y + 2), picture)
        s.text(cell.x + 62, cell.y + 68, f"{k + 1} {name}", "uib", BLACK if k <= opened else SHADOW, anchor="ma")
    on = blinks(min(4, opened + 1), frame)
    lamp = [c.r - 22, y + 226 - 18, c.r - 12, y + 226 - 8]
    s.d.ellipse(lamp, fill=(70, 160, 255) if on else (24, 44, 80), outline=BLACK)
    if on:
        s.d.point([(lamp[0] + 3, lamp[1] + 3), (lamp[0] + 4, lamp[1] + 3), (lamp[0] + 3, lamp[1] + 4)], fill=WHITE)


def write(shots: Sequence[Screen], path: Path, ms: int | list[int], scale: int = 2) -> None:
    """Writes the GIF and says how large it is."""
    colors, _, size = film.save_gif(shots, path, ms, k=scale)
    print(f"{path.name}: {len(shots)} frames, {colors} colours, {size / 1e6:.2f} MB")


def banner(path: Path) -> None:
    """Name of the project, a rolling scope with the decoded bytes, and four locks that open one after another."""
    steps, _ = solve()
    base = Screen(840, 280)
    status = ["TI C2000", "November 2026"]
    c = base.window(10, 10, 292, 236, "bus-lock", "lock", menu=["File", "View", "Help"], status=status)
    base.text(c.x + 10, c.y + 4, "Bus Lock", "h1", NAVY)
    base.lines(c.x + 11, c.y + 50, ["Four locks, four protocols,", "opened from raw samples."], "lead", step=19)
    facts = {"scope": "UART, SPI, CAN, Modbus RTU", "lock": "every message hides the next key",
             "board": "first done on two LaunchPads"}  # fmt: skip
    for i, (name, text) in enumerate(facts.items()):
        base.icon(name, c.x + 11, c.b - 62 + i * 20, 16)
        base.text(c.x + 34, c.b - 60 + i * 20, text, "ui")

    shots: list[Screen] = []
    scenes = key_scenes(steps)
    for opened, scene in enumerate(scenes):
        rolling, hold = (30, 18) if scene is scenes[-1] else (19, 5)
        for i in range(rolling + hold):
            now, done = scene.now(min(1.0, i / (rolling - 1))), i >= rolling
            s = base.copy()
            bar = [f"level {scene.level}", scene.title]
            c = s.window(298, 16, 268, 226, "scope.exe", "scope", active=not done, status=bar)
            scope(s, scene, Box(c.x + 1, c.y + 1, c.w - 2, 110), Box(c.x + 1, c.y + 112, c.w - 2, 20), now)
            screen = Box(c.x + 1, c.y + 133, c.w - 2, c.b - c.y - 134)
            s.rect(screen, BLACK)
            for k, row in enumerate(wrapped(scene.text if done else scene.heard(now), 31)[:3]):
                code(s, screen.x + 5, screen.y + 3 + k * 14, row)
            locks(s, 569, 24, opened + done, len(shots), active=done)
            items = [("lock", "bus-lock"), ("scope", "scope.exe"), ("lock_open" if done else "lock", "lock.exe")]
            s.taskbar(items, "16.11.2026", active=2 if done else 1)
            shots.append(s)
    write(shots, path, 110)


FRAMES = {(1, "detect"): 14, (1, "read"): 26, (2, "read"): 26, (3, "read"): 2, (4, "read"): 24}


def solve_film(path: Path) -> None:
    """Every step of the solver: the waveform it looks at, the bytes in it, the log, and the locks."""
    steps, bench = solve()
    shots: list[Screen] = []
    log: list[tuple[str, Color]] = []
    keys: list[tuple[str, str]] = []
    opened, message, samples, power_on = 0, "", 0, steps[0].capture.start
    for step, scene, text in all_scenes(steps):
        frames = FRAMES.get((step.level, step.action), 7)
        pieces = step.level == 3 and step.action == "read"
        so_far = message
        for i in range(frames):
            now, last = scene.now(i / (frames - 1)), i == frames - 1
            if pieces:
                message = so_far + "".join(r.frame.data.rstrip(b"\0").decode() for r in step.decoded)
                line = message
            else:
                line = text if last or not scene.letters else scene.heard(now)
                line = line if last or step.action != "detect" else "measuring the time between edges"
            rows = _rows(step.level, step.action, line)
            clock = step.capture.start - power_on + (now if scene.begin < scene.end else step.capture.duration)
            shots.append(_desk(scene, now, [*log, *rows], keys, opened, len(shots), clock, samples))
        samples += step.capture.samples * len(step.capture.channels) if step.action != "ask" else 0
        if step.action in ("key", "read") and (step.action == "key" or step.level == 4):
            keys.append((NAMES[step.level - 1], text.split(",")[0].upper() if step.level < 4 else "all registers read"))
            opened += 1
        if not pieces or message.endswith(message_end(steps)):
            log += _rows(step.level, step.action, message if pieces else text)
    for _ in range(26):
        shots.append(_desk(scene, scene.now(1.0), log, keys, opened, len(shots), bench.elapsed, samples))
    write(shots, path, 110)


def message_end(steps: Sequence) -> str:
    """The last letters of the CAN message."""
    last = [s for s in steps if s.level == 3 and s.action == "read"][-1]
    return last.decoded[0].frame.data.rstrip(b"\0").decode()


def _rows(level: int, action: str, text: str) -> list[tuple[str, Color]]:
    parts = wrapped(text, 56)
    color = GOLD if action in ("key", "knock", "ask") else GREEN
    return [(f"{level} {action:<7}{part}" if i == 0 else f"{'':<9}{part}", color) for i, part in enumerate(parts)]


def _desk(scene: Scene, now: float, log, keys, opened: int, frame: int, clock: float, samples: int) -> Screen:
    """One picture of the long film."""
    s = Screen(840, 470)
    c = s.window(8, 8, 550, 266, "scope.exe", "scope", status=[f"level {scene.level}", scene.title])
    scope(s, scene, Box(c.x + 1, c.y + 1, c.w - 2, c.h - 25), Box(c.x + 1, c.b - 23, c.w - 2, 22), now)
    locks(s, 564, 8, opened, frame, active=False)
    c = s.window(8, 280, 550, 156, "solve.log", "term", active=False)
    s.rect(Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), BLACK)
    room = (c.h - 6) // 14
    for i, (text, color) in enumerate(log[-room:]):
        code(s, c.x + 6, c.y + 3 + i * 14, text, color)
    c = s.window(564, 240, 268, 196, "keys.txt", "key", active=False,
                 status=[f"{clock * 1000:5.1f} ms on the bus", f"{samples:,} samples"])  # fmt: skip
    s.sunken(Box(c.x, c.y, c.w, c.h))
    for i, name in enumerate(NAMES):
        y = c.y + 8 + i * 33
        s.text(c.x + 8, y, f"{i + 1} {name}", "uib", BLACK if i < len(keys) else SHADOW)
        code(s, c.x + 20, y + 14, keys[i][1] if i < len(keys) else "?", NAVY if i < len(keys) else SHADOW)
    items = [("scope", "scope.exe"), ("term", "solve.log"), ("lock_open" if opened == 4 else "lock", "lock.exe"),
             ("key", "keys.txt")]  # fmt: skip
    s.taskbar(items, f"{clock * 1000:.0f} ms", active=0)
    return s


GROUPS = (
    ("identifier", ("ID",), INDIGO), ("flags", ("RTR", "IDE", "R0"), SEA), ("length", ("DLC",), SEA),
    ("data", ("DATA",), GOLD), ("CRC", ("CRC",), VIOLET), ("acknowledge", ("ACK",), GREEN),
)  # fmt: skip


def can_film(path: Path, text: str = "3E9#1F") -> None:
    """A frame with one stuffed bit in the identifier, the length, the data and the checksum, read bit by bit."""
    clock = can.CanTiming(250e3, **can.FINE)
    config = load()
    bench = Bench(config, Wiring(noise=0.05), 3)
    bench.lock.level = 3
    capture, heard = bench.can_send(can.CanFrame.parse(text), clock)
    (reading,) = can.decode(can.difference(capture), capture.rate, clock, can.DIFFERENTIAL)
    if not heard or reading.frame is None:
        raise RuntimeError("the frame did not get through")
    bits = reading.bits
    margin = 2.5 * clock.bit_time
    view = capture.cut(reading.start - margin, reading.end + margin)
    shift = view.start - capture.start
    width = 816 / (view.duration / clock.bit_time)
    covered = [b for b in bits if not b.stuff and b.field in ("SOF", "ID", "RTR", "IDE", "R0", "DLC", "DATA")]
    registers = list(crc15_steps(b.value for b in covered))

    shots, times = [], []
    for k in range(len(bits) + 1):
        shots.append(_frame(view, shift, bits[:k], reading, registers, clock, width))
        times.append(600 if k and bits[k - 1].stuff else 130)
    times[0], times[-1] = 700, 4200
    write(shots, path, times)


def _run(bits: Sequence) -> int:
    """How many equal bits stand at the end."""
    lengths = [len(list(group)) for _, group in groupby(b.value for b in bits)]
    return min(5, lengths[-1]) if lengths else 0


def _frame(view: Capture, shift: float, seen, reading: can.CanReading, registers, clock, width: float) -> Screen:
    s = Screen(840, 334)
    total = len(reading.bits)
    last, done = seen[-1] if seen else None, len(seen) == total
    c = s.window(6, 6, 828, 322, "can_frame.exe", "scope",
                 status=["250 kbit/s", "20 samples per bit", f"bit {len(seen)} of {total}"])  # fmt: skip

    def x_of(time: float) -> int:
        return c.x + 2 + round((time - shift) / clock.bit_time * width)

    screen = Box(c.x + 2, c.y + 1, 816, 92)
    s.scope_grid(screen, 16, 4)
    if last and not done:
        s.rect(Box(x_of(last.start), screen.y, x_of(last.end) - x_of(last.start), screen.h),
               (96, 20, 28) if last.stuff else (16, 62, 72))  # fmt: skip
    for name, color in (("CANH", GOLD), ("CANL", CYAN)):
        s.plot(screen.pad(0, 6), view[name], color, 1.2, 3.8)
    s.text(screen.x + 3, screen.y + 1, "CANH", "small", GOLD)
    s.text(screen.x + 3, screen.b - 13, "CANL", "small", CYAN)
    if last and not done:
        x = x_of(last.sample)
        s.d.line([(x, screen.y), (x, screen.b - 1)], fill=WHITE)

    y = screen.b + 1
    s.rect(Box(screen.x, y, 816, 38), BLACK)
    for bit in seen:
        x0, x1 = x_of(bit.start), x_of(bit.end)
        s.d.rectangle([x0 + 1, y + 1, x1 - 1, y + 17], fill=RED if bit.stuff else (30, 44, 50))
        code(s, (x0 + x1 + 2) // 2, y + 2, str(bit.value), WHITE, "ma")
    texts = {"ID": "ID", "DLC": "DLC", "DATA": "DATA", "CRC": "CRC", "EOF": "end", "ACK": "A", "SOF": "S"}
    for name, group in groupby(seen, key=lambda b: b.field):
        part = list(group)
        x0, x1 = x_of(part[0].start), x_of(part[-1].end)
        fill = FIELD_COLORS[name]
        s.d.rectangle([x0 + 1, y + 20, x1 - 1, y + 36], fill=fill)
        if x1 - x0 > s.width(texts.get(name, ""), "uib") + 1:
            ink = WHITE if fill in (INDIGO, SEA, VIOLET) else BLACK
            s.text((x0 + x1 + 1) // 2, y + 22, texts.get(name, ""), "uib", ink, anchor="ma")

    _table(s, Box(c.x + 2, y + 42, 478, c.b - y - 43), seen, reading)
    _checks(s, Box(c.x + 486, y + 42, 332, c.b - y - 43), seen, reading, registers)
    return s


def _table(s: Screen, b: Box, seen: Sequence, reading: can.CanReading) -> None:
    """The fields without the stuffed bits."""
    s.sunken(b)
    s.text(b.x + 8, b.y + 5, "field", "uib", SHADOW)
    s.text(b.x + 108, b.y + 5, "bits without the stuffed ones", "uib", SHADOW)
    s.text(b.x + 330, b.y + 5, "value", "uib", SHADOW)
    frame = reading.frame
    values = {"identifier": f"{frame.id:03X}", "flags": "data, 11 bit identifier", "length": f"{frame.dlc} byte",
              "data": frame.data.hex(" ").upper(), "CRC": f"{reading.crc_received:04X}",
              "acknowledge": "another node has read it"}  # fmt: skip
    for i, (name, parts, color) in enumerate(GROUPS):
        found = [str(bit.value) for bit in seen if bit.field in parts and not bit.stuff]
        whole = {"identifier": 11, "flags": 3, "length": 4, "data": 8 * frame.dlc, "CRC": 15, "acknowledge": 1}[name]
        y = b.y + 22 + i * 17
        s.rect(Box(b.x + 8, y + 2, 9, 9), color if found else LIGHT)
        s.text(b.x + 22, y, name, "ui", BLACK if found else SHADOW)
        lead = whole % 4
        digits = "".join(found)
        spaced = " ".join(filter(None, [digits[:lead], *(digits[j : j + 4] for j in range(lead, len(digits), 4))]))
        code(s, b.x + 108, y - 1, spaced, NAVY)
        if len(found) == whole and name in ("flags", "acknowledge"):
            s.text(b.x + 330, y, values[name], "ui")
        elif len(found) == whole:
            code(s, b.x + 330, y - 1, values[name], BLACK)


def _checks(s: Screen, b: Box, seen: Sequence, reading: can.CanReading, registers: Sequence[int]) -> None:
    """The counter of equal bits and the CRC register."""
    s.sunken(b)
    counted = not seen or seen[-1].field not in ("CRC_DEL", "ACK", "ACK_DEL", "EOF")
    run = _run(seen) if counted else 0
    s.text(b.x + 8, b.y + 5, "equal bits in a row", "uib", SHADOW)
    for i in range(5):
        fill = (GOLD if run == 5 else INDIGO) if i < run else LIGHT
        s.d.rectangle([b.x + 8 + i * 17, b.y + 21, b.x + 21 + i * 17, b.y + 33], fill=fill, outline=BLACK)
    if not counted:
        s.text(b.x + 102, b.y + 21, "no stuffing after the CRC", "uib", SHADOW)
    elif run == 5:
        s.text(b.x + 102, b.y + 21, "five: the next bit is not data", "uib", RED)
    elif seen and seen[-1].stuff:
        s.text(b.x + 102, b.y + 21, "stuffed bit, dropped", "uib", RED)

    s.text(b.x + 8, b.y + 42, "CRC-15 register", "uib", SHADOW)
    fed = sum(not bit.stuff and bit.field in ("SOF", "ID", "RTR", "IDE", "R0", "DLC", "DATA") for bit in seen)
    value = registers[fed - 1] if fed else 0
    for i in range(15):
        one = value >> (14 - i) & 1
        x = b.x + 8 + i * 17
        s.d.rectangle([x, b.y + 58, x + 13, b.y + 72], fill=VIOLET if one else LIGHT, outline=BLACK)
        code(s, x + 7, b.y + 58, str(one), WHITE if one else SHADOW, "ma")
    code(s, b.x + 270, b.y + 58, f"= {value:04X}", BLACK)
    received = [bit.value for bit in seen if bit.field == "CRC" and not bit.stuff]
    if fed == len(registers):
        s.text(b.x + 8, b.y + 82, "computed", "ui")
        code(s, b.x + 66, b.y + 81, f"{registers[-1]:04X}", NAVY)
    if len(received) == 15:
        s.text(b.x + 112, b.y + 82, "received", "ui")
        code(s, b.x + 164, b.y + 81, f"{reading.crc_received:04X}", NAVY)
        s.text(b.x + 8, b.y + 100, "equal, the frame is accepted", "uib", (0, 128, 0))


def main() -> None:
    """Writes all three files, or only the ones that are named."""
    films = {"banner": banner, "solve": solve_film, "can_decode": can_film}
    target = Path(__file__).resolve().parents[1] / "docs" / "assets"
    for name in sys.argv[1:] or films:
        films[name](target / f"{name}.gif")


if __name__ == "__main__":
    main()
