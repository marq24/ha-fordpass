import asyncio
import logging
import time
import aiohttp

from datetime import timedelta
from pathlib import Path
from typing import Final, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_REGION, CONF_USERNAME, UnitOfPressure, EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import HomeAssistant, ServiceCall, CoreState
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.device_registry import DeviceInfo, DeviceEntry
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.icon import icon_for_battery_level
from homeassistant.helpers.storage import STORAGE_DIR
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.loader import async_get_integration
from homeassistant.util.unit_system import UnitSystem
try:
    from homeassistant.helpers.typing import Undefined as HA_UNDEFINED  # type: ignore[attr-defined]
except ImportError:
    from homeassistant.helpers.typing import UNDEFINED as HA_UNDEFINED

from .const import (
    DOMAIN,
    CONFIG_VERSION,
    CONFIG_MINOR_VERSION,
    CONF_IS_SUPPORTED,
    CONF_VIN,
    CONF_FORCE_REMOTE_CLIMATE_CONTROL,
    CONF_OVERWRITE_DATA_EXIST_CHECK,
    DEFAULT_REGION_FORD,
    REGION_OPTIONS_LINCOLN,
    UPDATE_INTERVAL,
    UPDATE_INTERVAL_DEFAULT,
    REGIONS,
    REGIONS_STRICT,
    LEGACY_REGION_KEYS,
    TRANSLATIONS
)
from .const_shared import (
    STARTUP_MESSAGE,
    CONF_PRESSURE_UNIT,
    CONF_LOG_TO_FILESYSTEM,
    DEFAULT_PRESSURE_UNIT,
    MANUFACTURER_FORD,
    MANUFACTURER_LINCOLN,
    COORDINATOR_KEY,
    PRESSURE_UNITS,
    RCC_SEAT_MODE_NONE,
    RCC_SEAT_MODE_HEAT_ONLY,
    RCC_SEAT_MODE_HEAT_AND_COOL,
    DAYS_MAP,
)
from .const_tags import Tag, EV_ONLY_TAGS, FUEL_OR_PEV_ONLY_TAGS, RCC_TAGS
from .entity import CustomFriendlyNameEntity
from .fordpass_bridge import ConnectedFordPassVehicle, TargetedEvent
from .fordpass_handler import (
    MY_UNSUPPORTED,
    ROOT_METRICS,
    ROOT_MESSAGES,
    ROOT_VEHICLES,
    FordpassDataHandler
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS:Final = [Platform.BUTTON, Platform.LOCK, Platform.NUMBER, Platform.SENSOR, Platform.SWITCH, Platform.SELECT, Platform.DEVICE_TRACKER, Platform.IMAGE]
WEBSOCKET_WATCHDOG_INTERVAL: Final = timedelta(seconds=64)

class NonNullDict(dict):
    def none_null_get(self, key, default=None):
        val = super().get(key, default)
        return default if val is None else val

@staticmethod
def get_trans_value(lang_map:dict, key):
    return lang_map[key] if key in lang_map else TRANSLATIONS["en"][key]

async def async_setup(hass: HomeAssistant, config: dict):
    """Set up the FordPass component."""
    # hass.data.setdefault(DOMAIN, {})
    return True

async def async_migrate_entry(hass: HomeAssistant, config_entry: ConfigEntry):
    if config_entry.version == 1:
        if config_entry.data is not None and len(config_entry.data) > 0:
            a_config_region = config_entry.data.get(CONF_REGION, HA_UNDEFINED)
            if a_config_region in REGIONS_STRICT:
                _LOGGER.debug(f"async_migrate_entry(): Migrating configuration from version {config_entry.version}.{config_entry.minor_version}")
                # we mark the configuration entry as 'marq24' version
                # so the config_flow can check for 'our' config entries only
                new_config_entry_data = {**config_entry.data, **{CONF_IS_SUPPORTED: True}}
                hass.config_entries.async_update_entry(config_entry, data=new_config_entry_data, options=config_entry.options, version=CONFIG_VERSION, minor_version=CONFIG_MINOR_VERSION)
                _LOGGER.debug(f"async_migrate_entry(): Migration to configuration version {config_entry.version}.{config_entry.minor_version} successful")
            elif a_config_region in LEGACY_REGION_KEYS:
                # _LOGGER.info(f"async_migrate_entry(): LEGACY_REGION entry found '{a_config_region}' will not migrate config entry")
                # we will ignore 'legacy' region keys during migration [and keep them as they are]
                pass
            else:
                _LOGGER.warning(f"async_migrate_entry(): Incompatible config_entry found - this configuration should be removed from your HA - will not migrate {config_entry}")

    # ensure that all our 'unique_id's are lower-case!
    save_config_entry = config_entry.version == 2 and config_entry.minor_version == 0
    if save_config_entry or config_entry.version == 1:
        if save_config_entry:
            _LOGGER.info(f"async_migrate_entry(): Migrating configuration from version {config_entry.version}.{config_entry.minor_version}")

        registry = er.async_get(hass)
        entities = er.async_entries_for_config_entry(registry, config_entry.entry_id)

        for entity in entities:
            # 'entity' is an instance of RegistryEntry
            if entity.unique_id != entity.unique_id.lower():
                new_unique_id = entity.unique_id.lower()
                _LOGGER.info(f"Entity ID: {entity.entity_id}, Unique ID: {entity.unique_id} updated!")
                for already_existing_entity in entities:
                    if already_existing_entity.unique_id == new_unique_id:
                        _LOGGER.info(f"Entity ID: {entity.entity_id}, Unique ID: {new_unique_id} already exists! - Will PURGE previous {already_existing_entity.entity_id}")
                        registry.async_remove(already_existing_entity.entity_id)

                registry.async_update_entity(entity.entity_id, new_unique_id=new_unique_id)

        if save_config_entry:
            hass.config_entries.async_update_entry(config_entry, version=CONFIG_VERSION, minor_version=CONFIG_MINOR_VERSION)
            _LOGGER.info(f"async_migrate_entry(): Migration to configuration version {config_entry.version}.{config_entry.minor_version} successful")

    return True

async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry):
    """Set up FordPass from a config entry."""
    if CONF_IS_SUPPORTED not in config_entry.data:
        a_config_region = config_entry.data.get(CONF_REGION, HA_UNDEFINED)
        if a_config_region in REGIONS_STRICT:
            _LOGGER.warning(f"async_setup_entry(): config_entry.data '{CONF_IS_SUPPORTED}' not specified in configuration entry {config_entry} - but {a_config_region} is a supported region?!")

        elif a_config_region in LEGACY_REGION_KEYS:
            # we must/want check, if there are other config_entries with the same VIN but with a NONE LEGACY region-key
            # if this is the case, we are going to ignore this LEGACY_REGION key
            this_config_entry_vin = config_entry.data.get(CONF_VIN, None)
            if this_config_entry_vin is not None:
                for entry in hass.config_entries.async_entries(DOMAIN):
                    if entry.entry_id != config_entry.entry_id:
                        if CONF_IS_SUPPORTED in entry.data:
                            other_config_entry_vin = entry.data[CONF_VIN]
                            if other_config_entry_vin.lower() == this_config_entry_vin.lower():
                                _LOGGER.warning(f"async_setup_entry(): current configuration contains a LEGACY region-key: {a_config_region} -> Remove this configuration entry {config_entry} since there is another valid config-entry with the same VIN.")
                                raise ConfigEntryNotReady(f"The configuration entry contains a LEGACY region-key: {a_config_region} and another entry exist for this VIN {this_config_entry_vin}. -> Remove this configuration entry, since it is obsolete.")

            # if we reach this point in the code, then this is a LEGACY region-key, but we don't find any other
            # config entry that have this vin too - so we can/should use this configuration entry
            _LOGGER.info(f"async_setup_entry(): current configuration contains LEGACY region-key: {a_config_region} -> please create a new ha-config entry to avoid this message in the future! See https://github.com/marq24/ha-fordpass/discussions/144 for further details.")

        else:
            _LOGGER.warning(f"async_setup_entry(): current configuration contains UNKNOWN region-key: {a_config_region} -> Remove this configuration entry {config_entry} and setup this integration again for your vehicle.")
            raise ConfigEntryNotReady(f"The configuration entry is NOT SUPPORTED by this Integration. -> Remove this configuration entry and setup this integration again for your vehicle.")

    if DOMAIN not in hass.data:
        the_integration = await async_get_integration(hass, DOMAIN)
        intg_version = the_integration.version if the_integration is not None else "UNKNOWN"
        _LOGGER.info(STARTUP_MESSAGE % intg_version)
        hass.data.setdefault(DOMAIN, {"manifest_version": intg_version})

    user = config_entry.data[CONF_USERNAME]
    vin = config_entry.data[CONF_VIN]
    if UPDATE_INTERVAL in config_entry.options:
        update_interval_as_int = config_entry.options[UPDATE_INTERVAL]
    else:
        update_interval_as_int = UPDATE_INTERVAL_DEFAULT
    _LOGGER.debug(f"[@{vin}] Update interval: {update_interval_as_int}")

    for config_entry_key, config_entry_data in config_entry.data.items():
        _LOGGER.debug(f"[@{vin}] config_entry.data: {config_entry_key}={config_entry_data}")

    if CONF_REGION in config_entry.data.keys():
        _LOGGER.debug(f"[@{vin}] Region: {config_entry.data[CONF_REGION]}")
        region_key = config_entry.data[CONF_REGION]
    else:
        _LOGGER.debug(f"[@{vin}] cant get region for key: {CONF_REGION} in {config_entry.data.keys()} using default: '{DEFAULT_REGION_FORD}'")
        region_key = DEFAULT_REGION_FORD

    coordinator = FordPassDataUpdateCoordinator(hass, config_entry, user, vin, region_key, update_interval_as_int=update_interval_as_int, save_token=True)
    await coordinator.bridge._rename_token_file_if_needed(user)

    # ok starting the init sequence...
    lang = hass.config.language.lower()
    if lang in TRANSLATIONS:
        lang_map = TRANSLATIONS[lang]
    else:
        lang_map = TRANSLATIONS["en"]

    user_garage_data = await coordinator.bridge.update_users_garage_info()
    if user_garage_data is None or len(user_garage_data) == 0:
        _LOGGER.warning(f"Could not get any garage data for user: {user}/{region_key} - so we can't continue with the init sequence")
        await coordinator._check_for_reauth()
        raise ConfigEntryNotReady(get_trans_value(lang_map, "coord_null_data"))

    # We have successfully requested the garage data for the user (with all available vehicles)
    vehicle_is_active = False
    user_authorized = False
    user_auth_status = "unknown-user-auth-status"
    for a_vehicle in user_garage_data:
        if vin == a_vehicle.get("vin", "vin-unknown"):
            _LOGGER.debug(f"Found the vehicle with VIN: {vin} in the initial requested garage data - so let's continue with the init sequence")
            vehicle_is_active = True
            user_auth_status = a_vehicle.get("userAuthStatus", "unknown")
            user_authorized = "AUTHORIZED" == user_auth_status.strip().upper()
            if not user_authorized:
                _LOGGER.warning(f"User is not marked as 'Authorized' -> 'userAuthStatus' is '{user_auth_status}'")
            break

    if not vehicle_is_active:
        raise ConfigEntryNotReady(get_trans_value(lang_map, "coord_no_vehicle_data"))

    if not user_authorized:
        raise ConfigEntryNotReady(f"{get_trans_value(lang_map, "coord_user_not_authorized")} {user_auth_status}")

    # so VIN is still available in our initial garage data... so we should start the websocket connection...
    # and once that is established, we do the rest!
    try:
        if not await coordinator.start_websocket_and_wait_for_first_data(is_integration_init=True):
            _LOGGER.warning(f"The coordinator.start_websocket_and_wait_for_first_data() as returned FALSE")
            raise ConfigEntryNotReady(get_trans_value(lang_map, "coord_no_vehicle_data"))

    except BaseException as exc:
        _LOGGER.error(f"Error starting websocket connection: {type(exc).__name__} - {exc}")
        raise ConfigEntryNotReady(get_trans_value(lang_map, "websocket_start_failed"))

    # init our vehicle and the supported features...
    await coordinator.read_config_on_startup(hass)

    # start the websocket watchdog...
    if hass.state is CoreState.running:
        await coordinator.start_watchdog()
    else:
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, coordinator.start_watchdog)

    if not config_entry.options:
        await async_update_options(hass, config_entry)

    hass.data[DOMAIN][config_entry.entry_id] = {
        COORDINATOR_KEY: coordinator
    }

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    # SERVICES from here...
    # simple service implementations (might be moved to separate service.py)
    async def async_legacy_refresh_status_service(call: ServiceCall):
        # this actually should not be called - this will put your
        # Fordpass account at risk to be (temporary) locked by Ford
        _LOGGER.debug(f"Running Service 'legacy_refresh_status'")
        force_val = False
        coord_data = coordinator.data
        if coord_data:
            ignition_val = Tag.IGNITION_STATUS.get_state(coord_data)
            if ignition_val:
                if str(ignition_val).lower() == "on":
                    _LOGGER.debug(f"[@{coordinator.vli}] async_legacy_refresh_status_service(): ignoring possible ratelimit, since 'ignitionStatus' is '{ignition_val}'")
                    force_val = True

        status = await coordinator.bridge.request_update(force=force_val)
        if status:
            _LOGGER.debug(f"[@{coordinator.vli}] async_legacy_refresh_status_service(): Refresh request processed - now sleep for 30 seconds... before proceeding")
            await asyncio.sleep(30)
            _LOGGER.warning(f"[@{coordinator.vli}] You called the Service legacy_refresh_status: This service should not be called, since it's might result in a (temporary) lock of your used Ford/Lincoln account - You have been warned!")
            state_data = await coordinator.bridge.req_status_deprecated_to_not_use(do_as_post=False, show_warning=False)
            if state_data is not None and isinstance(state_data, dict):
                updates_keys = []
                for a_key in coordinator.bridge._data_container.keys():
                    if a_key in state_data and state_data[a_key] is not None:
                        updates_keys.append(a_key)
                        coordinator.bridge._data_container[a_key] = state_data[a_key]

                if len(updates_keys) > 0:
                    _LOGGER.debug(f"[@{coordinator.vli}] async_legacy_refresh_status_service(): new data was fetched via req_status (that should no longer be used) updated keys: {updates_keys}")
                    # finally trigger the update in the data coordinator...
                    coordinator.bridge._ws_notify_for_new_data()

    async def async_refresh_status_service(call: ServiceCall):
        _LOGGER.debug(f"Running Service 'refresh_status'")
        force_val = False
        coord_data = coordinator.data
        if coord_data:
            ignition_val = Tag.IGNITION_STATUS.get_state(coord_data)
            if ignition_val:
                if str(ignition_val).lower() == "on":
                    _LOGGER.debug(f"[@{coordinator.vli}] async_refresh_status_service(): ignoring possible ratelimit, since 'ignitionStatus' is '{ignition_val}'")
                    force_val = True

        status = await coordinator.bridge.request_update(force=force_val)
        if isinstance(status, int):
            if status == 401:
                _LOGGER.debug(f"[@{coordinator.vli}] async_refresh_status_service(): Invalid VIN?! (status 401)")
            elif status in [200, 201, 202]:
                _LOGGER.debug(f"[@{coordinator.vli}] async_refresh_status_service(): Refresh sent")
        elif isinstance(status, bool):
            if status:
                _LOGGER.debug(f"[@{coordinator.vli}] async_refresh_status_service(): Refresh sent")
            else:
                _LOGGER.debug(f"[@{coordinator.vli}] async_refresh_status_service(): FAILED")

        # when we send a UPDATE request to the vehicle, THEN all new data is already
        # provided via the command_handler! - no need to FORCE a manual update
        # afterward!
        #await asyncio.sleep(10)
        #await coordinator.force_async_update_now()

    async def async_clear_tokens_service(call: ServiceCall):
        #await hass.async_add_executor_job(service_clear_tokens, hass, call, coordinator)
        """Clear the token file in config directory, only use in emergency"""
        _LOGGER.debug(f"Running Service 'clear_tokens'")
        coordinator.bridge.clear_token()
        await asyncio.sleep(5)
        await coordinator.force_async_update_now()

    async def poll_api_service(call: ServiceCall):
        await coordinator.force_async_update_now()

    async def handle_reload_service(call: ServiceCall):
        """Handle reload service call."""
        _LOGGER.debug(f"Reloading Integration")

        current_entries = hass.config_entries.async_entries(DOMAIN)
        reload_tasks = [
            hass.config_entries.async_reload(entry.entry_id)
            for entry in current_entries
        ]

        await asyncio.gather(*reload_tasks)

    async def async_delete_message_service(call: ServiceCall):
        _LOGGER.debug(f"Running Service 'delete_message'")
        msg_id = call.data.get('msgid', None)
        if msg_id is not None:
            try:
                return await FordpassDataHandler.messages_delete_with_id_called_from_service(coordinator, int(msg_id))
            except ValueError:
                _LOGGER.warning(f"async_delete_message_service: provided 'msgid' can not be convert to a number: {type(msg_id).__name__} - {msg_id}")
                return False
        else:
            _LOGGER.warning(f"async_delete_message_service: No 'msgid' was provided!")
            return False

    async def async_update_departure_schedule_service(call: ServiceCall):
        _LOGGER.debug(f"Running Service 'update_departure_schedule'")

        hour = call.data.get("hour", None)
        minute = call.data.get("minute", None)
        precon_temperature = str(call.data.get("precondition_temperature", "OFF")).upper()
        days = call.data.get("schedule_days", [])

        if hour is None or minute is None:
            _LOGGER.warning("async_update_departure_schedule_service(): 'hour' and 'minute' are required")
            return False

        if isinstance(days, str):
            days = [days]
        elif not isinstance(days, list):
            _LOGGER.warning(f"async_update_departure_schedule_service(): invalid 'days' format: {type(days).__name__}")
            return False

        validated_days = []
        for day in days:
            day_name = str(day).upper()
            if day_name in DAYS_MAP:
                validated_days.append(day_name)

        if len(validated_days) == 0:
            _LOGGER.warning("async_update_departure_schedule_service(): No valid days were provided")
            return False

        if precon_temperature not in ["LOW", "MEDIUM", "HIGH", "OFF"]:
            _LOGGER.warning(f"async_update_departure_schedule_service(): invalid precon_temperature '{precon_temperature}' - fallback to OFF")
            precon_temperature = "OFF"

        try:
            await FordpassDataHandler.update_departure_schedule(coordinator.data, coordinator.bridge,
                validated_days, int(hour), int(minute), precon_temperature
            )
        except ValueError:
            _LOGGER.warning(f"async_update_departure_schedule_service(): invalid hour/minute values: hour={hour}, minute={minute}")
            return False

        #await asyncio.sleep(2)
        #await coordinator.force_async_update_now()
        return True

    async def async_delete_departure_schedule_by_days_service(call: ServiceCall):
        _LOGGER.debug(f"Running Service 'delete_departure_schedule_by_days'")

        days = call.data.get("schedule_days", [])
        if isinstance(days, str):
            days = [days]
        elif not isinstance(days, list):
            _LOGGER.warning(f"async_delete_departure_schedule_by_days_service(): invalid 'schedule_days' format: {type(days).__name__}")
            return False

        validated_days = []
        for day in days:
            day_name = str(day).upper()
            if day_name in DAYS_MAP:
                validated_days.append(day_name)

        if len(validated_days) == 0:
            _LOGGER.warning("async_delete_departure_schedule_by_days_service(): No valid days were provided")
            return False

        try:
            await FordpassDataHandler.delete_departure_schedule_by_days(coordinator.data, coordinator.bridge,
                validated_days
            )
        except ValueError:
            _LOGGER.warning(f"async_delete_departure_schedule_by_days_service(): invalid values: validated_days={validated_days}")
            return False

        return True

    async def async_delete_departure_schedule_by_ids_service(call: ServiceCall):
        _LOGGER.debug(f"Running Service 'delete_departure_schedule_by_ids'")

        raw_ids = call.data.get("schedule_ids", [])
        if isinstance(raw_ids, int):
            schedule_ids = [raw_ids]
        elif isinstance(raw_ids, str):
            parts = [p.strip() for p in raw_ids.split(",") if p.strip()]
            try:
                schedule_ids = [int(p) for p in parts]
            except ValueError:
                _LOGGER.warning(f"async_delete_departure_schedule_by_ids_service(): invalid 'schedule_ids' string: {raw_ids}")
                return False
        elif isinstance(raw_ids, list):
            schedule_ids = []
            for value in raw_ids:
                try:
                    schedule_ids.append(int(value))
                except (TypeError, ValueError):
                    _LOGGER.warning(f"async_delete_departure_schedule_by_ids_service(): invalid schedule id value: {value}")
                    return False
        else:
            _LOGGER.warning(f"async_delete_departure_schedule_by_ids_service(): invalid 'schedule_ids' format: {type(raw_ids).__name__}")
            return False

        if len(schedule_ids) == 0:
            _LOGGER.warning("async_delete_departure_schedule_by_ids_service(): No schedule IDs were provided")
            return False

        try:
            await FordpassDataHandler.delete_departure_schedule_by_schedule_ids(coordinator.data, coordinator.bridge,
                schedule_ids
            )
        except ValueError:
            _LOGGER.warning(f"async_delete_departure_schedule_by_ids_service(): invalid values: schedule_ids={schedule_ids}")
            return False

        return True

    hass.services.async_register(DOMAIN, "refresh_status_dont_use", async_legacy_refresh_status_service)
    hass.services.async_register(DOMAIN, "refresh_status", async_refresh_status_service)
    hass.services.async_register(DOMAIN, "clear_tokens", async_clear_tokens_service)
    hass.services.async_register(DOMAIN, "poll_api", poll_api_service)
    hass.services.async_register(DOMAIN, "reload", handle_reload_service)
    hass.services.async_register(DOMAIN, "delete_message", async_delete_message_service)
    if coordinator.tag_supported_by_vehicle(Tag.DEPARTURE_SCHEDULES):
        hass.services.async_register(DOMAIN, "update_departure_schedule", async_update_departure_schedule_service)
        hass.services.async_register(DOMAIN, "delete_departure_schedule_by_days", async_delete_departure_schedule_by_days_service)
        hass.services.async_register(DOMAIN, "delete_departure_schedule_by_ids", async_delete_departure_schedule_by_ids_service)
    else:
        _LOGGER.debug(f"{coordinator.vli}Service 'departure_schedule services' will NOT be registered since this vehicle does not support departure schedules")

    _LOGGER.info(f"{coordinator.vli}async_setup_entry(): integration setup complete for {config_entry.entry_id}")
    return True


# def check_for_deprecated_region_keys(region_key):
#     if region_key in LEGACY_REGION_KEYS:
#         _LOGGER.info(f"current configuration contains LEGACY region-key: {region_key} -> please create a new ha-config entry to avoid this message in the future!")
#     return region_key


async def async_update_options(hass, config_entry):
    """Update options entries on change"""
    _LOGGER.debug(f"async_update_options(): called for entry: {config_entry.entry_id}")
    options = {
        CONF_PRESSURE_UNIT: config_entry.data.get(CONF_PRESSURE_UNIT, DEFAULT_PRESSURE_UNIT),
    }
    hass.config_entries.async_update_entry(config_entry, options=options)


async def async_unload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    _LOGGER.debug(f"async_unload_entry(): called for entry: {config_entry.entry_id}")
    unload_ok = await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS)

    if unload_ok:
        if DOMAIN in hass.data and config_entry.entry_id in hass.data[DOMAIN]:
            coordinator = hass.data[DOMAIN][config_entry.entry_id][COORDINATOR_KEY]
            coordinator.stop_watchdog()
            await coordinator.clear_data()
            coordinator.detach_http_session()

            hass.data[DOMAIN].pop(config_entry.entry_id)
            if coordinator.tag_supported_by_vehicle(Tag.DEPARTURE_SCHEDULES):
                hass.services.async_remove(DOMAIN, "update_departure_schedule")
                hass.services.async_remove(DOMAIN, "delete_departure_schedule_by_days")
                hass.services.async_remove(DOMAIN, "delete_departure_schedule_by_ids")

        hass.services.async_remove(DOMAIN, "refresh_status_dont_use")
        hass.services.async_remove(DOMAIN, "refresh_status")
        hass.services.async_remove(DOMAIN, "clear_tokens")
        hass.services.async_remove(DOMAIN, "poll_api")
        hass.services.async_remove(DOMAIN, "reload")
        hass.services.async_remove(DOMAIN, "delete_message")

    return unload_ok


async def async_remove_config_entry_device(hass: HomeAssistant, config_entry: ConfigEntry, device_entry: DeviceEntry) -> bool:
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    # Only handle devices belonging to this integration/config entry
    if hasattr(device_entry, "config_entry_id") and config_entry.entry_id != device_entry.config_entry_id:
        return False

    if not any(identifier[0] == DOMAIN for identifier in device_entry.identifiers):
        return False

    # Allow removing dynamic child devices like vehicles/loadpoints.
    return coordinator is not None


_session_cache = {}
#_sync_lock = threading.Lock()

@staticmethod
def get_none_closed_cached_session(hass: HomeAssistant, vin:str, vli:str) -> aiohttp.ClientSession:
    """Get a ~~cached~~ aiohttp session for the user & region."""

    # 2025-06-12 for now we do not cache anything for a new vehicle... if we start to share a client session
    # across multiple vehicles (= multiple instances of this integration), then WE MUST also sync the token's!
    # When we share tokens, we must synchonize the refresh tokens and share them across multiple vehicles.
    _LOGGER.debug(f"{vli}Create new aiohttp.ClientSession for vin: {vin}")
    return async_create_clientsession(hass)

    # global _session_cache
    # a_key = f"{user}µ@µ{region_key}"
    # with _sync_lock:
    #     if a_key not in _session_cache or _session_cache[a_key].closed:
    #         _LOGGER.debug(f"{vli}Create new aiohttp.ClientSession for user: {user}, region: {region_key}")
    #         _session_cache[a_key] = async_create_clientsession(hass)
    #     else:
    #         _LOGGER.debug(f"{vli}Using cached aiohttp.ClientSession (so we share cookies) for user: {user}, region: {region_key}")
    # return _session_cache[a_key]


class FordPassDataUpdateCoordinator(DataUpdateCoordinator):
    """DataUpdateCoordinator to handle fetching new data about the vehicle."""
    _http_session: aiohttp.ClientSession | None = None
    _integration_start: float | None = None

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry,
                 user, vin, region_key, update_interval_as_int:int, save_token=False):
        """Initialize the coordinator and set up the Vehicle object."""
        self._config_entry = config_entry
        self._vin = vin
        self.vli = f"[@{self._vin}] "

        lang = hass.config.language.lower()
        if lang in TRANSLATIONS:
            self.lang_map = TRANSLATIONS[lang]
        else:
            self.lang_map = TRANSLATIONS["en"]

        self._http_session = get_none_closed_cached_session(hass, vin, self.vli)
        self.bridge = ConnectedFordPassVehicle(self._http_session, user,
                                               vin, region_key, coordinator=self, storage_path=Path(hass.config.config_dir).joinpath(STORAGE_DIR),
                                               local_logging=config_entry.options.get(CONF_LOG_TO_FILESYSTEM, False))

        self._available = True
        self._reauth_requested = False
        self._is_brand_lincoln = region_key in REGION_OPTIONS_LINCOLN
        self._engine_type = None
        self._number_of_lighting_zones = 0

        # feature support flags for the "RCC" (Remote Climate Control) features
        self._force_REMOTE_CLIMATE_CONTROL = config_entry.options.get(CONF_FORCE_REMOTE_CLIMATE_CONTROL, False)
        self._supports_REMOTE_CLIMATE_CONTROL = None
        self._supports_HEATED_STEERING_WHEEL = None
        self._supports_HEATED_HEATED_SEAT_MODE = None

        # vehicle feature support flags (None = unknown, True = supported, False = not supported)
        # self._supports_GUARD_MODE = None
        # self._supports_REMOTE_LOCK = None
        # self._supports_REMOTE_START = None
        # self._supports_TRAILER_LIGHT_CHECK = None
        # self._supports_DEPARTURE_TIMES = None
        # self._supports_ZONE_LIGHTING = None
        # self._supports_PRO_POWER = None
        # self._supports_ALARM = None
        # self._supports_GEARLEVERPOSITION = None
        # self._supports_AUTO_UPDATES = None
        # self._supports_HAF = None
        feature_tags = {
            "GUARD_MODE": [Tag.GUARD_MODE],
            "REMOTE_LOCK": [Tag.DOOR_LOCK, Tag.DOOR_UNLOCK],
            "REMOTE_START": [
                Tag.REMOTE_START_STATUS,
                Tag.REMOTE_START_COUNTDOWN,
                Tag.REMOTE_START,
                Tag.EXTEND_REMOTE_START,
            ],
            "TRAILER_LIGHT_CHECK": [
                Tag.TRAILER_LIGHT_CHECK,
                Tag.TRAILER_LIGHT_CHECK_ON,
                Tag.TRAILER_LIGHT_CHECK_OFF,
            ],
            "DEPARTURE_TIMES": [Tag.DEPARTURE_TIMES, Tag.DEPARTURE_SCHEDULES],
            "ZONE_LIGHTING": [Tag.ZONE_LIGHTING],
            "PRO_POWER": [
                Tag.PRO_POWER,
                Tag.PRO_POWER_BED_OUTLET_A,
                Tag.PRO_POWER_BED_OUTLET_B,
                Tag.PRO_POWER_CABIN_FRUNK_OUTLETS,
                Tag.PRO_POWER_REFRESH,
            ],
            "WALLBOX": [
                Tag.WALLBOX_STATUS,
                Tag.WALLBOX_AVAILABILITY,
                Tag.WALLBOX_MAX_CHARGE_RATE,
                Tag.WALLBOX_REFRESH,
                Tag.WALLBOX_RESET,
            ],
            "ALARM": [Tag.ALARM],
            "GEARLEVERPOSITION": [Tag.GEARLEVERPOSITION],
            "AUTO_UPDATES": [Tag.AUTO_UPDATES],
            "HAF": [Tag.HAF_SHORT, Tag.HAF_DEFAULT, Tag.HAF_LONG],
        }
        self.FEATURE_SUPPORT_MAP = {}
        for feature, tags in feature_tags.items():
            attr = f"_supports_{feature}"
            # creating the 'self._supports_<feature>' attributes dynamically and set them to None (unknown)
            setattr(self, attr, None)
            self.FEATURE_SUPPORT_MAP.update(dict.fromkeys(tags, attr))

        self._skip_DATA_EXIST_CHECK = config_entry.options.get(CONF_OVERWRITE_DATA_EXIST_CHECK, False)
        #self._last_ENERGY_TRANSFER_LOG_ENTRY_ID = None

        # we need to make a clone of the unit system, so that we can change the pressure unit (for our tire types)
        self.units:UnitSystem = hass.config.units
        if CONF_PRESSURE_UNIT in config_entry.options:
            user_pressure_unit = config_entry.options.get(CONF_PRESSURE_UNIT, None)
            if user_pressure_unit is not None and user_pressure_unit in PRESSURE_UNITS:
                local_pressure_unit = UnitOfPressure.KPA
                if user_pressure_unit == "PSI":
                    local_pressure_unit = UnitOfPressure.PSI
                elif user_pressure_unit == "BAR":
                    local_pressure_unit = UnitOfPressure.BAR
                elif user_pressure_unit == "RAW":
                    # INH2O is our "raw" format for pressure...
                    local_pressure_unit = UnitOfPressure.INH2O

                orig = hass.config.units
                self.units = UnitSystem(
                    f"{orig._name}_fordpass",
                    accumulated_precipitation=orig.accumulated_precipitation_unit,
                    area=orig.area_unit,
                    conversions=orig._conversions,
                    length=orig.length_unit,
                    mass=orig.mass_unit,
                    pressure=local_pressure_unit,
                    temperature=orig.temperature_unit,
                    volume=orig.volume_unit,
                    wind_speed=orig.wind_speed_unit,
                )

        self._watchdog = None
        self._a_task = None
        self._ws_restart_lock = asyncio.Lock()

        # the time that the ws_new_data_arrived_notification will between two notifications (to avoid flooding the
        # data coordinator with new data) - this was an attemp to reduce the load of my ha system... turned out
        # that 250.000 DeviceTracker entities will kill your HA - BUT ONLY when you access the frontend via an chrome
        # based browser... Safari (on iOS rockst that) and Firefox can handle that also quite well... only "high end"
        # Chromium engine is not able to handle the js stuff - thanks for NOTHING Google!
        self._ws_data_update_notify_interval_in_seconds = 1

        # I think this is no longer in use...
        self._integration_start = time.time()

        # the 'first' time the asyc_update_data report that there is no WebSocket connection... so if this happens
        # for a longer period of time (10 x update interval), we will raise an `UpdateFailed` exception
        self._first_time_async_update_data_run_into_ws_connected_is_false = None

        # when we support wallbox controls, then this dic contains a wallbox information object
        # this object needs to be built during the init phase of the integrazion...
        self.wallboxes = {}

        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=update_interval_as_int))

    def create_conf_entry_bg_task(self, coro, name=None):
        return self._config_entry.async_create_background_task(self.hass, coro, name)

    async def clear_data(self):
        _LOGGER.debug(f"{self.vli}clear_data called...")
        self._check_for_ws_task_and_cancel_if_running()
        self.bridge.clear_data()
        self.data.clear()

    def detach_http_session(self):
        if self._http_session is not None:
            # try:
            #     await self._http_session.close()
            # except BaseException as ex:
            #     pass
            #
            try:
                self._http_session.detach()
            except BaseException as exc:
                pass

    def get_new_client_session(self, vin: str) -> aiohttp.ClientSession:
        """Get a new aiohttp ClientSession for the vehicle."""
        if self.hass is None:
            raise ValueError(f"{self.vli}Home Assistant instance is not available")

        # if there exist any previous _http_session - we will detach from it...
        self.detach_http_session()

        self._http_session = get_none_closed_cached_session(self.hass, vin, self.vli)
        return self._http_session

    async def start_websocket_and_wait_for_first_data(self, is_integration_init:bool):
        # 1. Create an event to signal when the connection is established/ready
        connected_event = TargetedEvent()

        # 2. Pass the event into your background task
        target = self.bridge.ws_connect(
            ready_event=connected_event,
            purge_root_metrics=True,
            init_other_data=is_integration_init
        )
        self._a_task = self._config_entry.async_create_background_task(self.hass, target, "ws_connection")

        # 3. Wait ONLY until the first message is processed (or time out)
        try:
            async with asyncio.timeout(60):  # Protect against hanging forever
                await connected_event.wait()
        except TimeoutError:
            _LOGGER.warning("start_websocket_and_wait_for_first_data(): Connection to websocket timed out after one minute!")
            self._a_task.cancel()
            # ok the attempt to connect to the websocket took longer then 60 seconds...
            # so we return 'False' since this will trigger a "ConfigEntryNotReady"
            return False

        if connected_event.has_errors():
            # if the connected_event has recorded a error, the init failed some sort of
            # so we will return 'False' to trigger a "ConfigEntryNotReady"
            _LOGGER.debug(f"start_websocket_and_wait_for_first_data(): Could NOT established connection to websocket")
            return False

        _LOGGER.debug(f"start_websocket_and_wait_for_first_data(): Connection to websocket established!")
        is_essential_vehicle_data_available = FordpassDataHandler.is_essential_vehicle_data_available(self.data)
        if not is_essential_vehicle_data_available:
            _LOGGER.debug(f"start_websocket_and_wait_for_first_data(): But 'is_essential_vehicle_data_available' is False :-/")
            return False

        _LOGGER.info(f"start_websocket_and_wait_for_first_data(): Essential vehicle data is available after WebSocket connection has been established - that's just so GREAT! Available keys: {list(self.data.keys())} so let's move on...")
        return True

    async def start_watchdog(self, event=None):
        """Start websocket watchdog."""
        await self._async_watchdog_check()
        self._watchdog = async_track_time_interval(
            self.hass,
            self._async_watchdog_check,
            WEBSOCKET_WATCHDOG_INTERVAL,
        )

    def stop_watchdog(self):
        if hasattr(self, "_watchdog") and self._watchdog is not None:
            self._watchdog()

    def _check_for_ws_task_and_cancel_if_running(self):
        if self._a_task is not None and not self._a_task.done():
            _LOGGER.debug(f"{self.vli}Watchdog: websocket connect task is still running - canceling it...")
            try:
                canceled = self._a_task.cancel()
                _LOGGER.debug(f"{self.vli}Watchdog: websocket connect task was CANCELED? {canceled}")
            except BaseException as ex:
                _LOGGER.info(f"{self.vli}Watchdog: websocket connect task cancel failed: {type(ex).__name__} - {ex}")
            self._a_task = None

    async def _check_for_reauth(self):
        if self.bridge.require_reauth:
            self._available = False  # Mark as unavailable
            if not self._reauth_requested:
                self._reauth_requested = True
                _LOGGER.warning(f"{self.vli}_check_for_reauth: VIN {self._vin} requires re-authentication")
                self.hass.add_job(self._config_entry.async_start_reauth, self.hass)

    async def _async_watchdog_check(self, *_):
        """Reconnect the websocket if it fails."""
        await self._check_for_reauth()

        # we need to ensure that we are not currently restarting the websocket (cause of a FORCED data sync)
        async with self._ws_restart_lock:
            if not self.bridge.ws_connected:
                self._check_for_ws_task_and_cancel_if_running()
                _LOGGER.info(f"{self.vli}Watchdog: websocket connect required")
                self._a_task = self._config_entry.async_create_background_task(self.hass, self.bridge.ws_connect(), "ws_connection")
                if self._a_task is not None:
                    _LOGGER.debug(f"{self.vli}Watchdog: task created {self._a_task.get_coro()}")
            else:
                _LOGGER.debug(f"{self.vli}Watchdog: websocket is connected")
                self._available = True
                if not self.bridge.ws_check_last_update():
                    self._check_for_ws_task_and_cancel_if_running()

    def tag_supported_by_vehicle(self, a_tag: Tag) -> bool:
        if a_tag in FUEL_OR_PEV_ONLY_TAGS:
            return self.supportFuel

        if a_tag in EV_ONLY_TAGS:
            return self.supportPureEvOrPluginEv

        # handling of the remote climate control tags...
        if a_tag in RCC_TAGS:
            ret_val = self._supports_REMOTE_CLIMATE_CONTROL
            if ret_val:
                # not all vehicles do support some of the remote climate control tags, so we need to check
                if a_tag == Tag.RCC_STEERING_WHEEL:
                    ret_val = self._supports_HEATED_STEERING_WHEEL
                elif a_tag in [Tag.RCC_SEAT_FRONT_LEFT, Tag.RCC_SEAT_FRONT_RIGHT, Tag.RCC_SEAT_REAR_LEFT, Tag.RCC_SEAT_REAR_RIGHT]:
                    ret_val = self._supports_HEATED_HEATED_SEAT_MODE != RCC_SEAT_MODE_NONE

            #_LOGGER.error(f"{self.vli}Remote Climate Control support: {ret_val} - {a_tag.name}")
            return ret_val

        # other vehicle (or feature) dependent tags...
        if attr := self.FEATURE_SUPPORT_MAP.get(a_tag):
            return bool(getattr(self, attr, False))

        # if a_tag in [Tag.REMOTE_START_STATUS,
        #              Tag.REMOTE_START_COUNTDOWN,
        #              Tag.REMOTE_START,
        #              Tag.EXTEND_REMOTE_START,
        #              Tag.GUARD_MODE,
        #              Tag.ZONE_LIGHTING,
        #              Tag.PRO_POWER, Tag.PRO_POWER_BED_OUTLET_A, Tag.PRO_POWER_BED_OUTLET_B, Tag.PRO_POWER_CABIN_FRUNK_OUTLETS, Tag.PRO_POWER_REFRESH,
        #              Tag.ALARM,
        #              Tag.DOOR_LOCK,
        #              Tag.DOOR_UNLOCK,
        #              Tag.GEARLEVERPOSITION,
        #              Tag.AUTO_UPDATES,
        #              Tag.DEPARTURE_TIMES, Tag.DEPARTURE_SCHEDULES,
        #              Tag.TRAILER_LIGHT_CHECK, Tag.TRAILER_LIGHT_CHECK_ON, Tag.TRAILER_LIGHT_CHECK_OFF,
        #              Tag.HAF_SHORT, Tag.HAF_DEFAULT, Tag.HAF_LONG]:
        #
        #     # just handling the unpleasant fact that for 'Tag.REMOTE_START_STATUS' and 'Tag.REMOTE_START' we just
        #     # share the same 'support_ATTR_NAME'...
        #     if a_tag == Tag.REMOTE_START_STATUS or a_tag == Tag.REMOTE_START_COUNTDOWN or a_tag == Tag.EXTEND_REMOTE_START:
        #         support_ATTR_NAME = f"_supports_{Tag.REMOTE_START.name}"
        #     elif a_tag in [Tag.HAF_SHORT, Tag.HAF_DEFAULT, Tag.HAF_LONG]:
        #         support_ATTR_NAME = f"_supports_HAF"
        #     elif a_tag in [Tag.DOOR_LOCK, Tag.DOOR_UNLOCK]:
        #         support_ATTR_NAME = f"_supports_REMOTE_LOCK"
        #     elif a_tag in [Tag.TRAILER_LIGHT_CHECK, Tag.TRAILER_LIGHT_CHECK_ON, Tag.TRAILER_LIGHT_CHECK_OFF]:
        #         support_ATTR_NAME = f"_supports_TRAILER_LIGHT_CHECK"
        #     elif a_tag in [Tag.DEPARTURE_TIMES, Tag.DEPARTURE_SCHEDULES]:
        #         support_ATTR_NAME = f"_supports_DEPARTURE_TIMES"
        #     elif a_tag in [Tag.PRO_POWER, Tag.PRO_POWER_BED_OUTLET_A, Tag.PRO_POWER_BED_OUTLET_B, Tag.PRO_POWER_CABIN_FRUNK_OUTLETS, Tag.PRO_POWER_REFRESH]:
        #         support_ATTR_NAME = f"_supports_PRO_POWER"
        #     else:
        #         support_ATTR_NAME = f"_supports_{a_tag.name}"
        #
        #     eval_result = getattr(self, support_ATTR_NAME, None)
        #     return  eval_result is not None and eval_result

        return True

    # async def create_energy_transfer_log_entry(self, a_entry:dict):
    #     _LOGGER.info(f"{self.vli}create_energy_transfer_log_entry called with {a_entry}")
    #     pass

    @property
    def has_ev_soc(self) -> bool:
        return self._engine_type is not None and self._engine_type in ["BEV", "PHEV"]

    @property
    def supportPureEvOrPluginEv(self) -> bool:
        # HEV (non-rechargeable hybrid) has no EV charging/plug data - it only has fuel.
        # So EV-only entities are shown only for BEV and PHEV.
        # 2026/10/20 HEV removed by a user comit/pr (who owns a HEV) - so probably this is
        # the right thing to do
        return self._engine_type is not None and self._engine_type in ["BEV", "PHEV"]

    @property
    def supportFuel(self) -> bool:
        return self._engine_type is not None and self._engine_type not in ["BEV"]

    async def read_config_on_startup(self, hass: HomeAssistant):
        _LOGGER.debug(f"{self.vli}read_config_on_startup...")

        # we are reading here from the global coordinator data object!
        if self.data is not None:
            if ROOT_VEHICLES in self.data:
                the_veh_data = self.data[ROOT_VEHICLES]

                if isinstance(the_veh_data, list):
                    # after API-Change FordPassApp 6.20.0
                    for a_veh_obj in the_veh_data:
                        if self._vin == a_veh_obj.get("vin", "vin-unknown"):
                            tmp_pro = a_veh_obj.get("profile", None)
                            tmp_cap = a_veh_obj.get("capabilities", None)

                            if not tmp_pro or not tmp_cap:
                                _LOGGER.warning(f"{self.vli}No 'profile' or 'capabilities' found in coordinator data - no engineType available! - {a_veh_obj}")
                                continue

                            nn_profile_obj = NonNullDict(tmp_pro)
                            nn_capabilities_obj = NonNullDict(tmp_cap)

                            if "model" in nn_profile_obj:
                                fallback = f"{self._vin}(unknown-model)"
                                self.vli = f"[{nn_profile_obj.none_null_get('model', fallback)}] "

                            if "engineType" in nn_profile_obj:
                                self._engine_type = nn_profile_obj.none_null_get("engineType", "unknown")
                                # yes this check looks a bit paranoid - no clue how I can make this better!
                                if not isinstance(self._engine_type, str) or len(self._engine_type) == 0 or self._engine_type == "unknown":
                                    _LOGGER.warning(f"{self.vli}EngineType COULD NOT BE DETECTED '{self._engine_type}' using 'ICE' AS DEFAULT")
                                    self._engine_type = "ICE"
                                else:
                                    _LOGGER.debug(f"{self.vli}EngineType is: {self._engine_type}")

                            if "numberOfLightingZones" in nn_profile_obj:
                                try:
                                    self._number_of_lighting_zones = int(nn_profile_obj.none_null_get("numberOfLightingZones", "0"))
                                    _LOGGER.debug(f"{self.vli}NumberOfLightingZones is: {self._number_of_lighting_zones}")
                                except BaseException as exc:
                                    _LOGGER.debug(f"{self.vli}NumberOfLightingZones COULD NOT BE DETECTED '{self._number_of_lighting_zones}' using '0' AS DEFAULT - caused by {type(exc).__name__} - {exc}")

                            if "transmissionIndicator" in nn_profile_obj:
                                self._supports_GEARLEVERPOSITION = nn_profile_obj.none_null_get("transmissionIndicator", "Z") == "A"
                                _LOGGER.debug(f"{self.vli}GearLeverPosition support: {self._supports_GEARLEVERPOSITION}")

                            # remote climate control stuff...
                            if self._force_REMOTE_CLIMATE_CONTROL:
                                self._supports_REMOTE_CLIMATE_CONTROL = True
                                _LOGGER.debug(f"{self.vli}RemoteClimateControl FORCED: {self._supports_REMOTE_CLIMATE_CONTROL}")
                            else:
                                # in August 2026 'remoteClimateControl' is only in 'capabilities'
                                if "remoteClimateControl" in nn_capabilities_obj:
                                    self._supports_REMOTE_CLIMATE_CONTROL = self._check_if_veh_capability_supported("remoteClimateControl", nn_capabilities_obj)
                                    _LOGGER.debug(f"{self.vli}RemoteClimateControl support: {self._supports_REMOTE_CLIMATE_CONTROL}")

                                # THIS IS A BLIND GUESS!!!
                                if not self._supports_REMOTE_CLIMATE_CONTROL and "remoteHeatingCooling" in nn_capabilities_obj:
                                    self._supports_REMOTE_CLIMATE_CONTROL = self._check_if_veh_capability_supported("remoteHeatingCooling", nn_capabilities_obj)
                                    _LOGGER.debug(f"{self.vli}RemoteClimateControl/remoteHeatingCooling support: {self._supports_REMOTE_CLIMATE_CONTROL}")

                            #heating stuff...
                            if "heatedSteeringWheel" in nn_profile_obj:
                                self._supports_HEATED_STEERING_WHEEL = nn_profile_obj.none_null_get("heatedSteeringWheel", False)
                                _LOGGER.debug(f"{self.vli}HeatedSteeringWheel support: {self._supports_HEATED_STEERING_WHEEL}")

                            self._supports_HEATED_HEATED_SEAT_MODE = RCC_SEAT_MODE_NONE
                            if "driverHeatedSeat" in nn_profile_obj:
                                # possible values: 'None', 'Heat Only', 'Heat with Vent'
                                heated_seat_value = nn_profile_obj.none_null_get("driverHeatedSeat", "unknown").lower()
                                if heated_seat_value == "heat with vent":
                                    self._supports_HEATED_HEATED_SEAT_MODE = RCC_SEAT_MODE_HEAT_AND_COOL
                                elif "heat" in heated_seat_value:
                                    self._supports_HEATED_HEATED_SEAT_MODE = RCC_SEAT_MODE_HEAT_ONLY
                            _LOGGER.debug(f"{self.vli}DriverHeatedSeat support mode: {self._supports_HEATED_HEATED_SEAT_MODE}")

                            if "vehicleImage" in nn_profile_obj:
                                self._veh_image_url = nn_profile_obj.none_null_get("vehicleImage", None)

                            # ok now the classic 'capabilities'...
                            self._supports_ALARM = Tag.ALARM.get_state(self.data) != MY_UNSUPPORTED
                            self._supports_REMOTE_LOCK = self._check_if_veh_capability_supported("remoteLock", nn_capabilities_obj)
                            self._supports_REMOTE_START = self._check_if_veh_capability_supported("remoteStart", nn_capabilities_obj)
                            self._supports_TRAILER_LIGHT_CHECK = self._check_if_veh_capability_supported("trailerLightCheck", nn_capabilities_obj)
                            self._supports_DEPARTURE_TIMES = self._check_if_veh_capability_supported("departureTimes", nn_capabilities_obj)
                            self._supports_GUARD_MODE = self._check_if_veh_capability_supported("guardMode", nn_capabilities_obj)
                            self._supports_ZONE_LIGHTING = self._check_if_veh_capability_supported("zoneLighting", nn_capabilities_obj) and self._number_of_lighting_zones > 0
                            self._supports_HAF = self._check_if_veh_capability_supported("remotePanicAlarm", nn_capabilities_obj)
                            self._supports_PRO_POWER = self._check_if_veh_capability_supported("proPowerOnBoard", nn_capabilities_obj)

                else:
                    _LOGGER.warning(f"{self.vli}No list object in coordinator '{ROOT_VEHICLES}' data - no engineType available! {self.the_veh_data}")

                # check, if GuardMode is supported
                # [original impl]
                self._supports_GUARD_MODE = FordpassDataHandler.is_guard_mode_supported(self.data)

            else:
                _LOGGER.warning(f"{self.vli}No vehicles data found in coordinator data - no engineType available! {self.data}")

            # other self._supports_* attribues will be checked in 'metrics' data...
            if ROOT_METRICS in self.data:
                self._supports_AUTO_UPDATES = Tag.AUTO_UPDATES.get_state(self.data) != MY_UNSUPPORTED
                _LOGGER.debug(f"{self.vli}AutoUpdates supported: {self._supports_AUTO_UPDATES}")

            # 2026/12/20 bapirex-TODx
            # need to build our internal `wallboxes` dictionary (with all wallboxes we want to support in the
            # integration...
            # wb_obj = FordpassDataHandler.get_wallbox_chargepoints(self.data)
            # self.wallboxes = {"wb_id000001": {"id": "wb_id000001", "name": "a_wb_name", "model": "a_model", ...}}
            self._supports_WALLBOX = len(self.wallboxes) > 0
            _LOGGER.debug(f"{self.vli}Wallbox supported: {self._supports_WALLBOX}")

        else:
            _LOGGER.warning(f"{self.vli}DATA is NONE!!! - {self.data}")

    def _check_if_veh_capability_supported(self, a_capability: str, capabilities: NonNullDict) -> bool:
        """Check if a specific vehicle capability is supported."""
        is_supported = False
        if a_capability in capabilities and capabilities.get(a_capability, None) is not None:
            val = capabilities.none_null_get(a_capability, False)
            if isinstance(val, bool):
                is_supported = val
            elif isinstance(val, str):
                lc_val = val.lower()
                is_supported = any(lc_val == a_check for a_check in ("display", "true", "yes", 'on', '1'))
            elif isinstance(val, (float, int)):
                is_supported = int(val) > 0
            else:
                _LOGGER.info(f"{self.vli}Is '{a_capability}' check failed: '{val}' is not boolean, string or number: {type(val).__name__}")

            _LOGGER.debug(f"{self.vli}Is '{a_capability}' supported?: {is_supported} - {val}")
        else:
            _LOGGER.warning(f"{self.vli}No '{a_capability}' data found for VIN {self._vin} - assuming not supported")

        return is_supported

    async def force_async_update_now(self):
        """This method should be called when the integration wants that the current data of the coordinator will be updated"""

        # 1. ignoring all force update requests in the first 5 minutes after an integration restart...
        delta_since_start = time.time() - self._integration_start
        if delta_since_start < 300:
            _LOGGER.info(f"{self.vli}force_async_update_now(): Ignoring force update request in the first 5 minutes after integration restart - wait for {int(300-delta_since_start)} seconds before retrying.")
            return

        # 2. ignoring all force update requests after a fresh initialized ws_connection!
        delta_since_ws_connect = time.time() - self.bridge.ws_connection_start
        if delta_since_ws_connect < 120:
            _LOGGER.info(f"{self.vli}force_async_update_now(): Ignoring force update request in the first 2 minutes after a fresh ws_connection - wait for {int(120-delta_since_ws_connect)} seconds before retrying.")
            return

        # 3. ok integration restart is at least 5min ago - and the last ws_connection is also older than two minutes...
        # now disconnect the ws()...
        async with self._ws_restart_lock:
            _LOGGER.debug(f"{self.vli}force_async_update_now(): RESTARTING websocket connection (step 1/3) - first end the current connection!")
            self._check_for_ws_task_and_cancel_if_running()

            # before we RECONNECT, we sleep for two seconds...
            await asyncio.sleep(2)

            # finally, restart with our new method!
            _LOGGER.debug(f"{self.vli}force_async_update_now(): RESTARTING websocket connection (step 2/3) - now trying to reconnect")
            if not await self.start_websocket_and_wait_for_first_data(is_integration_init=False):
                _LOGGER.info(f"{self.vli}force_async_update_now(): requested restart of websocket connection FAILED! - we need to rely on the watchdog now!")
            else:
                _LOGGER.debug(f"{self.vli}force_async_update_now(): RESTARTING websocket connection (step 3/3) - new connection established - all good!")

    async def _async_update_data(self):
        """Fetch data from FordPass."""

        # 1. check, if we are healthy...
        if self.bridge.require_reauth:
            self._available = False  # Mark as unavailable
            if not self._reauth_requested:
                self._reauth_requested = True
                _LOGGER.warning(f"{self.vli}_async_update_data(): VIN {self._vin} requires re-authentication")
                self.hass.add_job(self._config_entry.async_start_reauth, self.hass)

            raise UpdateFailed(f"Error VIN: {self._vin} requires re-authentication")

        # 2. the default should be that the websocket is connected...
        if self.bridge.ws_connected:
            self._first_time_async_update_data_run_into_ws_connected_is_false = None
            _LOGGER.debug(f"{self.vli}_async_update_data(): called (but websocket is active - no data will be requested!)")
            return self.bridge._data_container

        # 3. so the websocket is not connected... what can we do here since req_state() endpoint has gone (or better
        #    might not be available in the future) - we can cry like a baby?

        # 3.1 the first thing we do is to check if this 'self.bridge.ws_connected == False' is for the last 10 times
        # the default update_interval triggered...
        now_time = time.time()
        if self._first_time_async_update_data_run_into_ws_connected_is_false is None:
            self._first_time_async_update_data_run_into_ws_connected_is_false = now_time

        if int(now_time - self._first_time_async_update_data_run_into_ws_connected_is_false) > int(self._update_interval_seconds * 10):
            raise UpdateFailed(f"No WebSocket connection was available since '{self._first_time_async_update_data_run_into_ws_connected_is_false}' - we stop return state data!")

        # 3.2. if this is just a "temp" situation, we return 'stale' data... (but let the user know about this)
        if len(self.bridge._data_container) > 0:
            _LOGGER.info(f"{self.vli}_async_update_data(): was called, but there is no WebSocket connection, return probably `stale` data!")
            return self.bridge._data_container
        else:
            _LOGGER.warning(f"{self.vli}_async_update_data():  was called, but there is no WebSocket connection, No data available - return 'None'")
            return None

        # # 3. AS fallback ONLY scenario (websocket is not connected)...
        # should_call_update = True
        # # ignore all manual update requests during the first 5 minutes of the integration start...
        # delta_since_start = time.time() - self._integration_start
        # if delta_since_start < 300:
        #     should_call_update = False
        #     _LOGGER.info(f"{self.vli}_async_update_data(): Update skipped due to integration start phase - {delta_since_start}")
        #
        # if should_call_update:
        #     try:
        #         async with timeout(60):
        #             # I hope the method name is already a hint, that this might not be so smart to call this
        #             # method anylonger...
        #             data = await self.bridge.update_all_manually_this_is_deprecated_and_should_not_be_called()
        #             if data is not None:
        #                 try:
        #                     _LOGGER.debug(f"{self.vli}_async_update_data: total number of items: {len(data[ROOT_METRICS])} metrics, {len(data[ROOT_MESSAGES])} messages, {len(data[ROOT_VEHICLES]['vehicleProfile'])} vehicles for {self._vin}")
        #                 except BaseException:
        #                     pass
        #
        #                 # If data has now been fetched but was previously unavailable, log and reset
        #                 if not self._available:
        #                     _LOGGER.info(f"{self.vli}_async_update_data: Restored connection to FordPass for {self._vin}")
        #                     self._available = True
        #             else:
        #                 if self.bridge is not None and self.bridge._HAS_COM_ERROR:
        #                     _LOGGER.info(f"{self.vli}_async_update_data: 'data' was None for {self._vin} cause of '_HAS_COM_ERROR' (returning OLD data object)")
        #                 else:
        #                     _LOGGER.info(f"{self.vli}_async_update_data: 'data' was None for {self._vin} (returning OLD data object)")
        #                 data = self.data
        #
        #             return data
        #
        #     except asyncio.TimeoutError as timeout_err:
        #         # Mark as unavailable - but let the coordinator deal with the rest...
        #         self._available = False
        #         raise timeout_err
        #
        #     except BaseException as exc:
        #         self._available = False  # Mark as unavailable
        #         _LOGGER.warning(f"{self.vli}_async_update_data(): Error communicating with FordPass for {self._vin} {type(exc).__name__} -> {str(exc)}")
        #         raise UpdateFailed(f"Error communicating with FordPass for {self._vin} cause of {type(exc).__name__}") from exc
        # else:
        #     if len(self.bridge._data_container) > 0:
        #         return self.bridge._data_container
        #     else:
        #         _LOGGER.warning(f"{self.vli}_async_update_data(): No data available - return 'None'")
        #         return None

    async def async_get_vehicle_image_bytes(self, a_url:str=None):
        if a_url:
            return await self.bridge.request_vehicle_image_bytes(a_url)

        # the fallback...
        if self._veh_image_url:
            return await self.bridge.request_vehicle_image_bytes(self._veh_image_url)

    def gen_device_info(self, wb_id:str=None) -> DeviceInfo:
        """Return device information about this device."""
        if wb_id is None:
            ## messages are login/user bound... so we create an own device for the user objects
            #if not self._tag in [Tag.MESSAGES, Tag.MESSAGES_DELETE_LAST, Tag.MESSAGES_DELETE_ALL]:
            model = "unknown"
            if ROOT_VEHICLES in self.data and self.data[ROOT_VEHICLES] is not None:
                vehicles_obj = self.data[ROOT_VEHICLES]
                if isinstance(vehicles_obj, list):
                    for a_vehicle in vehicles_obj:
                        if a_vehicle["vin"] == self._vin:
                            a_profile_obj = a_vehicle.get('profile', {})
                            model = f"{a_profile_obj.get('year', '')} {a_profile_obj.get('model', 'unknown')}"

                elif isinstance(vehicles_obj, dict):
                    if "vehicleProfile" in vehicles_obj and vehicles_obj["vehicleProfile"] is not None:
                        for a_vehicle in vehicles_obj["vehicleProfile"]:
                            if a_vehicle["VIN"] == self._vin:
                                model = f"{a_vehicle['year']} {a_vehicle['model']}"

            return {
                "identifiers": {(DOMAIN, self._vin)},
                "name": f"VIN: {self._vin}",
                "model": f"{model}",
                "manufacturer": MANUFACTURER_LINCOLN if self._is_brand_lincoln else MANUFACTURER_FORD
            }
        elif wb_id in self.wallboxes:
            # a wallbox_device...
            a_wallbox_obj = self.wallboxes[wb_id]
            return {
                "identifiers": {(DOMAIN, self._vin, wb_id)},
                "name": f"Wallbox: {a_wallbox_obj.get("name", "unknown-name")}",
                "model": f"{a_wallbox_obj.get("model", "unknown-model")}",
                "manufacturer": MANUFACTURER_LINCOLN if self._is_brand_lincoln else MANUFACTURER_FORD
            }


class FordPassEntity(CustomFriendlyNameEntity):
    """Defines a base FordPass entity."""
    _attr_has_entity_name = True
    _attr_name_addon = None

    def __init__(self, entity_type:str, a_tag: Tag, coordinator: FordPassDataUpdateCoordinator, description: EntityDescription | None = None):
        super().__init__(coordinator)

        # handling nasty stuff with the unrecorded attributes - we need to combine the default unrecorded attributes
        # of the entity class with the excluded attributes of the tag... and stuff this back into the mangled name
        # of the parent class (Entity) - cause this is where the 'unrecorded_attributes' are checked!
        if a_tag.excluded_attrs is not None and len(a_tag.excluded_attrs) > 0:
            self._unrecorded_attributes  = a_tag.excluded_attrs
            component_defaults = getattr(self, "_entity_component_unrecorded_attributes", frozenset())
            updated_combined = component_defaults | self._unrecorded_attributes
            # Since Entity is the parent class, its mangled name is always "_Entity__combined_unrecorded_attributes"
            setattr(self, "_Entity__combined_unrecorded_attributes", updated_combined)

        """Initialize the entity."""
        # ok setting the internal translation key attr (so we can make use of the translation key in the entity)
        self._attr_translation_key = a_tag.key.lower()
        self.additional_id = None
        if description is not None:
            self.entity_description = description
            # if an 'entity_description' is present and the description has a translation key - we use it!
            if hasattr(description, "translation_key") and description.translation_key is not None:
                self._attr_translation_key = description.translation_key.lower()

            if hasattr(description, "name_addon"):
                self._attr_name_addon = description.name_addon

            if hasattr(description, "wallbox_id"):
                if description.wallbox_id is not None:
                    self.additional_id = description.wallbox_id.lower()
                    self.entity_id = f"{entity_type}.fordpass_{self.coordinator._vin.lower()}_{self.additional_id}_{a_tag.key}".lower()

        self.coordinator: FordPassDataUpdateCoordinator = coordinator
        if self.additional_id is None:
            self.entity_id = f"{entity_type}.fordpass_{self.coordinator._vin.lower()}_{a_tag.key}".lower()
        self._tag = a_tag

    def _name_internal(self, device_class_name: str | None, platform_translations: dict[str, Any], ) -> str | None:
        tmp = super()._name_internal(device_class_name, platform_translations)
        if self._attr_name_addon is not None:
            return f"{self._attr_name_addon} {tmp}"
        else:
            return tmp

    @property
    def device_id(self):
        if self.additional_id is None:
            return f"fordpass_did_{self.coordinator._vin.lower()}"
        else:
            return f"fordpass_did_{self.coordinator._vin.lower()}_{self.additional_id}"

    @property
    def unique_id(self):
        """Return the unique ID of the entity."""
        if self.additional_id is None:
            return f"fordpass_uid_{self.coordinator._vin}_{self._tag.key}".lower()
        else:
            return f"fordpass_uid_{self.coordinator._vin}_{self.additional_id}_{self._tag.key}".lower()

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information about this device."""
        return self.coordinator.gen_device_info(self.additional_id)

    def _friendly_name_internal(self) -> str | None:
        """Return the friendly name.
        If has_entity_name is False, this returns self.name
        If has_entity_name is True, this returns device.name + self.name
        """
        name = self.name
        if name is HA_UNDEFINED:
            name = None

        if not self.has_entity_name or not (device_entry := self.device_entry):
            return name

        device_name = device_entry.name_by_user or device_entry.name
        if name is None:
            if hasattr(self, 'use_device_name') and self.use_device_name:
                return device_name
            else:
                _LOGGER.warning(f"Missing attribute 'use_device_name' for {self._tag.key}")
                return self._tag.key

        # check if there is a user specified entity name (overwritten)
        if registry_entry := self.registry_entry:
            if registry_entry.has_entity_name and registry_entry.name is not None:
                name = registry_entry.name

        return name

    @property
    def icon(self):
        """Return the icon."""
        try:
            if self._tag == Tag.SOC and self.coordinator.has_ev_soc:
                soc_value = FordpassDataHandler.get_soc_state(self.coordinator.data)
                charge_display_status = FordpassDataHandler.get_value_for_metrics_key(self.coordinator.data, "xevBatteryChargeDisplayStatus")
                return icon_for_battery_level(battery_level=soc_value, charging=charge_display_status.upper() == "IN_PROGRESS")
        except BaseException as exc:
            _LOGGER.debug(f"Error retrieving icon for {self._tag.key}: {exc}")

        return super().icon