"""Fordpass Switch Entities"""
import logging
from dataclasses import replace
from homeassistant.components.switch import SwitchEntity
from homeassistant.const import Platform

from . import FordPassEntity, RCC_TAGS
from .const import DOMAIN
from .const_shared import COORDINATOR_KEY
from .const_tags import SWITCHES, SWITCHES_PER_WALLBOX, Tag, ExtSwitchEntityDescription
from .fordpass_handler import MY_UNSUPPORTED

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, config_entry, async_add_entities):
    """Add the Switch from the config."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id][COORDINATOR_KEY]
    _LOGGER.debug(f"{coordinator.vli}SWITCH async_setup_entry")
    entities = []
    for a_entity_description in SWITCHES:
        a_entity_description: ExtSwitchEntityDescription
        if not coordinator.tag_supported_by_vehicle(a_entity_description.tag):
            _LOGGER.debug(f"{coordinator.vli}SWITCH '{a_entity_description.tag}' not supported for this vehicle")
            continue

        sw = FordPassSwitch(coordinator, a_entity_description)
        entities.append(sw)

    for a_wallbox in coordinator.wallboxes.values():
        a_wb_id = a_wallbox.get("id", None)
        if a_wb_id is None or len(a_wb_id) == 0:
            continue

        for a_entity_description in SWITCHES_PER_WALLBOX:
            a_entity_description: ExtSwitchEntityDescription
            if not coordinator.tag_supported_by_vehicle(a_entity_description.tag):
                _LOGGER.debug(f"{coordinator.vli}SENSOR '{a_entity_description.tag}' not supported for this engine-type/vehicle")
                continue

            a_wb_entity_description = replace(a_entity_description, additional_id=a_wb_id)
            sw = FordPassSwitch(coordinator, a_wb_entity_description)
            entities.append(sw)

    async_add_entities(entities, True)


class FordPassSwitch(FordPassEntity, SwitchEntity):
    """Define the Switch for turning ignition off/on"""

    def __init__(self, coordinator, entity_description: ExtSwitchEntityDescription):
        """Initialize"""
        self._tag = entity_description.tag
        super().__init__(entity_type=Platform.SWITCH, a_tag=entity_description.tag, coordinator=coordinator, description=entity_description)

    async def async_turn_on(self, **kwargs):
        """Send request to vehicle on switch status on"""
        await self._tag.turn_on_off(self.coordinator.data, self.coordinator.bridge, turn_on=True, additional_id=self.additional_id)
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs):
        """Send request to vehicle on switch status off"""
        await self._tag.turn_on_off(self.coordinator.data, self.coordinator.bridge, turn_on=False, additional_id=self.additional_id)
        await self.coordinator.async_request_refresh()
        self.async_write_ha_state()

    @property
    def is_on(self):
        """Check the status of switch"""
        state = self._tag.get_state(self.coordinator.data, additional_id=self.additional_id)
        #_LOGGER.error(f"{self.coordinator.vli} SWITCH '{self._tag}' - state: {state}")
        if state is not None and state is not MY_UNSUPPORTED:
            if isinstance(state, bool):
                return state
            else:
                return  any(state.lower() == a_check for a_check in ("on", "true", "1", "yes", "display"))
        else:
            return None

    @property
    def available(self):
        """Return True if entity is available."""
        state = super().available
        if self._tag == Tag.ELVEH_CHARGE:
            return state and Tag.EVCC_STATUS.get_state(self.coordinator.data) in ["B", "C"]
        elif self._tag in RCC_TAGS:
           return state #and Tag.REMOTE_START_STATUS.get_state(self.coordinator.data) == REMOTE_START_STATE_ACTIVE
        return state
