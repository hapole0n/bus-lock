"""Pictures: the annotations come from the decoded data, so their number and text can be checked."""

import numpy as np
import pytest
from matplotlib.patches import Rectangle

from buslock import scope
from buslock.bench import Bench, Wiring
from buslock.cli import interesting, rtu_pair, short_question
from buslock.config import load
from buslock.solver import Solver
from buslock.wave import Capture


@pytest.fixture(scope="module")
def solved():
    bench = Bench(load(), Wiring(noise=0.05), 3)
    return bench, list(Solver(bench).steps())


def texts(ax) -> list[str]:
    return [t.get_text() for t in ax.texts]


def boxes(ax) -> int:
    return sum(isinstance(p, Rectangle) for p in ax.patches)


def test_uart_picture(solved):
    capture, step = interesting(solved[1], 1)
    strip = scope.draw_uart(capture, step.decoded, step.settings).axes[1]
    assert boxes(strip) == 4 * 11 + 4
    assert "0x4B  'K'" in texts(strip)
    assert texts(strip).count("S") == texts(strip).count("E") == 4
    assert sum(t.startswith("P") for t in texts(strip)) == 4


def test_spi_picture(solved):
    capture, step = interesting(solved[1], 2)
    strip = scope.draw_spi(capture, step.decoded, step.settings).axes[-1]
    assert boxes(strip) == 2 * (8 + 8 + 1)
    assert "out 0x00, in 0x4B  'K'" in texts(strip)


def test_can_picture(solved):
    capture, step = interesting(solved[1], 3)
    fig = scope.draw_can(capture, step.decoded[0], step.settings)
    strip = fig.axes[2]
    assert texts(strip).count("stuffed") == 4
    assert "0x3E9" in texts(strip)
    assert "0x4BE5, computed 0x4BE5" in texts(strip)


def test_modbus_picture(solved):
    bench, steps = solved
    line = steps[-1].settings
    capture = bench.modbus_query(short_question(bench), line)
    strip = scope.draw_modbus(capture, *rtu_pair(capture, line), line).axes[2]
    assert "slave\n23" in texts(strip)
    assert "address\n11" in texts(strip)
    assert "5468\n'Th'" in texts(strip)


def test_text_scope_follows_the_line():
    volts = np.repeat([0.0, 3.3, 0.0, 3.3], 100)
    text = scope.text_scope(Capture(1e6, {"D": volts, "LONG": np.zeros(400)}), columns=8)
    first, second, axis = text.splitlines()
    assert first == "   D \u2581\u2581\u2594\u2594\u2581\u2581\u2594\u2594"
    assert second == "LONG " + "\u2581" * 8
    assert axis.strip().startswith("0 us")


def test_text_scope_shades_what_is_too_fast():
    volts = np.tile([0.0, 3.3], 200)
    assert "\u2592" in scope.text_scope(Capture(1e6, {"D": volts}), columns=10)
