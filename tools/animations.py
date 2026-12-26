"""The moving pictures: the banner, the solve beside the real boards, a game in the terminal, a CAN frame bit by bit."""

from __future__ import annotations

import argparse
import io
import re
import subprocess
import sys
import textwrap
from collections.abc import Sequence
from dataclasses import replace
from itertools import groupby
from math import gcd
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "style"))

import film
from ikony import icon
from okna import GRAY, GRID, LIGHT, NAVY, SCOPE, SHADOW, Box, Image, Screen
from ostre import Ostry, zapisz
from scenes import (
    BLACK,
    CANH,
    CANL,
    CYAN,
    FIELD_COLORS,
    GOLD,
    GREEN,
    INDIGO,
    RED,
    SEA,
    VIOLET,
    WHITE,
    WIRES,
    Color,
    Scene,
    Trace,
    all_scenes,
    characters,
    fields,
    key_scenes,
    padded,
    solve,
    words,
)
from wires import lit

from buslock import can, spi, uart
from buslock.bench import Bench, Wiring
from buslock.config import LockConfig, load, random_lock
from buslock.crc import crc15_steps
from buslock.digitize import LOGIC
from buslock.messages import parse
from buslock.play import Play
from buslock.wave import Capture

NAMES = ("UART", "SPI", "CAN", "Modbus")
DIM = (110, 130, 134)


def code(s: Screen, x: int, y: int, text: str, color: Color = GREEN, anchor: str = "la") -> None:
    """Text of the scope and of the terminal, in the size in which 6 and G, V and Y differ."""
    s.text(x, y, text, "mono", color, 13, anchor)


def duration(seconds: float) -> str:
    """2e-05 becomes ``20 us``."""
    return f"{seconds * 1e3:.3g} ms" if seconds >= 1e-3 else f"{seconds * 1e6:.3g} us"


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


def lamp(s: Screen, x: int, y: int, on: bool) -> None:
    """The LED of the lock, 10 units wide."""
    s.d.ellipse([x, y, x + 10, y + 10], fill=(70, 160, 255) if on else (24, 44, 80), outline=BLACK)
    if on:
        s.d.point([(x + 3, y + 3), (x + 4, y + 3), (x + 3, y + 4)], fill=WHITE)


def row_of_locks(s: Screen, box: Box, opened: int, size: int = 64) -> None:
    """The four locks side by side, green when they are open."""
    step = box.w // 4
    for k, name in enumerate(NAMES):
        cell = Box(box.x + k * step, box.y, step - 2, box.h)
        s.sunken(cell, LIGHT if k < opened else GRAY)
        picture = icon("lock_open" if k < opened else "lock", 32).resize((size, size), Image.NEAREST)
        s.im.paste(picture, (cell.x + (cell.w - size) // 2, cell.y + 3), picture)
        font = "uib" if s.width(name, "uib") < cell.w - 4 else "small"
        s.text(cell.x + cell.w // 2, cell.y + size + 5, name, font, BLACK if k <= opened else SHADOW, anchor="ma")


MP4: list[Path] = []
"""The folder for films in full quality, set by ``--mp4``."""


def film_file(shots: Sequence[Screen], path: Path, ms: int | list[int]) -> None:
    """The same frames as H.264 for the release. ``ffmpeg`` is needed."""
    times = [ms] * len(shots) if isinstance(ms, int) else ms
    beat = gcd(*times)
    size = f"{shots[0].w * 2}x{shots[0].h * 2}"
    command = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        size,
        "-r",
        f"1000/{beat}",
        "-i",
        "-",
    ]
    command += ["-vf", "fps=20", "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p"]
    command += ["-movflags", "+faststart", "-map_metadata", "-1", "-threads", "1", str(path)]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as pipe:
        for shot, time in zip(shots, times, strict=True):
            picture = shot.gotowa().tobytes() if isinstance(shot, Ostry) else shot.big(2).tobytes()
            for _ in range(time // beat):
                pipe.stdin.write(picture)
    if pipe.returncode:
        raise RuntimeError("ffmpeg failed")
    print(f"{path.name}: {path.stat().st_size / 1e6:.2f} MB")


def write(shots: Sequence[Screen], path: Path, ms: int | list[int], quality: int = 80, keys: int = 30) -> None:
    """Writes a GIF for drawings and a WebP for photos, there with a whole picture at least every ``keys`` frames."""
    if MP4:
        film_file(shots, MP4[0] / f"bus_lock_{path.stem}.mp4", ms)
    if path.suffix == ".gif":
        size = film.save_gif(shots, path, ms, k=2)[2]
    else:
        size = zapisz([shot.gotowa() for shot in shots], path, ms, quality, kmax=keys)
    print(f"{path.name}: {len(shots)} frames, {size / 1e6:.2f} MB")


BIT = {1: 1 / 9600, 2: 2e-6, 3: 4e-6, 4: 1 / 9600}
SPEED = {1: (14, 1.4), 2: (14, 1.0), 3: (24, 2.5), 4: (14, 1.4)}
"""Bits that fit on the wire of the photo, and bits by which they move in one frame."""


def photo(s: Ostry, box: Box, crop: tuple[int, int, int], scene: Scene | None, frame: int = 0) -> None:
    """The boards. The crop is x, y and width in photo pixels. A scene puts its bits on the wires, in slow motion."""
    x, y, width = crop
    area = (x, y, x + width, y + round(width * box.h / box.w))
    size = (2 * box.w, 2 * box.h)
    if scene is None:
        s.foto(box, lit(area, size, None))
        return
    span, move = SPEED[scene.level]
    bit = scene.bit or BIT[scene.level]
    begin = min(m.begin for m in scene.marks)
    if scene.begin < scene.end:  # a long message: start where the scope starts
        begin = max(begin, scene.begin - scene.span * 0.2)
    capture = scene.capture
    if scene.level in (1, 4):
        capture = Capture(capture.rate, {t.channel: capture[t.channel] for t in scene.traces})
    from_bridge = ("BRIDGE", "CS", "CLK", "SIMO") + (("CANH", "CANL") if not scene.answer else ())
    s.foto(box, lit(area, size, capture, begin + (4 + frame * move) * bit, span * bit, from_bridge))


BOARDS = (0, 215, 1600)
WIRING = (0, 590, 1600)


def banner(path: Path) -> None:
    """Name and locks, a rolling scope with the decoded bytes, and the boards with the same bits on their wires."""
    steps, _ = solve()
    base = Ostry(840, 280)
    c = base.window(8, 8, 222, 238, "bus-lock", "lock", status=["TI C2000", "November 2026"])
    base.text(c.x + 8, c.y + 3, "Bus Lock", "h0", NAVY, 42)
    base.lines(c.x + 9, c.y + 56, ["Four locks, four protocols,", "opened from raw samples."], "lead", step=18)
    place = Box(c.x + 2, c.b - 86, c.w - 2, 84)

    shots: list[Screen] = []
    scenes = key_scenes(steps)
    for opened, scene in enumerate(scenes):
        rolling, hold = (30, 16) if scene is scenes[-1] else (20, 5)
        for i in range(rolling + hold):
            now, done = scene.now(min(1.0, i / (rolling - 1))), i >= rolling
            s = base.copy()
            row_of_locks(s, place, opened + done)
            bar = [f"level {scene.level}", scene.title, "simulated"]
            c = s.window(236, 8, 286, 238, "scope.exe", "scope", status=bar)
            scope(s, scene, Box(c.x + 1, c.y + 1, c.w - 2, 118), Box(c.x + 1, c.y + 120, c.w - 2, 20), now)
            screen = Box(c.x + 1, c.y + 141, c.w - 2, c.b - c.y - 142)
            s.rect(screen, BLACK)
            for k, row in enumerate(wrapped(scene.text if done else scene.heard(now), 33)[:3]):
                code(s, screen.x + 5, screen.y + 4 + k * 14, row)
            c = s.window(
                528,
                8,
                304,
                238,
                "boards.jpg",
                "camera_photo",
                status=["left: bridge", "right: lock", "photo, light is drawn"],
            )
            finished = done and scene is scenes[-1]
            photo(s, Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), WIRING, None if finished else scene, i)
            items = [
                ("lock_open" if done else "lock", "bus-lock"),
                ("scope", "scope.exe"),
                ("camera_photo", "boards.jpg"),
            ]
            s.taskbar(items, f"{opened + done} of 4", active=1)
            shots.append(s)
    write(shots, path, 110)


FRAMES = {(1, "detect"): 14, (1, "read"): 23, (1, "key"): 10, (2, "read"): 23, (2, "key"): 10, (3, "knock"): 16,
          (3, "read"): 3, (3, "key"): 22, (4, "ask"): 10, (4, "read"): 21}  # fmt: skip


def solve_film(path: Path) -> None:
    """Every step of the solver: the bits on the wires of the photo, the waveform, the log and the locks."""
    steps, bench = solve()
    shots: list[Screen] = []
    log: list[tuple[str, Color]] = []
    opened, message, samples, power_on = 0, "", 0, steps[0].capture.start
    for step, scene, text in all_scenes(steps):
        frames = FRAMES[step.level, step.action]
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
            passed = now if scene.begin < scene.end else step.capture.duration
            if step.action == "ask":  # the capture goes on with the answer, which is the next scene
                passed = scene.marks[-1].end - scene.span
            clock = step.capture.start - power_on + passed
            shot = i + 6 if pieces else i
            shots.append(_desk(scene, now, [*log, *rows], opened, len(shots), clock, samples, shot))
        samples += step.capture.samples * len(step.capture.channels) if step.action != "ask" else 0
        opened += step.action == "key" or (step.action, step.level) == ("read", 4)
        if not pieces or message.endswith(message_end(steps)):
            log += _rows(step.level, step.action, message if pieces else text)
    for _ in range(24):
        shots.append(_desk(scene, scene.now(1.0), log, opened, len(shots), bench.elapsed, samples, None))
    write(shots, path, 110, 50, keys=400)


def message_end(steps: Sequence) -> str:
    """The last letters of the CAN message."""
    last = [s for s in steps if s.level == 3 and s.action == "read"][-1]
    return last.decoded[0].frame.data.rstrip(b"\0").decode()


def _rows(level: int, action: str, text: str) -> list[tuple[str, Color]]:
    parts = wrapped(text, 41)
    color = GOLD if action in ("key", "knock", "ask") else GREEN
    return [(f"{level} {action:<7}{part}" if i == 0 else f"{'':<9}{part}", color) for i, part in enumerate(parts)]


def _desk(
    scene: Scene, now: float, log, opened: int, frame: int, clock: float, samples: int, shot: int | None
) -> Ostry:
    """One picture of the long film. ``shot`` is the number of the frame inside its scene, None at the end."""
    s = Ostry(840, 480)
    c = s.window(6, 6, 398, 440, "boards.jpg", "camera_photo",
                 status=["left: bridge", "right: lock", "the light is drawn: bits in slow motion"])  # fmt: skip
    photo(s, Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), BOARDS, None if shot is None else scene, shot or 0)
    c = s.window(410, 6, 424, 190, "scope.exe", "scope")
    scope(s, scene, Box(c.x + 1, c.y + 1, c.w - 2, c.h - 25), Box(c.x + 1, c.b - 23, c.w - 2, 22), now)
    c = s.window(410, 200, 424, 118, "solve.log", "term", active=False)
    s.rect(Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), BLACK)
    room = (c.h - 4) // 14
    for i, (text, color) in enumerate(log[-room:]):
        code(s, c.x + 6, c.y + 3 + i * 14, text, color)
    c = s.window(410, 322, 424, 124, "lock.exe", "lock", active=False,
                 status=[f"{clock * 1000:5.1f} ms on the bus", f"{samples:,} samples", "LED"])  # fmt: skip
    row_of_locks(s, Box(c.x + 1, c.y, c.w, c.h), opened, 54 if c.h < 80 else 64)
    lamp(s, c.r - 14, 322 + 124 - 18, blinks(min(4, opened + 1), frame))
    items = [("camera_photo", "boards.jpg"), ("scope", "scope.exe"), ("term", "solve.log"),
             ("lock_open" if opened == 4 else "lock", "lock.exe")]  # fmt: skip
    s.taskbar(items, f"{opened} of 4 open", active=1)
    return s


PLAY_SEED = 7
COMMANDS = ("listen 20", "send {key}", "set spi {RATE} {MODE}", "spi 00 x {LENGTH}", "spi {key}", "set can {RATE}",
            "can {KNOCK}", "can listen 12", "can {key}", "set uart {LINE}", "read {SLAVE} {REGISTERS}")  # fmt: skip


def session(seed: int = PLAY_SEED) -> list[tuple[str, str, Capture | None, int]]:
    """A real game: every command with the answer of ``buslock play``, the capture after it and the LED.

    The commands are filled in from the messages that the game has printed, as a player would do it.
    """
    out = io.StringIO()
    game = Play(Bench(random_lock(seed), Wiring(), 0), None, io.StringIO(), out)
    known: dict[str, str] = {}
    found = [("", game.intro, None, 1)]
    for template in COMMANDS:
        command = template.format(**known)
        start = out.tell()
        game.onecmd(command)
        answer = out.getvalue()[start:].rstrip("\n")
        for row in answer.splitlines():
            if not row.startswith(("<-", "->")) and (
                hint := re.search(r"KEY=.*?(?:LENGTH=\d+|LISTEN=\w+|S=[\d-]+)", row)
            ):
                message = parse(hint.group())
                known = {**message.settings, "key": message.key}
        found.append((command, answer, game.last if not command.startswith("set") else None, game.bench.led))
    if not game.bench.is_open:
        raise RuntimeError("the game was lost")
    return found


def play_film(path: Path) -> None:
    """The game in the terminal, with the last capture and the wires it went over."""
    config = random_lock(PLAY_SEED)
    rows: list[tuple[str, Color]] = []
    shots: list[Screen] = []
    scene, frame, led = None, 0, 1
    for command, answer, capture, after in session():
        if command:
            for n in range(2, len(command) + 2, 2):
                shots.append(_terminal([*rows, (f"bridge> {command[:n]}_", WHITE)], scene, frame, led, len(shots)))
                frame += 1
            rows.append((f"bridge> {command}", WHITE))
        else:
            rows.append((f"$ buslock play --random {PLAY_SEED}", WHITE))
        if capture is not None:
            scene, frame = capture_scene(capture, config, led), 0
        lines = [
            part for row in answer.splitlines() for part in (textwrap.wrap(row, 69, drop_whitespace=False) or [""])
        ]
        for i in range(0, len(lines), 2):
            rows += [(row, _shade(row)) for row in lines[i : i + 2]]
            shots.append(_terminal(rows, scene, frame, led, len(shots)))
            frame += 1
        led = after
        opened = "lock is open" in answer
        for _ in range(26 if opened else 9 if command[:3] != "set" else 3):
            shots.append(_terminal(rows, scene, frame, 5 if opened else led, len(shots)))
            frame += 1
    write(shots, path, 110, 74)


def _shade(row: str) -> Color:
    if row.startswith("*"):
        return GOLD
    return CYAN if row.startswith("->") else GREEN


def capture_scene(capture: Capture, config: LockConfig, level: int) -> Scene:
    """The beginning of any capture of the game, with its bytes or fields under it."""
    if level == 3:
        (reading, *_) = can.decode(can.difference(capture), capture.rate, config.can, can.DIFFERENTIAL)
        traces = [Trace("CANH", CANH, 1.0, 4.0), Trace("CANL", CANL, 1.0, 4.0)]
        bit, marks, title = config.can.bit_time, fields(reading), f"CAN {config.can.bitrate / 1000:g} kbit/s"
        first, bits = reading.start, 60
    elif level == 2:
        found = spi.decode(capture, config.spi, threshold=LOGIC)
        side = "somi" if len(found) > 1 else "simo"
        traces = [Trace(name, color, -0.8, 4.1, slot) for slot, (name, color) in enumerate(WIRES.items())]
        bit, marks = config.spi.bit_time, words(found, config.spi, side=side)
        title, first, bits = f"SPI {config.spi.rate / 1000:g} kbit/s", found[0].start, 26
    else:
        line = config.uart if level == 1 else config.modbus
        channel = "LOCK" if "LOCK" in capture.channels else "BRIDGE"
        chars = uart.decode(capture[channel], capture.rate, line, LOGIC)
        traces = [Trace(channel, GREEN if channel == "LOCK" else CYAN)]
        bit, marks, title, first, bits = line.bit_time, characters(chars), f"UART {line}", chars[0].start, 44
    lead = 5.5 if level == 2 else 2  # with four lines the first pulse stands to the right of their names
    extra = bits * bit
    moved = [replace(m, begin=m.begin + extra, end=m.end + extra) for m in marks]
    now = extra + first + (bits - lead) * bit
    return Scene(level, title, padded(capture, extra), traces, moved, bits * bit / 10, now, now, bit=bit,
                 answer=level == 3 and reading.frame.id == config.answer_id)  # fmt: skip


def _terminal(rows, scene: Scene | None, frame: int, led: int, count: int) -> Ostry:
    s = Ostry(840, 480)
    c = s.window(6, 6, 574, 440, "buslock play", "term")
    s.rect(Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), BLACK)
    room = (c.h - 8) // 15
    for i, (text, color) in enumerate(rows[-room:]):
        code(s, c.x + 6, c.y + 4 + i * 15, text, color)
    c = s.window(586, 6, 248, 176, "last capture", "scope", active=False)
    screen, strip = Box(c.x + 1, c.y + 1, c.w - 2, c.h - 25), Box(c.x + 1, c.b - 23, c.w - 2, 22)
    if scene:
        scope(s, scene, screen, strip, scene.end)
    else:
        s.scope_grid(screen, 10, 6)
        s.rect(strip, BLACK)
    status = [f"{led - 1} of 4 open", "LED"]
    c = s.window(586, 186, 248, 260, "boards.jpg", "camera_photo", active=False, status=status)
    busy = scene is not None and frame < 40 and led < 5
    photo(s, Box(c.x + 1, c.y + 1, c.w - 2, c.h - 2), (0, 400, 1600), scene if busy else None, frame)
    lamp(s, c.r - 14, 186 + 260 - 18, led < 5 and blinks(led, count))
    s.taskbar(
        [("term", "buslock play"), ("scope", "last capture"), ("camera_photo", "boards.jpg")],
        "level 4" if led > 4 else f"level {led}",
        active=0,
    )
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
    for name, color in (("CANH", CANH), ("CANL", CANL)):
        s.plot(screen.pad(0, 6), view[name], color, 1.2, 3.8)
    s.text(screen.x + 3, screen.y + 1, "CANH", "small", CANH)
    s.text(screen.x + 3, screen.b - 13, "CANL", "small", CANL)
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
    """Writes all films, or only the ones that are named. ``--mp4 DIR`` writes them once more for the release."""
    films = {"banner.webp": banner, "solve.webp": solve_film, "play.webp": play_film, "can_decode.gif": can_film}
    target = Path(__file__).resolve().parents[1] / "docs" / "assets"
    options = argparse.ArgumentParser(description=main.__doc__)
    options.add_argument("films", nargs="*", help=", ".join(films))
    options.add_argument("--mp4", type=Path)
    args = options.parse_args()
    if args.mp4:
        MP4.append(args.mp4)
    for name in args.films or films:
        films[name](target / name)


if __name__ == "__main__":
    main()
