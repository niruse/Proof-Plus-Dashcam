"""Sensors for Proof dashcams."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    DEGREE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfInformation,
    UnitOfLength,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import ProofCoordinator, gps_fix_fresh, last_report
from .entity import ProofEntity
from .odometer import steady
from .triplog import TripLog, readable, totals


def _gps(dev: dict[str, Any]) -> dict[str, Any]:
    return (dev.get("status") or {}).get("gps") or {}


def _gps_now(dev: dict[str, Any], key: str, parked: Any = None) -> Any:
    """A GPS value, only while it comes from a current fix.

    A dashcam that has lost GPS keeps resending its last fix with speed 0,
    which reads as "standing still" while the car drives. While the ignition
    is off a stale fix is expected (parked), so ``parked`` is returned then.
    """
    if gps_fix_fresh(dev) is not False:
        return _gps(dev).get(key)
    ignition = (dev.get("stats") or {}).get("acc")
    if ignition is not None and not ignition:
        return _gps(dev).get(key) if parked is None else parked
    return None


def _status_stats(dev: dict[str, Any]) -> dict[str, Any]:
    return (dev.get("status") or {}).get("stats") or {}


def _last_seen(dev: dict[str, Any]) -> datetime | None:
    reported = last_report(dev)
    return dt_util.utc_from_timestamp(reported) if reported else None


def _gps_fix_time(dev: dict[str, Any]) -> datetime | None:
    fix = _gps(dev).get("time")
    return dt_util.utc_from_timestamp(fix) if fix else None


def _total_distance(dev: dict[str, Any]) -> float | None:
    dis = (dev.get("stats") or {}).get("curDis")
    return round(dis / 1000, 1) if isinstance(dis, (int, float)) else None


@dataclass(frozen=True, kw_only=True)
class ProofSensorDescription(SensorEntityDescription):
    """Sensor description with a value extractor."""

    value_fn: Callable[[dict[str, Any]], Any]


SENSORS: tuple[ProofSensorDescription, ...] = (
    ProofSensorDescription(
        key="speed",
        translation_key="speed",
        device_class=SensorDeviceClass.SPEED,
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda dev: _gps_now(dev, "speed", parked=0.0),
    ),
    ProofSensorDescription(
        key="altitude",
        translation_key="altitude",
        native_unit_of_measurement=UnitOfLength.METERS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:altimeter",
        value_fn=lambda dev: _gps_now(dev, "alt"),
    ),
    ProofSensorDescription(
        key="heading",
        translation_key="heading",
        native_unit_of_measurement=DEGREE,
        icon="mdi:compass",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda dev: _gps_now(dev, "heading"),
    ),
    ProofSensorDescription(
        key="temperature",
        translation_key="temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda dev: _status_stats(dev).get("temp"),
    ),
    ProofSensorDescription(
        key="signal_strength",
        translation_key="signal_strength",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda dev: _status_stats(dev).get("sig"),
    ),
    ProofSensorDescription(
        key="total_distance",
        translation_key="total_distance",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:map-marker-distance",
        value_fn=_total_distance,
    ),
    ProofSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_last_seen,
    ),
    ProofSensorDescription(
        key="gps_fix_time",
        translation_key="gps_fix_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:crosshairs-question",
        value_fn=_gps_fix_time,
    ),
    ProofSensorDescription(
        key="free_memory",
        translation_key="free_memory",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.KILOBYTES,
        suggested_unit_of_measurement=UnitOfInformation.MEGABYTES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:memory",
        value_fn=lambda dev: _status_stats(dev).get("mem"),
    ),
    ProofSensorDescription(
        key="sim",
        translation_key="sim",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:sim",
        value_fn=lambda dev: (dev.get("stats") or {}).get("iccid"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up sensors for every device on the account."""
    coordinator: ProofCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SensorEntity] = [
        (ProofOdometerSensor if description.key == "total_distance" else ProofSensor)(
            coordinator, device_id, description
        )
        for device_id in coordinator.data
        for description in SENSORS
    ]
    for device_id in coordinator.data:
        entities.append(ProofSelfCheckSensor(coordinator, device_id))
        entities.append(ProofMessageSensor(coordinator, device_id))
        entities.append(ProofSelfCheckRunSensor(coordinator, device_id))
        entities.append(ProofSessionSensor(coordinator, device_id))
        entities.append(ProofLastTripSensor(coordinator, device_id))
        entities.append(ProofLastTripTopSpeedSensor(coordinator, device_id))
        entities.append(ProofDrivenSensor(coordinator, device_id, "distance_today"))
        entities.append(ProofDrivenSensor(coordinator, device_id, "distance_week"))
        for key, store, field in (
            ("sd_card_free", "external_sd", "free"),
            ("sd_card_total", "external_sd", "total"),
            ("internal_free", "internal_sd", "free"),
        ):
            entities.append(
                ProofStorageSensor(coordinator, device_id, key, store, field)
            )
    async_add_entities(entities)


class ProofSelfCheckSensor(ProofEntity, SensorEntity):
    """The outcome of the last self-check."""

    _attr_translation_key = "self_check"
    _attr_icon = "mdi:clipboard-check"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["ok", "problem", "unknown"]

    def __init__(self, coordinator: ProofCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"{device_id}_self_check"

    @property
    def _result(self) -> dict[str, Any]:
        return self.coordinator.self_check.get(self._device_id) or {}

    @property
    def native_value(self) -> str | None:
        """Return ok, problem, or unknown if it has never run."""
        result = self._result
        if not result:
            return None
        return "problem" if result.get("problems") else "ok"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose each checked item, like the app's self-check screen."""
        result = self._result
        if not result:
            return {}
        return {
            **result.get("items", {}),
            "gsm_quality": result.get("gsm_quality"),
            "gsm_signal_dbm": result.get("gsm_signal_dbm"),
            "problems": result.get("problems", []),
        }


class ProofMessageSensor(ProofEntity, SensorEntity):
    """The latest alert the cloud pushed, with the recent ones attached."""

    _attr_translation_key = "last_message"
    _attr_icon = "mdi:message-alert"

    def __init__(self, coordinator: ProofCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"{device_id}_last_message"

    @property
    def _messages(self) -> list[dict[str, Any]]:
        return self.coordinator.messages.get(self._device_id) or []

    @property
    def native_value(self) -> str | None:
        """Return the newest alert's headline."""
        if not self._messages:
            return None
        newest = self._messages[0]
        return (newest.get("topic") or newest.get("text") or "")[:255] or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the newest alert's detail and a short history."""
        listener = self.coordinator.message_listener
        attrs: dict[str, Any] = {
            # Alerts only arrive while this is true; useful for spotting a
            # dropped connection when no message has come in for a while.
            "listening": bool(listener and listener.connected),
        }
        if listener is not None:
            # Diagnostics: `replies` proves the server is answering us, so a
            # quiet feed can be told apart from a socket that is not really
            # attached to the account.
            attrs["connected_since"] = listener.connected_since
            attrs["frames_received"] = listener.frames
            attrs["replies_received"] = listener.replies
            attrs["alerts_received"] = listener.alerts
            attrs["last_frame"] = listener.last_frame
            attrs["session_id"] = listener.session_id
        if not self._messages:
            return attrs
        newest = self._messages[0]
        attrs.update(
            {
                "text": newest.get("text"),
                "type": newest.get("type"),
                "time": newest.get("time"),
                "latitude": newest.get("latitude"),
                "longitude": newest.get("longitude"),
                "messages": self._messages[:20],
            }
        )
        return attrs


class ProofStorageSensor(ProofEntity, SensorEntity):
    """A capacity figure the dashcam reports, in megabytes."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.MEGABYTES
    _attr_suggested_unit_of_measurement = UnitOfInformation.GIGABYTES
    _attr_icon = "mdi:sd"

    def __init__(
        self,
        coordinator: ProofCoordinator,
        device_id: str,
        key: str,
        store: str,
        field: str,
    ) -> None:
        super().__init__(coordinator, device_id)
        self._attr_translation_key = key
        self._attr_unique_id = f"{device_id}_{key}"
        self._store = store
        self._field = field

    @property
    def native_value(self) -> float | None:
        """Return the capacity, once the storage has been read."""
        storage = self.coordinator.storage.get(self._device_id) or {}
        return (storage.get(self._store) or {}).get(self._field)


class ProofSelfCheckRunSensor(ProofEntity, SensorEntity):
    """When the self-check last ran."""

    _attr_translation_key = "self_check_run"
    _attr_icon = "mdi:clock-check"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: ProofCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"{device_id}_self_check_run"

    @property
    def native_value(self) -> datetime | None:
        """Return the time of the last run."""
        run = (self.coordinator.self_check.get(self._device_id) or {}).get("run")
        return dt_util.parse_datetime(run) if run else None


class ProofSessionSensor(ProofEntity, SensorEntity):
    """When the Proof cloud session runs out, and how renewing it went.

    The cloud may refuse to renew the session, in which case it needs a new
    SMS code about once a week; this shows when that is due.
    """

    _attr_translation_key = "session_expires"
    _attr_icon = "mdi:account-clock"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: ProofCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"{device_id}_session_expires"

    @property
    def native_value(self) -> datetime | None:
        """Return when the current access token expires."""
        expires_at = self.coordinator.client.token_expires_at
        return dt_util.utc_from_timestamp(expires_at) if expires_at else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the last early-renewal attempt; this box keeps no log."""
        attempt = self.coordinator.session_renew_attempt
        return {
            "renewal_attempted": attempt.isoformat() if attempt else None,
            "renewal_result": self.coordinator.session_renew_result,
        }


class ProofTripEntity(ProofEntity, SensorEntity):
    """Base for the sensors made from the trips."""

    def __init__(
        self, coordinator: ProofCoordinator, device_id: str, key: str
    ) -> None:
        super().__init__(coordinator, device_id)
        self._key = key
        self._attr_translation_key = key
        self._attr_unique_id = f"{device_id}_{key}"

    @property
    def _log(self) -> TripLog:
        return self.coordinator.trip_log

    @property
    def _last(self) -> dict[str, Any] | None:
        trips = self._log.trips(self._device_id)
        return trips[-1] if trips else None


class ProofLastTripSensor(ProofTripEntity):
    """When the last trip ended, with the trip itself as attributes."""

    _attr_icon = "mdi:map-marker-path"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: ProofCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id, "last_trip")

    @property
    def native_value(self) -> datetime | None:
        """Return the end of the last trip."""
        return dt_util.utc_from_timestamp(self._last["end"]) if self._last else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the trip."""
        if not self._last:
            return {}
        return {**readable(self._last), "speed_limit": self._log.limit}


class ProofLastTripTopSpeedSensor(ProofTripEntity):
    """The top speed of the last trip."""

    _attr_icon = "mdi:speedometer"
    _attr_device_class = SensorDeviceClass.SPEED
    _attr_native_unit_of_measurement = UnitOfSpeed.KILOMETERS_PER_HOUR

    def __init__(self, coordinator: ProofCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id, "last_trip_top_speed")

    @property
    def native_value(self) -> int | None:
        """Return the top speed."""
        return self._last["top_speed"] if self._last else None


class ProofDrivenSensor(ProofTripEntity):
    """How far the car was driven today or this week, with the trips."""

    _attr_icon = "mdi:road-variant"
    _attr_device_class = SensorDeviceClass.DISTANCE
    _attr_native_unit_of_measurement = UnitOfLength.KILOMETERS
    # The list is for cards; the recorder would store it again on each change.
    _unrecorded_attributes = frozenset({"trip_list"})

    @property
    def _trips(self) -> list[dict[str, Any]]:
        if self._key == "distance_today":
            return self._log.today(self._device_id)
        return self._log.week(self._device_id)

    @property
    def native_value(self) -> float | None:
        """Return the distance, once the trips were read."""
        if not self._log.known(self._device_id):
            return None
        return totals(self._trips)["distance_km"]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the totals and the trips, newest first."""
        if not self._log.known(self._device_id):
            return {}
        summary = totals(self._trips)
        del summary["distance_km"]  # the state
        return {
            **summary,
            "speed_limit": self._log.limit,
            "trip_list": [readable(trip) for trip in reversed(self._trips)],
        }


class ProofSensor(ProofEntity, SensorEntity):
    """A single value from a Proof dashcam."""

    entity_description: ProofSensorDescription

    def __init__(
        self,
        coordinator: ProofCoordinator,
        device_id: str,
        description: ProofSensorDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"{device_id}_{description.key}"

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        if (dev := self.device) is None:
            return None
        return self.entity_description.value_fn(dev)


class ProofOdometerSensor(ProofSensor, RestoreSensor):
    """The total distance, which never steps back a little (see odometer.py)."""

    _shown: float | None = None

    async def async_added_to_hass(self) -> None:
        """Start from the total shown before the restart."""
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last is not None and isinstance(last.native_value, (int, float)):
            self._shown = float(last.native_value)

    @property
    def native_value(self) -> float | None:
        """Return the total, held when the cloud reports a slightly lower one."""
        value = steady(self._shown, super().native_value)
        if value is not None:
            self._shown = value
        return value
