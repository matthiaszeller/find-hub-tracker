import pytest

from findhub_tracker.domain.geo import haversine_m


@pytest.mark.parametrize(
    ("args", "expected", "tol"),
    [
        ((52.0, 13.0, 52.0, 13.0), 0.0, 1e-6),
        ((0.0, 0.0, 0.0, 1.0), 111_195.0, 50.0),
        ((52.5200, 13.4050, 48.8566, 2.3522), 877_460.0, 2_000.0),
        ((90.0, 0.0, -90.0, 0.0), 20_015_087.0, 100.0),
    ],
)
def test_haversine(args: tuple[float, float, float, float], expected: float, tol: float) -> None:
    assert haversine_m(*args) == pytest.approx(expected, abs=tol)


def test_symmetric() -> None:
    assert haversine_m(1, 2, 3, 4) == pytest.approx(haversine_m(3, 4, 1, 2))
