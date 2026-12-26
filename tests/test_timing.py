"""Clock dividers: the values of the Simulink models, the limits of the registers, the example of the Bosch paper."""

import pytest

from buslock import timing
from buslock.spi import SpiConfig
from buslock.timing import CanSetting


@pytest.mark.parametrize("row", timing.CLASS_SETTINGS, ids=lambda r: f"{r.module} {r.clock / 1e6:g} MHz")
def test_formulas_give_the_settings_of_the_class(row):
    assert row.agrees, row.computed()


def test_uart_divider_from_both_peripheral_clocks():
    assert timing.sci(200e6, 9600).register == 2603
    assert timing.sci(50e6, 9600).register == 650
    assert abs(timing.sci(50e6, 9600).error) < 1e-4
    with pytest.raises(timing.RateError, match="1 to 65535"):
        timing.sci(200e6, 300)


def test_why_the_spi_level_needed_a_slower_peripheral_clock():
    with pytest.raises(timing.RateError, match="needs SPIBRR 399"):
        timing.spi(200e6, 500e3)
    assert timing.spi_range(200e6)[0] == 1_562_500
    possible = [divider for divider, _, setting in timing.spi_options(200e6, 500e3) if setting]
    assert possible == [4, 6, 8, 10, 12, 14]
    exact = [divider for divider, _, setting in timing.spi_options(200e6, 500e3) if setting and setting.error == 0]
    assert exact == [4, 8, 10]


def test_spi_register_stays_in_its_range():
    for rate in (390_625, 500_000, 3e6, 12.5e6):
        assert 3 <= timing.spi(50e6, rate).register <= 127
    with pytest.raises(timing.RateError):
        timing.spi(50e6, 25e6)


def test_can_setting_of_the_class():
    setting = CanSetting(200e6, 80, 5, 4, 2)
    assert setting.rate == 250_000
    assert setting.sample_point == pytest.approx(0.6)
    assert setting.clock_tolerance() == pytest.approx(0.01)


def test_clock_tolerance_of_the_example_in_the_bosch_paper():
    """Propagation 1, both phase segments and SJW 4 quanta: 1.58 %, the largest value CAN can reach."""
    assert CanSetting(200e6, 80, 5, 4, 4).clock_tolerance() == pytest.approx(0.0158, abs=1e-4)


@pytest.mark.parametrize("rate", [125e3, 250e3, 500e3, 1e6])
def test_every_proposed_can_setting_is_exact_and_allowed(rate):
    options = list(timing.can_options(200e6, rate))
    assert options
    for option in options:
        assert option.rate == rate
        assert 1 <= option.brp <= 1024
        assert 2 <= option.tseg1 <= 16
        assert 1 <= option.tseg2 <= 8
        assert 8 <= option.quanta <= 25
        assert option.sjw <= min(4, option.tseg2)
    assert abs(options[0].sample_point - 0.875) <= abs(options[-1].sample_point - 0.875)


def test_the_setting_of_the_class_is_among_the_proposals():
    found = [(o.brp, o.tseg1, o.tseg2) for o in timing.can_options(200e6, 250e3, sample_point=0.6, sjw=2)]
    assert (80, 5, 4) in found[:4]


@pytest.mark.parametrize(
    ("scheme", "idle", "read_after"),
    [
        (("Rising_edge", "No_delay"), 0, 0),
        (("Rising_edge", "Delay_half_cycle"), 0, 1),
        (("Falling_edge", "No_delay"), 1, 1),
        (("Falling_edge", "Delay_half_cycle"), 1, 0),
    ],
)
def test_names_of_the_spi_clock_schemes(scheme, idle, read_after):
    """Without delay the C2000 sends on the named edge and reads on the other, with delay it reads on the named one."""
    config = SpiConfig(mode=timing.SPI_SCHEMES[scheme])
    assert config.cpol == idle
    assert config.sample_level == read_after
