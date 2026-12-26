"""Command line: open the lock, play with it, serve it, look at it with a scope, decode captures, compute dividers."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import sys
from collections.abc import Sequence
from dataclasses import replace

from buslock import __version__, can, config, files, modbus, scope, spi, timing, uart
from buslock.bench import Bench, Wiring
from buslock.messages import printable
from buslock.solver import LockError, Solver, Step
from buslock.wave import Capture

LEVELS = {"level1": 1, "level2": 2, "level3": 3, "level4": 4, "uart": 1, "spi": 2, "can": 3, "modbus": 4}


def _add_lock(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("the lock and the wires")
    group.add_argument("--lock", metavar="FILE", help="lock file in TOML, the built-in lock is used without it")
    group.add_argument("--random", metavar="N", type=int, help="a random lock, the same number gives the same lock")
    group.add_argument(
        "--noise", metavar="V", type=float, default=Wiring.noise, help="noise in volts RMS (default %(default)s)"
    )
    group.add_argument(
        "--clock-error", metavar="X", type=float, default=0.0, help="clock of the lock, 0.01 is 1%% slow"
    )
    group.add_argument("--seed", metavar="N", type=int, default=0, help="seed of the noise")


def _bench(args: argparse.Namespace) -> Bench:
    if args.lock and args.random is not None:
        raise ValueError("use either --lock or --random")
    lock = config.load(args.lock) if args.random is None else config.random_lock(args.random)
    return Bench(lock, Wiring(noise=args.noise, clock_error=args.clock_error), args.seed)


def _solve(args: argparse.Namespace) -> int:
    solver = Solver(_bench(args))
    for step in solver.steps():
        if not args.quiet:
            print(f"level {step.level}  {step.action:<6}  {step.text}")
    bench = solver.bench
    samples = sum(r.capture.samples * len(r.capture.channels) for r in bench.records)
    print(f"text   {solver.text}\nkeys   {', '.join(solver.keys)}")
    print(f"bus    {bench.elapsed * 1000:.0f} ms, {samples} samples, {len(bench.records)} captures")
    return 0 if bench.is_open else 1


def _play(args: argparse.Namespace) -> int:
    from buslock.play import Play

    bench = _bench(args)
    game = Play(bench, None if args.random is not None else bench.lock.config.uart)
    with contextlib.suppress(KeyboardInterrupt):
        game.cmdloop()
    return 0


def _serve(args: argparse.Namespace) -> int:
    from buslock.server import run

    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run(_bench(args), args.host, args.port, args.speed, lambda text: print(text, flush=True)))
    return 0


def interesting(steps: Sequence[Step], level: int) -> tuple[Capture, Step]:
    """The part of a solve that is worth a picture: a few characters, two words, one frame or one question."""
    if level == 1:
        step = [s for s in steps if s.level == 1 and s.action == "read"][-1]
        text = bytes(c.value & 255 for c in step.decoded)
        at = text.index(b"KEY=")
        chars, line = step.decoded[at : at + 4], step.settings
        begin = chars[0].start - 0.25 * line.char_time
        capture = step.capture.cut(begin, chars[-1].end + 0.15 * line.char_time)
        shift = capture.start - step.capture.start
        moved = [replace(c, start=c.start - shift, end=c.end - shift) for c in chars]
        return capture, replace(step, decoded=moved)
    if level == 2:
        step = [s for s in steps if s.level == 2 and s.action == "read"][-1]
        at = bytes(w.somi & 255 for w in step.decoded).index(b"KEY=")
        words, edge = step.decoded[at : at + 2], 2.2 * step.settings.bit_time
        capture = step.capture.cut(words[0].start - edge, words[-1].end + edge)
        shift = capture.start - step.capture.start
        moved = [
            replace(w, start=w.start - shift, end=w.end - shift, reads=tuple(t - shift for t in w.reads)) for w in words
        ]
        return capture, replace(step, decoded=moved)
    step = [s for s in steps if s.level == level and s.action in ("knock", "ask")][-1]
    return step.capture, step


def _scope(args: argparse.Namespace) -> int:
    level = LEVELS[args.what]
    bench = _bench(args)
    steps = list(Solver(bench).steps())
    capture, step = interesting(steps, level)
    if args.save:
        files.save(capture, args.save)
        print(f"saved {args.save}: {capture.samples} samples at {capture.rate / 1e6:g} MS/s")
    if args.png:
        if level == 1:
            figure = scope.draw_uart(capture, step.decoded, step.settings)
        elif level == 2:
            figure = scope.draw_spi(capture, step.decoded, step.settings)
        elif level == 3:
            figure = scope.draw_can(capture, step.decoded[0], step.settings)
        else:
            capture = bench.modbus_query(short_question(bench), step.settings)
            asked, answered = rtu_pair(capture, step.settings)
            figure = scope.draw_modbus(capture, asked, answered, step.settings)
        figure.savefig(args.png, dpi=200)
        print(f"saved {args.png}")
    if not args.png and not args.save:
        print(scope.text_scope(capture, args.width))
        if level < 3:
            data = bytes((c.value if level == 1 else c.somi) & 255 for c in step.decoded)
            print(f"{data.hex(' ')}  {printable(data)}")
        else:
            print(step.text)
    return 0


def short_question(bench: Bench) -> bytes:
    """A request for the first registers only, so that both frames fit into one picture."""
    lock = bench.lock.config
    return modbus.read_request(lock.slave, lock.first_register - 1, min(3, len(lock.registers)))


def rtu_pair(capture: Capture, line: uart.UartConfig) -> tuple[modbus.RtuFrame, modbus.RtuFrame]:
    """The question and the answer of a Modbus capture."""
    frames = [modbus.split_frames(uart.decode(capture[n], capture.rate, line), line)[0] for n in ("BRIDGE", "LOCK")]
    return frames[0], frames[1]


def _decode(args: argparse.Namespace) -> int:
    names = args.channels.split(",") if args.channels else None
    capture = files.load(args.file, names)
    order = names or list(capture.channels)
    volts = capture[order[0]]
    if args.invert:
        volts = float(volts.max()) + float(volts.min()) - volts
    if args.protocol in ("uart", "modbus"):
        line = uart.UartConfig.parse(args.line) if args.line else uart.detect(volts, capture.rate)
        chars = uart.decode(volts, capture.rate, line)
        print(f"{line}, {len(chars)} characters, {sum(not c.ok for c in chars)} with errors")
        if args.protocol == "uart":
            data = bytes(c.value & 255 for c in chars)
            for i in range(0, len(data), 16):
                print(
                    f"{chars[i].start * 1000:12.3f} ms  {data[i : i + 16].hex(' '):<47} | {printable(data[i : i + 16])}"
                )
        else:
            for frame in modbus.split_frames(chars, line):
                print(f"{frame.start * 1000:12.3f} ms  {frame.data.hex(' ')}  {modbus.describe(frame)}")
    elif args.protocol == "can":
        rate = args.rate or 250e3
        coarse = capture.rate / rate < 5
        clock = can.CanTiming(rate, **(can.COARSE if coarse else can.FINE))
        for reading in can.decode(volts, capture.rate, clock, both_edges=coarse):
            text = f"{reading.error} error"
            if reading.frame:
                text = f"{reading.frame!s:<26} {'ack' if reading.acknowledged else 'no ack'}"
            print(f"{reading.start * 1000:12.3f} ms  {text}")
    else:
        if len(order) < 3:
            raise ValueError(
                "name the channels in the order CS,CLK,SIMO,SOMI, for example --channels CS#,CLK,MOSI,MISO"
            )
        pins = dict(zip(("CS", "CLK", "SIMO", "SOMI"), order, strict=False))
        clocked = spi.SpiConfig(args.rate or spi.detect_rate(capture, pins["CLK"]), args.mode)
        for word in spi.decode(capture, clocked, pins):
            print(f"{word.start * 1000:12.3f} ms  out {word.simo:02x}  in {word.somi:02x}")
    return 0


def _timing(args: argparse.Namespace) -> int:
    clock = args.clock * 1e6
    if clock <= 0 or (args.rate is not None and args.rate <= 0):
        raise ValueError("the clock and the rate must be positive")
    if args.module == "sci":
        found = timing.sci(clock, args.rate or 9600)
        print(f"BRR {found.register}, {found.rate:.1f} bit/s, error {found.error * 100:+.3f} %")
    elif args.module == "spi":
        rate = args.rate or 500e3
        print(f"SPI at {rate / 1000:g} kbit/s from SYSCLK {args.clock:g} MHz")
        for divider, lspclk, setting in timing.spi_options(clock, rate):
            slowest, fastest = (r / 1e3 for r in timing.spi_range(lspclk))
            text = f"SPIBRR {setting.register}, error {setting.error * 100:+.2f} %" if setting else "out of reach"
            head = f"  SYSCLK/{divider:<2} LSPCLK {lspclk / 1e6:7.3f} MHz"
            print(f"{head}  {slowest:7.1f} to {fastest:7.0f} kbit/s  {text}")
    elif args.module == "can":
        rate = args.rate or 250e3
        print(f"CAN at {rate / 1000:g} kbit/s from {args.clock:g} MHz")
        for option in list(timing.can_options(clock, rate))[:8]:
            head = f"  BRP {option.brp:<4} TSEG1 {option.tseg1:<3} TSEG2 {option.tseg2:<2} SJW {option.sjw}"
            tolerance = f"each clock may be off by {option.clock_tolerance() * 100:.2f} %"
            print(f"{head}  sample at {option.sample_point * 100:.1f} %, {tolerance}")
    else:
        print(f"{'module':<14}{'clock':>8}{'wanted':>10}{'register':>10}{'rate':>10}   from the formula")
        for row in timing.CLASS_SETTINGS:
            register, rate = row.computed()
            verdict = "same" if row.agrees else f"differs: {register}, {rate:.0f}"
            head = f"{row.module:<14}{row.clock / 1e6:>5g} MHz{row.wanted:>10.0f}"
            print(f"{head}{row.register:>10}{row.rate:>10}   {verdict}")
    return 0


def _config(args: argparse.Namespace) -> int:
    print(config.default_text() if args.random is None else config.to_toml(config.random_lock(args.random)), end="")
    return 0


def parser() -> argparse.ArgumentParser:
    """The command line."""
    top = argparse.ArgumentParser(prog="buslock", description="A lock with four buses, opened by reading waveforms.")
    top.add_argument("--version", action="version", version=f"buslock {__version__}")
    commands = top.add_subparsers(dest="command", required=True, metavar="command")

    solve = commands.add_parser("solve", help="open the lock and show every step")
    solve.add_argument("--quiet", action="store_true", help="only the result")
    solve.set_defaults(run=_solve)
    play = commands.add_parser("play", help="open the lock yourself in the terminal")
    play.set_defaults(run=_play)
    serve = commands.add_parser("serve", help="put the lock on a TCP port for other programs")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=7000)
    serve.add_argument("--speed", type=float, default=1.0, help="bus time against real time (default %(default)s)")
    serve.set_defaults(run=_serve)
    show = commands.add_parser("scope", help="look at the waveform of a level")
    show.add_argument("what", choices=sorted(LEVELS))
    show.add_argument("--png", metavar="FILE", help="draw an annotated picture")
    show.add_argument("--save", metavar="FILE", help="save the samples as .sr (PulseView), .csv or .vcd")
    show.add_argument("--width", type=int, default=96, help="columns of the text scope")
    show.set_defaults(run=_scope)
    for sub in (solve, play, serve, show):
        _add_lock(sub)

    read = commands.add_parser("decode", help="decode a capture from a logic analyser or a scope")
    read.add_argument("file", help=".sr from sigrok or PulseView, or .csv with a time column")
    read.add_argument("protocol", choices=("uart", "spi", "can", "modbus"))
    read.add_argument("--channels", metavar="NAMES", help="channels to use, for SPI in the order CS,CLK,SIMO,SOMI")
    read.add_argument("--line", metavar="'9600 8E1'", help="UART settings, found from the signal without this")
    read.add_argument("--rate", type=float, help="bit rate of CAN or SPI")
    read.add_argument("--mode", type=int, default=0, help="SPI mode")
    read.add_argument("--invert", action="store_true", help="the line idles low, as on RS-232")
    read.set_defaults(run=_decode)

    clocks = commands.add_parser("timing", help="clock dividers of the C2000 modules")
    clocks.add_argument("module", choices=("sci", "spi", "can", "class"))
    clocks.add_argument(
        "--clock", type=float, default=200.0, help="module clock in MHz: LSPCLK for sci, SYSCLK for spi and can"
    )
    clocks.add_argument("--rate", type=float, help="wanted rate in bit/s")
    clocks.set_defaults(run=_timing)

    settings = commands.add_parser("config", help="print a lock file")
    settings.add_argument("--random", metavar="N", type=int, help="a random lock instead of the built-in one")
    settings.set_defaults(run=_config)
    return top


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point. Returns 0 when the command did what it says, 1 when the lock stayed closed, 2 for wrong input."""
    args = parser().parse_args(argv)
    try:
        code = int(args.run(args))
        sys.stdout.flush()
        return code
    except BrokenPipeError:
        # the program behind the pipe, for example head, has read enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except LockError as reason:
        print(f"the lock stayed closed: {reason}", file=sys.stderr)
        return 1
    except (ValueError, OSError, KeyError) as reason:
        print(f"error: {reason}", file=sys.stderr)
        return 2
