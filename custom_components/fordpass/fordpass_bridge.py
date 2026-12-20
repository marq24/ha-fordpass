"""Fordpass API Library"""
import asyncio
import json
import logging
import os
import random
import tempfile
import time
import traceback
import base64
import hashlib
import uuid
from asyncio import CancelledError
from datetime import datetime, timezone
from numbers import Number
from pathlib import Path
from enum import Enum
from typing import Final, Iterable, Any
from urllib.parse import urlparse, parse_qs

import aiohttp
from aiohttp import ClientConnectionError, ContentTypeError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import DOMAIN
from .const import (
    OAUTH_ID,
    CLIENT_ID,
    REGIONS
)
from .const_shared import (
    ZONE_LIGHTS_VALUE_OFF,
    REMOTE_START_STATE_ACTIVE,
    REMOTE_START_STATE_INACTIVE,
    REMOTE_START_EXPIREDATE,
    HONK_AND_FLASH,
)
from .fordpass_handler import (
    ROOT_STATES,
    ROOT_EVENTS,
    ROOT_METRICS,
    ROOT_MESSAGES,
    ROOT_VEHICLES,
    ROOT_REMOTE_CLIMATE_CONTROL,
    ROOT_PREFERRED_CHARGE_TIMES,
    ROOT_ENERGY_TRANSFER_STATUS,
    ROOT_ENERGY_TRANSFER_LOGS,
    ROOT_PLUG_AND_CHARGE,
    ROOT_OTA_RELEASE_NOTES,
    ROOT_WALLBOX,
    ROOT_UPDTIME
)

_LOGGER = logging.getLogger(__name__)

INTEGRATION_INIT: Final = "INTG_INIT"

# FordPass app 6.20.0+ (verified again in 6.27.0) sends "okhttp/5.3.2" -
# keep the User-Agent aligned with the current app fingerprint
defaultHeadersDec2026 = {
    "Accept-Encoding": "gzip",
    "Connection": "keep-alive",
    "User-Agent": "okhttp/5.3.2",
}

apiHeaders = {
    **defaultHeadersDec2026,
    "Content-Type": "application/json",
}

loginHeadersDec2026 = {
    "Accept-Encoding": "gzip",
    "Connection": "keep-alive",
    "Content-Type": "application/x-www-form-urlencoded",
    "User-Agent": "okhttp/5.3.2",
}

MAX_401_RESPONSE_COUNT: Final = 10
LOG_DATA: Final = False

AUTONOMIC_URL: Final = "https://api.autonomic.ai/v1"
AUTONOMIC_BETA_URL: Final = "https://api.autonomic.ai/v1beta"
AUTONOMIC_WS_URL: Final = "wss://api.autonomic.ai/v1beta"
AUTONOMIC_ACCOUNT_URL: Final = "https://accounts.autonomic.ai/v1"

#FORD_LOGIN_URL: Final = "https://login.ford.com"
FORD_FOUNDATIONAL_API: Final = "https://api.foundational.ford.com/api"
FORD_VEHICLE_API: Final = "https://api.vehicle.ford.com/api"
FORD_WALLBOX_API: Final = f"{FORD_VEHICLE_API}/wallbox/v1"
ERROR: Final = "ERROR"

START_CHARGE_KEY:Final      = "START_CHARGE"
CANCEL_CHARGE_KEY:Final     = "CANCEL_CHARGE"
PAUSE_CHARGE_KEY:Final      = "PAUSE_CHARGE"
SET_CHARGE_TARGET_KEY:Final = "SET_CHARGE_TARGET"

FORD_COMMAND_URL_TEMPLATES: Final = {
    # Templates with {vin} placeholder
    START_CHARGE_KEY:       "electrification/experiences/v1/vehicles/{url_param}/global-charge-command/START",
    CANCEL_CHARGE_KEY:      "electrification/experiences/v1/vehicles/{url_param}/global-charge-command/CANCEL",
    PAUSE_CHARGE_KEY:       "electrification/experiences/v1/vehicles/{url_param}/global-charge-command/PAUSE",
    SET_CHARGE_TARGET_KEY:  "electrification/experiences/v2/vehicles/preferred-charge-times/locations/{url_param}",
}
FORD_COMMAND_MAP: Final ={
    # the code will always add 'Command' at the end!
    START_CHARGE_KEY:       "startGlobalCharge",
    CANCEL_CHARGE_KEY:      "cancelGlobalCharge",
    PAUSE_CHARGE_KEY:       "pauseGlobalCharge",
    SET_CHARGE_TARGET_KEY:  "updateChargeProfiles",
}
#session = None #requests.Session()

# we need global variables to keep track of the number of 401 responses per user account(=token file)
_FOUR_NULL_ONE_COUNTER: dict = {}
_AUTO_FOUR_NULL_ONE_COUNTER: dict = {}

# our lock to ensure that only a single task/thread will access the token files...
_async_lock_cache: dict[str, asyncio.Lock] = {}
def get_async_lock_for_account(user: str, region_key: str) -> asyncio.Lock:
    """Get a cached async lock that serializes token updates per account."""
    account_key = f"{user}µ@µ{region_key}"
    if account_key not in _async_lock_cache:
        _async_lock_cache[account_key] = asyncio.Lock()
    return _async_lock_cache[account_key]

def _mask_string(value: Any):
    if not isinstance(value, str) or len(value) < 9:
        return "****"
    return f"{value[:3]}...{value[-3:]}"

def _sec_log(value: Any) -> str | dict[Any, str] | list[str]:
    if value is None:
        return 'None'

    if isinstance(value, str):
        return _mask_string(value)

    if isinstance(value, bool):
        return value

    if isinstance(value, Number):
        return _mask_string(str(value))

    if isinstance(value, list):
        return [
            _sec_log(val)
            for val in value
        ]

    if isinstance(value, dict):
        return {
            key: _sec_log(val)
            for key, val in value.items()
        }

    return "****"

class NonNullDict(dict):
    def none_null_get(self, key, default=None):
        val = super().get(key, default)
        return default if val is None else val


class TargetedEvent(asyncio.Event):
    """A simple extened Event, that can carry also an error as return object"""
    def __init__(self):
        super().__init__()
        self._error = None

    def has_errors(self):
        return self._error is not None

    def set_error(self, error: Exception):
        self._error = error
        self.set()

class CHARGE_STATE(Enum):
    UNKNOWN = 99
    TRUE = 1
    FALSE = -1

class CarSessionState:
    def __init__(self, veh: "ConnectedFordPassVehicle"):
        self.vehicle = veh
        self.vli = veh.vli
        self.ignition_state = INTEGRATION_INIT
        self.ev_charging_state = INTEGRATION_INIT
        self.plug_connect_state = INTEGRATION_INIT

        # not ev-charging relevant...
        self.remote_start_state = INTEGRATION_INIT
        self.ws_debounced_update_remote_climate_task: asyncio.Task | None = None

        self.has_charged = CHARGE_STATE.UNKNOWN
        self.has_charged_ts = time.monotonic()
        self.ws_debounced_etl_refresh_task: asyncio.Task | None = None
        self.ws_debounced_etl_refresh_task_started_ts = time.monotonic()

    def __str__(self) -> str:
        return (
            f"CarSessionState(ignition_state={self.ignition_state!r}, "
            f"ev_charging_state={self.ev_charging_state!r}, "
            f"plug_connect_state={self.plug_connect_state!r}, "
            f"remote_start_state={self.remote_start_state!r}, "
            f"has_charged={self.has_charged} [last update ts: {self.has_charged_ts}], "
            f"ws_debounced_etl_refresh_task_started_ts={self.ws_debounced_etl_refresh_task_started_ts})"
        )

    def update_ignition_state(self, new_ignition_state_uc):
        if self.ignition_state != INTEGRATION_INIT:
            if new_ignition_state_uc != self.ignition_state:
                if "OFF" == new_ignition_state_uc:
                    _LOGGER.info(f"{self.vli}update_ignition_state(): ignition state changed to 'OFF' (just as INFO)")

                elif "ON" == new_ignition_state_uc:
                    self.check_if_etl_update_needed()
                    _LOGGER.info(f"{self.vli}update_ignition_state(): ignition state changed to 'ON' (just as INFO)")

        self.ignition_state = new_ignition_state_uc

    def update_charging_state(self, new_charging_state_uc):
        if self.ev_charging_state != INTEGRATION_INIT:
            if new_charging_state_uc != self.ev_charging_state:
                if "IN_PROGRESS" == new_charging_state_uc:
                    _LOGGER.info(f"{self.vli}update_charging_state(): EV charging state changed to 'IN_PROGRESS' (just as INFO)")
                else:
                    _LOGGER.info(f"{self.vli}update_charging_state(): EV charging state changed to '{new_charging_state_uc}' (just as INFO)")

        if "IN_PROGRESS" == new_charging_state_uc:
            self.has_charged = CHARGE_STATE.TRUE
            self.has_charged_ts = time.monotonic()
        self.ev_charging_state = new_charging_state_uc

    def update_connect_state_plug_charger(self, new_plug_connect_state_uc):
        if self.plug_connect_state != INTEGRATION_INIT:
            if new_plug_connect_state_uc != self.plug_connect_state:
                _LOGGER.debug(f"{self.vli}update_connect_state_plug_charger(): NEW ev_connect state '{new_plug_connect_state_uc}' | LAST ev_connect state: '{self.plug_connect_state}'")
                if "DISCONNECTED" == new_plug_connect_state_uc:
                    self.check_if_etl_update_needed()
                    _LOGGER.info(f"{self.vli}update_connect_state_plug_charger(): EV connect state changed to 'DISCONNECTED' -> triggering 'energy_transfer_logs' data update")
                elif "CONNECTED" == new_plug_connect_state_uc:
                    _LOGGER.info(f"{self.vli}update_connect_state_plug_charger(): EV connect state changed to 'CONNECTED'")

        self.plug_connect_state = new_plug_connect_state_uc

    def update_remote_start_state(self, new_remote_start_state):
        if self.remote_start_state != INTEGRATION_INIT:
            if self.remote_start_state != new_remote_start_state:
                _LOGGER.debug(f"{self.vli}update_remote_start_state(): NEW remote_start state '{new_remote_start_state}' | LAST remote_start state: '{self.remote_start_state}'")
                if REMOTE_START_STATE_ACTIVE == new_remote_start_state:
                    if self.ws_debounced_update_remote_climate_task is not None and not self.ws_debounced_update_remote_climate_task.done():
                        self.ws_debounced_update_remote_climate_task.cancel()
                    if self.vehicle.coordinator is not None:
                        self.ws_debounced_update_remote_climate_task = self.vehicle.coordinator.create_conf_entry_bg_task(
                            self.vehicle._ws_debounced_update_remote_climate(), "_ws_debounced_update_remote_climate")
                    else:
                        self.ws_debounced_update_remote_climate_task = asyncio.create_task(
                            self.vehicle._ws_debounced_update_remote_climate())
        self.remote_start_state = new_remote_start_state

    def update_etl(self, charging_state_was_unknown: bool):
        if self.ws_debounced_etl_refresh_task is not None and not self.ws_debounced_etl_refresh_task.done():
            _LOGGER.debug(f"{self.vli}update_etl(): _ws_debounced_etl_refresh_task is already running - skipping new update")
            return

        if charging_state_was_unknown:
            _LOGGER.info(f"{self.vli}update_etl(): the 'has_charged' is UNKNOWN - triggering 'energy_transfer_logs' data update just to be sure (but with limited retries)")

        # ok record, that when we have started with the update process...
        self.ws_debounced_etl_refresh_task_started_ts = time.monotonic()

        if self.vehicle.coordinator is not None:
            self.ws_debounced_etl_refresh_task = self.vehicle.coordinator.create_conf_entry_bg_task(
                self.vehicle._ws_debounced_update_energy_transfer_logs(limited_retries=charging_state_was_unknown), "_ws_debounced_update_energy_transfer_logs")
        else:
            self.ws_debounced_etl_refresh_task = asyncio.create_task(
                self.vehicle._ws_debounced_update_energy_transfer_logs(limited_retries=charging_state_was_unknown))

        _LOGGER.debug(f"{self.vli}update_etl(): Started _ws_debounced_etl_refresh_task {self.ws_debounced_etl_refresh_task}")

    def has_newer_charging_in_progress_than_etl_refresh_has_been_requested(self):
        return self.has_charged_ts > self.ws_debounced_etl_refresh_task_started_ts

    def update_etl_success(self):
        if self.ws_debounced_etl_refresh_task_started_ts > self.has_charged_ts:
            self.has_charged = CHARGE_STATE.FALSE
        else:
            _LOGGER.debug(f"{self.vli}update_etl_success(): the 'has_charged_ts' is newer than the 'etl_update_start_ts' - so we will not set the 'has_charged' to FALSE")

    def check_if_etl_update_needed(self):
        _LOGGER.debug(f"{self.vli}check_if_etl_update_needed(): Checking if ETL update is needed")
        if self.has_charged in (CHARGE_STATE.UNKNOWN, CHARGE_STATE.TRUE):
            self.update_etl(self.has_charged == CHARGE_STATE.UNKNOWN)


class ConnectedFordPassVehicle:
    # Represents a Ford vehicle, with methods for status and issuing commands

    session: aiohttp.ClientSession | None = None
    timeout: aiohttp.ClientTimeout | None = None
    coordinator: DataUpdateCoordinator | None = None
    api_response_data: dict = {}
    use_token_data_from_memory: bool = False

    _data_container: dict = {}
    _cached_vehicles_data: dict

    ws_connected: bool = False
    _ws_debounced_update_task: asyncio.Task | None = None
    _ws_LAST_NEW_DATA_NOTIFY: float = 0.0
    _ws_in_use_access_token: str | None = None
    _LAST_MESSAGES_UPDATE: float = 0.0
    _message_update_is_running = False
    # AFTER August 2026 - the 'req_status' should no longer be used - so this part of the code should be removed
    # _ws_debounced_full_refresh_task: asyncio.Task | None = None
    _ws_debounced_preferred_charge_times_refresh_task: asyncio.Task | None = None
    # when you have multiple vehicles, you need to set the vehicle log id
    # (v)ehicle (l)og (i)d
    vli: str = ""
    vin: Final[str]
    username: Final[str]
    region_key: Final[str]
    accout_key: Final[str]
    _LOCAL_LOGGING: Final[bool]

    def __init__(self, web_session, username, vin, region_key, coordinator: DataUpdateCoordinator=None,
                 storage_path:Path=None, tokens_location=None, local_logging:bool=False):
        self.session = web_session
        self.timeout = aiohttp.ClientTimeout(
            total=45,      # Total request timeout
            connect=30,    # Connection timeout
            sock_connect=30,
            sock_read=120   # Socket read timeout
        )
        self._LOCAL_LOGGING = local_logging
        self.username = username
        self.region_key = region_key
        self.account_key = f"{username}µ@µ{region_key}"
        self.app_id = REGIONS[self.region_key]["app_id"]
        self.locale_code = REGIONS[self.region_key]["locale"]
        self.login_url = REGIONS[self.region_key]["login_url"]
        self.countrycode = REGIONS[self.region_key]["countrycode"]
        self.vin = vin
        # this is just our initial log identifier for the vehicle... we will
        # fetch the vehicle name later and use it as vli
        self.vli = f"[@{self.vin}] "

        self.login_fail_reason = None
        self._HAS_COM_ERROR = False
        global _FOUR_NULL_ONE_COUNTER
        if self.vin not in _FOUR_NULL_ONE_COUNTER:
            _FOUR_NULL_ONE_COUNTER[self.vin] = 0
        self.access_token = None
        self.refresh_token = None
        self.expires_at = None

        global _AUTO_FOUR_NULL_ONE_COUNTER
        if self.vin not in _AUTO_FOUR_NULL_ONE_COUNTER:
            _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] = 0
        self.auto_access_token = None
        self.auto_refresh_token = None
        self.auto_expires_at = None

        # by default, we try to read the token from the file system
        self.use_token_data_from_memory = False

        if storage_path is not None and isinstance(storage_path, Path):
            self._storage_path = storage_path
        else:
            self._storage_path = Path(".storage")

        if tokens_location is None:
            if storage_path is not None:
                self.stored_tokens_location = str(storage_path.joinpath(DOMAIN, f"{username}_access_token@{region_key}.txt"))
            else:
                self.stored_tokens_location = f".storage/{DOMAIN}/{username}_access_token@{region_key}.txt"
        else:
            self.stored_tokens_location = tokens_location

        self._is_reauth_required = False

        self.coordinator = coordinator
        # our main data container that holds all data that have been fetched from the vehicle
        self._data_container = {}
        self._data_container["vin"] = self.vin

        self._vehicle_options_init_complete = False
        self._cached_vehicles_data : dict|list = None
        self._remote_climate_control_supported = None
        self._remote_climate_control_forced = None
        self._cached_rcc_data = {}
        self._preferred_charge_times_supported = None
        self._cached_pct_data = {}
        self._energy_transfer_status_supported = None
        self._cached_ets_data = {}
        self._energy_transfer_logs_supported = None
        self._cached_etl_data = {}
        self._plug_and_charge_supported = None
        self._cached_pnc_data = None
        self._cached_ota_data = None
        self._wallbox_supported = None
        self._cached_wallbox_data = None

        # websocket connection related variables
        self._ws_debounced_update_task = None
        # AFTER August 2026 - the 'req_status' should no longer be used - so this part of the code should be removed
        # self._ws_debounced_full_refresh_task = None
        self._ws_debounced_preferred_charge_times_refresh_task = None
        self._ws_in_use_access_token = None
        self._ws_in_use_expires_at = None
        self.ws_connected = False
        self.ws_connection_start = 0 # the time.time() when this ws_connection was established...
        self._ws_LAST_UPDATE = 0
        self._ws_LAST_NEW_DATA_NOTIFY = 0
        self._car_session_state = CarSessionState(self)

        # we MUST limit the number of calls to the request_update() function - since users are not willing
        # to listen - and believe they are smart - HiHo Generation TikTok
        self._request_update_calls_limiter = []

        _LOGGER.info(f"{self.vli}init vehicle object for vin: '{self.vin}' - using token from: '{self.stored_tokens_location}'")

    async def _local_logging(self, response, a_type, data):
        # for the HA diagnostic function we keep always the latest content of the API in memory
        if a_type not in self.api_response_data:
            self.api_response_data[a_type] = []

        data_list = self.api_response_data.get(a_type)
        if len(data_list) > (29 if a_type == "ws" else 4):
            data_list.pop(0)

        req_txt = f"{response.request_info.url}" if response is not None and hasattr(response, "request_info") else ("WEBSOCKET" if a_type == "ws" else "UNKNOWN")
        if self.vin is not None and len(self.vin) > 0 and self.vin in req_txt:
            req_txt = req_txt.replace(self.vin, "[**REDACTED**]")

        data_list.append({"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                          "request": req_txt,
                          "response": data})

        # now to finally the optional logging to the file-system...
        if self._LOCAL_LOGGING:
            await asyncio.get_running_loop().run_in_executor(None, lambda: self.__dump_data(a_type, data))

    def __dump_data(self, type:str, data:dict):
        a_datetime = datetime.now(timezone.utc)
        filename = str(self._storage_path.joinpath(DOMAIN, "data_dumps", self.username, self.region_key, self.vin,
                                                   f"{a_datetime.year}", f"{a_datetime.month:02d}",
                                                   f"{a_datetime.day:02d}", f"{a_datetime.hour:02d}",
                                                   f"{a_datetime.strftime('%Y-%m-%d_%H-%M-%S.%f')[:-3]}_{type}.json"))
        try:
            directory = os.path.dirname(filename)
            if not os.path.exists(directory):
                os.makedirs(directory)

            #file_path = os.path.join(os.getcwd(), filename)
            with open(filename, "w", encoding="utf-8") as outfile:
                json.dump(data, outfile, indent=4)
        except BaseException as e:
            _LOGGER.info(f"{self.vli}__dump_data(): Error while writing data to file '{filename}' - {type(e).__name__} - {e}")

    def clear_data(self):
        self._cached_vehicles_data = None
        self._cached_rcc_data = {}
        self._cached_pnc_data = {}
        self._cached_ota_data = {}
        self._cached_wallbox_data = None
        self._data_container = {}
        self._data_container["vin"] = self.vin

    async def __check_for_closed_session(self, e:BaseException):
        if isinstance(e, RuntimeError) and self.session is not None and self.session.closed:
            self.ws_connected = False
            _LOGGER.debug(f"{self.vli}__check_for_closed_session(): RuntimeError - session is closed - trying to create a new session")
            # this might look a bit strange - but I don't want to pass the hass object down to the vehicle object...
            if self.coordinator is not None:
                new_session = self.coordinator.get_new_client_session(vin=self.vin)
                if new_session is not None and not new_session.closed:
                    self.session = new_session
                    return True
                else:
                    _LOGGER.info(f"{self.vli}__check_for_closed_session(): session is closed - but no new session could be created!")
        return False

    async def generate_tokens(self, urlstring, code_verifier, region_key):
        sign_up = "B2C_1A_SignInSignUp_"
        if region_key in REGIONS and "sign_up_addon" in REGIONS[region_key]:
            sign_up = f"{sign_up}{REGIONS[region_key]['sign_up_addon']}"

        redirect_schema = "fordapp"
        if region_key in REGIONS and "redirect_schema" in REGIONS[region_key]:
            redirect_schema = REGIONS[region_key]["redirect_schema"]

        _LOGGER.debug(f"{self.vli}generate_tokens() for country_code: {self.locale_code}")
        query_params = parse_qs(urlparse(urlstring).query)
        if "code" not in query_params:
            _LOGGER.error(f"{self.vli}No 'code' parameter found in redirect URL")
            self.login_fail_reason = "No authorization code in redirect URL"
            return False

        # parse_qs returns a list of values for each parameter, get the first one
        the_code = query_params.get("code", [None])[0]
        _LOGGER.debug(f"{self.vli}Authorization code extracted: {_sec_log(the_code)}... (length: {len(the_code)})")

        headers = {
            **loginHeadersDec2026,
        }
        data = {
            "client_id": CLIENT_ID,
            "scope": f"{CLIENT_ID} openid",
            "redirect_uri": f"{redirect_schema}://userauthorized",
            "grant_type": "authorization_code",
            "resource" : "",
            "code": the_code,
            "code_verifier": code_verifier,
        }

        try:
            response = await self.session.post(
                f"{self.login_url}/{OAUTH_ID}/{sign_up}{self.locale_code}/oauth2/v2.0/token",
                headers=headers,
                data=data,
                ssl=True,
                timeout=self.timeout
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response.request_info.method} {response.request_info.url}")

            # do not check the status code here - since it's not always return http 200!
            token_data = await response.json()
            if "access_token" in token_data:
                _LOGGER.debug(f"{self.vli}generate_tokens 'OK'- http status: {response.status} - JSON {_sec_log(token_data)}")
                return await self.generate_tokens_part2(token_data)
            else:
                if "message" in token_data:
                    self.login_fail_reason = token_data["message"]
                elif "error_description" in token_data:
                    self.login_fail_reason = token_data["error_description"]
                elif "error" in token_data:
                    self.login_fail_reason = token_data["error"]

                _LOGGER.warning(f"{self.vli}generate_tokens 'FAILED'- http status: {response.status} - cause no 'access_token' in response: {token_data}")
                return False
        except ContentTypeError as e:
            # 403 = "Attempt to decode JSON with unexpected mimetype: text/html" ?!
            if hasattr(e, "status") and e.status == 403:
                pass  # sometimes a 403 is returned here - just ignore it
            _LOGGER.warning(f"{self.vli}generate_tokens 'FAILED'- request caused '{e.message}' - {response.status}\n{await response.text()}")
            return False
        except BaseException as e:
            _LOGGER.warning(f"{self.vli}generate_tokens 'FAILED'- {type(e).__name__} - {e}")
            return False

    async def generate_tokens_part2(self, token):
        headers = {**apiHeaders, "Application-Id": self.app_id}
        data = {"idpToken": token["access_token"]}
        response = await self.session.post(
            f"{FORD_FOUNDATIONAL_API}/token/v2/cat-with-b2c-access-token",
            data=json.dumps(data),
            headers=headers,
            ssl=True,
            timeout=self.timeout
        )
        _LOGGER.debug(f"{self.vli}REQUEST: {response.request_info.method} {response.request_info.url}")

        # do not check the status code here - since it's not always return http 200!
        final_access_token = await response.json()
        if "access_token" in final_access_token:
            if "expires_in" in final_access_token:
                final_access_token["expiry_date"] = time.time() + final_access_token["expires_in"]
                del final_access_token["expires_in"]
            if "refresh_expires_in" in final_access_token:
                final_access_token["refresh_expiry_date"] = time.time() + final_access_token["refresh_expires_in"]
                del final_access_token["refresh_expires_in"]

            _LOGGER.debug(f"{self.vli}generate_tokens_part2 'OK' - http status: {response.status} - JSON {_sec_log(final_access_token)}")
            await self._write_token_to_storage(final_access_token)
            return True
        else:
            if "message" in final_access_token:
                self.login_fail_reason = final_access_token["message"]
            elif "error_description" in final_access_token:
                self.login_fail_reason = final_access_token["error_description"]
            elif "error" in final_access_token:
                self.login_fail_reason = final_access_token["error"]

            _LOGGER.warning(f"{self.vli}generate_tokens_part2 'FAILED' - http status: {response.status} for '...cat-with-b2c-access-token' request - JSON {_sec_log(final_access_token)}")
            return False

    @property
    def require_reauth(self) -> bool:
        return self._is_reauth_required

    def mark_re_auth_required(self, ws=None):
        stack_trace = traceback.format_stack()
        stack_trace_str = ''.join(stack_trace[:-1])  # Exclude the call to this function
        _LOGGER.info(f"{self.vli}mark_re_auth_required() called\nThis is not an error/issue - it will just help me (marq24, the integration developer) to understand the method sequence - Please do not report this occurrence itself as issue - TIA - so here is the stack trace:\n{stack_trace_str}")
        if self.coordinator is not None:
            self.coordinator.create_conf_entry_bg_task(self.ws_close(ws), "ws_close")
        else:
            asyncio.create_task(self.ws_close(ws))
        self._is_reauth_required = True

    async def __ensure_valid_tokens(self, now_time:float=None):
        # Fetch and refresh a token as needed
        # make sure that independant running websocket and all other actions
        # of the integration (that can be triggred at any time) will be joined
        # when they verify the access_tokens for an account.
        async with get_async_lock_for_account(self.username, self.region_key):
            await self.__ensure_valid_tokens_locked(now_time)

    async def __ensure_valid_tokens_locked(self, now_time:float=None):
        """Fetch and refresh tokens while holding the account token lock."""

        #_LOGGER.debug(f"{self.vli}__ensure_valid_tokens()")
        self._HAS_COM_ERROR = False
        # If a file exists, read in the token file and check it's valid

        # do not access every time the file system - since we are the only one
        # using the vehicle object, we can keep the token in memory (and
        # invalidate it if needed)
        if (not self.use_token_data_from_memory) and os.path.isfile(self.stored_tokens_location):
            prev_token_data = await self._read_token_from_storage()
            if prev_token_data is None:
                # no token data could be read!
                _LOGGER.info(f"{self.vli}__ensure_valid_tokens(): Tokens are INVALID!!! - mark_re_auth_required() should have occurred?")
                return

            self.use_token_data_from_memory = True
            _LOGGER.debug(f"{self.vli}__ensure_valid_tokens(): token data read from fs - {_sec_log(prev_token_data)}")

            self.access_token = prev_token_data["access_token"]
            self.refresh_token = prev_token_data["refresh_token"]
            self.expires_at = prev_token_data["expiry_date"]

            if "auto_token" in prev_token_data and "auto_refresh_token" in prev_token_data and "auto_expiry_date" in prev_token_data:
                self.auto_access_token = prev_token_data["auto_token"]
                self.auto_refresh_token = prev_token_data["auto_refresh_token"]
                self.auto_expires_at = prev_token_data["auto_expiry_date"]
            else:
                _LOGGER.debug(f"{self.vli}__ensure_valid_tokens(): auto-token not set (or incomplete) in file")
                self.auto_access_token = None
                self.auto_refresh_token = None
                self.auto_expires_at = None
        else:
            # we will use the token data from memory...
            prev_token_data = {"access_token": self.access_token,
                               "refresh_token": self.refresh_token,
                               "expiry_date": self.expires_at,
                               "auto_token": self.auto_access_token,
                               "auto_refresh_token": self.auto_refresh_token,
                               "auto_expiry_date": self.auto_expires_at}

        # checking token data (and refreshing if needed)
        if now_time is None:
            now_time = time.time() + 7 # (so we will invalidate tokens if they expire in the next 7 seconds)

        if self.expires_at and now_time > self.expires_at:
            _LOGGER.debug(f"{self.vli}__ensure_valid_tokens(): token's expires_at {self.expires_at} has expired time-delta: {int(now_time - self.expires_at)} sec -> requesting new token")
            refreshed_token = await self.refresh_token_func(prev_token_data)
            if self._HAS_COM_ERROR:
                _LOGGER.warning(f"{self.vli}__ensure_valid_tokens(): skipping 'auto_token_refresh' - COMM ERROR")
            else:
                if refreshed_token is not None and refreshed_token is not False and refreshed_token != ERROR:
                    _LOGGER.debug(f"{self.vli}__ensure_valid_tokens(): result for new token: {_sec_log(refreshed_token)}")
                    await self.refresh_auto_token_func(refreshed_token)
                else:
                    _LOGGER.warning(f"{self.vli}__ensure_valid_tokens(): result for new token: ERROR, None or False")

        if self.auto_access_token is None or self.auto_expires_at is None:
            _LOGGER.debug(f"{self.vli}__ensure_valid_tokens(): auto_access_token '{_sec_log(self.auto_access_token)}' or auto_expires_at: '{self.auto_expires_at}' is None -> requesting new auto-token")
            await self.refresh_auto_token_func(prev_token_data)

        if self.auto_expires_at and now_time > self.auto_expires_at:
            _LOGGER.debug(f"{self.vli}__ensure_valid_tokens(): auto-token's auto_expires_at {self.auto_expires_at} has expired time-delta: {int(now_time - self.auto_expires_at)} sec -> requesting new auto-token")
            await self.refresh_auto_token_func(prev_token_data)

        # it could be that there has been 'exceptions' when trying to update the tokens
        if self._HAS_COM_ERROR:
            _LOGGER.warning(f"{self.vli}__ensure_valid_tokens(): COMM ERROR")
        else:
            if self.access_token is None:
                _LOGGER.warning(f"{self.vli}__ensure_valid_tokens(): self.access_token is None! - but we don't do anything now [the '_request_token()' or '_request_auto_token()' will trigger mark_re_auth_required() when this is required!]")
            else:
                _LOGGER.debug(f"{self.vli}__ensure_valid_tokens(): Tokens are valid")

    async def refresh_token_func(self, prev_token_data):
        """Refresh token if still valid"""
        _LOGGER.debug(f"{self.vli}refresh_token_func()")

        token_data = await self._request_token(prev_token_data)
        if token_data is None or token_data is False:
            self.access_token = None
            self.refresh_token = None
            self.expires_at = None

            # also invalidating the auto-tokens...
            self.auto_access_token = None
            self.auto_refresh_token = None
            self.auto_expires_at = None
            _LOGGER.warning(f"{self.vli}refresh_token_func: FAILED!")

        elif token_data == ERROR:
            _LOGGER.warning(f"{self.vli}refresh_token_func: COMM ERROR")
            return ERROR
        else:
            # it looks like that the token could be requested successfully...

            # re-write the 'expires_in' to 'expiry_date'...
            if "expires_in" in token_data:
                token_data["expiry_date"] = time.time() + token_data["expires_in"]
                del token_data["expires_in"]

            if "refresh_expires_in" in token_data:
                token_data["refresh_expiry_date"] = time.time() + token_data["refresh_expires_in"]
                del token_data["refresh_expires_in"]

            await self._write_token_to_storage(token_data)

            self.access_token = token_data["access_token"]
            self.refresh_token = token_data["refresh_token"]
            self.expires_at = token_data["expiry_date"]

            _LOGGER.debug(f"{self.vli}refresh_token_func: OK")
            return token_data

    async def _request_token(self, prev_token_data):
        global _FOUR_NULL_ONE_COUNTER
        if self._HAS_COM_ERROR:
            return ERROR
        else:
            try:
                _LOGGER.debug(f"{self.vli}_request_token(): counter {_FOUR_NULL_ONE_COUNTER[self.vin]}")

                headers = {
                    **apiHeaders,
                    "Application-Id": self.app_id
                }
                data = {
                    "refresh_token": prev_token_data["refresh_token"]
                }
                response = await self.session.post(
                    f"{FORD_FOUNDATIONAL_API}/token/v2/cat-with-refresh-token",
                    data=json.dumps(data),
                    headers=headers,
                    timeout=self.timeout
                )
                _LOGGER.debug(f"{self.vli}REQUEST: {response.request_info.method} {response.request_info.url}")

                if response.status == 200:
                    # ok first resetting the counter for 401 errors (if we had any)
                    _FOUR_NULL_ONE_COUNTER[self.vin] = 0
                    result = await response.json()
                    _LOGGER.debug(f"{self.vli}_request_token(): status OK")
                    return result
                elif response.status == 401 or response.status == 400:
                    _FOUR_NULL_ONE_COUNTER[self.vin] += 1
                    if _FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                        _LOGGER.error(f"{self.vli}_request_token(): status_code: {response.status} - mark_re_auth_required()")
                        self.mark_re_auth_required()
                    else:
                        # some new checking for the error message...
                        # status_code: 400 - Received response: {"message":"Invalid or Expired Token","timestamp":"2025-06-09T07:02:44.048994479Z","errorCode":"460"}
                        try:
                            msg = await response.json()
                            is_invalid_msg = False
                            if "message" in msg:
                                a_msg = msg["message"].lower()
                                if "invalid" in a_msg or "expired token" in a_msg:
                                    is_invalid_msg = True
                            if is_invalid_msg or ("errorCode" in msg and str(msg["errorCode"]) == "460"):
                                _LOGGER.warning(f"{self.vli}_request_token(): status_code: {response.status} - TOKEN HAS BEEN INVALIDATED")
                                _FOUR_NULL_ONE_COUNTER[self.vin] = MAX_401_RESPONSE_COUNT + 1
                        except BaseException as e:
                            _LOGGER.debug(f"{self.vli}_request_token(): status_code: {response.status} - could not read from response - {type(e).__name__} - {e}")

                    (_LOGGER.warning if _FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}_request_token(): status_code: {response.status} - counter: {_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)
                    return False
                else:
                    _LOGGER.info(f"{self.vli}_request_token(): status_code: {response.status} - {response.real_url} - Received response: {await response.text()}")
                    self._HAS_COM_ERROR = True
                    return ERROR

            except BaseException as e:
                if not await self.__check_for_closed_session(e):
                    _LOGGER.warning(f"{self.vli}_request_token(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
                else:
                    _LOGGER.info(f"{self.vli}_request_token(): RuntimeError - Session was closed occurred - but a new Session could be generated")
                self._HAS_COM_ERROR = True
                return ERROR

    async def refresh_auto_token_func(self, cur_token_data):
        # to be able to refresh the auto token, we need a valid (ford) refresh_token...
        # we are just so LUCKY that the current REFRESH_token is lasting very long! (= 6 months),
        # so for now I simply assume that it's ALWAYS valid...
        _LOGGER.debug(f"{self.vli}refresh_auto_token_func()")

        auto_token = await self._request_auto_token()
        if auto_token is None or auto_token is False:
            self.auto_access_token = None
            self.auto_refresh_token = None
            self.auto_expires_at = None
            (_LOGGER.warning if _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}refresh_auto_token_func(): FAILED!")

        elif auto_token == ERROR:
            _LOGGER.warning(f"{self.vli}refresh_auto_token_func(): COMM ERROR")
        else:
            # it looks like that the auto token could be requested successfully...
            if "expires_in" in auto_token:
                # re-write the 'expires_in' to 'expiry_date'...
                auto_token["expiry_date"] = time.time() + auto_token["expires_in"]
                del auto_token["expires_in"]

            if "refresh_expires_in" in auto_token:
                auto_token["refresh_expiry_date"] = time.time() + auto_token["refresh_expires_in"]
                del auto_token["refresh_expires_in"]

            cur_token_data["auto_token"] = auto_token["access_token"]
            cur_token_data["auto_refresh_token"] = auto_token["refresh_token"]
            cur_token_data["auto_expiry_date"] = auto_token["expiry_date"]

            await self._write_token_to_storage(cur_token_data)

            # finally, setting our internal values...
            self.auto_access_token = auto_token["access_token"]
            self.auto_refresh_token = auto_token["refresh_token"]
            self.auto_expires_at = auto_token["expiry_date"]

            _LOGGER.debug(f"{self.vli}refresh_auto_token_func(): OK")

    async def _request_auto_token(self):
        """Get token from new autonomic API"""
        global _AUTO_FOUR_NULL_ONE_COUNTER
        if self._HAS_COM_ERROR:
            return ERROR
        else:
            try:
                _LOGGER.debug(f"{self.vli}_request_auto_token()")
                headers = {
                    **loginHeadersDec2026,
                }

                # to be able to refresh the auto token, we need the (main/ford) refresh_token...
                # we are just so LUCKY that the current REFRESH_token is valid for 6 months),
                # so for now I simply assume that it's ALWAYS valid... (and we do not implement
                # anly additional checks to refresh the main token here)
                data = {
                    "subject_token": self.refresh_token,
                    "subject_issuer": "fordpass",
                    "client_id": "fordpass-prod",
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                }
                response = await self.session.post(
                    f"{AUTONOMIC_ACCOUNT_URL}/auth/oidc/token",
                    data=data,
                    headers=headers,
                    timeout=self.timeout
                )
                _LOGGER.debug(f"{self.vli}REQUEST: {response.request_info.method} {response.request_info.url}")

                if response.status == 200:
                    # ok first resetting the counter for 401 errors (if we had any)
                    _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] = 0

                    result = await response.json()
                    _LOGGER.debug(f"{self.vli}_request_auto_token(): status OK")
                    return result
                elif response.status == 401:
                    _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] += 1
                    if _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                        _LOGGER.error(f"{self.vli}_request_auto_token(): status_code: 401 - mark_re_auth_required()")
                        self.mark_re_auth_required()
                    else:
                        (_LOGGER.warning if _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}_request_auto_token(): status_code: 401 - AUTO counter: {_AUTO_FOUR_NULL_ONE_COUNTER}")
                        await asyncio.sleep(5)
                    return False
                else:
                    _LOGGER.info(f"{self.vli}_request_auto_token(): status_code: {response.status} - {response.real_url} - Received response: {await response.text()}")
                    self._HAS_COM_ERROR = True
                    return ERROR

            except BaseException as e:
                if not await self.__check_for_closed_session(e):
                    _LOGGER.warning(f"{self.vli}_request_auto_token(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
                else:
                    _LOGGER.info(f"{self.vli}_request_auto_token(): RuntimeError - Session was closed occurred - but a new Session could be generated")
                self._HAS_COM_ERROR = True
                return ERROR

    """Check if we can write to the file system - should be called from the setup UI"""
    @staticmethod
    def check_general_fs_access(a_storage_path:Path):
        _LOGGER.debug(f"check_general_fs_access(): storage_path is: '{a_storage_path}'")
        can_create_file = False
        if a_storage_path is not None:
            testfile = str(a_storage_path.joinpath(DOMAIN, "write_test@file.txt"))
        else:
            testfile = f".storage/{DOMAIN}/write_test@file.txt"
        # Check if the parent directory exists
        directory = os.path.dirname(testfile)
        if not os.path.exists(directory):
            try:
                os.makedirs(directory, exist_ok=True)
            except OSError as exc:
                _LOGGER.warning(f"check_general_fs_access(): could not create directory '{directory}': {type(exc).__name__} - {exc}")

        if os.path.exists(directory):
            try:
                with open(testfile, "w", encoding="utf-8") as outfile:
                    json.dump({"test": "file"}, outfile)
            except OSError as exc:
                _LOGGER.warning(f"check_general_fs_access(): could not create test file '{testfile}': {type(exc).__name__} - {exc}")

            if os.path.exists(testfile):
                can_create_file = True
                _LOGGER.debug(f"check_general_fs_access(): successfully created test file: '{testfile}'")
                os.remove(testfile)

        return can_create_file

    async def _write_token_to_storage(self, token):
        """Save token to file for reuse"""
        _LOGGER.debug(f"{self.vli}_write_token_to_storage()")

        if self.stored_tokens_location is None:
            _LOGGER.info(f"{self.vli}_write_token_to_storage(): self._app_stored_tokens_location is None - NO-ACCESS-TOKEN-FILE will be SAVED")
            return

        # Check if the parent directory exists
        directory = os.path.dirname(self.stored_tokens_location)
        if not os.path.exists(directory):
            try:
                await asyncio.get_running_loop().run_in_executor(None, lambda: os.makedirs(directory, exist_ok=True))
            except OSError as exc:
                # Handle exception as before
                _LOGGER.error(f"{self.vli}_write_token_to_storage(): Failed to create directory '{directory}': {exc}")

        if os.path.exists(directory):
            # Write the file in executor
            await asyncio.get_running_loop().run_in_executor(None, lambda: self.__write_token_int(token))
        else:
            _LOGGER.warning(f"{self.vli}_write_token_to_storage(): Directory '{directory}' does not exist, cannot write token file.")

        # Make sure that we will read the token data next time
        self.use_token_data_from_memory = False

    def __write_token_int(self, token):
        """Synchronous method to write the token file, called from executor."""
        if self.stored_tokens_location is None:
            _LOGGER.info(f"{self.vli}__write_token_int(): self._app_stored_tokens_location is None - NO-ACCESS-TOKEN-FILE will be SAVED")
            return

        if token is None:
            try:
                os.remove(self.stored_tokens_location)
                _LOGGER.debug(f"{self.vli}__write_token_int(): Token file deleted: {self.stored_tokens_location}")
            except FileNotFoundError:
                _LOGGER.debug(f"{self.vli}__write_token_int(): Token file not found, nothing to delete: {self.stored_tokens_location}")
            except OSError as exc:
                _LOGGER.info(f"{self.vli}__write_token_int(): Error deleting token file: {type(exc).__name__} - {exc}")
        else:
            temporary_path = None
            try:
                directory = os.path.dirname(self.stored_tokens_location)
                filename = os.path.basename(self.stored_tokens_location)
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, prefix=f".{filename}.", suffix=".tmp", delete=False) as temp_outfile:
                    temporary_path = temp_outfile.name
                    json.dump(token, temp_outfile)
                    temp_outfile.flush()
                    os.fsync(temp_outfile.fileno())

                os.replace(temporary_path, self.stored_tokens_location)
                temporary_path = None
            except OSError as exc:
                _LOGGER.error(f"{self.vli}__write_token_int(): Failed to atomically write token file '{self.stored_tokens_location}': {type(exc).__name__} - {exc}")
            finally:
                if temporary_path is not None:
                    try:
                        os.remove(temporary_path)
                    except FileNotFoundError:
                        pass
                    except OSError as exc:
                        _LOGGER.warning(f"{self.vli}__write_token_int(): Failed to remove temporary token file '{temporary_path}': {type(exc).__name__} - {exc}")

    async def _read_token_from_storage(self):
        """Read saved token from a file"""
        _LOGGER.debug(f"{self.vli}_read_token_from_storage()")
        try:
            # Run blocking file operation in executor
            token_data = await asyncio.get_running_loop().run_in_executor(None, self.__read_token_int)
            return token_data

            # only for testing reauth stuff...
            #self.mark_re_auth_required()
            #return None

        except ValueError as ex:
            _LOGGER.warning(f"{self.vli}_read_token_from_storage: 'ValueError' invalidate TOKEN FILE -> mark_re_auth_required()")
            _LOGGER.debug(f"{self.vli}_read_token_from_storage: '{type(ex).__name__}' details -> {ex} - file location {self.stored_tokens_location}")
            self.mark_re_auth_required()
        return None

    def __read_token_int(self):
        """Synchronous method to read the token file, called from executor."""
        with open(self.stored_tokens_location, encoding="utf-8") as token_file:
            return json.load(token_file)

    async def _rename_token_file_if_needed(self, username:str):
        """Move a legacy token file to new region-specific location if it exists"""
        if self._storage_path is not None:
            stored_tokens_location_legacy = str(self._storage_path.joinpath(DOMAIN, f"{username}_access_token.txt"))
        else:
            stored_tokens_location_legacy = f".storage/{DOMAIN}/{username}_access_token.txt"
        try:
            # Check if the legacy file exists
            if os.path.isfile(stored_tokens_location_legacy):
                _LOGGER.debug(f"{self.vli}Found legacy token at {stored_tokens_location_legacy}, moving to {self.stored_tokens_location}")

                # Move the file (in executor to avoid blocking)
                await asyncio.get_running_loop().run_in_executor(None, lambda: os.rename(stored_tokens_location_legacy, self.stored_tokens_location))
                _LOGGER.debug(f"{self.vli}Successfully moved token file to new location")
            else:
                _LOGGER.debug(f"{self.vli}No legacy token file found at {stored_tokens_location_legacy}, nothing to move")

        except Exception as e:
            _LOGGER.warning(f"{self.vli}Failed to move token file: {type(e).__name__} - {e}")

    def clear_token(self):
        _LOGGER.debug(f"{self.vli}clear_token()")
        """Clear tokens from config directory"""
        if os.path.isfile("/tmp/fordpass_token.txt"):
            os.remove("/tmp/fordpass_token.txt")
        if os.path.isfile("/tmp/token.txt"):
            os.remove("/tmp/token.txt")
        if os.path.isfile(self.stored_tokens_location):
            os.remove(self.stored_tokens_location)

        # make sure that we will read the token data next time...
        self.use_token_data_from_memory = False

        # but when we cleared the tokens... we must mark us as 're-auth' required...
        self._is_reauth_required = True

    # ***********************************************************
    # ***********************************************************
    # ***********************************************************

    # the WebSocket-related handling...
    async def ws_connect(self,
                         ready_event:TargetedEvent=None,
                         do_inventory_check_shortly_after_ws_connect:bool=True,
                         init_other_data:bool=True,
                         purge_root_metrics:bool=False):
        _LOGGER.debug(f"{self.vli}ws_connect() STARTED...")
        self.ws_connected = False

        await self.__ensure_valid_tokens()
        if self._HAS_COM_ERROR:
            _LOGGER.warning(f"{self.vli}ws_connect(): COMM ERROR - skipping WebSocket connection")
            return None
        else:
            _LOGGER.debug(f"{self.vli}ws_connect(): auto_access_token exist? {self.auto_access_token is not None}")
            if self.auto_access_token is None:
                return None

        if len(self._data_container.get(ROOT_METRICS, {})) == 0 or purge_root_metrics:
            if purge_root_metrics:
                _LOGGER.info(f"{self.vli}ws_connect(): purging current meta-data container [size: {len(self._data_container.get(ROOT_METRICS, {}))}]- will re-init it from the websocket data")
            else:
                _LOGGER.info(f"{self.vli}ws_connect(): no metrics data available - need to init our data-container")

            self._data_container[ROOT_METRICS] = {}
            if init_other_data:
                await self._update_others(self._data_container)

        headers_ws = {
            **defaultHeadersDec2026,
            "Connection": "Upgrade", # this will overwrite the "Keep-Alive" from the defaultHeadersDec2025
            "Authorization": f"Bearer {self.auto_access_token}",
            "Upgrade": "websocket",
            #"Host": "api.autonomic.ai"
            #"Sec-WebSocket-Extensions": "permessage-deflate; client_max_window_bits",
            #"Sec-WebSocket-Key": "QOX3XLqFRFO6N+kAyrhQKA==",
            #"Sec-WebSocket-Version": "13"
        }
        web_socket_url = f"{AUTONOMIC_WS_URL}/telemetry/sources/fordpass/vehicles/{self.vin}/ws"

        inventory_task = None
        self._ws_in_use_access_token = self.auto_access_token
        self._ws_in_use_expires_at = self.auto_expires_at
        try:
            async with self.session.ws_connect(url=web_socket_url, headers=headers_ws, timeout=self.timeout) as ws:
                _LOGGER.debug(f"{self.vli}REQUEST: WS_CONNECT {web_socket_url}")
                # storing the time, when this ws_connection was established... (to avoid too many reconnections when
                # impatient users using the force_update_data too frequently!
                self.ws_connection_start = time.time()

                # the FordApp does this everytime after athe ws_connection has been established
                if do_inventory_check_shortly_after_ws_connect:
                    async def vehicles_inventory_check():
                        await asyncio.sleep(0.25)
                        try:
                            async with asyncio.timeout(60):
                                if not await self.req_vehicles_inventory_check_int():
                                    _LOGGER.info(f"{self.vli}ws_connect(): req_vehicles_inventory_check_int() failed?!")
                        except TimeoutError:
                            _LOGGER.info(f"{self.vli}ws_connect(): req_vehicles_inventory_check_int() timeout!")

                    # I guess I must also handle the resulting task somehow... at least I should (must?) cancel it
                    # when the websocket connection might be restarted, but the request has not completed yet???
                    if self.coordinator is not None:
                        inventory_task = self.coordinator.create_conf_entry_bg_task(
                            vehicles_inventory_check(), "vehicles_inventory_check")
                    else:
                        inventory_task = asyncio.create_task(
                            vehicles_inventory_check())

                    # async def testing_only():
                    #     await asyncio.sleep(20)
                    #     _LOGGER.warning(f"{self.vli} CALLING self._car_session_state.check_if_etl_update_needed")
                    #     self._car_session_state.check_if_etl_update_needed()
                    #     _LOGGER.warning(f"{self.vli} DONE self._car_session_state.check_if_etl_update_needed")
                    # asyncio.create_task(testing_only())

                self.ws_connected = True
                _LOGGER.info(f"{self.vli}connected to websocket: {web_socket_url}")
                async for msg in ws:
                    # store the last time we heard from the websocket
                    self._ws_LAST_UPDATE = time.time()

                    new_data_arrived = False
                    do_housekeeping_checks = False
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        try:
                            ws_data = msg.json()
                            if ws_data is None or len(ws_data) == 0:
                                _LOGGER.debug(f"{self.vli}ws_connect(): received empty 'data': '{ws_data}'")
                                do_housekeeping_checks = True
                            else:
                                if "_httpStatus" in ws_data:
                                    status = int(ws_data["_httpStatus"])
                                    if 200 <= status < 300:
                                        if status == 202:
                                            # it looks like we have sent a new access token... and the backend just
                                            # replied with an HTTP status code...
                                            self._ws_in_use_access_token = self.auto_access_token
                                            self._ws_in_use_expires_at = self.auto_expires_at
                                            _LOGGER.debug(f"{self.vli}ws_connect(): received HTTP status 202 - auto token update accepted")
                                        else:
                                            _LOGGER.debug(f"{self.vli}ws_connect(): received HTTP status: {status} - OK")

                                elif "_error" in ws_data:
                                    # in case of any error, we simply close the websocket connection
                                    _LOGGER.info(f"{self.vli}ws_connect(): error object read: {ws_data['_error']}")
                                    break

                                    # err_obj = ws_data["_error"]
                                    # err_handled = False
                                    # if "code" in err_obj and err_obj["code"] == 401:
                                    #     if "message" in err_obj:
                                    #         lower_msg = err_obj['message'].lower()
                                    #         if 'provided token was expired' in lower_msg:
                                    #             _LOGGER.debug(f"{self.vli}ws_connect(): 'provided token was expired' expired - going to auto-reconnect-loop")
                                    #             self.ws_do_reconnect = True
                                    #             err_handled = True
                                    #         if 'websocket session expired' in lower_msg:
                                    #             _LOGGER.debug(f"{self.vli}ws_connect(): 'websocket session expired' - going to auto-reconnect-loop")
                                    #             self.ws_do_reconnect = True
                                    #             err_handled = True
                                    #
                                    # if not err_handled:
                                    #     _LOGGER.error(f"{self.vli}ws_connect(): unknown error object read: {err_obj}")

                                elif "_data" in ws_data:
                                    data_obj = ws_data["_data"]
                                    await self._local_logging(None,"ws", data_obj)

                                    new_data_arrived = self._ws_handle_data(data_obj)
                                    if new_data_arrived is False:
                                        _LOGGER.debug(f"{self.vli}ws_connect(): received unknown 'data': {data_obj}")
                                    else:
                                        _LOGGER.debug(f"{self.vli}ws_connect(): received vehicle 'data'")
                                else:
                                    await self._local_logging(None,"ws", ws_data)

                                    _LOGGER.info(f"{self.vli}ws_connect(): unknown 'content': {ws_data}")

                        except Exception as e:
                            _LOGGER.debug(f"{self.vli}Could not read JSON from: {msg} - caused {e}")

                    elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                        _LOGGER.debug(f"{self.vli}received CLOSED or ERROR - will terminate websocket session: {msg}")
                        break

                    else:
                        _LOGGER.error(f"{self.vli}Unknown Message Type from: {msg}")

                    # do we need to push new data event to the coordinator?
                    if new_data_arrived:
                        # Signal that the first message has been processed and set instanly the new data
                        # to the coordinator...
                        if ready_event is not None and not ready_event.is_set():
                            if self.coordinator is not None:
                                self._ws_LAST_NEW_DATA_NOTIFY = time.time()
                                self.coordinator.async_set_updated_data(self._data_container)
                            ready_event.set()
                        else:
                            # in any other case we make sure, that we notify the coordinator for the newly
                            # arrived data...
                            self._ws_notify_for_new_data()

                    if do_housekeeping_checks:
                        # check if we need to update the messages...
                        await self.ws_check_for_message_update_required()

                        # check if we need to refresh the auto token...
                        await self._ws_check_for_auth_token_refresh(ws)


                # 'async for' ends silently when the server sends a CLOSE frame - so log why the connection has ended
                ws_close_code = "unknown_ws_close_code"
                ws_exception = None
                try:
                    ws_close_code = ws.close_code
                    ws_exception = ws.exception()
                except BaseException:
                    pass
                if ready_event is not None and not ready_event.is_set():
                    if init_other_data:
                        # if the ws_connect is started with a 'ready_event' and the ready_event is not set AND with
                        # 'init_other_data' = True, then this means, we are in the startup phase of the integration,
                        # but we did not receive any data from the websocket...
                        # [so we should raise a "ConfigEntryNotReady"]
                        ready_event.set_error(ClientConnectionError("WebSocket was instant closed"))
                    _LOGGER.warning(f"{self.vli}ws_connect(): websocket closed by server before any vehicle data was received - close_code: {ws_close_code}, exception: {ws_exception}")
                else:
                    _LOGGER.debug(f"{self.vli}ws_connect(): websocket closed - close_code: {ws_close_code}, exception: {ws_exception}")
        except ClientConnectionError as err:
            _LOGGER.error(f"{self.vli}ws_connect(): Could not connect to websocket: {type(err).__name__} - {err}")
        except asyncio.TimeoutError as time_exc:
            _LOGGER.debug(f"{self.vli}ws_connect(): TimeoutError: No WebSocket message received within timeout period")
        except CancelledError as canceled:
            _LOGGER.info(f"{self.vli}ws_connect(): Terminated? - {type(canceled).__name__} - {canceled}")
        except BaseException as x:
            _LOGGER.error(f"{self.vli}ws_connect(): !!! {type(x).__name__} - {x}")

        _LOGGER.debug(f"{self.vli}ws_connect() ENDED")
        try:
            await self.ws_close(ws)
        except UnboundLocalError as is_unbound:
            _LOGGER.debug(f"{self.vli}ws_connect(): skipping ws_close() (since ws is unbound)")
        except BaseException as e:
            _LOGGER.error(f"{self.vli}ws_connect(): Error while calling ws_close(): {type(e).__name__} - {e}")

        # if there is a running inventory task, we must cancel it
        if inventory_task is not None:
            try:
                if not inventory_task.done():
                    inventory_task.cancel()
                    try:
                        await inventory_task
                    except asyncio.CancelledError:
                        print("Inventory_task successfully cancelled.")
            except BaseException as e:
                _LOGGER.error(f"{self.vli}ws_connect(): Error while calling inventory_task: {type(e).__name__} - {e}")

        self.ws_connected = False
        return None

    def _ws_handle_data(self, data_obj):
        collected_keys = []
        new_states = self._ws_update_key(data_obj, ROOT_STATES, collected_keys)
        new_events = self._ws_update_key(data_obj, ROOT_EVENTS, collected_keys)
        new_msg = self._ws_update_key(data_obj, ROOT_MESSAGES, collected_keys)
        if new_msg:
            self._LAST_MESSAGES_UPDATE = time.time()

        new_metrics = self._ws_update_key(data_obj, ROOT_METRICS, collected_keys)
        if ROOT_UPDTIME in data_obj:
            self._ws_update_key(data_obj, ROOT_UPDTIME, collected_keys)

        # listing for possible state changes...
        if ROOT_METRICS not in data_obj:
            a_dict = self._data_container.get(ROOT_METRICS, {})
        else:
            a_dict = data_obj.get(ROOT_METRICS, {})
            # check if we have received an updated 'remoteStartCountdownTimer' - and if this is the
            # case, we calculate the final expiry date [since it can happen that we do not get
            # the information that the 'remoteStartCountdownTimer' is 0 - or no longer present]
            if "remoteStartCountdownTimer" in a_dict and "value" in a_dict["remoteStartCountdownTimer"]:
                remote_start_countdown_obj = a_dict.get("remoteStartCountdownTimer", {})
                # we must check/verify what unit the 'remoteStartCountdownTimer' has - I currently
                # assume it is in seconds...
                countdown_value = remote_start_countdown_obj.get("value", -1)
                if countdown_value > -1:
                    update_time_val = None
                    try:
                        update_time_val = remote_start_countdown_obj.get("updateTime", "1970-01-01T00:00:00Z")
                        dt = datetime.fromisoformat(update_time_val)
                    except BaseException:
                        _LOGGER.debug(f"{self.vli}New RemoteStartCountdown failure: could not parse '{update_time_val}' to datetime - using time.time() as default")
                        # this is equal to 'time.time()'
                        dt = datetime.now(timezone.utc)

                    expire_date_value = dt.timestamp() + countdown_value
                    remote_start_countdown_obj[REMOTE_START_EXPIREDATE] = expire_date_value
                    if countdown_value == 0:
                        _LOGGER.debug(f"{self.vli}New RemoteStartCountdown value is 0 (ZERO), so RemoteStart should be INACTIVE")
                    else:
                        _LOGGER.debug(f"{self.vli}New RemoteStartCountdown value: {int(countdown_value)} -> countdown expires at: {datetime.fromtimestamp(expire_date_value).strftime('%H:%M:%S')}")


        try:
            # compare 'ignitionStatus' reading with default impl in FordPassDataHandler!
            new_ignition_state_uc = a_dict.get("ignitionStatus", {}).get("value", INTEGRATION_INIT).upper()
            new_charging_state_uc = a_dict.get("xevBatteryChargeDisplay", {}).get("value", INTEGRATION_INIT).upper()
            new_plug_connect_state_uc = a_dict.get("xevPlugChargerStatus", {}).get("value", INTEGRATION_INIT).upper()
            #new_battery_charge_display_status_uc = a_dict.get("xevBatteryChargeDisplayStatus", {}).get("value", INTEGRATION_INIT).upper()

            if new_ignition_state_uc is not None and new_ignition_state_uc != INTEGRATION_INIT:
                self._car_session_state.update_ignition_state(new_ignition_state_uc)
            if new_charging_state_uc is not None and new_charging_state_uc != INTEGRATION_INIT:
                self._car_session_state.update_charging_state(new_charging_state_uc)
            if new_plug_connect_state_uc is not None and new_plug_connect_state_uc != INTEGRATION_INIT:
                self._car_session_state.update_connect_state_plug_charger(new_plug_connect_state_uc)
            # if new_battery_charge_display_status_uc is not None and new_battery_charge_display_status_uc != INTEGRATION_INIT:
            #     self._car_session_state.update_ev_connect_state(new_battery_charge_display_status_uc)

            new_remote_start_countdown = a_dict.get("remoteStartCountdownTimer", {}).get("value", -1)
            # when a remote start was triggered externally - the integration should update the
            # update_remote_climate information
            if new_remote_start_countdown is not None and new_remote_start_countdown != -1:
                new_remote_start_state = REMOTE_START_STATE_ACTIVE if new_remote_start_countdown > 0 else REMOTE_START_STATE_INACTIVE
                self._car_session_state.update_remote_start_state(new_remote_start_state)

        except BaseException as exc:
            _LOGGER.warning(f"Exception occurred while updating car session state: {type(exc).__name__}\n{exc}\nPlease share this as an issue @ GitHub - TIA", stack_info=True)

        # finally, all check have been processed - return if there was any new data...
        return new_metrics or new_states or new_events or new_msg

    def _ws_update_key(self, data_obj, a_root_key, collected_keys):
        # old_date = self._data_container[ROOT_UPDTIME] if ROOT_UPDTIME in self._data_container else "unknown"
        if a_root_key in data_obj:

            if a_root_key == ROOT_STATES:
                # moving the content of a possible 'commands' dict to the root level
                # [since this makes checking for commands easier].
                if "commands" in data_obj[a_root_key] and hasattr(data_obj[a_root_key]["commands"], "items"):
                    # Move each command to the root level
                    for cmd_key, cmd_value in data_obj[a_root_key]["commands"].items():
                        data_obj[a_root_key][cmd_key] = cmd_value

                    # Remove the original commands dictionary
                    del data_obj[a_root_key]["commands"]

                # special handling for state updates...
                for a_state_name, a_state_obj in data_obj[a_root_key].items():
                    # "timestamp": "2025-06-05T21:34:47.619487Z",
                    if "timestamp" in a_state_obj and a_state_obj["timestamp"] is not None:
                        try:
                            # Convert ISO 8601 format to Unix timestamp
                            parsed_dt = datetime.fromisoformat(a_state_obj["timestamp"].replace('Z', '+00:00'))
                            if time.time() - parsed_dt.timestamp() > 60 * 10:
                                _LOGGER.debug(f"{self.vli}ws(): skip '{a_state_name}' handling - older than 10 minutes")
                                continue
                        except BaseException as ex:
                            pass

                    if "value" in a_state_obj:
                        a_value_obj = a_state_obj["value"]
                        if "toState" in a_value_obj:
                            _LOGGER.debug(f"{self.vli}ws(): new state '{a_state_name}' arrived -> toState: {a_value_obj['toState']}")
                            to_state_value_upper = a_value_obj["toState"].upper()

                            # # when we detect, that the car is disconnected from a charger...
                            # # we want to update the 'energy_transfer_logs'
                            # _LOGGER.warning(f"--------------------------------------------> {a_state_name} {to_state_value_upper}")
                            # if to_state_value_upper == "DISCONNECTED" and a_state_name == "deviceConnectivity":
                            #     if self._ws_debounced_energy_transfer_logs_refresh_task is not None and not self._ws_debounced_energy_transfer_logs_refresh_task.done():
                            #         self._ws_debounced_energy_transfer_logs_refresh_task.cancel()
                            #     _LOGGER.error(f"{self.vli}ws(): deviceConnectivity went to 'DISCONNECTED' -> triggering 'energy_transfer_logs' data update (will be started in 5min)")
                            #     _LOGGER.debug(f"{self.vli}ws(): deviceConnectivity went to 'DISCONNECTED' -> triggering 'energy_transfer_logs' data update (will be started in 5min)")
                            #     self._ws_debounced_energy_transfer_logs_refresh_task = asyncio.create_task(self._ws_debounce_update_energy_transfer_logs())

                            # other checks for 'state changes'... but only if the to_state is known
                            if to_state_value_upper in ["SUCCESS", "COMMAND_SUCCEEDED_ON_DEVICE"]:
                                if ROOT_METRICS in a_value_obj:
                                    self._ws_update_key(a_value_obj, ROOT_METRICS, collected_keys)
                                    _LOGGER.debug(f"{self.vli}ws(): extracted '{ROOT_METRICS}' update from new 'success' state: {a_value_obj[ROOT_METRICS]}")

                                if "updateChargeProfilesCommand" == a_state_name:
                                    # we have a special handling for the 'updateChargeProfilesCommand'
                                    # -> when we receive a 'success' state, we will update our
                                    # energy_transfer_object...
                                    if self._ws_debounced_preferred_charge_times_refresh_task is not None and not self._ws_debounced_preferred_charge_times_refresh_task.done():
                                        self._ws_debounced_preferred_charge_times_refresh_task.cancel()
                                    _LOGGER.debug(f"{self.vli}ws(): updateChargeProfilesCommand -> triggering 'preferred_charge_times' data update (will be started in 30sec)")
                                    if self.coordinator is not None:
                                        self._ws_debounced_preferred_charge_times_refresh_task = self.coordinator.create_conf_entry_bg_task(
                                            self._ws_debounce_update_preferred_charge_times(), "_ws_debounce_update_preferred_charge_times")
                                    else:
                                        self._ws_debounced_preferred_charge_times_refresh_task = asyncio.create_task(
                                            self._ws_debounce_update_preferred_charge_times())

                        else:
                            _LOGGER.debug(f"{self.vli}ws(): new state (without toState) '{a_state_name}' arrived: {a_value_obj}")
                    else:
                        _LOGGER.debug(f"{self.vli}ws(): new state (without value) '{a_state_name}' arrived")

            # If we don't have states yet in the existing data, initialize it
            if a_root_key not in self._data_container:
                self._data_container[a_root_key] = {}

            # Update only the specific keys (e.g. if only one state is present) that are in the new data
            if hasattr(data_obj[a_root_key], "items"):
                for a_key_name, a_key_value in data_obj[a_root_key].items():
                    # for 'ROOT_METRICS' we must merge 'customMetrics' & 'configurations'
                    # and for 'ROOT_EVENTS' we must merge 'customEvents'
                    if ((a_root_key == ROOT_METRICS and (a_key_name == "customMetrics" or a_key_name == "configurations")) or
                            (a_root_key == ROOT_EVENTS and a_key_name == "customEvents")):
                        if a_key_name not in self._data_container[a_root_key]:
                            self._data_container[a_root_key][a_key_name] = {}
                        for a_sub_key_name, a_sub_key_value in a_key_value.items():
                            self._data_container[a_root_key][a_key_name][a_sub_key_name] = a_sub_key_value
                            collected_keys.append(f"{a_key_name}[{a_sub_key_name}]")
                    # for all other keys, we simply update the value
                    else:
                        self._data_container[a_root_key][a_key_name] = a_key_value
                        collected_keys.append(a_key_name)

            elif isinstance(data_obj[a_root_key], (str, Number)):
                self._data_container[a_root_key] = data_obj[a_root_key]
                collected_keys.append(a_root_key)

            if a_root_key == ROOT_UPDTIME:
                _LOGGER.debug(f"{self.vli}ws(): this is a 'heartbeat': {data_obj[a_root_key]} {collected_keys}")

            # new_date = self._data_container[ROOT_UPDTIME] if ROOT_UPDTIME in self._data_container else "unknown"
            # _LOGGER.info(f"{new_date} - {old_date} - {self.vli}ws(): updated '{a_root_key}'")
            return True

        return False

    # def _ws_update_key(self, data_obj, a_root_key, collected_keys):
    #     if a_root_key in data_obj:
    #
    #         # special handling for single state updates...
    #         if a_root_key == ROOT_STATES and len(data_obj[a_root_key]) == 1:
    #             a_state_name, a_state_obj = next(iter(data_obj[a_root_key].items()))
    #             if "value" in a_state_obj:
    #                 a_value_obj = a_state_obj["value"]
    #                 if "toState" in a_value_obj:
    #                     _LOGGER.debug(f"{self.vli}ws(): new state '{a_state_name}' arrived -> toState: {a_value_obj['toState']}")
    #                     if a_value_obj["toState"].lower() == "success":
    #                         if ROOT_METRICS in a_value_obj:
    #                             self._ws_update_key(a_value_obj, ROOT_METRICS, collected_keys)
    #                             _LOGGER.debug(f"{self.vli}ws(): extracted '{ROOT_METRICS}' update from new 'success' state: {a_value_obj[ROOT_METRICS]}")
    #                 else:
    #                     _LOGGER.debug(f"{self.vli}ws(): new state (without toState) '{a_state_name}' arrived: {a_value_obj}")
    #             else:
    #                 _LOGGER.debug(f"{self.vli}ws(): new state (without value) '{a_state_name}' arrived")
    #
    #         # core - merge recursive the dicts
    #         if a_root_key in self._data_container:
    #             self._ws_merge_dict_recursive(self._data_container[a_root_key], data_obj[a_root_key], collected_keys, prefix=None)
    #         else:
    #             self._data_container[a_root_key] = data_obj[a_root_key]
    #
    #         # just some post-processing (logging)
    #         if a_root_key == ROOT_UPDTIME:
    #             _LOGGER.info(f"{self.vli}ws(): this is a 'heartbeat': {data_obj[a_root_key]} {collected_keys}")
    #
    #         return True
    #     return False
    #
    # def _ws_merge_dict_recursive(self, target_dict, source_dict, collected_keys, prefix=""):
    #     """Recursively merge source_dict into target_dict while keeping existing keys in target_dict"""
    #     for key, value in source_dict.items():
    #         path = f"{prefix}.{key}" if prefix else key
    #         if hasattr(value, "items") and key in target_dict and hasattr(target_dict[key], "items"):
    #             # Both source and target have dict at this key - recursive merge
    #             self._ws_merge_dict_recursive(target_dict[key], value, collected_keys, path)
    #         else:
    #             # Either source or target isn't a dict, or key doesn't exist in target - overwriting
    #             target_dict[key] = value
    #             collected_keys.append(path)

    async def _ws_check_for_auth_token_refresh(self, ws):
        # check the age of auto auth_token... and if' it's near the expiry date, we should refresh it
        try:
            # this is just for my personal info...
            if self._ws_in_use_expires_at and time.time() + 45 > self._ws_in_use_expires_at:
                _LOGGER.debug(f"{self.vli}_ws_check_for_auth_token_refresh(): IN-USE auto token expires in less than 45 seconds - we might have already a new one?")

            if self.auto_expires_at and time.time() + 45 > self.auto_expires_at:
                _LOGGER.debug(f"{self.vli}_ws_check_for_auth_token_refresh(): auto token expires in less than 45 seconds - try to refresh")

                prev_token_data = {"access_token": self.access_token,
                                   "refresh_token": self.refresh_token,
                                   "expiry_date": self.expires_at,
                                   "auto_token": self.auto_access_token,
                                   "auto_refresh_token": self.auto_refresh_token,
                                   "auto_expiry_date": self.auto_expires_at}

                await self.refresh_auto_token_func(prev_token_data)

            # could be that another process has (also/already) refreshed the auto token...
            if self.auto_access_token is not None:
                if self.auto_access_token != self._ws_in_use_access_token:
                    _LOGGER.debug(f"{self.vli}_ws_check_for_auth_token_refresh(): auto token has been refreshed -> update websocket")
                    await ws.send_json({"accessToken": self.auto_access_token})
            else:
                _LOGGER.info(f"{self.vli}_ws_check_for_auth_token_refresh(): 'self.auto_access_token' is None (might be cause of 401 error), we will close the websocket connection and wait for the watchdog to reconnect")
                await self.ws_close(ws)

        except BaseException as e:
            _LOGGER.error(f"{self.vli}_ws_check_for_auth_token_refresh(): Error while refreshing auto token - {type(e).__name__} - {e}")

    async def ws_check_for_message_update_required(self):
        if not self._message_update_is_running:
            self._message_update_is_running = True
            try:
                update_interval = 0
                if self.coordinator is not None:
                    update_interval = int(self.coordinator.update_interval.total_seconds())

                # only request every 20 minutes for new messages...
                to_wait_till = self._LAST_MESSAGES_UPDATE + max(update_interval, 20 * 60)
                if to_wait_till < time.time():
                    _LOGGER.debug(f"{self.vli}ws_check_for_message_update_required(): a update of the messages is required [last update was: {round((time.time() - self._LAST_MESSAGES_UPDATE) / 60, 1)} min ago]")
                    # we need to update the messages...
                    msg_data = await self.req_messages()
                    if msg_data is not None:
                        self._data_container[ROOT_MESSAGES] = msg_data
                        self._ws_notify_for_new_data()
                    elif self._HAS_COM_ERROR:
                        # we have some communication issues when try to read messages - as long as the
                        # websocket is connected, we should not panic...
                        # we will still update the last messages update time... so that we don't hammer
                        # the backend with requests...
                        self._LAST_MESSAGES_UPDATE = time.time()
                else:
                    _LOGGER.debug(f"{self.vli}ws_check_for_message_update_required(): no update required [wait for: {round((to_wait_till - time.time())/60, 1)} min]")
            except BaseException as e:
                _LOGGER.debug(f"{self.vli}ws_check_for_message_update_required() caused: {type(e).__name__} - {e}")

            self._message_update_is_running = False

    def _ws_notify_for_new_data(self):
        if self._ws_debounced_update_task is not None and not self._ws_debounced_update_task.done():
            self._ws_debounced_update_task.cancel()
        if self.coordinator is not None:
            self._ws_debounced_update_task = self.coordinator.create_conf_entry_bg_task(
                self._ws_debounce_coordinator_update(), "_ws_debounce_coordinator_update")
        else:
            self._ws_debounced_update_task = asyncio.create_task(
                self._ws_debounce_coordinator_update())

    async def _ws_debounce_coordinator_update(self):
        if self.coordinator is not None:
            elapsed = time.time() - self._ws_LAST_NEW_DATA_NOTIFY
            if elapsed < self.coordinator._ws_data_update_notify_interval_in_seconds:
                await asyncio.sleep(self.coordinator._ws_data_update_notify_interval_in_seconds - elapsed)

            # we can't be sure that after our additional delay the coordinator might
            # be already None
            if self.coordinator is not None:
                self._ws_LAST_NEW_DATA_NOTIFY = time.time()
                self.coordinator.async_set_updated_data(self._data_container)

    # AFTER August 2026 - the 'req_status' should no longer be used - so this part of the code should be removed
    # async def _ws_debounce_full_data_refresh(self):
    #     try:
    #         # if the ignition state has changed to 'OFF', we will wait 30 seconds before we trigger the full refresh
    #         # this is to ensure that the vehicle has enough time to send all the last data updates - and that the vehicle
    #         # will be started again... (after a short break/delay)
    #         _LOGGER.debug(f"{self.vli}_ws_debounce_full_data_refresh(): started")
    #         await asyncio.sleep(30)
    #         count = 0
    #         while not self.status_updates_allowed and count < 11:
    #             _LOGGER.debug(f"{self.vli}_ws_debounce_full_data_refresh(): waiting for status updates to be allowed... retry: {count}")
    #             count += 1
    #             await asyncio.sleep(random.uniform(2, 30))
    #
    #         _LOGGER.debug(f"{self.vli}_ws_debounce_full_data_refresh(): starting the full update now")
    #         updated_data = await self.update_all_manually_this_is_deprecated_and_should_not_be_called()
    #         if updated_data is not None and self.coordinator is not None:
    #             self.coordinator.async_set_updated_data(self._data_container)
    #
    #     except CancelledError:
    #         _LOGGER.debug(f"{self.vli}_ws_debounce_full_data_refresh(): was canceled - all good")
    #     except BaseException as ex:
    #         _LOGGER.warning(f"{self.vli}_ws_debounce_full_data_refresh(): Error during full data refresh - {type(ex).__name__} - {ex}")

    async def _ws_debounced_update_remote_climate(self):
        try:
            _LOGGER.debug(f"{self.vli}_ws_debounced_update_remote_climate(): started")
            await asyncio.sleep(5)
            await self.update_remote_climate_int()
            if self.coordinator is not None:
                self.coordinator.async_set_updated_data(self._data_container)
        except CancelledError:
            _LOGGER.debug(f"{self.vli}_ws_debounced_update_remote_climate(): was canceled - all good")
        except BaseException as ex:
            _LOGGER.warning(f"{self.vli}_ws_debounced_update_remote_climate(): Error during remote climate data refresh - {type(ex).__name__} - {ex}")

    async def ws_close(self, ws):
        """Close the WebSocket connection cleanly."""
        _LOGGER.debug(f"{self.vli}ws_close(): for {self.vin} called")
        self.ws_connected = False
        if ws is not None:
            try:
                await ws.close()
                _LOGGER.debug(f"{self.vli}ws_close(): connection closed successfully")
            except BaseException as e:
                _LOGGER.info(f"{self.vli}ws_close(): Error closing WebSocket connection: {type(e).__name__} - {e}")
            finally:
                ws = None
        else:
            _LOGGER.debug(f"{self.vli}ws_close(): No active WebSocket connection to close (ws is None)")

    def ws_check_last_update(self) -> bool:
        if self._ws_LAST_UPDATE + 50 > time.time():
            _LOGGER.debug(f"{self.vli}ws_check_last_update(): all good! [last update: {int(time.time()-self._ws_LAST_UPDATE)} sec ago]")
            return True
        else:
            _LOGGER.info(f"{self.vli}ws_check_last_update(): force reconnect...")
            return False

    async def update_users_garage_info(self):
        _LOGGER.debug(f"{self.vli}call_on_init(): request users garage data...")
        self._cached_vehicles_data = await self.req_vehicles()
        return self._cached_vehicles_data

    # fetching the main data via classic requests...
    async def update_all_manually_this_is_deprecated_and_should_not_be_called(self):
        data = await self.req_status_deprecated_to_not_use()
        if data is not None:
            await self._update_others(data)
        return data

    async def _update_others(self, data):
        # Temporarily removed due to Ford backend API changes
        # data["guardstatus"] = await self.hass.async_add_executor_job(self.guard_status)
        msg_data = await self.req_messages()
        if msg_data is not None:
            data[ROOT_MESSAGES] = msg_data

        # only update vehicle data if not present yet
        if self._cached_vehicles_data is None or len(self._cached_vehicles_data) == 0:
            _LOGGER.debug(f"{self.vli}_update_others(): request vehicle data...")
            self._cached_vehicles_data = await self.req_vehicles()

        if self._cached_vehicles_data is not None and len(self._cached_vehicles_data) > 0:
            data[ROOT_VEHICLES] = self._cached_vehicles_data

            if not self._vehicle_options_init_complete:
                if isinstance(self._cached_vehicles_data, list):
                    # after API-Change FordPassApp 6.20.0
                    for a_veh_obj in self._cached_vehicles_data:
                        if self.vin == a_veh_obj.get("vin", "vin-unknown"):
                            tmp_cap = a_veh_obj.get("capabilities", None)
                            if not tmp_cap:
                                _LOGGER.debug(f"{self.vli}Skipping vehicle {self.vin} due to missing capabilities")
                                continue

                            nn_capabilities_obj = NonNullDict(tmp_cap)

                            # store the vehicle image URL...
                            tmp_profile = a_veh_obj.get("profile", None)
                            if tmp_profile:
                                self._vehicle_image_url = tmp_profile.get("vehicleImage", None)

                            # we must check if the vehicle supports 'remote climate control'...
                            if hasattr(self.coordinator, "_force_REMOTE_CLIMATE_CONTROL") and self.coordinator._force_REMOTE_CLIMATE_CONTROL:
                                self._remote_climate_control_supported = True
                                self._remote_climate_control_forced = True
                            else:
                                self._remote_climate_control_forced = False
                                if "remoteClimateControl" in nn_capabilities_obj:
                                    self._remote_climate_control_supported = nn_capabilities_obj.none_null_get("remoteClimateControl", "").lower() == "display"
                                elif "remoteHeatingCooling" in nn_capabilities_obj:
                                    self._remote_climate_control_supported = nn_capabilities_obj.none_null_get("remoteHeatingCooling", "").lower() == "display"
                                else:
                                    self._remote_climate_control_supported = False

                            if "showEVBatteryLevel" in nn_capabilities_obj:
                                self._preferred_charge_times_supported = nn_capabilities_obj.none_null_get("showEVBatteryLevel", False)
                                #self._energy_transfer_status_supported = a_vehicle_profile["showEVBatteryLevel"]
                                # I would like to have a more specific check here...
                                self._energy_transfer_logs_supported = nn_capabilities_obj.none_null_get("showEVBatteryLevel", False)
                            else:
                                self._preferred_charge_times_supported = False
                                self._energy_transfer_status_supported = False
                                self._energy_transfer_logs_supported = False

                            if "plugAndCharge" in nn_capabilities_obj:
                                self._plug_and_charge_supported = nn_capabilities_obj.none_null_get("plugAndCharge", "").lower() == "display"
                            else:
                                self._plug_and_charge_supported = False

                            # 2026/12/20 bapirex-TODx:
                            # this is for sure not the right CHECK in order to verify if the integration should
                            # provide 'wallbox' functionality - so I do hardcode this to FALSE
                            # @aminorjourney | @SquidBytes if you would like to temper with the current code
                            # HERE is your starting point (of course you must either hardcode this to True for
                            # testing - or (way more appriciated) find an attribute which indicates the Ford app
                            # to show the additional controls.
                            # self._wallbox_supported = nn_capabilities_obj.none_null_get("showEVBatteryLevel", False)
                            self._wallbox_supported = False

                            # tripAndChargeLogs is not present in the 'a_vehicle_profile'
                            # if "tripAndChargeLogs" in a_vehicle_profile:
                            #     val = a_vehicle_profile["tripAndChargeLogs"]
                            #     if (isinstance(val, bool) and val) or val.upper() == "DISPLAY":
                            #         _LOGGER.warning(f"AAA: {val}")
                            #         self._energy_transfer_logs_supported = True
                            #     else:
                            #         _LOGGER.warning(f"BBB: {val}")
                            #         self._energy_transfer_logs_supported = False
                            # else:
                            #     _LOGGER.warning(f"CCC: {a_vehicle_profile}")
                            #     self._energy_transfer_logs_supported = False

                            # ok record that we do not read the vehicle profile data again - since the init for this
                            # VIN is completed...
                            self._vehicle_options_init_complete = True
                            break

        # only update remote climate data if not present yet
        if self._remote_climate_control_supported:
            if self._cached_rcc_data is None or len(self._cached_rcc_data) == 0:
                _LOGGER.debug(f"{self.vli}_update_others(): request 'remote climate control' data...")
                self._cached_rcc_data = await self.req_remote_climate()

            if self._cached_rcc_data and len(self._cached_rcc_data) > 0:
                data[ROOT_REMOTE_CLIMATE_CONTROL] = self._cached_rcc_data

        # only update energy-status if not present yet
        if self._preferred_charge_times_supported:
            if self._cached_pct_data is None or len(self._cached_pct_data) == 0:
                _LOGGER.debug(f"{self.vli}_update_others(): request 'preferred_charge_times' data...")
                self._cached_pct_data = await self.req_preferred_charge_times()

            if self._cached_pct_data and len(self._cached_pct_data) > 0:
                data[ROOT_PREFERRED_CHARGE_TIMES] = self._cached_pct_data

        if self._energy_transfer_status_supported:
            if self._cached_ets_data is None or len(self._cached_ets_data) == 0:
                _LOGGER.debug(f"{self.vli}_update_others(): request 'energy_transfer_status' data...")
                self._cached_ets_data = await self.req_energy_transfer_status()

            if self._cached_ets_data and len(self._cached_ets_data) > 0:
                data[ROOT_ENERGY_TRANSFER_STATUS] = self._cached_ets_data

        # when we are e EV vehicle, then we get the last 20 entries from the energy_transfer_logs
        if self._energy_transfer_logs_supported:
            if self._cached_etl_data is None or len(self._cached_etl_data) == 0:
                _LOGGER.debug(f"{self.vli}_update_others(): request 'energy_transfer_logs' data...")
                self._cached_etl_data = await self.req_energy_transfer_logs(num_of_entries=20)

            if self._cached_etl_data and len(self._cached_etl_data) > 0:
                data[ROOT_ENERGY_TRANSFER_LOGS] = self._cached_etl_data

        # Ford Wallbox / Charge Station (EV/PHEV only; disables itself if no chargers linked)
        # MARQ24: -> self._wallbox_supported will be hardcoded to False till a human will
        # review the current wallbox implementation code...
        if self._wallbox_supported:
            if self._cached_wallbox_data is None:
                _LOGGER.debug(f"{self.vli}_update_others(): request 'wallbox' data...")
                self._cached_wallbox_data = await self.req_wallbox_data()
                if not self._cached_wallbox_data:
                    self._wallbox_supported = False

            if self._cached_wallbox_data:
                data[ROOT_WALLBOX] = self._cached_wallbox_data

        # MARQ24: INSTEAD of fetching PNC and OTA-Details data each restart we might like to offer a
        # service that is able to read this data and provide it to the user "on individual request"

        # Plug & Charge status (EV/PHEV only) - we MUSt find a balanced
        # update strategy (just loading the data with each restart does
        # not feel good...)
        # if self._plug_and_charge_supported:
        #     if self._cached_pnc_data is None or len(self._cached_pnc_data) == 0:
        #         _LOGGER.debug(f"{self.vli}_update_others(): request 'pnc_status' data...")
        #         self._cached_pnc_data = await self.req_plug_and_charge_status()
        #     if self._cached_pnc_datais and len(self._cached_pnc_datais) > 0:
        #         data[ROOT_PLUG_AND_CHARGE] = self._cached_pnc_data

        # # OTA software details & release notes (cached once per session)
        # if self._cached_ota_data is None:
        #     _LOGGER.debug(f"{self.vli}_update_others(): request 'ota_details' data...")
        #     self._cached_ota_data = await self.req_ota_details()
        # if self._cached_ota_data:
        #     data[ROOT_OTA_RELEASE_NOTES] = self._cached_ota_data

        # ok finally store the data in our main data container...
        self._data_container = data

    async def update_remote_climate_int(self):
        # only update remote climate data if not present yet
        if self._remote_climate_control_supported:
            _LOGGER.debug(f"{self.vli}update_remote_climate_int(): request 'remote climate control' data...")
            self._cached_rcc_data = await self.req_remote_climate()

            if self._cached_rcc_data is not None and len(self._cached_rcc_data) > 0:
                self._data_container[ROOT_REMOTE_CLIMATE_CONTROL] = self._cached_rcc_data

    async def update_preferred_charge_times_int(self):
        # only update remote climate data if not present yet
        if self._preferred_charge_times_supported:
            _LOGGER.debug(f"{self.vli}update_preferred_charge_times_int(): request 'preferred_charge_times' data...")
            self._cached_pct_data = await self.req_preferred_charge_times()

            if self._cached_pct_data is not None and len(self._cached_pct_data) > 0:
                self._data_container[ROOT_PREFERRED_CHARGE_TIMES] = self._cached_pct_data
                return True

        return False

    async def update_energy_transfer_status_int(self):
        # only update remote climate data if not present yet
        if self._energy_transfer_status_supported:
            _LOGGER.debug(f"{self.vli}update_energy_transfer_status_int(): request 'energy_transfer_status' data...")
            self._cached_ets_data = await self.req_energy_transfer_status()

            if self._cached_ets_data is not None and len(self._cached_ets_data) > 0:
                self._data_container[ROOT_ENERGY_TRANSFER_STATUS] = self._cached_ets_data
                return True

        return False

    def get_last_etl(self):
        if self._cached_etl_data is not None and "energyTransferLogs" in self._cached_etl_data:
            etl_list = self._cached_etl_data["energyTransferLogs"]
            if len(etl_list) > 0:
                return etl_list[0].get("id")
        return None

    async def update_energy_transfer_logs_int(self, update_coordinator:bool=False):
        if not self._energy_transfer_logs_supported:
            return False

        _LOGGER.debug(f"{self.vli}update_energy_transfer_logs_int(): request 'energy_transfer_logs' data...")
        previous_data = self._data_container.get(ROOT_ENERGY_TRANSFER_LOGS)
        previous_entries = previous_data.get("energyTransferLogs", []) if isinstance(previous_data, dict) else []
        new_etl_data = await self.req_energy_transfer_logs(num_of_entries=5)

        if not isinstance(new_etl_data, dict):
            return False

        new_entries = new_etl_data.get("energyTransferLogs")
        if not isinstance(new_entries, list) or not new_entries:
            return False

        # Keep Ford's newest-first order, prefer the freshly fetched entry for duplicate IDs,
        # and retain older cached history up to the existing 50-entry limit.
        merged_entries = []
        seen_ids = set()
        for entry in [*new_entries, *previous_entries]:
            if not isinstance(entry, dict):
                continue
            entry_id = entry.get("id")
            if entry_id is not None:
                if entry_id in seen_ids:
                    continue
                seen_ids.add(entry_id)
            merged_entries.append(entry)
            if len(merged_entries) >= 50:
                break

        new_etl_data["energyTransferLogs"] = merged_entries
        self._cached_etl_data = new_etl_data
        self._data_container[ROOT_ENERGY_TRANSFER_LOGS] = new_etl_data

        if update_coordinator and self.coordinator is not None:
            self.coordinator.async_set_updated_data(self._data_container)

        return True

    async def update_wallbox_int(self, update_coordinator: bool = False) -> bool:
        if not self._wallbox_supported:
            return False

        _LOGGER.debug(f"{self.vli}update_wallbox_int(): request 'wallbox' data...")
        updated = await self.req_wallbox_data()
        if not updated:
            return False

        self._cached_wallbox_data = updated
        self._data_container[ROOT_WALLBOX] = updated

        if update_coordinator and self.coordinator is not None:
            self.coordinator.async_set_updated_data(self._data_container)

        return True

    async def _ws_debounce_update_preferred_charge_times(self):
        if self._preferred_charge_times_supported or self._energy_transfer_status_supported:
            try:
                _LOGGER.debug(f"{self.vli}_ws_debounce_update_preferred_charge_times(): started")
                await asyncio.sleep(30)
                if self._preferred_charge_times_supported:
                    _LOGGER.debug(f"{self.vli}_ws_debounce_update_preferred_charge_times(): starting the 'update_preferred_charge_times_int()' update now")
                    success_times = await self.update_preferred_charge_times_int()
                else:
                    success_times = True

                if self._energy_transfer_status_supported:
                    _LOGGER.debug(f"{self.vli}_ws_debounce_update_preferred_charge_times(): starting the 'update_energy_transfer_status_int()' update now")
                    success_energy = (await self.update_energy_transfer_status_int())
                else:
                    success_energy = True

                if success_times and success_energy and self.coordinator is not None:
                    self.coordinator.async_set_updated_data(self._data_container)

            except CancelledError:
                _LOGGER.debug(f"{self.vli}_ws_debounce_update_preferred_charge_times(): was canceled - all good")
            except BaseException as ex:
                _LOGGER.warning(f"{self.vli}_ws_debounce_update_preferred_charge_times(): Error during 'preferred_charge_times' data refresh - {type(ex).__name__} - {ex}")


    async def _ws_debounced_update_energy_transfer_logs(self, limited_retries:bool=False):
        if not self._energy_transfer_logs_supported:
            return
        try:
            _LOGGER.debug(f"{self.vli}ETL: starting first update in 5 minutes")
            previous_etl_id = self.get_last_etl()

            # when we at not 100% sure, if the vehicle was previously in charge state,
            # then we do fewer attempts to get updated data from the transfer log...
            two_hour_retries = 1 if limited_retries else 4
            eight_hour_retries = 1 if limited_retries else 3

            data_updated = False
            # first: wait 5 minutes, second: wait 15 min, third: wait 40 min, then every 2 hours, then every 8 hours
            for attempt, delay in enumerate([300, 900, 2400] +
                                            [7200] * two_hour_retries +
                                            [28800] * eight_hour_retries, start=1):

                # I want to sleep a bit randomly here (from 95% to 125% of the delay) - so that
                # the Ford backend might not consider this as some sort of automated update -
                # but that might be stupid idea at all (I mean request the same data again and
                # again just hoping that at one point in time the backend has new data for us)
                # Instead, it would be cool if there is some sort of "event" letting us know that
                # the ETL was finally updated :-/
                await asyncio.sleep(int(delay * random.uniform(0.95, 1.25)))

                if not self._car_session_state.has_newer_charging_in_progress_than_etl_refresh_has_been_requested():
                    _LOGGER.info(f"{self.vli}ETL: cancel update attempts since '_car_session_state' have another charging session after the etl has been requested [attempt {attempt}/10]")
                    break

                try:
                    _LOGGER.debug(f"{self.vli}ETL: starting the 'update_energy_transfer_logs_int()' update now [attempt {attempt}/10]")
                    success = await self.update_energy_transfer_logs_int()
                except Exception as ex:
                    _LOGGER.info(f"{self.vli}ETL request failed [attempt {attempt}/10]: {type(ex).__name__} - {ex}")
                    continue

                if not success:
                    continue

                new_etl_id = self.get_last_etl()
                if new_etl_id is None:
                    continue

                if new_etl_id != previous_etl_id:
                    data_updated = True
                    _LOGGER.debug(f"{self.vli}ETL updated successfully: {new_etl_id}")
                    if self.coordinator is not None:
                        self.coordinator.async_set_updated_data(self._data_container)
                    break

                _LOGGER.debug(f"{self.vli}ETL ID unchanged [attempt {attempt}/10]")

            if data_updated:
                _LOGGER.debug(f"{self.vli}ETL update succeeded after {attempt} attempts")
            else:
                _LOGGER.info(f"{self.vli}ETL update gave up after {attempt} attempts")

        except CancelledError:
            _LOGGER.debug(f"{self.vli}ETL update cancelled")
            raise
        finally:
            # in any case, we will update the car session state to indicate that the ETL update
            # process has completed (success or failure)
            self._car_session_state.update_etl_success()

    # async def _ws_debounce_update_energy_transfer_logs_org(self, counter:int=0):
    #     if not self._energy_transfer_logs_supported:
    #         return
    #     try:
    #         _LOGGER.debug(f"{self.vli}_ws_debounce_update_energy_transfer_logs(): starting update in 5 minutes (counter: {counter})")
    #         # we will wait 5 minutes before we request the new energy_transfer_logs!
    #         await asyncio.sleep(300)
    #         if self._energy_transfer_logs_supported:
    #             # extracting the current 'energy_transfer_logs' id - so that we can check if there is a new entry after the update
    #             _LOGGER.debug(f"{self.vli}_ws_debounce_update_energy_transfer_logs(): starting the 'update_energy_transfer_logs_int()' update now")
    #             _, previous_etl_data_id = self.get_last_etl()
    #             success = await self.update_energy_transfer_logs_int()
    #
    #             new_etl_data_id = None
    #             if success:
    #                 _, new_etl_data_id = self.get_last_etl()
    #                 self.coordinator.async_set_updated_data(self._data_container)
    #
    #             # might not be smart to automatically trigger another "try" here - since it could be that the car was
    #             # just disconnected - but there was no charging session at all!
    #
    #             # # ok - if the 'energy_transfer_logs' data has not changed, we will try again in 5 minutes (max 5 times)
    #             # if new_etl_data_id is not None and new_etl_data_id == previous_etl_data_id:
    #             #     _LOGGER.debug(f"{self.vli}_ws_debounce_update_energy_transfer_logs(): no new 'energy_transfer_logs' data - will try again in 3 minutes (counter: {counter})")
    #             #     if counter < 5:
    #             #         # if there was no update of the energy_transfer_logs, we will try again in 3 minutes (max 5 times)
    #             #         self._ws_debounced_energy_transfer_logs_refresh_task = asyncio.create_task(self._ws_debounce_update_energy_transfer_logs(counter=counter+1))
    #
    #     except CancelledError:
    #         _LOGGER.debug(f"{self.vli}_ws_debounce_update_energy_transfer_logs(): was canceled - all good")
    #     except BaseException as ex:
    #         _LOGGER.warning(f"{self.vli}_ws_debounce_update_energy_transfer_logs(): Error during 'energy_transfer_logs' data refresh - {type(ex).__name__} - {ex}")

    # ***********************************************************
    # ***********************************************************
    # ***********************************************************

    async def request_vehicle_image_bytes(self, url):
        _LOGGER.debug(f"{self.vli}request_vehicle_image_bytes(): {url}")
        try:
            headers = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
            }
            async with self.session.get(url, headers=headers) as response:
                if response.status == 200:
                    content_type = response.headers.get("content-type")
                    return content_type, await response.read()

        except (aiohttp.ClientError, TimeoutError) as exc:
            _LOGGER.debug(f"{self.vli}request_vehicle_image_bytes caused: {type(exc).__name__} - {exc}")

        return None


    # with com.ford.fordpass 6.20.0 there are no request to
    # https://api.autonomic.ai/v1beta/telemetry/sources/fordpass/vehicles/{vin}?lrdt=01-01-1970 00:00:00
    # any longer - so we SHOULD REMOVE this... at least don't use it by default
    async def req_status_deprecated_to_not_use(self, do_as_post=False, show_warning=True):
        """Get Vehicle status from API"""
        if show_warning:
            _LOGGER.warning(f"{self.vli}req_status_deprecated_to_not_use() CALLED - the URL might not be available in the future! - Please share this as an issue @ GitHub - TIA", stack_info=True)

        global _AUTO_FOUR_NULL_ONE_COUNTER
        try:
            # API-Reference?!
            # https://www.high-mobility.com/car-api/ford-data-api
            # https://github.com/mlaanderson/fordpass-api-doc

            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}req_status(): [as POST? {do_as_post}] - COMM ERROR")
                return None
            else:
                _LOGGER.debug(f"{self.vli}req_status(): [as POST? {do_as_post}] - auto_access_token exist? {self.auto_access_token is not None}")
                if self.auto_access_token is None:
                    return None

            if do_as_post:
                # 2026/04/09 @bapirex THIS is currently not working for me [from GERMANY]
                # {"code":502,"error":"bad gateway","message":"A TMC service returned an invalid response","messageTemplate":"A TMC service returned an invalid response","timestamp":"2026-04-09T10:07:31.960128Z","referenceId":"ID-HERE"}

                # The FordPass app uses POST to the v1beta :query endpoint with an
                # includeMetrics body, not GET to v1. Using GET /v1/ is a detectable
                # difference that Ford could use to identify non-app API clients.
                headers_state = {
                    **apiHeaders,
                    "Authorization": f"Bearer {self.auto_access_token}",
                    #"Application-Id": self.app_id, # AUTONOMIC Endpoints don't need the Application-Id
                }
                telemetry_body = {
                    "includeMetrics": [
                        "metrics",
                        "customMetrics",
                        "configurations",
                        "states",
                        "events",
                        "commands",
                        "messages",
                    ]
                }
                response_state = await self.session.post(
                    f"{AUTONOMIC_BETA_URL}/telemetry/sources/fordpass/vehicles/{self.vin}:query",
                    headers=headers_state,
                    data=json.dumps(telemetry_body),
                    timeout=self.timeout
                )
            else:
                # the classic way as GET...
                headers_state = {
                    **apiHeaders,
                    "Authorization": f"Bearer {self.auto_access_token}",
                    #"Application-Id": self.app_id, # AUTONOMIC Endpoints don't need the Application-Id
                }
                params_state = {
                    "lrdt": "01-01-1970 00:00:00"
                }
                response_state = await self.session.get(
                    f"{AUTONOMIC_URL}/telemetry/sources/fordpass/vehicles/{self.vin}",
                    params=params_state,
                    headers=headers_state,
                    timeout=self.timeout
                )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_state.request_info.method} {response_state.request_info.url}")

            if response_state.status == 200:
                # ok first resetting the counter for 401 errors (if we had any)
                _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] = 0

                result_state = await response_state.json()
                await self._local_logging(response_state, "state", result_state)
                return result_state
            elif response_state.status == 401:
                _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] += 1
                if _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                    _LOGGER.error(f"{self.vli}req_status(): [as POST? {do_as_post}] status_code: 401 - mark_re_auth_required()")
                    self.mark_re_auth_required()
                else:
                    (_LOGGER.warning if _AUTO_FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}req_status(): [as POST? {do_as_post}] status_code: 401 - AUTO counter: {_AUTO_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)
                return None
            elif response_state.status == 403:
                try:
                    msg = await response_state.json()
                    if msg is not None and "error" in msg and msg.get("error", "").upper() == "FORBIDDEN":
                        if "message" in msg and "NOT AUTHORIZED TO PERFORM" in msg.get("message", "").upper():
                            _LOGGER.error(f"{self.vli}The vehicle with the VIN '{self.vin}' is not authorized in FordPass - user action required!")
                            return {ROOT_METRICS: {}}

                    # if the message is not the 'NOT AUTHORIZED', then we at least must also return the
                    # default error
                    _LOGGER.debug(f"{self.vli}req_status(): [as POST? {do_as_post}] status_code: 403 - response: '{msg}'")
                    self._HAS_COM_ERROR = True
                    return None
                except BaseException as e:
                    _LOGGER.debug(f"{self.vli}req_status(): [as POST? {do_as_post}] status_code: 403 - Error while handle 'response' - {type(e).__name__} - {e}")
                    self._HAS_COM_ERROR = True
                    return None
                pass
            else:
                _LOGGER.info(f"{self.vli}req_status(): [as POST? {do_as_post}] status_code : {response_state.status} - {response_state.real_url} - Received response: {await response_state.text()}")
                self._HAS_COM_ERROR = True
                return None

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}req_status(): [as POST? {do_as_post}] Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}req_status(): [as POST? {do_as_post}] RuntimeError - Session was closed occurred - but a new Session could be generated")
            self._HAS_COM_ERROR = True
            return None

    async def req_messages(self):
        """Get Vehicle messages from API"""
        global _FOUR_NULL_ONE_COUNTER
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}messages() - COMM ERROR")
                return None
            else:
                _LOGGER.debug(f"{self.vli}messages() - access_token exist? {self.access_token is not None}")
                if self.access_token is None:
                    return None

            headers_msg = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
            }
            response_msg = await self.session.get(f"{FORD_FOUNDATIONAL_API}/messagecenter/v3/messages", headers=headers_msg, timeout=self.timeout)
            _LOGGER.debug(f"{self.vli}REQUEST: {response_msg.request_info.method} {response_msg.request_info.url}")

            if response_msg.status == 200:
                # ok first resetting the counter for 401 errors (if we had any)
                _FOUR_NULL_ONE_COUNTER[self.vin] = 0

                result_msg = await response_msg.json()
                await self._local_logging(response_msg, "msg", result_msg)

                self._LAST_MESSAGES_UPDATE = time.time()
                return result_msg["result"]["messages"]
            elif response_msg.status == 401:
                _FOUR_NULL_ONE_COUNTER[self.vin] += 1
                if _FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                    _LOGGER.error(f"{self.vli}req_messages(): status_code: 401 - mark_re_auth_required()")
                    self.mark_re_auth_required()
                else:
                    (_LOGGER.warning if _FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}req_messages(): status_code: 401 - counter: {_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)
                return None
            else:
                _LOGGER.info(f"{self.vli}req_messages(): status_code: {response_msg.status} - {response_msg.real_url} - Received response: {await response_msg.text()}")
                self._HAS_COM_ERROR = True
                return None

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}req_messages(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}req_messages(): RuntimeError - Session was closed occurred - but a new Session could be generated")
            self._HAS_COM_ERROR = True
            return None

    async def delete_messages(self, delete_list: list = None):
        """Get Vehicle messages from API"""
        global _FOUR_NULL_ONE_COUNTER
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}delete_messages() - COMM ERROR")
                return None
            else:
                _LOGGER.debug(f"{self.vli}delete_messages() - access_token exist? {self.access_token is not None}")
                if self.access_token is None:
                    return None

            headers_msg = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
            }

            post_data = {
                "messageIds": delete_list
            }
            response_msg = await self.session.delete(f"{FORD_FOUNDATIONAL_API}/messagecenter/v3/user/messages", data=json.dumps(post_data), headers=headers_msg, timeout=self.timeout)
            _LOGGER.debug(f"{self.vli}REQUEST: {response_msg.request_info.method} {response_msg.request_info.url}")

            if response_msg.status == 200:
                # ok first resetting the counter for 401 errors (if we had any)
                _FOUR_NULL_ONE_COUNTER[self.vin] = 0
                result_msg = await response_msg.json()
                _LOGGER.debug(f"{self.vli}delete_messages(): Deleted messages response: {result_msg}")
                self._LAST_MESSAGES_UPDATE = 0
                return True
            elif response_msg.status == 401:
                _FOUR_NULL_ONE_COUNTER[self.vin] += 1
                if _FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                    _LOGGER.error(f"{self.vli}delete_messages(): status_code: 401 - mark_re_auth_required()")
                    self.mark_re_auth_required()
                else:
                    (_LOGGER.warning if _FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}delete_messages(): status_code: 401 - counter: {_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)
                return None
            else:
                _LOGGER.info(f"{self.vli}delete_messages(): status_code: {response_msg.status} - {response_msg.real_url} - Received response: {await response_msg.text()}")
                self._HAS_COM_ERROR = True
                return None

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}delete_messages(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}delete_messages(): RuntimeError - Session was closed occurred - but a new Session could be generated")
            self._HAS_COM_ERROR = True
            return None

    async def req_vehicles(self, retry:int=0):
        """Get the vehicle list from the ford account"""
        global _FOUR_NULL_ONE_COUNTER
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}req_vehicles(): - COMM ERROR")
                return None
            else:
                _LOGGER.debug(f"{self.vli}req_vehicles(): access_token exist? {self.access_token is not None}")
                if self.access_token is None:
                    return None

            headers_veh = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
                "countryCode": self.countrycode,
                "locale": self.locale_code
            }

            # after August 2026 get a single car..
            # data_veh = {
            #     "vin": self.vin
            # }
            # response_veh = await self.session.post(
            #     f"{FORD_VEHICLE_API}/fpcpl-user-garage-service/v1/user/garage/vehicle",
            #     headers=headers_veh,
            #     data=json.dumps(data_veh),
            #     timeout=self.timeout
            # )

            # after API-Change FordPassApp 6.20.0
            response_veh = await self.session.get(
                f"{FORD_VEHICLE_API}/fpcpl-user-garage-service/v1/user/garage",
                headers=headers_veh,
                timeout=self.timeout
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_veh.request_info.method} {response_veh.request_info.url}")

            if response_veh.status == 207 or response_veh.status == 200:
                # ok first resetting the counter for 401 errors (if we had any)
                _FOUR_NULL_ONE_COUNTER[self.vin] = 0

                result_veh = await response_veh.json()
                await self._local_logging(response_veh, "veh", result_veh)

                # creating our logger id for the vehicle...
                if "@" in self.vli:
                    if result_veh is not None:
                        if isinstance(result_veh, list):
                            # after API-Change FordPassApp 6.20.0
                            for a_new_veh_obj in result_veh:
                                if self.vin == a_new_veh_obj.get("vin", "vin-unknown"):
                                    new_vli = f"[{a_new_veh_obj.get('profile', {}).get('model', 'unknown-model')}] "
                                    self.vli = new_vli
                                    if self._car_session_state is not None:
                                        self._car_session_state.vli = new_vli
                                    break

                return result_veh

            elif response_veh.status == 401:
                _FOUR_NULL_ONE_COUNTER[self.vin] += 1
                if _FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                    _LOGGER.error(f"{self.vli}req_vehicles(): status_code: 401 - mark_re_auth_required()")
                    self.mark_re_auth_required()
                else:
                    (_LOGGER.warning if _FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}req_vehicles(): status_code: 401 - counter: {_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)

                return None
            elif response_veh.status == 404:
                _LOGGER.warning(f"{self.vli}req_vehicles(): status_code: 404? - WFT")
                # we should use some restored VEH-data ?!
                return None
            else:
                _LOGGER.info(f"{self.vli}req_vehicles: status_code: {response_veh.status} - {response_veh.real_url} - Received response: '{await response_veh.text()}'")
                self._HAS_COM_ERROR = True
                return None

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}req_vehicles(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
                if retry < 5:
                    new_retry = retry + 1
                    await asyncio.sleep(random.uniform(0.2, 1.5))
                    return await self.req_vehicles(new_retry)
            else:
                _LOGGER.info(f"{self.vli}req_vehicles(): RuntimeError - Session was closed occurred - but a new Session could be generated")

            self._HAS_COM_ERROR = True
            return None

    async def req_vehicles_inventory_check_int(self):
        # The FordPass app calls the vehicle inventory endpoint shortly BEFORE or AFTER
        # opening a WebSocket connection. This validates the vehicle is authorized and
        # mimics the app's API call sequence (a behavioral fingerprint).
        try:
            inv_headers = {
                **defaultHeadersDec2026,
                "Authorization": f"Bearer {self.auto_access_token}",
                #"Host": "api.autonomic.ai"
            }
            response_inv = await self.session.get(
                f"{AUTONOMIC_URL}/inventory/vehicles:getByVin",
                params={"vin": self.vin, "includeRelations": "groups"},
                headers=inv_headers,
                timeout=self.timeout,
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_inv.request_info.method} {response_inv.request_info.url}")

            if 200 <= response_inv.status <= 205:
                inventory_data = await response_inv.json()
                await self._local_logging(response_inv, "inventory_vehicles", inventory_data)
                _LOGGER.debug(f"{self.vli}req_vehicles_inventory_check_int() - successful (no clue what to do with this data yet)")
                return True
            else:
                _LOGGER.info(f"{self.vli}req_vehicles_inventory_check_int() - inventory pre-check returned {response_inv.status}")
                return False

        except Exception as e:
            _LOGGER.warning(f"{self.vli}req_vehicles_inventory_check_int() - inventory pre-check failed: {e}")
            return False

    async def req_remote_climate(self):
        global _FOUR_NULL_ONE_COUNTER
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}req_remote_climate(): COMM ERROR")
                return None
            else:
                _LOGGER.debug(f"{self.vli}req_remote_climate(): access_token exist? {self.access_token is not None}")
                if self.access_token is None:
                    return None

            headers_veh = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id
            }
            data_veh = {
                "vin": self.vin
            }
            response_rcc = await self.session.post(
                f"{FORD_VEHICLE_API}/rcc/profile/status",
                headers=headers_veh,
                data=json.dumps(data_veh),
                timeout=self.timeout
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_rcc.request_info.method} {response_rcc.request_info.url}")

            if response_rcc.status == 200:
                # ok first resetting the counter for 401 errors (if we had any)
                _FOUR_NULL_ONE_COUNTER[self.vin] = 0

                result_rcc = await response_rcc.json()

                try:
                    # check if there is a 'profile' in the result... and if not, we will create a default one!
                    a_profiles_obj = result_rcc.get("rccUserProfiles", [])
                    if a_profiles_obj is None or not isinstance(a_profiles_obj, Iterable) or len(a_profiles_obj) == 0:
                        if self._remote_climate_control_forced:
                            _LOGGER.info(f"{self.vli}req_remote_climate(): creating a default 'remote climate control' profile for the vehicle")
                            result_rcc["rccUserProfiles"] = [
                                {"preferenceType": "RccHeatedWindshield_Rq", "preferenceValue": "Off"},
                                {"preferenceType": "RccRearDefrost_Rq", "preferenceValue": "Off"},
                                {"preferenceType": "RccHeatedSteeringWheel_Rq", "preferenceValue": "Off"},
                                {"preferenceType": "RccLeftFrontClimateSeat_Rq", "preferenceValue": "Off"},
                                {"preferenceType": "RccLeftRearClimateSeat_Rq", "preferenceValue": "Off"},
                                {"preferenceType": "RccRightFrontClimateSeat_Rq", "preferenceValue": "Off"},
                                {"preferenceType": "RccRightRearClimateSeat_Rq", "preferenceValue": "Off"},
                                {"preferenceType": "SetPointTemp_Rq", "preferenceValue": "22_0"}
                            ]
                        else:
                            _LOGGER.warning(f"{self.vli}req_remote_climate(): NO 'remote climate control' profile for the vehicle exits - please create one vie the FordPass App - TIA")

                except BaseException as e:
                    _LOGGER.info(f"{self.vli}req_remote_climate(): Error while check for empty 'rccUserProfiles' for vehicle {self.vin} - {type(e).__name__} - {e}")

                await self._local_logging(response_rcc, "rcc", result_rcc)

                return result_rcc

            elif response_rcc.status == 401:
                _FOUR_NULL_ONE_COUNTER[self.vin] += 1
                if _FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                    _LOGGER.error(f"{self.vli}req_remote_climate(): status_code: 401 - mark_re_auth_required()")
                    self.mark_re_auth_required()
                else:
                    (_LOGGER.warning if _FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}req_remote_climate(): status_code: 401 - counter: {_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)

                return None
            else:
                _LOGGER.info(f"{self.vli}req_remote_climate(): status_code: {response_rcc.status} - {response_rcc.real_url} - Received response: {await response_rcc.text()}")
                self._HAS_COM_ERROR = True
                return None

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}req_remote_climate(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}req_remote_climate(): RuntimeError - Session was closed occurred - but a new Session could be generated")
            self._HAS_COM_ERROR = True
            return None

    async def req_preferred_charge_times(self):
        global _FOUR_NULL_ONE_COUNTER
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}req_preferred_charge_times(): COMM ERROR")
                return None
            else:
                _LOGGER.debug(f"{self.vli}req_preferred_charge_times(): access_token exist? {self.access_token is not None}")
                if self.access_token is None:
                    return None

            # and the 'preferred-charge-times' request will get a 'vin' in the header
            headers_veh = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
                "vin": self.vin
            }
            response_pct = await self.session.get(
                f"{FORD_VEHICLE_API}/electrification/experiences/v2/vehicles/preferred-charge-times",
                headers=headers_veh,
                timeout=self.timeout
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_pct.request_info.method} {response_pct.request_info.url}")

            if response_pct.status == 200:
                # ok first resetting the counter for 401 errors (if we had any)
                _FOUR_NULL_ONE_COUNTER[self.vin] = 0

                result_pct = await response_pct.json()
                await self._local_logging(response_pct, "pct", result_pct)

                # we are going to transform our result! - we create a dict with the 'location.id' as a key
                # UPDATE 2025/12/16:
                # thanks for nothing Ford - how you could make an ID not unique in a object ?!
                # funny: the location.id is not unique... we simply create our own unique key here!
                if isinstance(result_pct, list):
                    modified_result = {}
                    counter = 0
                    for a_entry in result_pct:
                        if "vin" in a_entry:
                            if a_entry["vin"].upper() == self.vin.upper():
                                if "location" in a_entry:
                                    modified_result[f"{str(counter)}"] = a_entry
                                    counter += 1
                    result_pct = modified_result
                else:
                    _LOGGER.warning(f"{self.vli}req_preferred_charge_times(): received unexpected data format: {type(result_pct).__name__} - expected a list of entries")

                #_LOGGER.error(f"--------------------------")
                #_LOGGER.error(f"--------------------------")
                #_LOGGER.error(f"{self.vli}req_preferred_charge_times(): received data: {result_pct}")
                #_LOGGER.error(f"--------------------------")
                #_LOGGER.error(f"--------------------------")
                return result_pct

            elif response_pct.status == 401:
                _FOUR_NULL_ONE_COUNTER[self.vin] += 1
                if _FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                    _LOGGER.error(f"{self.vli}req_preferred_charge_times(): status_code: 401 - mark_re_auth_required()")
                    self.mark_re_auth_required()
                else:
                    (_LOGGER.warning if _FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}req_preferred_charge_times(): status_code: 401 - counter: {_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)

                return None
            else:
                _LOGGER.info(f"{self.vli}req_preferred_charge_times(): status_code: {response_pct.status} - {response_pct.real_url} - Received response: {await response_pct.text()}")
                self._HAS_COM_ERROR = True
                return None

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}req_preferred_charge_times(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}req_preferred_charge_times(): RuntimeError - Session was closed occurred - but a new Session could be generated")
            self._HAS_COM_ERROR = True
            return None

    async def req_energy_transfer_status(self):
        # this function will only return a valid object if the vehicle is located at a KNOWN charging location
        global _FOUR_NULL_ONE_COUNTER
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}req_energy_transfer_status(): COMM ERROR")
                return None
            else:
                _LOGGER.debug(f"{self.vli}req_energy_transfer_status(): access_token exist? {self.access_token is not None}")
                if self.access_token is None:
                    return None

            # quite funny the energy-transfer-status request will get a 'deviceId' in the header
            # which is actually our VIN...
            headers_veh = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
                "deviceId": self.vin
            }
            response_ets = await self.session.get(
                f"{FORD_VEHICLE_API}/electrification/experiences/v2/devices/energy-transfer-status",
                headers=headers_veh,
                timeout=self.timeout
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_ets.request_info.method} {response_ets.request_info.url}")

            if response_ets.status == 200:
                # ok first resetting the counter for 401 errors (if we had any)
                _FOUR_NULL_ONE_COUNTER[self.vin] = 0

                result_ets = await response_ets.json()
                await self._local_logging(response_ets, "ets", result_ets)

                return result_ets

            elif response_ets.status == 401:
                _FOUR_NULL_ONE_COUNTER[self.vin] += 1
                if _FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                    _LOGGER.error(f"{self.vli}req_energy_transfer_status(): status_code: 401 - mark_re_auth_required()")
                    self.mark_re_auth_required()
                else:
                    (_LOGGER.warning if _FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}req_energy_transfer_status(): status_code: 401 - counter: {_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)

                return None
            else:
                _LOGGER.info(f"{self.vli}req_energy_transfer_status(): status_code: {response_ets.status} - {response_ets.real_url} - Received response: {await response_ets.text()}")
                self._HAS_COM_ERROR = True
                return None

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}req_energy_transfer_status(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}req_energy_transfer_status(): RuntimeError - Session was closed occurred - but a new Session could be generated")
            self._HAS_COM_ERROR = True
            return None

    async def req_energy_transfer_logs(self, num_of_entries: int = 1):
        # this function will only return a valid object if the vehicle is located at a KNOWN charging location
        global _FOUR_NULL_ONE_COUNTER
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}req_energy_transfer_logs(): COMM ERROR")
                return None
            else:
                _LOGGER.debug(f"{self.vli}req_energy_transfer_logs(): access_token exist? {self.access_token is not None}")
                if self.access_token is None:
                    return None

            # quite funny the energy-transfer-status request will get a 'deviceId' in the header
            # which is actually our VIN...
            headers_veh = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
                "deviceId": self.vin
            }
            response_etl = await self.session.get(
                # we hard code 'maxRecords=20' here - since that's what the app is requesting AND
                # the backend will anyhow return a max of 21 records... which is still some sort
                # of odd - but batter 20 then nothing...
                f"{FORD_VEHICLE_API}/electrification/experiences/v2/devices/energy-transfer-logs?maxRecords={min(num_of_entries, 20)}",
                headers=headers_veh,
                timeout=self.timeout
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_etl.request_info.method} {response_etl.request_info.url}")

            if response_etl.status == 200:
                # ok first resetting the counter for 401 errors (if we had any)
                _FOUR_NULL_ONE_COUNTER[self.vin] = 0

                result_etl = await response_etl.json()
                await self._local_logging(response_etl, "etl", result_etl)

                # # if we have a energy transfer_log then we need to process all entries...
                # if result_etl is not None and result_etl.get("energyTransferLogs", None) is not None:
                #     list_data = result_etl["energyTransferLogs"]
                #     asyncio.create_task(self.req_handle_energy_transfer_logs_result_async(list_data))

                return result_etl

            elif response_etl.status == 401:
                _FOUR_NULL_ONE_COUNTER[self.vin] += 1
                if _FOUR_NULL_ONE_COUNTER[self.vin] > MAX_401_RESPONSE_COUNT:
                    _LOGGER.error(f"{self.vli}req_energy_transfer_logs(): status_code: 401 - mark_re_auth_required()")
                    self.mark_re_auth_required()
                else:
                    (_LOGGER.warning if _FOUR_NULL_ONE_COUNTER[self.vin] > 2 else _LOGGER.info)(f"{self.vli}req_energy_transfer_logs(): status_code: 401 - counter: {_FOUR_NULL_ONE_COUNTER}")
                    await asyncio.sleep(5)

                return None
            else:
                _LOGGER.info(f"{self.vli}req_energy_transfer_logs(): status_code: {response_etl.status} - {response_etl.real_url} - Received response: {await response_etl.text()}")
                self._HAS_COM_ERROR = True
                return None

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}req_energy_transfer_logs(): Error while '_request_token' for vehicle {self.vin} - {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}req_energy_transfer_logs(): RuntimeError - Session was closed occurred - but a new Session could be generated")
            self._HAS_COM_ERROR = True
            return None


    # ── Plug & Charge (api/paak/auxiliary/v1/pnc/status) ───────────────
    async def req_plug_and_charge_status(self) -> dict:
        """Retrieve Plug & Charge contract status (EV/PHEV; optional, non-fatal)."""
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR or self.access_token is None or not self.vin:
                return {}
            headers = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
                "TraceId": str(uuid.uuid4()), # a TraceId is required - in any other case we hat http 400 BadRequest!
            }

            payload = {
                "package_code": "EVPC_PK00200",
                "vin_hash": base64.b64encode(hashlib.sha256(self.vin.encode("utf-8")).digest()).decode("ascii"),
            }
            resp = await self.session.post(
                f"{FORD_VEHICLE_API}/paak/auxiliary/v1/pnc/status",
                headers=headers,
                data=json.dumps(payload),
                timeout=self.timeout,
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {resp.request_info.method} {resp.request_info.url}")
            if resp.status == 200:
                result = await resp.json()
                await self._local_logging(resp, "pnc", result)
                return result if isinstance(result, dict) else {}

            self._plug_and_charge_supported = False
            _LOGGER.debug(f"{self.vli}req_pnc_status(): status_code={resp.status} (treating as unsupported)")
            return {}

        except BaseException as e:
            await self.__check_for_closed_session(e)
            _LOGGER.debug(f"{self.vli}req_pnc_status(): ignored error -> {type(e).__name__} - {e}")
            return {}


    # ── OTA software update details & release notes ────────────────────
    async def req_ota_details(self) -> dict:
        """Retrieve mmota/v2 details and expvsureleasenotes/v2 release notes (optional, non-fatal)."""
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR or self.access_token is None or not self.vin:
                return {}

            headers = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
                "countryCode": self.countrycode,
                "locale": self.locale_code,
            }
            ota_bundle: dict = {}

            resp_details = await self.session.get(
                f"{FORD_VEHICLE_API}/mmota/v2/details",
                params={"vin": self.vin},
                headers=headers,
                timeout=self.timeout,
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {resp_details.request_info.method} {resp_details.request_info.url}")
            if resp_details.status == 200:
                details_json = await resp_details.json()
                await self._local_logging(resp_details, "ota_details", details_json)
                if isinstance(details_json, dict) and details_json:
                    ota_bundle["details"] = details_json

            # the releaseNotesUrl MUST BE extracted from a ws response!
            # events.customEvents.unified-user-interface-update-info-event
            try:
                str_value = self._data_container.get(ROOT_EVENTS, {}).get("customEvents", {}).get("unified-user-interface-update-info-event").get("oemData", {}).get("payload",{}).get("stringValue", None)
                if str_value:
                    ui_update_info_obj = json.loads(str_value)
                    if ui_update_info_obj.get("alertType", "").upper() == "UPDATEINFOALERT":
                        alert_info_obj = ui_update_info_obj.get("alertInfo", {})
                        if "updateInfos" in alert_info_obj and len(alert_info_obj["updateInfos"]) > 0:
                            # we just take the first entry of the array for now...
                            if len(alert_info_obj["updateInfos"]) > 1:
                                _LOGGER.info(f"{self.vli}req_ota_details there is more then one entry in the 'updateInfos' - so we might miss some info?!")

                            # but let's move on - this is already some heavy lifting...
                            headers["releaseNotesUrl"] = alert_info_obj["updateInfos"][0]["updateInfoUrl"]
                            resp_notes = await self.session.get(
                                f"{FORD_VEHICLE_API}/expvsureleasenotes/v2/details",
                                headers=headers,
                                timeout=self.timeout,
                            )
                            _LOGGER.debug(f"{self.vli}REQUEST: {resp_notes.request_info.method} {resp_notes.request_info.url}")
                            if resp_notes.status == 200:
                                notes_json = await resp_notes.json()
                                await self._local_logging(resp_notes, "ota_release_notes", notes_json)
                                if isinstance(notes_json, dict) and notes_json:
                                    ota_bundle["releaseNotes"] = notes_json
            except BaseException as e:
                _LOGGER.debug(f"{self.vli}req_ota_details(): ignored error reading notes -> {type(e).__name__} - {e}")
            return ota_bundle
        except BaseException as e:
            await self.__check_for_closed_session(e)
            _LOGGER.debug(f"{self.vli}req_ota_details(): ignored error -> {type(e).__name__} - {e}")
            return {}


    # ── Ford Wallbox / Charge Station (api/wallbox/v1) ─────────────────
    async def req_wallbox_data(self) -> dict:
        """Retrieve owned + shared Ford Charge Stations and live statuses (optional, non-fatal)."""
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR or self.access_token is None:
                return {}

            # PART I
            headers = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
                #"countryCode": self.countrycode, # marq24: I don't think the data is language dependant...
                #"locale": self.locale_code,
            }
            response_chargepoints = await self.session.get(
                f"{FORD_WALLBOX_API}/users/chargepoints",
                headers=headers,
                timeout=self.timeout,
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_chargepoints.request_info.method} {response_chargepoints.request_info.url}")
            if response_chargepoints.status != 200:
                _LOGGER.debug(f"{self.vli}req_wallbox_data(): chargepoints status_code={response_chargepoints.status}")
                return {}


            chargepoints = await response_chargepoints.json()
            await self._local_logging(response_chargepoints, "wallbox_chargepoints", chargepoints)

            all_chargers: list[dict] = []
            if isinstance(chargepoints, list):
                all_chargers = [c for c in chargepoints if isinstance(c, dict)]
            elif isinstance(chargepoints, dict):
                own = (
                    chargepoints.get("ownChargePointDetailsList")
                    or chargepoints.get("chargePointDetailsList")
                    or chargepoints.get("chargePoints")
                    or []
                )
                shared = chargepoints.get("sharedChargePointDetailsList") or []
                if isinstance(own, list):
                    all_chargers.extend(c for c in own if isinstance(c, dict))
                if isinstance(shared, list):
                    all_chargers.extend(c for c in shared if isinstance(c, dict))

            if not all_chargers:
                return {}

            # PART II
            statuses = {}
            response_status = await self.session.get(
                f"{FORD_WALLBOX_API}/users/status/chargepoints",
                headers=headers,
                timeout=self.timeout,
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {response_status.request_info.method} {response_status.request_info.url}")
            if response_status.status == 200:
                statuses = await response_status.json()
                await self._local_logging(response_status, "wallbox_statuses", statuses)

            # PART III
            # marq24: WHAT qualifies an *id to become primary? - What should be the
            # logic - this does not make sense to me!
            # IMHO the code must FETCH for every 'ID' the 'chargepoints/status'
            primary_id = None
            for id_key in ("chargingStationId", "chargePointId", "id"):
                val = all_chargers[0].get(id_key)
                if isinstance(val, str) and val.strip():
                    primary_id = val.strip()
                    break

            detail_status = {}
            if primary_id:
                try:
                    resp_detail = await self.session.get(
                        f"{FORD_WALLBOX_API}/chargepoints/status",
                        headers={**headers, "chargingStationId": primary_id},
                        timeout=self.timeout,
                    )
                    _LOGGER.debug(f"{self.vli}REQUEST: {resp_detail.request_info.method} {resp_detail.request_info.url}")
                    if resp_detail.status == 200:
                        detail_json = await resp_detail.json()
                        await self._local_logging(resp_detail, "wallbox_detail_status", detail_json)
                        if isinstance(detail_json, dict):
                            detail_status = detail_json
                except BaseException as detail_exc:
                    _LOGGER.debug(f"{self.vli}req_wallbox_data(): ignored detail status error -> {type(detail_exc).__name__} - {detail_exc}")

            return {
                "chargepoints": chargepoints,
                "statuses": statuses,
                "detail_status": detail_status,
            }

        except BaseException as e:
            await self.__check_for_closed_session(e)
            _LOGGER.debug(f"{self.vli}req_wallbox_data(): ignored error -> {type(e).__name__} - {e}")
            return {}

    async def wallbox_set_availability(self, station_id: str, operative: bool) -> bool:
        """Enable (Operative) or disable/lock (Inoperative) a Ford Wallbox."""
        return await self.wallbox_ocpp_command(
            station_id,
            "ChangeAvailability",
            {"operationalStatus": "Operative" if operative else "Inoperative"},
        )

    async def wallbox_set_max_charge_rate(self, station_id: str, amps: int) -> bool:
        """Set max charge current (amps) via OCPP SetChargingProfile."""
        return await self.wallbox_ocpp_command(
            station_id,
            "SetChargingProfile",
            {"chargeLimit": int(amps)},
        )

    async def wallbox_reset(self, station_id: str, reset_type: str = "OnIdle") -> bool:
        """Send soft Reset command to a Ford Wallbox."""
        return await self.wallbox_ocpp_command(
            station_id,
            "Reset",
            {"resetType": reset_type},
        )

    # 2026/12/20 bapirex-TODx:
    # MARQ24: I dislike the additional `poll...command_status' implementation
    # since it does not try to share anything with existing poll status
    # implementations (but MIGHT be, that there is no other way, when the
    # status of the wallbox command will not be submitted somehow via the
    # WebSocket communication channel)
    async def _poll_wallbox_command_status(self, headers: dict, station_id: str, command_id: str, command_type: str, max_attempts: int = 5, poll_interval_s: float = 3.0,) -> bool:
        """Poll POST /chargepoints/commandStatus until OCPP command finishes."""
        payload = {
            "commandId": command_id,
            "chargingStationId": station_id,
            "commandType": command_type,
        }
        for _ in range(max_attempts):
            await asyncio.sleep(poll_interval_s)
            try:
                resp = await self.session.post(
                    f"{FORD_WALLBOX_API}/chargepoints/commandStatus",
                    headers=headers,
                    data=json.dumps(payload),
                    timeout=self.timeout,
                )
                _LOGGER.debug(f"{self.vli}REQUEST: {resp.request_info.method} {resp.request_info.url}")
                if resp.status != 200:
                    continue
                status_json = await resp.json()
                await self._local_logging(resp, "wallbox_cmd_status", status_json)
                result = status_json.get("result", status_json) if isinstance(status_json, dict) else {}
                cmd_status = str(result.get("commandStatus", "")).lower() if isinstance(result, dict) else ""
                if cmd_status == "success":
                    return True
                if cmd_status in ("failed", "failure", "rejected", "timeout", "error"):
                    _LOGGER.info(f"{self.vli}wallbox command '{command_type}' ended with status={cmd_status}")
                    return False
            except BaseException as e:
                _LOGGER.debug(f"{self.vli}_poll_wallbox_command_status(): ignored error -> {type(e).__name__} - {e}")
                break
        return True

    async def wallbox_ocpp_command(self, station_id: str, ocpp_command_type: str, extra_payload: dict | None = None) -> bool:
        """Send an OCPP command to a Ford Wallbox / Charge Station."""
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR or self.access_token is None or not station_id:
                return False

            headers = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
                "countryCode": self.countrycode,
                "locale": self.locale_code,
            }
            payload = {
                "chargingStationId": station_id,
                "ocppCommandType": ocpp_command_type,
                **(extra_payload or {}),
            }
            resp = await self.session.post(
                f"{FORD_WALLBOX_API}/chargepoints/ocppCommand",
                headers=headers,
                data=json.dumps(payload),
                timeout=self.timeout,
            )
            _LOGGER.debug(f"{self.vli}REQUEST: {resp.request_info.method} {resp.request_info.url}")
            if 200 <= resp.status <= 205:
                body_text = await resp.text()
                parsed = {}
                if body_text and body_text.strip():
                    try:
                        parsed = json.loads(body_text)
                    except ValueError:
                        parsed = {"raw": body_text}
                await self._local_logging(resp, "wallbox_cmd", parsed)
                cmd_id = None
                if isinstance(parsed, dict):
                    res_obj = parsed.get("result")
                    if isinstance(res_obj, dict):
                        cmd_id = res_obj.get("commandId")
                    if not cmd_id:
                        cmd_id = parsed.get("commandId")
                cmd_ok = True
                if isinstance(cmd_id, str) and cmd_id.strip():
                    cmd_ok = await self._poll_wallbox_command_status(headers, station_id, cmd_id.strip(), ocpp_command_type)

                # 2026/12/20 bapirex-TODx: well - updating all data of all wallboxes after a
                # command was successfully processed -> WE should KNOW the Wallbox ID that was affected and
                # ONLY update that content
                await self.update_wallbox_int(update_coordinator=True)

                return cmd_ok
            _LOGGER.info(f"{self.vli}wallbox_ocpp_command('{ocpp_command_type}'): status_code={resp.status}")
            return False
        except BaseException as e:
            await self.__check_for_closed_session(e)
            _LOGGER.warning(f"{self.vli}wallbox_ocpp_command('{ocpp_command_type}') failed: {type(e).__name__} - {e}")
            return False


    # ***********************************************************
    # ***********************************************************
    # ***********************************************************

    # public final GenericCommand<CommandStateActuation> actuationCommand;
    # public final GenericCommand<CommandStateActuation> antiTheft;
    # public final GenericCommand<CommandStateActuation> cancelRemoteStartCommand;
    # public final CommandPreclusion commandPreclusion;
    # public final CustomCommands commands;
    # public final GenericCommand<CommandStateActuation> configurationUpdate;
    # public final GenericCommand<CommandStateActuation> lockCommand;
    # public final GenericCommand<CommandStateActuation> remoteStartCommand;
    # public final GenericCommand<CommandStateActuation> startPanicCue;
    # public final GenericCommand<CommandStateActuation> statusRefreshCommand;
    # public final GenericCommand<CommandStateActuation> unlockCommand;

    # public enum CellularCommand {
    #     START,
    #     EXTEND_START,
    #     STOP,
    #     LOCK,
    #     UNLOCK,
    #     LIGHTS_AND_HORN,
    #     STATUS_REFRESH,
    #     OPEN_MASTER_RESET_WINDOW,
    #     CLOSE_MASTER_RESET_WINDOW,
    #     START_ON_DEMAND_PRECONDITIONING,
    #     EXTEND_ON_DEMAND_PRECONDITIONING,
    #     STOP_ON_DEMAND_PRECONDITIONING,
    #     UPDATE_CHARGE_SETTINGS,
    #     START_GLOBAL_CHARGE,
    #     CANCEL_GLOBAL_CHARGE,
    #     START_TRAILER_LIGHT_CHECK,
    #     STOP_TRAILER_LIGHT_CHECK,
    #     ENABLE_DEPARTURE_TIMES,
    #     DISABLE_DEPARTURE_TIMES,
    #     UPDATE_DEPARTURE_TIMES,
    #     GET_ASU_SETTINGS,
    #     PUBLISH_ASU_SETTINGS,
    #     SEND_OTA_SCHEDULE,
    #     PPO_REFRESH
    # }

    @staticmethod
    def _get_command_object_ford(command_key, url_param_value):
        template = FORD_COMMAND_URL_TEMPLATES.get(command_key, None)
        if template:
            return {"url":      template.format(url_param=url_param_value),
                    "command":  FORD_COMMAND_MAP.get(command_key, None)}
        return None

    # ***********************************************************
    # __request_and_poll_command_ford
    # ***********************************************************

    async def start_charge(self):
        # VALUE_CHARGE, CHARGE_NOW, CHARGE_DT, CHARGE_DT_COND, CHARGE_SOLD, HOME_CHARGE_NOW, HOME_STORE_CHARGE, HOME_CHARGE_DISCHARGE
        # START_GLOBAL_CHARGE
        # worked till 2026/04/20...
        # return await self.__request_and_poll_command_ford(command_key=START_CHARGE_KEY)
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_BETA_URL,
                                                               write_command="startGlobalChargeCommand",
                                                               properties=None,
                                                               data_version="1.0.1",
                                                               wait_for_state=True)

    async def cancel_charge(self):
        # CANCEL_GLOBAL_CHARGE
        # worked till 2026/04/20...
        # return await self.__request_and_poll_command_ford(command_key=CANCEL_CHARGE_KEY)
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_BETA_URL,
                                                               write_command="cancelGlobalChargeCommand",
                                                               properties=None,
                                                               data_version="1.0.1",
                                                               wait_for_state=True)

    async def pause_charge(self):
        # PAUSE_GLOBAL_CHARGE
        # worked till 2026/04/20...
        # return await self.__request_and_poll_command_ford(command_key=PAUSE_CHARGE_KEY)
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_BETA_URL,
                                                               write_command="pauseGlobalChargeCommand",
                                                               properties=None,
                                                               data_version="1.0.1",
                                                               wait_for_state=True)


    # ***********************************************************
    # __request_command (@FORD)
    # ***********************************************************

    async def set_zone_lighting(self, target_option:str, current_option=None):
        if target_option is None or str(target_option) == ZONE_LIGHTS_VALUE_OFF:
            return await self.__request_command(command="turnZoneLightsOff")
        else:
            light_is_one = False
            if current_option is not None:
                str_current_option = str(current_option)
                if str_current_option == str(target_option):
                    _LOGGER.debug(f"{self.vli}set_zone_lighting() - target option '{target_option}' is already set, no action required")
                    return True
                elif str_current_option == ZONE_LIGHTS_VALUE_OFF:
                    _LOGGER.debug(f"{self.vli}set_zone_lighting() - target option '{target_option}' to set, but current option is OFF [we MUST turn on the lights first]")
                    light_is_one = await self.__request_command(command="turnZoneLightsOn")
                    if light_is_one:
                        # wait a bit to ensure the lights are on
                        await asyncio.sleep(5)
                else:
                    _LOGGER.debug(f"{self.vli}set_zone_lighting() - target option '{target_option}' to set, current option is '{current_option}' [we just need to switch the mode]")
                    light_is_one = True
            else:
                _LOGGER.debug(f"{self.vli}set_zone_lighting() - target option '{target_option}' to set, but current option is unknown [we assume it's on]")
                light_is_one = True

            if light_is_one:
                return await self.__request_command(command="setZoneLightsMode", post_data={"zone": str(target_option)})
            else:
                _LOGGER.debug(f"{self.vli}set_zone_lighting() - target option '{target_option}' but lights are not on, so we cannot set the option")

        return False

    async def set_charge_target(self, data:dict):
        result = await self.__request_and_poll_command_ford(command_key=SET_CHARGE_TARGET_KEY, post_data=data, include_vin_in_header=True)
        if result:
            _LOGGER.debug(f"{self.vli}set_charge_target() - target charge set successfully")
            # WE WILL NOT trigger an update here, since we have a special handling when the websocket receive a
            # SUCCESS (COMMAND_SUCCEEDED_ON_DEVICE) state update for the 'updateChargeProfilesCommand' there we will
            # do all the rest...
        else:
            _LOGGER.info(f"{self.vli}set_charge_target() - setting target charge failed: data that was sent: {data}")
        return result

    async def set_charge_settings(self, key, value):
        # {
        #     "properties": {
        #         "chargeSettings": {
        #             "autoChargePortUnlock": "PERMANENT",
        #             "chargeMode": "VALUE_CHARGE",
        #             "globalCurrentLimit": 48,
        #             "globalDCPowerLimit": 160,
        #             "globalDCTargetSoc": 50,
        #             "globalReserveSoc": 50,
        #             "globalTargetSoc": 50
        #         }
        #     },
        #     "tags": {},
        #     "type": "updateChargeSettingsCommand",
        #     "version": "1.0.1",
        #     "wakeUp": true
        # }

        # only accept the given keys...
        if key.lower() in ["autochargeportunlock", "chargemode", "globalcurrentlimit", "globaldcpowerlimit", "globaldctargetsoc", "globalreservesoc", "globaltargetsoc"]:

            # convert the data we have into plain INTEGERS...
            if key.lower() in ["globalcurrentlimit", "globaldcpowerlimit", "globaldctargetsoc", "globalreservesoc", "globaltargetsoc"]:
                # need to make sure that we have integers
                try:
                    value = int(float(value))
                except BaseException as e:
                    _LOGGER.info(f"set_charge_settings wtf? {value} caused {e}")

                if key.lower() in ["globaldctargetsoc", "globalreservesoc", "globaltargetsoc"]:
                    if value < 80:
                        # for values below 80 percent, ford only accepts 50,60 or 70 percent
                        # round down to the nearest 10 percent
                        value = int(float(value)/10) * 10

                    properties_to_set = {"chargeSettings": {
                        "globalDCTargetSoc": value,
                        "globalReserveSoc": value,
                        "globalTargetSoc": value
                    }}
                else:
                    properties_to_set = {"chargeSettings": {key: value}}
            else:
                properties_to_set = {"chargeSettings": {key: str(value)}}

            return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_BETA_URL,
                                                                   write_command="updateChargeSettingsCommand",
                                                                   properties=properties_to_set,
                                                                   data_version="1.0.1",
                                                                   wait_for_state=True)
        return False

    async def set_rcc(self, data:dict, result_list:dict):
        _LOGGER.debug(f"{self.vli}set_rcc() - Attempting to set RCC with VIN: {data.get('vin')}, crccStateFlag: {data.get('crccStateFlag')}, preferences count: {len(data.get('userPreferences', []) or 'None')}")

        result = await self.__request_command(command="setRemoteClimateControl", post_data=data)
        if result:
            _LOGGER.debug(f"{self.vli}set_rcc() - remote_climate_control set successfully! Result: {result}")

            if self._cached_rcc_data is not None:
                # we will also update the cached remote climate control data
                self._cached_rcc_data["rccUserProfiles"] = result_list
                if ROOT_REMOTE_CLIMATE_CONTROL not in self._data_container:
                    self._data_container[ROOT_REMOTE_CLIMATE_CONTROL] = {}

                self._data_container[ROOT_REMOTE_CLIMATE_CONTROL] = self._cached_rcc_data
                _LOGGER.debug(f"{self.vli}set_rcc() - Updated cached RCC data")
                if self.coordinator is not None:
                    self.coordinator.async_set_updated_data(self._data_container)
        else:
            _LOGGER.info(f"{self.vli}set_rcc() - remote_climate_control failed: data that was sent: {data}")

        return result

    # ── Guard mode (api.vehicle.ford.com, no longer Autonomic/MPS) ─────────
    async def get_guard_mode(self):
        """Retrieve guard mode session status."""
        # for MARQ24 this just returns
        # {'returnCode': 200, 'returnMessage': 'The request was Successful.'}
        return await self.__request_command("getGuardMode", include_xvin_in_header=True)

    async def set_guard_mode(self):
        """Enable Guard mode on supported models."""
        return await self.__request_command("setGuardMode", include_xvin_in_header=True)

    async def del_guard_mode(self):
        """Disable Guard mode on supported models."""
        # for MARQ24 this just returns
        # {'returnCode': 300, 'returnMessage': 'Enrollment is still in progress.'}
        return await self.__request_command("delGuardMode", include_xvin_in_header=True)

    # ***********************************************************
    # __request_and_poll_command_autonomic
    # ***********************************************************

    # NOT USED YET
    # def start_engine(self):
    #     return self.__request_and_poll_command(command="startEngine")
    #
    # def stop(self):
    #     return self.__request_and_poll_command(command="stop")

    async def auto_updates_on(self):
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_BETA_URL,
                                                               write_command="publishASUSettingsCommand",
                                                               properties={"ASUState": "ON"})

    async def auto_updates_off(self):
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_BETA_URL,
                                                               write_command="publishASUSettingsCommand",
                                                               properties={"ASUState": "OFF"})

    async def honk_and_light(self, duration:HONK_AND_FLASH=HONK_AND_FLASH.DEFAULT):
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_URL,
                                                               write_command="startPanicCue",
                                                               properties={"duration": duration.value},
                                                               wait_for_state=False)

    async def remote_start(self):
        await self.update_remote_climate_int()
        # we already set the new _last_remote_start_state to 'REMOTE_START_STATE_ACTIVE', to avoid a second call
        # to 'update_remote_climate_int' (when the websocket detect, that the remote start state has been
        # changed...
        self._car_session_state.remote_start_state = REMOTE_START_STATE_ACTIVE
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_URL, write_command="remoteStart")

    async def cancel_remote_start(self):
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_URL, write_command="cancelRemoteStart")

    async def lock(self):
        """Issue a lock command to the doors"""
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_URL, write_command="lock")

    async def unlock(self):
        """Issue an unlock command to the doors"""
        return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_URL, write_command="unlock")


    async def request_update(self, force:bool=False):
        """Send request to vehicle for update"""
        # it's really sad that integration users seam to ignore all information provided concerning the possible
        # negative impact calling 'request_update' from HA automations - this is a simple rate limit implementation
        # that makes sure that in 24h the call just can be made 24 times
        if not force:
            now = time.time()
            # 86400 = One DAY_IN_SECONDS! (24 * 60 * 60)
            # 86340 = One Day minus one minute!
            now_minus_a_day = now - 86340
            while self._request_update_calls_limiter and self._request_update_calls_limiter[0] <= now_minus_a_day:
                self._request_update_calls_limiter.pop(0)

            if len(self._request_update_calls_limiter) > 23:
                # The earliest call will expire exactly 24 hours after it was placed
                next_time_dt = datetime.fromtimestamp(self._request_update_calls_limiter[0] + 86400)
                formatted_time = next_time_dt.strftime("%H:%M:%S")
                formatted_date = next_time_dt.strftime("%b %d")
                _LOGGER.info(f"{self.vli}request_update: RATELIMIT EXCEEDED - you can try it again at {formatted_time} on {formatted_date}")
                return False

            self._request_update_calls_limiter.append(now)

        status = await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_URL, write_command="statusRefresh")
        return status

    # BOTH COMMANDS cause a HTTP 400 -> so they DOES NOT WORK!
    # async def open_all_windows(self):
    #     """Open all windows (master reset)"""
    #     return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_URL, write_command="openMasterResetWindow")
    #
    # async def close_all_windows(self):
    #     """Close all windows (master reset)"""
    #     return await self.__request_and_poll_command_autonomic(baseurl=AUTONOMIC_URL, write_command="closeMasterResetWindow")

    # MARQ24: the following commands have been added by PR#205 (https://github.com/marq24/ha-fordpass/pull/215)
    # Unfortunately, some of these commands currently work for me (or they had been modified).
    #
    # I am quite confident that all `write_command` should not have the suffix `Command` - at least when I
    # enable/disable the departure time (via the app) then the actual type property is:
    # `"type": "updateDepartureTimes"` [and not updateDepartureTimesCommand as it was suggested in the PR]

    # ── Departure times ────────────────────────────────────────────────

    async def departure_times_enable(self):
        """Enable departure times with the given schedule list."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_BETA_URL,
            write_command="enableDepartureTimes",
            properties={},
            data_version="1"
        )

    async def departure_times_disable(self):
        """Disable all departure times."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_BETA_URL,
            write_command="disableDepartureTimes",
            properties={},
            data_version="1",
            #properties={"isDepartureTimeEnabled": False, "departureSchedules": []},
            #data_version="2",
        )

    async def departure_times_update(self, schedules: list):
        """Update departure time schedules (see enable_departure_times for format).
        schedules: list of dicts with keys:
            dayOfWeek (str): e.g. "MONDAY"
            schedules (list): each with locationId, preconditionTemperature
                ("LOW"|"MEDIUM"|"HIGH"|"OFF"), scheduleId, scheduleStatus
                ("ON"|"OFF"), timeOfDay ({hours, minutes})
        """
        if schedules is not None:
            return await self.__request_and_poll_command_autonomic(
                baseurl=AUTONOMIC_BETA_URL,
                write_command="updateDepartureTimes",
                properties={"departureSchedules": schedules, "isDepartureTimeEnabled": True},
                data_version="1"
            )
        return False

    # ── On-demand preconditioning ──────────────────────────────────────
    # MARQ24 none of these commands work for me...

    async def preconditioning_start(self):
        """Start cabin preconditioning (independent of remote start)."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_BETA_URL,
            write_command="startOnDemandPreconditioning",
            properties={"preconditioningDuration": 0, "vehiclePreconditionSetting": 2},
            data_version="1",
        )

    async def preconditioning_extend(self):
        """Extend active preconditioning session."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_BETA_URL,
            write_command="extendOnDemandPreconditioning",
            properties={"preconditioningDuration": 0, "vehiclePreconditionSetting": 2},
            data_version="1",
        )

    async def preconditioning_stop(self):
        """Stop active preconditioning session."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_BETA_URL,
            write_command="stopOnDemandPreconditioning",
            properties={"preconditioningDuration": 0, "vehiclePreconditionSetting": 1},
        )

    # ── Trailer light check ────────────────────────────────────────────
    # MARQ24 none of these commands work for me...
    async def trailer_light_check_enable(self):
        """Flash trailer lights to verify connection."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_URL,
            write_command="startTrailerLightCheck",
        )

    async def trailer_light_check_disable(self):
        """Stop trailer light check."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_URL,
            write_command="stopTrailerLightCheck",
        )

    # ── PPO (Pro Power Onboard) ────────────────────────────────────────
    # MARQ24 none of these commands work for me...
    # the FordPass app sends all three as type 'updatePTTBStatusCommand' (they only differ in the properties)
    async def ppo_refresh(self):
        """One-shot Pro Power Onboard refresh."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_BETA_URL,
            write_command="updatePTTBStatusCommand",
        )

    async def ppo_refresh_continuous(self, frequency: int = 3, duration: int = 10):
        """Start continuous Pro Power Onboard refresh (default: every 3 sec for 10 min)."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_BETA_URL,
            write_command="updatePTTBStatusCommand",
            properties={"frequencyAndDuration": {"frequency": frequency, "duration": duration}},
        )

    async def ppo_refresh_cancel(self):
        """Cancel continuous Pro Power Onboard refresh."""
        return await self.__request_and_poll_command_autonomic(
            baseurl=AUTONOMIC_BETA_URL,
            write_command="updatePTTBStatusCommand",
            properties={"frequencyAndDuration": {"frequency": 0, "duration": 0}},
        )

    # ***********************************************************
    # ***********************************************************
    # ***********************************************************

    async def __request_command(self, command:str, post_data=None, include_xvin_in_header=False, return_response_content=False):
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}__request_command() - COMM ERROR")
                return False
            else:
                _LOGGER.debug(f"{self.vli}__request_command(): access_token exist? {self.access_token is not None}")
                if self.access_token is None:
                    return None

            headers = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
            }
            if include_xvin_in_header:
                headers["X-Vin"] = self.vin

            command_url = None
            request_type = None
            check_command = None
            # Zone lighting endpoints as shipped by the FordPass app 6.27.0
            # (NgsdnVehicleService, host api.vehicle.ford.com):
            #   PUT    /api/vehicles/{vin}/zonelightingactivation/   -> activateZoneLighting
            #   DELETE /api/vehicles/{vin}/zonelightingactivation/   -> deactivateZoneLighting
            #   PUT    /api/vehicles/{vin}/{zonetype}/zonelighting/ -> turnOnZone (zone mode)
            #   DELETE /api/vehicles/{vin}/{zonetype}/zonelighting/ -> turnOffZone
            #   GET    /api/vehicles/{vin}/zonelightingactivation/{commandId}/ -> request status
            if command == "turnZoneLightsOff":
                request_type = "DELETE"
                command_url = f"{FORD_VEHICLE_API}/vehicles/{self.vin}/zonelightingactivation/"
                post_data = None

            elif command == "turnZoneLightsOn":
                request_type = "PUT"
                command_url = f"{FORD_VEHICLE_API}/vehicles/{self.vin}/zonelightingactivation/"
                post_data = None

            elif command == "setZoneLightsMode":
                # if we can't get the target mode, we assume the default mode '0' (= ALL)
                target_zone = post_data.get("zone", "0")
                request_type = "PUT"
                command_url = f"{FORD_VEHICLE_API}/vehicles/{self.vin}/{target_zone}/zonelighting/"
                post_data = None

            # remote climate control stuff...
            elif command == "setRemoteClimateControl":
                command_url = f"{FORD_VEHICLE_API}/rcc/profile/update"
                request_type = "PUT"
                # Unfortunately, the PUT request will only return an object like this:
                # {"status": 200} - so there is no id, command_id or anything else present
                # that could be used to verify if your data update was successful.
                # But I saw in the 'states:commands:publishProfilePreferencesR2Command' - so
                # at the end of the day the request will be received by the vehicle.
                # Using a timestamp will be also not perfect, because we can/will send muliple
                # UpdateProfile requests...
                check_command = "publishProfilePreferencesR2"

            # guard-mode stuff...
            elif command.endswith("GuardMode"):
                command_url = f"{FORD_VEHICLE_API}/gmfi/v1/session"
                if command == "getGuardMode":
                    request_type = "GET"
                if command == "setGuardMode":
                    request_type = "PUT"
                if command == "delGuardMode":
                    request_type = "DELETE"

            if command_url is None:
                _LOGGER.warning(f"{self.vli}__request_command() - command '{command}' is not supported by the integration")
                return False

            if post_data is not None:
                json_post_data = json.dumps(post_data)
            else:
                json_post_data = None

            # check for invalid created request_types...
            if request_type is None or request_type not in ["GET", "POST", "PUT", "DELETE"]:
                _LOGGER.warning(f"{self.vli}__request_command() - Unsupported request type '{request_type}' for command '{command}'")
                return False

            async with self.session.request(request_type, command_url, data=json_post_data, headers=headers, timeout=self.timeout) as resp:
                _LOGGER.debug(f"{self.vli}REQUEST: {resp.request_info.method} {resp.request_info.url}")

                if not (200 <= resp.status <= 205):
                    if resp.status in (401, 402, 403, 404, 405):
                        _LOGGER.info(f"{self.vli}__request_command(): '{command}' returned '{resp.status}' status code - wtf!")
                    else:
                        _LOGGER.warning(f"{self.vli}__request_command(): '{command}' returned unknown status code: {resp.status}!")
                    return False

                response = {}
                if resp.status != 204:
                    body_text = await resp.text()
                    if body_text and body_text.strip():
                        try:
                            response = json.loads(body_text)
                        except ValueError:
                            response = {"raw": body_text}
                await self._local_logging(resp, "command", response)

                _LOGGER.debug(f"{self.vli}__request_command(): '{command}' response: {response}")

                # not used yet - since we do not have a command_id or similar,
                # see: 'elif command == "setRemoteClimateControl":'
                #if check_command is not None:
                #    await self.__wait_for_state(command_id=None, state_command_str=check_command)

                if return_response_content:
                    return response
                else:
                    return True

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}Error while '__request_command()' for vehicle '{self.vin}' command: '{command}' post_data: '{post_data}' -> {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}RuntimeError while '__request_command()' - Session was closed occurred - but a new Session could be generated")

            self._HAS_COM_ERROR = True
            return False

    async def __request_and_poll_command_autonomic(self, baseurl, write_command, properties={}, data_version:str="1.0.0", wait_for_state:bool=True):
        """Send command to the new Command endpoint"""
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}__request_and_poll_command_autonomic() - COMM ERROR")
                return False

            _LOGGER.debug(f"{self.vli}__request_and_poll_command_autonomic(): auto_access_token exist? {self.auto_access_token is not None}")
            if self.auto_access_token is None:
                return None

            if wait_for_state and not self.ws_connected:
                _LOGGER.info(f"{self.vli}__request_and_poll_command_autonomic(): NO WEBSOCKET CONNECTION, skipping (wait_for_state required) command '{write_command}'")
                return None

            headers = {
                **apiHeaders,
                "Authorization": f"Bearer {self.auto_access_token}",
                #"Application-Id": self.app_id # AUTONOMIC Endpoints don't need the Application-Id
            }

            data = {
                "properties": properties,
                "tags": {},
                "type": write_command,
                "version": data_version,
                "wakeUp": True
            }

            if properties == None:
                data.pop("properties")

            # currently only the beta autonomic endpoint supports/needs the version tag
            if baseurl != AUTONOMIC_BETA_URL:
                del data["version"]

            _LOGGER.debug(f"__request_and_poll_command_autonomic(): POST DATA: {json.dumps(data)}")

            post_req = await self.session.post(f"{baseurl}/command/vehicles/{self.vin}/commands",
                                               data=json.dumps(data),
                                               headers=headers,
                                               timeout=self.timeout
                                               )
            _LOGGER.debug(f"{self.vli}REQUEST: {post_req.request_info.method} {post_req.request_info.url}")

            return await self.__request_and_poll_comon(request_response_obj=post_req,
                                                       state_command_str=write_command,
                                                       wait_for_state=wait_for_state)

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}Error while '__request_and_poll_command_autonomic()' for vehicle '{self.vin}' command: '{write_command}' props:'{properties}' -> {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}RuntimeError while '__request_and_poll_command_autonomic()' - Session was closed occurred - but a new Session could be generated")

            self._HAS_COM_ERROR = True
            return False

    async def __request_and_poll_command_ford(self, command_key:str, post_data=None, include_vin_in_header:bool=False):
        try:
            await self.__ensure_valid_tokens()
            if self._HAS_COM_ERROR:
                _LOGGER.debug(f"{self.vli}__request_and_poll_command_ford() - COMM ERROR")
                return False

            _LOGGER.debug(f"{self.vli}__request_and_poll_command_ford(): access_token exist? {self.access_token is not None}")
            if self.access_token is None:
                return None

            if not self.ws_connected:
                _LOGGER.info(f"{self.vli}__request_and_poll_command_ford(): NO WEBSOCKET CONNECTION, skipping command_key '{command_key}'")
                return None

            headers = {
                **apiHeaders,
                "auth-token": self.access_token,
                "Application-Id": self.app_id,
            }
            if include_vin_in_header:
                headers["vin"] = self.vin

            if command_key == SET_CHARGE_TARGET_KEY:
                url_param_value = post_data["location"]["id"]
            else:
                url_param_value = self.vin

            a_cmd_obj = self._get_command_object_ford(command_key, url_param_value)
            command_url_part = a_cmd_obj.get("url", None)
            command = a_cmd_obj.get("command", None)

            if command_url_part is None or command is None:
                _LOGGER.warning(f"{self.vli}__request_and_poll_command_ford() - command_key '{command_key}' is not supported by the integration: '{a_cmd_obj}'")
                return False

            if post_data is not None:
                json_post_data = json.dumps(post_data)
            else:
                json_post_data = None

            # make sure that the command_url_path does not start with any '/'
            if command_url_part and command_url_part.startswith("/"):
                command_url_part = command_url_part.lstrip('/')

            post_req = await self.session.post(f"{FORD_VEHICLE_API}/{command_url_part}",
                                               data=json_post_data,
                                               headers=headers,
                                               timeout=self.timeout)
            _LOGGER.debug(f"{self.vli}REQUEST: {post_req.request_info.method} {post_req.request_info.url}")

            return await self.__request_and_poll_comon(request_response_obj=post_req,
                                                       state_command_str=command)

        except BaseException as e:
            if not await self.__check_for_closed_session(e):
                _LOGGER.warning(f"{self.vli}Error while '__request_and_poll_command_ford' for vehicle '{self.vin}' command: '{command}' post_data: '{post_data}' -> {type(e).__name__} - {e}")
            else:
                _LOGGER.info(f"{self.vli}RuntimeError while '__request_and_poll_command_ford' - Session was closed occurred - but a new Session could be generated")

            self._HAS_COM_ERROR = True
            return False

    # async def __request_and_poll_url_command(self, url_command, vin=None):
    #     try:
    #         await self.__ensure_valid_tokens()
    #         if self._HAS_COM_ERROR:
    #             _LOGGER.debug(f"{self.vli}__request_and_poll_url_command() - COMM ERROR")
    #             return False
    #         else:
    #             _LOGGER.debug(f"{self.vli}__request_and_poll_url_command(): access_token exist? {self.access_token is not None}")
    #
    #         headers = {
    #             **apiHeaders,
    #             "auth-token": self.access_token,
    #             "Application-Id": self.app_id,
    #         }
    #         # do we want to overwrite the vin?!
    #         if vin is None:
    #             vin = self.vin
    #
    #         # URL commands wil be posted to ANOTHER endpoint!
    #         req_object = await self.session.post(
    #             f"{FORD_VEHICLE_API}/fordconnect/v1/vehicles/{vin}/{url_command}",
    #             headers=headers,
    #             timeout=self.timeout
    #         )
    #         return await self.__request_and_poll_comon(request_obj=req_object,
    #                                              state_command_str=url_command)
    #
    #     except BaseException as e:
    #         if not await self.__check_for_closed_session(e):
    #             _LOGGER.warning(f"{self.vli}Error while '__request_and_poll_url_command' for vehicle '{self.vin}' command: '{url_command}' -> {e}")
    #         else:
    #             _LOGGER.info(f"{self.vli}RuntimeError while '__request_and_poll_url_command' - Session was closed occurred - but a new Session could be generated")
    #
    #         self._HAS_COM_ERROR = True
    #         return False

    async def __request_and_poll_comon(self, request_response_obj, state_command_str, wait_for_state:bool=True):
        _LOGGER.debug(f"{self.vli}__request_and_poll_comon(): Testing command status: {request_response_obj.status}")

        if not (200 <= request_response_obj.status <= 205):
            if request_response_obj.status in (401, 402, 403, 404, 405):
                _LOGGER.info(f"{self.vli}__request_and_poll_comon(): '{state_command_str}' returned '{request_response_obj.status}' status code - wtf!")
            else:
                _LOGGER.warning(f"{self.vli}__request_and_poll_comon(): '{state_command_str}' returned unknown status code: {request_response_obj.status}!")
            return False

        # Extract command ID from response
        command_id = None
        response = await request_response_obj.json()
        await self._local_logging(request_response_obj, "command+poll", response)

        for id_key in ["id", "commandId", "correlationId"]:
            if id_key in response:
                command_id = response[id_key]
                break

        if command_id is None:
            _LOGGER.warning(f"{self.vli}__request_and_poll_comon(): No command ID found in response: {response}")
            return False

        # ok we have our command reference id, now we can/should wait for a positive state change
        if wait_for_state:
            return await self.__wait_for_state(command_id, state_command_str)
        else:
            return True

    async def __wait_for_state(self, command_id, state_command_str):
        # Wait for backend to process command bus since we are now the WebSocket-ONLY implementation,
        # the wait time should be really short...
        await asyncio.sleep(0.75)

        try:
            i = 0
            while i < 15:
                if i > 0:
                    _LOGGER.debug(f"{self.vli}__wait_for_state(): retry again [count: {i}] waiting for '{state_command_str}' - COMM ERRORS: {self._HAS_COM_ERROR}")

                # for historical reasons, we keep the 'updated_data' object...
                # -> in the past we had a switch between websocket and non-websocket implementation
                # so the states data had different source - but now there is ONLY one!
                updated_data = self._data_container

                # Check states for command status
                if updated_data is not None and ROOT_STATES in updated_data:
                    states = updated_data[ROOT_STATES]

                    # doing some cleanup of the states dict moving the content of a possible existing
                    # commands dict to the root level
                    if "commands" in states and hasattr(states["commands"], "items"):
                        # Move each command to the root level
                        for cmd_key, cmd_value in states["commands"].items():
                            states[cmd_key] = cmd_value

                        # Remove the original commands dictionary
                        del states["commands"]

                    command_key = state_command_str
                    # ONLY append 'Command' to the state_command_str, if the plain state_command_str cannot
                    # be found in the states dict... e.g., for disableDepartureTimes & enableDepartureTimes
                    # the state_command_str is without the 'Command' suffix in the states[]!
                    if not state_command_str.endswith("Command") and command_key not in states:
                        command_key = f"{state_command_str}Command"

                    # ok now we can check if our command is in the (updated) states dict
                    if command_key in states:
                        resp_command_obj = states[command_key]
                        #_LOGGER.debug(f"{self.vli}__wait_for_state(): Found command object")
                        #_LOGGER.info(f"{resp_command_obj}")

                        if command_id is None or ("commandId" in resp_command_obj and resp_command_obj["commandId"] == command_id):
                            #_LOGGER.info(f"{self.vli}__wait_for_state(): Found the commandId")

                            if "value" in resp_command_obj and "toState" in resp_command_obj["value"]:
                                to_state = resp_command_obj["value"]["toState"].upper()

                                if to_state in ["SUCCESS", "COMMAND_SUCCEEDED_ON_DEVICE"]:
                                    _LOGGER.debug(f"{self.vli}__wait_for_state(): EXCELLENT! Command succeeded")
                                    return True

                                elif to_state in ["COMMAND_FAILED_ON_DEVICE", "FAILURE"]:
                                    error_context = "UNKNOWN_CONTEXT"
                                    error_code = "UNKNOWN_CODE"
                                    try:
                                        if "data" in resp_command_obj["value"] and "commandError" in resp_command_obj["value"]["data"]:
                                            error_data = resp_command_obj["value"]["data"]["commandError"]
                                            if "commandExecutionFailure" in error_data:
                                                failure = error_data["commandExecutionFailure"]
                                                error_context = failure.get("oemErrorContext", error_context)
                                                error_code = failure.get("oemErrorCode", error_code)
                                    except BaseException as err:
                                        _LOGGER.warning(f"{self.vli}__wait_for_state(): Error during status checking - {type(err).__name__} - {err}")

                                    _LOGGER.info(f"{self.vli}__wait_for_state(): Command FAILED ON DEVICE - vehicle rejected the command. Error: {error_context} (code: {error_code})")
                                    return False

                                elif "EXPIRED" == to_state:
                                    _LOGGER.info(f"{self.vli}__wait_for_state(): Command EXPIRED - wait is OVER")
                                    return False

                                elif to_state in ["REQUEST_QUEUED", "RECEIVED_BY_DEVICE"] or "IN_PROGRESS" in to_state or "DELIVERY" in to_state:
                                    _LOGGER.debug(f"{self.vli}__wait_for_state(): toState: '{to_state}'")
                                else:
                                    _LOGGER.info(f"{self.vli}__wait_for_state(): UNKNOWN 'toState': {to_state}")
                            else:
                                _LOGGER.debug(f"{self.vli}__wait_for_state(): no 'value' or 'toState' in command object")
                        else:
                            cmd_id = resp_command_obj.get("commandId", "missing")
                            _LOGGER.debug(f"{self.vli}__wait_for_state(): Command ID mismatch: {command_id} vs {cmd_id}")

                i += 1
                a_delay = i * 5
                if self._HAS_COM_ERROR:
                    a_delay = a_delay + 60

                # finally, wait in our loop
                await asyncio.sleep(a_delay)

            # end of while loop reached...
            _LOGGER.info(f"{self.vli}__wait_for_state(): CHECK for '{state_command_str}' unsuccessful after 15 attempts")

        except BaseException as exc:
            if not await self.__check_for_closed_session(exc):
                _LOGGER.warning(f"{self.vli}__wait_for_state(): Error during status checking - {type(exc).__name__} - {exc}")
            else:
                _LOGGER.info(f"{self.vli}__wait_for_state(): RuntimeError - Session was closed occurred - but a new Session could be generated")

        return False
