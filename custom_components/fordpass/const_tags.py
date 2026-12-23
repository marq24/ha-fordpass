"""Constants for the FordPass integration."""
import logging
from dataclasses import dataclass
from enum import Enum
from typing import Final, NamedTuple, Callable, Any

from homeassistant.components.button import ButtonEntityDescription
from homeassistant.components.number import NumberEntityDescription, NumberMode, NumberDeviceClass
from homeassistant.components.select import SelectEntityDescription
from homeassistant.components.sensor import SensorStateClass, SensorDeviceClass, SensorEntityDescription
from homeassistant.components.switch import SwitchEntityDescription
from homeassistant.const import (
    PERCENTAGE,
    UnitOfTime,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfSpeed,
    UnitOfLength,
    UnitOfTemperature,
    UnitOfElectricCurrent,
    EntityCategory
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util.unit_system import UnitSystem

from .const_shared import (
    ZONE_LIGHTS_OPTIONS,
    RCC_SEAT_OPTIONS_FULL,
    RCC_TEMPERATURES_CELSIUS,
    ELVEH_TARGET_CHARGE_OPTIONS
)
from .fordpass_handler import FordpassDataHandler, MY_UNSUPPORTED

_LOGGER = logging.getLogger(__name__)

class ApiKey(NamedTuple):
    key: str
    excluded_attrs: frozenset[str] | None = None
    state_fn: Callable[[dict, Any], Any] | None= None
    attrs_fn: Callable[[dict, UnitSystem], Any] | None= None
    # asynchronous functions
    on_off_fn: Callable[[dict, Any, bool], Any] | None = None
    select_fn: Callable[[dict, Any, str, str], Any] | None = None
    press_fn: Callable[[DataUpdateCoordinator, Any], Any] | None= None

class ApiKeyWithId(NamedTuple):
    key: str
    excluded_attrs: frozenset[str] | None = None
    state_fn: Callable[[dict, Any, str|None], Any] | None = None
    attrs_fn: Callable[[dict, UnitSystem, str|None], Any] | None = None
    # asynchronous functions
    on_off_fn: Callable[[dict, Any, bool, str|None], Any] | None = None
    select_fn: Callable[[dict, Any, str, str, str|None], Any] | None = None
    press_fn: Callable[[DataUpdateCoordinator, Any, str|None], Any] | None= None

class Tag(Enum):

    @property
    def key(self) -> str:
        return self.value.key

    @property
    def excluded_attrs(self):
        return self.value.excluded_attrs

    # @property
    # def state_fn(self):
    #     return self.value.state_fn
    #
    # @property
    # def attrs_fn(self):
    #     return self.value.attrs_fn
    #
    # @property
    # def on_off_fn(self):
    #     return self.value.on_off_fn
    #
    # @property
    # def select_fn(self):
    #     return self.value.select_fn
    #
    # @property
    # def press_fn(self):
    #     return self.value.press_fn

    def __hash__(self) -> int:
        return hash(self.key)

    def __str__(self):
        return self.key

    def get_state(self, data:dict, prev_state:Any=None, additional_id:str|None=None):
        definition = self.value
        if definition.state_fn:
            if isinstance(definition, ApiKeyWithId):
                return definition.state_fn(data, prev_state, additional_id)
            # the default - without additional_id
            return definition.state_fn(data, prev_state)
        return None

    def get_attributes(self, data:dict, units:UnitSystem, additional_id:str|None=None):
        definition = self.value
        if definition.attrs_fn:
            if isinstance(definition, ApiKeyWithId):
                return definition.attrs_fn(data, units, additional_id)
            # the default - without additional_id
            return definition.attrs_fn(data, units)
        return None

    async def turn_on_off(self, data:dict, vehicle, turn_on:bool, additional_id:str|None=None):
        definition = self.value
        if definition.on_off_fn:
            if isinstance(definition, ApiKeyWithId):
                return await definition.on_off_fn(data, vehicle, turn_on, additional_id)
            # the default - without additional_id
            return await definition.on_off_fn(data, vehicle, turn_on)
        else:
            _LOGGER.warning(f"Tag {self.key} does not support turning ON.")
            return False

    async def async_select_option(self, data:dict, vehicle, new_value: Any, additional_id:str|None=None):
        definition = self.value
        if definition.select_fn:
            current_value = self.get_state(data, additional_id=additional_id)
            if current_value is not MY_UNSUPPORTED:
                if isinstance(definition, ApiKeyWithId):
                    return await definition.select_fn(data, vehicle, new_value, current_value, additional_id)
                # the default - without additional_id
                return await definition.select_fn(data, vehicle, new_value, current_value)
        return None

    async def async_set_value(self, data:dict, vehicle, new_value: str, additional_id:str|None=None):
        definition = self.value
        if definition.select_fn:
            current_value = self.get_state(data, additional_id=additional_id)
            if current_value is not MY_UNSUPPORTED:
                if isinstance(definition, ApiKeyWithId):
                    return await definition.select_fn(data, vehicle, new_value, current_value, additional_id)
                # the default - without additional_id
                return await definition.select_fn(data, vehicle, new_value, current_value)
        return None

    async def async_push(self, coordinator:DataUpdateCoordinator, vehicle, additional_id:str|None=None):
        definition = self.value
        if definition.press_fn:
            if isinstance(definition, ApiKeyWithId):
                return await definition.press_fn(coordinator, vehicle, additional_id)
            # the default - without additional_id
            return await definition.press_fn(coordinator, vehicle)
        return None

    ##################################################
    ##################################################

    # DEVICE_TRACKER
    ##################################################
    TRACKER             = ApiKey(key="tracker",
                                 attrs_fn=FordpassDataHandler.get_gps_tracker_attrs)

    # BUTTON
    ##################################################
    UPDATE_DATA             = ApiKey(key="update_data",
                                    press_fn=FordpassDataHandler.reload_data)
    REQUEST_REFRESH         = ApiKey(key="request_refresh",
                                     press_fn=FordpassDataHandler.request_update_and_reload)
    DOOR_UNLOCK             = ApiKey(key="doorunlock",
                                     press_fn=FordpassDataHandler.unlock_vehicle)
    EV_START                = ApiKey(key="evstart",
                                     press_fn=FordpassDataHandler.start_charge_vehicle)
    EV_CANCEL               = ApiKey(key="evcancel",
                                     press_fn=FordpassDataHandler.cancel_charge_vehicle)
    EV_PAUSE                = ApiKey(key="evpause",
                                     press_fn=FordpassDataHandler.pause_charge_vehicle)
    HAF_SHORT               = ApiKey(key="hafshort",
                                     press_fn=FordpassDataHandler.honk_and_light_short)
    HAF_DEFAULT             = ApiKey(key="hafdefault",
                                     press_fn=FordpassDataHandler.honk_and_light)
    HAF_LONG                = ApiKey(key="haflong",
                                     press_fn=FordpassDataHandler.honk_and_light_long)
    EXTEND_REMOTE_START     = ApiKey(key="extendRemoteStart",
                                     press_fn=FordpassDataHandler.extend_remote_start)
    MESSAGES_DELETE_LAST    = ApiKey(key="msgdeletelast",
                                     press_fn=FordpassDataHandler.messages_delete_last)
    MESSAGES_DELETE_ALL     = ApiKey(key="msgdeleteall",
                                     press_fn=FordpassDataHandler.messages_delete_all)
    TRAILER_LIGHT_CHECK_ON  = ApiKey(key="trailerLightCheckOn",
                                     press_fn=FordpassDataHandler.trailer_light_check_enable)
    TRAILER_LIGHT_CHECK_OFF = ApiKey(key="trailerLightCheckOff",
                                     press_fn=FordpassDataHandler.trailer_light_check_disable)
    PRO_POWER_REFRESH       = ApiKey(key="proPowerRefresh",
                                     press_fn=FordpassDataHandler.pro_power_refresh)
    WALLBOX_REFRESH         = ApiKeyWithId(key="wallboxRefresh",
                                     press_fn=FordpassDataHandler.wallbox_refresh)
    WALLBOX_RESET           = ApiKeyWithId(key="wallboxReset",
                                     press_fn=FordpassDataHandler.wallbox_reset)
    # OPEN_WINDOWS            = ApiKey(key="openWindows",
    #                                  press_fn=FordpassDataHandler.open_all_windows)
    # CLOSE_WINDOWS           = ApiKey(key="closeWindows",
    #                                  press_fn=FordpassDataHandler.close_all_windows)
    UPDATE_ETL              = ApiKey(key="eltupdate", press_fn=FordpassDataHandler.update_etl)

    # LOCKS
    ##################################################
    DOOR_LOCK           = ApiKey(key="doorlock",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_door_lock_state(data, None),
                                 attrs_fn=FordpassDataHandler.get_door_lock_attrs,
                                 press_fn=FordpassDataHandler.lock_vehicle)
    # SWITCHES
    ##################################################
    # for historic reasons the key is "ignition" (even if it's the remote_start switch)
    REMOTE_START        = ApiKey(key="ignition",
                                 state_fn=FordpassDataHandler.get_remote_start_state,
                                 on_off_fn=FordpassDataHandler.on_off_remote_start)
    GUARD_MODE          = ApiKey(key="guardmode",
                                 state_fn=FordpassDataHandler.get_guard_mode_state,
                                 on_off_fn=FordpassDataHandler.on_off_guard_mode)

    ELVEH_CHARGE        = ApiKey(key="elVehCharge",
                                 state_fn=FordpassDataHandler.get_cancel_pause_charge_switch_state,
                                 on_off_fn=FordpassDataHandler.on_off_cancel_pause_charge)

    AUTO_UPDATES        = ApiKey(key="autoSoftwareUpdates",
                                 state_fn=FordpassDataHandler.get_auto_updates_state,
                                 on_off_fn=FordpassDataHandler.on_off_auto_updates)

    RCC_DEFROST_REAR    = ApiKey(key="rccDefrostRear",
                                state_fn=lambda data, prev_state: FordpassDataHandler.get_rcc_state(data, rcc_key="RccRearDefrost_Rq"),
                                on_off_fn=FordpassDataHandler.on_off_rcc_RccRearDefrost_Rq)
    RCC_DEFROST_FRONT   = ApiKey(key="rccDefrostFront",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_rcc_state(data, rcc_key="RccHeatedWindshield_Rq"),
                                 on_off_fn=FordpassDataHandler.on_off_rcc_RccHeatedWindshield_Rq)
    RCC_STEERING_WHEEL  = ApiKey(key="rccSteeringWheel",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_rcc_state(data, rcc_key="RccHeatedSteeringWheel_Rq"),
                                 on_off_fn=FordpassDataHandler.on_off_rcc_RccHeatedSteeringWheel_Rq)

    DEPARTURE_TIMES     = ApiKey(key="departureTimes",
                                 state_fn=FordpassDataHandler.get_departure_times_state,
                                 on_off_fn=FordpassDataHandler.on_off_departure_times)

    TRAILER_LIGHT_CHECK = ApiKey(key="trailerLightCheck",
                                 state_fn=FordpassDataHandler.get_trailer_light_check_state,
                                 on_off_fn=FordpassDataHandler.on_off_trailer_light_check)

    WALLBOX_AVAILABILITY = ApiKeyWithId(key="wallboxAvailability",
                                  state_fn=FordpassDataHandler.get_wallbox_availability_state,
                                  on_off_fn=FordpassDataHandler.on_off_wallbox_availability)

    # SELECTS
    ZONE_LIGHTING       = ApiKey(key="zoneLighting",
                                 state_fn=FordpassDataHandler.get_zone_lighting_state,
                                 attrs_fn=FordpassDataHandler.get_zone_lighting_attrs,
                                 select_fn=FordpassDataHandler.set_zone_lighting)

    RCC_SEAT_REAR_LEFT  = ApiKey(key="rccSeatRearLeft",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_rcc_state(data, rcc_key="RccLeftRearClimateSeat_Rq"),
                                 select_fn=FordpassDataHandler.set_rcc_RccLeftRearClimateSeat_Rq)
    RCC_SEAT_REAR_RIGHT = ApiKey(key="rccSeatRearRight",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_rcc_state(data, rcc_key="RccRightRearClimateSeat_Rq"),
                                 select_fn=FordpassDataHandler.set_rcc_RccRightRearClimateSeat_Rq)
    RCC_SEAT_FRONT_LEFT = ApiKey(key="rccSeatFrontLeft",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_rcc_state(data, rcc_key="RccLeftFrontClimateSeat_Rq"),
                                 select_fn=FordpassDataHandler.set_rcc_RccLeftFrontClimateSeat_Rq)
    RCC_SEAT_FRONT_RIGHT= ApiKey(key="rccSeatFrontRight",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_rcc_state(data, rcc_key="RccRightFrontClimateSeat_Rq"),
                                 select_fn=FordpassDataHandler.set_rcc_RccRightFrontClimateSeat_Rq)


    ELVEH_TARGET_CHARGE = ApiKey(key="elVehTargetCharge",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_elev_target_charge_state(data, 0),
                                 select_fn=FordpassDataHandler.set_elev_target_charge)
    ELVEH_TARGET_CHARGE_ALT1 = ApiKey(key="elVehTargetChargeAlt1",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_elev_target_charge_state(data, 1),
                                 select_fn=FordpassDataHandler.set_elev_target_charge_alt1)
    ELVEH_TARGET_CHARGE_ALT2 = ApiKey(key="elVehTargetChargeAlt2",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_elev_target_charge_state(data, 2),
                                 select_fn=FordpassDataHandler.set_elev_target_charge_alt2)

    GLOBAL_TARGET_SOC = ApiKey(key="globalTargetSoc",
                               state_fn=FordpassDataHandler.get_global_target_soc_state,
                               select_fn=FordpassDataHandler.set_global_target_soc)

    # NUMBERS
    RCC_TEMPERATURE = ApiKey(key="rccTemperature",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_rcc_state(data, rcc_key="SetPointTemp_Rq"),
                                 select_fn=FordpassDataHandler.set_rcc_SetPointTemp_Rq)

    GLOBAL_AC_CURRENT_LIMIT = ApiKey(key="globalAcCurrentLimit",
                                state_fn=FordpassDataHandler.get_global_ac_current_limit_state,
                                select_fn=FordpassDataHandler.set_global_ac_current_limit)

    GLOBAL_DC_POWER_LIMIT = ApiKey(key="globalDcPowerLimit",
                                     state_fn=FordpassDataHandler.get_global_dc_power_limit_state,
                                     select_fn=FordpassDataHandler.set_global_dc_power_limit)

    WALLBOX_MAX_CHARGE_RATE = ApiKeyWithId(key="wallboxMaxChargeRate",
                                     state_fn=FordpassDataHandler.get_wallbox_max_charge_rate_state,
                                     select_fn=FordpassDataHandler.set_wallbox_max_charge_rate)

    # SENSORS
    ##################################################
    ODOMETER            = ApiKey(key="odometer",
                                 state_fn=FordpassDataHandler.get_odometer_state,
                                 attrs_fn=lambda data, units: FordpassDataHandler.get_metrics_dict(data, "odometer"))
    FUEL                = ApiKey(key="fuel",
                                 state_fn=FordpassDataHandler.get_fuel_state,
                                 attrs_fn=FordpassDataHandler.get_fuel_attrs)
    FUEL_RANGE          = ApiKey(key="fuelRange",
                                 state_fn=FordpassDataHandler.get_fuel_range_state)
    BATTERY             = ApiKey(key="battery",
                                 state_fn=FordpassDataHandler.get_battery_state,
                                 attrs_fn=FordpassDataHandler.get_battery_attrs)

    # BOTH are available in the attributes of the MAIN BATTERY sensor!
    # BATTERY_VOLTAGE     = ApiKey(key="batteryVoltage",
    #                              state_fn=FordpassDataHandler.get_battery_voltage_state)
    # BATTERY_LOAD_STATUS = ApiKey(key="batteryLoadStatus",
    #                              state_fn=FordpassDataHandler.get_battery_load_status_state)

    OIL                 = ApiKey(key="oil",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "oilLifeRemaining", None),
                                 attrs_fn=lambda data, units: FordpassDataHandler.get_metrics_dict(data, "oilLifeRemaining"))
    SEATBELT            = ApiKey(key="seatbelt",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_at_index_for_metrics_key(data, "seatBeltStatus", 0),
                                 attrs_fn=FordpassDataHandler.get_seatbelt_attrs)
    TIRE_PRESSURE       = ApiKey(key="tirePressure",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_at_index_for_metrics_key(data, "tirePressureSystemStatus", 0),
                                 attrs_fn=FordpassDataHandler.get_tire_pressure_attrs)
    GPS                 = ApiKey(key="gps",
                                 state_fn=FordpassDataHandler.get_gps_state,
                                 attrs_fn=FordpassDataHandler.get_gps_attrs)
    ALARM               = ApiKey(key="alarm",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "alarmStatus"),
                                 attrs_fn=FordpassDataHandler.get_alarm_attrs)
    IGNITION_STATUS     = ApiKey(key="ignitionStatus",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "ignitionStatus"),
                                 attrs_fn=lambda data, units: FordpassDataHandler.get_metrics_dict(data, "ignitionStatus"))
    DOOR_STATUS         = ApiKey(key="doorStatus",
                                 state_fn=FordpassDataHandler.get_door_status_state,
                                 attrs_fn=FordpassDataHandler.get_door_status_attrs)
    WINDOW_POSITION     = ApiKey(key="windowPosition",
                                 state_fn=FordpassDataHandler.get_window_position_state,
                                 attrs_fn=FordpassDataHandler.get_window_position_attrs)

    # ALL WINDOWS States are in the attributes of the WINDOW_POSITION
    # DRIVER_WINDOW       = ApiKey(key="driverWindow",
    #                              state_fn=FordpassDataHandler.get_driver_window_state)
    # PASSENGER_WINDOW    = ApiKey(key="passengerWindow",
    #                              state_fn=FordpassDataHandler.get_passenger_window_state)
    # REAR_DRIVER_WINDOW  = ApiKey(key="rearDriverWindow",
    #                              state_fn=FordpassDataHandler.get_rear_driver_window_state)
    # REAR_PASSENGER_WINDOW = ApiKey(key="rearPassengerWindow",
    #                              state_fn=FordpassDataHandler.get_rear_passenger_window_state)

    LAST_REFRESH        = ApiKey(key="lastRefresh",
                                 state_fn=FordpassDataHandler.get_last_refresh_state)
    ELVEH               = ApiKey(key="elVeh",
                                 state_fn=FordpassDataHandler.get_elveh_state,
                                 attrs_fn=FordpassDataHandler.get_elveh_attrs)
    ELVEH_CHARGING      = ApiKey(key="elVehCharging",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "xevBatteryChargeDisplayStatus"),
                                 attrs_fn=FordpassDataHandler.get_elveh_charging_attrs)
    ELVEH_CHARGING_POWER= ApiKey(key="elVehChargingPower",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_elveh_charging_power_state(data))
    ELVEH_RECUP_POWER   = ApiKey(key="elVehRecupPower",
                                    state_fn=lambda data, prev_state: FordpassDataHandler.get_elveh_recuperate_power_state(data))
    ELVEH_PLUG          = ApiKey(key="elVehPlug",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "xevPlugChargerStatus"),
                                 attrs_fn=FordpassDataHandler.get_elveh_plug_attrs)
    EVCC_STATUS         = ApiKey(key="evccStatus",
                                 state_fn=FordpassDataHandler.get_evcc_status_state)
    DEEPSLEEP           = ApiKey(key="deepSleep",
                                 state_fn=FordpassDataHandler.get_deepsleep_state)
    REMOTE_START_STATUS = ApiKey(key="remoteStartStatus",
                                 state_fn=FordpassDataHandler.get_remote_start_status_state,
                                 attrs_fn=FordpassDataHandler.get_remote_start_status_attrs)
    REMOTE_START_COUNTDOWN = ApiKey(key="remoteStartCountdown",
                                 state_fn=FordpassDataHandler.get_remote_start_countdown_state)
    MESSAGES            = ApiKey(key="messages",
                                 state_fn=FordpassDataHandler.get_messages_state,
                                 attrs_fn=FordpassDataHandler.get_messages_attrs,
                                 excluded_attrs = frozenset({"json_src"}))
    DIESEL_SYSTEM_STATUS= ApiKey(key="dieselSystemStatus",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "dieselExhaustFilterStatus"),
                                 attrs_fn=FordpassDataHandler.get_diesel_system_status_attrs)
    EXHAUST_FLUID_LEVEL = ApiKey(key="exhaustFluidLevel",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "dieselExhaustFluidLevel", None),
                                 attrs_fn=FordpassDataHandler.get_exhaust_fluid_level_attrs)
    SPEED               = ApiKey(key="speed",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "speed", None),
                                 attrs_fn=FordpassDataHandler.get_speed_attrs)
    ENGINESPEED         = ApiKey(key="engineSpeed",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "engineSpeed", None))
    GEARLEVERPOSITION   = ApiKey(key="gearLeverPosition",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "gearLeverPosition"))
    INDICATORS          = ApiKey(key="indicators",
                                 state_fn=FordpassDataHandler.get_indicators_state,
                                 attrs_fn=FordpassDataHandler.get_indicators_attrs)

    # CHECK_ENGINE_LIGHT  = ApiKey(key="checkEngineLight",
    #                              state_fn=FordpassDataHandler.get_check_engine_light_state)
    # BRAKE_SYSTEM_WARNING = ApiKey(key="brakeSystemWarning",
    #                               state_fn=FordpassDataHandler.get_brake_system_warning_state)
    # ABS_WARNING         = ApiKey(key="absWarning",
    #                              state_fn=FordpassDataHandler.get_abs_warning_state)
    # AIRBAG_WARNING      = ApiKey(key="airbagWarning",
    #                              state_fn=FordpassDataHandler.get_airbag_warning_state)
    # LOW_FUEL_WARNING    = ApiKey(key="lowFuelWarning",
    #                              state_fn=FordpassDataHandler.get_low_fuel_warning_state)
    # LOW_BATTERY_WARNING = ApiKey(key="lowBatteryWarning",
    #                              state_fn=FordpassDataHandler.get_low_battery_warning_state)
    # TRACTION_CONTROL_WARNING = ApiKey(key="tractionControlWarning",
    #                                   state_fn=FordpassDataHandler.get_traction_control_warning_state)
    # ENGINE_FAULT_WARNING = ApiKey(key="engineFaultIndicator",
    #                               state_fn=FordpassDataHandler.get_engine_fault_warning_state)

    COOLANT_TEMP        = ApiKey(key="coolantTemp",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "engineCoolantTemp", None))
    OUTSIDE_TEMP        = ApiKey(key="outsideTemp",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "outsideTemperature", None),
                                 attrs_fn=FordpassDataHandler.get_outside_temp_attrs)
    ENGINE_OIL_TEMP     = ApiKey(key="engineOilTemp",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "engineOilTemp", None))
    SOC                 = ApiKey(key="soc",
                                 state_fn=FordpassDataHandler.get_soc_state,
                                 attrs_fn=FordpassDataHandler.get_soc_attrs)
    YAW_RATE            = ApiKey(key="yawRate",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "yawRate", None))
    ACCELERATION        = ApiKey(key="acceleration",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_attr_of_metrics_value_dict(data, "acceleration", "x", None),
                                 attrs_fn=lambda data, units: FordpassDataHandler.get_value_for_metrics_key(data, "acceleration", None))
    BRAKE_PEDAL_STATUS  = ApiKey(key="brakePedalStatus",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "brakePedalStatus"))
    BRAKE_TORQUE        = ApiKey(key="brakeTorque",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "brakeTorque", None))
    ACCELERATOR_PEDAL   = ApiKey(key="acceleratorPedalPosition",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "acceleratorPedalPosition", None))
    PARKING_BRAKE       = ApiKey(key="parkingBrakeStatus",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "parkingBrakeStatus"),
                                 attrs_fn=FordpassDataHandler.get_parking_brake_attrs)
    TORQUE_TRANSMISSION = ApiKey(key="torqueAtTransmission",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "torqueAtTransmission", None))
    WHEEL_TORQUE        = ApiKey(key="wheelTorqueStatus",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "wheelTorqueStatus"))
    CABIN_TEMP          = ApiKey(key="cabinTemperature",
                                 state_fn=FordpassDataHandler.get_cabin_temperature_state,
                                 attrs_fn=FordpassDataHandler.get_cabin_temperature_attrs)

    DEVICECONNECTIVITY  = ApiKey(key="deviceConnectivity",
                                 state_fn=FordpassDataHandler.get_device_connectivity_state)

    DEEPSLEEP_IN_PROGRESS   = ApiKey(key="deepSleepInProgress",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "deepSleepInProgress"))

    LAST_ENERGY_CONSUMED= ApiKey(key="lastEnergyConsumed",
                                 state_fn=FordpassDataHandler.get_last_energy_consumed_state,
                                 attrs_fn=FordpassDataHandler.get_last_energy_consumed_attrs)

    LAST_ENERGY_TRANSFER_LOG_ENTRY  = ApiKey(key="energyTransferLogEntry",
                                 state_fn=FordpassDataHandler.get_energy_transfer_log_state,
                                 attrs_fn=FordpassDataHandler.get_energy_transfer_log_attrs)

    DEPARTURE_SCHEDULES = ApiKey(key="departureSchedules",
                                 state_fn=FordpassDataHandler.get_departure_schedules_state,
                                 attrs_fn=FordpassDataHandler.get_departure_schedules_attrs)

    # currently not used!
    FIRMWAREUPG_IN_PROGRESS = ApiKey(key="firmwareUpgInProgress",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_value_for_metrics_key(data, "firmwareUpgradeInProgress"),
                                 attrs_fn=lambda data, units: FordpassDataHandler.get_metrics_dict(data, "firmwareUpgradeInProgress"))

    FIRMWAREUPG_STATUS  = ApiKey(key="firmwareUpgStatus",
                                state_fn=FordpassDataHandler.get_firmware_update_status_state,
                                attrs_fn=FordpassDataHandler.get_firmware_update_status_attrs)

    OTA_SCHEDULE        = ApiKey(key="otaSchedule",
                                 state_fn=FordpassDataHandler.get_ota_schedule_state,
                                 attrs_fn=FordpassDataHandler.get_ota_schedule_attrs)

    LAST_FIRMWARE_UPDATE = ApiKey(key="lastFirmwareUpdate",
                                 state_fn=FordpassDataHandler.get_last_firmware_update_state,
                                 attrs_fn=FordpassDataHandler.get_last_firmware_update_attrs)

    OTA_READINESS       = ApiKey(key="otaReadiness",
                                 state_fn=FordpassDataHandler.get_ota_readiness_state,
                                 attrs_fn=FordpassDataHandler.get_ota_readiness_attrs)

    OTA_RELEASE_NOTES   = ApiKey(key="otaReleaseNotes",
                                 state_fn=FordpassDataHandler.get_ota_release_notes_state,
                                 attrs_fn=FordpassDataHandler.get_ota_release_notes_attrs,
                                 excluded_attrs=frozenset({"releaseNotes"}))

    PLUG_AND_CHARGE     = ApiKey(key="plugAndCharge",
                                 state_fn=FordpassDataHandler.get_pnc_state,
                                 attrs_fn=FordpassDataHandler.get_pnc_attrs)

    # state/attrs are not used - this tag is backed by a dedicated stateful sensor class
    # (FordPassFirmwareUpdateHistorySensor) that accumulates completed updates across coordinator
    # refreshes and persists them via RestoreEntity, since Ford does not expose a history list for this
    FIRMWARE_UPDATE_HISTORY = ApiKey(key="firmwareUpdateHistory")

    # Pro Power Onboard (read from the 'pttb-update-status-event' custom event)
    PRO_POWER           = ApiKey(key="proPower",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_pttb_state(data, pttp_key="fault_status"),
                                 attrs_fn=FordpassDataHandler.get_pttb_fault_status_attrs,
                                 excluded_attrs=frozenset({"updateTime"}))
    PRO_POWER_BED_OUTLET_A = ApiKey(key="proPowerBedOutletA",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_pttb_state(data, pttp_key="outlet_a_usage_status"))
    PRO_POWER_BED_OUTLET_B = ApiKey(key="proPowerBedOutletB",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_pttb_state(data, pttp_key="outlet_b_usage_status"))
    PRO_POWER_CABIN_FRUNK_OUTLETS = ApiKey(key="proPowerCabinFrunkOutlets",
                                 state_fn=lambda data, prev_state: FordpassDataHandler.get_pttb_state(data, pttp_key="frunk_outlet_power_output"))

    # Ford Wallbox / Charge Station (api/wallbox/v1)
    WALLBOX_STATUS      = ApiKeyWithId(key="wallboxStatus",
                                 state_fn=FordpassDataHandler.get_wallbox_state,
                                 attrs_fn=FordpassDataHandler.get_wallbox_attrs,
                                 excluded_attrs=frozenset({"chargePoints"}))

    # Debug Sensors (Disabled by default)
    EVENTS = ApiKey(key="events",
                    state_fn=lambda data, prev_state: len(FordpassDataHandler.get_events(data)),
                    attrs_fn=lambda data, units: FordpassDataHandler.get_events(data),
                    excluded_attrs=frozenset({
                        "privacySettingsEvent",
                        "customEvents",
                        "xevPlugChargerStatusEvent",
                    }))
    METRICS = ApiKey(key="metrics",
                     state_fn=lambda data, prev_state: len(FordpassDataHandler.get_metrics(data)),
                     attrs_fn=lambda data, units: FordpassDataHandler.get_metrics(data),
                     excluded_attrs=frozenset({
                         "indicators",
                         "configurations",
                         "customMetrics",
                     }))
    STATES = ApiKey(key="states",
                    state_fn=lambda data, prev_state: len(FordpassDataHandler.get_states(data)),
                    attrs_fn=lambda data, units: FordpassDataHandler.get_states(data))
    VEHICLES = ApiKey(key="vehicles",
                      state_fn=lambda data, prev_state: len(FordpassDataHandler.get_vehicle(data)),
                      attrs_fn=lambda data, units: FordpassDataHandler.get_vehicle(data))

    VEHICLE_IMAGE = ApiKey(key="vehicleImage",
                      state_fn=FordpassDataHandler.get_vehicle_image_url)

    ETL = ApiKey(key="etl",
                 state_fn=lambda data, prev_state: len(FordpassDataHandler.get_energy_transfer_logs_list(data)),
                 attrs_fn=lambda data, units: {"etl": FordpassDataHandler.get_energy_transfer_logs_list(data)},
                 excluded_attrs=frozenset({
                     "etl",
                     "energyTransferLogs",
                 }))

# tags that are only available for gas/diesel/plugin-hybrid (PHEV) vehicles...
FUEL_OR_PEV_ONLY_TAGS: Final = [
    Tag.FUEL,
    Tag.FUEL_RANGE,
    Tag.ENGINE_OIL_TEMP,
    # Tag.CHECK_ENGINE_LIGHT,
    # Tag.LOW_FUEL_WARNING,
    # Tag.LOW_BATTERY_WARNING,
    # Tag.ENGINE_FAULT_WARNING,
    Tag.DIESEL_SYSTEM_STATUS,
    Tag.EXHAUST_FLUID_LEVEL,
]

# tags that are only available for electric vehicles...
EV_ONLY_TAGS: Final = [
    Tag.SOC,
    Tag.EVCC_STATUS,
    Tag.ELVEH,
    Tag.ELVEH_PLUG,
    Tag.ELVEH_CHARGING,
    Tag.ELVEH_CHARGING_POWER,
    Tag.ELVEH_RECUP_POWER,
    Tag.ELVEH_CHARGE,
    Tag.EV_START,
    Tag.EV_CANCEL,
    Tag.EV_PAUSE,
    Tag.ELVEH_TARGET_CHARGE,
    Tag.ELVEH_TARGET_CHARGE_ALT1,
    Tag.ELVEH_TARGET_CHARGE_ALT2,
    Tag.LAST_ENERGY_CONSUMED,
    Tag.LAST_ENERGY_TRANSFER_LOG_ENTRY,
#    Tag.OTA_RELEASE_NOTES, # currently not be added
#    Tag.PLUG_AND_CHARGE # currently not be added because update strategy unclear / and only display value (right now)
]

RCC_TAGS: Final = [
    Tag.RCC_DEFROST_REAR,
    Tag.RCC_DEFROST_FRONT,
    Tag.RCC_STEERING_WHEEL,
    Tag.RCC_SEAT_REAR_LEFT,
    Tag.RCC_SEAT_REAR_RIGHT,
    Tag.RCC_SEAT_FRONT_LEFT,
    Tag.RCC_SEAT_FRONT_RIGHT,
    Tag.RCC_TEMPERATURE,
]

@dataclass(frozen=True)
class ExtButtonEntityDescription(ButtonEntityDescription):
    tag: Tag = None
    additional_id: str | None = None
    name_addon: str | None = None

@dataclass(frozen=True)
class ExtSwitchEntityDescription(SwitchEntityDescription):
    tag: Tag = None
    additional_id: str | None = None
    name_addon: str | None = None

@dataclass(frozen=True)
class ExtSensorEntityDescription(SensorEntityDescription):
    tag: Tag = None
    additional_id: str | None = None
    skip_existence_check: bool | None = None
    name_addon: str | None = None

@dataclass(frozen=True)
class ExtSelectEntityDescription(SelectEntityDescription):
    tag: Tag = None
    skip_existence_check: bool | None = None
    name_addon: str | None = None

@dataclass(frozen=True)
class ExtNumberEntityDescription(NumberEntityDescription):
    tag: Tag = None
    additional_id: str | None = None
    skip_existence_check: bool | None = None
    name_addon: str | None = None


SENSORS = [
    # Tag.ODOMETER: {"icon": "mdi:counter", "state_class": "total", "device_class": "distance", "api_key": "odometer", "measurement": UnitOfLength.KILOMETERS},
    ExtSensorEntityDescription(
        tag=Tag.ODOMETER,
        key=Tag.ODOMETER.key,
        icon="mdi:counter",
        state_class=SensorStateClass.TOTAL_INCREASING,
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        has_entity_name=True,
    ),
    # Tag.FUEL: {"icon": "mdi:gas-station", "api_key": "fuelLevel", "measurement": PERCENTAGE},
    ExtSensorEntityDescription(
        tag=Tag.FUEL,
        key=Tag.FUEL.key,
        icon="mdi:gas-station",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.FUEL_RANGE,
        key=Tag.FUEL_RANGE.key,
        icon="mdi:map-marker-distance",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        suggested_display_precision=0,
        has_entity_name=True
    ),
    # Tag.BATTERY: {"icon": "mdi:car-battery", "state_class": "measurement", "api_key": "batteryStateOfCharge", "measurement": PERCENTAGE},
    ExtSensorEntityDescription(
        tag=Tag.BATTERY,
        key=Tag.BATTERY.key,
        icon="mdi:car-battery",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        has_entity_name=True,
    ),
    # ExtSensorEntityDescription(
    #     tag=Tag.BATTERY_VOLTAGE,
    #     key=Tag.BATTERY_VOLTAGE.key,
    #     icon="mdi:lightning-bolt",
    #     device_class=SensorDeviceClass.VOLTAGE,
    #     state_class=SensorStateClass.MEASUREMENT,
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # ExtSensorEntityDescription(
    #     tag=Tag.BATTERY_LOAD_STATUS,
    #     key=Tag.BATTERY_LOAD_STATUS.key,
    #     icon="mdi:battery-charging",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # Tag.OIL: {"icon": "mdi:oil", "api_key": "oilLifeRemaining", "measurement": PERCENTAGE},
    ExtSensorEntityDescription(
        tag=Tag.OIL,
        key=Tag.OIL.key,
        icon="mdi:oil",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        has_entity_name=True,
    ),
    # Tag.TIRE_PRESSURE: {"icon": "mdi:car-tire-alert", "api_key": "tirePressure"},
    ExtSensorEntityDescription(
        tag=Tag.TIRE_PRESSURE,
        key=Tag.TIRE_PRESSURE.key,
        icon="mdi:car-tire-alert",
        has_entity_name=True,
    ),
    # Tag.GPS: {"icon": "mdi:radar", "api_key": "position"},
    ExtSensorEntityDescription(
        tag=Tag.GPS,
        key=Tag.GPS.key,
        icon="mdi:radar",
        has_entity_name=True,
    ),
    # Tag.ALARM: {"icon": "mdi:bell", "api_key": "alarmStatus"},
    ExtSensorEntityDescription(
        tag=Tag.ALARM,
        key=Tag.ALARM.key,
        icon="mdi:bell",
        has_entity_name=True,
    ),
    # Tag.IGNITION_STATUS: {"icon": "hass:power", "api_key": "ignitionStatus"},
    ExtSensorEntityDescription(
        tag=Tag.IGNITION_STATUS,
        key=Tag.IGNITION_STATUS.key,
        icon="hass:power",
        has_entity_name=True,
    ),
    # Tag.DOOR_STATUS: {"icon": "mdi:car-door", "api_key": "doorStatus"},
    ExtSensorEntityDescription(
        tag=Tag.DOOR_STATUS,
        key=Tag.DOOR_STATUS.key,
        icon="mdi:car-door",
        has_entity_name=True,
    ),
    # Tag.WINDOW_POSITION: {"icon": "mdi:car-door", "api_key": "windowStatus"},
    ExtSensorEntityDescription(
        tag=Tag.WINDOW_POSITION,
        key=Tag.WINDOW_POSITION.key,
        icon="mdi:car-door",
        has_entity_name=True,
    ),
    # ExtSensorEntityDescription(
    #     tag=Tag.DRIVER_WINDOW,
    #     key=Tag.DRIVER_WINDOW.key,
    #     icon="mdi:car-door",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # ExtSensorEntityDescription(
    #     tag=Tag.PASSENGER_WINDOW,
    #     key=Tag.PASSENGER_WINDOW.key,
    #     icon="mdi:car-door",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # ExtSensorEntityDescription(
    #     tag=Tag.REAR_DRIVER_WINDOW,
    #     key=Tag.REAR_DRIVER_WINDOW.key,
    #     icon="mdi:car-door",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # ExtSensorEntityDescription(
    #     tag=Tag.REAR_PASSENGER_WINDOW,
    #     key=Tag.REAR_PASSENGER_WINDOW.key,
    #     icon="mdi:car-door",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # Tag.LAST_REFRESH: {"icon": "mdi:clock", "device_class": "timestamp", "api_key": "lastRefresh", "skip_existence_check": True},
    ExtSensorEntityDescription(
        tag=Tag.LAST_REFRESH,
        key=Tag.LAST_REFRESH.key,
        icon="mdi:clock",
        device_class=SensorDeviceClass.TIMESTAMP,
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Tag.ELVEH: {"icon": "mdi:ev-station", "api_key": "xevBatteryRange", "device_class": "distance", "state_class": "measurement", "measurement": UnitOfLength.KILOMETERS},
    ExtSensorEntityDescription(
        tag=Tag.ELVEH,
        key=Tag.ELVEH.key,
        icon="mdi:ev-station",
        device_class=SensorDeviceClass.DISTANCE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfLength.KILOMETERS,
        has_entity_name=True,
    ),
    # Tag.ELVEH_CHARGING: {"icon": "mdi:ev-station", "api_key": "xevBatteryChargeDisplayStatus"},
    ExtSensorEntityDescription(
        tag=Tag.ELVEH_CHARGING,
        key=Tag.ELVEH_CHARGING.key,
        icon="mdi:ev-station",
        has_entity_name=True,
    ),
    # Tag.ELVEH_CHARGING_POWER
    ExtSensorEntityDescription(
        tag=Tag.ELVEH_CHARGING_POWER,
        key=Tag.ELVEH_CHARGING_POWER.key,
        icon="mdi:ev-plug-ccs2",
        skip_existence_check=True,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        has_entity_name=True,
    ),
    # Tag.ELVEH_RECUP_POWER
    ExtSensorEntityDescription(
        tag=Tag.ELVEH_RECUP_POWER,
        key=Tag.ELVEH_RECUP_POWER.key,
        icon="mdi:trending-up",
        skip_existence_check=True,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        has_entity_name=True,
    ),
    # Tag.ELVEH_PLUG: {"icon": "mdi:connection", "api_key": "xevPlugChargerStatus"},
    ExtSensorEntityDescription(
        tag=Tag.ELVEH_PLUG,
        key=Tag.ELVEH_PLUG.key,
        icon="mdi:connection",
        has_entity_name=True,
    ),
    # Tag.SPEED: {"icon": "mdi:speedometer", "device_class": "speed", "state_class": "measurement", "api_key": "speed", "measurement": UnitOfSpeed.METERS_PER_SECOND},
    ExtSensorEntityDescription(
        tag=Tag.SPEED,
        key=Tag.SPEED.key,
        icon="mdi:speedometer",
        device_class=SensorDeviceClass.SPEED,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfSpeed.METERS_PER_SECOND,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.ENGINESPEED,
        key=Tag.ENGINESPEED.key,
        icon="mdi:gauge-low",
        state_class=SensorStateClass.MEASUREMENT,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.GEARLEVERPOSITION,
        key=Tag.GEARLEVERPOSITION.key,
        icon="mdi:car-shift-pattern",
        has_entity_name=True,
    ),
    # Tag.INDICATORS: {"icon": "mdi:engine-outline", "api_key": "indicators"},
    ExtSensorEntityDescription(
        tag=Tag.INDICATORS,
        key=Tag.INDICATORS.key,
        icon="mdi:engine-outline",
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # # Tag.CHECK_ENGINE_LIGHT
    # ExtSensorEntityDescription(
    #     tag=Tag.CHECK_ENGINE_LIGHT,
    #     key=Tag.CHECK_ENGINE_LIGHT.key,
    #     icon="mdi:engine",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # # Tag.BRAKE_SYSTEM_WARNING
    # ExtSensorEntityDescription(
    #     tag=Tag.BRAKE_SYSTEM_WARNING,
    #     key=Tag.BRAKE_SYSTEM_WARNING.key,
    #     icon="mdi:car-brake-alert",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # # Tag.ABS_WARNING
    # ExtSensorEntityDescription(
    #     tag=Tag.ABS_WARNING,
    #     key=Tag.ABS_WARNING.key,
    #     icon="mdi:car-brake-abs",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # # Tag.AIRBAG_WARNING
    # ExtSensorEntityDescription(
    #     tag=Tag.AIRBAG_WARNING,
    #     key=Tag.AIRBAG_WARNING.key,
    #     icon="mdi:airbag",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # # Tag.LOW_FUEL_WARNING
    # ExtSensorEntityDescription(
    #     tag=Tag.LOW_FUEL_WARNING,
    #     key=Tag.LOW_FUEL_WARNING.key,
    #     icon="mdi:gas-station-off",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # # Tag.LOW_BATTERY_WARNING
    # ExtSensorEntityDescription(
    #     tag=Tag.LOW_BATTERY_WARNING,
    #     key=Tag.LOW_BATTERY_WARNING.key,
    #     icon="mdi:battery-low",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # # Tag.TRACTION_CONTROL_WARNING
    # ExtSensorEntityDescription(
    #     tag=Tag.TRACTION_CONTROL_WARNING,
    #     key=Tag.TRACTION_CONTROL_WARNING.key,
    #     icon="mdi:car-traction-control",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # # Tag.ENGINE_FAULT_WARNING
    # ExtSensorEntityDescription(
    #     tag=Tag.ENGINE_FAULT_WARNING,
    #     key=Tag.ENGINE_FAULT_WARNING.key,
    #     icon="mdi:engine-off",
    #     has_entity_name=True,
    #     entity_category=EntityCategory.DIAGNOSTIC,
    # ),
    # Tag.COOLANT_TEMP: {"icon": "mdi:coolant-temperature", "api_key": "engineCoolantTemp", "state_class": "measurement", "device_class": "temperature", "measurement": UnitOfTemperature.CELSIUS},
    ExtSensorEntityDescription(
        tag=Tag.COOLANT_TEMP,
        key=Tag.COOLANT_TEMP.key,
        icon="mdi:coolant-temperature",
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        has_entity_name=True,
    ),
    # Tag.OUTSIDE_TEMP: {"icon": "mdi:thermometer", "state_class": "measurement", "device_class": "temperature", "api_key": "outsideTemperature", "measurement": UnitOfTemperature.CELSIUS},
    ExtSensorEntityDescription(
        tag=Tag.OUTSIDE_TEMP,
        key=Tag.OUTSIDE_TEMP.key,
        icon="mdi:thermometer",
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        has_entity_name=True,
    ),
    # Tag.ENGINE_OIL_TEMP: {"icon": "mdi:oil-temperature", "state_class": "measurement", "device_class": "temperature", "api_key": "engineOilTemp", "measurement": UnitOfTemperature.CELSIUS},
    ExtSensorEntityDescription(
        tag=Tag.ENGINE_OIL_TEMP,
        key=Tag.ENGINE_OIL_TEMP.key,
        icon="mdi:oil-temperature",
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.YAW_RATE,
        key=Tag.YAW_RATE.key,
        icon="mdi:axis-y-rotate-clockwise",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.ACCELERATION,
        key=Tag.ACCELERATION.key,
        icon="mdi:axis-arrow",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=3,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.BRAKE_PEDAL_STATUS,
        key=Tag.BRAKE_PEDAL_STATUS.key,
        icon="mdi:car-brake-alert",
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.BRAKE_TORQUE,
        key=Tag.BRAKE_TORQUE.key,
        icon="mdi:car-brake-hold",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.ACCELERATOR_PEDAL,
        key=Tag.ACCELERATOR_PEDAL.key,
        icon="mdi:arrow-up-bold-outline",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        has_entity_name=True,
    ),
    # based on feedback in https://github.com/marq24/ha-fordpass/discussions/261
    # we skip existence check because it is not always available
    ExtSensorEntityDescription(
        tag=Tag.PARKING_BRAKE,
        key=Tag.PARKING_BRAKE.key,
        icon="mdi:car-brake-parking",
        skip_existence_check=True,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.TORQUE_TRANSMISSION,
        key=Tag.TORQUE_TRANSMISSION.key,
        icon="mdi:arrow-up-bold-box",
        state_class=SensorStateClass.MEASUREMENT,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.WHEEL_TORQUE,
        key=Tag.WHEEL_TORQUE.key,
        icon="mdi:tire",
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.CABIN_TEMP,
        key=Tag.CABIN_TEMP.key,
        icon="mdi:home-thermometer",
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        has_entity_name=True,
    ),
    # Tag.DEEPSLEEP: {"icon": "mdi:power-sleep", "name": "Deep Sleep Mode Active", "api_key": "commandPreclusion", "api_class": "states"},
    ExtSensorEntityDescription(
        tag=Tag.DEEPSLEEP,
        key=Tag.DEEPSLEEP.key,
        icon="mdi:power-sleep",
        name="Deep Sleep Mode Active",
        has_entity_name=True,
    ),
    # Tag.REMOTE_START_STATUS: {"icon": "mdi:remote", "api_key": "remoteStartCountdownTimer"},
    ExtSensorEntityDescription(
        tag=Tag.REMOTE_START_STATUS,
        key=Tag.REMOTE_START_STATUS.key,
        icon="mdi:remote",
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.REMOTE_START_COUNTDOWN,
        key=Tag.REMOTE_START_COUNTDOWN.key,
        icon="mdi:counter",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        suggested_display_precision=0,
        has_entity_name=True,
    ),
    # Tag.MESSAGES: {"icon": "mdi:message-text", "api_key": "messages", "measurement": "messages", "skip_existence_check": True},
    ExtSensorEntityDescription(
        tag=Tag.MESSAGES,
        key=Tag.MESSAGES.key,
        icon="mdi:message-text",
#        native_unit_of_measurement="messages",
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Tag.DIESEL_SYSTEM_STATUS: {"icon": "mdi:smoking-pipe", "api_key": "dieselExhaustFilterStatus"},
    ExtSensorEntityDescription(
        tag=Tag.DIESEL_SYSTEM_STATUS,
        key=Tag.DIESEL_SYSTEM_STATUS.key,
        icon="mdi:smoking-pipe",
        has_entity_name=True,
    ),
    # Tag.EXHAUST_FLUID_LEVEL: {"icon": "mdi:barrel", "api_key": "dieselExhaustFluidLevel", "measurement": PERCENTAGE},
    ExtSensorEntityDescription(
        tag=Tag.EXHAUST_FLUID_LEVEL,
        key=Tag.EXHAUST_FLUID_LEVEL.key,
        icon="mdi:barrel",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        has_entity_name=True,
    ),
    # Tag.SOC: {"icon": "mdi:battery-high", "api_key": "xevBatteryStateOfCharge", "state_class": "measurement", "measurement": PERCENTAGE},
    ExtSensorEntityDescription(
        tag=Tag.SOC,
        key=Tag.SOC.key,
        icon="mdi:battery-high",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        has_entity_name=True,
    ),
    # Tag.EVCC_STATUS: {"icon": "mdi:state-machine", "api_key": "CAN_BE_IGNORED_IF_TYPE_IS_SINGLE", "skip_existence_check": True},
    ExtSensorEntityDescription(
        tag=Tag.EVCC_STATUS,
        key=Tag.EVCC_STATUS.key,
        icon="mdi:state-machine",
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ExtSensorEntityDescription(
        tag=Tag.SEATBELT,
        key=Tag.SEATBELT.key,
        icon="mdi:seatbelt",
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.DEVICECONNECTIVITY,
        key=Tag.DEVICECONNECTIVITY.key,
        icon="mdi:wifi",
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ExtSensorEntityDescription(
        tag=Tag.LAST_ENERGY_CONSUMED,
        key=Tag.LAST_ENERGY_CONSUMED.key,
        icon="mdi:counter",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.LAST_ENERGY_TRANSFER_LOG_ENTRY,
        key=Tag.LAST_ENERGY_TRANSFER_LOG_ENTRY.key,
        skip_existence_check=True,
        icon="mdi:ev-station",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.DOOR_LOCK,
        key=Tag.DOOR_LOCK.key,
        icon="mdi:car-door-lock",
        has_entity_name=True,
        entity_registry_enabled_default=True
    ),
    ExtSensorEntityDescription(
        tag=Tag.DEPARTURE_SCHEDULES,
        key=Tag.DEPARTURE_SCHEDULES.key,
        icon="mdi:car-clock",
        device_class=SensorDeviceClass.TIMESTAMP,
        skip_existence_check=True,
        has_entity_name=True,
        entity_registry_enabled_default=True
    ),
    ExtSensorEntityDescription(
        tag=Tag.FIRMWAREUPG_STATUS,
        key=Tag.FIRMWAREUPG_STATUS.key,
        icon="mdi:memory-arrow-down",
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC
    ),
    ExtSensorEntityDescription(
        tag=Tag.OTA_READINESS,
        key=Tag.OTA_READINESS.key,
        icon="mdi:battery-heart-variant",
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC
    ),
    ExtSensorEntityDescription(
        tag=Tag.OTA_SCHEDULE,
        key=Tag.OTA_SCHEDULE.key,
        icon="mdi:update",
        device_class=SensorDeviceClass.TIMESTAMP,
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC
    ),
    ExtSensorEntityDescription(
        tag=Tag.LAST_FIRMWARE_UPDATE,
        key=Tag.LAST_FIRMWARE_UPDATE.key,
        icon="mdi:chip",
        device_class=SensorDeviceClass.TIMESTAMP,
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC
    ),
    ExtSensorEntityDescription(
        tag=Tag.FIRMWARE_UPDATE_HISTORY,
        key=Tag.FIRMWARE_UPDATE_HISTORY.key,
        icon="mdi:history",
#        native_unit_of_measurement="updates",
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC
    ),
    ExtSensorEntityDescription(
        tag=Tag.OTA_RELEASE_NOTES,
        key=Tag.OTA_RELEASE_NOTES.key,
        icon="mdi:text-box-check-outline",
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    ExtSensorEntityDescription(
        tag=Tag.PLUG_AND_CHARGE,
        key=Tag.PLUG_AND_CHARGE.key,
        icon="mdi:ev-plug-type2",
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),

    # Pro Power Onboard
    ExtSensorEntityDescription(
        tag=Tag.PRO_POWER,
        key=Tag.PRO_POWER.key,
        icon="mdi:power-plug-outline",
        entity_registry_enabled_default=True,
        skip_existence_check=True,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.PRO_POWER_BED_OUTLET_A,
        key=Tag.PRO_POWER_BED_OUTLET_A.key,
        icon="mdi:power-socket-us",
        entity_registry_enabled_default=True,
        skip_existence_check=True,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.PRO_POWER_BED_OUTLET_B,
        key=Tag.PRO_POWER_BED_OUTLET_B.key,
        icon="mdi:power-socket-us",
        entity_registry_enabled_default=True,
        skip_existence_check=True,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        has_entity_name=True,
    ),
    ExtSensorEntityDescription(
        tag=Tag.PRO_POWER_CABIN_FRUNK_OUTLETS,
        key=Tag.PRO_POWER_CABIN_FRUNK_OUTLETS.key,
        icon="mdi:power-socket-us",
        entity_registry_enabled_default=True,
        skip_existence_check=True,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfPower.WATT,
        has_entity_name=True,
    ),

    # Debug sensors (disabled by default)
    # Tag.EVENTS: {"icon": "mdi:calendar", "api_key": "events", "skip_existence_check": True, "debug": True},
    ExtSensorEntityDescription(
        tag=Tag.EVENTS,
        key=Tag.EVENTS.key,
        icon="mdi:calendar",
        entity_registry_enabled_default=False,
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Tag.METRICS: {"icon": "mdi:chart-line", "api_key": "metrics", "skip_existence_check": True, "debug": True},
    ExtSensorEntityDescription(
        tag=Tag.METRICS,
        key=Tag.METRICS.key,
        icon="mdi:chart-line",
        entity_registry_enabled_default=False,
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Tag.STATES: {"icon": "mdi:car", "api_key": "states", "skip_existence_check": True, "debug": True},
    ExtSensorEntityDescription(
        tag=Tag.STATES,
        key=Tag.STATES.key,
        icon="mdi:car",
        entity_registry_enabled_default=False,
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    # Tag.VEHICLES: {"icon": "mdi:car-multiple", "api_key": "vehicles", "skip_existence_check": True, "debug": True},
    ExtSensorEntityDescription(
        tag=Tag.VEHICLES,
        key=Tag.VEHICLES.key,
        icon="mdi:car-multiple",
        entity_registry_enabled_default=False,
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ExtSensorEntityDescription(
        tag=Tag.ETL,
        key=Tag.ETL.key,
        icon="mdi:list-box-outline",
        entity_registry_enabled_default=False,
        skip_existence_check=True,
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
]
SENSORS_PER_WALLBOX = [
    ExtSensorEntityDescription(
        tag=Tag.WALLBOX_STATUS,
        key=Tag.WALLBOX_STATUS.key,
        icon="mdi:ev-station",
        skip_existence_check=True,
        has_entity_name=True,
    ),
]

# UNHANDLED_METTRICS:
# hybridVehicleModeStatus
# seatBeltStatus
# configurations
# vehicleLifeCycleMode
# displaySystemOfMeasure


SENSORSX = {
    # Tag.FIRMWAREUPGINPROGRESS: {"icon": "mdi:one-up", "name": "Firmware Update In Progress"},
}

SWITCHES = [
    ExtSwitchEntityDescription(
        tag=Tag.REMOTE_START,
        key=Tag.REMOTE_START.key,
        icon="mdi:air-conditioner",
        has_entity_name=True,
    ),
    ExtSwitchEntityDescription(
        tag=Tag.ELVEH_CHARGE,
        key=Tag.ELVEH_CHARGE.key,
        icon="mdi:ev-station",
        has_entity_name=True,
    ),
    # ExtSwitchEntityDescription(
    #     tag=Tag.GUARDMODE,
    #     key=Tag.GUARDMODE.key,
    #     icon="mdi:shield-key",
    #     has_entity_name=True,
    # ),
    ExtSwitchEntityDescription(
        tag=Tag.AUTO_UPDATES,
        key=Tag.AUTO_UPDATES.key,
        icon="mdi:cloud-arrow-down-outline",
        has_entity_name=True,
    ),

    ExtSwitchEntityDescription(
        tag=Tag.RCC_STEERING_WHEEL,
        key=Tag.RCC_STEERING_WHEEL.key,
        icon="mdi:steering",
        has_entity_name=True,
    ),
    ExtSwitchEntityDescription(
        tag=Tag.RCC_DEFROST_FRONT,
        key=Tag.RCC_DEFROST_FRONT.key,
        icon="mdi:car-defrost-front",
        has_entity_name=True,
    ),
    ExtSwitchEntityDescription(
        tag=Tag.RCC_DEFROST_REAR,
        key=Tag.RCC_DEFROST_REAR.key,
        icon="mdi:car-defrost-rear",
        has_entity_name=True,
    ),
    ExtSwitchEntityDescription(
        tag=Tag.DEPARTURE_TIMES,
        key=Tag.DEPARTURE_TIMES.key,
        icon="mdi:car-clock",
        has_entity_name=True,
    ),
]
SWITCHES_PER_WALLBOX = [
    ExtSwitchEntityDescription(
        tag=Tag.WALLBOX_AVAILABILITY,
        key=Tag.WALLBOX_AVAILABILITY.key,
        icon="mdi:ev-station",
        has_entity_name=True,
    )
]

BUTTONS = [
    ExtButtonEntityDescription(
        tag=Tag.UPDATE_DATA,
        key=Tag.UPDATE_DATA.key,
        icon="mdi:refresh",
        has_entity_name=True,
    ),
    ExtButtonEntityDescription(
        tag=Tag.REQUEST_REFRESH,
        key=Tag.REQUEST_REFRESH.key,
        icon="mdi:car-connected",
        has_entity_name=True,
    ),
    ExtButtonEntityDescription(
        tag=Tag.DOOR_LOCK,
        key=Tag.DOOR_LOCK.key,
        icon="mdi:car-door-lock",
        has_entity_name=True,
        entity_registry_enabled_default=False
    ),
    ExtButtonEntityDescription(
        tag=Tag.DOOR_UNLOCK,
        key=Tag.DOOR_UNLOCK.key,
        icon="mdi:car-door-lock-open",
        has_entity_name=True,
        entity_registry_enabled_default=False
    ),
    ExtButtonEntityDescription(
        tag=Tag.EV_START,
        key=Tag.EV_START.key,
        icon="mdi:play-circle",
        has_entity_name=True
    ),
    ExtButtonEntityDescription(
        tag=Tag.EV_CANCEL,
        key=Tag.EV_CANCEL.key,
        icon="mdi:eject-circle",
        has_entity_name=True,
        entity_registry_enabled_default=False
    ),
    ExtButtonEntityDescription(
        tag=Tag.EV_PAUSE,
        key=Tag.EV_PAUSE.key,
        icon="mdi:pause-circle",
        has_entity_name=True,
        entity_registry_enabled_default=False
    ),
    ExtButtonEntityDescription(
        tag=Tag.HAF_SHORT,
        key=Tag.HAF_SHORT.key,
        icon="mdi:car-search-outline",
        has_entity_name=True,
    ),
    ExtButtonEntityDescription(
        tag=Tag.HAF_DEFAULT,
        key=Tag.HAF_DEFAULT.key,
        icon="mdi:car-search",
        has_entity_name=True,
    ),
    ExtButtonEntityDescription(
        tag=Tag.HAF_LONG,
        key=Tag.HAF_LONG.key,
        icon="mdi:bugle",
        has_entity_name=True,
        entity_registry_enabled_default=False
    ),
    ExtButtonEntityDescription(
        tag=Tag.EXTEND_REMOTE_START,
        key=Tag.EXTEND_REMOTE_START.key,
        icon="mdi:air-conditioner",
        has_entity_name=True,
    ),
    ExtButtonEntityDescription(
        tag=Tag.MESSAGES_DELETE_LAST,
        key=Tag.MESSAGES_DELETE_LAST.key,
        icon="mdi:delete",
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ExtButtonEntityDescription(
        tag=Tag.MESSAGES_DELETE_ALL,
        key=Tag.MESSAGES_DELETE_ALL.key,
        icon="mdi:delete-alert",
        has_entity_name=True,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    ExtButtonEntityDescription(
        tag=Tag.TRAILER_LIGHT_CHECK_ON,
        key=Tag.TRAILER_LIGHT_CHECK_ON.key,
        icon="mdi:truck-trailer",
        has_entity_name=True,
    ),
    ExtButtonEntityDescription(
        tag=Tag.TRAILER_LIGHT_CHECK_OFF,
        key=Tag.TRAILER_LIGHT_CHECK_OFF.key,
        icon="mdi:truck-trailer",
        has_entity_name=True
    ),
    ExtButtonEntityDescription(
        tag=Tag.PRO_POWER_REFRESH,
        key=Tag.PRO_POWER_REFRESH.key,
        icon="mdi:power-plug-outline",
        has_entity_name=True,
    ),
    # ExtButtonEntityDescription(
    #     tag=Tag.OPEN_WINDOWS,
    #     key=Tag.OPEN_WINDOWS.key,
    #     icon="mdi:car-door",
    #     has_entity_name=True,
    # ),
    # ExtButtonEntityDescription(
    #     tag=Tag.CLOSE_WINDOWS,
    #     key=Tag.CLOSE_WINDOWS.key,
    #     icon="mdi:car-door-lock",
    #     has_entity_name=True,
    # )
    ExtButtonEntityDescription(
        tag=Tag.UPDATE_ETL,
        key=Tag.UPDATE_ETL.key,
        icon="mdi:list-box-outline",
        has_entity_name=True,
        entity_registry_enabled_default=False,
    )
]
BUTTONS_PER_WALLBOX = [
    ExtButtonEntityDescription(
        tag=Tag.WALLBOX_REFRESH,
        key=Tag.WALLBOX_REFRESH.key,
        icon="mdi:ev-station",
        has_entity_name=True,
    ),
    ExtButtonEntityDescription(
        tag=Tag.WALLBOX_RESET,
        key=Tag.WALLBOX_RESET.key,
        icon="mdi:restart",
        has_entity_name=True,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
]

SELECTS = [
    ExtSelectEntityDescription(
        tag=Tag.ZONE_LIGHTING,
        key=Tag.ZONE_LIGHTING.key,
        icon="mdi:car-parking-lights", # mdi:spotlight-beam
        options=ZONE_LIGHTS_OPTIONS,
        has_entity_name=True,
    ),
    ExtSelectEntityDescription(
        tag=Tag.RCC_SEAT_FRONT_LEFT,
        key=Tag.RCC_SEAT_FRONT_LEFT.key,
        icon="mdi:car-seat", # mdi:car-seat-cooler | mdi:car-seat-heater
        options=RCC_SEAT_OPTIONS_FULL,
        has_entity_name=True,
    ),
    ExtSelectEntityDescription(
        tag=Tag.RCC_SEAT_FRONT_RIGHT,
        key=Tag.RCC_SEAT_FRONT_RIGHT.key,
        icon="mdi:car-seat", # mdi:car-seat-cooler | mdi:car-seat-heater
        options=RCC_SEAT_OPTIONS_FULL,
        has_entity_name=True,
    ),
    ExtSelectEntityDescription(
        tag=Tag.RCC_SEAT_REAR_LEFT,
        key=Tag.RCC_SEAT_REAR_LEFT.key,
        icon="mdi:car-seat", # mdi:car-seat-cooler | mdi:car-seat-heater
        options=RCC_SEAT_OPTIONS_FULL,
        has_entity_name=True,
    ),
    ExtSelectEntityDescription(
        tag=Tag.RCC_SEAT_REAR_RIGHT,
        key=Tag.RCC_SEAT_REAR_RIGHT.key,
        icon="mdi:car-seat", # mdi:car-seat-cooler | mdi:car-seat-heater
        options=RCC_SEAT_OPTIONS_FULL,
        has_entity_name=True,
    ),
    ExtSelectEntityDescription(
        tag=Tag.ELVEH_TARGET_CHARGE,
        key=Tag.ELVEH_TARGET_CHARGE.key,
        icon="mdi:battery-charging-high",
        options=ELVEH_TARGET_CHARGE_OPTIONS,
        has_entity_name=True,
    ),
    ExtSelectEntityDescription(
        tag=Tag.ELVEH_TARGET_CHARGE_ALT1,
        key=Tag.ELVEH_TARGET_CHARGE_ALT1.key,
        icon="mdi:battery-charging-high",
        options=ELVEH_TARGET_CHARGE_OPTIONS,
        has_entity_name=True,
        entity_registry_enabled_default=False,
    ),
    ExtSelectEntityDescription(
        tag=Tag.ELVEH_TARGET_CHARGE_ALT2,
        key=Tag.ELVEH_TARGET_CHARGE_ALT2.key,
        icon="mdi:battery-charging-high",
        options=ELVEH_TARGET_CHARGE_OPTIONS,
        has_entity_name=True,
        entity_registry_enabled_default=False,
    ),
    ExtSelectEntityDescription(
        tag=Tag.RCC_TEMPERATURE,
        key=Tag.RCC_TEMPERATURE.key,
        device_class=NumberDeviceClass.TEMPERATURE,
        icon="mdi:thermometer",
        options=RCC_TEMPERATURES_CELSIUS,
        has_entity_name=True
    ),
    ExtSelectEntityDescription(
        tag=Tag.GLOBAL_TARGET_SOC,
        key=Tag.GLOBAL_TARGET_SOC.key,
        icon="mdi:battery-charging-high",
        options=ELVEH_TARGET_CHARGE_OPTIONS,
        has_entity_name=True,
    ),
    ExtSelectEntityDescription(
        tag=Tag.GLOBAL_DC_POWER_LIMIT,
        key=Tag.GLOBAL_DC_POWER_LIMIT.key,
        icon="mdi:current-dc",
        options=["50", "60", "70", "80", "85", "90", "95", "100"],
        has_entity_name=True,
        entity_registry_enabled_default=False,
    ),
]

NUMBERS = [
    ExtNumberEntityDescription(
        tag=Tag.RCC_TEMPERATURE,
        key=Tag.RCC_TEMPERATURE.key,
        skip_existence_check=True,
        icon="mdi:thermometer",
        device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=15.5,
        native_max_value=30.5,
        native_step=0.5,
        mode=NumberMode.BOX,
        has_entity_name=True,
        entity_registry_enabled_default=False
    ),
    ExtNumberEntityDescription(
        tag=Tag.GLOBAL_AC_CURRENT_LIMIT,
        key=Tag.GLOBAL_AC_CURRENT_LIMIT.key,
        icon="mdi:current-ac",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        native_min_value=5,
        native_max_value=48,
        native_step=1,
        mode=NumberMode.BOX,
        has_entity_name=True,
    ),
    # IS NOW A SELECT cause values are 50, 60, 70, 80, 85, 90, 95 & 100
    # ExtNumberEntityDescription(
    #     tag=Tag.GLOBAL_DC_POWER_LIMIT,
    #     key=Tag.GLOBAL_DC_POWER_LIMIT.key,
    #     icon="mdi:current-dc",
    #     native_unit_of_measurement=UnitOfPower.WATT,
    #     native_min_value=10,
    #     native_max_value=160,
    #     native_step=1,
    #     mode=NumberMode.BOX,
    #     has_entity_name=True,
    #     entity_registry_enabled_default=False
    # )
]
NUMBERS_PER_WALLBOX = [
    ExtNumberEntityDescription(
        tag=Tag.WALLBOX_MAX_CHARGE_RATE,
        key=Tag.WALLBOX_MAX_CHARGE_RATE.key,
        skip_existence_check=True,
        icon="mdi:current-ac",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        native_min_value=6,
        native_max_value=80,
        native_step=1,
        mode=NumberMode.BOX,
        has_entity_name=True,
    ),
]
