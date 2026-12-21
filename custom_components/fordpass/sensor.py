"""All vehicle sensors from the accessible by the API"""
import json
import logging
from dataclasses import replace
from datetime import datetime
from numbers import Number
from typing import Any

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_platform
from homeassistant.helpers.restore_state import (
    async_get,
    RestoredExtraData,
    RestoreStateData,
    StoredState,
)

from . import FordPassEntity, FordPassDataUpdateCoordinator, ROOT_METRICS
from .const import DOMAIN
from .const_shared import COORDINATOR_KEY
from .const_tags import SENSORS, SENSORS_PER_WALLBOX, ExtSensorEntityDescription, Tag
from .fordpass_handler import FordpassDataHandler, MY_UNSUPPORTED, MY_UNDEFINED

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry, async_add_entities):
    """Add the Entities from the config."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id][COORDINATOR_KEY]
    _LOGGER.debug(f"{coordinator.vli}SENSOR async_setup_entry")
    sensors = []

    check_data_availability = coordinator.data is not None and len(coordinator.data.get(ROOT_METRICS, {})) > 0
    storage:RestoreStateData = async_get(hass)
    the_platform = entity_platform.async_get_current_platform().domain

    for a_entity_description in SENSORS:
        a_entity_description: ExtSensorEntityDescription

        if not coordinator.tag_supported_by_vehicle(a_entity_description.tag):
            _LOGGER.debug(f"{coordinator.vli}SENSOR '{a_entity_description.tag}' not supported for this engine-type/vehicle")
            continue

        if a_entity_description.tag == Tag.FIRMWARE_UPDATE_HISTORY:
            # a special sensor implementation created by TheHangMan97
            sensors.append(FordPassFirmwareUpdateHistorySensor(coordinator, a_entity_description))
        else:
            sensor = FordPassSensor(coordinator, a_entity_description)

            # make sure that the entity_id will have the correct domain!
            # in 'some' cases the domain was 'fordpass.' instead of the expected 'sensor.'
            entity_id = f"{the_platform}.{sensor.entity_id.split('.')[1]}".lower()

            # related to #275
            if hasattr(storage, "async_get_stored_state"):
                restored_state = storage.async_get_stored_state(entity_id)
            elif hasattr(storage, "last_states"):
                restored_state = storage.last_states.get(entity_id, None)
            else:
                restored_state = None

            has_valid_restored_value = False
            if restored_state is not None and isinstance(restored_state, StoredState) and restored_state.state is not None and restored_state.state.state is not None:
                try:
                    a_val = restored_state.state.state
                    has_valid_restored_value = a_val not in (MY_UNSUPPORTED, MY_UNDEFINED)
                except BaseException as exc:
                    _LOGGER.debug(f"{coordinator.vli}SENSOR ignoring previous value for key {a_entity_description.tag.key}: caused {type(exc).__name__} value is: {type(restored_state.state).__name__} {restored_state.state} - {exc}")

            if (coordinator._skip_DATA_EXIST_CHECK or
                    a_entity_description.skip_existence_check or
                    not check_data_availability or
                    has_valid_restored_value
            ):
                sensors.append(sensor)
            else:
                # calling the state reading function to check if the sensor should be added (if there is any data)
                value = a_entity_description.tag.get_state(coordinator.data, prev_state=None, additional_id=None)
                if value is not None and ((isinstance(value, (str, Number)) and str(value) != MY_UNSUPPORTED) or
                                          (isinstance(value, (dict, list)) and len(value) != 0) or
                                          (isinstance(value, datetime) and value) ):
                    sensors.append(sensor)
                else:
                    _LOGGER.debug(f"{coordinator.vli}SENSOR '{a_entity_description.tag}' skipping cause no data available: type: {type(value).__name__} - value:'{value}'")

    for a_wallbox in coordinator.wallboxes.values():
        a_wb_id = a_wallbox.get("id", None)
        if a_wb_id is None or len(a_wb_id) == 0:
            continue

        for a_entity_description in SENSORS_PER_WALLBOX:
            a_entity_description: ExtSensorEntityDescription
            if not coordinator.tag_supported_by_vehicle(a_entity_description.tag):
                _LOGGER.debug(f"{coordinator.vli}SENSOR '{a_entity_description.tag}' not supported for this engine-type/vehicle")
                continue

            a_wb_entity_description = replace(a_entity_description, additional_id=a_wb_id)
            sensor = FordPassSensor(coordinator, a_wb_entity_description)
            sensors.append(sensor)

    async_add_entities(sensors, True)

# def check_if_previous_data_was_available(storage: RestoreStateData, sensor: RestoreEntity) -> bool:
#     last_sensor_data = storage.last_states.get(sensor.entity_id)
#     _LOGGER.error(f"{sensor._tag} {last_sensor_data}")
#     return last_sensor_data is not None and last_sensor_data.state not in (None, UNSUPPORTED)


class FordPassSensor(FordPassEntity, RestoreSensor):
    _previous_state: Any|None = None

    def __init__(self, coordinator:FordPassDataUpdateCoordinator, entity_description:ExtSensorEntityDescription):
        # make sure that we set the device class for battery sensors [see #89]
        if (coordinator.has_ev_soc and entity_description.tag == Tag.SOC) or (not coordinator.has_ev_soc and entity_description.tag == Tag.BATTERY):
            entity_description = replace(
                entity_description,
                device_class=SensorDeviceClass.BATTERY
            )
        self._previous_state = None
        super().__init__(entity_type=Platform.SENSOR, a_tag=entity_description.tag, coordinator=coordinator, description=entity_description)

        if hasattr(self, "_Entity__combined_unrecorded_attributes") and len(self._Entity__combined_unrecorded_attributes) > 1:
            _LOGGER.debug(f"{coordinator.vli}SENSOR '{entity_description.tag}' has unrecorded attributes: {self._Entity__combined_unrecorded_attributes}")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        # restoring the 'a_state_val' for 'TOTAL_INCREASING' and set it as 'self._previous_state'
        # currently this is just the case for the ODOMETER Sensor [the check (with previous data)
        # is happening in the fordpass_handler each tag.state_fn can implement the behavior
        # individually]
        if hasattr(self.entity_description, "state_class"):
            if self.entity_description.state_class == SensorStateClass.TOTAL_INCREASING:
                if (last_data := await self.async_get_last_sensor_data()) is not None:
                    if last_data.native_value is not None:
                        a_state_val = last_data.native_value
                        if isinstance(a_state_val, Number) or (isinstance(a_state_val, str) and a_state_val.lower() not in ("unknown", "unavailable", "unsupported", "none")):
                            _LOGGER.debug(f"{self.coordinator.vli}SENSOR restored previous value for key '{self._tag.key}': {a_state_val}")
                            self._previous_state = float(a_state_val)

    @property
    def extra_state_attributes(self):
        """Return sensor attributes"""
        return self._tag.get_attributes(self.coordinator.data, units=self.coordinator.units, additional_id=self.additional_id)

    @property
    def native_value(self):
        """Return Native Value"""
        new_state = self._tag.get_state(self.coordinator.data, prev_state=self._previous_state, additional_id=self.additional_id)
        if new_state is not None and new_state is not MY_UNSUPPORTED:
            self._previous_state = new_state
        return new_state

    @property
    def available(self):
        """Return True if the entity is available."""
        state = super().available
        # the countdown sensor can be always active (does not hurt)
        # if self._tag == Tag.REMOTE_START_COUNTDOWN:
        #     return state and Tag.REMOTE_START_STATUS.get_state(self.coordinator.data) == REMOTE_START_STATE_ACTIVE
        return state


class FordPassFirmwareUpdateHistorySensor(FordPassSensor):
    """Accumulates completed firmware/ECU updates across coordinator refreshes.

    Ford does not expose a history list for this (unlike e.g. energyTransferLogs), so we build our
    own by watching events.configurationUpdateEvent for new updateTime values and persisting the
    resulting list across HA restarts via RestoreEntity.
    """
    _MAX_HISTORY_ENTRIES = 20

    def __init__(self, coordinator: FordPassDataUpdateCoordinator, entity_description: ExtSensorEntityDescription):
        self._history: list = []
        super().__init__(coordinator, entity_description)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        last_extra_data = await self.async_get_last_extra_data()
        if last_extra_data is not None:
            self._history = last_extra_data.as_dict().get("history", [])
        self._append_current_event_if_new()

    @property
    def extra_restore_state_data(self):
        return RestoredExtraData({"history": self._history})

    def _append_current_event_if_new(self):
        config_update_event = FordpassDataHandler.get_configuration_update_event(self.coordinator.data)
        update_time = config_update_event.get("updateTime")
        if not update_time:
            return
        if self._history and self._history[-1].get("updateTime") == update_time:
            return

        oem_data = config_update_event.get("oemData", {})
        updated_ecus = []
        for entry_str in oem_data.get("ecu_configuration", {}).get("stringArrayValue", []):
            try:
                ecu = json.loads(entry_str)
            except (ValueError, TypeError):
                continue
            updated_ecus.append({"ecuId": ecu.get("ECUId"), "partNumber": ecu.get("partIIPartNumber")})

        self._history.append({
            "updateTime": update_time,
            "firmwareVersion": oem_data.get("ftcp_version", {}).get("stringValue"),
            "updatedEcus": updated_ecus,
        })
        self._history = self._history[-self._MAX_HISTORY_ENTRIES:]

    def _handle_coordinator_update(self) -> None:
        self._append_current_event_if_new()
        super()._handle_coordinator_update()

    @property
    def native_value(self):
        return len(self._history)

    @property
    def extra_state_attributes(self):
        return {"history": list(reversed(self._history))}
