"""Matching a trip to the roads of a small made-up map (roads.py, pure Python)."""
from __future__ import annotations

import importlib.util
import json
import math
import sqlite3
import zlib
from collections import defaultdict
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "proof_plus" / "roads.py"
_SPEC = importlib.util.spec_from_file_location("proof_roads", _PATH)
roads = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(roads)

M = 1 / 110_900  # a metre in degrees, at the equator
HIGHWAY, SERVICE, CROSSING = 0, 1, 2


def build(path, fmt=roads.FORMAT):
    """A highway going north, a service road 20 m east of it, and a crossing."""
    ways = [
        (110, "1", [(1, 0.0, 0.0), (2, 0.01, 0.0), (3, 0.03, 0.0)]),
        (50, None, [(4, 0.0, 20 * M), (5, 0.03, 20 * M)]),
        (None, "Cross", [(6, 0.01, -0.01), (2, 0.01, 0.0), (7, 0.01, 0.01)]),
    ]
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE info (key TEXT, value TEXT)")
    db.execute("CREATE TABLE roads (id INTEGER, speed INTEGER, name TEXT, nodes TEXT)")
    db.execute("CREATE TABLE cells (y INTEGER, x INTEGER, data BLOB)")
    db.execute("INSERT INTO info VALUES ('format', ?)", (fmt,))
    cells = defaultdict(list)
    for index, (speed, name, nodes) in enumerate(ways):
        shared = [n[0] for n in nodes if n[0] == 2]
        db.execute("INSERT INTO roads VALUES (?,?,?,?)", (index, speed, name, json.dumps(shared)))
        for (_, lat1, lng1), (_, lat2, lng2) in zip(nodes, nodes[1:]):
            ys = sorted(math.floor(v / roads.CELL) for v in (lat1, lat2))
            xs = sorted(math.floor(v / roads.CELL) for v in (lng1, lng2))
            for y in range(ys[0], ys[1] + 1):
                for x in range(xs[0], xs[1] + 1):
                    cells[y, x].append([index, 0, lat1, lng1, lat2, lng2])
    for (y, x), segments in cells.items():
        data = zlib.compress(json.dumps(segments).encode())
        db.execute("INSERT INTO cells VALUES (?,?,?)", (y, x, data))
    db.commit()
    db.close()
    return path


@pytest.fixture
def small_map(tmp_path):
    road_file = roads.RoadFile(build(tmp_path / "roads.db"))
    yield road_file
    road_file.close()


def north(lng, seconds=100, start=0.0):
    return [{"t": i, "lat": start + i * 25 * M, "lng": lng, "speed": 90} for i in range(seconds)]


def test_stays_on_the_highway(small_map):
    points = north(3 * M)
    for i in (40, 41, 42):  # a few fixes drift towards the service road
        points[i]["lng"] = 14 * M
    assert set(roads.match(points, small_map)) == {HIGHWAY}
    assert roads.road_limits(points, small_map)[50] == (110, "1")


def test_service_road(small_map):
    assert set(roads.match(north(19 * M), small_map)) == {SERVICE}


def test_turning_into_the_crossing(small_map):
    points = north(0.0, 45)
    corner = points[-1]
    points += [
        {"t": 44 + i, "lat": 0.01, "lng": i * 14 * M, "speed": 50} for i in range(1, 60)
    ]
    found = roads.match(points, small_map)
    assert (found[0], found[-1]) == (HIGHWAY, CROSSING)
    assert roads.road_limits(points, small_map)[-1] == (None, "Cross")
    assert corner["t"] == 44


def test_off_the_map(small_map):
    assert roads.road_limits(north(1.0, 10), small_map) == [(None, None)] * 10
    assert roads.match([], small_map) == []


def test_a_bad_file_says_so(tmp_path):
    with pytest.raises(ValueError):
        roads.RoadFile(build(tmp_path / "old.db", "0"))
    (tmp_path / "bad.db").write_bytes(b"not a database, long enough to look at" * 9)
    with pytest.raises(sqlite3.DatabaseError):
        roads.RoadFile(tmp_path / "bad.db")
    with pytest.raises(sqlite3.Error):
        roads.RoadFile(tmp_path / "missing.db")
