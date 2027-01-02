"""The total distance never steps back a little (odometer.py, pure Python)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "proof_plus" / "odometer.py"
_SPEC = importlib.util.spec_from_file_location("proof_odometer", _PATH)
odometer = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(odometer)


def run(values, start=None):
    shown, out = start, []
    for value in values:
        shown = odometer.steady(shown, value)
        out.append(shown)
    return out


def test_a_small_step_back_is_not_shown():
    assert run([7156.3, 7150.2, 7153.0, 7160.0]) == [7156.3, 7156.3, 7156.3, 7160.0]


def test_a_large_drop_is_a_reset():
    assert run([7160.0, 12.0, 12.5]) == [7160.0, 12.0, 12.5]


def test_the_first_value_is_taken_as_it_is():
    assert odometer.steady(None, 7150.2) == 7150.2


def test_the_value_restored_after_a_restart_counts_as_the_last_one():
    assert run([7150.2], start=7156.3) == [7156.3]


def test_no_value_stays_no_value_and_does_not_lose_the_last_one():
    assert odometer.steady(7156.3, None) is None
    assert odometer.steady(None, None) is None


def test_the_edge_of_a_reset():
    assert odometer.steady(1000.0, 900.0) == 1000.0  # exactly 10 % lower: still a wobble
    assert odometer.steady(1000.0, 899.9) == 899.9
    assert odometer.steady(0.0, 0.0) == 0.0
