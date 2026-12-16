"""Trips from the cloud's track (trips.py, pure Python)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "proof_plus" / "trips.py"
_SPEC = importlib.util.spec_from_file_location("proof_trips", _PATH)
trips = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(trips)

T0 = 1_750_000_000
LIMIT = 120


def drive(start, seconds, speed, lat=10.0):
    """One fix a second, driving north at a steady speed."""
    step = speed / 3.6 / 111_195
    return [
        {"t": start + i, "lat": lat + step * i, "lng": 20.0, "speed": speed}
        for i in range(seconds + 1)
    ]


def test_track_rows_become_points():
    good = {"gps": {"valid": True, "time": T0 * 1000, "lat": 1.0, "lng": 2.0, "speed": 5}}
    late = {"gps": {"valid": True, "time": (T0 - 5) * 1000, "lat": 1.0, "lng": 2.0, "speed": 4}}
    bad = [
        {}, None, {"gps": None},
        {"gps": {"valid": False, "time": T0 * 1000, "lat": 1.0, "lng": 2.0}},
        {"gps": {"valid": True, "time": T0 * 1000 + 1, "lat": 0, "lng": 0}},
        {"gps": {"valid": True, "time": T0 * 1000 + 2, "lat": None, "lng": 2.0}},
        {"gps": {"valid": True, "time": T0 * 1000 + 3, "lat": 1.0, "lng": 2.0, "speed": 900}},
    ]
    points = trips.points_from_track([good, *bad, late, good])
    assert [p["t"] for p in points] == [T0 - 5, T0]


def test_distance_and_speed():
    (trip,) = trips.detect_trips(drive(T0, 600, 60), LIMIT)
    assert trip["distance_km"] == pytest.approx(10, abs=0.1)
    assert (trip["duration_min"], trip["top_speed"], trip["average_speed"]) == (10, 60, 60)
    assert trip["speeding"] == 0


def test_ignition_off_splits_and_a_lost_signal_does_not():
    first = drive(T0, 300, 60)
    here, there = first[-1]["lat"], first[-1]["lat"] + 0.05
    parked = drive(first[-1]["t"] + 290, 300, 60, lat=here)
    assert len(trips.detect_trips(first + parked, LIMIT)) == 2
    tunnel = drive(first[-1]["t"] + 290, 300, 60, lat=there)
    assert len(trips.detect_trips(first + tunnel, LIMIT)) == 1
    # Back after hours, elsewhere: the dashcam was off in between.
    later = drive(first[-1]["t"] + 7200, 300, 60, lat=there)
    assert len(trips.detect_trips(first + later, LIMIT)) == 2


def test_moving_the_car_is_not_a_trip():
    assert trips.detect_trips(drive(T0, 60, 10), LIMIT) == []
    assert trips.detect_trips([], LIMIT) == []


def test_a_gps_jump_adds_no_distance():
    points = drive(T0, 600, 60)
    points[300] = {**points[300], "lat": 50.0}
    (trip,) = trips.detect_trips(points, LIMIT)
    assert trip["distance_km"] == pytest.approx(10, abs=0.1)


@pytest.mark.parametrize(
    ("fast", "stretches", "seconds"),
    [
        ([(100, 130)], 1, 30),
        ([(100, 105)], 0, 0),              # too short
        ([(100, 130), (140, 160)], 1, 50),  # a short dip joins them
        ([(100, 130), (200, 220)], 2, 50),
        ([(100, 106), (200, 206)], 0, 0),   # two short ones do not add up
    ],
)
def test_speeding(fast, stretches, seconds):
    points = [
        {**p, "speed": 130 if any(a <= i <= b for a, b in fast) else 100}
        for i, p in enumerate(drive(T0, 600, 100))
    ]
    (trip,) = trips.detect_trips(points, LIMIT)
    assert (trip["speeding"], trip["speeding_seconds"]) == (stretches, seconds)


def test_speeding_by_the_road():
    """100 km/h: fine on a 110 road, speeding on an 80 road, unknown elsewhere."""
    points = drive(T0, 600, 100)

    def roads(group):
        assert group == points
        return [(110, "A")] * 200 + [(80, "B")] * 200 + [(None, "C")] * 201

    (trip,) = trips.detect_trips(points, LIMIT, roads)
    assert trip["speeding_list"] == [
        {"start": T0 + 200, "seconds": 199, "speed": 100, "limit": 80, "road": "B"}
    ]
    assert (trip["speeding"], trip["speeding_seconds"]) == (1, 199)
    assert trip["known_limit_km"] == pytest.approx(trip["distance_km"] * 2 / 3, abs=0.1)
    # A few seconds on the 80 road do not turn the rest into speeding there.
    (trip,) = trips.detect_trips(
        points, 99, lambda group: [(None, "C")] * 300 + [(80, "B")] * 6 + [(None, "C")] * 295
    )
    assert [(s["limit"], s["seconds"]) for s in trip["speeding_list"]] == [(None, 299), (None, 294)]
    # The margin: 100 on a 90 road is not over, and where nothing is known the
    # single limit counts.
    (trip,) = trips.detect_trips(points, LIMIT, lambda group: [(90, None)] * len(group))
    assert trip["speeding"] == 0
    (trip,) = trips.detect_trips(points, 95, lambda group: [(None, None)] * len(group))
    assert (trip["speeding"], trip["known_limit_km"]) == (1, 0)


def test_a_running_trip_waits():
    found = trips.detect_trips(drive(T0, 600, 60), LIMIT)
    end = T0 + 600
    assert trips.finished(found, end + 60, False) == []
    assert trips.finished(found, end + 180, False) == found
    assert trips.finished(found, end + 180, True) == []
    assert trips.finished(found, end + 3600, True) == found


def test_merge():
    whole = trips.detect_trips(drive(T0, 600, 60), LIMIT)
    part = trips.detect_trips(drive(T0, 600, 60)[:400], LIMIT)
    other = trips.detect_trips(drive(T0 + 5000, 600, 60), LIMIT)
    assert trips.merge(part, whole, 0) == whole        # the end came late
    assert trips.merge(whole, part, 0) == whole        # read only in part
    assert trips.merge(whole, other, 0) == whole + other
    assert trips.merge(whole, [], 0) == whole          # an empty answer erases nothing
    assert trips.merge(whole, other, T0 + 3000) == other
    judged = [{**whole[0], "speeding": 1}]
    assert trips.merge(whole, judged, 0) == judged


def test_totals():
    found = trips.detect_trips(drive(T0, 600, 60) + drive(T0 + 5000, 600, 90), LIMIT)
    total = trips.totals(found)
    assert (total["trips"], total["duration_min"], total["top_speed"]) == (2, 20, 90)
    assert total["distance_km"] == pytest.approx(25, abs=0.2)
    assert trips.totals([])["distance_km"] == 0


def test_route_keeps_the_line_and_marks_the_speeding():
    points = drive(T0, 300, 90)
    fast = drive(T0 + 301, 60, 140, lat=points[-1]["lat"] + 0.0003)
    slow = drive(T0 + 362, 300, 90, lat=fast[-1]["lat"] + 0.0003)
    everything = points + fast + slow
    line = trips.route(everything, LIMIT)
    assert len(line) < 12  # a straight road needs few points
    assert line[0][:3] == [T0, 10.0, 20.0] and line[-1][0] == T0 + 662
    red = [row for row in line if row[4]]
    assert (red[0][0], red[-1][0]) == (T0 + 301, T0 + 361)
    (trip,) = trips.detect_trips(everything, LIMIT)
    assert trip["speeding"] == 1
    assert "end" not in trip["speeding_list"][0]


def test_route_keeps_corners_and_handles_little():
    north = drive(T0, 100, 60)
    east = [
        {"t": T0 + 101 + i, "lat": north[-1]["lat"], "lng": 20.0 + 0.00015 * (i + 1), "speed": 60}
        for i in range(100)
    ]
    line = trips.route(north + east, LIMIT)
    assert any(abs(row[0] - (T0 + 100)) <= 1 for row in line)
    assert trips.route([], LIMIT) == []
    assert len(trips.route(north[:1], LIMIT)) == 1
    # A few seconds over the limit are no stretch, so they are not marked either.
    blip = drive(T0, 60, 90) + drive(T0 + 61, 5, 140, lat=10.02) + drive(T0 + 67, 60, 90, lat=10.03)
    assert not any(row[4] for row in trips.route(blip, LIMIT))
