"""Trips worked out from the dashcam's track in the Proof cloud.

Pure Python with no Home Assistant imports, so it can be tested on its own.

The positions Home Assistant polls are too few for this: the status the cloud
hands out can freeze for a whole drive. The track behind the app's route screen
keeps every fix, about one a second with the GPS speed (km/h), and only while
the ignition is on. So a pause in the track is the ignition being off, and that
is what separates two trips.

The speeding rule (a minimum time over the limit, short dips joined) follows
hurrell87/family-locator (MIT).
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from typing import Any

# No fix for this long ends a trip...
TRIP_GAP_SECONDS = 150
# ...unless the car came back somewhere else: then it drove on without GPS or
# mobile data, and the trip goes on.
GAP_JUMP_METERS = 400
GAP_MAX_SECONDS = 1800
# Shorter than this is moving the car in its parking place, not a trip.
MIN_TRIP_METERS = 500

# A road's own limit (km/h), if known, and its name, if it has one.
RoadLimit = tuple[int | None, str | None]

# Over a road's own limit by more than this is speeding.
SPEEDING_MARGIN_KMH = 10
SPEEDING_MIN_SECONDS = 10
SPEEDING_JOIN_SECONDS = 30
# Two fixes further apart than this say nothing about the time between them.
SPEEDING_MAX_STEP_SECONDS = 10
# A fix no car could have reached is a GPS error.
MAX_SPEED_KMH = 250


def meters(a: dict[str, Any], b: dict[str, Any]) -> float:
    """Distance between two points."""
    lat1, lng1, lat2, lng2 = map(math.radians, (a["lat"], a["lng"], b["lat"], b["lng"]))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lng2 - lng1) / 2) ** 2
    )
    return 2 * 6371000 * math.asin(math.sqrt(min(1.0, h)))


def points_from_track(track: Iterable[Any]) -> list[dict[str, Any]]:
    """The usable fixes of a track, oldest first: t (epoch s), lat, lng, speed."""
    found: dict[float, dict[str, Any]] = {}
    for row in track:
        gps = row.get("gps") if isinstance(row, dict) else None
        if not isinstance(gps, dict) or not gps.get("valid"):
            continue
        try:
            stamp = float(gps["time"])
            lat, lng = float(gps["lat"]), float(gps["lng"])
            speed = float(gps.get("speed") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if not stamp or not (lat or lng):
            continue
        # The track counts in milliseconds, the device status in seconds.
        if stamp > 1e11:
            stamp /= 1000
        found[stamp] = {"t": stamp, "lat": lat, "lng": lng, "speed": speed}

    points: list[dict[str, Any]] = []
    for stamp in sorted(found):
        point = found[stamp]
        if not 0 <= point["speed"] <= MAX_SPEED_KMH:
            continue
        points.append(point)
    return points


def _same_trip(a: dict[str, Any], b: dict[str, Any]) -> bool:
    gap = b["t"] - a["t"]
    if gap <= TRIP_GAP_SECONDS:
        return True
    return gap <= GAP_MAX_SECONDS and meters(a, b) > GAP_JUMP_METERS


def _speeding(
    points: list[dict[str, Any]], limit: float, roads: list[RoadLimit]
) -> list[dict[str, Any]]:
    """The stretches over the limit, each on roads of one limit, with its top speed."""
    stretches: list[dict[str, Any]] = []
    last: dict[str, Any] | None = None  # the last point over the limit
    previous: dict[str, Any] | None = None
    for point, (road_limit, road) in zip(points, roads):
        if point["speed"] > (
            limit if road_limit is None else road_limit + SPEEDING_MARGIN_KMH
        ):
            if (
                last is None
                or point["t"] - last["t"] > SPEEDING_JOIN_SECONDS
                or road_limit != stretches[-1]["limit"]
            ):
                stretches.append(
                    {
                        "start": round(point["t"]),
                        "seconds": 0.0,
                        "speed": 0,
                        "limit": road_limit,
                        "road": road,
                        "end": point["t"],
                    }
                )
            elif last is previous:
                step = point["t"] - last["t"]
                if step <= SPEEDING_MAX_STEP_SECONDS:
                    stretches[-1]["seconds"] += step
            if round(point["speed"]) > stretches[-1]["speed"]:
                stretches[-1] |= {"speed": round(point["speed"]), "road": road}
            stretches[-1]["end"] = point["t"]
            last = point
        previous = point
    return [
        {**stretch, "seconds": round(stretch["seconds"])}
        for stretch in stretches
        if stretch["seconds"] >= SPEEDING_MIN_SECONDS
    ]


def detect_trips(
    points: list[dict[str, Any]],
    limit: float,
    road_limits: Callable[[list[dict[str, Any]]], list[RoadLimit]] | None = None,
) -> list[dict[str, Any]]:
    """Split sorted points into trips.

    ``road_limits`` gives the road under each point of one trip. ``limit`` is
    what counts as speeding wherever the road's own limit is not known.
    """
    groups: list[list[dict[str, Any]]] = []
    for point in points:
        if groups and _same_trip(groups[-1][-1], point):
            groups[-1].append(point)
        else:
            groups.append([point])

    trips = []
    for group in groups:
        steps = [0.0]
        for a, b in zip(group, group[1:]):
            step = meters(a, b)
            possible = max(b["t"] - a["t"], 1) * MAX_SPEED_KMH / 3.6
            steps.append(step if step <= possible else 0.0)
        distance = sum(steps)
        if distance < MIN_TRIP_METERS:
            continue
        roads = road_limits(group) if road_limits else [(None, None)] * len(group)
        known = sum(step for step, road in zip(steps, roads) if road[0] is not None)
        first, last = group[0], group[-1]
        seconds = last["t"] - first["t"]
        stretches = [
            {key: value for key, value in stretch.items() if key != "end"}
            for stretch in _speeding(group, limit, roads)
        ]
        trips.append(
            {
                "start": round(first["t"]),
                "end": round(last["t"]),
                "distance_km": round(distance / 1000, 1),
                "duration_min": round(seconds / 60),
                "top_speed": round(max(p["speed"] for p in group)),
                "average_speed": round(distance / seconds * 3.6) if seconds else 0,
                "speeding": len(stretches),
                "speeding_seconds": sum(s["seconds"] for s in stretches),
                "speeding_list": stretches,
                # How much of the trip was on roads whose own limit is known.
                "known_limit_km": round(known / 1000, 1),
                "start_lat": first["lat"],
                "start_lng": first["lng"],
                "end_lat": last["lat"],
                "end_lng": last["lng"],
            }
        )
    return trips


def _thin(points: list[dict[str, Any]], tolerance: float) -> list[int]:
    """The fixes that keep the line within ``tolerance`` metres (Douglas-Peucker)."""
    lng_m = 111_195 * math.cos(math.radians(points[0]["lat"]))
    flat = [(p["lng"] * lng_m, p["lat"] * 111_195) for p in points]
    keep = {0, len(points) - 1}
    todo = [(0, len(points) - 1)]
    while todo:
        first, last = todo.pop()
        (x1, y1), (x2, y2) = flat[first], flat[last]
        dx, dy = x2 - x1, y2 - y1
        length = dx * dx + dy * dy
        worst, at = tolerance, None
        for index in range(first + 1, last):
            x, y = flat[index][0] - x1, flat[index][1] - y1
            along = max(0.0, min(1.0, (x * dx + y * dy) / length)) if length else 0.0
            off = math.hypot(x - along * dx, y - along * dy)
            if off > worst:
                worst, at = off, index
        if at is not None:
            keep.add(at)
            todo += [(first, at), (at, last)]
    return sorted(keep)


def route(
    points: list[dict[str, Any]],
    limit: float,
    road_limits: Callable[[list[dict[str, Any]]], list[RoadLimit]] | None = None,
    tolerance: float = 8,
) -> list[list[Any]]:
    """The line of one trip for a map: rows of t, lat, lng, speed and speeding.

    Speeding is true inside the same stretches ``detect_trips`` counts; their
    first and last fix are always in the line.
    """
    if not points:
        return []
    roads = road_limits(points) if road_limits else [(None, None)] * len(points)
    stretches = _speeding(points, limit, roads)
    over = [
        any(s["start"] <= round(p["t"]) and p["t"] <= s["end"] for s in stretches)
        for p in points
    ]
    edges = [i for i in range(1, len(points)) if over[i] != over[i - 1]]
    keep = {*_thin(points, tolerance), *edges, *(i - 1 for i in edges)}
    return [
        [
            round(points[i]["t"]),
            round(points[i]["lat"], 6),
            round(points[i]["lng"], 6),
            round(points[i]["speed"]),
            over[i],
        ]
        for i in sorted(keep)
    ]


def finished(trips: list[dict[str, Any]], now: float, ignition: bool) -> list[dict[str, Any]]:
    """Leave out a last trip that may still be going on."""
    if not trips:
        return []
    quiet = now - trips[-1]["end"]
    # With the ignition on, a quiet track may be a tunnel or no reception.
    if quiet > (GAP_MAX_SECONDS if ignition else TRIP_GAP_SECONDS):
        return trips
    return trips[:-1]


def merge(
    stored: list[dict[str, Any]], fresh: list[dict[str, Any]], keep_after: float
) -> list[dict[str, Any]]:
    """Put newly read trips among the stored ones, oldest first.

    The same trip read twice overlaps itself; the longer reading is the more
    complete one (the first can miss an end that was uploaded late, or a start
    before the hours that were asked for). A stored trip the cloud no longer
    shows stays.
    """
    result: list[dict[str, Any]] = []
    # On equal length the fresh one comes first, so a new speed limit counts.
    for trip in sorted([*fresh, *stored], key=lambda t: t["start"] - t["end"]):
        if trip["end"] >= keep_after and not any(
            t["start"] <= trip["end"] and trip["start"] <= t["end"] for t in result
        ):
            result.append(trip)
    return sorted(result, key=lambda trip: trip["start"])


def totals(trips: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Sum trips up."""
    trips = list(trips)
    return {
        "trips": len(trips),
        "distance_km": round(sum(t["distance_km"] for t in trips), 1),
        "duration_min": sum(t["duration_min"] for t in trips),
        "top_speed": max((t["top_speed"] for t in trips), default=0),
        "speeding": sum(t["speeding"] for t in trips),
        "speeding_seconds": sum(t["speeding_seconds"] for t in trips),
        "known_limit_km": round(sum(t["known_limit_km"] for t in trips), 1),
    }
