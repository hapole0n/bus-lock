"""Writes docs/vectors.json: twelve random locks with every key as bits on the wire.

A program in another language, such as ``lock.exe`` on hapole0n.github.io, can test its own coders against this file.
All codes come from ``buslock.config.random_lock`` with the seeds 101 to 112. None of them is from the class exercise.
"""

from __future__ import annotations

import json
from pathlib import Path

from buslock import can, modbus, spi, uart
from buslock.config import LockConfig, random_lock
from buslock.messages import can_message, spi_message, uart_message

TARGET = Path(__file__).resolve().parents[1] / "docs" / "vectors.json"
SEEDS = range(101, 113)
ABOUT = {
    "what": "random locks of buslock, the keys as bits on the wire; made by tools/vectors.py",
    "seed": "the same lock: buslock solve --random SEED, or buslock play --random SEED",
    "message": "the text without its last byte: a line feed (0A) on the UART, a zero byte on SPI and CAN; "
    "LENGTH counts this byte too",
    "uart": "wire: start bit 0, data bits from the lowest, parity bit if there is one, stop bit 1",
    "spi": "wire: the bits in the order of the clock pulses; mode = 2 * CPOL + CPHA",
    "can": "wire: from the start bit to the end of the frame, stuffed bits included, acknowledge bit pulled to 0; "
    "stuffed: places of the stuffed bits in it, counted from 0; crc: 15 bits",
    "modbus": "question and answer in hex, both with the CRC-16, its low byte first; "
    "REGISTERS in the message counts from 1, the address in the question is one less; "
    "two letters per register, a zero byte fills the last one if needed",
}


def digits(bits: list[int]) -> str:
    """Bits as a string of 0 and 1."""
    return "".join(map(str, bits))


def frame(message: can.CanFrame) -> dict:
    """A CAN frame with everything that a receiver sees."""
    bits = [b for b in can.encode(message, acknowledged=True) if b.field != "IFS"]
    crc = [b.value for b in bits if b.field == "CRC" and not b.stuff]
    return {
        "frame": str(message),
        "wire": digits([b.value for b in bits]),
        "stuffed": [i for i, b in enumerate(bits) if b.stuff],
        "crc": f"{int(digits(crc), 2):04X}",
    }


def vector(seed: int, lock: LockConfig) -> dict:
    """One lock: the settings, the messages and the keys of the four levels."""
    question = modbus.read_request(lock.slave, lock.first_register - 1, len(lock.registers))
    answer = modbus.Device(lock.slave, lock.registers).answer(question) or b""
    return {
        "seed": seed,
        "uart": {
            "line": str(lock.uart),
            "message": uart_message(lock).decode().rstrip("\n"),
            "key": f"{lock.uart_key:02X}",
            "wire": digits(uart.char_bits(lock.uart_key, lock.uart)),
        },
        "spi": {
            "rate": int(lock.spi.rate),
            "mode": lock.spi.mode,
            "message": spi_message(lock).decode().rstrip("\0"),
            "key": f"{lock.spi_key:02X}",
            "wire": digits(spi.word_bits(lock.spi_key, lock.spi)),
        },
        "can": {
            "rate": int(lock.can.bitrate),
            "message": can_message(lock).decode().rstrip("\0"),
            "knock": frame(lock.knock),
            "key": frame(lock.can_key),
        },
        "modbus": {
            "line": str(lock.modbus),
            "question": question.hex().upper(),
            "answer": answer.hex().upper(),
            "text": lock.text,
        },
    }


def build() -> str:
    """The whole file as text."""
    locks = [vector(seed, random_lock(seed)) for seed in SEEDS]
    return json.dumps({"about": ABOUT, "locks": locks}, indent=1) + "\n"


if __name__ == "__main__":
    TARGET.write_text(build(), encoding="utf-8", newline="\n")
    print(f"{TARGET.name}: {len(SEEDS)} locks, {TARGET.stat().st_size / 1000:.0f} kB")
