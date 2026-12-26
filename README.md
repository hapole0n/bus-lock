**English** | [Polski](README.pl.md)

![Bus Lock: a scope reads UART, SPI, CAN and Modbus while four locks open one after another](docs/assets/banner.gif)

[![CI](https://github.com/hapole0n/bus-lock/actions/workflows/ci.yml/badge.svg)](https://github.com/hapole0n/bus-lock/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-000080)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-008080)](pyproject.toml)
[![TI C2000 and Simulink](https://img.shields.io/badge/TI%20C2000-Simulink-d02020)](coursework)

In November 2026 our team of three opened a lock made of a TI LaunchPad board. It has four levels, UART, SPI, CAN and
Modbus RTU, and every level sends a message with its key and the settings of the next one.
This repository is a software version of that exercise: a lock with keys I invented, wires that give voltages, decoders that
start from the samples, and a solver. It opened 2,400 of 2,400 random locks on good and bad wires.

![The whole solve: waveform, decoded bytes, log and the four locks](docs/assets/solve.gif)

The film shows one run of the solver: 18 captures, 272,480 samples, 377 ms on the bus.

## Results

| What was checked | Result |
|---|---|
| Random locks opened: no noise, 0.05 V, 0.3 V, 0.5 V, clock 1 % slow, 1 % fast, moving edges, 8 samples per bit | 2,400 of 2,400 |
| Recordings of an STM32 board: UART speed and format found without help, 1200 to 921600 baud | 15 of 15 |
| Recordings of an ATmega32: a counter over SPI in all four clock modes | 25,416 words, 0 jumps |
| Recordings of an MCP2515 board: CAN with 11 and 29 bit identifiers | 22 frames, all checksums correct |
| Recordings of three Modbus RTU devices | 136 frames, all checksums correct |
| Same result as the decoders of sigrok | 140 of 140 waveforms of mine, 23 of 26 recordings |
| One wrong bit in a CAN frame, from the identifier to the checksum | 20,912 cases, 0 missed |
| Clock settings from class against the formulas | 6 of 6 equal |

The recordings are not mine, they come from the public domain collection
[sigrok-dumps](tests/captures/README.md). Three of them give a different result than sigrok. In two SPI files sigrok drops
words because chip select rises in the same sample as the last clock edge; the counter in the data shows that no word is
missing in my output. The third is an NMEA 2000 bus with only two samples per bit: I read 97 of 113 frames, sigrok 11.

![Noise and clock error that the decoders survive](docs/assets/noise_and_clock.png)

A UART decoder that takes one sample per bit is free of mistakes up to 0.35 V RMS of noise. Mine takes the mean over the
bit and gets to 1.2 V. On CAN the second wire moves that border from 0.25 V to 0.85 V. With our CAN setting from class a bit
is read at 60 % of its length, and the clock of the sender may be off by -3.4 to +3.5 %. The usual point at 87.5 % leaves
more time for long cables and allows only -1.1 to +3.3 %.

## In class and here

| | In class, on boards | Here, in software |
|---|---|---|
| Lock | LAUNCHXL-F280049C, programmed for the exercise | `lock.py`, all keys and texts are invented |
| Bridge to the PC | LAUNCHXL-F28379D, our Simulink models | `bench.py`, a virtual bridge |
| Wires | real wires, read by the SCI, SPI and CAN modules of the chip | samples in volts, read by my decoders |
| PC | a MATLAB script on a COM port | `buslock` in the terminal |
| Result | all four levels in two classes | the table above |

The passwords and messages of the real lock are not in this repository, because other students will get the same exercise.

![The two boards, the Simulink model of the bridge, and the clock settings computed again](docs/assets/stand.png)

## How it works

```mermaid
flowchart LR
  L["lock"] -- "edges" --> W["wires: noise, slow edges, clock error"]
  W -- "samples in volts" --> D["decoders: UART, SPI, CAN, Modbus"]
  D -- "bytes, frames, errors" --> S["solver"]
  S -- "key, next settings" --> L
```

1. **UART** 9600 8E1. The lock repeats its message. The solver measures the time between edges, finds the speed and the
   format, reads two equal copies and sends one byte as the key.
2. **SPI** 500 kbit/s. The lock is the peripheral, a character leaves it only while the bridge gives the clock.
3. **CAN** 250 kbit/s. The lock is silent until the right frame arrives, then it sends its message eight bytes at a time.
4. **Modbus RTU**. The last text lies in holding registers and comes out when all of them are read.

| ![UART characters with start, parity and stop bits](docs/assets/uart.png) | ![SPI words with the read edges](docs/assets/spi.png) |
|---|---|
| ![CAN frame with stuffed bits in red](docs/assets/can.png) | ![Modbus question and answer](docs/assets/modbus.png) |

## A CAN frame, bit by bit

![A CAN frame is read bit by bit, stuffed bits are dropped, the checksum grows](docs/assets/can_decode.gif)

The frame `3E9#1F` has 52 bits, on the wire there are 56.

1. A 0 pulls CANH up and CANL down, a 1 leaves both at 2.5 V. I take the difference: above 0.9 V it is 0, below 0.5 V it
   is 1, between them the last level stays. Noise that is the same on both wires disappears.
2. CAN has no clock wire. The first edge from 1 to 0 starts the frame and the receiver counts bit times. Every later edge
   from 1 to 0 moves its clock by the error it saw, at most by SJW. Without that a sender that is 1 % slow would be read at
   the wrong place after about 60 bits, and a frame with 8 bytes has more than 100.
3. After five equal bits the sender adds a stuffed bit of the opposite value, so that edges always come. The receiver drops
   it (red in the film) and counts it as the first bit of the next run. Six equal bits are an error.
4. Without the stuffed bits every field has its place: 11 bits of identifier, 3 flags, 4 bits of length, the data and 15
   bits of checksum.
5. All bits up to the last data bit go through the CRC register of 15 bits. It ends at `4BE5`, the same value that the
   sender put into the frame.
6. The sender leaves the acknowledge bit at 1. A receiver that computed the same checksum pulls it to 0.

The notebook [can_frame_from_samples.ipynb](notebooks/can_frame_from_samples.ipynb) does each step with a few lines of code
and ends with a frame of the MCP2515 board.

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

![SPI rates for every divider of the clock](docs/assets/spi_clock.png)

## Run it

```bash
git clone https://github.com/hapole0n/bus-lock.git
cd bus-lock
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
buslock solve                        # opens the built-in lock and prints every step
buslock play --random 7              # open a random lock yourself, help lists the commands
buslock scope can --png can.png      # an annotated waveform of level 3
buslock decode tests/captures/modbus/wizmodbus.sr modbus --line "9600 8N1"
buslock serve                        # the lock on TCP port 7000
pytest
```

Level 2 in `buslock play`: 56 empty words bring the message, then the key goes back.

```text
bridge> spi 00 x 56
<- 4b 45 59 3d 32 36 3b 20 4e 45 58 54 3d 43 41 4e | KEY=26; NEXT=CAN
<- 3b 20 52 41 54 45 3d 32 35 30 30 30 30 3b 20 4b | ; RATE=250000; K
<- 4e 4f 43 4b 3d 33 45 39 23 31 46 3b 20 4c 49 53 | NOCK=3E9#1F; LIS
<- 54 45 4e 3d 33 35 42 00                         | TEN=35B.
KEY=26; NEXT=CAN; RATE=250000; KNOCK=3E9#1F; LISTEN=35B.
bridge> spi 26
<- 00                                              | .
* the LED blinks 3 times
```

`serve` speaks plain bytes on levels 1 and 2, SLCAN on level 3 and Modbus RTU on level 4. The tests open it with a socket,
with python-can (`slcan`, `socket://127.0.0.1:7000`) and with pymodbus. `buslock config > my.toml` writes a lock file to edit.

The measured numbers above are in `results.json`, and `python tools/measure.py` measures them again in about ten minutes.
The comparison with sigrok is a separate step, `tools/crosscheck_sigrok.py` says how to run it. The pictures come from
`pip install -e ".[assets]"` and `python tools/make_assets.py`.

## Structure

```text
src/buslock/   wave, digitize: edges, volts, samples        uart, spi, can, modbus, crc: coders and decoders
               lock, bench, solver: the exercise            timing: dividers of the C2000 modules
               scope, files, server, play, cli: pictures, .sr .csv .vcd, TCP port, game, commands
tests/         399 tests and the recordings of real devices
tools/         measurements, comparison with sigrok, pictures
notebooks/     one CAN frame from samples to checksum
coursework/    what we used in class: two Simulink models, their settings, a photo
matlab/        the PC script from class, with two examples in its comments replaced
```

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
