"""The exercise as a game in the terminal: the player is the bridge and has to open the four levels."""

from __future__ import annotations

import cmd
import shlex
from collections.abc import Callable
from typing import IO

from buslock import can, files, modbus, scope, spi, uart
from buslock.bench import Bench
from buslock.digitize import LOGIC
from buslock.messages import printable
from buslock.wave import Capture

INTRO = """You are the bridge between a computer and a lock with four levels.
Every level tells you its key and the settings of the next one. The LED shows the level.
Type help for the commands, hint when you are stuck."""

HINTS = {
    1: "listen, then send the byte after KEY=, for example: send 7f",
    2: "set spi RATE MODE, clock out LENGTH words, for example: spi 00 x 40, then send the byte after KEY= as a word",
    3: "set can RATE, send the KNOCK frame, read the answer with: can listen 12, then send the frame after KEY=",
    4: "set uart to the LINE, then: read SLAVE FIRST-LAST",
}


class UsageError(ValueError):
    """The player typed something that cannot be done."""


def dump(data: bytes, arrow: str) -> str:
    """Bytes in rows of sixteen, in hex and as text, as the script from the class prints them."""
    rows = [data[i : i + 16] for i in range(0, len(data), 16)]
    return "\n".join(f"{arrow} {row.hex(' '):<47} | {printable(row)}" for row in rows) or f"{arrow} nothing"


class Play(cmd.Cmd):
    """The shell of the game."""

    prompt = "bridge> "

    def __init__(
        self, bench: Bench, first: uart.UartConfig | None, stdin: IO[str] | None = None, stdout: IO[str] | None = None
    ) -> None:
        super().__init__(stdin=stdin, stdout=stdout)
        self.use_rawinput = stdin is None
        self.bench = bench
        self.line = first
        self.spi = spi.SpiConfig()
        self.can = can.CanTiming()
        self.last: Capture | None = None
        self._level = bench.led
        known = f"Level 1 is a UART, {first}." if first else "Level 1 is a UART. Its speed and format are not known."
        self.intro = f"{INTRO}\n{known}"

    def _say(self, text: str) -> None:
        print(text, file=self.stdout)

    def _show(self, data: bytes) -> None:
        """Received bytes in rows and, when they fill more than one row, once more as a line of text."""
        self._say(dump(data, "<-"))
        if len(data) > 16:
            self._say(printable(data))

    def onecmd(self, line: str) -> bool:
        """Runs a command, explains mistakes instead of stopping, and reports the LED."""
        try:
            stop = bool(super().onecmd(line))
        except (ValueError, OSError) as reason:
            self._say(f"? {reason}")
            return False
        if self.bench.led != self._level:
            self._level = self.bench.led
            self._say(f"* the LED blinks {self._level} times")
        if self.bench.is_open and not stop:
            self._say("* the lock is open")
            return True
        return stop

    def emptyline(self) -> bool:
        """An empty line does nothing."""
        return False

    def default(self, line: str) -> None:
        """Anything that is not a command."""
        raise UsageError(f"unknown command {line.split()[0]!r}, type help")

    def do_listen(self, arg: str) -> None:
        """listen [ms]        read the UART of the lock, 200 ms if nothing is given"""
        seconds = float(arg or 200) / 1000
        if not 0 < seconds <= 5:
            raise UsageError("listen for 1 to 5000 ms")
        self.last = self.bench.uart_listen(seconds)
        if self.line is None:
            self.line = uart.detect(self.last["LOCK"], self.last.rate)
            self._say(f"the line looks like {self.line}")
        chars = uart.decode(self.last["LOCK"], self.last.rate, self.line, LOGIC)
        self._show(bytes(c.value & 255 for c in chars))
        if bad := sum(not c.ok for c in chars):
            self._say(f"{bad} of {len(chars)} characters with a parity or framing error")

    def do_send(self, arg: str) -> None:
        """send 7f 01         send bytes in hex over the UART"""
        if self.line is None:
            raise UsageError("the speed of the UART is not known yet, listen first")
        data = bytes.fromhex(arg)
        if not data:
            raise UsageError("give at least one byte in hex, for example: send 7f")
        self.last = self.bench.uart_send(data, self.line)
        self._say(dump(data, "->"))

    def do_spi(self, arg: str) -> None:
        """spi 00 x 40        exchange a word 40 times; spi 7f 01 sends two words"""
        words = arg.replace("x", " x ").split()
        count = 1
        if "x" in words:
            place = words.index("x")
            count = int(words[place + 1]) if len(words) == place + 2 else 0
            words = words[:place]
        data = [int(w, 16) for w in words] * count
        if not data or len(data) > 4096:
            raise UsageError("give words in hex, for example: spi 00 x 40")
        self.last = self.bench.spi_exchange(data, self.spi)
        self._show(bytes(w.somi & 255 for w in spi.decode(self.last, self.spi, threshold=LOGIC)))

    def do_can(self, arg: str) -> None:
        """can 123#11AB       send a frame; can listen [n] waits for n frames"""
        words = arg.split()
        if words[:1] == ["listen"]:
            text = b""
            for _ in range(int(words[1]) if len(words) > 1 else 1):
                self.last, reading = self.bench.can_listen(self.can)
                if reading is None or reading.frame is None:
                    self._say("<- nothing")
                    break
                text += reading.frame.data
                self._say(f"<- {reading.frame!s:<21} | {printable(reading.frame.data)}")
            if text:
                self._say(printable(text))
            return
        frame = can.CanFrame.parse(arg)
        self.last, heard = self.bench.can_send(frame, self.can)
        self._say(f"-> {frame}, {'acknowledged' if heard else 'nobody acknowledged it'}")

    def do_read(self, arg: str) -> None:
        """read 23 12-28      ask the Modbus device 23 for its holding registers number 12 to 28"""
        slave, _, span = arg.partition(" ")
        first, _, last = span.partition("-")
        if not (slave.strip().isdigit() and first.strip().isdigit()):
            raise UsageError("for example: read 23 12-28")
        begin, end = int(first), int(last or first)
        line = self.line or uart.UartConfig()
        request = modbus.read_request(int(slave), begin - 1, end - begin + 1)
        self._say(dump(request, "->"))
        self.last = self.bench.modbus_query(request, line)
        frames = modbus.split_frames(uart.decode(self.last["LOCK"], self.last.rate, line, LOGIC), line)
        if not frames:
            self._say("<- nothing")
            return
        self._say(dump(frames[0].data, "<-"))
        values = modbus.read_registers(frames[0].data)
        self._say(printable(b"".join(v.to_bytes(2, "big") for v in values).rstrip(b"\0")))

    def do_set(self, arg: str) -> None:
        """set uart 9600 8E1 | set spi 500000 1 | set can 250000"""
        what, _, value = arg.partition(" ")
        if what == "uart":
            self.line = uart.UartConfig.parse(value)
            self._say(f"uart {self.line}")
        elif what == "spi":
            rate, _, mode = value.partition(" ")
            self.spi = spi.SpiConfig(float(rate), int(mode or 0))
            self._say(f"spi {self.spi}")
        elif what == "can":
            self.can = can.CanTiming(float(value))
            self._say(f"can {self.can.bitrate / 1000:g} kbit/s")
        else:
            raise UsageError("set uart, spi or can")

    def do_scope(self, arg: str) -> None:
        """scope [file]       show the last capture, or save it as .sr, .csv or .vcd"""
        if self.last is None:
            raise UsageError("nothing was captured yet")
        if arg:
            files.save(self.last, shlex.split(arg)[0])
            self._say(f"saved {arg}")
        else:
            self._say(scope.text_scope(self.last))

    def do_hint(self, _: str) -> None:
        """hint               what to do on this level"""
        self._say(HINTS[self.bench.led])

    def do_quit(self, _: str) -> bool:
        """quit               leave the lock closed"""
        return True

    do_EOF = do_quit  # noqa: N815

    def do_help(self, arg: str) -> None:
        """help               this list"""
        names = ("listen", "send", "spi", "can", "read", "set", "scope", "hint", "help", "quit")
        chosen: list[Callable[[str], object]] = [getattr(self, f"do_{n}") for n in names if not arg or n == arg]
        self._say("\n".join((f.__doc__ or "").strip() for f in chosen))
