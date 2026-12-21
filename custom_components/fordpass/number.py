"""Fordpass Switch Entities"""
import logging
from dataclasses import replace
from numbers import Number

from homeassistant.components.number import NumberEntity
from homeassistant.const import UnitOfTemperature, Platform

from . import FordPassEntity, RCC_TAGS, FordPassDataUpdateCoordinator
from .const import DOMAIN
from .const_shared import COORDINATOR_KEY
from .const_tags import Tag, NUMBERS, NUMBERS_PER_WALLBOX, ExtNumberEntityDescription
from .fordpass_handler import MY_UNSUPPORTED, ROOT_METRICS

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Add the Switch from the config."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id][COORDINATOR_KEY]
    _LOGGER.debug(f"{coordinator.vli}NUMBER async_setup_entry")
    entities = []
    check_data_availability = coordinator.data is not None and len(coordinator.data.get(ROOT_METRICS, {})) > 0

    for a_entity_description in NUMBERS:
        a_entity_description: ExtNumberEntityDescription

        if not coordinator.tag_supported_by_vehicle(a_entity_description.tag):
            _LOGGER.debug(f"{coordinator.vli}NUMBER '{a_entity_description.tag}' not supported for this engine-type/vehicle")
            continue

        entity = FordPassNumber(coordinator, a_entity_description)
        if coordinator._skip_DATA_EXIST_CHECK or a_entity_description.skip_existence_check or not check_data_availability:
            entities.append(entity)
        else:
            # calling the state reading function to check if the entity should be added (if there is any data)
            value = a_entity_description.tag.get_state(coordinator.data, prev_state=None, additional_id=None)
            if value is not None and ((isinstance(value, (str, Number)) and str(value) != MY_UNSUPPORTED) or
                                      (isinstance(value, (dict, list)) and len(value) != 0) ):
                entities.append(entity)
            else:
                _LOGGER.debug(f"{coordinator.vli}NUMBER '{a_entity_description.tag}' skipping cause no data available: type: {type(value).__name__} - value:'{value}'")

    for a_wallbox in coordinator.wallboxes.values():
        a_wb_id = a_wallbox.get("id", None)
        if a_wb_id is None or len(a_wb_id) == 0:
            continue

        for a_entity_description in NUMBERS_PER_WALLBOX:
            a_entity_description: ExtNumberEntityDescription
            if not coordinator.tag_supported_by_vehicle(a_entity_description.tag):
                _LOGGER.debug(f"{coordinator.vli}NUMBER '{a_entity_description.tag}' not supported for this engine-type/vehicle")
                continue

            a_wb_entity_description = replace(a_entity_description, additional_id=a_wb_id)
            entity = FordPassNumber(coordinator, a_wb_entity_description)
            entities.append(entity)

    async_add_entities(entities, True)


class FordPassNumber(FordPassEntity, NumberEntity):
    """Define the Switch for turning ignition off/on"""

    def __init__(self, coordinator: FordPassDataUpdateCoordinator, entity_description: ExtNumberEntityDescription):
        self.translate_from_to_fahrenheit = False
        if entity_description.native_unit_of_measurement == UnitOfTemperature.CELSIUS and coordinator.units.temperature_unit == UnitOfTemperature.FAHRENHEIT:
            # C * 9/5 + 32 = F
            # (F - 32) * 5/9 = C
            self.translate_from_to_fahrenheit = True
            entity_description = replace(
                entity_description,
                native_unit_of_measurement=coordinator.units.temperature_unit,
                native_step=1,
                native_max_value=round(entity_description.native_max_value * 1.8 + 32, 0),
                native_min_value=round(entity_description.native_min_value * 1.8 + 32, 0)
            )

        super().__init__(entity_type=Platform.NUMBER, a_tag=entity_description.tag, coordinator=coordinator, description=entity_description)

    @property
    def extra_state_attributes(self):
        """Return sensor attributes"""
        return self._tag.get_attributes(self.coordinator.data, units=self.coordinator.units, additional_id=self.additional_id)

    @property
    def native_value(self):
        """Return Native Value"""
        try:
            value = self._tag.get_state(self.coordinator.data, additional_id=self.additional_id)
            if value is not None and str(value) != MY_UNSUPPORTED:
                if self._tag == Tag.RCC_TEMPERATURE:
                    # the latest fordPass App also support "HI" and "LO"
                    # as 'valid' values for the remote temperature...
                    # which sucks some sort of - since we must MAP this
                    # to our number Field
                    if str(value).upper() == "HI":
                        value = 30.5
                    elif str(value).upper() == "LO":
                        value = 15.5

                    if self.translate_from_to_fahrenheit:
                        value = round(value * 1.8 + 32, 0)

            return value

        except ValueError:
            _LOGGER.debug(f"{self.coordinator.vli}NUMBER '{self._tag}' native_value() [or internal get_state()] failed with ValueError")

        return None

    async def async_set_native_value(self, value) -> None:
        try:
            if value is None or str(value) == "null" or str(value).lower() == "none":
                await self._tag.async_set_value(self.coordinator.data, self.coordinator.bridge, new_value=None, additional_id=self.additional_id)
            else:
                if self._tag == Tag.RCC_TEMPERATURE:
                    if self.translate_from_to_fahrenheit:
                        # we want the value in Celsius, but the user provided Fahrenheit... and we want it
                        # in steps of 0.5 °C
                        value = round(((float(value) - 32) / 1.8) * 2, 0) / 2

                    # we use 15.5°C as LO and 30.5°C as HI
                    if value < 16:
                        value = "LO"
                    elif value > 30:
                        value = "HI"

                await self._tag.async_set_value(self.coordinator.data, self.coordinator.bridge, new_value=str(value), additional_id=self.additional_id)

        except ValueError:
            return None

    @property
    def available(self):
        """Return True if entity is available."""
        state = super().available
        if self._tag in RCC_TAGS:
            return state #and Tag.REMOTE_START_STATUS.get_state(self.coordinator.data) == REMOTE_START_STATE_ACTIVE
        return state
