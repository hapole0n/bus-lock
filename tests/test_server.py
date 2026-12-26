"""The lock behind a TCP port, opened with a plain socket, python-can and pymodbus."""

import asyncio
import socket
import threading
import time

import pytest

from buslock import config, messages
from buslock.bench import Bench
from buslock.can import CanFrame
from buslock.server import BridgeServer, from_slcan, to_slcan


@pytest.fixture
def served():
    """A bench whose bridge listens on a free port in another thread."""
    bench = Bench(config.load())
    loop, ready, port = asyncio.new_event_loop(), threading.Event(), []
    log: list[str] = []

    def work() -> None:
        asyncio.set_event_loop(loop)
        server = loop.run_until_complete(BridgeServer(bench, speed=30, log=log.append).start("127.0.0.1", 0))
        port.append(server.sockets[0].getsockname()[1])
        ready.set()
        loop.run_forever()

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    assert ready.wait(5)
    yield bench, port[0], log
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)


def until(condition, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    return bool(condition())


def receive(sock: socket.socket, mark: bytes, count: int = 1) -> bytes:
    data = b""
    while data.count(mark) < count:
        part = sock.recv(4096)
        assert part, "the bridge closed the connection"
        data += part
    return data


def test_plain_socket_on_the_first_two_levels(served):
    bench, port, log = served
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        hint = messages.parse(receive(sock, b"\n", 2).split(b"\n")[1].decode())
        sock.sendall(bytes.fromhex(hint.key))
        assert until(lambda: bench.led == 2)
    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.sendall(bytes(int(hint["LENGTH"])))
        hint = messages.parse(receive(sock, b"\0").split(b"\0")[0].decode())
        sock.sendall(bytes.fromhex(hint.key))
        assert until(lambda: bench.led == 3)
    assert until(lambda: "the LED blinks 3 times" in log)


def test_python_can_opens_the_can_level(served):
    can = pytest.importorskip("can")
    bench, port, _ = served
    bench.lock.level = 3
    knock, final = bench.lock.config.knock, bench.lock.config.can_key

    def message(frame: CanFrame):
        return can.Message(arbitration_id=frame.id, data=frame.data, is_extended_id=False)

    with can.Bus(
        interface="slcan", channel=f"socket://127.0.0.1:{port}", bitrate=250_000, sleep_after_open=0.05
    ) as bus:
        bus.send(message(knock))
        data = b""
        while b"\0" not in data:
            received = bus.recv(5)
            assert received is not None
            assert received.arbitration_id == bench.lock.config.answer_id
            data += bytes(received.data)
        assert messages.parse(data.partition(b"\0")[0].decode()).key == str(final)
        bus.send(message(final))
        assert until(lambda: bench.led == 4)


def test_pymodbus_reads_the_last_text(served):
    pytest.importorskip("pymodbus")
    from pymodbus import FramerType
    from pymodbus.client import ModbusTcpClient

    bench, port, log = served
    bench.lock.level = 4
    lock = bench.lock.config
    client = ModbusTcpClient("127.0.0.1", port=port, framer=FramerType.RTU)
    assert client.connect()
    refused = client.read_holding_registers(lock.first_register, count=17, device_id=lock.slave)
    assert refused.isError()
    answer = client.read_holding_registers(lock.first_register - 1, count=17, device_id=lock.slave)
    client.close()
    text = b"".join(value.to_bytes(2, "big") for value in answer.registers)
    assert text.rstrip(b"\0").decode() == lock.text
    assert bench.is_open
    assert until(lambda: "the lock is open" in log)


@pytest.mark.parametrize("text", ["3E9#1F", "123#", "18FF0102#0011223344556677", "123#R3", "18FF0102#R0"])
def test_slcan_lines(text):
    frame = CanFrame.parse(text)
    assert from_slcan(to_slcan(frame).rstrip("\r")) == frame


def test_slcan_as_other_adapters_write_it():
    assert to_slcan(CanFrame.parse("3E9#1F")) == "t3E911F\r"
    assert to_slcan(CanFrame.parse("18FF0102#AB")) == "T18FF01021AB\r"


def test_slcan_commands():
    bench = Bench(config.load())
    bench.lock.level = 3
    bridge = BridgeServer(bench)
    assert bridge._slcan("t3E911F") == "\a", "no speed was chosen"
    assert bridge._slcan("S9") == "\a"
    assert bridge._slcan("S6") == "\r"
    assert bridge._slcan("t3E911F") == "\a", "500 kbit/s on a bus with 250 kbit/s"
    assert bridge._slcan("S5") == "\r"
    assert bridge._slcan("O") == "\r"
    assert bridge._slcan("t3E911F") == "\r"
    assert bridge._slcan("tXYZ") == "\a"
    assert bridge._slcan("V").startswith("V")
    assert bridge._slcan("?") == "\a"
    with pytest.raises(ValueError, match="positive"):
        BridgeServer(bench, speed=0)
