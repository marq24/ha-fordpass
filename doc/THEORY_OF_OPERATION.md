# Theory of Operation: Data Updates, Vehicle Wake-ups and Automations

This document explains how the Ford™ (FordPass™) integration receives data, why some operations can affect the vehicle's 12V battery, and what to consider when building Home Assistant automations.

> **Important:** This is an unofficial integration using undocumented Ford backend interfaces. Exact vehicle and backend behavior can differ by model, region, firmware and Ford service changes.

## 1. Where does vehicle data come from?

There are three distinct stages:

1. **Vehicle → Ford backend:** The vehicle reports telemetry to Ford when its systems are active or when it decides to transmit. A parked, sleeping vehicle may not report every local change immediately.
2. **Ford backend → Home Assistant:** The integration normally listens for backend updates over a persistent WebSocket connection (cloud push). This does **not** require waking the vehicle for each Home Assistant state update.
3. **Home Assistant entities:** The integration maps received information to entity states. An entity can therefore be available in Home Assistant while its underlying vehicle measurement is older than the latest real-world condition.

A working WebSocket means Home Assistant can receive what the Ford *backend* knows; it does **not** guarantee that the Ford *backend* has just queried the car.

### Home Assistant `UpdateInterval`: relevant and irrelevant cases

In this document, **`UpdateInterval` means the update interval configured for this integration in Home Assistant**. It is not a setting in the vehicle or in the Ford backend. Likewise, references to data “held by Ford” mean **data held by the Ford backend**, not necessarily current data in the vehicle.

| Situation | Does `UpdateInterval` determine behavior? |
| --- | --- |
| Healthy WebSocket with incoming traffic / keepalives | **For normal vehicle telemetry, no.** It does not force a new vehicle report every interval. **Exception:** the separate messages request described below. |
| WebSocket/watchdog communication has stalled | **Yes, as a fallback/check cadence.** The integration can fetch backend data and re-establish communication. |
| How often the car itself reports to Ford | **No.** The vehicle controls this independently. |
| How quickly Ford pushes a newly available event | **No fixed guarantee.** Push delivery is not governed by `UpdateInterval`. |
| How often a user presses a switch/button or an automation invokes a command | **No.** Those actions are triggered separately. |
| Whether a remote command wakes the vehicle | **No.** Changing `UpdateInterval` does not make remote commands harmless. |
| Periodic retrieval of possible vehicle **messages** | **Yes, even with a healthy WebSocket.** Messages are requested every 20 minutes, or at the configured Home Assistant integration update interval if that is longer than 20 minutes. |

**Do not set a very short `UpdateInterval` expecting live vehicle telemetry.** For normal vehicle state data, it is a safety net for interrupted backend communication, not a vehicle polling rate. **The messages request is the explicit exception:** it uses the configured interval even when WebSocket communication is healthy. This distinction is also explained in [Polling interval discussion #20](https://github.com/marq24/ha-fordpass/discussions/20).

### Special case: periodic messages retrieval

Possible vehicle **messages** are requested separately on a periodic schedule, even while the WebSocket connection is alive. The effective request interval is:

`max(20 minutes, Home Assistant UpdateInterval)`

Examples:

| Configured `UpdateInterval` | Messages request interval |
| --- | --- |
| 5 minutes | 20 minutes |
| 15 minutes | 20 minutes |
| 20 minutes | 20 minutes |
| 30 minutes | 30 minutes |
| 60 minutes | 60 minutes |

This is a **backend messages retrieval**, not a scheduled `remote-sync` command to wake the vehicle. It should not be confused with requesting fresh vehicle telemetry. The `UpdateInterval` therefore has an effect during healthy WebSocket operation **only for this special messages retrieval**; normal telemetry continues to arrive via push.


### Local sync versus remote sync

- **Local sync:** Request/read the information already held by the Ford backend and update Home Assistant. It cannot manufacture newer vehicle telemetry if the backend has only stale data.
- **Remote sync / request refresh:** Ask the Ford backend to request a fresh status from the vehicle. This can cause the sleeping vehicle to wake and transmit data. It is **not** merely a local Home Assistant refresh.

A remote sync may still fail, be delayed, or return incomplete data. It is not a guarantee of immediate freshness.

## 2. Remote commands and the 12V battery

### Why a command can wake a sleeping car

A simplified conceptual sequence is:

1. A Home Assistant button, switch or automation sends a command to the Ford backend.
2. Ford attempts to deliver the request to the vehicle using its cellular connectivity. Depending on the vehicle and backend, a cellular paging/SMS-style wake-up or another modem notification mechanism may be involved. **This is an explanatory model, not a verified statement that every model receives a literal SMS for every command.**
3. The vehicle's telematics modem receives the notification and may wake additional electronic control units (ECUs) and vehicle networks to process the request.
4. The vehicle performs or rejects the command and may send status/acknowledgement data back to Ford.
5. the Ford backend communicates the result and/or updated telemetry to Home Assistant.

The modem may have low-power reception capabilities, but waking controllers and communicating consumes electrical energy. When the vehicle is parked, this energy can come from the **12V battery**, even in an EV with a large high-voltage battery. Vehicle-specific battery management may recharge the 12V system, but that should not be assumed to eliminate the impact.

### Which controls need care?

**Any control that sends a command to the vehicle** deserves attention, for example remote lock/unlock, climate commands, charging commands and a remote status refresh, where supported by the particular vehicle. The actual list of available switches and buttons varies by model and integration version. Merely displaying a switch or button does not wake the car; **activating it** may.

> **Special warning: `remote-sync` / request refresh**
>
> A remote refresh is not a free read of cached cloud data. It can deliberately wake the vehicle just to obtain newer telemetry. Avoid running it every few minutes, every hour throughout the night, or in response to every sensor update. Repeated wake-ups can prevent extended sleep periods and contribute to 12V battery drain. There is no universally safe refresh frequency across all Ford vehicles.

For a parked vehicle, prefer passive WebSocket updates. If a forced refresh is genuinely necessary, use a **single, event-driven request** (for example after arrival and a settling delay), then wait for the result. Do not repeatedly retry simply because a sensor remains unchanged.

### Practical precautions

- Avoid periodic remote-sync automations, particularly while parked overnight or for multiple days.
- Add a cooldown and a maximum number of requests; treat these as conservative application safeguards, **not** as Ford-certified safe limits.
- Prevent concurrent or duplicate commands from multiple dashboards, automations and integrations.
- Do not assume that a timeout means the vehicle did nothing; check subsequent state before retrying.
- Be especially conservative if the vehicle reports low 12V state of charge or has recently shown battery-saving behavior. The reported 12V value itself may be stale.

## 3. Building reliable Home Assistant automations

### State updates are not guaranteed to be real-time

A Home Assistant entity represents the **latest value known to the integration**, not necessarily the vehicle's current physical state. For example, locking with a physical key may change the vehicle without an immediate cloud update. A healthy WebSocket cannot fix telemetry that the Ford backend has not received.

### Recommended automation design

1. **Distinguish observation from control.** Reading a sensor is passive; invoking a vehicle command is not.
2. **Account for stale data.** Where possible, inspect the age of the underlying vehicle report or event timestamp. A recent Home Assistant state update alone does not prove the measurement is fresh.
3. **Use `unknown` and `unavailable` explicitly.** Do not interpret missing telemetry as `off`, unlocked, unplugged or zero charge.
4. **Debounce state changes.** Require a condition to persist for a sensible duration before acting, especially for noisy or delayed telemetry.
5. **Avoid feedback loops.** A command may generate a status event that retriggers the same automation. Guard with an explicit desired-state check, cooldown, and an in-progress flag or equivalent.
6. **Limit retries.** Use bounded retries with delays; never issue a tight loop of remote-sync or control requests while waiting for confirmation.
7. **Separate a command acknowledgement from physical confirmation.** An accepted backend request does not necessarily mean the car has completed the action.
8. **Avoid safety-critical assumptions.** Do not use cloud telemetry as the sole source for functions requiring immediate, reliable confirmation, such as physical access or safety interlocks.
9. **Consider restart behavior.** Home Assistant startup, restored states and reconnections can produce state changes that are not new physical events. Guard against unintended startup commands.
10. **Prefer _event-driven refreshes_ over _scheduled refreshes_**. If a one-time refresh after arriving home is essential, wait until the car has settled, issue at most one request, and do not repeat it merely to chase a particular value.

### Example: arriving home

**Reasonable:** When an _**external**_ (none Ford) trusted presence signal indicates that the car has arrived and remained at your home for several minutes, you may perform _**one carefully rate-limited**_ refresh *only if* a fresh vehicle status is essential for a specific automation.

**Risky:** Every five minutes, request a remote sync until the door-lock sensor says `locked`. This can wake the car repeatedly when the backend is delayed, the sensor is stale, or the vehicle cannot process the request.

### Example: charging automations

Prefer direct information from the charger/wallbox or a local energy-management system for time-sensitive charge control. Vehicle SoC received through the Ford backend may be delayed. Avoid making each SoC change trigger a fresh vehicle status request; that creates unnecessary remote commands and can create feedback loops.

## 4. Summary

- **WebSocket push** keeps Home Assistant informed about data available in the Ford backend; it does not continuously interrogate the car.
- **`UpdateInterval`** matters as a communication fallback **and** for periodic messages retrieval (`max(20 minutes, Home Assistant UpdateInterval)`), even with a healthy WebSocket. It does not set the normal vehicle reporting interval.
- **Local sync** can retrieve cloud-held data without demanding a new vehicle measurement.
- **Remote sync and vehicle controls** may wake the car and consume 12V energy. Use them sparingly.
- **Automations** must tolerate stale, delayed, unavailable and out-of-order information, and must avoid repeated wake-up commands.

## Further reading

- [Repository README](https://github.com/marq24/ha-fordpass)
- [Polling interval discussion #20](https://github.com/marq24/ha-fordpass/discussions/20)
- [Local vs remote sync discussion #98](https://github.com/marq24/ha-fordpass/discussions/98)
- [Vehicle state freshness and wake-up discussion #61](https://github.com/marq24/ha-fordpass/discussions/61)
