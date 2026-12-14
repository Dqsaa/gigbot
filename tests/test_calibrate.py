import pytest

from deploy.calibrate import MAX_ERROR, TARGETS, fit, for_output


def tap(x, y):
    """A panel that is mirrored left to right and does not reach its edges."""
    return 0.95 - 0.9 * x / 480, 0.08 + 0.85 * y / 320


def test_fit_undoes_a_mirrored_panel():
    matrix, error = fit([tap(*t) for t in TARGETS])
    assert error < 0.01
    x, y = tap(100, 280)
    assert matrix[0] * x + matrix[1] * y + matrix[2] == pytest.approx(100 / 480)
    assert matrix[3] * x + matrix[4] * y + matrix[5] == pytest.approx(280 / 320)


@pytest.mark.parametrize("cross", range(5))
def test_fit_notices_a_bad_tap(cross):
    taps = [tap(*t) for t in TARGETS]
    x, y = TARGETS[cross]
    taps[cross] = tap(x + (90 if x < 240 else -90), y)
    assert fit(taps)[1] > MAX_ERROR


def test_fit_refuses_taps_in_one_place():
    with pytest.raises(ValueError):
        fit([(0.5, 0.5)] * 5)


def test_for_output_turns_with_the_screen():
    assert for_output([1, 0, 0, 0, 1, 0], "180") == [-1, 0, 1, 0, -1, 1]
    with pytest.raises(SystemExit):
        for_output([1, 0, 0, 0, 1, 0], "90")
