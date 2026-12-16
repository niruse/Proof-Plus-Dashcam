"""Keeps the trips of every dashcam, read from the Proof cloud.

Reading the track is a request to the cloud, not to the dashcam: it neither
wakes the dashcam nor uses its mobile data.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import ProofError
from .const import (
    CONF_TRIP_SPEED_LIMIT,
    DEFAULT_TRIP_SPEED_LIMIT,
    DOMAIN,
    EVENT_TRIP,
    ROADS_FILE,
)
from .roads import RoadFile, road_limits
from .trips import (
    SPEEDING_MARGIN_KMH,
    detect_trips,
    finished,
    merge,
    points_from_track,
    route,
    totals,
)

if TYPE_CHECKING:
    from .coordinator import ProofCoordinator

_LOGGER = logging.getLogger(__name__)

DAY = 86400
KEEP_DAYS = 35
# How far back to look the first time, and how much to ask for at once (a week
# of daily driving is some 26,000 fixes and takes the cloud about 3 seconds).
BACKFILL_DAYS = 28
CHUNK_DAYS = 7
# When to read after the ignition goes off: once the trip counts as ended, and
# again for fixes that were uploaded late.
AFTER_IGNITION_OFF = (180, 900)
# Catches what the ignition missed, for example while the dashcam was offline.
REFRESH_INTERVAL = timedelta(minutes=30)
# A trip found later than this is history, not news.
EVENT_MAX_AGE = 6 * 3600
# How many routes stay in memory after somebody looked at them.
ROUTES_KEPT = 20


class TripLog:
    """Reads, stores and sums up the trips."""

    def __init__(self, hass: HomeAssistant, coordinator: ProofCoordinator) -> None:
        self._hass = hass
        self._coordinator = coordinator
        entry = coordinator.config_entry
        self.limit: int = entry.options.get(
            CONF_TRIP_SPEED_LIMIT, DEFAULT_TRIP_SPEED_LIMIT
        )
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.trips")
        self._roads = Path(hass.config.path(ROADS_FILE))
        # What the stored trips were judged by: the limits and the road file.
        self._rules: list[Any] = []
        self._trips: dict[str, list[dict[str, Any]]] = {}
        # Per dashcam, the end of the newest trip an event was fired for.
        self._announced: dict[str, float] = {}
        self._ignition: dict[str, bool] = {}
        self._routes: dict[tuple, list[list[Any]]] = {}
        self._timers: dict[tuple[str, int], Callable[[], None]] = {}
        self._unsubs: list[Callable[[], None]] = []
        self._lock = asyncio.Lock()

    async def async_start(self) -> None:
        """Restore the stored trips and start reading."""
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            self._announced = stored.get("announced") or {}
            self._rules = stored.get("rules") or []
            self._trips = stored.get("trips") or {}
        await self._async_check_rules()
        self._watch_ignition()
        self._unsubs = [
            self._coordinator.async_add_listener(self._watch_ignition),
            async_track_time_interval(
                self._hass, self._async_interval, REFRESH_INTERVAL
            ),
        ]
        # In the background: the first read covers weeks.
        self._coordinator.config_entry.async_create_background_task(
            self._hass, self.async_refresh(), f"{DOMAIN}_trips"
        )

    @callback
    def stop(self) -> None:
        """Stop reading."""
        for unsub in [*self._unsubs, *self._timers.values()]:
            unsub()
        self._unsubs = []
        self._timers = {}

    @callback
    def _watch_ignition(self) -> None:
        for device_id, dev in (self._coordinator.data or {}).items():
            on = bool((dev.get("stats") or {}).get("acc"))
            if self._ignition.get(device_id) and not on:
                self._schedule(device_id)
            self._ignition[device_id] = on

    @callback
    def _schedule(self, device_id: str) -> None:
        for delay in AFTER_IGNITION_OFF:
            if cancel := self._timers.pop((device_id, delay), None):
                cancel()

            async def _read(_now: datetime, key: tuple[str, int] = (device_id, delay)) -> None:
                self._timers.pop(key, None)
                await self.async_refresh()

            self._timers[(device_id, delay)] = async_call_later(self._hass, delay, _read)

    async def _async_interval(self, _now: datetime) -> None:
        await self.async_refresh()

    async def _async_check_rules(self) -> None:
        """Forget the trips when the limits or the road file changed.

        They are read and judged again; the cloud keeps the tracks.
        """

        def _road_file() -> list[int] | None:
            try:
                stat = self._roads.stat()
            except OSError:
                return None
            return [stat.st_size, int(stat.st_mtime)]

        rules = [
            self.limit,
            SPEEDING_MARGIN_KMH,
            await self._hass.async_add_executor_job(_road_file),
        ]
        if rules != self._rules:
            self._rules = rules
            self._trips = {}

    def _judge(
        self, work: Callable[..., list[Any]], points: list[dict[str, Any]]
    ) -> list[Any]:
        """Run ``work`` with the road file; in an executor, the file stays in its thread."""
        if self._rules[2] is not None:
            try:
                roads = RoadFile(self._roads)
                try:
                    return work(
                        points, self.limit, lambda trip: road_limits(trip, roads)
                    )
                finally:
                    roads.close()
            except Exception as err:  # noqa: BLE001 - the trips matter more
                _LOGGER.warning(
                    "The road file %s cannot be used (%s: %s); trips are judged by %s km/h",
                    self._roads, type(err).__name__, err, self.limit,
                )
        return work(points, self.limit)

    def _detect(self, track: list[Any]) -> list[dict[str, Any]]:
        """Work out the trips of a track."""
        return self._judge(detect_trips, points_from_track(track))

    async def async_route(self, device_id: str, start: float) -> list[list[Any]] | None:
        """The line of the trip that began at ``start``, or None if there is no such trip.

        Read from the cloud when somebody looks; the last few are remembered.
        """
        trip = next(
            (t for t in self.trips(device_id) if abs(t["start"] - start) < 1), None
        )
        if trip is None:
            return None
        key = (device_id, trip["start"], trip["end"], str(self._rules))
        if key not in self._routes:
            track = await self._coordinator.client.async_get_track(
                device_id, (trip["start"] - 1) * 1000, (trip["end"] + 1) * 1000
            )
            self._routes[key] = await self._hass.async_add_executor_job(
                self._judge, route, points_from_track(track or [])
            )
            while len(self._routes) > ROUTES_KEPT:
                self._routes.pop(next(iter(self._routes)))
        return self._routes[key]

    async def async_refresh(self) -> None:
        """Read what is new for every dashcam."""
        async with self._lock:
            await self._async_check_rules()
            for device_id in list(self._coordinator.data or {}):
                try:
                    await self._async_refresh_device(device_id)
                except ProofError as err:
                    _LOGGER.debug("Trips of %s could not be read: %s", device_id, err)
                except Exception:  # noqa: BLE001 - try again on the next round
                    _LOGGER.exception("Trips of %s could not be worked out", device_id)

    async def _async_refresh_device(self, device_id: str) -> None:
        now = time.time()
        stored = self._trips.get(device_id)
        since = now - BACKFILL_DAYS * DAY
        if stored:
            # From the last trip's start, so an end that came late is added.
            since = max(since, stored[-1]["start"] - 60)
        elif stored is not None:
            since = now - DAY  # looked before and there was nothing
        track: list[Any] = []
        while since < now:
            until = min(since + CHUNK_DAYS * DAY, now)
            track += (
                await self._coordinator.client.async_get_track(
                    device_id, int(since * 1000), int(until * 1000)
                )
                or []
            )
            since = until
        fresh = await self._hass.async_add_executor_job(self._detect, track)
        fresh = finished(fresh, now, self._ignition.get(device_id, False))
        trips = merge(stored or [], fresh, now - KEEP_DAYS * DAY)
        if stored is not None and trips == stored:
            return
        self._trips[device_id] = trips
        self._announce(device_id, trips, now)
        self._store.async_delay_save(
            lambda: {
                "rules": self._rules,
                "trips": self._trips,
                "announced": self._announced,
            },
            2,
        )
        self._coordinator.async_update_listeners()

    @callback
    def _announce(self, device_id: str, trips: list[dict[str, Any]], now: float) -> None:
        """Fire an event for each trip that just ended."""
        if not trips:
            return
        since = self._announced.get(device_id)
        self._announced[device_id] = max(since or 0, trips[-1]["end"])
        if since is None:
            return  # the first read is all history
        for trip in trips:
            if trip["start"] > since and now - trip["end"] < EVENT_MAX_AGE:
                self._hass.bus.async_fire(
                    EVENT_TRIP, {"device_id": device_id, **readable(trip)}
                )

    def trips(self, device_id: str) -> list[dict[str, Any]]:
        """The known trips, oldest first."""
        return self._trips.get(device_id) or []

    def known(self, device_id: str) -> bool:
        """Whether the trips were read at least once."""
        return device_id in self._trips

    def since(self, device_id: str, start: datetime) -> list[dict[str, Any]]:
        """The trips that began at or after ``start``."""
        stamp = start.timestamp()
        return [trip for trip in self.trips(device_id) if trip["start"] >= stamp]

    def today(self, device_id: str) -> list[dict[str, Any]]:
        """Today's trips."""
        return self.since(device_id, dt_util.start_of_local_day())

    def week(self, device_id: str) -> list[dict[str, Any]]:
        """This week's trips; the week starts on Sunday."""
        today = dt_util.now().date()
        sunday = today - timedelta(days=(today.weekday() + 1) % 7)
        return self.since(device_id, dt_util.start_of_local_day(sunday))


def readable(trip: dict[str, Any]) -> dict[str, Any]:
    """A trip with its times as local ISO strings."""

    def _local(stamp: float) -> str:
        return dt_util.as_local(dt_util.utc_from_timestamp(stamp)).isoformat()

    return {
        **trip,
        "start": _local(trip["start"]),
        "end": _local(trip["end"]),
        "speeding_list": [
            {**stretch, "start": _local(stretch["start"])}
            for stretch in trip["speeding_list"]
        ],
    }


__all__ = ["TripLog", "readable", "totals"]
