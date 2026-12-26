"""The bridge board as a TCP port, so that any program that speaks one of the four protocols can try the lock.

Levels 1 and 4 carry the bytes of the UART in both directions. On level 2 every byte from the client is one SPI word
and the word that came back is the reply. On level 3 the port speaks SLCAN, the text protocol of cheap CAN adapters:
the line ``t3E911F`` sends the frame 3E9 with one byte 1F, received frames arrive in the same form.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable

from buslock import can, spi, uart
from buslock.bench import Bench
from buslock.digitize import LOGIC
from buslock.lock import PAUSE

SLCAN_RATES = (10e3, 20e3, 50e3, 100e3, 125e3, 250e3, 500e3, 800e3, 1e6)


def to_slcan(frame: can.CanFrame) -> str:
    """A frame as an SLCAN line."""
    head = f"T{frame.id:08X}" if frame.extended else f"t{frame.id:03X}"
    if frame.remote:
        return f"{head.replace('T', 'R').replace('t', 'r')}{frame.dlc:X}\r"
    return f"{head}{len(frame.data):X}{frame.data.hex().upper()}\r"


def from_slcan(line: str) -> can.CanFrame:
    """A frame from an SLCAN line."""
    kind, digits = line[0], 8 if line[0] in "TR" else 3
    ident, code = int(line[1 : 1 + digits], 16), int(line[1 + digits], 16)
    body = line[2 + digits :]
    if kind in "rR":
        return can.CanFrame(ident, extended=kind == "R", remote=True, dlc=code)
    return can.CanFrame(ident, bytes.fromhex(body[: 2 * code]), kind == "T", dlc=code)


class BridgeServer:
    """One bridge, one client at a time. ``speed`` is how much faster than real time the bus runs."""

    def __init__(self, bench: Bench, speed: float = 1.0, log: Callable[[str], None] | None = None) -> None:
        if speed <= 0:
            raise ValueError("the speed must be positive")
        self.bench = bench
        self.speed = speed
        self._log = log or (lambda text: None)
        self._timing: can.CanTiming | None = None
        self._line = bytearray()
        self._request = bytearray()
        self._flush: asyncio.Task[None] | None = None
        self._level = bench.led

    async def start(self, host: str = "127.0.0.1", port: int = 7000) -> asyncio.Server:
        """Opens the port. Port 0 takes any free one."""
        return await asyncio.start_server(self._client, host, port)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._log("client connected")
        pump = asyncio.create_task(self._pump(writer))
        try:
            while data := await reader.read(1024):
                self._receive(data, writer)
                self._watch_led()
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            pump.cancel()
            writer.close()
            with contextlib.suppress(ConnectionError, asyncio.CancelledError):
                await writer.wait_closed()
            self._log("client gone")

    def _watch_led(self) -> None:
        if self.bench.led != self._level:
            self._level = self.bench.led
            self._log(f"the LED blinks {self._level} times")
        if self.bench.is_open:
            self._log("the lock is open")

    async def _pump(self, writer: asyncio.StreamWriter) -> None:
        """What the lock says without being asked: its message on the UART and, after the knock, its CAN frames."""
        config = self.bench.lock.config
        period = len(self.bench.lock.uart_text) * config.uart.char_time * (1 + self.bench.wiring.clock_error) + PAUSE
        while True:
            level, begin = self.bench.lock.level, self.bench.clock
            if level == 1:
                # Cut in the middle of the pause between two messages, so that no character falls on a border.
                length = period - (begin + PAUSE / 2) % period
                capture = self.bench.uart_listen(max(length, PAUSE / 4), config.uart.baud * 16, config.uart.bit_time)
                writer.write(uart.to_bytes(uart.decode(capture["LOCK"], capture.rate, config.uart, LOGIC)))
            elif level == 3 and self._timing is not None:
                _, reading = self.bench.can_listen(self._timing, 0.01)
                if reading and reading.frame:
                    writer.write(to_slcan(reading.frame).encode("ascii"))
            await writer.drain()
            await asyncio.sleep(max(self.bench.clock - begin, 0.01) / self.speed)

    def _receive(self, data: bytes, writer: asyncio.StreamWriter) -> None:
        config, level = self.bench.lock.config, self.bench.lock.level
        if level == 1:
            self.bench.uart_send(data, config.uart)
        elif level == 2:
            capture = self.bench.spi_exchange(list(data), config.spi)
            writer.write(bytes(w.somi & 255 for w in spi.decode(capture, config.spi, threshold=LOGIC)))
        elif level == 3:
            self._line += data
            while b"\r" in self._line:
                line, _, rest = self._line.partition(b"\r")
                self._line = bytearray(rest)
                writer.write(self._slcan(line.decode("ascii", "replace").strip()).encode("ascii"))
        else:
            self._request += data
            if self._flush:
                self._flush.cancel()
            self._flush = asyncio.create_task(self._ask(writer))

    async def _ask(self, writer: asyncio.StreamWriter) -> None:
        """Sends the collected bytes as one Modbus frame once the client has been silent for a moment."""
        await asyncio.sleep(0.02)
        line = self.bench.lock.config.modbus
        request, self._request = bytes(self._request), bytearray()
        capture = self.bench.modbus_query(request, line)
        writer.write(uart.to_bytes(uart.decode(capture["LOCK"], capture.rate, line, LOGIC)))
        self._watch_led()
        await writer.drain()

    def _slcan(self, line: str) -> str:
        """One SLCAN command. The answer is a carriage return, or a bell when something is wrong."""
        ok, wrong = "\r", "\a"
        kind = line[:1]
        try:
            if kind == "S":
                self._timing = can.CanTiming(SLCAN_RATES[int(line[1:])])
            elif kind in ("t", "T", "r", "R") and self._timing:
                _, heard = self.bench.can_send(from_slcan(line), self._timing)
                return ok if heard else wrong
            elif kind in ("V", "N", "F"):
                return {"V": "V1010\r", "N": "NLOCK\r", "F": "F00\r"}[kind]
            elif kind not in ("O", "C", "Z", "M", "m", "L", ""):
                return wrong
        except (ValueError, IndexError):
            return wrong
        return ok


async def run(bench: Bench, host: str, port: int, speed: float, log: Callable[[str], None]) -> None:
    """Serves until the program is stopped."""
    bridge = BridgeServer(bench, speed, log)
    server = await bridge.start(host, port)
    log(f"the bridge listens on {host}:{server.sockets[0].getsockname()[1]}, the LED blinks {bench.led} times")
    async with server:
        await server.serve_forever()
