"""Clock dividers of the C2000 serial modules, with the settings of the class to compare them with.

Formulas and limits are those of the C2000 Microcontroller Blockset for the F28379D: SCI = LSPCLK / ((BRR + 1) * 8),
SPI = LSPCLK / (SPIBRR + 1) with SPIBRR from 3 to 127, CAN = SYSCLK / (BRP * (1 + TSEG1 + TSEG2)).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

LSPCLK_DIVIDERS = (1, 2, 4, 6, 8, 10, 12, 14)
SPIBRR_MIN, SPIBRR_MAX = 3, 127


class RateError(ValueError):
    """The module cannot reach the rate with this clock."""


@dataclass(frozen=True)
class Divider:
    """A register value and the rate it really gives."""

    register: int
    rate: float
    wanted: float

    @property
    def error(self) -> float:
        """Relative error of the rate."""
        return self.rate / self.wanted - 1.0


def sci(lspclk: float, baud: float) -> Divider:
    """BRR of the SCI (UART) module."""
    register = round(lspclk / (8 * baud) - 1)
    if not 1 <= register <= 0xFFFF:
        raise RateError(f"{baud:g} bit/s needs BRR {register}, the register holds 1 to 65535")
    return Divider(register, lspclk / ((register + 1) * 8), baud)


def spi_range(lspclk: float) -> tuple[float, float]:
    """Slowest and fastest SPI clock for a peripheral clock."""
    return lspclk / (SPIBRR_MAX + 1), lspclk / (SPIBRR_MIN + 1)


def spi(lspclk: float, rate: float) -> Divider:
    """SPIBRR of the SPI module."""
    slowest, fastest = spi_range(lspclk)
    register = round(lspclk / rate - 1)
    if not SPIBRR_MIN <= register <= SPIBRR_MAX:
        raise RateError(
            f"{rate / 1e3:g} kbit/s needs SPIBRR {register}, the register holds {SPIBRR_MIN} to {SPIBRR_MAX}: "
            f"with LSPCLK {lspclk / 1e6:g} MHz the clock runs from {slowest / 1e3:.4g} to {fastest / 1e3:.5g} kbit/s"
        )
    return Divider(register, lspclk / (register + 1), rate)


def spi_options(sysclk: float, rate: float) -> list[tuple[int, float, Divider | None]]:
    """Every divider of the peripheral clock with its SPI setting, or ``None`` when the rate is out of reach."""
    options = []
    for divider in LSPCLK_DIVIDERS:
        lspclk = sysclk / divider
        try:
            options.append((divider, lspclk, spi(lspclk, rate)))
        except RateError:
            options.append((divider, lspclk, None))
    return options


@dataclass(frozen=True)
class CanSetting:
    """Prescaler and segments of the CAN module."""

    clock: float
    brp: int
    tseg1: int
    tseg2: int
    sjw: int

    @property
    def quanta(self) -> int:
        """Time quanta per bit."""
        return 1 + self.tseg1 + self.tseg2

    @property
    def rate(self) -> float:
        """Bits per second."""
        return self.clock / (self.brp * self.quanta)

    @property
    def sample_point(self) -> float:
        """Place of the sample in the bit, from 0 to 1."""
        return (1 + self.tseg1) / self.quanta

    def clock_tolerance(self, propagation: int = 1) -> float:
        """Largest relative clock error of one node, both nodes may be off by this much in opposite directions.

        The two conditions come from the Bosch paper on CAN bit timing: resynchronisation over 10 bits, and the 13 bits
        up to the end of an error flag. ``propagation`` is the part of TSEG1 that covers the delay of the cable.
        """
        phase1, phase2 = self.tseg1 - propagation, self.tseg2
        return min(self.sjw / (20 * self.quanta), min(phase1, phase2) / (2 * (13 * self.quanta - phase2)))


def can_options(clock: float, rate: float, sample_point: float = 0.875, sjw: int | None = None) -> Iterator[CanSetting]:
    """Exact settings for a bit rate, the ones closest to the sample point first and then those with more quanta."""
    found = []
    for quanta in range(8, 26):
        brp = clock / (rate * quanta)
        if abs(brp - round(brp)) > 1e-9 or not 1 <= round(brp) <= 1024:
            continue
        for tseg2 in range(1, 9):
            tseg1 = quanta - 1 - tseg2
            if not max(2, tseg2) <= tseg1 <= 16:
                continue
            jump = min(4, tseg2) if sjw is None else sjw
            if jump <= tseg2:
                found.append(CanSetting(clock, round(brp), tseg1, tseg2, jump))
    yield from sorted(found, key=lambda s: (round(abs(s.sample_point - sample_point), 4), -s.quanta))


SPI_SCHEMES = {
    ("Rising_edge", "No_delay"): 1,
    ("Rising_edge", "Delay_half_cycle"): 0,
    ("Falling_edge", "No_delay"): 3,
    ("Falling_edge", "Delay_half_cycle"): 2,
}
"""Names used by TI and the SPI mode they mean. CLK_PHASE 0 (no delay) is CPHA 1, not CPHA 0."""


@dataclass(frozen=True)
class ClassSetting:
    """A setting of the Simulink models from November 2026: what the tool shows for a wanted rate."""

    module: str
    model: str
    clock: float
    wanted: float
    register: int
    rate: int
    segments: tuple[int, int] | None = None

    def computed(self) -> tuple[int, float]:
        """Register and rate from the formulas of this module."""
        if self.segments is not None:
            quanta = 1 + sum(self.segments)
            register = round(self.clock / (self.wanted * quanta))
            return register, CanSetting(self.clock, register, *self.segments, sjw=1).rate
        result = (sci if self.module.startswith("SCI") else spi)(self.clock, self.wanted)
        return result.register, result.rate

    @property
    def agrees(self) -> bool:
        """True when both the register and the rounded rate are the same as in the tool."""
        register, rate = self.computed()
        return register == self.register and round(rate) == self.rate


CLASS_SETTINGS = (
    ClassSetting("SCI_A, SCI_B", "UART bridge", 200e6, 9600, 2603, 9601),
    ClassSetting("SCI_A, SCI_B", "SPI and CAN bridge", 50e6, 9600, 650, 9601),
    ClassSetting("SPI_A", "SPI bridge", 50e6, 500_000, 99, 500_000),
    ClassSetting("SPI_A", "UART bridge, not used there", 200e6, 1_843_200, 108, 1_834_862),
    ClassSetting("CAN_B", "CAN bridge", 200e6, 250_000, 80, 250_000, (5, 4)),
    ClassSetting("CAN_B", "SPI bridge, not used there", 200e6, 1_000_000, 20, 1_000_000, (5, 4)),
)
"""Values stored in the models. The class used the first three SCI and SPI rows and the CAN row with 250 kbit/s."""
