"""Lock files, random locks and the messages made from them."""

import tomllib

import pytest

from buslock import config, messages


def changed(table: str, **values) -> dict:
    data = tomllib.loads(config.default_text())
    data[table] |= values
    return data


def test_the_built_in_lock():
    lock = config.load()
    assert str(lock.uart) == "9600 8E1"
    assert lock.spi.rate == 500_000
    assert lock.can.bitrate == 250_000
    assert lock.registers[lock.first_register - 1] == int.from_bytes(lock.text[:2].encode(), "big")
    assert lock.last_register - lock.first_register + 1 == len(lock.registers) == 17


@pytest.mark.parametrize("seed", range(12))
def test_random_locks_survive_a_lock_file(seed):
    lock = config.random_lock(seed)
    assert config.from_dict(tomllib.loads(config.to_toml(lock))) == lock
    assert config.random_lock(seed) == lock


def test_a_lock_file_on_disk(tmp_path):
    path = tmp_path / "lock.toml"
    path.write_text(config.to_toml(config.random_lock(3)), encoding="utf-8")
    assert config.load(path) == config.random_lock(3)


@pytest.mark.parametrize(
    ("table", "values", "reason"),
    [
        ("uart", {"key": 0}, "UART key"),
        ("uart", {"line": "9600 7E1"}, "8 data bits"),
        ("uart", {"speed": 1}, "check speed"),
        ("spi", {"key": 0}, "SPI key"),
        ("spi", {"mode": 5}, "modes 0 to 3"),
        ("can", {"answer": 0x3E9}, "three different"),
        ("can", {"knock": "3E9#"}, "at least one byte"),
        ("can", {"key": "18FF0102#00"}, "11 bit identifier"),
        ("modbus", {"slave": 0}, "1 to 247"),
        ("modbus", {"first": 0}, "numbered from 1"),
        ("modbus", {"text": ""}, "printable"),
        ("modbus", {"text": "za\u017c\u00f3\u0142\u0107"}, "printable"),
    ],
)
def test_mistakes_are_explained(table, values, reason):
    with pytest.raises(ValueError, match=reason):
        config.from_dict(changed(table, **values))


def test_unknown_tables_are_refused():
    with pytest.raises(ValueError, match="has the tables"):
        config.from_dict(tomllib.loads(config.default_text()) | {"i2c": {}})


@pytest.mark.parametrize("seed", range(8))
def test_messages_say_what_the_next_level_needs(seed):
    lock = config.random_lock(seed)
    first = messages.parse(messages.uart_message(lock).decode())
    assert int(first.key, 16) == lock.uart_key
    assert (first.next, float(first["RATE"]), int(first["MODE"])) == ("SPI", lock.spi.rate, lock.spi.mode)
    assert int(first["LENGTH"]) == len(messages.spi_message(lock))
    second = messages.parse(messages.spi_message(lock).decode().rstrip("\0"))
    assert (int(second.key, 16), second["KNOCK"]) == (lock.spi_key, str(lock.knock))
    third = messages.parse(messages.can_message(lock).decode().rstrip("\0"))
    assert third.key == str(lock.can_key)
    assert third["REGISTERS"] == f"{lock.first_register}-{lock.last_register}"


def test_text_without_a_key_is_not_a_message():
    with pytest.raises(ValueError, match="no key"):
        messages.parse("hello")
    with pytest.raises(ValueError, match="does not say LENGTH"):
        messages.parse("KEY=1; NEXT=SPI")["LENGTH"]


def test_printable():
    assert messages.printable(b"A\0\n~\x7f") == "A..~."
