import pytest

from osa.verification.cold_formed_tension import tension_resistance


@pytest.mark.parametrize("net, expected", [(700, 233.333333333), (780, 244.636363636)])
def test_tension_resistance_considers_yield_and_net_section_outside_connection(net, expected):
    result = tension_resistance(780, net, 345, 450)
    assert result.gross_yield_kn == pytest.approx(244.636363636)
    assert result.net_fracture_kn == pytest.approx(net * 450 / 1350)
    assert result.resistance_kn == pytest.approx(expected)


@pytest.mark.parametrize("net", [781, 0])
def test_invalid_areas_are_rejected(net):
    with pytest.raises(ValueError):
        tension_resistance(780, net, 345, 450)
