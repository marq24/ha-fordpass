import logging
from dataclasses import replace

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import FordPassEntity, FordPassDataUpdateCoordinator, MY_UNSUPPORTED
from .const import DOMAIN
from .const_shared import COORDINATOR_KEY, REMOTE_START_STATE_ACTIVE
from .const_tags import BUTTONS, BUTTONS_PER_WALLBOX, Tag, ExtButtonEntityDescription

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry, add_entity_cb: AddEntitiesCallback):
    coordinator = hass.data[DOMAIN][config_entry.entry_id][COORDINATOR_KEY]
    _LOGGER.debug(f"{coordinator.vli}BUTTON async_setup_entry")
    entities = []

    for a_entity_description in BUTTONS:
        a_entity_description: ExtButtonEntityDescription

        if not coordinator.tag_supported_by_vehicle(a_entity_description.tag):
            _LOGGER.debug(f"{coordinator.vli}BUTTON '{a_entity_description.tag}' not supported for this engine-type/vehicle")
            continue

        if a_entity_description.tag in [Tag.DOOR_LOCK, Tag.DOOR_UNLOCK]:
            if coordinator.data is not None:
                lock_state = Tag.DOOR_LOCK.get_state(coordinator.data)
                if lock_state == MY_UNSUPPORTED or lock_state.upper() == "ERROR":
                    # when the LOCK entity is not supported, we enable the LOCK+UNLOCK Buttons by default
                    a_entity_description = replace(a_entity_description, entity_registry_enabled_default=True)

        button = FordpassButton(coordinator, a_entity_description)
        entities.append(button)

    for a_wallbox in coordinator.wallboxes.values():
        a_wb_id = a_wallbox.get("id", None)
        if a_wb_id is None or len(a_wb_id) == 0:
            continue

        for a_entity_description in BUTTONS_PER_WALLBOX:
            a_entity_description: ExtButtonEntityDescription
            if not coordinator.tag_supported_by_vehicle(a_entity_description.tag):
                _LOGGER.debug(f"{coordinator.vli}BUTTON '{a_entity_description.tag}' not supported for this engine-type/vehicle")
                continue

            a_wb_entity_description = replace(a_entity_description, additional_id=a_wb_id)
            button = FordpassButton(coordinator, a_wb_entity_description)
            entities.append(button)

    add_entity_cb(entities)


class FordpassButton(FordPassEntity, ButtonEntity):
    def __init__(self, coordinator:FordPassDataUpdateCoordinator, entity_description:ExtButtonEntityDescription):
        super().__init__(entity_type=Platform.BUTTON, a_tag=entity_description.tag, coordinator=coordinator, description=entity_description)

    async def async_press(self, **kwargs):
        try:
            return await self._tag.async_push(self.coordinator, self.coordinator.bridge, self.additional_id)
        except ValueError:
            _LOGGER.warning(f"Failed to press button {self._tag}")

    @property
    def available(self):
        """Return True if entity is available."""
        state = super().available
        if self._tag in [Tag.EV_START, Tag.EV_CANCEL, Tag.EV_PAUSE]:
            return state and Tag.EVCC_STATUS.get_state(self.coordinator.data) in ["B", "C"]
        elif self._tag == Tag.EXTEND_REMOTE_START:
            return state and Tag.REMOTE_START_STATUS.get_state(self.coordinator.data) == REMOTE_START_STATE_ACTIVE

        # elif self._tag in [Tag.MESSAGES_DELETE_LAST, Tag.MESSAGES_DELETE_ALL]:
        #     val = Tag.MESSAGES.get_state(self.coordinator.data)
        #     if val is not None and int(val) > 0:
        #         return state
        #     else:
        #         return False

        # elif self._tag == Tag.DOOR_LOCK:
        #     return state and Tag.ALARM.get_state(self.coordinator.data).upper() != "ARMED"
        # elif self._tag == Tag.DOOR_UNLOCK:
        #     return state and Tag.ALARM.get_state(self.coordinator.data).upper() != "DISARMED"

        return state