"""Binary sensors for Proof dashcams."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import time
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .const import DOMAIN, RTSP_MODE_OFF
from .coordinator import ProofCoordinator, gps_fix_fresh
from .entity import ProofEntity

# With both cameras on RTSP the dashcam swaps camera every few seconds and live
# video pauses ~1 s per swap. A gap this short is not "back to standby": hold
# the sensor on through it instead of flipping it off and on at every swap.
RTSP_SWAP_GAP = 5


@dataclass(frozen=True, kw_only=True)
class ProofBinarySensorDescription(BinarySensorEntityDescription):
    """Binary sensor description with a value extractor."""

    value_fn: Callable[[dict[str, Any]], bool | None]


def _ignition(dev: dict[str, Any]) -> bool | None:
    acc = (dev.get("stats") or {}).get("acc")
    return None if acc is None else bool(acc)


BINARY_SENSORS: tuple[ProofBinarySensorDescription, ...] = (
    ProofBinarySensorDescription(
        key="online",
        translation_key="online",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=lambda dev: dev.get("online"),
    ),
    ProofBinarySensorDescription(
        key="ignition",
        translation_key="ignition",
        device_class=BinarySensorDeviceClass.POWER,
        icon="mdi:key-variant",
        value_fn=_ignition,
    ),
    ProofBinarySensorDescription(
        key="gps_fix",
        translation_key="gps_fix",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:crosshairs-gps",
        value_fn=gps_fix_fresh,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up binary sensors for every device on the account."""
    coordinator: ProofCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[BinarySensorEntity] = [
        ProofBinarySensor(coordinator, device_id, description)
        for device_id in coordinator.data
        for description in BINARY_SENSORS
    ]
    entities.extend(
        ProofSdCardSensor(coordinator, device_id) for device_id in coordinator.data
    )
    entities.extend(
        ProofRtspLiveSensor(coordinator, device_id) for device_id in coordinator.data
    )
    async_add_entities(entities)


class ProofRtspLiveSensor(ProofEntity, BinarySensorEntity):
    """Whether the RTSP stream is carrying live video (off = standby picture).

    The attributes hold the URL to give the NVR, what triggered live video and
    until when, and whether an NVR is pulling the stream at all.
    """

    _attr_translation_key = "rtsp_live"
    _attr_icon = "mdi:cctv"

    def __init__(self, coordinator: ProofCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"{device_id}_rtsp_live"
        self._live_seen_at: float | None = None
        self._recheck: Callable[[], None] | None = None

    @property
    def available(self) -> bool:
        """Available while the RTSP output is switched on."""
        rtsp = self.coordinator.rtsp
        return super().available and rtsp is not None and rtsp.mode != RTSP_MODE_OFF

    @property
    def is_on(self) -> bool:
        """Return whether live video is going out (a camera swap's gap included)."""
        if self.coordinator.rtsp.is_live(self._device_id):
            self._live_seen_at = time.monotonic()
            return True
        seen = self._live_seen_at
        return seen is not None and time.monotonic() - seen < RTSP_SWAP_GAP

    @callback
    def _handle_coordinator_update(self) -> None:
        """Write the state, and look again once a swap's gap is over.

        While the gap is held, nothing else may notify afterwards (live video
        really stopped), so a later re-check is what turns the sensor off.
        """
        super()._handle_coordinator_update()
        if self._recheck is not None:
            self._recheck()
            self._recheck = None
        if self.is_on and not self.coordinator.rtsp.is_live(self._device_id):
            self._recheck = async_call_later(
                self.hass, RTSP_SWAP_GAP + 0.5, self._async_recheck
            )

    @callback
    def _async_recheck(self, _now: Any) -> None:
        self._recheck = None
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._recheck is not None:
            self._recheck()
            self._recheck = None
        await super().async_will_remove_from_hass()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The stream's URL, mode and triggers."""
        return self.coordinator.rtsp.state(self._device_id)


class ProofSdCardSensor(ProofEntity, BinarySensorEntity):
    """Whether the dashcam has an SD card, as the app's self-check reports."""

    _attr_translation_key = "sd_card"
    _attr_icon = "mdi:sd"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ProofCoordinator, device_id: str) -> None:
        super().__init__(coordinator, device_id)
        self._attr_unique_id = f"{device_id}_sd_card"

    @property
    def available(self) -> bool:
        """Known only once the storage has been read from the dashcam."""
        return super().available and bool(
            self.coordinator.storage.get(self._device_id)
        )

    @property
    def is_on(self) -> bool | None:
        """Return whether a card is present."""
        storage = self.coordinator.storage.get(self._device_id) or {}
        return (storage.get("external_sd") or {}).get("exist")


class ProofBinarySensor(ProofEntity, BinarySensorEntity):
    """A boolean state from a Proof dashcam."""

    entity_description: ProofBinarySensorDescription

    def __init__(
        self,
        coordinator: ProofCoordinator,
        device_id: str,
        description: ProofBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator, device_id)
        self.entity_description = description
        self._attr_unique_id = f"{device_id}_{description.key}"

    @property
    def is_on(self) -> bool | None:
        """Return the binary state."""
        if (dev := self.device) is None:
            return None
        return self.entity_description.value_fn(dev)
