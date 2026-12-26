"""Settings of a lock: a TOML file, the built-in lock, and random locks for playing without knowing the answer."""

from __future__ import annotations

import random
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

from buslock.can import CanFrame, CanTiming
from buslock.spi import SpiConfig
from buslock.uart import UartConfig


@dataclass(frozen=True)
class LockConfig:
    """Everything a lock needs to know: four buses, their keys and the text behind the last level."""

    uart: UartConfig
    uart_key: int
    spi: SpiConfig
    spi_key: int
    can: CanTiming
    knock: CanFrame
    answer_id: int
    can_key: CanFrame
    modbus: UartConfig
    slave: int
    first_register: int
    text: str

    def __post_init__(self) -> None:
        if not 0 < self.uart_key < 256:
            raise ValueError("the UART key is one byte, 1 to 255")
        if not 0 < self.spi_key < 1 << self.spi.bits:
            raise ValueError(
                "the SPI key must fit into one word and cannot be 0, the word that only makes clock pulses"
            )
        if self.spi.bits < 8 or self.uart.data_bits != 8 or self.modbus.data_bits != 8:
            raise ValueError("the messages need 8 data bits")
        if len({self.knock.id, self.answer_id, self.can_key.id}) != 3 or not 0 <= self.answer_id < 2048:
            raise ValueError("the lock needs three different 11 bit identifiers")
        if self.knock.extended or self.can_key.extended or not self.knock.data or not self.can_key.data:
            raise ValueError("both CAN keys are frames with an 11 bit identifier and at least one byte")
        if not 1 <= self.slave <= 247 or self.first_register < 1:
            raise ValueError("the Modbus address is 1 to 247 and registers are numbered from 1")
        if not self.text or not self.text.isascii() or not self.text.isprintable() or len(self.text) > 250:
            raise ValueError("the last text is 1 to 250 printable ASCII characters")

    @property
    def registers(self) -> dict[int, int]:
        """Holding registers with the last text, two characters each, by address: register 12 has the address 11."""
        padded = self.text.encode("ascii") + b"\0" * (len(self.text) % 2)
        pairs = [int.from_bytes(padded[i : i + 2], "big") for i in range(0, len(padded), 2)]
        return {self.first_register - 1 + i: value for i, value in enumerate(pairs)}

    @property
    def last_register(self) -> int:
        """Number of the last register of the text."""
        return self.first_register + len(self.registers) - 1


def from_dict(data: Mapping[str, Any]) -> LockConfig:
    """Builds the settings from the tables of a TOML file."""
    known = {
        "uart": {"line", "key"},
        "spi": {"rate", "mode", "key"},
        "can": {"rate", "knock", "answer", "key"},
        "modbus": {"line", "slave", "first", "text"},
    }
    for table, names in known.items():
        given = set(data.get(table, {}))
        if given != names:
            wrong = ", ".join(sorted(given ^ names))
            raise ValueError(f"table [{table}] needs exactly {', '.join(sorted(names))}; check {wrong}")
    if set(data) != set(known):
        raise ValueError(f"a lock file has the tables {', '.join(known)}")
    uart, spi, can, modbus = (data[name] for name in known)
    return LockConfig(
        uart=UartConfig.parse(uart["line"]),
        uart_key=uart["key"],
        spi=SpiConfig(float(spi["rate"]), spi["mode"]),
        spi_key=spi["key"],
        can=CanTiming(float(can["rate"])),
        knock=CanFrame.parse(can["knock"]),
        answer_id=can["answer"],
        can_key=CanFrame.parse(can["key"]),
        modbus=UartConfig.parse(modbus["line"]),
        slave=modbus["slave"],
        first_register=modbus["first"],
        text=modbus["text"],
    )


def default_text() -> str:
    """The built-in lock file, a good start for an own one."""
    return files("buslock").joinpath("lock.toml").read_text(encoding="utf-8")


def load(path: str | Path | None = None) -> LockConfig:
    """Reads a lock file, or the built-in one."""
    text = Path(path).read_text(encoding="utf-8") if path else default_text()
    return from_dict(tomllib.loads(text))


TEXTS = (
    "The last lock is open. Good work.",
    "You can read a bus now, wire by wire.",
    "Nothing is hidden on a wire you can sample.",
    "Four buses, four checksums, one open door.",
    "The register before this one was not empty.",
    "Ask the bus politely and it will answer.",
)


def random_lock(seed: int | None = None) -> LockConfig:
    """A lock with random speeds, modes, identifiers and keys. The same seed gives the same lock."""
    rng = random.Random(seed)
    parities = ("none", "even", "odd")
    knock, answer, final = rng.sample(range(1, 0x7F0), 3)
    return LockConfig(
        uart=UartConfig(float(rng.choice((9600, 19200, 38400, 57600, 115200))), 8, rng.choice(parities)),
        uart_key=rng.randrange(1, 256),
        spi=SpiConfig(float(rng.choice((125, 250, 500, 1000, 2000)) * 1000), rng.randrange(4)),
        spi_key=rng.randrange(1, 256),
        can=CanTiming(float(rng.choice((125, 250, 500, 1000)) * 1000)),
        knock=CanFrame(knock, rng.randbytes(rng.randint(1, 2))),
        answer_id=answer,
        can_key=CanFrame(final, rng.randbytes(8)),
        modbus=UartConfig(float(rng.choice((9600, 19200, 38400))), 8, rng.choice(parities)),
        slave=rng.randint(1, 247),
        first_register=rng.randint(1, 900),
        text=rng.choice(TEXTS),
    )


def to_toml(config: LockConfig) -> str:
    """The settings as a lock file."""
    return "\n".join(
        [
            "[uart]",
            f'line = "{config.uart}"',
            f"key = 0x{config.uart_key:02X}",
            "",
            "[spi]",
            f"rate = {config.spi.rate:.0f}",
            f"mode = {config.spi.mode}",
            f"key = 0x{config.spi_key:02X}",
            "",
            "[can]",
            f"rate = {config.can.bitrate:.0f}",
            f'knock = "{config.knock}"',
            f"answer = 0x{config.answer_id:03X}",
            f'key = "{config.can_key}"',
            "",
            "[modbus]",
            f'line = "{config.modbus}"',
            f"slave = {config.slave}",
            f"first = {config.first_register}",
            f'text = "{config.text}"',
            "",
        ]
    )
