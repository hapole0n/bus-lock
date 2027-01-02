**English** | [Polski](README.pl.md)

![Bus Lock: four locks open one after another, a scope shows the frames, the same bits run over the wires of the two real boards](docs/assets/banner.webp)

[![CI](https://github.com/hapole0n/bus-lock/actions/workflows/ci.yml/badge.svg)](https://github.com/hapole0n/bus-lock/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-000080)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-008080)](pyproject.toml)
[![TI C2000 and Simulink](https://img.shields.io/badge/TI%20C2000-Simulink-d02020)](coursework)

In November 2026 our team of three opened a lock made of a TI LaunchPad board. It has four levels, UART, SPI, CAN and
Modbus RTU, and every level sends its key and the settings of the next one. Here is that exercise in software: a lock
with invented codes, wires that give voltages, decoders and a solver. It opened 2,400 of 2,400 random locks.

The boards in the photo are real. The light on their wires is drawn, and the signals on the scope are simulated.

![The two boards from class with the bits on their wires, the scope, the log and the four locks](docs/assets/solve.webp)

The light shows the bits of the simulated lock in slow motion. The whole solve takes 18 captures, 272,480 samples and
377 ms on the bus.

## Open it yourself

![buslock play: a random lock is opened in the terminal, with the last capture and the wires in use](docs/assets/play.webp)

```bash
git clone https://github.com/hapole0n/bus-lock.git
cd bus-lock
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
buslock play --random 7              # the game from the film, hint and help explain it
buslock solve                        # the solver opens the built-in lock and prints every step
buslock scope can --png can.png      # an annotated waveform of level 3
buslock decode tests/captures/modbus/wizmodbus.sr modbus --line "9600 8N1"
buslock serve                        # the lock on TCP port 7000
pytest
```

## Results

| What was checked | Result |
|---|---|
| Random locks opened: no noise, 0.05 V, 0.3 V, 0.5 V, clock 1 % slow, 1 % fast, moving edges, 8 samples per bit | 2,400 of 2,400 |
| Recordings of an STM32 board: UART speed and format found from the signal, 1200 to 921600 baud | 15 of 15 |
| Recordings of an ATmega32: a counter over SPI in all four clock modes | 25,416 words, 0 jumps |
| Recordings of an MCP2515 board: CAN with 11 and 29 bit identifiers | 22 frames, all checksums correct |
| Recordings of three Modbus RTU devices | 136 frames, all checksums correct |
| Same result as the decoders of sigrok | 140 of 140 generated waveforms, 23 of 26 recordings |
| One wrong bit in a CAN frame, from the identifier to the checksum | 20,912 cases, 0 missed |
| Clock settings from class against the formulas | 6 of 6 equal |

The recordings come from the public domain collection [sigrok-dumps](tests/captures/README.md), I did not make them. In
three of them sigrok gives a different result. In two SPI files it drops words because chip select rises in the same sample
as the last clock edge; the counter in the data shows that none is missing here. The third is an NMEA 2000 bus with
two samples per bit: I read 97 of 113 frames, sigrok 11.

![Noise and clock error that the decoders survive](docs/assets/noise_and_clock.png)

With one sample per bit a UART decoder is free of mistakes up to 0.35 V RMS of noise. The one here takes the mean over the
bit and gets to 1.2 V. On CAN the second wire moves the border from 0.25 V to 0.85 V.

## The four levels

**1. UART.** The lock repeats its message. The solver measures the time between edges, finds the speed and the format,
waits for two equal copies and sends one byte as the key.

![Two UART characters with start, data, parity and stop bits](docs/assets/uart.png)

**2. SPI.** The lock is the peripheral: a character leaves it only while the bridge gives the clock.

![Two SPI words on four wires with the edges on which the bits are read](docs/assets/spi.png)

**3. CAN.** The lock is silent until the right frame arrives, then it sends its message eight bytes at a time.

![A CAN frame with coloured fields, the stuffed bits are red](docs/assets/can.png)

**4. Modbus RTU.** The last text lies in holding registers, two letters in each. The lock opens when all of them are read.

![A Modbus question for three registers and the answer](docs/assets/modbus.png)

## A CAN frame, bit by bit

![A CAN frame is read bit by bit, stuffed bits are dropped, the checksum grows](docs/assets/can_decode.gif)

The frame `3E9#1F` has 52 bits, on the wire there are 56.

1. A 0 pulls CANH up and CANL down, a 1 leaves both at 2.5 V. I take the difference: above 0.9 V it is 0, below 0.5 V it
   is 1, between them the last level stays. Noise that is the same on both wires disappears.
2. CAN has no clock wire. Every edge from 1 to 0 moves the clock of the receiver by the error it saw, at most by SJW.
   Without that a sender that is 1 % slow would be read at the wrong place after about 60 bits, and a frame with 8 bytes
   has more than 100.
3. After five equal bits the sender adds a stuffed bit of the opposite value, so that edges always come. The receiver
   drops it. Six equal bits are an error.
4. All bits up to the last data bit go through the CRC register of 15 bits. It ends at `4BE5`, the value that the sender
   put into the frame, so the receiver pulls the acknowledge bit to 0.

With our setting from class a bit is read at 60 % of its length, and the clock of the sender may be off by -3.4 to +3.5 %.
The usual 87.5 % leaves more time for long cables and allows only -1.1 to +3.3 %. The notebook
[can_frame_from_samples.ipynb](notebooks/can_frame_from_samples.ipynb) does each step in a few lines of code. To run it:
`pip install -e ".[assets]"`, then `jupyter execute notebooks/can_frame_from_samples.ipynb`.

## In class and here

![The two boards, the list of the wires and the Simulink model of the bridge](docs/assets/stand.png)

| | In class, on boards | Here, in software |
|---|---|---|
| Lock | LAUNCHXL-F280049C, programmed for the exercise | `lock.py`, all keys and texts are invented |
| Bridge to the PC | LAUNCHXL-F28379D, our Simulink models | `bench.py`, a virtual bridge |
| Wires | real wires, read by the SCI, SPI and CAN modules of the chip | samples in volts, read by the decoders here |
| PC | a MATLAB script on a COM port | `buslock` in the terminal |
| Result | all four levels in two classes | the table above |

The passwords and messages of the real lock are not in this repository, because other students will get the same exercise.

## What went wrong and what I changed

| Where | What happened | What was changed |
|---|---|---|
| Boards, SPI | 500 kbit/s could not be set: with LSPCLK at 200 MHz the slowest rate is 1.56 Mbit/s | LSPCLK 50 MHz and SPIBRR 99, `buslock timing spi` shows all choices |
| Boards, SPI | The lock said nothing, because a peripheral speaks only while it gets a clock | The bridge sent an empty byte every second, the message took about 2 minutes |
| Boards, UART | The receive block gave a value every 0.5 ms, also when nothing had come | Only values with status 0 go on |
| Boards, UART | Two receive blocks on one SCI module do not build | PC on SCI_A, lock on SCI_B |
| Boards, CAN | No answer and the LED still blinked three times: a typo in the key constant | Corrected; the solver here checks the LED after every key |
| Code, SPI | The bridge changed the data on the edge on which it is read. Found when I let the edges move by 5 % of a bit | Data change half a bit earlier, a test checks setup and hold |
| Code, scope | The automatic threshold cut a silent line into two levels and read random words out of noise | A line without two clear levels has no edges |
| Code, SPI | SPI has no checksum, so a message with one wrong letter was accepted | The solver waits for two equal copies |
| Code, CAN | The bridge acknowledged a frame, decoded the samples again and then lost it in strong noise | The data come from the reading that gave the acknowledge |
| Test vectors | The first file held the addresses of the Modbus registers instead of their values | The test lets the lock answer on simulated wires and compares the bytes |

![SPI rates for every divider of the clock](docs/assets/spi_clock.png)

## Files and other programs

```text
src/buslock/   wave, digitize: edges, volts, samples        uart, spi, can, modbus, crc: coders and decoders
               lock, bench, solver: the exercise            timing: dividers of the C2000 modules
               scope, files, server, play, cli: pictures, .sr .csv .vcd, TCP port, game, commands
tests/         448 tests and the recordings of real devices
tools/         measurements, comparison with sigrok, pictures and films, test vectors
docs/          vectors.json: the keys of twelve random locks as bits, to test coders in other languages
notebooks/     one CAN frame from samples to checksum
coursework/    what we used in class: two Simulink models, their settings, a photo
matlab/        the PC script from class, with two examples in its comments replaced
```

`buslock serve` speaks plain bytes on levels 1 and 2, SLCAN on level 3 and Modbus RTU on level 4. The tests open it with a
socket, with python-can and with pymodbus. `buslock config > my.toml` writes a lock file to edit.

The numbers above are in `results.json`, `python tools/measure.py` measures them again in about ten minutes. The comparison
with sigrok is a separate step, see `tools/crosscheck_sigrok.py`. `pip install -e ".[assets]"` and
`python tools/make_assets.py` draw the pictures and the films.

## Limitations

- Nobody recorded the wires in class. The simulated lock follows our report, I could not compare it with the board.
- The wires have white noise, slow edges, moving edges and a clock error. There are no reflections and no ground offset.
- CAN means 2.0A and 2.0B. There is no CAN FD, no arbitration between two senders and no error frame on the bus.
- The SPI decoder finds the rate, but the clock mode has to be given.
- The MATLAB script and the Simulink models were not run again here, and the Python code never talked to a real board.
- Tested on Linux with Python 3.11 and 3.13.

## About

Course: Integration of Systems (project), master's degree, Lublin University of Technology, November 2026.
Team in class: Oleh Kropyva, Illia Lipsha, Ihor Paukov.

The files in `coursework/` were put into git in December 2026 and each commit carries the date of its file; everything else
carries the day on which it was written, the MATLAB script from class the day on which its examples were replaced.

Code: [MIT](LICENSE). Recordings: public domain. Fonts in the pictures: Liberation and VT323, SIL Open Font License.
Contact: [mail@kropyva.com](mailto:mail@kropyva.com)
