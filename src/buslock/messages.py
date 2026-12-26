"""The messages of the lock: each one holds the key of its level and the settings of the next level."""

from __future__ import annotations

import re
from dataclasses import dataclass

from buslock.config import LockConfig

UART_END = b"\n"
OTHER_END = b"\0"


def spi_message(config: LockConfig) -> bytes:
    """Level 2, read over SPI: the key, then how to knock on the CAN level."""
    text = f"KEY={config.spi_key:02X}; NEXT=CAN; RATE={config.can.bitrate:.0f}; KNOCK={config.knock}"
    return f"{text}; LISTEN={config.answer_id:03X}".encode("ascii") + OTHER_END


def uart_message(config: LockConfig) -> bytes:
    """Level 1, repeated on the UART. LENGTH is the number of words to clock out of the SPI level."""
    text = f"KEY={config.uart_key:02X}; NEXT=SPI; RATE={config.spi.rate:.0f}; MODE={config.spi.mode}"
    return f"{text}; LENGTH={len(spi_message(config))}".encode("ascii") + UART_END


def can_message(config: LockConfig) -> bytes:
    """Level 3, sent in CAN frames after the knock: the frame that is the key, then the Modbus registers to read."""
    text = f"KEY={config.can_key}; NEXT=MODBUS; LINE={config.modbus}; SLAVE={config.slave}"
    return f"{text}; REGISTERS={config.first_register}-{config.last_register}".encode("ascii") + OTHER_END


@dataclass(frozen=True)
class Hint:
    """A message taken apart."""

    key: str
    next: str
    settings: dict[str, str]

    def __getitem__(self, name: str) -> str:
        if name not in self.settings:
            raise ValueError(f"the message does not say {name}")
        return self.settings[name]


def parse(text: str) -> Hint:
    """Reads ``NAME=value`` pairs separated by semicolons."""
    pairs = dict(re.findall(r"([A-Z]+)=([^;]+)", text))
    if "KEY" not in pairs or "NEXT" not in pairs:
        raise ValueError(f"no key in {text!r}")
    key, following = pairs.pop("KEY").strip(), pairs.pop("NEXT").strip()
    return Hint(key, following, {k: v.strip() for k, v in pairs.items()})


def printable(data: bytes) -> str:
    """Bytes as text with dots in place of everything that cannot be printed."""
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)
