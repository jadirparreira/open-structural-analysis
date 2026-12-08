from math import sqrt

import pytest

from osa.verification.cold_formed_resistance import (
    distortional_compression_resistance,
    global_compression_resistance,
    web_shear_resistance,
)


@pytest.mark.parametrize(
    "height, expected",
    [
        (100.0, 0.6 * 345 * 100 * 2 / 1100),
        (120.0, 0.65 * 2**2 * sqrt(5 * 345 * 200000) / 1100),
        (300.0, 0.905 * 200000 * 5 * 2**3 / 300 / 1100),
    ],
)
def test_web_shear_three_regimes(height, expected):
    assert web_shear_resistance(height, 2, 345, 200000) == pytest.approx(expected)


@pytest.mark.parametrize("critical_kn", [100, 1000])
def test_global_compression_uses_both_buckling_branches(critical_kn):
    slenderness2 = 780 * 345 / (critical_kn * 1000)
    chi = 0.658**slenderness2 if slenderness2 <= 2.25 else 0.877 / slenderness2
    assert global_compression_resistance(780, 700, 345, critical_kn) == pytest.approx(chi * 700 * 345 / 1200)


def test_effective_area_cannot_exceed_gross_area():
    with pytest.raises(ValueError):
        global_compression_resistance(780, 781, 345, 100)


@pytest.mark.parametrize("critical_kn", [100, 1000])
def test_distortional_compression(critical_kn):
    slenderness = sqrt(780 * 345 / (critical_kn * 1000))
    power = slenderness**1.2
    chi = 1 if slenderness <= 0.561 else (1 - 0.25 / power) / power
    assert distortional_compression_resistance(780, 345, critical_kn) == pytest.approx(chi * 780 * 345 / 1200)
