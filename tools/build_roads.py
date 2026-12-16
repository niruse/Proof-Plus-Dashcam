"""Make the road file the trips use to know each road's speed limit.

    pip install osmium
    python tools/build_roads.py israel-and-palestine-latest.osm.pbf proof_plus_roads.db

The map comes from https://download.geofabrik.de (OpenStreetMap, ODbL). Copy the
result to the Home Assistant config folder as ``proof_plus_roads.db``.

A road without a limit in the map gets the one of the same road (number, name
and kind) next to it. Otherwise it stays without: the legal default for its
kind is a guess that is often wrong, and would report speeding that was none.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import sys
import zlib
from collections import Counter, defaultdict
from pathlib import Path

import osmium

CELL = 0.002  # as in roads.py
KINDS = {
    kind + link
    for kind in ("motorway", "trunk", "primary", "secondary", "tertiary")
    for link in ("", "_link")
} | {"unclassified", "residential", "living_street", "service", "road"}
NAMED = {"IL:urban": 50, "IL:rural": 80, "IL:trunk": 90, "IL:motorway": 110, "IL:zone30": 30}


def limit_of(text: str | None) -> int | None:
    """A maxspeed tag in km/h; the higher one when it names several."""
    if not text:
        return None
    if text in NAMED:
        return NAMED[text]
    if "mph" in text:
        return None
    values = [int(v) for v in re.findall(r"\d+", text) if 10 <= int(v) <= 130]
    return max(values, default=None)


def main(source: str, target: str) -> None:
    ways = []
    for way in osmium.FileProcessor(source).with_locations():
        if not way.is_way() or way.tags.get("highway") not in KINDS:
            continue
        tags = way.tags
        nodes = [(n.ref, round(n.lat, 6), round(n.lon, 6)) for n in way.nodes if n.location.valid()]
        if len(nodes) < 2:
            continue
        oneway = tags.get("oneway")
        kind = tags["highway"]
        single = oneway in ("yes", "1", "true", "-1") or tags.get("junction") == "roundabout" or (
            kind.startswith("motorway") and oneway != "no"
        )
        if oneway == "-1":
            nodes.reverse()
        speeds = [limit_of(tags.get(k)) for k in ("maxspeed", "maxspeed:forward", "maxspeed:backward")]
        ways.append(
            {
                "kind": kind, "oneway": single, "name": tags.get("name"), "ref": tags.get("ref"),
                "limit": max((s for s in speeds if s), default=None), "nodes": nodes,
            }
        )

    # A road keeps its limit across an untagged piece: look at the pieces of
    # the same road (number or name, and kind) that touch it, a few steps out.
    at_node = defaultdict(list)
    for index, way in enumerate(ways):
        for node in (way["nodes"][0][0], way["nodes"][-1][0]):
            at_node[node].append(index)
    for way in ways:
        way["source"] = "map" if way["limit"] else None
    for _ in range(6):
        found = {}
        for index, way in enumerate(ways):
            if way["limit"] or way["kind"].endswith("_link") or not (way["ref"] or way["name"]):
                continue
            seen = Counter(
                ways[other]["limit"]
                for node in (way["nodes"][0][0], way["nodes"][-1][0])
                for other in at_node[node]
                if ways[other]["limit"] and ways[other]["kind"] == way["kind"]
                and (ways[other]["ref"], ways[other]["name"]) == (way["ref"], way["name"])
            )
            if seen:
                found[index] = max(seen)
        if not found:
            break
        for index, limit in found.items():
            ways[index]["limit"], ways[index]["source"] = limit, "same road"

    shared = Counter(node for way in ways for node in {n[0] for n in way["nodes"]})
    Path(target).unlink(missing_ok=True)
    db = sqlite3.connect(target)
    db.executescript(
        """
        CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE roads (id INTEGER PRIMARY KEY, speed INTEGER,
                            name TEXT, kind TEXT, source TEXT, nodes TEXT);
        CREATE TABLE cells (y INTEGER, x INTEGER, data BLOB, PRIMARY KEY (y, x)) WITHOUT ROWID;
        """
    )
    cells = defaultdict(list)
    for index, way in enumerate(ways):
        label = " / ".join(x for x in (way["ref"], way["name"]) if x) or None
        db.execute(
            "INSERT INTO roads VALUES (?,?,?,?,?,?)",
            (index, way["limit"], label, way["kind"], way["source"],
             json.dumps([n[0] for n in way["nodes"] if shared[n[0]] > 1])),
        )
        for (_, lat1, lng1), (_, lat2, lng2) in zip(way["nodes"], way["nodes"][1:]):
            segment = [index, int(way["oneway"]), lat1, lng1, lat2, lng2]
            ys = sorted(math.floor(lat / CELL) for lat in (lat1, lat2))
            xs = sorted(math.floor(lng / CELL) for lng in (lng1, lng2))
            for y in range(ys[0], ys[1] + 1):
                for x in range(xs[0], xs[1] + 1):
                    cells[y, x].append(segment)
    for (y, x), segments in cells.items():
        data = zlib.compress(json.dumps(segments, separators=(",", ":")).encode(), 9)
        db.execute("INSERT INTO cells VALUES (?,?,?)", (y, x, data))
    db.executemany(
        "INSERT INTO info VALUES (?,?)",
        [("source", Path(source).name), ("format", "1"),
         ("attribution", "© OpenStreetMap contributors (ODbL)")],
    )
    db.commit()
    db.execute("VACUUM")
    db.close()
    print(len(ways), "roads", Counter(way["source"] for way in ways))


if __name__ == "__main__":
    main(*sys.argv[1:3])
