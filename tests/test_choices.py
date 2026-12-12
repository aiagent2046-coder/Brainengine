import pytest

from brainengine import BrainValidationError, rank_choices


def test_history_can_change_the_decision_but_context_can_override_it() -> None:
    eligible = {"reserve_pair": (4.0, -4.0), "solo": (0.0, 0.0)}
    assert rank_choices(0.4, eligible)[0][0] == "solo"
    assert rank_choices(0.8, eligible)[0][0] == "reserve_pair"
    # The same probability, but this resource is now scarce.
    assert rank_choices(0.8, {**eligible, "reserve_pair": (1.0, -8.0)})[0][0] == "solo"
    assert rank_choices(0.5, eligible) == [("reserve_pair", 0.0), ("solo", 0.0)]
    assert rank_choices(0.8, {}) == []


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), True, 10**600])
def test_invalid_scores_never_select_an_action(invalid: float) -> None:
    with pytest.raises(BrainValidationError):
        rank_choices(0.6, {"x": (1.0, invalid)})
    with pytest.raises(BrainValidationError):
        rank_choices(invalid, {"x": (1.0, 0.0)})
