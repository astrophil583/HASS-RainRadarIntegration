"""Sensors: nearest precipitation distance, bearing, approach speed, ETA, max intensity."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfLength, UnitOfSpeed, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, CONF_RADIUS, DOMAIN
from .coordinator import RainRadarCoordinator, RainRadarData


@dataclass(frozen=True, kw_only=True)
class RainRadarSensorDescription(SensorEntityDescription):
    """Extends SensorEntityDescription with a value accessor."""

    value_fn: Callable[[RainRadarData], float | None]
    attributes_fn: Callable[[RainRadarData], dict[str, Any]] | None = None
    arrival_estimate: bool = False  # created only when the beta option is on


SENSOR_DESCRIPTIONS: tuple[RainRadarSensorDescription, ...] = (
    RainRadarSensorDescription(
        key="nearest_precipitation",
        translation_key="nearest_precipitation",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value_fn=lambda data: data.nearest_distance_km,
    ),
    RainRadarSensorDescription(
        key="nearest_bearing",
        translation_key="nearest_bearing",
        # No device_class: SensorDeviceClass.WIND_DIRECTION uses meteorological
        # convention (direction FROM which it comes) and inverts the arrow display.
        # A plain ° value is unambiguous for automations.
        native_unit_of_measurement="°",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda data: data.nearest_bearing_deg,
    ),
    RainRadarSensorDescription(
        key="approach_speed",
        translation_key="approach_speed",
        device_class=SensorDeviceClass.SPEED,
        native_unit_of_measurement=UnitOfSpeed.KILOMETERS_PER_HOUR,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        arrival_estimate=True,
        # Speed of the rain area; None when not heading here or already overhead
        value_fn=lambda data: data.approach_speed_kmh,
    ),
    RainRadarSensorDescription(
        key="rain_eta",
        translation_key="rain_eta",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        arrival_estimate=True,
        # None when not arriving within an hour; 0 when rain is already overhead
        value_fn=lambda data: data.eta_minutes,
        attributes_fn=lambda data: {
            "status": data.arrival_status,
            "rain_speed_kmh": data.motion_speed_kmh,
            "rain_direction_deg": data.motion_direction_deg,
            "match_error": data.match_error,
            "radar_time": data.frame_time.isoformat(),
        },
    ),
    RainRadarSensorDescription(
        key="max_intensity",
        translation_key="max_intensity",
        native_unit_of_measurement="dBZ",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda data: data.max_intensity_dbz,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Rain Radar sensors from a config entry."""
    coordinator: RainRadarCoordinator = hass.data[DOMAIN][entry.entry_id]
    descriptions = [
        description
        for description in SENSOR_DESCRIPTIONS
        if coordinator.arrival_estimate or not description.arrival_estimate
    ]

    # Remove the arrival sensors left behind when the option is switched off.
    registry = er.async_get(hass)
    for description in SENSOR_DESCRIPTIONS:
        if description not in descriptions and (
            entity_id := registry.async_get_entity_id(
                "sensor", DOMAIN, f"{entry.entry_id}_{description.key}"
            )
        ):
            registry.async_remove(entity_id)

    async_add_entities(
        RainRadarSensor(coordinator, entry, description)
        for description in descriptions
    )


class RainRadarSensor(CoordinatorEntity[RainRadarCoordinator], SensorEntity):
    """A sensor that reports a single numeric value from the radar scan."""

    entity_description: RainRadarSensorDescription
    _attr_attribution = ATTRIBUTION
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: RainRadarCoordinator,
        entry: ConfigEntry,
        description: RainRadarSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        radius = entry.options.get(CONF_RADIUS) or entry.data.get(CONF_RADIUS)
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="RainViewer",
            model=f"Radar scan r={radius} km",
        )

    @property
    def native_value(self) -> float | None:
        """Return the sensor value, or None (→ 'unknown') when unavailable."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the details behind the arrival estimate."""
        if self.coordinator.data is None or not self.entity_description.attributes_fn:
            return None
        return self.entity_description.attributes_fn(self.coordinator.data)
