"""The lock, the bench and the solver together. Everything between the two sides passes through samples."""

from collections import Counter

import numpy as np
import pytest

from buslock import can, config, modbus, uart
from buslock.bench import Bench, Wiring, wired_and
from buslock.solver import LockError, Solver, _between, _twice, _whole_messages, solve
from buslock.wave import Line


def at_level(level: int, wiring: Wiring | None = None) -> Bench:
    bench = Bench(config.load(), wiring)
    bench.lock.level = level
    return bench


def test_the_built_in_lock_opens():
    bench = Bench(config.load())
    result = solve(bench)
    lock = bench.lock.config
    assert bench.is_open
    assert result.text == lock.text
    assert result.keys == (f"{lock.uart_key:02x}", f"{lock.spi_key:02x}", str(lock.can_key))
    assert 0.2 < result.bus_time < 0.6
    assert [s.level for s in result.steps] == sorted(s.level for s in result.steps)


@pytest.mark.parametrize("seed", range(30))
def test_random_locks_open(seed):
    lock = config.random_lock(seed)
    assert solve(Bench(lock, seed=seed)).text == lock.text


@pytest.mark.parametrize(
    "wiring",
    [
        Wiring(noise=0.0),
        Wiring(noise=0.5),
        Wiring(clock_error=0.01),
        Wiring(clock_error=-0.01),
        Wiring(jitter=0.05),
        Wiring(noise=0.2, samples_per_bit=8),
        Wiring(rise=0.15),
    ],
    ids=["clean", "0.5 V noise", "slow lock", "fast lock", "jitter", "8 samples", "slow edges"],
)
@pytest.mark.parametrize("seed", [100, 101, 102])
def test_bad_wires(wiring, seed):
    lock = config.random_lock(seed)
    assert solve(Bench(lock, wiring, seed)).text == lock.text


def test_the_player_who_knows_the_line_needs_no_detection():
    bench = Bench(config.load())
    steps = list(Solver(bench, bench.lock.config.uart).steps())
    assert "detect" not in [s.action for s in steps]
    assert bench.is_open


def test_only_the_right_byte_opens_level_one():
    bench = Bench(config.load())
    line = bench.lock.config.uart
    for wrong in (0x5D, 0x5B, 0x00, 0xFF):
        bench.uart_send(bytes([wrong]), line)
    assert bench.led == 1
    bench.uart_send(bytes([0x5C]), uart.UartConfig(9600, 8, "odd"))
    bench.uart_send(bytes([0x5C]), uart.UartConfig(19200, 8, "even"))
    assert bench.led == 1
    bench.uart_send(bytes([0x5C]), line)
    assert bench.led == 2


def test_reading_the_spi_message_never_opens_the_level():
    """Noise on the silent SIMO line used to be read as words. One of 256 words would have been the key."""
    bench = at_level(2, Wiring(noise=0.1))
    for _ in range(4):
        bench.spi_exchange([0] * 256, bench.lock.config.spi)
    assert bench.led == 2


def test_only_the_right_word_opens_level_two():
    bench = at_level(2)
    config_ = bench.lock.config.spi
    bench.spi_exchange([w for w in range(256) if w != bench.lock.config.spi_key], config_)
    assert bench.led == 2
    bench.spi_exchange([bench.lock.config.spi_key], config_)
    assert bench.led == 3


def test_the_can_level_is_silent_until_somebody_knocks():
    bench = at_level(3)
    timing = bench.lock.config.can
    capture, reading = bench.can_listen(timing)
    assert reading is None
    assert np.ptp(can.difference(capture)) < 0.5
    _, heard = bench.can_send(can.CanFrame.parse("123#00"), timing)
    assert heard, "every valid frame is acknowledged"
    assert bench.can_listen(timing)[1] is None
    bench.can_send(bench.lock.config.knock, timing)
    assert bench.can_listen(timing)[1].frame.id == bench.lock.config.answer_id


def test_a_frame_at_the_wrong_speed_is_not_acknowledged():
    bench = at_level(3)
    _, heard = bench.can_send(bench.lock.config.knock, can.CanTiming(500_000))
    assert not heard


def test_the_acknowledge_bit_is_on_the_wires():
    bench = at_level(3)
    timing = bench.lock.config.can
    capture, _ = bench.can_send(bench.lock.config.knock, timing)
    (reading,) = can.decode(can.difference(capture), capture.rate, timing, can.DIFFERENTIAL)
    assert reading.acknowledged


def test_the_lock_repeats_a_frame_that_was_not_acknowledged():
    bench = at_level(3)
    timing = bench.lock.config.can
    bench.can_send(bench.lock.config.knock, timing)
    first = bench.lock.can_frame()
    assert bench.can_listen(can.CanTiming(125_000))[1] is None
    assert bench.lock.can_frame() == first
    assert bench.can_listen(timing)[1].frame == first
    assert bench.lock.can_frame() != first


def test_the_text_may_be_read_in_two_halves():
    bench = at_level(4)
    lock = bench.lock.config
    bench.modbus_query(modbus.read_request(lock.slave, lock.first_register - 1, 9), lock.modbus)
    assert not bench.is_open
    bench.modbus_query(modbus.read_request(lock.slave, lock.first_register + 8, 8), lock.modbus)
    assert bench.is_open


def test_forgetting_that_addresses_start_at_zero_gives_an_exception():
    bench = at_level(4)
    lock = bench.lock.config
    request = modbus.read_request(lock.slave, lock.first_register, len(lock.registers))
    capture = bench.modbus_query(request, lock.modbus)
    (frame,) = modbus.split_frames(uart.decode(capture["LOCK"], capture.rate, lock.modbus), lock.modbus)
    assert "illegal data address" in modbus.describe(frame)


def test_an_answer_starts_after_the_silent_interval():
    bench = at_level(4)
    line = bench.lock.config.modbus
    capture = bench.modbus_query(modbus.read_request(23, 11, 1), line)
    asked = uart.decode(capture["BRIDGE"], capture.rate, line)
    answered = uart.decode(capture["LOCK"], capture.rate, line)
    pause = answered[0].start - asked[-1].end
    assert pause == pytest.approx(modbus.silent_interval(line), abs=0.25 * line.bit_time)


def test_a_dead_lock_is_reported():
    bench = Bench(config.load())
    bench.lock.level = 2
    with pytest.raises(LockError, match="nothing on the UART"):
        solve(bench)


def test_bus_time_and_records():
    bench = Bench(config.load())
    bench.uart_listen(0.1)
    bench.uart_send(b"\x01", bench.lock.config.uart)
    assert [r.level for r in bench.records] == [1, 1]
    assert bench.elapsed == pytest.approx(0.1 + 3 * 11 / 9600, rel=1e-3)


def test_two_drivers_on_one_bus():
    first, second = Line.from_bits([1, 0, 1, 1], 1.0), Line.from_bits([1, 1, 1, 0], 1.0)
    assert wired_and(first, second).at(np.arange(4) + 0.5).tolist() == [1, 0, 1, 0]


def test_a_message_counts_after_the_second_equal_copy():
    seen: Counter[str] = Counter()
    assert _twice(seen, ["KEY=0C; FEXT=CAN"]) is None
    assert _twice(seen, ["KEY=0C; NEXT=CAN"]) is None
    assert _twice(seen, ["KEY=0C; NEXT=CAN"]) == "KEY=0C; NEXT=CAN"


def test_pieces_of_messages_are_left_out():
    assert _between(b"XT=CAN\0\0\0KEY=26; NEXT=CAN\0KEY=2", b"\0") == ["KEY=26; NEXT=CAN"]
    chars = [uart.UartChar(i, i + 1, c) for i, c in enumerate(b"IRST\nsecond\nthi")]
    assert _whole_messages(chars) == ["second"]
    damaged = [*chars[:7], uart.UartChar(7, 8, 0x41, parity_ok=False), *chars[8:]]
    assert _whole_messages(damaged) == []
