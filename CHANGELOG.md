# Changelog

## 1.0.0 (2026-12-26)

First release.

- Lock with four levels (UART, SPI, CAN, Modbus RTU), described by a TOML file. A number gives a random lock.
- Bench with wires in volts: noise, slow edges, moving edges, clock error.
- Decoders for UART, SPI, CAN 2.0A and 2.0B and Modbus RTU that start from samples. They find the UART speed and format and
  the SPI rate, and report parity, framing, stuff, form and checksum errors.
- Solver that opens the lock, and the commands `solve`, `play`, `serve`, `scope`, `decode`, `timing` and `config`.
- Captures: `.sr` and `.csv` are read, `.sr`, `.csv` and `.vcd` are written.
- Dividers of the C2000 modules SCI, SPI and CAN, compared with the settings from class.
- 399 tests, among them recordings of real devices from sigrok-dumps.
- Files from class in `coursework/`, committed with their real dates.
