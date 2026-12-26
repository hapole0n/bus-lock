# Recordings of real hardware

All files come from [sigrok-dumps](https://github.com/sigrokproject/sigrok-dumps), commit `0ad1347`. Its README says:
unless noted otherwise, all dump files are released into the public domain by their authors. No exception is noted for
the files used here. I did not record them.

| Folder | Files | Hardware | What is on the line |
|---|---|---|---|
| `uart` | `hello_world_*` | Olimex STM32-H103, ChronoVu LA8 | "Hello World!" at 1200 to 921600 baud in five formats |
| `uart` | `ampel64_4800_*` | sender with a correct and with a wrong format | "AMPEL 64" at 4800 baud |
| `uart` | `uart_analog_10700_8n2_first_40ms.sr` | ATmega328P, Hantek 6022BE oscilloscope | bytes and zeros in volts, 8 MS/s |
| `spi` | `spi_0x*` | USBee SX analyser | known words in four clock modes |
| `spi` | `spi_atmega32_*` | ATmega32, Saleae Logic | a counter, 6354 words in each mode |
| `can` | `mcp2515dm-bm-*` | Microchip MCP2515DM-BM demo board | frames at 125 kbit/s, 11 and 29 bit identifiers |
| `can` | `nmea2000_*` | Lowrance fuel flow sensor and Garmin GPS on one bus | NMEA 2000 at 250 kbit/s, only 2 samples per bit |
| `modbus` | `brainchild-io-16do.sr` | Brainchild IO-16DO output module, RS-232 side | requests and answers, functions 1 to 16 |
| `modbus` | `wizmodbus.sr`, `flowmeter_graph_tool.sr` | a device on RS-485, a flow meter | reading of holding registers |

`uart_analog_10700_8n2_first_40ms.sr` holds the first 40 ms of a file of 1.2 s, the samples are unchanged. All other
files are copies.
