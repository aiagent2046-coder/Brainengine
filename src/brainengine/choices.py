"""Local decisions from a learned probability and application-defined consequences."""

from __future__ import annotations

import math
import sys
from collections.abc import Mapping

from .exceptions import BrainValidationError


def _finite(value: float) -> bool:
    return (
        isinstance(value, (float, int))
        and not isinstance(value, bool)
        and -sys.float_info.max <= value <= sys.float_info.max
    )


def rank_choices(
    probability: float,
    utilities: Mapping[str, tuple[float, float]],
) -> list[tuple[str, float]]:
    """Rank available actions by expected utility, preserving input order on ties.

    Each pair holds the value of the action if the event occurs and if it does
    not occur, respectively. No action is executed. Supply only eligible actions.
    """
    if not _finite(probability) or not 0 <= probability <= 1:
        raise BrainValidationError(422, "probability must be a finite number in [0, 1].")
    scores: list[tuple[str, float]] = []
    for action, values in utilities.items():
        if not isinstance(action, str) or not action.strip():
            raise BrainValidationError(422, "An action identifier must be a non-empty string.")
        if not isinstance(values, tuple) or len(values) != 2 or not all(map(_finite, values)):
            raise BrainValidationError(422, "Each action requires two finite utilities.")
        yes, no = values
        score = probability * yes + (1 - probability) * no
        if not math.isfinite(score):
            raise BrainValidationError(422, "Action score is outside the supported range.")
        scores.append((action, score))
    return sorted(scores, key=lambda entry: entry[1], reverse=True)
