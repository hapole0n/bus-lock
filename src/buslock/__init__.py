"""A lock with four levels, UART, SPI, CAN and Modbus RTU, that is opened by reading waveforms."""

from buslock.wave import Capture, Line

__version__ = "1.0.0"

__all__ = ["Capture", "Line"]
