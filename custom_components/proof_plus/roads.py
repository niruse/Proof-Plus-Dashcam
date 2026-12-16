"""The speed limit of the road under each fix, from a local road file.

Pure Python with no Home Assistant imports, so it can be tested on its own. The
road file is made once from OpenStreetMap by ``tools/build_roads.py`` and read
here from disk: no position ever leaves the machine.

A fix alone does not say which of two close roads the car is on (a highway and
its service road, a bridge and the street below), so the whole trip is matched
at once: the roads chosen must lie near the fixes, run in the direction of
travel, and follow on from each other.
"""
from __future__ import annotations

import json
import math
import sqlite3
import zlib
from pathlib import Path
from typing import Any

# What the file must say it is.
FORMAT = "1"
# The file holds squares of this many degrees (about 200 m).
CELL = 0.002
# A road further away than this is not the one being driven.
MAX_METERS = 35
# The spread of a fix around the road's centre line.
SIGMA_METERS = 7
# Match a fix at most this often; limits do not change faster.
STEP_SECONDS = 2
# Below this the direction between fixes is noise.
MOVING_KMH = 10
# The price of going on to a road that touches the last one, and of jumping to
# one that does not.
COST_TURN = 1.5
COST_JUMP = 9.0
COST_LOST = 12.0

_LAT_M = 110_900.0


def cell(lat: float, lng: float) -> tuple[int, int]:
    """The square a position is in."""
    return math.floor(lat / CELL), math.floor(lng / CELL)


class RoadFile:
    """Reads the roads around a trip from the file.

    The database may only be used in the thread that opened it.
    """

    def __init__(self, path: str | Path) -> None:
        self._db = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
        try:
            info = dict(self._db.execute("SELECT key, value FROM info"))
            if info.get("format") != FORMAT:
                raise ValueError(f"road file format {info.get('format')!r}, not {FORMAT}")
        except Exception:
            self._db.close()
            raise
        self._cells: dict[tuple[int, int], list[tuple]] = {}
        self._roads: dict[int, dict[str, Any]] = {}

    def close(self) -> None:
        """Close the file."""
        self._db.close()

    def _segments(self, key: tuple[int, int]) -> list[tuple]:
        if key not in self._cells:
            row = self._db.execute(
                "SELECT data FROM cells WHERE y = ? AND x = ?", key
            ).fetchone()
            self._cells[key] = json.loads(zlib.decompress(row[0])) if row else []
        return self._cells[key]

    def road(self, road_id: int) -> dict[str, Any]:
        """A road: limit (km/h or None), name, and the nodes it shares with others."""
        if road_id not in self._roads:
            limit, name, nodes = self._db.execute(
                "SELECT speed, name, nodes FROM roads WHERE id = ?", (road_id,)
            ).fetchone()
            self._roads[road_id] = {
                "limit": limit,
                "name": name,
                "nodes": frozenset(json.loads(nodes)),
            }
        return self._roads[road_id]

    def near(self, lat: float, lng: float, heading: float | None) -> dict[int, float]:
        """The roads a fix may be on, with how badly each one fits."""
        lng_m = _LAT_M * math.cos(math.radians(lat))
        pad_y, pad_x = MAX_METERS / _LAT_M, MAX_METERS / lng_m
        keys = {cell(lat + dy, lng + dx) for dy in (-pad_y, pad_y) for dx in (-pad_x, pad_x)}
        best: dict[int, float] = {}
        for key in keys:
            for road_id, oneway, lat1, lng1, lat2, lng2 in self._segments(key):
                x1, y1 = (lng1 - lng) * lng_m, (lat1 - lat) * _LAT_M
                x2, y2 = (lng2 - lng) * lng_m, (lat2 - lat) * _LAT_M
                dx, dy = x2 - x1, y2 - y1
                length = dx * dx + dy * dy
                at = 0.0 if not length else max(0.0, min(1.0, -(x1 * dx + y1 * dy) / length))
                distance = math.hypot(x1 + at * dx, y1 + at * dy)
                if distance > MAX_METERS:
                    continue
                cost = (distance / SIGMA_METERS) ** 2 / 2
                if heading is not None and length:
                    off = abs((math.degrees(math.atan2(dx, dy)) - heading + 180) % 360 - 180)
                    if not oneway:
                        off = min(off, 180 - off)
                    cost += (min(off, 90) / 20) ** 2 / 2
                if cost < best.get(road_id, math.inf):
                    best[road_id] = cost
        return best


def _heading(a: dict[str, Any], b: dict[str, Any]) -> float | None:
    dy = (b["lat"] - a["lat"]) * _LAT_M
    dx = (b["lng"] - a["lng"]) * _LAT_M * math.cos(math.radians(a["lat"]))
    return math.degrees(math.atan2(dx, dy)) if math.hypot(dx, dy) >= 5 else None


def match(points: list[dict[str, Any]], roads: RoadFile) -> list[int | None]:
    """The road of every fix of one trip, or None where none fits."""
    picked: list[int] = []
    for index, point in enumerate(points):
        if not picked or point["t"] - points[picked[-1]]["t"] >= STEP_SECONDS:
            picked.append(index)

    # The cheapest way to each candidate road so far, and where it came from.
    costs: dict[int | None, float] = {None: 0.0}
    back: list[dict[int | None, int | None]] = []
    for n, index in enumerate(picked):
        point = points[index]
        heading = None
        if point["speed"] >= MOVING_KMH:
            before = points[picked[max(0, n - 1)]]
            after = points[picked[min(len(picked) - 1, n + 1)]]
            heading = _heading(before, after)
        here: dict[int | None, float] = {
            **roads.near(point["lat"], point["lng"], heading),
            None: COST_LOST,
        }
        floor = min(costs.values())
        new: dict[int | None, float] = {}
        origin: dict[int | None, int | None] = {}
        for road_id, fit in here.items():
            best, source = math.inf, None
            for previous, cost in costs.items():
                if previous == road_id:
                    step = 0.0
                elif cost - floor + COST_TURN >= best - floor:
                    continue
                elif previous is None or road_id is None:
                    step = COST_TURN
                elif roads.road(previous)["nodes"] & roads.road(road_id)["nodes"]:
                    step = COST_TURN
                else:
                    step = COST_JUMP
                if cost + step < best:
                    best, source = cost + step, previous
            new[road_id], origin[road_id] = best + fit, source
        costs = new
        back.append(origin)

    result: list[int | None] = [None] * len(points)
    if not picked:
        return result
    current = min(costs, key=lambda road_id: costs[road_id])
    chosen: list[int | None] = [None] * len(picked)
    for n in range(len(picked) - 1, -1, -1):
        chosen[n] = current
        current = back[n][current]
    n = 0
    for index in range(len(points)):
        if n + 1 < len(picked) and picked[n + 1] <= index:
            n += 1
        result[index] = chosen[n]
    return result


def road_limits(
    points: list[dict[str, Any]], roads: RoadFile
) -> list[tuple[int | None, str | None]]:
    """The limit, if the map has one, and the name of the road of every fix."""
    return [
        (None, None) if road_id is None
        else (roads.road(road_id)["limit"], roads.road(road_id)["name"])
        for road_id in match(points, roads)
    ]
