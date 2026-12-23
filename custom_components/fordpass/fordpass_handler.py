import json
import logging
import time
from datetime import timedelta, datetime
from numbers import Number
from re import sub
from typing import Final, Iterable

from homeassistant.const import UnitOfLength, UnitOfTemperature, UnitOfPressure
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import UnitSystem

from .const_shared import (
    ZONE_LIGHTS_VALUE_ALL_ON,
    ZONE_LIGHTS_VALUE_FRONT,
    ZONE_LIGHTS_VALUE_REAR,
    ZONE_LIGHTS_VALUE_DRIVER,
    ZONE_LIGHTS_VALUE_PASSENGER,
    ZONE_LIGHTS_VALUE_OFF,
    XEVPLUGCHARGER_STATE_CHARGING,
    XEVPLUGCHARGER_STATE_CHARGINGAC,
    XEVPLUGCHARGER_STATE_DISCONNECTED,
    XEVPLUGCHARGER_STATE_CONNECTED,
    XEVBATTERYCHARGEDISPLAY_STATE_IN_PROGRESS,
    XEVBATTERYCHARGEDISPLAY_STATE_PAUSED,
    VEHICLE_LOCK_STATE_LOCKED,
    VEHICLE_LOCK_STATE_PARTLY,
    VEHICLE_LOCK_STATE_UNLOCKED,
    REMOTE_START_STATE_ACTIVE,
    REMOTE_START_STATE_INACTIVE,
    REMOTE_START_EXPIREDATE,
    HONK_AND_FLASH,
    DAYS_MAP,
    OTA_DEPLOYMENT_STATE_MAP,
    OTA_TRIGGER_STATE_MAP
)

_LOGGER = logging.getLogger(__name__)

ROOT_STATES: Final = "states"
ROOT_EVENTS: Final = "events"
ROOT_METRICS: Final = "metrics"
ROOT_VEHICLES: Final = "vehicles"
ROOT_MESSAGES: Final = "messages"
ROOT_REMOTE_CLIMATE_CONTROL: Final = "rcc"
ROOT_PREFERRED_CHARGE_TIMES: Final = "pct"
ROOT_ENERGY_TRANSFER_STATUS: Final = "ets"
ROOT_ENERGY_TRANSFER_LOGS: Final = "etl"
ROOT_PLUG_AND_CHARGE: Final = "pnc"
ROOT_OTA_RELEASE_NOTES: Final = "ota"
ROOT_WALLBOX: Final = "wallbox"
ROOT_UPDTIME: Final = "updateTime"

MY_UNSUPPORTED: Final = str("Unsupported")
MY_UNDEFINED: Final = str("Undefined")

class FordpassDataHandler:
    # Helper functions to simplify the callable implementations
    @staticmethod
    def to_camel(s):
        # Use regular expression substitution to replace underscores and hyphens with spaces,
        # then title case the string (capitalize the first letter of each word), and remove spaces
        s = sub(r"(_|-)+", " ", s).title().replace(" ", "")

        # Join the string, ensuring the first letter is lowercase
        return ''.join([s[0].lower(), s[1:]])

    @staticmethod
    def get_events(data):
        """Get the "events" dictionary."""
        return data.get(ROOT_EVENTS, {})

    @staticmethod
    def get_states(data):
        """Get the "states" dictionary."""
        return data.get(ROOT_STATES, {})

    @staticmethod
    def get_vehicles(data):
        """Get the "vehicles" list."""
        return data.get(ROOT_VEHICLES, [])

    @staticmethod
    def get_vehicle(data):
        """Get the single vehicle-profile."""
        a_vin = data.get("vin", None)
        if a_vin is None or len(str(a_vin)) == 0:
            return {}

        a_vin = str(a_vin)
        for a_veh in data.get(ROOT_VEHICLES, []):
            if isinstance(a_veh, dict):
                if a_vin == str(a_veh.get("vin", "vin-unknown")):
                    return a_veh
        return {}

    @staticmethod
    def get_metrics(data):
        """Get the metrics dictionary."""
        return data.get(ROOT_METRICS, {})

    @staticmethod
    def get_preferred_charge_times(data):
        """Get the metrics dictionary."""
        return data.get(ROOT_PREFERRED_CHARGE_TIMES, {})

    @staticmethod
    def get_energy_transfer_status(data):
        """Get the metrics dictionary."""
        return data.get(ROOT_ENERGY_TRANSFER_STATUS, {})

    @staticmethod
    def get_energy_transfer_logs_list(data):
        """Get the metrics dictionary."""
        return data.get(ROOT_ENERGY_TRANSFER_LOGS, {}).get("energyTransferLogs", [])

    @staticmethod
    def get_value_for_metrics_key(data, metrics_key, default=MY_UNSUPPORTED):
        """Get a value from metrics with a default fallback."""
        return data.get(ROOT_METRICS, {}).get(metrics_key, {}).get("value", default)

    @staticmethod
    def get_metrics_dict(data, metrics_key):
        """Get a complete metrics dictionary."""
        return data.get(ROOT_METRICS, {}).get(metrics_key, {})

    @staticmethod
    def get_attr_of_metrics_value_dict(data, metrics_key, metrics_attr, default=MY_UNSUPPORTED):
        """Get an attribute that is present in the value dict."""
        return data.get(ROOT_METRICS, {}).get(metrics_key, {}).get("value", {}).get(metrics_attr, default)

    @staticmethod
    def get_value_at_index_for_metrics_key(data, metrics_key, index=0, default=MY_UNSUPPORTED):
        sub_data = data.get(ROOT_METRICS, {}).get(metrics_key, [{}])
        if len(sub_data) > index:
            return sub_data[index].get("value", default)
        else:
            return default

    @staticmethod
    def localize_distance(value, units):
        if value is not None and value != MY_UNSUPPORTED:
            try:
                if not isinstance(value, Number):
                    value = float(value)
                if units is not None:
                    return units.length(value, UnitOfLength.KILOMETERS)
                else:
                    return value
            except ValueError as ve:
                _LOGGER.debug(f"Invalid distance value: '{value}' caused {ve}")
            except BaseException as e:
                _LOGGER.debug(f"Invalid distance value: '{value}' caused {type(e).__name__} {e}")
        return None

    @staticmethod
    def localize_temperature(value, units):
        if value is not None and value != MY_UNSUPPORTED:
            try:
                if not isinstance(value, Number):
                    value = float(value)
                if units is not None:
                    return units.temperature(value, UnitOfTemperature.CELSIUS)
                else:
                    return value
            except ValueError as ve:
                _LOGGER.debug(f"Invalid temperature value: '{value}' caused {ve}")
            except BaseException as e:
                _LOGGER.debug(f"Invalid temperature value: '{value}' caused {type(e).__name__} {e}")
        return None

    @staticmethod
    def is_essential_vehicle_data_available(data):
        if data is not None and ROOT_METRICS in data:
            return len(data.get(ROOT_METRICS, {}).keys()) > 0
        return False

    ###########################################################
    # State- and attribute-callable functions grouped by Tag
    ###########################################################

    # ODOMETER state
    def get_odometer_state(data:dict, prev_state=None):
        new_odometer = FordpassDataHandler.get_value_for_metrics_key(data, "odometer", None)
        if new_odometer is not None and isinstance(new_odometer, Number):

            # make sure that the prev_state is a number...
            try:
                if prev_state is not None and not isinstance(prev_state, Number):
                    prev_state = float(prev_state)
            except BaseException as exc:
                _LOGGER.debug(f"get_odometer_state(): invalid prev_state value: '{prev_state}' caused {type(exc).__name__} {exc}")
                prev_state = None

            # we make sure that the prev_state is a number (few lines above)...
            if prev_state is None or new_odometer >= prev_state:
                return new_odometer

        return prev_state

    # FUEL state + attributes
    def get_fuel_state(data:dict, prev_state=None):
        fuel_level = FordpassDataHandler.get_value_for_metrics_key(data, "fuelLevel", None)
        if fuel_level is not None and isinstance(fuel_level, Number):
            return round(fuel_level)
        return None

    def get_fuel_attrs(data:dict, units:UnitSystem):
        attrs = {}
        fuel_range = FordpassDataHandler.get_value_for_metrics_key(data, "fuelRange")
        if isinstance(fuel_range, Number):
            attrs["fuelRange"] = FordpassDataHandler.localize_distance(fuel_range, units)

        # for PEV's
        battery_range = FordpassDataHandler.get_value_for_metrics_key(data, "xevBatteryRange")
        if isinstance(battery_range, Number):
            attrs["batteryRange"] = FordpassDataHandler.localize_distance(battery_range, units)

        return attrs

    # FUEL RANGE (distance to empty) state
    def get_fuel_range_state(data:dict, prev_state=None):
        fuel_range = FordpassDataHandler.get_value_for_metrics_key(data, "fuelRange")
        if isinstance(fuel_range, Number):
            return round(float(fuel_range))
        return None


    # SOC state + attributes
    def get_soc_state(data:dict, prev_state=None):
        battery_soc = FordpassDataHandler.get_value_for_metrics_key(data, "xevBatteryStateOfCharge")
        if isinstance(battery_soc, Number):
            return round(float(battery_soc), 2)
        return None

    def get_soc_attrs(data:dict, units:UnitSystem):
        battery_range = FordpassDataHandler.get_value_for_metrics_key(data, "xevBatteryRange")
        if isinstance(battery_range, Number):
            return {"batteryRange": FordpassDataHandler.localize_distance(battery_range, units)}
        return None


    # BATTERY state + attributes
    def get_battery_state(data:dict, prev_state=None):
        battery_voltage = FordpassDataHandler.get_value_for_metrics_key(data, "batteryStateOfCharge")
        if isinstance(battery_voltage, Number):
            return round(float(battery_voltage), 0)
        return None

    def get_battery_attrs(data:dict, units:UnitSystem):
        attrs = {}
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "batteryVoltage" in data_metrics:
            if str(data_metrics["batteryVoltage"].get("vehicleBattery", MY_UNDEFINED)).lower() == "primary_battery":
                attrs["batteryVoltage"] = FordpassDataHandler.get_value_for_metrics_key(data, "batteryVoltage")
            else:
                attrs["batteryVoltageObject"] = data_metrics.get("batteryVoltage", 0)

        if "batteryLoadStatus" in data_metrics:
            if str(data_metrics["batteryLoadStatus"].get("vehicleBattery", MY_UNDEFINED)).lower() == "primary_battery":
                attrs["batteryLoadStatus"] = FordpassDataHandler.get_value_for_metrics_key(data, "batteryLoadStatus")
            else:
                attrs["batteryLoadStatusObject"] = data_metrics.get("batteryLoadStatus", MY_UNSUPPORTED)
        return attrs or None


    # SEATBELT attributes
    def get_seatbelt_attrs(data:dict, units:UnitSystem):
        attrs = {}
        for a_seat in FordpassDataHandler.get_metrics(data).get("seatBeltStatus", [{}]):
            if "vehicleOccupantRole" in a_seat and "value" in a_seat:
                attrs[FordpassDataHandler.to_camel(a_seat["vehicleOccupantRole"])] = a_seat["value"]
        return attrs or None


    # TIRE_PRESSURE attributes
    def get_tire_pressure_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "tirePressure" not in data_metrics:
            return None

        attrs = {}
        digits = 0
        if units.pressure_unit == UnitOfPressure.PSI:
            digits = 1
        elif units.pressure_unit == UnitOfPressure.BAR:
            digits = 2

        def get_value_str(a_val:Number, units:UnitSystem, digits:int):
            # INH2O is our "raw" format for pressure...
            if units.pressure_unit == UnitOfPressure.INH2O:
                return f"{a_val}"
            return f"{round(units.pressure(a_val, UnitOfPressure.KPA), digits)} {units.pressure_unit}"

        if "tirePressure" in data_metrics:
            for a_tire in data_metrics["tirePressure"]:
                a_val = a_tire.get("value", MY_UNSUPPORTED)
                if a_val is not None and a_val != MY_UNSUPPORTED and isinstance(a_val, Number):
                    if "vehicleWheel" in a_tire:
                        attrs[FordpassDataHandler.to_camel(a_tire["vehicleWheel"])] = get_value_str(a_val, units, digits)
                        a_placard_val = a_tire.get("wheelPlacardFront", a_tire.get("wheelPlacardRear", MY_UNSUPPORTED))
                        if a_placard_val is not None and a_placard_val != MY_UNSUPPORTED:
                            if isinstance(a_placard_val, Number):
                                attrs[f"{FordpassDataHandler.to_camel(a_tire['vehicleWheel'])}_placard"] = get_value_str(a_placard_val, units, digits)
                            else:
                                str_a_placard_val = str(a_placard_val).strip()
                                do_fallback = True
                                if '/' in str_a_placard_val:
                                    vals_list = str_a_placard_val.split('/')
                                    if len(vals_list) == 2:
                                        attrs[f"{FordpassDataHandler.to_camel(a_tire['vehicleWheel'])}_placard"] = f"{get_value_str(float(vals_list[0]), units, digits)}/{get_value_str(float(vals_list[1]), units, digits)}"
                                        do_fallback = False

                                if do_fallback:
                                    attrs[f"{FordpassDataHandler.to_camel(a_tire['vehicleWheel'])}_placard"] = str_a_placard_val

        if "tirePressureStatus" in data_metrics:
            for a_tire in data_metrics["tirePressureStatus"]:
                a_val = a_tire.get("value", MY_UNSUPPORTED)
                if a_val is not None and a_val != MY_UNSUPPORTED:
                    if "vehicleWheel" in a_tire:
                        attrs[f"{FordpassDataHandler.to_camel(a_tire['vehicleWheel'])}_state"] = a_val

        if "tirePressureSystemStatus" in data_metrics:
            count = 0
            for a_system_state in data_metrics["tirePressureSystemStatus"]:
                a_val = a_system_state.get("value", MY_UNSUPPORTED)
                if a_val is not None and a_val != MY_UNSUPPORTED:
                    if "vehicleWheel" in a_system_state:
                        attrs[f"{FordpassDataHandler.to_camel(a_system_state['vehicleWheel'])}_system_state"] = a_val
                    else:
                        if count == 0:
                            attrs[f"systemState"] = a_val
                        else:
                            attrs[f"systemState{count}"] = a_val
                        count += 1

        return attrs


    # GPS state + attributes [+ LAT & LON getters for device tracker]
    def get_gps_state(data:dict, prev_state=None):
        return FordpassDataHandler.get_metrics(data).get("position", {}).get("value", {}).get("location", {})

    def get_gps_attrs(data:dict, units:UnitSystem):
        pos_data = FordpassDataHandler.get_metrics_dict(data, "position")
        if pos_data is None or not isinstance(pos_data, dict):
            return None
        # we just make 100% sure that pos_data is a copied dict...
        attrs = dict(pos_data)
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "compassDirection" in data_metrics:
            attrs["compassDirection"] = data_metrics.get("compassDirection", {}).get("value", MY_UNSUPPORTED)
        if "heading" in data_metrics:
            attrs["heading"] = data_metrics.get("heading", {}).get("value", MY_UNSUPPORTED)
        return attrs or None

    def get_gps_tracker_attrs(data:dict, units:UnitSystem):
        # units will be 'None' in this case (just to let you know)
        position_data = FordpassDataHandler.get_value_for_metrics_key(data, "position")
        attrs = {}
        if "location" in position_data and "alt" in position_data["location"]:
            attrs["Altitude"] = position_data["location"]["alt"]
        if "gpsCoordinateMethod" in position_data:
            attrs["gpsCoordinateMethod"] = position_data["gpsCoordinateMethod"]
        if "gpsDimension" in position_data:
            attrs["gpsDimension"] = position_data["gpsDimension"]
        return attrs or None

    def get_gps_lat(data) -> float:
        val = FordpassDataHandler.get_gps_state(data, None).get("lat", MY_UNSUPPORTED)
        if val != MY_UNSUPPORTED:
            return float(val)
        return None

    def get_gps_lon(data) -> float:
        val = FordpassDataHandler.get_gps_state(data, None).get("lon", MY_UNSUPPORTED)
        if val != MY_UNSUPPORTED:
            return float(val)
        return None


    # ALARM attributes
    def get_alarm_attrs(data:dict, units:UnitSystem):
        alarm_data = FordpassDataHandler.get_metrics_dict(data, "alarmStatus")
        if alarm_data is None or not isinstance(alarm_data, dict):
            return None
        # make sure that alarm_data is a copied dict...
        attrs = dict(alarm_data)
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "panicAlarmStatus" in data_metrics:
            val = data_metrics.get("panicAlarmStatus", {}).get("value", MY_UNSUPPORTED)
            if val != MY_UNSUPPORTED:
                attrs["panicAlarmStatus"] = val
        return attrs or None


    # DOOR_LOCK state
    def get_door_lock_state(data:dict, prev_state=None):
        # EXAMPLE data:

        # # UNKNOWN
        # obj1 = [{
        #     "updateTime": "2025-06-30T05:34:24.902Z",
        #     "oemCorrelationId": "xxx",
        #     "value": "LOCKED",
        #     "vehicleDoor": "FRONT_LEFT",
        #     "determinationMethod": "ACTUAL"
        # }, {
        #     "updateTime": "2025-06-30T05:34:24.902Z",
        #     "oemCorrelationId": "xxx",
        #     "value": "LOCKED",
        #     "vehicleDoor": "FRONT_RIGHT",
        #     "determinationMethod": "ACTUAL"
        # }, {
        #     "updateTime": "2025-06-30T05:34:24.902Z",
        #     "oemCorrelationId": "xxx",
        #     "value": "LOCKED",
        #     "vehicleDoor": "REAR_LEFT",
        #     "determinationMethod": "ACTUAL"
        # }, {
        #     "updateTime": "2025-06-30T05:34:24.902Z",
        #     "oemCorrelationId": "xxx",
        #     "value": "LOCKED",
        #     "vehicleDoor": "REAR_RIGHT",
        #     "determinationMethod": "ACTUAL"
        # }]
        #
        # # MACH-E
        # obj2 = [{
        #     "updateTime": "2025-06-09T11:09:31Z",
        #     "oemCorrelationId": "xxx",
        #     "value": "LOCKED",
        #     "vehicleDoor": "UNSPECIFIED_FRONT",
        #     "vehicleOccupantRole": "DRIVER",
        #     "vehicleSide": "DRIVER"
        # }, {
        #     "updateTime": "2025-06-09T11:09:31Z",
        #     "oemCorrelationId": "xxx",
        #     "value": "LOCKED",
        #     "vehicleDoor": "ALL_DOORS"
        # }]
        #
        # # F150
        # obj3 = [{
        #     "updateTime": "2025-06-13T00:05:54Z",
        #     "oemCorrelationId": "xxx",
        #     "tags": {
        #         "DOOR_LATCH_TYPE": "MECHANICAL"
        #     },
        #     "value": "UNKNOWN",
        #     "vehicleDoor": "UNSPECIFIED_REAR",
        #     "vehicleOccupantRole": "PASSENGER",
        #     "vehicleSide": "DRIVER"
        # }, {
        #     "updateTime": "2025-06-13T00:05:54Z",
        #     "oemCorrelationId": "xxx",
        #     "tags": {
        #         "DOOR_LATCH_TYPE": "MECHANICAL"
        #     },
        #     "value": "UNKNOWN",
        #     "vehicleDoor": "INNER_TAILGATE",
        #     "vehicleOccupantRole": "UNKNOWN",
        #     "vehicleSide": "UNKNOWN"
        # }, {
        #     "updateTime": "2025-06-13T00:05:54Z",
        #     "oemCorrelationId": "xxx",
        #     "tags": {
        #         "DOOR_LATCH_TYPE": "MECHANICAL"
        #     },
        #     "value": "UNKNOWN",
        #     "vehicleDoor": "TAILGATE",
        #     "vehicleOccupantRole": "UNKNOWN",
        #     "vehicleSide": "UNKNOWN"
        # }, {
        #     "updateTime": "2025-06-13T00:05:54Z",
        #     "oemCorrelationId": "xxx",
        #     "tags": {
        #         "DOOR_LATCH_TYPE": "MECHANICAL"
        #     },
        #     "value": "UNKNOWN",
        #     "vehicleDoor": "FRUNK",
        #     "vehicleOccupantRole": "UNKNOWN",
        #     "vehicleSide": "UNKNOWN"
        # }, {
        #     "updateTime": "2025-06-13T01:42:10Z",
        #     "oemCorrelationId": "xxx",
        #     "value": "LOCKED",
        #     "vehicleDoor": "ALL_DOORS"
        # }, {
        #     "updateTime": "2025-06-13T01:42:10Z",
        #     "oemCorrelationId": "xxx",
        #     "value": "LOCKED",
        #     "vehicleDoor": "UNSPECIFIED_FRONT",
        #     "vehicleOccupantRole": "DRIVER",
        #     "vehicleSide": "DRIVER"
        # }]

        # KNOWN-STATES/VALUE:
        # "UNKNOWN",
        # "LOCKED",
        # "UNLOCKED",
        # "DOUBLE_LOCKED",
        # "NO_LOCKABLE_DEVICE",
        # "UNRECOGNIZED"

        data_metrics = FordpassDataHandler.get_metrics(data)

        all_doors = data_metrics.get("doorLockStatus", [])
        required_locked_doors = len(all_doors)

        if required_locked_doors == 0:
            _LOGGER.debug("No doorLockStatus found in the data - returning UNSUPPORTED")
            return MY_UNSUPPORTED

        locked_doors = 0
        for a_lock_state in all_doors:
            a_upper_case_lock_value = a_lock_state.get("value", MY_UNSUPPORTED).upper()
            if a_upper_case_lock_value in ("LOCKED", "DOUBLE_LOCKED"):
                # if we have an ALL_DOORS lock state, we can ignore the other door lock states
                if "vehicleDoor" in a_lock_state and a_lock_state["vehicleDoor"].upper() == "ALL_DOORS":
                    # we instantly return the 'VEHICLE_LOCK_STATE_LOCKED' and skip the complete
                    # loop [and don't bother with any additional stuff]
                    return VEHICLE_LOCK_STATE_LOCKED
                else:
                    locked_doors += 1

            # we ignore unknown, or MECHANICAL door latch types...
            elif a_upper_case_lock_value == "UNKNOWN" or ("tags" in a_lock_state and "DOOR_LATCH_TYPE" in a_lock_state["tags"] and a_lock_state["tags"]["DOOR_LATCH_TYPE"] == "MECHANICAL"):
                required_locked_doors -= 1

        if locked_doors > 0:
            if locked_doors >= required_locked_doors:
                return VEHICLE_LOCK_STATE_LOCKED
            else:
                return VEHICLE_LOCK_STATE_PARTLY
        else:
            return VEHICLE_LOCK_STATE_UNLOCKED

    def get_door_lock_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        attrs = {}
        for a_door in data_metrics.get("doorLockStatus", []):
            if "vehicleSide" in a_door:
                if "vehicleDoor" in a_door and str(a_door['vehicleDoor']).upper() == "UNSPECIFIED_FRONT":
                    attrs[FordpassDataHandler.to_camel(f"{a_door['vehicleSide']} FRONT")] = a_door['value']
                elif "vehicleDoor" in a_door and str(a_door['vehicleDoor']).upper() == "UNSPECIFIED_REAR":
                    attrs[FordpassDataHandler.to_camel(f"{a_door['vehicleSide']} REAR")] = a_door['value']
                else:
                    attrs[FordpassDataHandler.to_camel(str(a_door['vehicleDoor']))] = a_door['value']
            else:
                attrs[FordpassDataHandler.to_camel(str(a_door["vehicleDoor"]))] = a_door['value']
        return attrs


    # DOOR_STATUS state + attributes
    def get_door_status_state(data:dict, prev_state=None):
        return_closed_by_default = True
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "doorStatus" in data_metrics:
            for value in data_metrics.get("doorStatus", []):
                a_value_uc = value["value"].upper()
                if a_value_uc in ("CLOSED", "INVALID", "UNKNOWN"):
                    continue
                elif a_value_uc == "AJAR":
                    return "Ajar"
                return "Open"
        else:
            return_closed_by_default = False

        if "hoodStatus" in data_metrics and "value" in data_metrics["hoodStatus"]:
            a_value_uc = data_metrics["hoodStatus"]["value"].upper()
            if a_value_uc == "OPEN":
                return "Open"
            elif a_value_uc == "AJAR":
                return "Ajar"
            return "Closed"
        if return_closed_by_default:
            return "Closed"
        return None

    def get_door_status_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        attrs = {}
        if "doorStatus" in data_metrics:
            for a_door in data_metrics.get("doorStatus", []):
                a_value_uc = a_door['value'].upper()
                if "vehicleSide" in a_door:
                    if "vehicleDoor" in a_door and str(a_door['vehicleDoor']).upper() == "UNSPECIFIED_FRONT":
                        attrs[FordpassDataHandler.to_camel(f"{a_door['vehicleSide']} FRONT")] = a_value_uc
                    elif "vehicleDoor" in a_door and str(a_door['vehicleDoor']).upper() == "UNSPECIFIED_REAR":
                        attrs[FordpassDataHandler.to_camel(f"{a_door['vehicleSide']} REAR")] = a_value_uc
                    else:
                        attrs[FordpassDataHandler.to_camel(str(a_door['vehicleDoor']))] = a_value_uc
                else:
                    attrs[FordpassDataHandler.to_camel(str(a_door["vehicleDoor"]))] = a_value_uc

        if "hoodStatus" in data_metrics and "value" in data_metrics["hoodStatus"]:
            attrs["hood"] = data_metrics["hoodStatus"]["value"].upper()

        return attrs if len(attrs) > 0 else None


    # WINDOW_POSITION state + attributes
    def get_window_position_state(data:dict, prev_state=None):
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "windowStatus" in data_metrics:
            for window in data_metrics.get("windowStatus", []):
                windowrange = window.get("value", {}).get("doubleRange", {})
                # TODO: WE MIST DEBUG THIS!!
                # I want to return also "Half" (half open)
                if windowrange.get("lowerBound", 0.0) != 0.0 or windowrange.get("upperBound", 0.0) != 0.0:
                    return "Open"
            return "Closed"
        return None

    def get_window_position_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        attrs = {}
        for a_window in data_metrics.get("windowStatus", []):
            if "value" in a_window:
                if "vehicleWindow" in a_window and a_window["vehicleWindow"].upper().startswith("UNSPECIFIED_"):
                    front_or_rear_txt = a_window["vehicleWindow"].split("_")[1]
                    if front_or_rear_txt.upper() == "FRONT":
                        attrs[FordpassDataHandler.to_camel(a_window["vehicleSide"])] = a_window["value"]
                    else:
                        attrs[FordpassDataHandler.to_camel(front_or_rear_txt + "_" + a_window["vehicleSide"])] = a_window["value"]
                else:
                    attrs[FordpassDataHandler.to_camel(a_window["vehicleWindow"])] = a_window["value"]
            else:
                attrs[FordpassDataHandler.to_camel(a_window["vehicleWindow"] + "_") + a_window["vehicleSide"]] = a_window

        return attrs if len(attrs) > 0 else None

    #@staticmethod
    # def get_specific_window_position(data, window_type: str, side: str, prev_state=None):
    #     """Get the position for a specific window. window_type: 'FRONT' or 'REAR', side: 'DRIVER' or 'PASSENGER'"""
    #     data_metrics = FordpassDataHandler.get_metrics(data)
    #     for window in data_metrics.get("windowStatus", []):
    #         vehicle_window = window.get("vehicleWindow", "").upper()
    #         vehicle_side = window.get("vehicleSide", "").upper()
    #
    #         # Match window type (FRONT/REAR) and side (DRIVER/PASSENGER)
    #         is_front = window_type.upper() == "FRONT" and "FRONT" in vehicle_window
    #         is_rear = window_type.upper() == "REAR" and "REAR" in vehicle_window
    #         is_matching_side = side.upper() == vehicle_side
    #
    #         if (is_front or is_rear) and is_matching_side:
    #             windowrange = window.get("value", {}).get("doubleRange", {})
    #             if windowrange.get("lowerBound", 0.0) != 0.0 or windowrange.get("upperBound", 0.0) != 0.0:
    #                 return "Open"
    #             return "Closed"
    #     return None
    #
    # def get_driver_window_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_specific_window_position(data, "FRONT", "DRIVER")
    #
    # def get_passenger_window_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_specific_window_position(data, "FRONT", "PASSENGER")
    #
    # def get_rear_driver_window_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_specific_window_position(data, "REAR", "DRIVER")
    #
    # def get_rear_passenger_window_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_specific_window_position(data, "REAR", "PASSENGER")

    # LAST_REFRESH state
    def get_last_refresh_state(data:dict, prev_state=None):
        return dt_util.as_local(dt_util.parse_datetime(data.get(ROOT_UPDTIME, "1970-01-01T00:00:00.000Z")))


    # ELVEH state + attributes
    def get_elveh_state(data:dict, prev_state=None):
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "xevBatteryRange" in data_metrics:
            val = data_metrics.get("xevBatteryRange", {}).get("value", MY_UNSUPPORTED)
            if val != MY_UNSUPPORTED and isinstance(val, Number):
                return round(val, 2)
        return None

    def get_elveh_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "xevBatteryRange" not in data_metrics:
            return None

        attrs = {}
        metrics_mapping = {
            # Standard metrics with units parameter (even if not used)
            "xevBatteryIoCurrent":              ("batteryAmperage", lambda value, units: float(value), 0),
            "xevBatteryVoltage":                ("batteryVoltage", lambda value, units: float(value), 0),
            "xevBatteryStateOfCharge":          ("batteryCharge", lambda value, units: value, 0),
            "xevBatteryActualStateOfCharge":    ("batteryActualCharge", lambda value, units: value, 0),
            "xevBatteryPerformanceStatus":      ("batteryPerformanceStatus", lambda value, units: value, MY_UNSUPPORTED),
            "xevBatteryEnergyRemaining":        ("batteryEnergyRemaining", lambda value, units: value, 0),
            "xevBatteryCapacity":               ("maximumBatteryCapacity", lambda value, units: value, 0),
            "xevBatteryMaximumRange":           ("maximumBatteryRange", lambda value, units: FordpassDataHandler.localize_distance(value, units), 0),
            "tripXevBatteryRangeRegenerated":   ("tripRangeRegenerated", lambda value, units: FordpassDataHandler.localize_distance(value, units), 0),
            # tripXevBatteryChargeRegenerated should be a previous FordPass feature called
            # "Driving Score". A % based on how much regen vs brake you use
            "tripXevBatteryChargeRegenerated":  ("tripDrivingScore", lambda value, units: value, 0),
            "xevTractionMotorVoltage":          ("motorVoltage", lambda value, units: float(value), 0),
            "xevTractionMotorCurrent":          ("motorAmperage", lambda value, units: float(value), 0),
        }

        # Process all metrics in a single loop
        for metric_key, (attr_name, transform_fn, default) in metrics_mapping.items():
            if metric_key in data_metrics:
                value = data_metrics.get(metric_key, {}).get("value", default)
                attrs[attr_name] = transform_fn(value, units)

        # Returning 0 in else - to prevent attribute from not displaying
        if "xevBatteryIoCurrent" in data_metrics and "xevBatteryVoltage" in data_metrics:
            batt_volt = attrs.get("batteryVoltage", 0)
            batt_amps = attrs.get("batteryAmperage", 0)

            if isinstance(batt_volt, Number) and batt_volt != 0 and isinstance(batt_amps, Number) and batt_amps != 0:
                attrs["batterykW"] = round((batt_volt * batt_amps) / 1000, 2)
            else:
                attrs["batterykW"] = 0

        # Returning 0 in else - to prevent attribute from not displaying
        if "xevTractionMotorVoltage" in data_metrics and "xevTractionMotorCurrent" in data_metrics:
            motor_volt = attrs.get("motorVoltage", 0)
            motor_amps = attrs.get("motorAmperage", 0)
            if isinstance(motor_volt, Number) and motor_volt != 0 and isinstance(motor_amps, Number) and motor_amps != 0:
                attrs["motorkW"] = round((motor_volt * motor_amps) / 1000, 2)
            else:
                attrs["motorkW"] = 0

        xev_next_departure_time_schedule_id = None
        xev_next_departure_time_location_id = None

        if "customMetrics" in data_metrics:
            for a_key, a_metric in data_metrics.get("customMetrics", {}).items():
                if isinstance(a_metric, dict):
                    if "accumulated-vehicle-speed-cruising-coaching-score" in a_key:
                        attrs["tripSpeedScore"] = a_metric.get("value")

                    if "accumulated-deceleration-coaching-score" in a_key:
                        attrs["tripDecelerationScore"] = a_metric.get("value")

                    if "accumulated-acceleration-coaching-score" in a_key:
                        attrs["tripAccelerationScore"] = a_metric.get("value")

                    if "custom:vehicle-electrical-efficiency" in a_key:
                        # Still don't know what this value is, but if I add it and get more data it could help to figure it out
                        attrs["tripElectricalEfficiency"] = a_metric.get("value")

                    if "custom:xevRemoteDataResponseStatus" in a_key:
                        attrs["remoteDataResponseStatus"] = a_metric.get("value")

                    if ":custom:xev-" in a_key:
                        if "next-departure-time-schedule-id" in a_key:
                            xev_next_departure_time_schedule_id = a_metric.get("value")
                        elif "next-departure-time-location-id" in a_key:
                            xev_next_departure_time_location_id = a_metric.get("value")
                        else:
                            entryName = FordpassDataHandler.to_camel(a_key.split(":custom:xev-")[1])
                            attrs[entryName] = a_metric.get("value")

        # handling of possible existing DepartureSchedulesSetting... [find the next departure time for the vehicle]
        # either by the 'xev_next_departure_time_schedule_id' and 'xev_next_departure_time_location_id'
        # OR by simply fetching the "next" enabled scheduled from "now"...
        departure_schedules_setting_obj = data_metrics.get("configurations", {}).get("xevDepartureSchedulesSetting", {}).get("value", {})
        if departure_schedules_setting_obj.get("departureScheduleFeatureStatus", "OFF").upper() == "ON":
            xev_departure_locations = departure_schedules_setting_obj.get("departureLocations", {})
            if len(xev_departure_locations) > 0:
                attrs["nextScheduledDepartureTime"] = MY_UNDEFINED

                # we are either in the situation, that the backend provides a xev_next_departure_time_schedule_id
                # and a optional xev_next_departure_time_location_id
                if xev_next_departure_time_schedule_id is not None: #and xev_next_departure_time_location_id is not None:
                    # IF there is a 'schedule_id' defined, then we set the attribute, in order to make the processing
                    # of this data a bit easier - since you must not check for existence of both id's all the time
                    for a_depart_location in xev_departure_locations:
                        if "departureSchedules" in a_depart_location and (
                                len(xev_departure_locations) == 1 or
                                a_depart_location.get("locationId", None) == xev_next_departure_time_location_id
                        ):
                            for a_schedule in a_depart_location["departureSchedules"]:
                                if str(a_schedule.get("scheduleId", None)) == str(xev_next_departure_time_schedule_id):
                                    next_departure_datetime = FordpassDataHandler._get_next_departure_time_for_schedule(a_schedule)
                                    if next_departure_datetime is not None:
                                        if isinstance(next_departure_datetime, datetime):
                                            attrs["nextScheduledDepartureTime"] = next_departure_datetime
                                        break
                else:
                    # or we simply fetch the NEXT enabled one...
                    departures = []
                    for a_depart_location in xev_departure_locations:
                        for a_schedule in a_depart_location["departureSchedules"]:
                            next_departure_datetime = FordpassDataHandler._get_next_departure_time_for_schedule(a_schedule)
                            if next_departure_datetime is not None and isinstance(next_departure_datetime, datetime):
                                departures.append(next_departure_datetime)

                    attrs["nextScheduledDepartureTime"] = min(departures, default=MY_UNDEFINED) if len(departures) > 0 else MY_UNDEFINED

        data_events = FordpassDataHandler.get_events(data)
        if "customEvents" in data_events:
            trip_data_str = data_events.get("customEvents", {}).get("xev-key-off-trip-segment-data", {}).get("oemData", {}).get("trip_data", {}).get("stringArrayValue", [])
            for dataStr in trip_data_str:
                tripData = json.loads(dataStr)
                if "ambient_temperature" in tripData and isinstance(tripData["ambient_temperature"], Number):
                    attrs["tripAmbientTemp"] = FordpassDataHandler.localize_temperature(tripData["ambient_temperature"], units)
                if "outside_air_ambient_temperature" in tripData and isinstance(tripData["outside_air_ambient_temperature"], Number):
                    attrs["tripOutsideAirAmbientTemp"] = FordpassDataHandler.localize_temperature(tripData["outside_air_ambient_temperature"], units)
                if "trip_duration" in tripData:
                    attrs["tripDuration"] = str(dt_util.parse_duration(str(tripData["trip_duration"])))
                if "cabin_temperature" in tripData and isinstance(tripData["cabin_temperature"], Number):
                    attrs["tripCabinTemp"] = FordpassDataHandler.localize_temperature(tripData["cabin_temperature"], units)
                if "energy_consumed" in tripData and isinstance(tripData["energy_consumed"], Number):
                    attrs["tripEnergyConsumed"] = round(tripData["energy_consumed"] / 1000, 2)
                if "distance_traveled" in tripData and isinstance(tripData["distance_traveled"], Number):
                    attrs["tripDistanceTraveled"] = FordpassDataHandler.localize_distance(tripData["distance_traveled"], units)

                if "energy_consumed" in tripData and isinstance(tripData["energy_consumed"], Number)  and "distance_traveled" in tripData and isinstance(tripData["distance_traveled"], Number):
                    if attrs["tripDistanceTraveled"] == 0 or attrs["tripEnergyConsumed"] == 0:
                        attrs["tripEfficiency"] = 0
                    else:
                        attrs["tripEfficiency"] = attrs["tripDistanceTraveled"] / attrs["tripEnergyConsumed"]
        return attrs

    def _get_next_departure_time_for_schedule(a_schedule: dict):
        if a_schedule.get("scheduleStatus", "OFF").upper() == "ON":
            a_schedule_obj = a_schedule.get("schedule", {})
            if len(a_schedule_obj) > 0:
                time_obj = a_schedule_obj.get("weeklySchedule", {})
                day_of_week = time_obj.get("dayOfWeek", MY_UNSUPPORTED).upper()
                time_of_day = time_obj.get("timeOfDay", MY_UNSUPPORTED)
                tz = a_schedule_obj.get("timeZone", MY_UNSUPPORTED)

                if "LOCAL_TIME" == tz:
                    if day_of_week in DAYS_MAP and time_of_day != MY_UNSUPPORTED:
                        return FordpassDataHandler._next_weekly_departure(day_of_week, time_of_day)

                # we must be able to distinguish between a schedule that is OFF and a schedule that is ON
                # but has no LOCAL_TIME timezone defined
                return "NO-LOCAL_TIME-TZ"

        return None

    def _next_weekly_departure(day_of_week: str, time_of_day: str) -> datetime:
        """Return the next local occurrence of a weekly departure."""
        now = dt_util.now()
        target = datetime.strptime(time_of_day, "%H:%M").time()
        departure = now.replace(hour=target.hour, minute=target.minute, second=0, microsecond=0) + timedelta(days=(DAYS_MAP[day_of_week] - now.weekday()) % 7)
        return departure if departure > now else departure + timedelta(days=7)

    # AUTO_UPDATE state + on/off
    def get_auto_updates_state(data:dict, prev_state=None):
        return (data.get(ROOT_METRICS, {})
                .get("configurations", {})
                .get("automaticSoftwareUpdateOptInSetting",{})
                .get("value", MY_UNSUPPORTED))

    async def on_off_auto_updates(data:dict, vehicle, turn_on:bool) -> bool:
        if turn_on:
            return await vehicle.auto_updates_on()
        else:
            return await vehicle.auto_updates_off()


    # ELVEH_CHARGING start/stop cancel/pause
    # def get_start_stop_charge_switch_state(data:dict, prev_state=None):
    #     # we will use a ha switch entity for this, so we need to return "ON" or "OFF"
    #     data_metrics = FordpassDataHandler.get_metrics(data)
    #     val = data_metrics.get("xevPlugChargerStatus", {}).get("value", UNSUPPORTED)
    #     if val != UNSUPPORTED:
    #         val = val.upper()
    #         if val == XEVPLUGCHARGER_STATE_CHARGING or val == XEVPLUGCHARGER_STATE_CHARGINGAC:
    #             return "ON"
    #         elif val == XEVPLUGCHARGER_STATE_CONNECTED and "xevBatteryChargeDisplayStatus" in data_metrics:
    #             secondary_val = data_metrics.get("xevBatteryChargeDisplayStatus", {}).get("value", UNSUPPORTED).upper()
    #             if secondary_val == XEVBATTERYCHARGEDISPLAY_STATE_IN_PROGRESS:
    #                 return "ON"
    #     return "OFF"
    #
    # async def on_off_start_stop_charge(data:dict, vehicle, turn_on:bool) -> bool:
    #     if turn_on:
    #         return await vehicle.start_charge()
    #     else:
    #         return await vehicle.stop_charge()

    def get_cancel_pause_charge_switch_state(data:dict, prev_state=None):
        # we will use a ha switch entity for this, so we need to return "ON" or "OFF"
        data_metrics = FordpassDataHandler.get_metrics(data)
        val = str(data_metrics.get("xevPlugChargerStatus", {}).get("value", MY_UNSUPPORTED)).upper()
        if val != MY_UNSUPPORTED:
            if val in [XEVPLUGCHARGER_STATE_CHARGING, XEVPLUGCHARGER_STATE_CHARGINGAC]:
                return "ON"
            elif val == XEVPLUGCHARGER_STATE_CONNECTED and "xevBatteryChargeDisplayStatus" in data_metrics:
                secondary_val = str(data_metrics.get("xevBatteryChargeDisplayStatus", {}).get("value", MY_UNSUPPORTED)).upper()
                if secondary_val == XEVBATTERYCHARGEDISPLAY_STATE_IN_PROGRESS:
                    return "ON"
        return "OFF"

    async def on_off_cancel_pause_charge(data:dict, vehicle, turn_on:bool) -> bool:
            if turn_on:
                return await vehicle.cancel_charge()
            else:
                return await vehicle.pause_charge()

    def _get_eleveh_charging_power_from_metrics(data_metrics, plug_must_be_connected:bool):
        def should_exit_on_status(plug_must_be_connected, data_metrics, key, valid_states):
            if key not in data_metrics:
                return False

            state = str(data_metrics.get(key, {}).get("value", MY_UNSUPPORTED)).upper()
            if state == MY_UNSUPPORTED:
                return False

            is_state_in_valid_states = state in valid_states
            # If plug_must_be_connected is True, we want it IN the list (is_state_in_valid_states should be True)
            # If plug_must_be_connected is False, we want it NOT IN the list (is_state_in_valid_states should be False)
            # An inequality check covers both cases:
            return plug_must_be_connected != is_state_in_valid_states

        # 1. Only count power while a charging session is in progress. Outside
        #    a session the charger current keeps the stale value of the last
        #    session (#264) and the battery current carries traction and regen
        #    current while driving, which the timestamp rule below would pick
        #    up as charging (#291).
        # Check Plug Status
        if should_exit_on_status(plug_must_be_connected, data_metrics, "xevPlugChargerStatus",
                                 [XEVPLUGCHARGER_STATE_CONNECTED, XEVPLUGCHARGER_STATE_CHARGING, XEVPLUGCHARGER_STATE_CHARGINGAC]):
            return 0

        # Check Battery Charge Display Status
        if should_exit_on_status(plug_must_be_connected, data_metrics, "xevBatteryChargeDisplayStatus",
                                 [XEVBATTERYCHARGEDISPLAY_STATE_IN_PROGRESS, XEVBATTERYCHARGEDISPLAY_STATE_PAUSED]):
            return 0

        # 2. Parse voltage (if available)...
        if "xevBatteryChargerVoltageOutput" in data_metrics:
            def parse_metric_int(key):
                """Extracts (float_value, datetime) or (0.0, None) if missing/invalid."""
                if key not in data_metrics:
                    return 0.0, None

                a_data_obj = data_metrics[key]
                val = float(a_data_obj.get("value", 0))
                try:
                    dt = datetime.fromisoformat(a_data_obj.get("updateTime", "1970-01-01T00:00:00Z"))
                except BaseException:
                    dt = None
                return val, dt

            volt, _ = parse_metric_int("xevBatteryChargerVoltageOutput")
            if not isinstance(volt, Number) or volt == 0:
                return 0

            # 3. Parse charger and battery current metrics
            ch_amps, ch_dt = parse_metric_int("xevBatteryChargerCurrentOutput")
            batt_amps, batt_dt = parse_metric_int("xevBatteryIoCurrent")

            # 4. Determine amperage based on the newer timestamps
            if ch_dt and batt_dt:
                amps_to_use_for_calc = ch_amps if ch_dt > batt_dt else abs(batt_amps)
            elif ch_dt:
                amps_to_use_for_calc = ch_amps
            elif batt_dt:
                amps_to_use_for_calc = abs(batt_amps)
            else:
                amps_to_use_for_calc = 0

            # 5. Calculate power (kW)
            if isinstance(amps_to_use_for_calc, Number) and amps_to_use_for_calc != 0:
                return round((volt * amps_to_use_for_calc) / 1000, 2)

        else:
            # when there is no 'xevBatteryChargerVoltageOutput' in the data_metrics, then
            # we might be able to find for MEB's (Capri & Explorer) EVs a custom metric
            # that reports the charge power in kW directly, so we check for that
            if "customMetrics" in data_metrics:
                for a_key, a_metric in data_metrics.get("customMetrics", {}).items():
                    if "custom:charge-power-kw" in a_key and isinstance(a_metric, dict):
                        a_value = a_metric.get("value", MY_UNSUPPORTED)
                        if isinstance(a_value, Number):
                            return round(float(a_value), 3)
        return None

    def get_elveh_charging_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "xevBatteryChargeDisplayStatus" not in data_metrics:
            return None
        attrs = {}

        metrics_mapping = {
            "xevPlugChargerStatus": ("plugStatus", lambda value, units: value, MY_UNSUPPORTED),
            "xevChargeStationCommunicationStatus": ("chargingStationStatus", lambda value, units: value, MY_UNSUPPORTED),
            "xevBatteryChargeDisplayStatus": ("chargingStatus", lambda value, units: value, MY_UNSUPPORTED),
            "xevChargeStationPowerType": ("chargingType", lambda value, units: value, MY_UNSUPPORTED),
            "xevBatteryChargerVoltageOutput": ("chargingVoltage", lambda value, units: float(value), 0),
            "xevBatteryChargerCurrentOutput": ("chargingAmperage", lambda value, units: float(value), 0),
            "xevBatteryTemperature": ("batteryTemperature", lambda value, units: FordpassDataHandler.localize_temperature(value, units), 0),
            "xevBatteryStateOfCharge": ("stateOfCharge", lambda value, units: value, 0),
            "xevBatteryChargerEnergyOutput": ("chargerEnergyOutput", lambda value, units: value, 0),
            # "tripXevBatteryDistanceAccumulated": ("distanceAccumulated", lambda value, units: units.length(value, UnitOfLength.KILOMETERS), 0),
        }

        # Process all metrics in a single loop
        for metric_key, (attr_name, transform_fn, default) in metrics_mapping.items():
            if metric_key in data_metrics:
                value = data_metrics.get(metric_key, {}).get("value", default)
                attrs[attr_name] = transform_fn(value, units)

        # handle the self-calculated custom metrics stuff
        charging_kw = FordpassDataHandler._get_eleveh_charging_power_from_metrics(data_metrics, plug_must_be_connected=True)
        if charging_kw is not None:
            attrs["chargingkW"] = charging_kw

        if "xevBatteryTimeToFullCharge" in data_metrics:
            last_refresh_time = None
            if ROOT_UPDTIME in data:
                last_refresh_time = dt_util.parse_datetime(data.get(ROOT_UPDTIME, "1970-01-01T00:00:00.000Z"))

            cs_update_time = dt_util.parse_datetime(data_metrics.get("xevBatteryTimeToFullCharge", {}).get("updateTime", 0))
            cs_est_end_time = cs_update_time + timedelta(minutes=data_metrics.get("xevBatteryTimeToFullCharge", {}).get("value", 0))

            # only add `estimatedEndTime` if it's not older than 2h (= 7200 seconds) then the overall refresh date
            if last_refresh_time is None or (last_refresh_time - cs_update_time) <= timedelta(hours=2):
                attrs["estimatedEndTime"] = dt_util.as_local(cs_est_end_time)

        if "customMetrics" in data_metrics:
            for a_key, a_metric in data_metrics.get("customMetrics", {}).items():
                if isinstance(a_metric, dict):
                    if "custom:charge-power-kw" in a_key:
                        attrs["chargePowerKw"] = a_metric.get("value")

                    if "custom:global-ac-current-limit" in a_key:
                        attrs["globalAcCurrentLimit"] = a_metric.get("value")

                    if "custom:max-ac-current-display" in a_key:
                        attrs["maxAcCurrent"] = a_metric.get("value")

                    if "custom:global-ac-target-soc" in a_key:
                        attrs["globalAcTargetSoc"] = a_metric.get("value")

                    if "custom:current-charging-current-display" in a_key:
                        attrs["currentChargingCurrent"] = a_metric.get("value")

                    if "custom:global-dc-power-limit" in a_key:
                        attrs["globalDcPowerLimit"] = a_metric.get("value")

                    if "custom:max-dc-power-display" in a_key:
                        attrs["maxDcPower"] = a_metric.get("value")

                    if "custom:global-dc-target-soc" in a_key:
                        attrs["globalDcTargetSoc"] = a_metric.get("value")

                    if "custom:current-charging-power-display" in a_key:
                        attrs["currentChargingPower"] = a_metric.get("value")

                    if "custom:fast-charge-bulk" in a_key:
                        attrs["fastChargeBulk"] = a_metric.get("value")

                    if "custom:fast-charge-complete" in a_key:
                        attrs["fastChargeComplete"] = a_metric.get("value")

        return attrs

    # ELVEH_CHARGING_power state
    def get_elveh_charging_power_state(data:dict, prev_state=None):
        charging_kw = FordpassDataHandler._get_eleveh_charging_power_from_metrics(
            data_metrics = FordpassDataHandler.get_metrics(data),
            plug_must_be_connected = True)
        if charging_kw is not None:
            return charging_kw
        return None

    def get_elveh_recuperate_power_state(data:dict, prev_state=None):
        recuperate_kw = FordpassDataHandler._get_eleveh_charging_power_from_metrics(
            data_metrics = FordpassDataHandler.get_metrics(data),
            plug_must_be_connected = False)
        if recuperate_kw is not None:
            return recuperate_kw
        return None

    # ELVEH_PLUG attributes
    def get_elveh_plug_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        if "xevPlugChargerStatus" not in data_metrics:
            return None
        attrs = {}

        if "xevChargeStationCommunicationStatus" in data_metrics:
            attrs["ChargingStationStatus"] = data_metrics.get("xevChargeStationCommunicationStatus", {}).get("value", MY_UNSUPPORTED)

        if "xevChargeStationPowerType" in data_metrics:
            attrs["ChargingType"] = data_metrics.get("xevChargeStationPowerType", {}).get("value", MY_UNSUPPORTED)

        return attrs

    # EVCC_STATUS state
    def get_evcc_status_state(data:dict, prev_state=None):
        data_metrics = FordpassDataHandler.get_metrics(data)
        val = data_metrics.get("xevPlugChargerStatus", {}).get("value", MY_UNSUPPORTED)
        if val != MY_UNSUPPORTED:
            val = val.upper()
            if val == XEVPLUGCHARGER_STATE_DISCONNECTED:
                return "A"
            elif val == XEVPLUGCHARGER_STATE_CONNECTED:
                if "xevBatteryChargeDisplayStatus" in data_metrics:
                    secondary_val = str(data_metrics.get("xevBatteryChargeDisplayStatus", {}).get("value", MY_UNSUPPORTED)).upper()
                    if secondary_val == XEVBATTERYCHARGEDISPLAY_STATE_IN_PROGRESS:
                        return "C"
                return "B"
            elif val == XEVPLUGCHARGER_STATE_CHARGING or val == XEVPLUGCHARGER_STATE_CHARGINGAC:
                return "C"
            else:
                return "UNKNOWN"
        return val


    # PLUG_AND_CHARGE (Plug & Charge) state + attributes
    def get_pnc_state(data:dict, prev_state=None):
        pnc_data = data.get(ROOT_PLUG_AND_CHARGE) if isinstance(data, dict) else None
        if not isinstance(pnc_data, dict):
            return MY_UNSUPPORTED
        payloads = pnc_data.get("payloads_status")
        if not isinstance(payloads, list) or len(payloads) == 0:
            return MY_UNSUPPORTED
        active = any(
            isinstance(entry, dict) and str(entry.get("status_code", "")).upper() == "PNC_ACTIVE"
            for entry in payloads
        )
        return "active" if active else "inactive"

    def get_pnc_attrs(data:dict, units:UnitSystem):
        pnc_data = data.get(ROOT_PLUG_AND_CHARGE) if isinstance(data, dict) else None
        if not isinstance(pnc_data, dict):
            return {}
        payloads = pnc_data.get("payloads_status")
        if not isinstance(payloads, list):
            return {}
        contracts = []
        active_count = 0
        for entry in payloads:
            if not isinstance(entry, dict):
                continue
            status_code = entry.get("status_code")
            if str(status_code or "").upper() == "PNC_ACTIVE":
                active_count += 1
            contracts.append({
                "status": status_code,
                "provider": entry.get("provider_metadata"),
            })
        return {
            "activeContracts": active_count,
            "totalContracts": len(contracts),
            "contracts": contracts,
        }


    # ZONE_LIGHTING state + attributes
    def get_zone_lighting_state(data:dict, prev_state=None):
        # "pttb-power-mode-change-event": {
        #     "updateTime": "2025-06-12T21:45:25Z",
        #     "oemData": {
        #         "ftcp_version": { "stringValue": "6.0.45"},
        #         "current_power_mode": {"stringValue": "Off"},
        #         "zone_2_active_power_status": {"stringValue": "Off"},
        #         "vehicle_common_correlation_id": {},
        #         "zone_3_active_power_status": {"stringValue": "Off"}
        #     }
        # }
        # it's a bit sad, but it looks like, that only in the event section we can find the status of the zoneLight stuff
        oem_data = FordpassDataHandler.get_events(data).get("customEvents", {}).get("pttb-power-mode-change-event", {}).get("oemData", {})
        value = oem_data.get("current_power_mode", {}).get("stringValue", MY_UNSUPPORTED)
        if value != MY_UNSUPPORTED:
            if value.upper() == "ON":
                zone1 = oem_data.get("zone_1_active_power_status", {}).get("stringValue", "OFF").upper() == "ON"
                zone2 = oem_data.get("zone_2_active_power_status", {}).get("stringValue", "OFF").upper() == "ON"
                zone3 = oem_data.get("zone_3_active_power_status", {}).get("stringValue", "OFF").upper() == "ON"
                zone4 = oem_data.get("zone_4_active_power_status", {}).get("stringValue", "OFF").upper() == "ON"
                if (zone1 or zone2) and (zone3 or zone4):
                    return ZONE_LIGHTS_VALUE_ALL_ON
                elif zone1:
                    return ZONE_LIGHTS_VALUE_FRONT
                elif zone2:
                    return ZONE_LIGHTS_VALUE_REAR
                elif zone3:
                    return ZONE_LIGHTS_VALUE_DRIVER
                elif zone4:
                    return ZONE_LIGHTS_VALUE_PASSENGER
            else:
                return ZONE_LIGHTS_VALUE_OFF
        return None

    def get_zone_lighting_attrs(data:dict, units:UnitSystem):
        oem_data = FordpassDataHandler.get_events(data).get("customEvents", {}).get("pttb-power-mode-change-event", {}).get("oemData", {})
        if len(oem_data) == 0:
            return None
        else:
            attrs = {}
            list = ["current_power_mode", "zone_1_active_power_status", "zone_2_active_power_status", "zone_3_active_power_status", "zone_4_active_power_status"]
            for key in list:
                if key in oem_data:
                    value = oem_data[key].get("stringValue", MY_UNSUPPORTED)
                    if value != MY_UNSUPPORTED:
                        attrs[FordpassDataHandler.to_camel(key)] = value
            return attrs

    async def set_zone_lighting(data:dict, vehicle, target_value: str, current_value:str) -> bool:
        return await vehicle.set_zone_lighting(target_value, current_value)

    # PTTP helpers...
    def get_pttb_state(data:dict, pttp_key:str, pttb_oem_data=None, default=None):
        if pttb_oem_data is None:
            pttb_oem_data = FordpassDataHandler.get_events(data).get("customEvents", {}).get("pttb-update-status-event", {}).get("oemData", {})

        if pttp_key not in pttb_oem_data:
            return default

        value_entry = pttb_oem_data.get(pttp_key, {})
        if len(value_entry) == 0:
            return default

        for kind in ("stringValue", "longValue"):
            if kind in value_entry:
                return value_entry[kind]

        return default

    # PRO_POWER (fault_status) attributes
    def get_pttb_fault_status_attrs(data:dict, units:UnitSystem):
        pttb_event = FordpassDataHandler.get_events(data).get("customEvents", {}).get("pttb-update-status-event", {})
        pttb_oem_data = pttb_event.get("oemData", {})
        if len(pttb_oem_data) == 0:
            return None

        attrs = {}
        list = ["current_power_mode", "bed_power_status", "frunk_power_status", "ab_combined_max_usage",
                "frunk_cabin_max_usage", "hardware_config", "preserved_range_setting"]
        for a_key in list:
            value = FordpassDataHandler.get_pttb_state(data, a_key, pttb_oem_data=pttb_oem_data)
            if value is not None:
                attrs[FordpassDataHandler.to_camel(a_key)] = value
        if "updateTime" in pttb_event:
            attrs["updateTime"] = pttb_event["updateTime"]
        return attrs


    # internal helper, which checks additional for the expireDate of the remoteStartCountdownTimer metric
    # that the code set internally when processing websocket messages...
    def _get_remote_start_countdown_with_expire_date_check(data) -> int:
        remote_start_countdown_obj = FordpassDataHandler.get_metrics(data).get("remoteStartCountdownTimer", {})
        val = remote_start_countdown_obj.get("value", -1)
        if val > 0:
            if REMOTE_START_EXPIREDATE in remote_start_countdown_obj and remote_start_countdown_obj[REMOTE_START_EXPIREDATE] is not None:
                #_LOGGER.debug(f"RemoteStartCountdownTimer value check: {val} -> expireDate: {datetime.fromtimestamp(remote_start_countdown_obj[REMOTE_START_EXPIREDATE]).strftime("%H:%M:%S")}")
                expire_date = float(remote_start_countdown_obj[REMOTE_START_EXPIREDATE])
                if time.time() >= expire_date:
                    val = 0
        return val

    # REMOTE_START state + on_off
    def get_remote_start_state(data:dict, prev_state=None):
        val = FordpassDataHandler._get_remote_start_countdown_with_expire_date_check(data) > 0
        return "ON" if val else "OFF"

    # this was 'IGNITION' switch - we keep the key name for compatibility...
    async def on_off_remote_start(data:dict, vehicle, turn_on:bool) -> bool:
        if turn_on:
            return await vehicle.remote_start()
        else:
            return await vehicle.cancel_remote_start()


    # REMOTE_START_STATUS state + attributes
    def get_remote_start_status_state(data:dict, prev_state=None):
        val = FordpassDataHandler._get_remote_start_countdown_with_expire_date_check(data) > 0
        return REMOTE_START_STATE_ACTIVE if val else REMOTE_START_STATE_INACTIVE

    def get_remote_start_status_attrs(data:dict, units:UnitSystem):
        return {"countdown": FordpassDataHandler.get_value_for_metrics_key(data, "remoteStartCountdownTimer", 0)}


    # REMOTE_START_COUNTDOWN state
    def get_remote_start_countdown_state(data:dict, prev_state=None):
        return FordpassDataHandler.get_value_for_metrics_key(data, "remoteStartCountdownTimer", 0)


    # MESSAGES state + attributes
    def get_messages_state(data:dict, prev_state=None):
        messages = data.get(ROOT_MESSAGES)
        return len(messages) if messages is not None else None

    def get_messages_attrs(data:dict, units:UnitSystem):
        attrs = {}
        msg_data = data.get(ROOT_MESSAGES, [])
        if len(msg_data) > 0:
            attrs["json_src"] = msg_data.copy()
            count = 1
            for a_msg in msg_data:
                attrs[f"msg{count:03}_Date"] = f"{a_msg['createdDate']}"
                attrs[f"msg{count:03}_Type"] = f"{a_msg['messageType']}"
                attrs[f"msg{count:03}_Subject"] = f"{a_msg['messageSubject']}"
                attrs[f"msg{count:03}_Content"] = f"{a_msg['messageBody']}"
                count = count + 1
        return attrs


    # DIESEL_SYSTEM_STATUS attributes
    def get_diesel_system_status_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        attrs = {}
        if data_metrics.get("indicators", {}).get("dieselExhaustOverTemp", {}).get("value") is not None:
            attrs["dieselExhaustOverTemp"] = data_metrics["indicators"]["dieselExhaustOverTemp"]["value"]

        if data_metrics.get("dieselParticulateFilterSootLevel", {}).get("value") is not None:
            # Percentage (0% to 150%+)
            # | Level Range | Status | What It Means | Action Required |
            # | :--- | :--- | :--- | :--- |
            # | **0% – 70%** | **Normal** | Filter is light to moderately loaded. | Passive regeneration occurs naturally during highway driving. |
            # | **80% – 100%** | **Regen Threshold** | The ECU prepares to trigger an **Active Regeneration**. | Engine injects extra fuel to raise exhaust heat and burn off soot. |
            # | **100% – 115%** | **Warning / Pending** | Active regen was attempted but interrupted (e.g., short trips). | Dashboard light/prompt appears ("Continue Driving"). |
            # | **> 120% – 140%+** | **Critical / Fault** | Soot load is too high to safely perform automatic active regen. | Fault code **P2463** sets; limp mode activates; requires a shop **forced/service regen** or manual cleaning. |
            attrs["dieselParticulateFilterSootLevel"] = data_metrics["dieselParticulateFilterSootLevel"]["value"]

        if len(attrs) > 0:
            return attrs
        return None


    # EXHAUST_FLUID_LEVEL attributes
    def get_exhaust_fluid_level_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        attrs = {}

        if data_metrics.get("dieselExhaustFluidLevelRangeRemaining", {}).get("value") is not None:
            attrs["dieselExhaustFluidRange"] = data_metrics["dieselExhaustFluidLevelRangeRemaining"]["value"]

        indicators = data_metrics.get("indicators", {})
        indicator_fields = ["dieselExhaustFluidLow", "dieselExhaustFluidSystemFault"]

        for field in indicator_fields:
            if indicators.get(field, {}).get("value") is not None:
                attrs[field] = indicators[field]["value"]

        return attrs or None


    # SPEED attributes
    def get_speed_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        attrs = {}

        metric_fields = [
            "acceleration",
            "acceleratorPedalPosition",
            "brakePedalStatus",
            "brakeTorque",
            "gearLeverPosition",
            "parkingBrakeStatus",
            "torqueAtTransmission",
            "wheelTorqueStatus",
            "yawRate"
        ]
        # Fields that are only relevant for non-electric vehicles
        if "xevBatteryVoltage" not in data_metrics:
            metric_fields.append("engineSpeed")
            metric_fields.append("tripFuelEconomy")

        for field in metric_fields:
            if field in data_metrics and "value" in data_metrics[field]:
                attrs[field] = data_metrics[field]["value"]

        return attrs or None


    # INDICATORS state + attributes
    def get_indicators_state(data:dict, prev_state=None):
        return sum(1 for indicator in FordpassDataHandler.get_metrics(data).get("indicators", {}).values() if indicator.get("value"))

    def get_indicators_attrs(data:dict, units:UnitSystem):
        data_metrics = FordpassDataHandler.get_metrics(data)
        attrs = {}

        for key, value in data_metrics.get("indicators", {}).items():
            if value.get("value") is not None:
                if value.get("additionalInfo") is not None:
                    attrs[f"{FordpassDataHandler.to_camel(key)}_{FordpassDataHandler.to_camel(value.get('additionalInfo'))}"] = value["value"]
                else:
                    attrs[FordpassDataHandler.to_camel(key)] = value["value"]

        return attrs or None

    # @staticmethod
    # def get_indicator_state(data, indicator_key: str, prev_state=None):
    #     """Get state of a specific indicator warning flag."""
    #     data_metrics = FordpassDataHandler.get_metrics(data)
    #     return data_metrics.get("indicators", {}).get(indicator_key, {}).get("value")
    #
    # # Individual indicator warning sensors
    # def get_check_engine_light_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_indicator_state(data, "checkEngineLight")
    #
    # def get_brake_system_warning_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_indicator_state(data, "brakeSystemWarning")
    #
    # def get_abs_warning_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_indicator_state(data, "absWarning")
    #
    # def get_airbag_warning_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_indicator_state(data, "airbagWarning")
    #
    # def get_low_fuel_warning_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_indicator_state(data, "lowFuelWarning")
    #
    # def get_low_battery_warning_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_indicator_state(data, "lowBatteryWarning")
    #
    # def get_traction_control_warning_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_indicator_state(data, "tractionControlWarning")
    #
    # def get_engine_fault_warning_state(data:dict, prev_state=None):
    #     return FordpassDataHandler.get_indicator_state(data, "engineFaultIndicator")

    # OUTSIDE_TEMP attributes
    def get_outside_temp_attrs(data:dict, units:UnitSystem):
        ambient_temp = FordpassDataHandler.get_value_for_metrics_key(data, "ambientTemp")
        if isinstance(ambient_temp, Number):
            return {"ambientTemp": FordpassDataHandler.localize_temperature(ambient_temp, units)}
        return None

    # PARKING_BRAKE attribute
    def get_parking_brake_attrs(data:dict, units:UnitSystem):
        parking_brake_data = FordpassDataHandler.get_metrics_dict(data, "parkingBrakeStatus")
        if parking_brake_data is None or not isinstance(parking_brake_data, dict):
            return None
        attrs = {}
        if "parkingBrakeType" in parking_brake_data:
            attrs["type"] = parking_brake_data.get("parkingBrakeType", MY_UNSUPPORTED)
        return attrs or None

    # CABIN_TEMP state + attributes (from trip data)
    def get_cabin_temperature_state(data:dict, prev_state=None):
        data_events = FordpassDataHandler.get_events(data)
        if "customEvents" in data_events:
            trip_data_str = data_events.get("customEvents", {}).get("xev-key-off-trip-segment-data", {}).get("oemData", {}).get("trip_data", {}).get("stringArrayValue", [])
            for dataStr in trip_data_str:
                tripData = json.loads(dataStr)
                if "cabin_temperature" in tripData and isinstance(tripData["cabin_temperature"], Number):
                    return tripData["cabin_temperature"]
        return None

    def get_cabin_temperature_attrs(data:dict, units:UnitSystem):
        data_events = FordpassDataHandler.get_events(data)
        attrs = {}
        if "customEvents" in data_events:
            trip_data_str = data_events.get("customEvents", {}).get("xev-key-off-trip-segment-data", {}).get("oemData", {}).get("trip_data", {}).get("stringArrayValue", [])
            for dataStr in trip_data_str:
                tripData = json.loads(dataStr)
                if "ambient_temperature" in tripData and isinstance(tripData["ambient_temperature"], Number):
                    attrs["tripAmbientTemp"] = FordpassDataHandler.localize_temperature(tripData["ambient_temperature"], units)
                if "outside_air_ambient_temperature" in tripData and isinstance(tripData["outside_air_ambient_temperature"], Number):
                    attrs["tripOutsideAirAmbientTemp"] = FordpassDataHandler.localize_temperature(tripData["outside_air_ambient_temperature"], units)
        return attrs or None


    # LAST_ENERGY_CONSUMED state + attributes (from trip data)
    def get_last_energy_consumed_state(data:dict, prev_state=None):
        data_events = FordpassDataHandler.get_events(data)
        if "customEvents" in data_events:
            trip_data_str = data_events.get("customEvents", {}).get("xev-key-off-trip-segment-data", {}).get("oemData", {}).get("trip_data", {}).get("stringArrayValue", [])
            for dataStr in trip_data_str:
                tripData = json.loads(dataStr)
                if "energy_consumed" in tripData and isinstance(tripData["energy_consumed"], Number):
                    return round(float(tripData["energy_consumed"]), 3)
        return None

    def get_last_energy_consumed_attrs(data:dict, units:UnitSystem):
        data_events = FordpassDataHandler.get_events(data)
        attrs = {}
        if "customEvents" in data_events:
            root = data_events.get("customEvents", {}).get("xev-key-off-trip-segment-data", {})
            attrs["tripUpdateTime"] = root.get("updateTime", None)
            trip_data_str = root.get("oemData", {}).get("trip_data", {}).get("stringArrayValue", [])
            for dataStr in trip_data_str:
                tripData = json.loads(dataStr)
                if "trip_duration" in tripData and isinstance(tripData["trip_duration"], Number):
                    attrs["tripDuration"] = str(dt_util.parse_duration(str(tripData["trip_duration"])))
                if "distance_traveled" in tripData and isinstance(tripData["distance_traveled"], Number):
                    attrs["tripDistanceTraveled"] = FordpassDataHandler.localize_distance(tripData["distance_traveled"], units)
                if "cabin_temperature" in tripData and isinstance(tripData["cabin_temperature"], Number):
                    attrs["tripCabinTemperature"] = FordpassDataHandler.localize_temperature(tripData["cabin_temperature"], units)
                if "ambient_temperature" in tripData and isinstance(tripData["ambient_temperature"], Number):
                    attrs["tripAmbientTemperature"] = FordpassDataHandler.localize_temperature(tripData["ambient_temperature"], units)
                if "outside_air_ambient_temperature" in tripData and isinstance(tripData["outside_air_ambient_temperature"], Number):
                    attrs["tripOutsideAirAmbientTemperature"] = FordpassDataHandler.localize_temperature(tripData["outside_air_ambient_temperature"], units)

        return attrs or None


    # # BATTERY_VOLTAGE state (12V primary battery)
    # def get_battery_voltage_state(data:dict, prev_state=None):
    #     data_metrics = FordpassDataHandler.get_metrics(data)
    #     if "batteryVoltage" in data_metrics:
    #         if data_metrics["batteryVoltage"].get("vehicleBattery", MY_UNDEFINED).lower() == "primary_battery":
    #             return FordpassDataHandler.get_value_for_metrics_key(data, "batteryVoltage")
    #     return None
    #
    # # BATTERY_LOAD_STATUS state (12V primary battery)
    # def get_battery_load_status_state(data:dict, prev_state=None):
    #     data_metrics = FordpassDataHandler.get_metrics(data)
    #     if "batteryLoadStatus" in data_metrics:
    #         if data_metrics["batteryLoadStatus"].get("vehicleBattery", MY_UNDEFINED).lower() == "primary_battery":
    #             return FordpassDataHandler.get_value_for_metrics_key(data, "batteryLoadStatus")
    #     return None

    # LAST_ENERGY_TRANSFER_LOG_ENTRY state + attributes (from energy_transfer_logs)
    def get_energy_transfer_log_state(data:dict, prev_state=None):
        # {
        #     "id": "a_entry_id_here",
        #     "deviceId": "VIN-HERE",
        #     "eventType": "ChargeData",
        #     "chargerType": "AC_BASIC",
        #     "energyConsumed": 60.19749,
        #     "timeStamp": "2025-11-28T07:58:23Z",
        #     "preferredChargeAmount": 0,
        #     "targetSoc": 100,
        #     "plugDetails": {
        #         "plugInTime": "2025-11-27T16:03:54Z",
        #         "plugOutTime": "2025-11-28T07:57:20Z",
        #         "totalPluggedInTime": 57206,
        #         "plugInDte": 100.0,
        #         "totalDistanceAdded": 367.5
        #     },
        #     "power": {
        #         "min": 601.2,
        #         "max": 10405.2,
        #         "median": 0.0,
        #         "average": 5261.678141145299,
        #         "weightedAverage": 6781.453876504839
        #     },
        #     "stateOfCharge": {
        #         "firstSOC": 28,
        #         "lastSOC": 100,
        #         "socDifference": 72
        #     },
        #     "energyTransferDuration": {
        #         "begin": "2025-11-27T16:05:09Z",
        #         "end": "2025-11-28T04:33:05Z",
        #         "totalTime": 21138
        #     },
        #     "location": {
        #         "id": 1,
        #         "type": "SAVED",
        #         "name": "HH7",
        #         "address": {
        #             "address1": "[STREET]",
        #             "address2": None,
        #             "city": "[CITY]",
        #             "state": "North-Rhine-Westphalia",
        #             "country": "DEU",
        #             "postalCode": "[POSTAL-CODE]"
        #         },
        #         "geoHash": "anyHashHere",
        #         "tags": None,
        #         "latitude": 22.123456,
        #         "longitude": 4.12345,
        #         "timeZoneOffset": "UTC+01:00",
        #         "network": "UNKNOWN"
        #     }
        # }
        log_list = FordpassDataHandler.get_energy_transfer_logs_list(data)
        if not isinstance(log_list, list) or not log_list:
            return None

        if len(log_list) > 0:
            entry = log_list[0]
            if entry is not None and "energyConsumed" in entry and isinstance(entry["energyConsumed"], Number):
                return round(float(entry["energyConsumed"]), 3)
        return None

    def get_energy_transfer_log_attrs(data:dict, units:UnitSystem):
        log_list = FordpassDataHandler.get_energy_transfer_logs_list(data)
        if not isinstance(log_list, list) or not log_list:
            return None

        attrs = {}
        if len(log_list) > 0:
            energy_transfer_log_list_entry = log_list[0]
            if not isinstance(energy_transfer_log_list_entry, dict):
                return None

            attrs = energy_transfer_log_list_entry.copy()
            attrs.pop("id")
            attrs.pop("deviceId")

            # we need to convert the 'totalDistanceAdded' to possible miles
            if "plugDetails" in attrs and "totalDistanceAdded" in attrs["plugDetails"]:
                org_val_in_km = attrs["plugDetails"]["totalDistanceAdded"]
                attrs["plugDetails"]["totalDistanceAdded"] = FordpassDataHandler.localize_distance(org_val_in_km, units)

        return attrs or None


    # GLOBAL_AC_CURRENT_LIMIT state + set_value
    def get_global_ac_current_limit_state(data:dict, prev_state=None):
        cm_data = FordpassDataHandler.get_metrics_dict(data, "customMetrics")
        if cm_data is not None:
            for a_key in cm_data:
                if "custom:global-ac-current-limit" in a_key:
                    return cm_data.get(a_key, {}).get("value")
        return None

    async def set_global_ac_current_limit(data:dict, vehicle, target_value: str, current_value:str):
        # we don't need the data here - since we do not fetch additional info from it
        # - instead we try to set the value directly...
        return await vehicle.set_charge_settings("globalCurrentLimit", target_value)


    # GLOBAL_DC_POWER_LIMIT state + set_value
    def get_global_dc_power_limit_state(data:dict, prev_state=None):
        cm_data = FordpassDataHandler.get_metrics_dict(data, "customMetrics")
        if cm_data is not None:
            for a_key in cm_data:
                if "custom:global-dc-power-limit" in a_key:
                    return cm_data.get(a_key, {}).get("value")
        return None

    async def set_global_dc_power_limit(data:dict, vehicle, target_value: str, current_value:str):
        # we don't need the data here - since we do not fetch additional info from it
        # - instead, we try to set the value directly...
        return await vehicle.set_charge_settings("globalDCPowerLimit", target_value)


    # GLOBAL_TARGET_SOC state + set_value
    def get_global_target_soc_state(data:dict, prev_state=None):
        cm_data = FordpassDataHandler.get_metrics_dict(data, "customMetrics")
        if cm_data is not None:
            for a_key in cm_data:
                # ONLY if 'custom:global-ac-target-soc' or 'custom:global-dc-target-soc' is in the customMetrics,
                # then the vehicle supports setting the global target SOC!
                if "custom:global-ac-target-soc" in a_key or "custom:global-dc-target-soc" in a_key:
                    ce_data = FordpassDataHandler.get_events(data).get("customEvents", {}).get("xev-hv-battery-monitoring", {}).get("oemData", {})
                    if ce_data is not None and "target_soc" in ce_data:
                        return ce_data.get("target_soc", {}).get("longValue", None)
        return None

    async def set_global_target_soc(data:dict, vehicle, target_value: str, current_value:str):
        # we don't need the data here - since we do not fetch additional info from it
        # - instead we try to set the value directly...
        return await vehicle.set_charge_settings("globalTargetSoc", target_value)


    # ELVEH_TARGET_CHARGE name + state + set_value
    def get_elev_target_charge_name(data:dict, index:int = 0):
        all_pct_data = FordpassDataHandler.get_preferred_charge_times(data)
        if len(all_pct_data) > index:
            ets_data_at_idx = list(all_pct_data.values())[index]
            return ets_data_at_idx.get("location", {}).get("name", MY_UNSUPPORTED)
        else:
            return MY_UNSUPPORTED

    def is_elev_target_charge_supported(data:dict, index:int = 0):
        all_pct_data = FordpassDataHandler.get_preferred_charge_times(data)
        if len(all_pct_data) > index:
            ets_data_at_idx = list(all_pct_data.values())[index]
            if "chargeProfile" in ets_data_at_idx and "location" in ets_data_at_idx:
                if all(key in ets_data_at_idx["chargeProfile"] for key in ["chargeMode", "schedules"]):
                    if all(key in ets_data_at_idx["location"] for key in ["address", "id", "latitude", "longitude", "name", "type"]):
                        return True
        return False

    def get_elev_target_charge_state(data:dict, index:int = 0):
        all_pct_data = FordpassDataHandler.get_preferred_charge_times(data)
        if len(all_pct_data) > index:
            pct_data_at_idx = list(all_pct_data.values())[index]
            return pct_data_at_idx.get("chargeProfile", {}).get("targetSoc", MY_UNSUPPORTED)
        else:
            #_LOGGER.debug(f"get_elev_target_charge_state(): No 'preferred_charge_times' data found for index: {index} in: {len(all_pct_data)}")
            return MY_UNSUPPORTED

    async def set_elev_target_charge(data:dict, vehicle, target_value, current_value:str):
        all_pct_data = FordpassDataHandler.get_preferred_charge_times(data)
        if len(all_pct_data) > 0:
            pct_data_at_idx_0 = next(iter(all_pct_data.values()))
            return await FordpassDataHandler.set_elev_target_charge_int(vehicle, target_value, pct_data_at_idx_0)
        else:
            return False

    async def set_elev_target_charge_alt1(data:dict, vehicle, target_value, current_value:str):
        all_pct_data = FordpassDataHandler.get_preferred_charge_times(data)
        if len(all_pct_data) > 1:
            pct_data_at_idx = list(all_pct_data.values())[1]
            return await FordpassDataHandler.set_elev_target_charge_int(vehicle, target_value, pct_data_at_idx)
        else:
            return False

    async def set_elev_target_charge_alt2(data:dict, vehicle, target_value, current_value:str):
        all_pct_data = FordpassDataHandler.get_preferred_charge_times(data)
        if len(all_pct_data) > 2:
            pct_data_at_idx = list(all_pct_data.values())[2]
            return await FordpassDataHandler.set_elev_target_charge_int(vehicle, target_value, pct_data_at_idx)
        else:
            return False

    async def set_elev_target_charge_int(vehicle, target_value, pct_data) -> bool:
        if pct_data is not None and len(pct_data) > 0:
            if "chargeProfile" in pct_data and "location" in pct_data:
                if not all(key in pct_data["chargeProfile"] for key in ["chargeMode", "schedules"]):
                    _LOGGER.info(f"set_elev_target_charge(): {pct_data} does not contain all required chargeProfile data")
                    return False
                if not all(key in pct_data["location"] for key in ["address", "id", "latitude", "longitude", "name", "type"]):
                    _LOGGER.info(f"set_elev_target_charge(): {pct_data} does not contain required location data")
                    return False

            target_value = int(float(target_value))
            if 50 <= target_value <= 100:
                if target_value < 80:
                    # for values below 80 percent, ford only accepts 50,60 or 70 percent
                    # round down to the nearest 10 percent
                    target_value = int(float(target_value)/10) * 10

                # the value we want to set from is the 'targetSoc'
                # and it can go from 20 to 100 percent... lower makes
                # little sense...
                post_data = {
                    "chargeProfile": {
                        "chargeMode":pct_data["chargeProfile"]["chargeMode"],
                        "schedules": pct_data["chargeProfile"]["schedules"],
                        "targetSoc": target_value
                    },
                    "location": {
                        "address":  pct_data["location"]["address"],
                        "id":       pct_data["location"]["id"],
                        "latitude": pct_data["location"]["latitude"],
                        "longitude":pct_data["location"]["longitude"],
                        "name":     pct_data["location"]["name"],
                        "type":     pct_data["location"]["type"],
                    },
                    "vin": vehicle.vin
                }
                return await vehicle.set_charge_target(post_data)

        _LOGGER.info(f"set_elev_target_charge(): target_value {target_value} is not in the valid range (50-100)")
        return False


    # RCC (remote climate control) state
    def get_rcc_state(data:dict, rcc_key):
        value_list = data.get(ROOT_REMOTE_CLIMATE_CONTROL, {}).get("rccUserProfiles", [])
        if value_list is None or isinstance(value_list, (str, bytes)) or not isinstance(value_list, Iterable):
            return MY_UNSUPPORTED

        for a_list_entry in value_list:
            if a_list_entry.get("preferenceType", "") == rcc_key:
                value = a_list_entry.get("preferenceValue", MY_UNSUPPORTED)
                if value != MY_UNSUPPORTED:
                    if rcc_key == "SetPointTemp_Rq":
                        if value.lower() != "hi" and value.lower() != "lo":
                            value = float(value.replace("_", "."))
                    elif rcc_key in ["RccLeftRearClimateSeat_Rq", "RccLeftFrontClimateSeat_Rq", "RccRightRearClimateSeat_Rq", "RccRightFrontClimateSeat_Rq"]:
                        value = value.lower()
                return value
        return MY_UNSUPPORTED

    # number(s) for the RCC
    async def set_rcc_SetPointTemp_Rq(data:dict, vehicle, target_value: str, current_value:str):
        if target_value.lower() != "hi" and target_value.lower() != "lo":
            if not (target_value.endswith("0") or target_value.endswith("5")):
                _LOGGER.info(f"RCC SetPointTemp_Rq: target_value {target_value} is not a valid value, must end with 0 or 5")
                return False
        return await FordpassDataHandler.set_rcc_int("SetPointTemp_Rq", data, vehicle, target_value.replace('.', '_'))

    # switches for the RCC
    async def on_off_rcc_RccRearDefrost_Rq(data:dict, vehicle, turn_on:bool):
        return await FordpassDataHandler.set_rcc_int("RccRearDefrost_Rq", data, vehicle, "On" if turn_on else "Off")
    async def on_off_rcc_RccHeatedWindshield_Rq(data:dict, vehicle, turn_on:bool):
        return await FordpassDataHandler.set_rcc_int("RccHeatedWindshield_Rq", data, vehicle, "On" if turn_on else "Off")
    async def on_off_rcc_RccHeatedSteeringWheel_Rq(data:dict, vehicle, turn_on:bool):
        return await FordpassDataHandler.set_rcc_int("RccHeatedSteeringWheel_Rq", data, vehicle, "On" if turn_on else "Off")

    # selects for the RCC
    # to support HA translations for select-entities, all options must be lowercase!
    # but the Ford API using strings like 'Heated2' or 'Cooled2' - so we need to convert the
    # first letter of the 'target_value' (a select entity option) to uppercase.
    async def set_rcc_RccLeftRearClimateSeat_Rq(data:dict, vehicle, target_value: str, current_value:str):
        return await FordpassDataHandler.set_rcc_int("RccLeftRearClimateSeat_Rq", data, vehicle, target_value[0].upper() + target_value[1:])
    async def set_rcc_RccLeftFrontClimateSeat_Rq(data:dict, vehicle, target_value: str, current_value:str):
        return await FordpassDataHandler.set_rcc_int("RccLeftFrontClimateSeat_Rq", data, vehicle, target_value[0].upper() + target_value[1:])
    async def set_rcc_RccRightRearClimateSeat_Rq(data:dict, vehicle, target_value: str, current_value:str):
        return await FordpassDataHandler.set_rcc_int("RccRightRearClimateSeat_Rq", data, vehicle, target_value[0].upper() + target_value[1:])
    async def set_rcc_RccRightFrontClimateSeat_Rq(data:dict, vehicle, target_value: str, current_value:str):
        return await FordpassDataHandler.set_rcc_int("RccRightFrontClimateSeat_Rq", data, vehicle, target_value[0].upper() + target_value[1:])

    async def set_rcc_int(rcc_key:str, data:dict, vehicle, new_value: str) -> bool:
        list_data = data.get(ROOT_REMOTE_CLIMATE_CONTROL, {}).get("rccUserProfiles", [])
        if list_data is None or not isinstance(list_data, Iterable) or len(list_data) == 0:
            return False

        # Find and update the preference
        preference_found = False
        for a_list_entry in list_data:
            if a_list_entry.get("preferenceType", "") == rcc_key:
                old_value = a_list_entry.get("preferenceValue")
                a_list_entry["preferenceValue"] = new_value
                preference_found = True
                _LOGGER.debug(f"RCC: Updating {rcc_key} from '{old_value}' to '{new_value}'")
                break

        if not preference_found:
            _LOGGER.info(f"RCC: preferenceType '{rcc_key}' not found in rccUserProfiles. Available types: {[p.get('preferenceType') for p in list_data]}")

        rcc_dict = {
            "crccStateFlag": "On",
            "userPreferences": list_data,
            "vin": vehicle.vin
        }

        # ok we hardcode the new set values in our data object of our bridge...
        # grrr this does not work - we don't have access to the data conatiner object...
        #data[ROOT_REMOTE_CLIMATE_CONTROL]["rccUserProfiles"] = list_data

        return await vehicle.set_rcc(rcc_dict, list_data)

    # DEVICE_CONNECTIVITY state
    def get_device_connectivity_state(data:dict, prev_state=None):
        state = FordpassDataHandler.get_states(data).get("deviceConnectivity", {}).get("value", {}).get("toState", MY_UNSUPPORTED)
        if state.upper() == "CONNECTED":
            return "CONNECTED"
        elif state.upper() == "DISCONNECTED":
            return "DISCONNECTED"
        else:
            return state

    # DEPARTURE_SCHEDULE ON/OFF SWITCH
    def get_departure_times_state(data:dict, prev_state=None):
        departure_schedules_setting_obj = FordpassDataHandler.get_metrics_dict(data, "configurations").get("xevDepartureSchedulesSetting", {}).get("value", {})
        if departure_schedules_setting_obj.get("departureScheduleFeatureStatus", "ON").upper() == "OFF":
            return False
        else:
            # the 'departureScheduleFeatureStatus' is ON - but we must check at least one of the entries
            # of the `departureLocations:departureSchedules` is 'ON' - if all entries are 'OFF', then
            # the state should be off
            for a_departure_location in departure_schedules_setting_obj.get("departureLocations", []):
                for a_departure_schedule_obj in a_departure_location.get("departureSchedules", []):
                    if a_departure_schedule_obj.get("scheduleStatus", "OFF").upper() == "ON":
                        return True

            return False

    async def on_off_departure_times(data:dict, vehicle, turn_on:bool) -> bool:
        if turn_on:
            return await vehicle.departure_times_enable()
        else:
            return await vehicle.departure_times_disable()

    # FIRMWARE / OTA UPDATE SENSORS
    # the actual IVSU installation progress lives under states.deployment - it walks through
    # artifact_retrieval_in_progress -> installation_queued -> deploying -> success (or failure), and
    # while "deploying" the message payload carries an ETA + battery telemetry (Ford aborts the
    # install if the 12V battery is too weak). states.configurationUpdate is a separate, much less
    # frequent config-sync record that we fall back to if no deployment has been seen yet.
    # the raw toState is mapped to a small, stable enum (see OTA_DEPLOYMENT_STATE_MAP) so the visible
    # sensor state doesn't break if Ford adds a new intermediate state - the raw value is still kept
    # in the "rawState" attribute for debugging
    def _get_ota_deployment_telemetry(data):
        deployment = FordpassDataHandler.get_states(data).get("deployment", {})
        try:
            telemetry = json.loads(deployment.get("message", ""))
        except (ValueError, TypeError):
            return None
        return telemetry if isinstance(telemetry, dict) else None

    def get_firmware_update_status_state(data:dict, prev_state=None):
        states = FordpassDataHandler.get_states(data)
        to_state = states.get("deployment", {}).get("value", {}).get("toState")
        if to_state is None:
            to_state = states.get("configurationUpdate", {}).get("value", {}).get("toState")
        if to_state is None:
            return MY_UNSUPPORTED
        return OTA_DEPLOYMENT_STATE_MAP.get(to_state, "unknown")

    def get_firmware_update_status_attrs(data:dict, units:UnitSystem):
        states = FordpassDataHandler.get_states(data)
        deployment = states.get("deployment", {})
        attrs = {}

        if deployment:
            value = deployment.get("value", {})
            attrs["rawState"] = value.get("toState")
            attrs["fromState"] = value.get("fromState")
            attrs["timestamp"] = deployment.get("timestamp")
            attrs["commandId"] = deployment.get("commandId")

            telemetry = FordpassDataHandler._get_ota_deployment_telemetry(data)
            if telemetry is not None:
                if "estimatedTimeToActivate" in telemetry:
                    attrs["estimatedSecondsToActivate"] = telemetry["estimatedTimeToActivate"]
                if "currentLvBatterySoc" in telemetry:
                    attrs["lvBatterySocDuringUpdate"] = telemetry["currentLvBatterySoc"]
                if "fpn" in telemetry:
                    attrs["fordPartNumber"] = telemetry["fpn"]

        # executePendingUpdates only confirms the vehicle received the "install now" instruction
        # (completes in seconds) - it's a separate, faster lifecycle than the deployment itself
        trigger_to_state = states.get("executePendingUpdates", {}).get("value", {}).get("toState")
        if trigger_to_state is not None:
            attrs["triggerState"] = OTA_TRIGGER_STATE_MAP.get(trigger_to_state, "unknown")

        config_update = states.get("configurationUpdate", {})
        if config_update:
            attrs["lastConfigurationUpdateTimestamp"] = config_update.get("timestamp")

        return attrs

    # rough heuristic: is the vehicle currently in good enough shape (12V battery, time window) to
    # survive an OTA flash without it being aborted mid-install? thresholds are a first guess based on
    # real observed sessions (12V SoC ~44-67%, safeUpdateTime ~420-492s) - revisit if more data surfaces
    def get_ota_readiness_state(data:dict, prev_state=None):
        telemetry = FordpassDataHandler._get_ota_deployment_telemetry(data)
        if telemetry is None:
            return MY_UNSUPPORTED

        lv_soc = telemetry.get("currentLvBatterySoc")
        if lv_soc is None:
            return "unknown"
        if lv_soc < 50:
            return "low_lv_battery"

        safe_update_time = telemetry.get("safeUpdateTime")
        if safe_update_time is not None and safe_update_time < 120:
            return "short_safe_window"

        return "ready"

    def get_ota_readiness_attrs(data:dict, units:UnitSystem):
        telemetry = FordpassDataHandler._get_ota_deployment_telemetry(data)
        if telemetry is None:
            return {}
        deployment = FordpassDataHandler.get_states(data).get("deployment", {})
        return {
            "lvBatterySoc": telemetry.get("currentLvBatterySoc"),
            "safeUpdateTimeSeconds": telemetry.get("safeUpdateTime"),
            "measuredAt": deployment.get("timestamp"),
        }

    # the weekly OTA activation window is only available via states.commands.getASUSettingsCommand -
    # this gets populated whenever ANY client (FordPass app or us) asked Ford for it, we don't have to
    # request it ourselves
    def get_ota_schedule_state(data:dict, prev_state=None):
        oem_data = (FordpassDataHandler.get_states(data)
                    .get("commands", {})
                    .get("getASUSettingsCommand", {})
                    .get("value", {})
                    .get("oemData", {}))
        day_schedule_strs = oem_data.get("OTAActivationDaySchedule", {}).get("stringArrayValue", [])
        if not day_schedule_strs:
            return None

        now = datetime.now()
        next_activation = None
        for entry_str in day_schedule_strs:
            try:
                entry = json.loads(entry_str)
            except (ValueError, TypeError):
                continue

            day_of_week = entry.get("activationDayOfWeek", "").upper()
            if day_of_week not in DAYS_MAP:
                continue

            for a_time in entry.get("activationScheduleTime", []):
                target_weekday = DAYS_MAP[day_of_week]
                days_until = (target_weekday - now.weekday() + 7) % 7
                candidate = (now + timedelta(days=days_until)).replace(
                    hour=a_time.get("hour", 0),
                    minute=a_time.get("minute", 0),
                    second=a_time.get("second", 0),
                    microsecond=0,
                )
                if candidate <= now:
                    candidate += timedelta(days=7)
                if next_activation is None or candidate < next_activation:
                    next_activation = candidate

        if next_activation is None:
            return None

        local_tz = datetime.now().astimezone().tzinfo
        return next_activation.replace(tzinfo=local_tz)

    def get_ota_schedule_attrs(data:dict, units:UnitSystem):
        oem_data = (FordpassDataHandler.get_states(data)
                    .get("commands", {})
                    .get("getASUSettingsCommand", {})
                    .get("value", {})
                    .get("oemData", {}))
        if not oem_data:
            return {}

        weekly_schedule = {}
        for entry_str in oem_data.get("OTAActivationDaySchedule", {}).get("stringArrayValue", []):
            try:
                entry = json.loads(entry_str)
            except (ValueError, TypeError):
                continue
            day = entry.get("activationDayOfWeek", "").lower()
            times = entry.get("activationScheduleTime", [])
            if day and times:
                weekly_schedule[day] = ", ".join(
                    f"{a_time.get('hour', 0):02d}:{a_time.get('minute', 0):02d}" for a_time in times
                )

        return {
            "autoSoftwareUpdateEnabled": oem_data.get("ASUState", {}).get("stringValue"),
            "scheduleType": oem_data.get("activationScheduleSetting", {}).get("stringValue"),
            "weeklySchedule": weekly_schedule,
        }


    # OTA_RELEASE_NOTES (OTA details & release notes) state + attributes
    def get_ota_release_notes_state(data:dict, prev_state=None):
        ota_data = data.get(ROOT_OTA_RELEASE_NOTES) if isinstance(data, dict) else None
        if not isinstance(ota_data, dict) or len(ota_data) == 0:
            return MY_UNSUPPORTED

        details = ota_data.get("details") if isinstance(ota_data.get("details"), dict) else {}
        notes = ota_data.get("releaseNotes") if isinstance(ota_data.get("releaseNotes"), dict) else {}

        # Prefer the latest release version/title when available (kept within HA 255-char limit)
        for key in ("releaseVersion", "version", "swVersion", "title", "releaseTitle", "name"):
            val = notes.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()[:200]

        for list_key in ("releaseNotes", "items", "updates", "vsuReleaseNotes"):
            entries = notes.get(list_key)
            if isinstance(entries, list) and len(entries) > 0 and isinstance(entries[0], dict):
                first = entries[0]
                for key in ("releaseVersion", "version", "title", "name", "id"):
                    val = first.get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()[:200]

        alerts = details.get("mmotaAlertsDetails")
        if isinstance(alerts, list) and len(alerts) > 0:
            return "update_available"

        tapps = details.get("tappsData")
        if isinstance(tapps, dict) and len(tapps) > 0:
            return "up_to_date"

        return MY_UNSUPPORTED

    def get_ota_release_notes_attrs(data:dict, units:UnitSystem):
        ota_data = data.get(ROOT_OTA_RELEASE_NOTES) if isinstance(data, dict) else None
        if not isinstance(ota_data, dict):
            return {}
        details = ota_data.get("details") if isinstance(ota_data.get("details"), dict) else {}
        notes = ota_data.get("releaseNotes") if isinstance(ota_data.get("releaseNotes"), dict) else {}
        tapps = details.get("tappsData") if isinstance(details.get("tappsData"), dict) else {}
        alerts = details.get("mmotaAlertsDetails")
        attrs = {}
        if tapps:
            attrs["autoUpdate"] = tapps.get("asuSettingsState")
            attrs["scheduleType"] = tapps.get("scheduleType")
            attrs["inhibitStatus"] = tapps.get("inhibitStatus")
        if isinstance(alerts, list):
            attrs["pendingAlerts"] = len(alerts)
        if notes:
            attrs["releaseNotes"] = notes
        return attrs


    # VEH image...
    def get_vehicle_image_url(data:dict, prev_state=None):
        veh_obj = FordpassDataHandler.get_vehicle(data)
        if veh_obj:
            return veh_obj.get("profile",{}).get("vehicleImage", None)

    #######################################
    ## END OF STATES/ATTRIBUES functions ##
    #######################################

    # the last successfully installed ECU/firmware package, sourced from events.configurationUpdateEvent.
    # depending on push type this has been observed both as a top-level key of "events" and nested one
    # level deeper under "events.customEvents" - we check both rather than trust either shape blindly.
    # only returns the event if it actually represents a completed multi-module update (Ford also fires
    # configurationUpdateEvent for other, non-firmware config syncs)
    def get_configuration_update_event(data):
        data_events = FordpassDataHandler.get_events(data)
        event = data_events.get("configurationUpdateEvent")
        if event is None:
            event = data_events.get("customEvents", {}).get("configurationUpdateEvent")
        if not event or "multiModuleBinaryUpdateSucceeded" not in event.get("conditions", {}):
            return {}
        return event

    def get_last_firmware_update_state(data:dict, prev_state=None):
        config_update_event = FordpassDataHandler.get_configuration_update_event(data)
        update_time = config_update_event.get("updateTime")
        if update_time is None:
            return None
        try:
            return dt_util.as_local(dt_util.parse_datetime(update_time))
        except BaseException as ex:
            _LOGGER.debug(f"get_last_firmware_update_state(): could not parse datetime: '{update_time}', error: {ex}")
            return None

    def get_last_firmware_update_attrs(data:dict, units:UnitSystem):
        config_update_event = FordpassDataHandler.get_configuration_update_event(data)
        if not config_update_event:
            return {}

        oem_data = config_update_event.get("oemData", {})
        updated_ecus = []
        for entry_str in oem_data.get("ecu_configuration", {}).get("stringArrayValue", []):
            try:
                ecu = json.loads(entry_str)
            except (ValueError, TypeError):
                continue
            updated_ecus.append({
                "ecuId": ecu.get("ECUId"),
                "partNumber": ecu.get("partIIPartNumber"),
            })

        return {
            "firmwareVersion": oem_data.get("ftcp_version", {}).get("stringValue"),
            "updatedEcus": updated_ecus,
        }

    # DEPARTURE_SCHEDULE SENSOR & SERVICE stuff
    def get_departure_schedules_state(data:dict, prev_state=None):
        ev_attrs = FordpassDataHandler.get_elveh_attrs(data, units=None)
        if ev_attrs is not None and len(ev_attrs) > 0:
            # 2026-04-13 10:30:00
            val = ev_attrs.get("nextScheduledDepartureTime", None)
            if val is not None:
                if isinstance(val, datetime):
                    if val.tzinfo is None:
                        local_tz = datetime.now().astimezone().tzinfo
                        return val.replace(tzinfo=local_tz)
                    else:
                        return val

                elif isinstance(val, str):
                    if val is not None and val != MY_UNDEFINED:
                        try:
                            return dt_util.as_local(dt_util.parse_datetime(val))
                        except BaseException as ex:
                            _LOGGER.debug(f"get_departure_schedules_state(): could not parse datetime: '{val}', error: {ex}")
        return None

    def get_departure_schedules_attrs(data:dict, units:UnitSystem):
        departure_schedules_list = FordpassDataHandler._convert_departure_schedules_setting(data)
        # in the sensor attribute, we will display the 'dayOfWeek' in lower case, since
        # in the service we also must use 'lc' in the options (in order to support translations)
        # so at the end of the day, we are going to ly to our users (make them believe day of week
        # must be lower case
        if departure_schedules_list is not None:
            return {"schedule": {
                day['dayOfWeek'].lower(): active
                for day in departure_schedules_list
                if (active := [ {
                        'scheduleId': s['scheduleId'],
                        'timeOfDay': s['timeOfDay']
                    }
                    for s in day['schedules']
                    if s['scheduleStatus'] == 'ON'
                ])
            }}
        else:
            return {}

    def _convert_departure_schedules_setting(data, location_id_filter="0"):
        departure_schedules_setting_obj = FordpassDataHandler.get_metrics_dict(data, "configurations").get("xevDepartureSchedulesSetting", {}).get("value", {})

        days_order =  list(DAYS_MAP.keys()) # creating a list ["MONDAY", "TUESDAY", ... "SUNDAY"]

        # Pre-process: group entries by day and keep location context
        source_entries = {day: [] for day in days_order}
        departure_location_list = departure_schedules_setting_obj.get("departureLocations", [])

        for a_departure_location in departure_location_list:
            current_loc_id = str(a_departure_location.get("locationId", ""))
            if location_id_filter is not None and current_loc_id != str(location_id_filter):
                continue

            loc_id_int = int(a_departure_location.get("locationId", 0))
            for entry in a_departure_location.get("departureSchedules", []):
                day = entry.get("schedule", {}).get("weeklySchedule", {}).get("dayOfWeek")
                if day in source_entries:
                    source_entries[day].append((entry, loc_id_int))

        departure_schedules_list = []

        # Step 1: Create the day groups and sort them
        for day in days_order:
            day_schedules = []
            entries_for_day = source_entries.get(day, [])

            if len(entries_for_day) > 0:
                for entry, loc_id in entries_for_day:
                    time_str = entry.get("schedule", {}).get("weeklySchedule", {}).get("timeOfDay", "00:00")
                    h, m = map(int, time_str.split(":"))

                    if h == 0 and m == 0:
                        h = 24

                    if entry.get("scheduleStatus", "OFF").upper() == "ON":
                        schedule_item = {
                            "locationId": loc_id,
                            "preconditionTemperature": entry.get("oemData", {}).get("chrg_go_t_prcond_d_stat", {}).get("stringValue", "OFF").upper(),
                            "scheduleId": 0, # just as placeholder - the value will be set in Step 2
                            "scheduleStatus": "ON",
                            "timeOfDay": {
                                "hours": h,
                                "minutes": m
                            }
                        }
                        # make sure that all schedules have max 2 entries
                        if len(day_schedules) < 2:
                            day_schedules.append(schedule_item)
                        else:
                            _LOGGER.debug(f"_convert_departure_schedules_setting(): skipping {day} (cause already two active exists) - {day_schedules}")

                # make sure that all schedules have min 2 entries-
                while len(day_schedules) < 2:
                    day_schedules.append(
                        {
                            "locationId": loc_id,
                            "preconditionTemperature": "OFF",
                            "scheduleId": 0, # just as placeholder - the value will be set in Step 2
                            "scheduleStatus": "OFF",
                            "timeOfDay": {"hours": 24, "minutes": 0}
                        }
                    )

                # Rule: Sort by state (ON first), then by time
                day_schedules.sort(key=lambda x: (
                    x["scheduleStatus"] != "ON",
                    x["timeOfDay"]["hours"] * 60 + x["timeOfDay"]["minutes"]
                ))

                departure_schedules_list.append({
                    "dayOfWeek": day,
                    "schedules": day_schedules
                })

        # Step 2: Global ID numbering at the end of all other processes...
        global_id_counter = 1
        for day_group in departure_schedules_list:
            for schedule in day_group["schedules"]:
                schedule["scheduleId"] = global_id_counter
                global_id_counter += 1

        return departure_schedules_list

    def _update_departure_schedule_int(data, enable_schedule:bool, days_list:list, schedule_id_list:list=None, hour=0, minute=0, precon_temperature="OFF", location_id_filter="0"):
        # 1. Get current state (sorted and indexed)
        departure_schedules_list = FordpassDataHandler._convert_departure_schedules_setting(data, location_id_filter)
        any_changes = False

        # 2. Time Validation & Rounding (calculated once for all days)
        rounded_minute = int(round(minute / 5.0) * 5)
        if rounded_minute >= 60:
            hour += 1
            rounded_minute = 0

        if hour >= 24:
            if hour > 24 or (hour == 24 and rounded_minute > 0):
                _LOGGER.debug(f"update_departure_schedule(): Time {hour}:{minute} capped to 24:00")
            hour, rounded_minute = 24, 0
        elif hour == 0 and rounded_minute == 0:
            hour = 24

        # make sure that we get a valid list of days that we want to modify...
        if days_list is not None and len(days_list)>0:
            # Normalize days_list to uppercase
            days_to_mod = [d.upper() for d in days_list]
        elif schedule_id_list is not None and len(schedule_id_list)>0:
            # ok we must go though all days of our list (and must check if the
            # scheduleId is in the schedule_id_list)
            days_to_mod = list(DAYS_MAP.keys())
        else:
            # for safety reasons we do not modify and day if day_list or schedule_id_list are empty
            days_to_mod = []

        # 3. Process each day in the list
        for day_name in days_to_mod:
            target_day = next((d for d in departure_schedules_list if d["dayOfWeek"] == day_name), None)

            if not target_day:
                _LOGGER.info(f"update_departure_schedule(): Day {day_name} not found.")
                continue

            schedules = target_day["schedules"]
            if schedule_id_list is not None and len(schedule_id_list) > 0:
                # SCHEDULE_ID_LIST mode...
                for a_schedule in schedules:
                    if a_schedule["scheduleId"] in schedule_id_list:
                        if a_schedule["scheduleStatus"].upper() == ("ON" if enable_schedule else "OFF"):
                            _LOGGER.debug(f"update_departure_schedule(): SKIPP Day {day_name} (ID: {a_schedule['scheduleId']}), since already {'ON' if enable_schedule else 'OFF'}.")
                            continue
                        else:
                            # 4. Apply changes to the OFF slot
                            a_schedule.update({
                                "scheduleStatus": "ON" if enable_schedule else "OFF",
                                "preconditionTemperature": precon_temperature.upper(),
                                "timeOfDay": {"hours": hour, "minutes": rounded_minute}
                            })
                            any_changes = True
                            _LOGGER.debug(f"update_departure_schedule(): UPDATE Day {day_name} (ID: {a_schedule['scheduleId']}) to {"ON" if enable_schedule else "OFF"}.")

            else:
                # DAY_LIST mode...
                # Rule: Find a slot with status OFF/ON (that can be toggled)
                target_slots = [s for s in schedules if s["scheduleStatus"] == ("OFF" if enable_schedule else "ON")]

                if len(target_slots) == 0:
                    # Rule 3: Day already has two ON/OFF slots -> ignore and log
                    _LOGGER.info(f"update_departure_schedule(): Day {day_name} already has two {"ON" if enable_schedule else "OFF"} slots. Skipping.")
                    continue

                # when we ENABLE/ADD a new schedule, and if for the current DAY, there are two slots available (OFF)
                # then we still only want to UPDATE a single `OFF` schedule in any other case we would add two times
                # the same schedule!
                if enable_schedule and len(target_slots) > 1:
                    target_slots = target_slots[:1]  # Only take the first available OFF slot

                # 4. Apply changes to the slots
                for target_slot in target_slots:
                    target_slot.update({
                        "scheduleStatus": "ON" if enable_schedule else "OFF",
                        "preconditionTemperature": precon_temperature.upper(),
                        "timeOfDay": {"hours": hour, "minutes": rounded_minute}
                    })
                    _LOGGER.debug(f"update_departure_schedule(): Updated slot on {day_name} (ID: {target_slot['scheduleId']}) to {"ON" if enable_schedule else "OFF"}.")

                any_changes = True

        # checking if we have manipulated the departure_schedules_list
        if not any_changes:
            return False, departure_schedules_list

        # 5. Final Re-Sort and Re-Index after all changes are done
        for day_group in departure_schedules_list:
            day_group["schedules"].sort(key=lambda x: (
                x["scheduleStatus"] != "ON",
                x["timeOfDay"]["hours"] * 60 + x["timeOfDay"]["minutes"]
            ))

        # Re-number all IDs globally to ensure 1, 2, 3... order
        new_id_counter = 1
        for day_group in departure_schedules_list:
            for s in day_group["schedules"]:
                s["scheduleId"] = new_id_counter
                new_id_counter += 1

        return True, departure_schedules_list

    async def update_departure_schedule(data, vehicle, days_list, hour, minute, precon_temperature):
        any_change, day_schedules_list = FordpassDataHandler._update_departure_schedule_int(data, True, days_list, None, hour, minute, precon_temperature)
        if day_schedules_list is not None and any_change:
            await vehicle.departure_times_update(day_schedules_list)
        else:
            _LOGGER.warning(f"update_departure_schedule(): Failed to update departure schedule for day(s) {days_list}, hour {hour}, minute {minute} with precondition temperature {precon_temperature} - NO FREE SLOTS")

    async def delete_departure_schedule_by_days(data, vehicle, days_list):
        any_change, day_schedules_list = FordpassDataHandler._update_departure_schedule_int(data, False, days_list)
        if day_schedules_list is not None and any_change:
            await vehicle.departure_times_update(day_schedules_list)
        else:
            _LOGGER.warning(f"delete_departure_schedule_by_days(): Failed to update departure schedule for day(s) {days_list}")

    async def delete_departure_schedule_by_schedule_ids(data, vehicle, schedule_id_list):
        any_change, day_schedules_list = FordpassDataHandler._update_departure_schedule_int(data, False, None, schedule_id_list)
        if day_schedules_list is not None and any_change:
            await vehicle.departure_times_update(day_schedules_list)
        else:
            _LOGGER.warning(f"delete_departure_schedule_by_schedule_ids(): Failed to update departure schedule for day(s) {schedule_id_list}")

    # TRAILER_LIGHT_CHECK stuff
    def get_trailer_light_check_state(data:dict, prev_state=None):
        # currently it's unknown if the backend will provide the informaton if the trailer light check is
        # running (or not)
        return False

    async def on_off_trailer_light_check(data:dict, vehicle, turn_on:bool) -> bool:
        if turn_on:
            return await vehicle.trailer_light_check_enable()
        else:
            return await vehicle.trailer_light_check_disable()

    #####################################
    ## CURRENTLY UNSUPPORTED CALLABLES ##
    #####################################

    # DEEPSLEEP state
    def get_deepsleep_state(data:dict, prev_state=None):
        state = FordpassDataHandler.get_states(data).get("commandPreclusion", {}).get("value", {}).get("toState", MY_UNSUPPORTED)
        if state.upper() == "COMMANDS_PRECLUDED":
            return "ACTIVE"
        elif state.upper() == "COMMANDS_PERMITTED":
            return "DISABLED"
        else:
            return state

    # GUARD_MODE state + on_off (and is_supported_check)
    def is_guard_mode_supported(data):
        # marq24: need to find a vehicle that still supports 'guard' mode to test this...
        # Need to find the correct response for enabled vs. disabled, so this may be spotty at the moment
        guard_status_data = data.get("guardstatus", {})
        return "returnCode" in guard_status_data and guard_status_data["returnCode"] == 200

    def get_guard_mode_state(data:dict, prev_state=None):
        # marq24: need to find a vehicle that still supports 'guard' mode to test this...
        # Need to find the correct response for enabled vs. disabled, so this may be spotty at the moment
        guard_status_data = data.get("guardstatus", {})
        _LOGGER.debug(f"guardstatus: {guard_status_data}")
        if "returnCode" in guard_status_data and guard_status_data["returnCode"] == 200:
            if "session" in guard_status_data and "gmStatus" in guard_status_data["session"]:
                if guard_status_data["session"]["gmStatus"] == "enable":
                    return "ON"
                return "OFF"
            return MY_UNSUPPORTED
        return MY_UNSUPPORTED

    async def on_off_guard_mode(data:dict, vehicle, turn_on:bool) -> bool:
        if turn_on:
            return await vehicle.set_guard_mode()
        else:
            return await vehicle.del_guard_mode()


    # BUTTON actions
    ##################
    async def reload_data(coordinator:DataUpdateCoordinator, vehicle):
        await coordinator.force_async_update_now()

    async def request_update_and_reload(coordinator:DataUpdateCoordinator, vehicle):
        # this is the BUTTON implementation
        force_val = False
        coord_data = coordinator.data
        if coord_data:
            ignition_val = FordpassDataHandler.get_value_for_metrics_key(coord_data, "ignitionStatus", "off")
            if ignition_val:
                if str(ignition_val).lower() == "on":
                    _LOGGER.debug(f"request_update_and_reload(): ignoring possible ratelimit, since 'ignitionStatus' is '{ignition_val}'")
                    force_val = True

        await vehicle.request_update(force=force_val)

    async def update_etl(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.update_energy_transfer_logs_int(update_coordinator=True)

    async def lock_vehicle(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.lock()

    async def unlock_vehicle(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.unlock()

    async def honk_and_light_short(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.honk_and_light(duration=HONK_AND_FLASH.SHORT)

    async def honk_and_light(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.honk_and_light(duration=HONK_AND_FLASH.DEFAULT)

    async def honk_and_light_long(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.honk_and_light(duration=HONK_AND_FLASH.LONG)

    async def extend_remote_start(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.remote_start()

    async def messages_delete_last(coordinator:DataUpdateCoordinator, vehicle):
        msgs = coordinator.data.get(ROOT_MESSAGES, {})
        if len(msgs) > 0:
            message_ids = [int(message['messageId']) for message in msgs if (len(message['relevantVin']) == 0 or message['relevantVin'] == vehicle.vin)]
            if len(message_ids) > 0:
                if await vehicle.delete_messages([message_ids[0]]):
                    await vehicle.ws_check_for_message_update_required()
                    return True
        return False

    async def messages_delete_all(coordinator:DataUpdateCoordinator, vehicle):
        msgs = coordinator.data.get(ROOT_MESSAGES, {})
        if len(msgs) > 0:
            message_ids = [int(message['messageId']) for message in msgs if (len(message['relevantVin']) == 0 or message['relevantVin'] == vehicle.vin)]
            if len(message_ids) > 0:
                if await vehicle.delete_messages(message_ids):
                    await vehicle.ws_check_for_message_update_required()
                    return True
        return False

    async def messages_delete_with_id_called_from_service(coordinator, msg_id: int):
        _LOGGER.debug(f"messages_delete_id_from_service(): msg_id: {msg_id} called...")
        msgs = coordinator.data.get(ROOT_MESSAGES, {})
        if len(msgs) > 0:
            message_ids = [int(message['messageId']) for message in msgs if (len(message['relevantVin']) == 0 or message['relevantVin'] == coordinator.bridge.vin)]
            if len(message_ids) > 0:
                if msg_id in message_ids:
                    _LOGGER.debug(f"messages_delete_id_from_service(): will delete message_id: {msg_id} now")
                    if await coordinator.bridge.delete_messages([msg_id]):
                        _LOGGER.debug(f"messages_delete_id_from_service(): message_id: {msg_id} deleted successfully")
                        await coordinator.bridge.ws_check_for_message_update_required()
                        return True
                else:
                    _LOGGER.debug(f"messages_delete_id_from_service(): message id not found in available messages: {message_ids}")
            else:
                _LOGGER.debug(f"messages_delete_id_from_service(): no messages found for vin: {coordinator.bridge.vin}")
        else:
            _LOGGER.debug(f"messages_delete_id_from_service(): no messages found in coordinator.data")
        return False

    # # Window control handlers (master open/close all windows)
    # async def open_all_windows(coordinator:DataUpdateCoordinator, vehicle):
    #     return await vehicle.open_all_windows()
    #
    # async def close_all_windows(coordinator:DataUpdateCoordinator, vehicle):
    #     return await vehicle.close_all_windows()

    # just for development purposes...
    async def start_charge_vehicle(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.start_charge()
    async def stop_charge_vehicle(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.stop_charge()
    async def cancel_charge_vehicle(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.cancel_charge()
    async def pause_charge_vehicle(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.pause_charge()

    async def trailer_light_check_enable(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.trailer_light_check_enable()

    async def trailer_light_check_disable(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.trailer_light_check_disable()

    async def pro_power_refresh(coordinator:DataUpdateCoordinator, vehicle):
        await vehicle.ppo_refresh_continuous()

    # ── Ford Wallbox / Charge Station (api/wallbox/v1) ────────────────────
    # 2026/12/20 bapirex-TODx:
    # MARQ24: currently I dislike the complete wallbox implementation - since it's
    # (IMHO mainly) AI generated which generates IMHO a level of obfuscation that's
    # not required at all...
    # When the integration use JUST the primary wallbox, then this data should be
    # extracted in the bridge, and then used in the handler.
    # In the release version I DEACTIVATE the complete STUFF so all the code from here
    # will not be used. -> by setting the bridge._wallbox_supported = False
    # IMHO it's possible that there are multiple wallboxes for the user - so there we
    # should follow the principle implemented in the evcc integration (there we have
    # multiple loadpoints) -> in init phase we read how many different wallboxes exist
    # and have EntityDescriptionSubs from which the final EntityDescription (per wallbox)
    # will be generated - this is something that is already prepared...
    # But I would NEED sample response data for all the requests, from the
    # 'bridge.req_wallbox_data()'
    def get_wallbox_chargepoints(data:dict) -> list[dict]:
        """Return merged list of owned + shared Ford Charge Stations (owned first)."""
        wb = data.get(ROOT_WALLBOX) if isinstance(data, dict) else None
        if not isinstance(wb, dict):
            return []
        cp_root = wb.get("chargepoints")
        chargepoints: list[dict] = []
        if isinstance(cp_root, list):
            for entry in cp_root:
                if isinstance(entry, dict):
                    chargepoints.append({**entry, "_shared": False})
        elif isinstance(cp_root, dict):
            own = (
                cp_root.get("ownChargePointDetailsList")
                or cp_root.get("chargePointDetailsList")
                or cp_root.get("chargePoints")
                or []
            )
            shared = cp_root.get("sharedChargePointDetailsList") or []
            if isinstance(own, list):
                for entry in own:
                    if isinstance(entry, dict):
                        chargepoints.append({**entry, "_shared": False})
            if isinstance(shared, list):
                for entry in shared:
                    if isinstance(entry, dict):
                        chargepoints.append({**entry, "_shared": True})
        return chargepoints

    def _wallbox_station_id(chargepoint: dict) -> str | None:
        if not isinstance(chargepoint, dict):
            return None
        for key in ("chargingStationId", "chargePointId", "id", "serialNumber", "vendorCode"):
            val = chargepoint.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        return None

    def get_primary_wallbox(data:dict) -> dict | None:
        """Return the primary Ford Charge Station (owned first, else first shared)."""
        chargepoints = FordpassDataHandler.get_wallbox_chargepoints(data)
        return chargepoints[0] if chargepoints else None

    def _get_wallbox_detail_status(data, station_id: str | None) -> dict:
        """Return single-charger /chargepoints/status payload if it matches station_id."""
        if not station_id:
            return {}
        wb = data.get(ROOT_WALLBOX) if isinstance(data, dict) else None
        if not isinstance(wb, dict):
            return {}
        detail = wb.get("detail_status")
        if not isinstance(detail, dict) or not detail:
            return {}
        detail_id = FordpassDataHandler._wallbox_station_id(detail)
        if detail_id is None or detail_id == station_id:
            return detail
        return {}

    def _get_wallbox_status_entry(data:dict, station_id: str | None) -> dict:
        """Find the live status entry matching station_id in ROOT_WALLBOX['statuses']."""
        if not station_id:
            return {}
        wb = data.get(ROOT_WALLBOX) if isinstance(data, dict) else None
        if not isinstance(wb, dict):
            return {}
        statuses = wb.get("statuses")
        candidates: list = []
        if isinstance(statuses, list):
            candidates = statuses
        elif isinstance(statuses, dict):
            for key in (
                "chargePointLiveStatusList",
                "chargePointStatusList",
                "chargePointStatuses",
                "sharedChargePointStatusList",
                "statuses",
                "chargePoints",
            ):
                val = statuses.get(key)
                if isinstance(val, list):
                    candidates.extend(val)
            if not candidates and any(
                k in statuses for k in ("chargingStationId", "chargePointState", "status", "chargePointStatus", "connectionStatus")
            ):
                candidates = [statuses]

        for entry in candidates:
            if not isinstance(entry, dict):
                continue
            for id_key in ("chargingStationId", "chargePointId", "id", "serialNumber", "vendorCode"):
                if entry.get(id_key) == station_id:
                    return entry
        return {}

    def get_wallbox_state(data:dict, prev_state=None, additional_id:str = None):
        """Return live status string for the primary Ford Charge Station."""
        # 2026/12/20 bapirex-TODx: we have the station_id as 'additional_id'
        cp = FordpassDataHandler.get_primary_wallbox(data)
        if not cp:
            return MY_UNSUPPORTED
        station_id = FordpassDataHandler._wallbox_station_id(cp)
        st = FordpassDataHandler._get_wallbox_status_entry(data, station_id)
        dt = FordpassDataHandler._get_wallbox_detail_status(data, station_id)
        for src in (st, dt, cp):
            for key in ("chargePointState", "status", "chargePointStatus", "connectionStatus", "operationalStatus", "state"):
                val = src.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        return "unknown"

    def get_wallbox_attrs(data:dict, units: UnitSystem, additional_id:str = None):
        """Return attributes for the primary Ford Charge Station (plus summary if multiple)."""
        # 2026/12/20 bapirex-TODx: we have the station_id as 'additional_id'
        chargepoints = FordpassDataHandler.get_wallbox_chargepoints(data)
        if not chargepoints:
            return {}
        cp = chargepoints[0]
        station_id = FordpassDataHandler._wallbox_station_id(cp)
        st = FordpassDataHandler._get_wallbox_status_entry(data, station_id)
        dt = FordpassDataHandler._get_wallbox_detail_status(data, station_id)

        attrs: dict = {
            "chargingStationId": station_id,
            "shared": bool(cp.get("_shared", False)),
        }
        for key in (
            "nickName",
            "chargePointName",
            "name",
            "serialNumber",
            "vendorCode",
            "model",
            "chargePointModel",
            "firmwareVersion",
            "accessControl",
            "isEnabled",
            "chargePointState",
            "maxChargeRate",
            "chargeLimit",
        ):
            if cp.get(key) is not None:
                attrs[key] = cp.get(key)
        for src in (dt, st):
            for key in (
                "chargePointState",
                "status",
                "chargePointStatus",
                "connectionStatus",
                "operationalStatus",
                "isEnabled",
                "errorCode",
                "errorDescription",
                "maxChargeRate",
                "chargeLimit",
                "power",
                "current",
                "voltage",
                "energy",
                "lastUpdated",
                "updatedAt",
            ):
                if src.get(key) is not None:
                    attrs[key] = src.get(key)

        if len(chargepoints) > 1:
            summary = []
            for entry in chargepoints:
                sid = FordpassDataHandler._wallbox_station_id(entry)
                est = FordpassDataHandler._get_wallbox_status_entry(data, sid)
                summary.append({
                    "chargingStationId": sid,
                    "name": entry.get("nickName") or entry.get("chargePointName") or entry.get("name"),
                    "shared": bool(entry.get("_shared", False)),
                    "status": (
                        est.get("chargePointState")
                        or est.get("status")
                        or est.get("chargePointStatus")
                        or est.get("connectionStatus")
                        or entry.get("chargePointState")
                        or entry.get("status")
                    ),
                })
            attrs["chargePoints"] = summary
        return attrs

    def get_wallbox_availability_state(data:dict, prev_state=None, additional_id:str=None):
        """Return True if primary Ford Charge Station is enabled/Operative, False if disabled/Inoperative, else None."""
        # 2026/12/20 bapirex-TODx: we have the station_id as 'additional_id'
        cp = FordpassDataHandler.get_primary_wallbox(data)
        if not cp:
            return MY_UNSUPPORTED
        station_id = FordpassDataHandler._wallbox_station_id(cp)
        st = FordpassDataHandler._get_wallbox_status_entry(data, station_id)
        dt = FordpassDataHandler._get_wallbox_detail_status(data, station_id)
        for src in (st, dt, cp):
            enabled = src.get("isEnabled")
            if isinstance(enabled, bool):
                return enabled
            op = src.get("operationalStatus") or src.get("availability")
            if isinstance(op, str):
                low = op.strip().lower()
                if low in ("operative", "available", "enabled", "unlocked", "on"):
                    return True
                if low in ("inoperative", "unavailable", "disabled", "locked", "off"):
                    return False
        return None

    async def on_off_wallbox_availability(data:dict, vehicle, turn_on: bool, additional_id:str=None) -> bool:
        # 2026/12/20 bapirex-TODx: we have the station_id as 'additional_id'
        cp = FordpassDataHandler.get_primary_wallbox(data)
        station_id = FordpassDataHandler._wallbox_station_id(cp) if cp else None
        if not station_id:
            return False
        return await vehicle.wallbox_set_availability(station_id, turn_on)

    def get_wallbox_max_charge_rate_state(data:dict, prev_state=None, additional_id:str=None):
        """Return current max charge rate (amps) for the primary Ford Charge Station."""
        # 2026/12/20 bapirex-TODx: we have the station_id as 'additional_id'
        cp = FordpassDataHandler.get_primary_wallbox(data)
        if not cp:
            return MY_UNSUPPORTED
        station_id = FordpassDataHandler._wallbox_station_id(cp)
        st = FordpassDataHandler._get_wallbox_status_entry(data, station_id)
        dt = FordpassDataHandler._get_wallbox_detail_status(data, station_id)
        for src in (st, dt, cp):
            for key in ("maxChargeRate", "chargeLimit", "maxCurrent", "ampLimit"):
                val = src.get(key)
                if val is not None:
                    try:
                        return int(round(float(val)))
                    except (TypeError, ValueError):
                        continue
        return None

    async def set_wallbox_max_charge_rate(data:dict, vehicle, target_value: str, current_value, additional_id:str=None) -> bool:
        # 2026/12/20 bapirex-TODx: we have the station_id as 'additional_id'
        if target_value is None:
            return False
        cp = FordpassDataHandler.get_primary_wallbox(data)
        station_id = FordpassDataHandler._wallbox_station_id(cp) if cp else None
        if not station_id:
            return False
        try:
            amps = max(6, min(80, int(round(float(target_value)))))
        except (TypeError, ValueError):
            return False
        return await vehicle.wallbox_set_max_charge_rate(station_id, amps)

    async def wallbox_refresh(coordinator:DataUpdateCoordinator, vehicle, additional_id:str=None) -> bool:
        # 2026/12/20 bapirex-TODx: we have the station_id as 'additional_id'
        return await vehicle.update_wallbox_int(update_coordinator=True)

    async def wallbox_reset(coordinator:DataUpdateCoordinator, vehicle, additional_id:str=None) -> bool:
        # 2026/12/20 bapirex-TODx: we have the station_id as 'additional_id'
        cp = FordpassDataHandler.get_primary_wallbox(coordinator.data)
        station_id = FordpassDataHandler._wallbox_station_id(cp) if cp else None
        if not station_id:
            return False
        return await vehicle.wallbox_reset(station_id)