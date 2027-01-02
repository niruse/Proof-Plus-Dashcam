"""The odometer the cloud reports, kept from going backwards.

The cloud's total now and then comes a few kilometres lower than the one
before it. The sensor is a total that only grows, so Home Assistant's recorder
takes a lower value for a meter that was reset: it warns, and the long-term
statistics lose the distance. A small step back is therefore not shown; a
large one is a real reset (a new or wiped dashcam) and is.

Nothing here imports Home Assistant, so it can be tested on its own.
"""
from __future__ import annotations

#: A drop below this share of the last total is a reset, not a wobble.
RESET_BELOW = 0.9


def steady(previous: float | None, reported: float | None) -> float | None:
    """The total to show, given the one shown before and the one reported now."""
    if reported is None or previous is None or reported >= previous:
        return reported
    if reported < previous * RESET_BELOW:
        return reported
    return previous
