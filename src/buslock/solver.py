"""The solver: reads the message of a level, takes out the key and the settings, opens the next level."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Generator, Iterable, Iterator
from dataclasses import dataclass, field
from itertools import pairwise

from buslock import can, messages, modbus, spi, uart
from buslock.bench import Bench
from buslock.digitize import LOGIC
from buslock.messages import Hint, printable
from buslock.wave import Capture

TRIES = 8


class LockError(RuntimeError):
    """The lock did not open."""


@dataclass(frozen=True)
class Step:
    """One thing the solver did: what it is called, what came out, and the samples behind it."""

    level: int
    action: str
    text: str
    capture: Capture | None = field(default=None, repr=False)
    decoded: object = field(default=None, repr=False)
    settings: object = None


@dataclass(frozen=True)
class Result:
    """What is known after the last level."""

    text: str
    keys: tuple[str, ...]
    bus_time: float
    samples: int
    steps: tuple[Step, ...] = field(repr=False)


class Solver:
    """Opens a lock through a bench. It never looks into the lock, only at samples and at the LED."""

    def __init__(self, bench: Bench, first: uart.UartConfig | None = None) -> None:
        self.bench = bench
        self.first = first
        self.keys: list[str] = []
        self.text = ""

    def run(self) -> Result:
        """All levels at once."""
        steps = tuple(self.steps())
        samples = sum(r.capture.samples * len(r.capture.channels) for r in self.bench.records)
        return Result(self.text, tuple(self.keys), self.bench.elapsed, samples, steps)

    def steps(self) -> Iterator[Step]:
        """All levels, one step after another."""
        hint = yield from self._level_uart()
        hint = yield from self._level_spi(hint)
        hint = yield from self._level_can(hint)
        yield from self._level_modbus(hint)

    def _level_uart(self) -> Iterator[Step]:
        line = self.first or (yield from self._detect_line())
        seconds, text = 0.25, None
        seen: Counter[str] = Counter()
        for _ in range(TRIES):
            capture = self.bench.uart_listen(seconds, line.baud * self.bench.wiring.samples_per_bit, line.bit_time)
            chars = uart.decode(capture["LOCK"], capture.rate, line, LOGIC)
            text = _twice(seen, _whole_messages(chars))
            yield Step(1, "read", text or f"{seconds * 1000:.0f} ms, no two equal messages yet", capture, chars, line)
            if text:
                break
            seconds *= 2
        if not text:
            raise LockError("level 1: no complete message on the UART")
        hint = messages.parse(text)
        key = bytes.fromhex(hint.key)
        yield from self._try_key(1, hint, lambda: self.bench.uart_send(key, line), key.hex(" "), line)
        return hint

    def _detect_line(self) -> Generator[Step, None, uart.UartConfig]:
        """Listens with a fast scope until the speed and the character format are clear."""
        seconds = 0.05
        for _ in range(TRIES):
            capture = self.bench.uart_listen(seconds)
            try:
                line = uart.detect(capture["LOCK"], capture.rate)
            except ValueError as reason:
                yield Step(1, "detect", f"{seconds * 1000:.0f} ms, {reason}", capture)
                seconds *= 2
                continue
            yield Step(1, "detect", f"the line runs at {line}", capture, settings=line)
            return line
        raise LockError("level 1: nothing on the UART")

    def _level_spi(self, hint: Hint) -> Iterator[Step]:
        config = spi.SpiConfig(float(hint["RATE"]), int(hint["MODE"]))
        length = int(hint["LENGTH"])
        text = None
        seen: Counter[str] = Counter()
        for _ in range(TRIES):
            capture = self.bench.spi_exchange([0] * (2 * length + 2), config)
            words = spi.decode(capture, config, threshold=LOGIC)
            data = bytes(w.somi for w in words)
            text = _twice(seen, _between(data, messages.OTHER_END))
            yield Step(2, "read", text or "no two equal messages yet", capture, words, config)
            if text:
                break
        if not text:
            raise LockError("level 2: no complete message over SPI")
        following = messages.parse(text)
        key = int(following.key, 16)
        yield from self._try_key(
            2, following, lambda: self.bench.spi_exchange([key], config), following.key.lower(), config
        )
        return following

    def _level_can(self, hint: Hint) -> Iterator[Step]:
        timing = can.CanTiming(float(hint["RATE"]))
        knock, wanted = can.CanFrame.parse(hint["KNOCK"]), int(hint["LISTEN"], 16)
        for _ in range(TRIES):
            capture, heard = self.bench.can_send(knock, timing)
            sent = can.decode(can.difference(capture), capture.rate, timing, can.DIFFERENTIAL)
            yield Step(3, "knock", f"{knock} {'acknowledged' if heard else 'without an answer'}", capture, sent, timing)
            if heard:
                break
        else:
            raise LockError("level 3: nobody acknowledged the frame")
        data = b""
        for _ in range(64):
            capture, reading = self.bench.can_listen(timing)
            frame = reading.frame if reading else None
            if frame is None or frame.id != wanted:
                yield Step(3, "read", "no valid frame, the lock will repeat it", capture, [], timing)
                continue
            data += frame.data
            yield Step(3, "read", f"{frame} {printable(frame.data)}", capture, [reading], timing)
            if messages.OTHER_END in frame.data:
                break
        following = messages.parse(data.partition(messages.OTHER_END)[0].decode("ascii", "replace"))
        key = can.CanFrame.parse(following.key)
        yield from self._try_key(3, following, lambda: self.bench.can_send(key, timing)[0], str(key), timing)
        return following

    def _level_modbus(self, hint: Hint) -> Iterator[Step]:
        line = uart.UartConfig.parse(hint["LINE"])
        slave = int(hint["SLAVE"])
        first, last = (int(n) for n in hint["REGISTERS"].split("-"))
        # Registers are numbered from 1, addresses in the frame count from 0.
        request = modbus.read_request(slave, first - 1, last - first + 1)
        for _ in range(TRIES):
            capture = self.bench.modbus_query(request, line)
            asked, frames = (
                modbus.split_frames(uart.decode(capture[side], capture.rate, line, LOGIC), line)
                for side in ("BRIDGE", "LOCK")
            )
            yield Step(4, "ask", request.hex(" "), capture, asked, line)
            if not frames or not frames[0].ok:
                yield Step(4, "read", "no valid answer", capture, frames, line)
                continue
            values = modbus.read_registers(frames[0].data)
            self.text = b"".join(v.to_bytes(2, "big") for v in values).rstrip(b"\0").decode("ascii", "replace")
            yield Step(4, "read", self.text, capture, frames, line)
            return
        raise LockError("level 4: no valid answer to the Modbus request")

    def _try_key(
        self, level: int, hint: Hint, send: Callable[[], Capture], shown: str, settings: object
    ) -> Iterator[Step]:
        """Sends the key until the LED blinks once more."""
        for _ in range(TRIES):
            capture = send()
            opened = self.bench.led > level
            yield Step(level, "key", f"{shown}, the LED blinks {self.bench.led} times", capture, hint, settings)
            if opened:
                self.keys.append(shown)
                return
        raise LockError(f"level {level}: the key {shown} was not accepted")


def _twice(seen: Counter[str], found: Iterable[str]) -> str | None:
    """The message that arrived twice without a difference. Parity misses two wrong bits, SPI has no check at all."""
    seen.update(found)
    text, count = max(seen.items(), key=lambda item: item[1], default=(None, 0))
    return text if count >= 2 else None


def _whole_messages(chars: list[uart.UartChar]) -> list[str]:
    """Messages that lie between two line ends and have no damaged character."""
    ends = [i for i, c in enumerate(chars) if c.ok and c.value == messages.UART_END[0]]
    parts = [chars[a + 1 : b] for a, b in pairwise(ends)]
    good = [p for p in parts if p and all(c.ok and 32 <= c.value < 127 for c in p)]
    return [bytes(c.value for c in p).decode("ascii") for p in good]


def _between(data: bytes, end: bytes) -> list[str]:
    """Readable messages in front of an end mark. The first piece may be the rest of a message that began earlier."""
    return [p.decode("ascii") for p in data.split(end)[:-1] if p.startswith(b"KEY=") and p.isascii()]


def solve(bench: Bench, first: uart.UartConfig | None = None) -> Result:
    """Opens the lock on the bench."""
    return Solver(bench, first).run()
